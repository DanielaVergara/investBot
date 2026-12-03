"""Handler de texto libre (ticker/nombre de empresa) — orquesta todo el análisis.

Flujo: valida onboarding completado → normaliza/valida input → rate-limit →
resuelve ticker (`/search`) → trae datos crudos de FMP (solo endpoints
gratuitos) + peers + Y (FRED/Treasury.gov) → calcula ratios (`rules.py`) y
valor justo (`valuation.py`) → arma respuesta (`summary.py`).

Nunca deja "burbujear" una excepción cruda de `httpx` hacia Telegram — solo
conoce el mensaje ya sanitizado de `FMPError`/`TreasuryError` (criterio de
`security`, sección 3).
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, ContextTypes, MessageHandler, filters

from investbot import (
    ai_explain,
    ai_rewrite,
    basic_card,
    corporate_events,
    db,
    finnhub_client,
    fmp_client,
    fmp_provider,
    fund_card,
    fundamentals,
    gemini_client,
    market_context,
    market_data,
    peers,
    risk_fit,
    rules,
    sec_edgar_client,
    summary,
    symbol_resolver,
    treasury_client,
    valuation,
    yfinance_client,
    yfinance_provider,
)

logger = logging.getLogger(__name__)


class _AnalysisSink(dict):
    """Sink incremental para datos de mercado durante fetch_and_analyze_parts."""

    def __init__(self):
        super().__init__()
        self.market: dict = {}


MAX_INPUT_LENGTH = 100
NO_ONBOARDING_MSG = "Antes necesito que corras /start para fijar tu perfil de riesgo."
NO_MATCHES_MSG = "No encontré ninguna empresa que coincida con \"{query}\". Probá con el ticker exacto."
# SDD_resolver_ticker_gratuito.md 4.9: textos fijos de "nada encontrado" (sin parse_mode).
NO_MATCHES_US_MSG = (
    "No encontré ninguna empresa ni fondo que coincida con \"{query}\". "
    "Busco en mercados de EEUU (NYSE, Nasdaq y sus ADR/ETF); probá con el ticker exacto."
)
NO_MATCHES_BROAD_DOWN_MSG = (
    "No encontré ninguna empresa que coincida con \"{query}\". "
    "La búsqueda ampliada no estuvo disponible ahora mismo; probá con el ticker exacto "
    "o intentá de nuevo en unos minutos."
)
CHOICES_MSG = "Encontré varias coincidencias, elegí una:"
INPUT_TOO_LONG_MSG = f"Ese texto es demasiado largo (máximo {MAX_INPUT_LENGTH} caracteres). Probá con un ticker o nombre corto."
RATE_LIMITED_MSG = "Estás consultando muy rápido — esperá un minuto antes de volver a intentar."
GENERIC_ERROR_MSG = "No pude completar el análisis ahora mismo. Intenta más tarde."
LOADING_MSG = "🔍 Analizando {ticker}, dame un toque..."

# --- Ventana de trimestres (SDD_eps_ttm_real.md, ronda 1 Decisión #8/#10,
# supersedida por ronda 2 Decisión #19-24): ya no es una constante de módulo
# fija — se elige por consulta vía los botones de "¿Cuánto historial?"
# (`_ask_ventana`). Estos 2 valores son el mismo par que la "Pregunta F" de
# la ronda 1 ya barajaba (12 = 3 años, 20 = 5 años).
VENTANA_TRIMESTRES_CORTO = 12

# Deadline GLOBAL de la fase de peers (QA, F2b): el presupuesto de 30 s de
# `FundamentalsService` es por llamada; con hasta 5 peers en serie esta cota
# acumulada evita que la consulta se alargue sin límite. Superada, los peers
# restantes van directo al `key-metrics` de FMP (sin descargar `companyfacts`).
PEERS_DEADLINE_SECONDS = 15.0
VENTANA_TRIMESTRES_LARGO = 20

# --- Flujo interactivo de botones inline esc:/vent: (SDD_eps_ttm_real.md,
# ronda 2, Decisiones #19-24) ---
ESCENARIOS_VALIDOS = ("pesimista", "conservador", "optimista")
_ESCENARIO_BUTTON_LABELS = {
    "pesimista": "Pesimista",
    "conservador": "Conservador",
    "optimista": "Optimista",
}
_VENTANA_BUTTON_LABELS = {
    VENTANA_TRIMESTRES_CORTO: "Corto plazo (3 años)",
    VENTANA_TRIMESTRES_LARGO: "Largo plazo (5 años)",
}
_VENTANAS_VALIDAS = {
    str(VENTANA_TRIMESTRES_CORTO): VENTANA_TRIMESTRES_CORTO,
    str(VENTANA_TRIMESTRES_LARGO): VENTANA_TRIMESTRES_LARGO,
}

ASK_ESCENARIO_MSG = "¿Qué escenario querés ver?"
ASK_VENTANA_MSG = "¿Cuánto historial?"
INVALID_BUTTON_MSG = "Ese botón ya no es válido, mandá el ticker de nuevo."

# Formato de ticker aceptado dentro de callback_data (Hallazgo 2 de
# `security`, BLOQUEANTE): mismo criterio de longitud/charset ya usado por
# los tickers reales de NASDAQ/NYSE — nunca se usa un ticker crudo sin
# validar embebido en tk:/esc:/vent:.
_TICKER_CALLBACK_RE = re.compile(r"^[A-Za-z0-9.\-]{1,10}$")

TELEGRAM_MESSAGE_LIMIT = 4096
# Margen reservado en cada chunk para el prefijo de continuación
# "_(cont. parte N/M)_\n\n" (Decisión 17.1) — conservador a propósito.
_CONTINUATION_PREFIX_RESERVE = 40
_CONTINUATION_PREFIX = "_(cont. parte {i}/{n})_\n\n"

# CS-RT-22: control ASCII + C1 + zero-width/bidi (U+200B-U+200F, U+202A-U+202E,
# U+2066-U+2069, U+FEFF) + U+2028/2029. Escapes, nunca literales invisibles.
_CONTROL_CHARS_RE = re.compile(
    "[\r\n\t\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]"
)


def sanitize_for_log(text: str) -> str:
    """Remueve saltos de línea/caracteres de control antes de loguear texto libre
    (CWE-117, criterio de `security` sección 4)."""
    return _CONTROL_CHARS_RE.sub(" ", text)


def _parse_ticker_from_callback(ticker: str) -> Optional[str]:
    """Valida el formato del ticker embebido en `tk:`/`esc:`/`vent:`
    (`SDD_eps_ttm_real.md`, revisión de `security`, Hallazgo 2 — BLOQUEANTE).
    `None` si no matchea `_TICKER_CALLBACK_RE` — mismo camino que un
    `callback_data` malformado (el llamador debe responder con
    `INVALID_BUTTON_MSG` y loguear con `sanitize_for_log`, nunca propagar el
    valor crudo)."""
    if not isinstance(ticker, str) or not _TICKER_CALLBACK_RE.fullmatch(ticker):
        return None
    return ticker


def normalize_query(text: str) -> Optional[str]:
    """strip + colapsar espacios + límite de longitud. `None` si excede el límite."""
    normalized = re.sub(r"\s+", " ", text.strip())
    if len(normalized) == 0 or len(normalized) > MAX_INPUT_LENGTH:
        return None
    return normalized


@dataclass
class Clients:
    """Bundle de clientes HTTP + API keys, inyectado (nunca global de módulo)."""

    fmp_http: httpx.AsyncClient
    fred_http: httpx.AsyncClient
    treasury_gov_http: httpx.AsyncClient
    fmp_api_key: str = field(repr=False)
    fred_api_key: Optional[str] = field(repr=False)
    # NUEVO (SDD_peers_dinamicos_y_eventos_corporativos.md) — con default
    # `None` explícito: un campo de dataclass sin `= valor` es
    # posicional/keyword obligatorio aunque su tipo sea `Optional[...]`, y
    # eso rompería con `TypeError` los ~14 call sites existentes de
    # `Clients(...)` en tests que no conocen estos 2 proveedores nuevos
    # (criterio obligatorio de `qa`, sección 1.1 de la spec).
    finnhub_http: Optional[httpx.AsyncClient] = None
    finnhub_api_key: Optional[str] = field(default=None, repr=False)
    sec_edgar_http: Optional[httpx.AsyncClient] = None
    sec_edgar_user_agent: Optional[str] = field(default=None, repr=False)
    # NUEVO (SDD_migracion_gemini.md) — mismo criterio que finnhub_http/
    # sec_edgar_http de arriba: default `None` explícito para no romper los
    # call-sites existentes de `Clients(...)` en tests. `gemini_config.enabled`
    # (key válida) gobierna el mensaje corto y los botones de explicación;
    # `gemini_config.rewrite_enabled` gobierna SOLO la reescritura de tono
    # (`ai_rewrite.rewrite_parts` es un no-op inmediato sin él).
    gemini_http: Optional[httpx.AsyncClient] = None
    gemini_config: Optional[gemini_client.GeminiConfig] = None
    # F1b-0 (SDD_fuentes_datos_gratuitas.md 4.2): `None` = cadena solo-FMP.
    fundamentals: Optional[fundamentals.FundamentalsService] = None
    # F2b (SDD_fuentes_datos_gratuitas.md 4.1/3.8): cotización, perfil, beta,
    # 52 semanas y VIX desde Finnhub/FRED con respaldo FMP por bloque. `None`
    # (sin FINNHUB_API_KEY válida) = comportamiento solo-FMP de siempre.
    market_data: Optional[market_data.MarketDataService] = None
    # Reloj monótono inyectable (tests) del deadline global de la fase de peers.
    now: Callable[[], float] = time.monotonic
    # R3b (SDD_resolver_ticker_gratuito.md 4.10): `None` = resolución solo-FMP
    # idéntica a HEAD. Estado de resolución: solo cachés de instancia del
    # resolver, nunca `user_data`/`chat_data`.
    resolver: Optional[symbol_resolver.SymbolResolver] = field(default=None, repr=False)
    # D-IT5-4: feature flag de gráficas de tendencia. Default False (ausente =
    # deshabilitado). Se activa con la env var INVESTBOT_CHARTS_ENABLED=1.
    charts_enabled: bool = False


def _resolver_for(clients: Clients) -> symbol_resolver.SymbolResolver:
    """Resolver configurado o, con `Clients.resolver=None`, uno solo-FMP
    (equivale al código de HEAD: `fmp_client.search_company` con 3 posicionales)."""
    if clients.resolver is not None:
        return clients.resolver
    return symbol_resolver.SymbolResolver(
        fmp_http=clients.fmp_http, fmp_api_key=clients.fmp_api_key
    )

# R4b (SDD_resolver_ticker_gratuito.md 4.7/18.4): la ficha de ETF/fondo pide SOLO estos
# 3 bloques (nunca `vix`/FRED) y nunca estados, key-metrics, peers ni Gemini.
_FUND_BLOCKS = frozenset(
    {market_data.BLOCK_QUOTE, market_data.BLOCK_PROFILE, market_data.BLOCK_METRICS}
)


async def _is_fund(clients: Clients, ticker: str) -> bool:
    """`True` solo con evidencia de fondo (`kind_of == "fund"`). `unknown`/`company`
    y `resolver=None` -> `False` (M-RT-6: una empresa nunca recibe la ficha).
    D-SB-1: ya no requiere `clients.market_data` -- `_run_fund_card` crea un
    servicio efimero si es necesario."""
    if clients.resolver is None:
        return False
    return await clients.resolver.kind_of(ticker) == "fund"


async def _run_fund_card(reply_fn, clients: Clients, ticker: str) -> None:
    """Ficha de ETF/fondo (4.7). NO consume tokens del limitador: el llamador ya
    consumio el de su mensaje (exactamente 1 por mensaje). Sin `ExplanationContext`,
    teclado, `ai_rewrite` ni Gemini. Sin datos: `FUND_NO_DATA_MSG` sin `parse_mode`.
    D-SB-1: si `clients.market_data` es None, crea un servicio efimero solo con
    respaldos FMP."""
    # D-SB-1: servicio efimero cuando no hay market_data
    if clients.market_data is None:
        market_svc = market_data.MarketDataService(finnhub_http=None, finnhub_api_key=None)
    else:
        market_svc = clients.market_data
    try:
        snapshot = await market_svc.fetch(
            ticker,
            budget=market_svc.new_budget(),
            fmp_fallbacks=market_data.build_fmp_fallbacks(
                lambda symbol: fmp_client.get_quote(clients.fmp_http, clients.fmp_api_key, symbol),
                lambda symbol: fmp_client.get_profile(clients.fmp_http, clients.fmp_api_key, symbol),
            ),
            blocks=_FUND_BLOCKS,
        )
        card = fund_card.build_fund_card(ticker, snapshot, clients.resolver.name_of(ticker))
    except Exception as exc:  # noqa: BLE001 -- mensaje honesto, nunca texto de FMP ni traza
        logger.error(
            "Error inesperado en la ficha de fondo: %s %s",
            type(exc).__name__,
            sanitize_for_log(ticker),
        )
        await reply_fn(GENERIC_ERROR_MSG)
        return
    if card.parse_mode is None:
        await reply_fn(card.text)
    else:
        await reply_fn(card.text, parse_mode=card.parse_mode)


def _get_industry_sic(clients, snapshot) -> Optional[tuple]:
    """Sector/industria del snapshot para la ficha basica. None si no disponible.

    build_basic_card ya tiene fallback a snapshot.profile.data['industry'];
    esta funcion es un hook para extender sin duplicar codigo en T1/T2/T3.
    """
    return None


def _snapshot_has_price(snapshot: market_data.MarketSnapshot) -> bool:
    """True si el snapshot ya tiene un precio valido (finito, > 0).

    Lee las claves "c" (Finnhub/yfinance) y "price" (FMP) del bloque quote.
    Se usa como condicion de activacion del fallback yfinance (D-YF-2).
    """
    if snapshot.quote.data is None:
        return False
    for key in ("c", "price"):
        if finnhub_client._positive(snapshot.quote.data.get(key)) is not None:
            return True
    return False


def _enrich_snapshot_with_yf(
    snapshot: market_data.MarketSnapshot,
    yf_snap: yfinance_client.YFSnapshot,
) -> market_data.MarketSnapshot:
    """Construye un nuevo MarketSnapshot enriquecido con datos de yfinance.

    - quote: nuevo Block con source="yfinance" y {"c": price}.
    - metrics: nuevo Block si hay high_52, low_52 o beta; si no, se conserva el original.
    - profile: nuevo Block fusionado si hay market_cap (USD); no pisa nombre/pais
      que Finnhub ya trajo. Si no hay market_cap pero si currency, agrega currency
      si no estaba en el perfil.
    - vix: no se toca.

    Referencia: D-YF-5 de SDD_yfinance_fallback_iter3.md.
    """
    # --- Quote ---
    new_quote = market_data.Block(
        market_data.BLOCK_QUOTE,
        yfinance_client.SOURCE_YFINANCE,
        {"c": yf_snap.price},
        snapshot.quote.codes,
    )

    # --- Metrics ---
    metrics_data: dict = {}
    if yf_snap.high_52 is not None:
        metrics_data["52WeekHigh"] = yf_snap.high_52
    if yf_snap.low_52 is not None:
        metrics_data["52WeekLow"] = yf_snap.low_52
    if yf_snap.beta is not None:
        metrics_data["beta"] = yf_snap.beta

    new_metrics = (
        market_data.Block(
            market_data.BLOCK_METRICS,
            yfinance_client.SOURCE_YFINANCE,
            metrics_data,
            snapshot.metrics.codes,
        )
        if metrics_data
        else snapshot.metrics
    )

    # --- Profile ---
    new_profile = snapshot.profile
    base_data = dict(snapshot.profile.data) if snapshot.profile.data else {}

    if yf_snap.currency == "USD" and yf_snap.market_cap is not None:
        # Campos de yfinance; los originales del perfil tienen prioridad (no se pisan).
        yf_fields: dict = {
            "currency": "USD",
            "marketCapitalization": yf_snap.market_cap / 1_000_000,
        }
        # {**yf_fields, **base_data}: base_data prevalece sobre yf_fields.
        merged = {**yf_fields, **base_data}
        new_profile = market_data.Block(
            market_data.BLOCK_PROFILE,
            yfinance_client.SOURCE_YFINANCE,
            merged,
            snapshot.profile.codes,
        )
    elif yf_snap.currency is not None and "currency" not in base_data:
        base_data["currency"] = yf_snap.currency
        new_profile = market_data.Block(
            market_data.BLOCK_PROFILE,
            yfinance_client.SOURCE_YFINANCE,
            base_data,
            snapshot.profile.codes,
        )

    return market_data.MarketSnapshot(
        symbol=snapshot.symbol,
        quote=new_quote,
        profile=new_profile,
        metrics=new_metrics,
        vix=snapshot.vix,
    )


async def _run_basic_card(reply_fn, clients: Clients, ticker: str, reason: str, sink_market) -> None:
    """Envia la ficha basica de respaldo (S4b/S4c).

    NO consume tokens del limitador: el llamador ya consumio el de su mensaje.
    Sin ExplanationContext, teclado, ai_rewrite ni Gemini.
    T4 (sink_market=None o sin "snapshot"): obtiene datos frescos de mercado.
    """
    snapshot = sink_market.get("snapshot") if sink_market else None
    if snapshot is None:
        # T4 y degradacion: obtener datos frescos de mercado (D-SB-1 / S4c).
        if clients.market_data is None:
            market_svc = market_data.MarketDataService(finnhub_http=None, finnhub_api_key=None)
        else:
            market_svc = clients.market_data
        try:
            snapshot = await market_svc.fetch(
                ticker,
                budget=market_svc.new_budget(),
                fmp_fallbacks=market_data.build_fmp_fallbacks(
                    lambda symbol: fmp_client.get_quote(clients.fmp_http, clients.fmp_api_key, symbol),
                    lambda symbol: fmp_client.get_profile(clients.fmp_http, clients.fmp_api_key, symbol),
                ),
                blocks=_FUND_BLOCKS,
                extras=True,
            )
        except Exception as exc:  # noqa: BLE001 -- honesto, nunca texto de red ni traza
            logger.error(
                "Error obteniendo datos de mercado para ficha basica de %s %s",
                type(exc).__name__,
                sanitize_for_log(ticker),
            )
            await reply_fn(GENERIC_ERROR_MSG)
            return
    # --- Fallback yfinance (Iter-3, D-YF-2 / D-YF-6) ---
    # Si Finnhub+FMP no tienen precio, intentar yfinance como tercer nivel.
    if not _snapshot_has_price(snapshot):
        yf_snap = None
        try:
            yf_snap = yfinance_client.get_snapshot(ticker)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "yfinance fallback fallo para %s %s",
                type(exc).__name__,
                sanitize_for_log(ticker),
            )
        if yf_snap is not None:
            snapshot = _enrich_snapshot_with_yf(snapshot, yf_snap)

    name = clients.resolver.name_of(ticker) if clients.resolver is not None else None
    industry_sic = _get_industry_sic(clients, snapshot)
    try:
        card = basic_card.build_basic_card(ticker, name, snapshot, industry_sic, reason)
    except Exception as exc:  # noqa: BLE001 -- honesto, nunca texto de red ni traza
        logger.error(
            "Error armando la ficha basica para %s %s",
            type(exc).__name__,
            sanitize_for_log(ticker),
        )
        await reply_fn(GENERIC_ERROR_MSG)
        return
    if card.has_data:
        await reply_fn(card.text, parse_mode="Markdown")
    else:
        await reply_fn(card.text)


def _no_matches_text(resolution: symbol_resolver.Resolution, query: str) -> str:
    """Texto fijo de "nada encontrado" (4.9) segun las `notes` del resolver."""
    if symbol_resolver.NOTE_FINNHUB_DOWN in resolution.notes:
        return NO_MATCHES_BROAD_DOWN_MSG.format(query=query)
    if symbol_resolver.NOTE_FINNHUB_EMPTY in resolution.notes:
        return NO_MATCHES_US_MSG.format(query=query)
    if symbol_resolver.NOTE_FMP_LIMITADO in resolution.notes:
        return basic_card.NO_MATCHES_SEARCH_LIMITED_MSG.format(query=query)
    return NO_MATCHES_MSG.format(query=query)


def _annual_series(statements: list[dict], field: str) -> list[float]:
    """FMP devuelve los estados financieros con el año más reciente primero.
    Se invierte a orden cronológico (más antiguo → más reciente) para CAGR/pilares."""
    values = [s.get(field) for s in statements if s.get(field) is not None]
    return list(reversed(values))


async def sec_context(clients: "Clients", ticker: str, memo: dict) -> tuple[Optional[str], Optional[dict]]:
    """`(cik10, submissions)` de SEC EDGAR para `ticker`, una sola vez por
    consulta (`memo`). Mismos pasos y mismo mejor-esfuerzo que antes inline:
    sin User-Agent válido, sin CIK o con la SEC caída -> `(None, None)`/`(cik, None)`
    y cero ruido. La usan el 8-K y, con la capa de mercado, el sector SIC."""
    if "ctx" not in memo:
        cik10: Optional[str] = None
        submissions: Optional[dict] = None
        if clients.sec_edgar_user_agent:
            cik10 = await sec_edgar_client.get_cik_for_ticker(
                clients.sec_edgar_http, clients.sec_edgar_user_agent, ticker
            )
            if cik10:
                submissions = await sec_edgar_client.get_submissions(
                    clients.sec_edgar_http, clients.sec_edgar_user_agent, cik10
                )
        memo["ctx"] = (cik10, submissions)
    return memo["ctx"]


async def _peer_earnings_yield(
    clients: "Clients", peer: str, budget: Optional[finnhub_client.QueryBudget]
) -> Optional[dict]:
    """CA-29: `{"earningsYield": netIncome TTM / marketCap}` de un peer, con el
    TTM de EDGAR (solo proveedor `sec_edgar`: no gasta llamadas de FMP) y la
    capitalización de Finnhub `profile2`. `None` ante cualquier dato faltante
    (sin cobertura de la SEC, sin TTM, `marketCap` `None` o no positiva): el
    llamador cae al `key-metrics` de FMP, y `peers.py` lo cuenta `sin_dato`. Una
    utilidad TTM <= 0 devuelve un `earningsYield` <= 0 (`peers.py` lo marca
    `earnings_yield_no_positivo`)."""
    service = clients.fundamentals
    if service is None or clients.finnhub_http is None:
        return None
    try:
        result = await service.get(
            peer,
            quarters=VENTANA_TRIMESTRES_CORTO,
            skip_own_metrics=True,
            only=frozenset({"sec_edgar"}),
        )
    except Exception:  # noqa: BLE001 -- best-effort por peer: nunca rompe el análisis
        return None
    if result is None or result.source != "sec_edgar":
        return None
    ttm = rules.calculate_income_statement_ttm(result.income_q)
    if not ttm.disponible or ttm.net_income_ttm is None:
        return None
    try:
        reply = await finnhub_client.get_profile2(
            clients.finnhub_http, clients.finnhub_api_key, peer, budget=budget
        )
    except finnhub_client.FinnhubError:
        return None
    cap = (reply.data or {}).get("marketCap")
    if not cap:  # `get_profile2` solo entrega `None` o un número positivo finito
        return None
    return {"earningsYield": ttm.net_income_ttm / cap}


async def fetch_and_analyze_parts(
    ticker: str,
    clients: Clients,
    perfil: str,
    *,
    escenario_elegido: str = "conservador",
    ventana_trimestres: int = VENTANA_TRIMESTRES_LARGO,
    explain_context_sink: Optional[dict] = None,
    use_short_summary: bool = False,
) -> list[str]:
    """Trae los datos de un ticker resuelto y arma la respuesta completa,
    devuelta como lista de secciones sin unir (`summary.build_summary_parts`)
    — permite a `_run_analysis` particionar en varios mensajes de Telegram
    sin cortar a mitad de sección (Decisión 16).

    `escenario_elegido`/`ventana_trimestres` (`SDD_eps_ttm_real.md`, ronda 2,
    Decisión #24): keyword-only con default retrocompatible — ningún
    llamador existente que use la firma posicional de 3 argumentos se rompe.
    `ventana_trimestres` es el `limit=` real de las llamadas trimestrales de
    income-statement/cash-flow-statement (Decisiones #8/#10); `escenario_elegido`
    solo llega hasta `summary.build_summary_parts` para presentación (resalta,
    no oculta, los 3 escenarios) — no cambia ningún cálculo.

    `explain_context_sink` (`SDD_explicaciones_interactivas_ollama.md`,
    Decisión de diseño #3, extendido por `SDD_menu_por_capas_explicaciones.md`
    Decisión de diseño #8): keyword-only opcional, mismo criterio
    retrocompatible que los 2 parámetros de arriba. Si se pasa un `dict`, se
    lo puebla in-place con los campos que `ExplanationContext` necesita —
    los mismos objetos ya calculados acá, no recalculados — para que
    `_run_analysis` arme el contexto de explicación sin que esta función
    cambie su tipo de retorno (`list[str]`, usado ampliamente por el resto
    de la suite y por `fetch_and_analyze`). Con el abort-check de datos
    insuficientes (más abajo) el sink queda sin poblar a propósito — no hay
    contexto útil que ofrecer en botones para un análisis que no se pudo
    completar.

    `use_short_summary` (`SDD_menu_por_capas_explicaciones.md`, Decisión de
    diseño #9): keyword-only, default `False` (comportamiento idéntico al
    de siempre — `summary.build_summary_parts`, el reporte completo). `True`
    solo cuando `_run_analysis` ya confirmó `gemini_config.enabled` — regla
    de no-regresión D3: sin Gemini habilitado, nunca se acorta el mensaje.
    """
    # F2b (SDD_fuentes_datos_gratuitas.md 3.8/4.1): con `clients.market_data`
    # (FINNHUB_API_KEY válida) cotización, perfil, beta, 52 semanas y VIX salen
    # de Finnhub/FRED con respaldo FMP por bloque y procedencia por bloque; sin
    # él, las 2 llamadas de siempre a FMP (mismo texto, mismo orden, mismo error).
    # D-SB-1: sink de mercado (None si el caller no paso un _AnalysisSink).
    _mkt = getattr(explain_context_sink, "market", None)
    sec_memo: dict = {}
    market_snapshot: Optional[market_data.MarketSnapshot] = None
    market_budget: Optional[finnhub_client.QueryBudget] = None
    if clients.market_data is not None:
        market_budget = clients.market_data.new_budget()
        market_snapshot = await clients.market_data.fetch(
            ticker,
            budget=market_budget,
            fmp_fallbacks=market_data.build_fmp_fallbacks(
                lambda symbol: fmp_client.get_quote(clients.fmp_http, clients.fmp_api_key, symbol),
                lambda symbol: fmp_client.get_profile(clients.fmp_http, clients.fmp_api_key, symbol),
            ),
        )
        # `sector`/`industry` desde la SEC (tabla SIC) solo si FMP no los dio: la
        # consulta a `submissions` (caché 1 h) se hace una vez y la reusa el 8-K.
        _, submissions = await sec_context(clients, ticker, sec_memo)
        composed = market_data.compose(
            market_snapshot,
            sic=(submissions or {}).get("sic"),
            sic_description=(submissions or {}).get("sicDescription"),
        )
        quote, profile = composed.quote, composed.profile
    else:
        quote = await fmp_client.get_quote(clients.fmp_http, clients.fmp_api_key, ticker)
        profile = await fmp_client.get_profile(clients.fmp_http, clients.fmp_api_key, ticker)

    # D-SB-1: poblar el sink de mercado con los datos crudos obtenidos arriba.
    if _mkt is not None:
        _mkt["quote"] = quote
        _mkt["profile"] = profile
        _mkt["snapshot"] = market_snapshot  # None si no hay capa de mercado

    # Estados financieros + key-metrics propios vía la cadena de proveedores
    # (SDD_fuentes_datos_gratuitas.md 4.2, F1b-0): sin `clients.fundamentals`
    # se arma una cadena solo-FMP equivalente al bloque inline anterior
    # (mismas llamadas, mismo orden, mismo manejo de errores). El abort-check
    # de abajo se mantiene aquí; `skip_own_metrics` evita pedir key-metrics
    # cuando quote/profile vienen vacíos, igual que antes.
    fundamentals_service = clients.fundamentals or fundamentals.FundamentalsService(
        [
            fmp_provider.FmpProvider(clients.fmp_http, clients.fmp_api_key),
            yfinance_provider.YFinanceProvider(),
        ]
    )
    try:
        fundamentals_result = await fundamentals_service.get(
            ticker, quarters=ventana_trimestres,
            skip_own_metrics=not quote or not profile,
        )
    except Exception as _exc:  # noqa: BLE001 -- D-SB-1: anota el error antes de relanzar
        if _mkt is not None:
            _mkt["abort_reason"] = None
            _mkt["fallback_codes"] = getattr(_exc, "fallback_codes", ())
        raise
    # D-YF4-8: todos los proveedores en la cadena cedieron (ninguno pudo servir).
    if fundamentals_result is None:
        if _mkt is not None:
            if not quote or not profile:
                _mkt["abort_reason"] = "sin_mercado"
                _mkt["fallback_codes"] = ()
            else:
                _mkt["abort_reason"] = "sin_estados"
                _mkt["fallback_codes"] = ()
        return [f"No pude obtener suficientes datos de {ticker} para analizarlo ahora mismo."]
    income_statements = fundamentals_result.income_statements
    income_statements_fuente = fundamentals_result.income_fuente
    cash_flows = fundamentals_result.cash_flows
    cash_flow_fuente = fundamentals_result.cash_fuente
    balance_sheets = fundamentals_result.balance_sheets
    balance_fuente = fundamentals_result.balance_fuente
    own_metrics = fundamentals_result.own_metrics
    # D-SB-1: marcar si los tres bloques de estados llegaron con datos.
    if _mkt is not None:
        _mkt["statements_ok"] = bool(income_statements and balance_sheets and cash_flows)

    income_ttm = rules.calculate_income_statement_ttm(fundamentals_result.income_q)
    # M-1: con fuente SEC un faltante de OCF/CapEx nunca se convierte en 0.
    strict_fcf = fundamentals_result.source == "sec_edgar"
    fcf_historial_trimestral = rules.build_fcf_historial(
        fundamentals_result.cash_q, strict=strict_fcf
    )
    fcf_ttm = rules.calculate_fcf_ttm(fcf_historial_trimestral)

    # Abort-check preservado en espíritu (Decisión #8): si tanto la
    # trimestral como el fallback anual de un endpoint fallan/vienen vacíos,
    # ese hueco de datos participa acá exactamente como participaba la
    # llamada anual única de antes de esta spec.
    if not quote or not profile or not income_statements or not balance_sheets or not cash_flows:
        # D-SB-1: anotar la causa del aborto en el sink antes de retornar.
        # S4b: distinguir sin_mercado (quote/profile vacios) de sin_estados
        # (mercado OK pero estados financieros vacios/incompletos).
        if _mkt is not None:
            if not quote or not profile:
                _mkt["abort_reason"] = "sin_mercado"
                _mkt["fallback_codes"] = ()
            else:
                _mkt["abort_reason"] = "sin_estados"
                _mkt["fallback_codes"] = tuple(fundamentals_result.fallback_codes)
        return [f"No pude obtener suficientes datos de {ticker} para analizarlo ahora mismo."]

    # VIX (Decisión #7) — best-effort, nunca bloquea el resto del análisis.
    if market_snapshot is not None:
        vix_quote = composed.vix_quote  # FRED `VIXCLS` (CA-26): jamás FMP
    else:
        try:
            vix_quote = await fmp_client.get_quote(
                clients.fmp_http, clients.fmp_api_key, market_context.VIX_SYMBOL
            )
        except fmp_client.FMPError:
            vix_quote = None

    company_name = profile.get("companyName", ticker)
    sector = profile.get("sector", "")
    beta = profile.get("beta") or 1.0
    precio_actual = quote.get("price") or profile.get("price")
    market_cap = quote.get("marketCap") or profile.get("marketCap")

    latest_balance = balance_sheets[0]
    current_assets = latest_balance.get("totalCurrentAssets")
    current_liabilities = latest_balance.get("totalCurrentLiabilities")

    # eps_ttm/revenue/cost_of_revenue/shares_outstanding/wacc_inputs/
    # historiales — TTM real cuando la fuente trimestral está disponible
    # (Decisión #10/#11: P/S y el Kd del WACC necesitan base TTM, no un solo
    # trimestre, para no distorsionarse ~4x), fallback anual idéntico al
    # comportamiento de antes de esta spec en caso contrario.
    if income_statements_fuente == rules.DATOS_FUENTE_TRIMESTRAL:
        eps_ttm = income_ttm.net_income_ttm / income_ttm.shares_outstanding_reciente
        revenue = income_ttm.revenue_ttm
        cost_of_revenue = income_ttm.cost_of_revenue_ttm
        shares_outstanding = income_ttm.shares_outstanding_reciente
        wacc_interest_expense = income_ttm.interest_expense_ttm
        wacc_income_tax_expense = income_ttm.income_tax_expense_ttm
        wacc_income_before_tax = income_ttm.income_before_tax_ttm
        # Spec Patch [Iter-4], Decisión #29/#30 — TTM rolling, no trimestres
        # sueltos. Solo cambia esta rama; la rama `else` de abajo (anual
        # fallback, sin cambios) ya usa cifras anuales completas, no
        # necesita este tratamiento.
        eps_historial = rules.build_ttm_historial(
            income_statements, "eps"
        ) or rules.build_ttm_historial(income_statements, "netIncome")
        revenue_historial = _annual_series(income_statements, "revenue")
        net_income_historial = _annual_series(income_statements, "netIncome")
        periodos_por_anio_eps = 4  # SIN CAMBIOS — ver justificación abajo
    else:
        latest_income = income_statements[0]
        net_income = latest_income.get("netIncome")
        shares_outstanding = latest_income.get("weightedAverageShsOutDil") or latest_income.get(
            "weightedAverageShsOut"
        )
        eps_ttm = rules.calculate_eps(net_income, shares_outstanding)
        if eps_ttm is None:
            eps_ttm = latest_income.get("eps")
        revenue = latest_income.get("revenue")
        cost_of_revenue = latest_income.get("costOfRevenue")
        # 4.10 pt 2 (D-20): un `interestExpense` ausente (`None`) es N/D, no 0:
        # con deuda > 0 el WACC queda `None` (`wacc_no_calculable`). Un 0
        # reportado explícitamente sigue siendo 0 válido.
        wacc_interest_expense = latest_income.get("interestExpense")
        wacc_income_tax_expense = latest_income.get("incomeTaxExpense") or 0.0
        wacc_income_before_tax = latest_income.get("incomeBeforeTax") or 0.0
        eps_historial = _annual_series(income_statements, "eps") or _annual_series(
            income_statements, "netIncome"
        )
        revenue_historial = _annual_series(income_statements, "revenue")
        net_income_historial = _annual_series(income_statements, "netIncome")
        periodos_por_anio_eps = 1

    if cash_flow_fuente == rules.DATOS_FUENTE_TRIMESTRAL:
        fcf_historial = fcf_historial_trimestral
        fcf_base = fcf_ttm
        periodos_por_anio_fcf = 4
    else:
        fcf_historial = rules.build_fcf_historial(cash_flows, strict=strict_fcf)
        fcf_base = None
        periodos_por_anio_fcf = 1

    gross_margin = rules.calculate_gross_margin(revenue, cost_of_revenue)
    liquidity = rules.calculate_liquidity_ratio(current_assets, current_liabilities)
    per_result = rules.calculate_per(precio_actual, eps_ttm)
    # Con la capa de mercado la capitalización puede ser N/D (moneda no USD o
    # incoherente con precio x acciones, CS-27): P/S queda N/D, nunca un crash.
    ps = rules.calculate_ps(market_cap, revenue) if market_cap is not None else None

    # Peers (Decisión #9, PER derivado de key-metrics anual — key-metrics-ttm
    # es un endpoint de pago en el plan gratuito actual de FMP, ver peers.py)
    peers_ey_bot: set[str] = set()  # peers cuyo earningsYield calculó el bot (CA-29)

    async def _get_fmp_metrics_for_peer(peer_ticker: str) -> Optional[dict]:
        try:
            data = await fmp_client.get_key_metrics(
                clients.fmp_http, clients.fmp_api_key, peer_ticker, limit=1
            )
        except fmp_client.FMPError:
            return None
        return data[0] if data else None

    async def _get_metrics_for_peer(peer_ticker: str) -> Optional[dict]:
        if market_snapshot is None:
            return await _get_fmp_metrics_for_peer(peer_ticker)
        # CA-29: `earningsYield = netIncome TTM (EDGAR) / marketCap (Finnhub)`;
        # si no se puede armar, el respaldo es el `key-metrics` de FMP de siempre.
        own = (
            await _peer_earnings_yield(clients, peer_ticker, market_budget)
            if clients.now() - peers_started <= PEERS_DEADLINE_SECONDS
            else None  # deadline global superado: directo a FMP, sin descargar companyfacts
        )
        if own is not None:
            peers_ey_bot.add(peer_ticker)
            return own
        return await _get_fmp_metrics_for_peer(peer_ticker)

    # Peers dinámicos vía Finnhub (Parte 1, SDD_peers_dinamicos_y_eventos_
    # corporativos.md) — best-effort: si `clients.finnhub_api_key` no está
    # configurada, ni siquiera se intenta la llamada (mismo patrón que
    # treasury_client.get_treasury_yield con fred_api_key).
    async def _get_finnhub_peers(peer_ticker_query: str) -> list[str]:
        try:
            return await finnhub_client.get_peers(
                clients.finnhub_http, clients.finnhub_api_key, peer_ticker_query,
                grouping="subIndustry",
                # F2b: con la capa de mercado, peers comparte el kill-switch,
                # el límite de tasa y el presupuesto de Finnhub (401/402/403/429
                # abren el breaker; sigue siendo no fatal: `[]` -> lista fija).
                guarded=market_snapshot is not None,
                budget=market_budget,
            )
        except finnhub_client.FinnhubError:
            return []

    peers_started = clients.now()
    peer_result = await peers.get_peer_pe_average(
        get_peer_metrics_fn=_get_metrics_for_peer,
        sector=sector,
        own_ticker=ticker,
        get_dynamic_peers_fn=_get_finnhub_peers if clients.finnhub_api_key else None,
    )

    # Y (Decisión #7 revisada)
    treasury_source = None
    y_value = None
    try:
        treasury_result = await treasury_client.get_treasury_yield(
            clients.fred_http, clients.treasury_gov_http, clients.fred_api_key
        )
        y_value = treasury_result.y
        treasury_source = treasury_result.source
    except treasury_client.TreasuryError as exc:
        logger.warning("No se pudo obtener Y — %s", exc)

    # 4.10 pt 2 (D-20): la deuda total es `None` si falta CUALQUIERA de sus dos
    # componentes (nunca se asume 0); un componente reportado como 0 es válido.
    short_term_debt = latest_balance.get("shortTermDebt")
    long_term_debt = latest_balance.get("longTermDebt")
    wacc_total_debt = (
        short_term_debt + long_term_debt
        if short_term_debt is not None and long_term_debt is not None
        else None
    )
    wacc_inputs = {
        "interest_expense": wacc_interest_expense,
        "total_debt": wacc_total_debt,
        "income_tax_expense": wacc_income_tax_expense,
        "income_before_tax": wacc_income_before_tax,
        "beta": beta,
        "market_cap": market_cap or 0.0,
    }

    # Spec Patch Iter-3: 3 escenarios (Pesimista/Conservador/Optimista) de los
    # 3 modelos, reutilizando exactamente los mismos datos ya resueltos
    # arriba — ninguna llamada HTTP adicional. `scenarios.conservador` es
    # campo a campo idéntico a lo que devolvía `compute_valuation(...)` antes
    # de este patch (sigue existiendo sin cambios, pero ya no hace falta
    # llamarla aparte: sería recalcular lo mismo).
    #
    # `periodos_por_anio_eps`/`periodos_por_anio_fcf`/`fcf_base`
    # (`SDD_eps_ttm_real.md`, Decisión #13/#14): 4/4/FCF TTM cuando la fuente
    # respectiva es trimestral, 1/1/None (comportamiento anual de siempre)
    # en caso contrario — corrige el `n_años` del CAGR de Graham/DCF y ancla
    # la proyección del DCF en el FCF TTM en vez de un solo trimestre suelto.
    scenarios = valuation.compute_valuation_scenarios(
        eps_ttm=eps_ttm,
        eps_historial=eps_historial,
        peer_average=peer_result,
        fcf_historial=fcf_historial,
        y=y_value,
        wacc_inputs=wacc_inputs,
        shares_outstanding=shares_outstanding or 0.0,
        periodos_por_anio_eps=periodos_por_anio_eps,
        periodos_por_anio_fcf=periodos_por_anio_fcf,
        fcf_base=fcf_base,
    )
    conservador = scenarios.conservador

    pillars = rules.evaluate_pillars(
        revenue_historial=revenue_historial,
        net_income_historial=net_income_historial,
        liquidity=liquidity,
        barata=(
            precio_actual < conservador.valor_justo_total
            if conservador.valor_justo_total is not None
            else None
        ),
    )

    risk_fit_result = risk_fit.evaluate_risk_fit(beta, perfil)

    # Contexto de mercado (Spec Patch Iter-3, sección 6) — cero llamadas HTTP
    # nuevas: momentum usa campos ya presentes en `quote` (ya obtenido
    # arriba); la comparación con peers reutiliza `peer_result` (ya
    # calculado arriba para el modelo de Múltiplos).
    momentum_result = market_context.calculate_momentum(
        price=precio_actual or 0.0,
        year_high=quote.get("yearHigh"),
        year_low=quote.get("yearLow"),
        price_avg_50=quote.get("priceAvg50"),
        price_avg_200=quote.get("priceAvg200"),
    )
    peer_comparison_result = market_context.compare_to_peers(
        per_propio=per_result.per,
        per_minimo_peers=peer_result.per_minimo,
        per_promedio_peers=peer_result.per_promedio,
        per_maximo_peers=peer_result.per_maximo,
        peers_usados=peer_result.peers_usados,
        peers_pe=peer_result.peers_pe,
        peers_no_usados=peer_result.peers_no_usados,
        fuente_peers=peer_result.fuente_peers,
    )

    # Eventos corporativos vía SEC EDGAR (Parte 2, SDD_peers_dinamicos_y_
    # eventos_corporativos.md) — best-effort, deliberadamente no participa
    # del abort-check de arriba (mismo principio que own_metrics/VIX): si
    # SEC EDGAR falla, no responde, o el ticker no tiene CIK, el resto del
    # análisis sigue exactamente igual, la sección se omite sin ruido. Si
    # `sec_edgar_user_agent` no está configurada, cero llamadas de red.
    corporate_events_list: list[dict] = []
    if clients.sec_edgar_user_agent:
        cik10, submissions = await sec_context(clients, ticker, sec_memo)
        events = corporate_events.extract_relevant_8k_events(submissions, cik10)
        corporate_events_list = [
            {"filing_date": e.filing_date, "labels": e.labels, "filing_url": e.filing_url}
            for e in events
        ]

    ratios_dict = {
        "ratio_liquidez": liquidity.ratio_liquidez,
        "liquidez_sin_pasivos_circulantes": liquidity.liquidez_sin_pasivos_circulantes,
        "margen_bruto": gross_margin,
        "per": per_result.per,
        "per_no_aplicable": per_result.per_no_aplicable,
        "ps": ps,
        # 3 flags de fuente independientes (Decisión #10/#16) — nunca 1 solo
        # agregado, cada endpoint decide su propia fuente sin afectar a los
        # otros 2.
        "income_statements_fuente": income_statements_fuente,
        "cash_flow_fuente": cash_flow_fuente,
        "balance_fuente": balance_fuente,
    }
    pillars_dict = {
        "ingresos_crecientes": pillars.ingresos_crecientes,
        "utilidades_crecientes": pillars.utilidades_crecientes,
        "deuda_controlada": pillars.deuda_controlada,
        "precio_razonable": pillars.precio_razonable,
    }
    risk_fit_dict = {
        "encaja": risk_fit_result.encaja,
        "perfil": risk_fit_result.perfil,
        "beta": risk_fit_result.beta,
        "etiqueta_activo": risk_fit_result.etiqueta_activo,
    }
    momentum_dict = {
        "pct_vs_year_high": momentum_result.pct_vs_year_high,
        "pct_vs_year_low": momentum_result.pct_vs_year_low,
        "pct_vs_avg_50": momentum_result.pct_vs_avg_50,
        "pct_vs_avg_200": momentum_result.pct_vs_avg_200,
        "etiqueta": momentum_result.etiqueta,
    }
    peer_comparison_dict = {
        "per_propio": peer_comparison_result.per_propio,
        "per_minimo_peers": peer_comparison_result.per_minimo_peers,
        "per_promedio_peers": peer_comparison_result.per_promedio_peers,
        "per_maximo_peers": peer_comparison_result.per_maximo_peers,
        "peers_usados": peer_comparison_result.peers_usados,
        "posicion": peer_comparison_result.posicion,
        "motivo_no_comparable": peer_comparison_result.motivo_no_comparable,
        "peers_pe": peer_comparison_result.peers_pe,
        "peers_no_usados": peer_comparison_result.peers_no_usados,
        "fuente_peers": peer_comparison_result.fuente_peers,
    }

    extras_result = rules.extract_key_metrics_extras(own_metrics)
    extras_dict = {
        "roe": extras_result.roe,
        "debt_to_equity": extras_result.debt_to_equity,
        "net_debt_to_ebitda": extras_result.net_debt_to_ebitda,
        "dividend_yield": extras_result.dividend_yield,
        "payout_ratio": extras_result.payout_ratio,
    }
    market_provenance = (
        {**composed.provenance, "peers_ey_bot": bool(peers_ey_bot)}
        if market_snapshot is not None
        else None
    )
    vix_result = market_context.extract_vix_context(vix_quote)
    vix_dict = {"valor": vix_result.valor, "disponible": vix_result.disponible}

    if explain_context_sink is not None:
        # SDD_explicaciones_interactivas_ollama.md, Decisión de diseño #3,
        # extendido por SDD_menu_por_capas_explicaciones.md Decisión de
        # diseño #8 — los mismos objetos ya calculados arriba, nunca
        # recalculados. `peers_note` se saca acá (mismo cálculo que
        # `summary._build_peers_note` haría internamente) para que el leaf
        # determinístico `inf` lo reuse sin recalcular.
        explain_context_sink.update(
            company_name=company_name,
            escenario_elegido=escenario_elegido,
            precio_actual=precio_actual or 0.0,
            scenarios=scenarios.as_dict(),
            pillars=pillars_dict,
            # `pillars.precio_razonable` ES la clasificación "barata"/"cara"
            # (rules.evaluate_pillars la refleja verbatim) -- mismo valor,
            # no recalculado.
            veredicto_barata=pillars.precio_razonable,
            ratios=ratios_dict,
            risk_fit=risk_fit_dict,
            momentum=momentum_dict,
            peer_comparison=peer_comparison_dict,
            extras=extras_dict,
            vix=vix_dict,
            corporate_events=corporate_events_list,
            treasury_source=treasury_source,
            balance_sheet_fuente=balance_fuente,
            income_statement_fuente=income_statements_fuente,
            cash_flow_fuente=cash_flow_fuente,
            peers_note=summary._build_peers_note(peer_comparison_dict["fuente_peers"]),
            # SDD_explicacion_paso_a_paso.md, Decisión de diseño #3 — los
            # ~15 campos nuevos para el bloque "🧮 Cuenta" de "paso a paso":
            # todos ya calculados como locales arriba, cero llamada HTTP
            # nueva.
            eps_ttm=eps_ttm,
            y_value=y_value,
            current_assets=current_assets,
            current_liabilities=current_liabilities,
            revenue=revenue,
            cost_of_revenue=cost_of_revenue,
            market_cap=market_cap,
            revenue_reciente=revenue_historial[-1] if revenue_historial else None,
            revenue_antiguo=revenue_historial[0] if revenue_historial else None,
            net_income_reciente=net_income_historial[-1] if net_income_historial else None,
            net_income_antiguo=net_income_historial[0] if net_income_historial else None,
            year_high=quote.get("yearHigh"),
            year_low=quote.get("yearLow"),
            price_avg_50=quote.get("priceAvg50"),
            price_avg_200=quote.get("priceAvg200"),
            # Procedencia para el botón `inf` (F2b): enums cerrados ya validados;
            # no viajan a Gemini (los payloads se arman por lista cerrada).
            source=fundamentals_result.source,
            fallback_codes=fundamentals_result.fallback_codes,
            market_provenance=market_provenance,
            # D-IT5-4: series históricas para la gráfica de tendencia.
            # Las etiquetas usan str(s.get("date") or "")[:4] (S-IT5-5).
            chart_revenue_series=revenue_historial,
            chart_eps_series=eps_historial,
            chart_fcf_series=fcf_historial,
            chart_labels=[str(s.get("date") or "")[:4] for s in income_statements],
        )

    if use_short_summary:
        # SDD_menu_por_capas_explicaciones.md, Decisión de diseño #9 — solo
        # se llega acá con Gemini habilitado (regla de no-regresión D3, ver
        # `_run_analysis`). Ningún dato nuevo: mismos dicts ya calculados
        # arriba, versión corta del mensaje.
        return summary.build_summary_parts_short(
            ticker=ticker,
            company_name=company_name,
            precio_actual=precio_actual or 0.0,
            pillars=pillars_dict,
            risk_fit=risk_fit_dict,
            scenarios=scenarios.as_dict(),
            escenario_elegido=escenario_elegido,
        )

    return summary.build_summary_parts(
        ticker=ticker,
        company_name=company_name,
        precio_actual=precio_actual or 0.0,
        ratios=ratios_dict,
        pillars=pillars_dict,
        scenarios=scenarios.as_dict(),
        n_peers_validos=len(peer_result.peers_usados),
        momentum=momentum_dict,
        peer_comparison=peer_comparison_dict,
        risk_fit=risk_fit_dict,
        treasury_source=treasury_source,
        extras=extras_dict,
        vix=vix_dict,
        corporate_events=corporate_events_list,
        escenario_elegido=escenario_elegido,
        balance_sheet_fuente=balance_fuente,
        income_statement_fuente=income_statements_fuente,
        cash_flow_fuente=cash_flow_fuente,
        eps_ttm=eps_ttm,
        y_value=y_value,
        # Procedencia (CA-23, 4.10 pt 6): enum cerrado + códigos de respaldo.
        # Los avisos de deuda/intereses ausentes se derivan de `None` + `source`
        # dentro de `summary` (nada nuevo en `FundamentalsResult`).
        source=fundamentals_result.source,
        fallback_codes=fundamentals_result.fallback_codes,
        deuda_ausente=wacc_total_debt is None,
        deuda_ausente_fmp=(
            fundamentals_result.source != "sec_edgar" and wacc_total_debt is None
        ),
        intereses_ausentes=(
            wacc_interest_expense is None
            and wacc_total_debt is not None
            and wacc_total_debt > 0
        ),
        beta_por_defecto=not profile.get("beta"),
        market_provenance=market_provenance,
    )


async def fetch_and_analyze(ticker: str, clients: Clients, perfil: str) -> str:
    """Wrapper de compatibilidad — todo lo que hoy llama `fetch_and_analyze`
    sigue recibiendo el mismo `str` (mismo patrón que
    `summary.build_summary`/`summary.build_summary_parts`, Decisión 16.1)."""
    return "\n\n".join(await fetch_and_analyze_parts(ticker, clients, perfil))


def _split_oversized_part(part: str, limit: int) -> list[str]:
    """Parte una sección que por sí sola supera `limit`, probando cortes
    cada vez más finos: párrafo ("\\n\\n") -> línea ("\\n") -> oración
    (". ") -> corte duro con marcador visible + log. Nunca corta a mitad de
    palabra salvo el último recurso absoluto (Decisión 18)."""
    for separator in ("\n\n", "\n", ". "):
        pieces = part.split(separator)
        if len(pieces) > 1:
            chunks, current = [], ""
            for piece in pieces:
                candidate = current + (separator if current else "") + piece
                if len(candidate) > limit and current:
                    chunks.append(current)
                    current = piece
                else:
                    current = candidate
            if current:
                chunks.append(current)
            if all(len(c) <= limit for c in chunks):
                return chunks
    # Último recurso: no debería llegar acá con el contenido actual del
    # proyecto. Corte duro + marcador visible + log explícito (Decisión 19:
    # nunca perder contenido en silencio).
    logger.error(
        "Sección individual de %d caracteres no se pudo partir por párrafo/"
        "línea/oración dentro del límite de Telegram — corte duro aplicado. "
        "Texto completo:\n%s", len(part), part,
    )
    marker = "\n\n⚠️ _[recortado por límite de Telegram — ver logs]_"
    return [part[: limit - len(marker)] + marker]


def chunk_for_telegram(
    parts: list[str], limit: int = TELEGRAM_MESSAGE_LIMIT
) -> list[str]:
    """Empaqueta `parts` (las secciones de summary.build_summary_parts) en
    la menor cantidad de mensajes de Telegram posible, sin superar `limit`
    caracteres por mensaje. Nunca corta el contenido de una sección salvo
    que una sección sola ya supere `limit` (Decisión 18). Determinístico,
    sin I/O, sin conocimiento de python-telegram-bot."""
    budget = limit - _CONTINUATION_PREFIX_RESERVE
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        if current:
            chunks.append("\n\n".join(current))

    for part in parts:
        if len(part) > budget:
            flush()
            current, current_len = [], 0
            chunks.extend(_split_oversized_part(part, budget))
            continue
        added_len = len(part) + (2 if current else 0)  # "\n\n" entre partes
        if current_len + added_len > budget:
            flush()
            current, current_len = [part], len(part)
        else:
            current.append(part)
            current_len += added_len
    flush()
    return chunks or [""]


def _with_continuation_prefixes(chunks: list[str]) -> list[str]:
    """Antepone el prefijo de continuación (Decisión 17.1) a los chunks 2..N.
    No-op si hay 1 solo chunk (caso de hoy)."""
    if len(chunks) <= 1:
        return chunks
    n = len(chunks)
    return [
        chunk if i == 1 else _CONTINUATION_PREFIX.format(i=i, n=n) + chunk
        for i, chunk in enumerate(chunks, start=1)
    ]


def _hard_truncate_with_marker(parts: list[str]) -> str:
    """Red de seguridad de último recurso (Decisión 19): un fallo inesperado
    de `chunk_for_telegram` en sí (bug propio, no un fallo de Telegram) nunca
    debe tumbar `_run_analysis` — se entrega un único mensaje truncado, con
    el contenido completo logueado antes de truncar."""
    full = "\n\n".join(parts)
    logger.error(
        "chunk_for_telegram falló de forma inesperada (%d caracteres, %d "
        "secciones) — se entrega un único mensaje truncado como último "
        "recurso. Texto completo:\n%s", len(full), len(parts), full,
    )
    marker = "\n\n⚠️ _[mensaje recortado por un error interno — el análisis completo quedó en los logs]_"
    return full[: TELEGRAM_MESSAGE_LIMIT - len(marker)] + marker


async def _deliver_all(
    reply_fn, first_msg, remaining_or_all, ticker, *, last_reply_markup=None, **kwargs
) -> None:
    """Entrega los chunks restantes. Si `first_msg` es `None`,
    `remaining_or_all` incluye el chunk 0 y se manda por `reply_fn` (mismo
    comportamiento que hoy cuando no hay `loading_msg`); el resto se manda
    con `.chat.send_message` sobre el `Message` que devuelve esa primera
    llamada.

    `last_reply_markup` (`SDD_explicaciones_interactivas_ollama.md`,
    Decisión de diseño #1) — opcional, default `None` sin efecto en las
    llamadas intermedias: si se pasa, se adjunta ÚNICAMENTE al último chunk
    efectivamente entregado dentro de esta función (nunca a los anteriores)."""
    chunks = remaining_or_all
    if first_msg is None:
        first_kwargs = dict(kwargs)
        if len(chunks) == 1 and last_reply_markup is not None:
            first_kwargs["reply_markup"] = last_reply_markup
        try:
            first_msg = await reply_fn(chunks[0], **first_kwargs)
        except TelegramError as exc:
            # Fix urgente 2026-09-04 (incidente real ADBE): este `reply_fn`
            # es el intento de ENTREGA del análisis completo — si falla acá
            # (el mismo `chunks[0]` que ya había fallado como edición del
            # mensaje de carga, o cualquier otro motivo), antes la excepción
            # subía sin capturar hasta el error handler global y el usuario
            # se quedaba mirando "🔄 Cargando..." sin ninguna respuesta.
            # Último recurso: un intento de `reply_fn` con el aviso
            # genérico, SIN los `kwargs` originales (nunca `parse_mode`, por
            # si el motivo del fallo fue justamente un Markdown roto) — si
            # también falla, se loguea a WARNING y se descarta en silencio,
            # nunca puede tumbar `_run_analysis` por segunda vez.
            logger.error(
                "No se pudo entregar el mensaje final del análisis de %s — "
                "se le avisa al usuario con un mensaje genérico: %s", ticker, exc,
            )
            try:
                await reply_fn(GENERIC_ERROR_MSG)
            except TelegramError:
                logger.warning(
                    "Tampoco se pudo avisarle al usuario con el mensaje "
                    "genérico para %s", ticker, exc_info=True,
                )
            return
        chunks = chunks[1:]
    total = len(chunks)
    for idx, chunk in enumerate(chunks):
        try:
            chunk_kwargs = dict(kwargs)
            if idx == total - 1 and last_reply_markup is not None:
                chunk_kwargs["reply_markup"] = last_reply_markup
            await first_msg.chat.send_message(chunk, **chunk_kwargs)
        except TelegramError as exc:
            logger.error(
                "No se pudo enviar la parte %d del análisis de %s — esa parte no "
                "llegó a Telegram: %s", idx + 2, ticker, exc,
            )


async def _ask_escenario(reply_fn, ticker: str) -> None:
    """Primer paso del flujo interactivo (`SDD_eps_ttm_real.md`, ronda 2,
    Decisión #20): pregunta el escenario de Valor Justo. `reply_fn` es
    `update.message.reply_text` (primer mensaje del bot) o
    `query.edit_message_text` (si venía de una desambiguación `tk:`) —
    ambos comparten la firma `(text, reply_markup=...)`."""
    buttons = [
        [
            InlineKeyboardButton(
                _ESCENARIO_BUTTON_LABELS[escenario],
                callback_data=f"esc:{ticker}:{escenario}",
            )
        ]
        for escenario in ESCENARIOS_VALIDOS
    ]
    await reply_fn(ASK_ESCENARIO_MSG, reply_markup=InlineKeyboardMarkup(buttons))


async def _ask_ventana(reply_fn, ticker: str, escenario: str) -> None:
    """Segundo paso del flujo interactivo (Decisión #20): pregunta la
    ventana de historial (12 = 3 años, 20 = 5 años)."""
    buttons = [
        [
            InlineKeyboardButton(
                _VENTANA_BUTTON_LABELS[VENTANA_TRIMESTRES_CORTO],
                callback_data=f"vent:{ticker}:{escenario}:{VENTANA_TRIMESTRES_CORTO}",
            )
        ],
        [
            InlineKeyboardButton(
                _VENTANA_BUTTON_LABELS[VENTANA_TRIMESTRES_LARGO],
                callback_data=f"vent:{ticker}:{escenario}:{VENTANA_TRIMESTRES_LARGO}",
            )
        ],
    ]
    await reply_fn(ASK_VENTANA_MSG, reply_markup=InlineKeyboardMarkup(buttons))


def _maybe_generate_chart(sink: dict, ticker: str) -> Optional[bytes]:
    """D-IT5-4: genera el PNG de tendencia a partir del sink.  Retorna None
    si el feature flag está apagado, si faltan las series o si ocurre
    cualquier excepción (incluyendo ValueError para series vacías).  Nunca
    propaga excepciones al llamador."""
    if not sink.get("charts_enabled"):
        return None
    try:
        from investbot import charts  # import local: si matplotlib no está, falla aquí
        labels = sink.get("chart_labels") or []
        revenue = sink.get("chart_revenue_series") or []
        eps_series = sink.get("chart_eps_series") or []
        fcf_series = sink.get("chart_fcf_series") or []
        if not labels:
            return None
        return charts.generate_trend_chart(
            ticker=ticker,
            labels=labels,
            revenue=revenue,
            eps=eps_series,
            fcf=fcf_series,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "No se pudo generar el chart para %s: %s", sanitize_for_log(ticker), exc
        )
        return None


def build_query_handlers(
    get_conn: Callable[[], sqlite3.Connection],
    clients: Clients,
    rate_limiter,
    explanation_store: Optional[ai_explain.ExplanationContextStore] = None,
) -> list:
    """Devuelve los handlers de texto libre + los 3 callbacks encadenados
    (`tk:` desambiguación → `esc:` escenario → `vent:` ventana, Decisión #19
    — diseño stateless, todo el estado viaja en `callback_data`).

    `explanation_store` (`SDD_explicaciones_interactivas_ollama.md`,
    Decisión de diseño #3): keyword-only opcional con default `None` — mismo
    criterio retrocompatible que `gemini_http`/`gemini_config` en `Clients`,
    para no romper los call-sites existentes de este builder. En producción,
    `bot.py::build_application` siempre pasa la MISMA instancia ya
    compartida con `ai_explain.build_explain_handler`; sin ella, se
    construye una local (solo relevante para tests que no ejercitan el
    wiring de botones de explicación)."""
    explanation_store = explanation_store or ai_explain.ExplanationContextStore()

    async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        conn = get_conn()
        try:
            db.init_db(conn)
            profile = db.get_risk_profile(conn)
        finally:
            conn.close()

        if profile is None:
            await update.message.reply_text(NO_ONBOARDING_MSG)
            return

        raw_text = update.message.text or ""
        normalized = normalize_query(raw_text)
        if normalized is None:
            await update.message.reply_text(INPUT_TOO_LONG_MSG)
            return

        chat_key = str(update.effective_chat.id)
        if not rate_limiter.allow(chat_key):
            await update.message.reply_text(RATE_LIMITED_MSG)
            return

        logger.info("Consulta recibida: %s", sanitize_for_log(normalized))

        resolution = await _resolver_for(clients).resolve(normalized)
        if resolution.status == "error":
            await update.message.reply_text(resolution.message)
            return
        if resolution.status == "none":
            await update.message.reply_text(_no_matches_text(resolution, normalized))
            return
        if resolution.status == "choices":
            # `build_button` ya validó el símbolo aguas arriba (select_*): nunca None.
            buttons = []
            for candidate in resolution.candidates:
                label, callback = symbol_resolver.build_button(
                    candidate.symbol, candidate.name, candidate.kind
                )
                buttons.append([InlineKeyboardButton(label, callback_data=callback)])
            await update.message.reply_text(
                CHOICES_MSG, reply_markup=InlineKeyboardMarkup(buttons)
            )
            return
        resolved = resolution.candidates[0].symbol
        if await _is_fund(clients, resolved):
            # 4.7 / D-SB-1: un fondo no tiene escenario ni historial; el token de
            # este mensaje ya se consumio arriba (la ficha no consume otro). Con
            # market_data=None se crea un servicio efimero en _run_fund_card.
            await _run_fund_card(update.message.reply_text, clients, resolved)
            return

        # S4c T4: forma sin confirmacion de busqueda → ficha basica directa.
        # El token ya se consumio arriba (1 token por mensaje, igual que T1-T3).
        if resolution.source == "form":
            await _run_basic_card(update.message.reply_text, clients, resolved, "sin_busqueda", None)
            return

        # Ronda 2 (Decisión #19-24): ya no dispara el análisis directamente
        # — encadena a la pregunta de escenario. `perfil` no se necesita acá
        # (se re-consulta desde `db` recién en el paso final, `handle_ventana`).
        await _ask_escenario(update.message.reply_text, resolved)

    async def handle_disambiguation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()

        # Nice-to-have de `security` (no bloqueante, implementado igual):
        # mismo choke-point de rate-limit que `handle_text`/`_run_analysis`,
        # cerrando el gap pre-existente de `tk:` (que antes de esto no
        # chequeaba rate-limit en absoluto).
        chat_key = str(update.effective_chat.id)
        if not rate_limiter.allow(chat_key):
            await query.edit_message_text(RATE_LIMITED_MSG)
            return

        parts = query.data.split(":", 1)
        ticker_raw = parts[1] if len(parts) == 2 else ""
        ticker = _parse_ticker_from_callback(ticker_raw)
        if ticker is None:
            logger.warning(
                "callback_data de tk: con ticker inválido: %s",
                sanitize_for_log(ticker_raw),
            )
            await query.edit_message_text(INVALID_BUTTON_MSG)
            return

        # Ronda 2: encadena a la pregunta de escenario editando el mismo
        # mensaje, en vez de disparar el análisis directamente.
        # El tipo no viaja en `callback_data` (stateless): un fondo salta la pregunta.
        if await _is_fund(clients, ticker):
            await _run_fund_card(query.edit_message_text, clients, ticker)
            return
        await _ask_escenario(query.edit_message_text, ticker)

    async def handle_escenario(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()

        # Mismo nice-to-have que `handle_disambiguation` arriba — no
        # bloqueante según `security`, pero barato de cerrar del todo ahora
        # que `tk:` ya lo tiene.
        chat_key = str(update.effective_chat.id)
        if not rate_limiter.allow(chat_key):
            await query.edit_message_text(RATE_LIMITED_MSG)
            return

        parts = query.data.split(":")
        if len(parts) != 3:
            logger.warning(
                "callback_data de esc: malformado (%d partes, esperaba 3)", len(parts)
            )
            await query.edit_message_text(INVALID_BUTTON_MSG)
            return

        _, ticker_raw, escenario = parts
        ticker = _parse_ticker_from_callback(ticker_raw)
        if ticker is None or escenario not in ESCENARIOS_VALIDOS:
            logger.warning(
                "callback_data de esc: inválido (ticker=%s escenario=%s)",
                sanitize_for_log(ticker_raw), sanitize_for_log(escenario),
            )
            await query.edit_message_text(INVALID_BUTTON_MSG)
            return

        await _ask_ventana(query.edit_message_text, ticker, escenario)

    async def handle_ventana(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        parts = query.data.split(":")
        if len(parts) != 4:
            logger.warning(
                "callback_data de vent: malformado (%d partes, esperaba 4)", len(parts)
            )
            await query.edit_message_text(INVALID_BUTTON_MSG)
            return

        _, ticker_raw, escenario, n_raw = parts
        ticker = _parse_ticker_from_callback(ticker_raw)
        ventana = _VENTANAS_VALIDAS.get(n_raw)
        if ticker is None or escenario not in ESCENARIOS_VALIDOS or ventana is None:
            logger.warning(
                "callback_data de vent: inválido (ticker=%s escenario=%s n=%s)",
                sanitize_for_log(ticker_raw), sanitize_for_log(escenario),
                sanitize_for_log(n_raw),
            )
            await query.edit_message_text(INVALID_BUTTON_MSG)
            return

        # `perfil` se re-consulta acá, nunca cacheado de un paso anterior
        # (mismo criterio que `handle_disambiguation` ya aplicaba antes de
        # esta spec).
        conn = get_conn()
        try:
            db.init_db(conn)
            profile = db.get_risk_profile(conn)
        finally:
            conn.close()
        perfil = profile["perfil"] if profile is not None else "moderado"

        chat_id = str(update.effective_chat.id)
        # D-IT5-4: pasar reply_photo_fn para el chart (texto libre).
        _photo_fn = getattr(getattr(query, "message", None), "reply_photo", None)
        await _run_analysis(
            query.edit_message_text, ticker, perfil, chat_id,
            escenario_elegido=escenario, ventana_trimestres=ventana,
            reply_photo_fn=_photo_fn,
        )

    async def _run_analysis(
        reply_fn, ticker: str, perfil: str, chat_id: str, *,
        escenario_elegido: str = "conservador",
        ventana_trimestres: int = VENTANA_TRIMESTRES_LARGO,
        reply_photo_fn=None,
    ) -> None:
        # Hallazgo 1 de `security` (BLOQUEANTE): único choke-point compartido
        # por texto libre (vía la cadena tk:/esc:/vent:) y por cualquier
        # `vent:` viejo reutilizado — un botón `vent:` no puede re-disparar
        # un análisis completo (hasta 9 requests a FMP) sin límite.
        if not rate_limiter.allow(chat_id):
            await reply_fn(RATE_LIMITED_MSG)
            return

        # Red de seguridad (esc:/vent: forjados o viejos): un fondo nunca recibe el
        # analisis de empresa. Reusa el token ya consumido arriba.
        if await _is_fund(clients, ticker):
            await _run_fund_card(reply_fn, clients, ticker)
            return

        loading_msg = None
        try:
            loading_msg = await reply_fn(LOADING_MSG.format(ticker=ticker))
        except TelegramError as exc:
            logger.warning(
                "No se pudo enviar el mensaje de carga para %s — %s",
                sanitize_for_log(ticker), exc,
            )

        # SDD_migracion_gemini.md (3.6) — `gemini_config.enabled` (key válida)
        # gobierna el mensaje corto y los botones; `gemini_config.rewrite_enabled`
        # gobierna SOLO la reescritura (`rewrite_parts` es un no-op inmediato,
        # sin latencia ni llamadas HTTP, si está apagado). Se calcula ACÁ
        # (antes de `fetch_and_analyze_parts`) porque
        # `SDD_menu_por_capas_explicaciones.md` Decisión de diseño #9 necesita
        # el flag para decidir si arma el mensaje corto o el reporte completo
        # — regla de no-regresión D3.
        gemini_config = clients.gemini_config or gemini_client.GeminiConfig()

        keyboard = None
        try:
            explain_context_sink = _AnalysisSink()
            parts = await fetch_and_analyze_parts(
                ticker, clients, perfil,
                escenario_elegido=escenario_elegido,
                ventana_trimestres=ventana_trimestres,
                explain_context_sink=explain_context_sink,
                use_short_summary=gemini_config.enabled,
            )
        except fmp_client.FMPSymbolPremiumError:
            # T1 (S4b): 402 premium — motivo sin_estados por tipo de excepcion.
            # str(exc) no llega al usuario (CS-SB-6).
            _t1_mkt = explain_context_sink.market
            _t1_snapshot = _t1_mkt.get("snapshot")
            _t1_name = clients.resolver.name_of(ticker) if clients.resolver is not None else None
            _t1_industry = _get_industry_sic(clients, _t1_snapshot)
            _t1_card = basic_card.build_basic_card(
                ticker, _t1_name, _t1_snapshot, _t1_industry, "sin_estados"
            )
            if _t1_card.has_data:
                final_parts, kwargs = [_t1_card.text], {"parse_mode": "Markdown"}
            else:
                final_parts, kwargs = [_t1_card.text], {}
        except fmp_client.FMPQuotaError:
            # T3 (S4b): 429 cupo agotado — motivo temporal.
            # str(exc) no llega al usuario (CS-SB-6).
            _t3_mkt = explain_context_sink.market
            _t3_snapshot = _t3_mkt.get("snapshot")
            _t3_name = clients.resolver.name_of(ticker) if clients.resolver is not None else None
            _t3_industry = _get_industry_sic(clients, _t3_snapshot)
            _t3_card = basic_card.build_basic_card(
                ticker, _t3_name, _t3_snapshot, _t3_industry, "temporal"
            )
            if _t3_card.has_data:
                final_parts, kwargs = [_t3_card.text], {"parse_mode": "Markdown"}
            else:
                final_parts, kwargs = [basic_card.QUOTA_MSG], {}
        except (fmp_client.FMPError, treasury_client.TreasuryError) as exc:
            final_parts, kwargs = [str(exc)], {}
        except Exception:
            # Hallazgo 2 de `security` (BLOQUEANTE): el ticker se sanea antes
            # de loguearse en los 2 puntos compartidos por texto/tk:/vent:.
            logger.exception("Error inesperado analizando %s", sanitize_for_log(ticker))
            final_parts, kwargs = [GENERIC_ERROR_MSG], {}
        else:
            # T2 (S4b): aborto con datos de mercado disponibles pero sin estados.
            # Se intercepta ANTES de ai_rewrite para no llamar a Gemini (CS-SB-5).
            _t2_abort = explain_context_sink.market.get("abort_reason")
            _t2_handled = False
            if _t2_abort == "sin_estados":
                _t2_snapshot = explain_context_sink.market.get("snapshot")
                _t2_name = (
                    clients.resolver.name_of(ticker) if clients.resolver is not None else None
                )
                _t2_industry = _get_industry_sic(clients, _t2_snapshot)
                _t2_fb = explain_context_sink.market.get("fallback_codes", ())
                _t2_transient = set(fundamentals.TRANSIENT_CODES) | {"cache_antiguo"}
                _t2_reason = "temporal" if set(_t2_fb) & _t2_transient else "sin_estados"
                _t2_card = basic_card.build_basic_card(
                    ticker, _t2_name, _t2_snapshot, _t2_industry, _t2_reason
                )
                if _t2_card.has_data:
                    final_parts = [_t2_card.text]
                    kwargs = {"parse_mode": "Markdown"}
                    _t2_handled = True
                # Sin has_data: sigue al mensaje legacy (ai_rewrite con el
                # mensaje de aborto existente — igual a HEAD sin S4b).

            if not _t2_handled:
                # Única llamada a `ai_rewrite`, solo en el camino exitoso (nunca
                # sobre los mensajes de error de 1 línea de los 2 `except` de
                # arriba). Se llama siempre: es no-op si `not rewrite_enabled`.
                outcome = await ai_rewrite.rewrite_parts(
                    parts, gemini_config, http_client=clients.gemini_http
                )
                # Línea de transparencia (3.7, 4 estados) SIEMPRE primera línea del
                # camino exitoso; refleja el estado real (con la feature apagada
                # nunca dice "no disponible"). Copia de
                # la lista para no mutar `outcome.parts`/`parts` compartidos con
                # otros llamadores (ej. tests que inspeccionan el original).
                final_parts = list(outcome.parts)
                final_parts[0] = (
                    f"{ai_rewrite.transparency_line(gemini_config, outcome.used_gemini)}\n\n{final_parts[0]}"
                )
                kwargs = {"parse_mode": "Markdown"}

            # Botones de explicación (Decisión de diseño #1/#3) — solo si la
            # feature está habilitada Y el análisis fue un éxito real (el
            # sink queda vacío en el camino de "no pude obtener suficientes
            # datos", que no lanza excepción pero tampoco tiene contexto
            # útil que ofrecer en botones).
            if not _t2_handled and gemini_config.enabled and explain_context_sink:
                explanation_context = ai_explain.ExplanationContext(
                    chat_id=int(chat_id),
                    kind="texto_libre",
                    ticker=ticker,
                    company_name=explain_context_sink["company_name"],
                    escenario_elegido=explain_context_sink["escenario_elegido"],
                    precio_actual=explain_context_sink["precio_actual"],
                    scenarios=explain_context_sink["scenarios"],
                    pillars=explain_context_sink["pillars"],
                    veredicto_barata=explain_context_sink["veredicto_barata"],
                    ratios=explain_context_sink["ratios"],
                    risk_fit=explain_context_sink["risk_fit"],
                    momentum=explain_context_sink["momentum"],
                    peer_comparison=explain_context_sink["peer_comparison"],
                    extras=explain_context_sink["extras"],
                    vix=explain_context_sink["vix"],
                    corporate_events=explain_context_sink["corporate_events"],
                    treasury_source=explain_context_sink["treasury_source"],
                    balance_sheet_fuente=explain_context_sink["balance_sheet_fuente"],
                    income_statement_fuente=explain_context_sink["income_statement_fuente"],
                    cash_flow_fuente=explain_context_sink["cash_flow_fuente"],
                    peers_note=explain_context_sink["peers_note"],
                    eps_ttm=explain_context_sink["eps_ttm"],
                    y_value=explain_context_sink["y_value"],
                    current_assets=explain_context_sink["current_assets"],
                    current_liabilities=explain_context_sink["current_liabilities"],
                    revenue=explain_context_sink["revenue"],
                    cost_of_revenue=explain_context_sink["cost_of_revenue"],
                    market_cap=explain_context_sink["market_cap"],
                    revenue_reciente=explain_context_sink["revenue_reciente"],
                    revenue_antiguo=explain_context_sink["revenue_antiguo"],
                    net_income_reciente=explain_context_sink["net_income_reciente"],
                    net_income_antiguo=explain_context_sink["net_income_antiguo"],
                    year_high=explain_context_sink["year_high"],
                    year_low=explain_context_sink["year_low"],
                    price_avg_50=explain_context_sink["price_avg_50"],
                    price_avg_200=explain_context_sink["price_avg_200"],
                    source=explain_context_sink.get("source", "fmp"),
                    fallback_codes=explain_context_sink.get("fallback_codes", ()),
                    market_provenance=explain_context_sink.get("market_provenance"),
                )
                context_id = explanation_store.put(explanation_context)
                keyboard = ai_explain.build_keyboard("texto_libre", context_id)

        try:
            chunks = chunk_for_telegram(final_parts)
        except Exception:
            logger.exception(
                "Fallo inesperado partiendo el mensaje para %s", sanitize_for_log(ticker)
            )
            chunks = [_hard_truncate_with_marker(final_parts)]

        chunks = _with_continuation_prefixes(chunks)

        # D-IT5-4: preparar chart antes de las entregas (generación en memoria).
        # Se pone `charts_enabled` en el sink para que `_maybe_generate_chart`
        # pueda leerlo.
        if isinstance(explain_context_sink, dict):
            explain_context_sink["charts_enabled"] = clients.charts_enabled
        chart_bytes: Optional[bytes] = None
        if reply_photo_fn is not None:
            chart_bytes = _maybe_generate_chart(explain_context_sink, ticker)

        if loading_msg is None:
            await _deliver_all(reply_fn, None, chunks, ticker, last_reply_markup=keyboard, **kwargs)
            if chart_bytes is not None:
                try:
                    await reply_photo_fn(
                        photo=chart_bytes,
                        caption=f"Tendencia histórica {ticker} (Revenue · EPS · FCF)",
                    )
                except TelegramError as exc:
                    logger.warning("No se pudo enviar el chart para %s: %s", sanitize_for_log(ticker), exc)
            return

        try:
            first_kwargs = dict(kwargs)
            if len(chunks) == 1 and keyboard is not None:
                first_kwargs["reply_markup"] = keyboard
            await loading_msg.edit_text(chunks[0], **first_kwargs)
        except TelegramError as exc:
            logger.warning(
                "No se pudo editar el mensaje final para %s — %s", ticker, exc
            )
            await _deliver_all(reply_fn, None, chunks, ticker, last_reply_markup=keyboard, **kwargs)
            if chart_bytes is not None:
                try:
                    await reply_photo_fn(
                        photo=chart_bytes,
                        caption=f"Tendencia histórica {ticker} (Revenue · EPS · FCF)",
                    )
                except TelegramError as exc:
                    logger.warning("No se pudo enviar el chart para %s: %s", sanitize_for_log(ticker), exc)
            return

        await _deliver_all(
            reply_fn, loading_msg, chunks[1:], ticker, last_reply_markup=keyboard, **kwargs
        )
        if chart_bytes is not None:
            try:
                await reply_photo_fn(
                    photo=chart_bytes,
                    caption=f"Tendencia histórica {ticker} (Revenue · EPS · FCF)",
                )
            except TelegramError as exc:
                logger.warning("No se pudo enviar el chart para %s: %s", sanitize_for_log(ticker), exc)

    return [
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text),
        CallbackQueryHandler(handle_disambiguation, pattern=r"^tk:"),
        CallbackQueryHandler(handle_escenario, pattern=r"^esc:"),
        CallbackQueryHandler(handle_ventana, pattern=r"^vent:"),
    ]
