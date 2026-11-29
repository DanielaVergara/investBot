"""Ficha básica de empresa (módulo puro, sin red).

Contrato: build_basic_card(ticker, name, snapshot, industry_sic, reason) -> BasicCard.
Sección 17.2 de SDD_sin_parte_gratuita_iter2.md.

Reglas congeladas:
- None != 0: c=0, inf, NaN, bool, str -> "N/D", nunca "$0.00".
- Rango de 52 semanas solo con ambos extremos válidos y low <= high.
- Beta puede ser negativa.
- has_data=True si hay al menos uno de {precio válido, rango válido, beta válida}.
- BASIC_RATIOS_ENABLED es una constante de código; jamás del entorno.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

from investbot import summary
from investbot.finnhub_client import RATIO_KEYS

# Constantes de fuente copiadas de market_data (sin importar ese modulo; F2b).
_SRC_FINNHUB = "finnhub"
_SRC_FMP = "fmp"
_SRC_YF = "yfinance"

# ---------------------------------------------------------------------------
# Constantes de texto (todo no-ASCII como escapes \uXXXX)
# ---------------------------------------------------------------------------

BASIC_NOTICE_SIN_ESTADOS = (
    "No pude hacer el análisis completo de {ticker}: con las fuentes gratuitas que uso "
    "no logré obtener estados financieros completos y utilizables para este símbolo "
    "(puede ser una empresa reciente, extranjera o de un tipo que mi análisis todavía "
    "no lee; no significa que no existan). Por eso no calculo Valor Justo, ratios propios ni "
    "pilares. Arriba solo van datos de mercado."
)

BASIC_NOTICE_TEMPORAL = (
    "No pude completar el análisis de {ticker} ahora mismo porque una fuente de estados "
    "financieros no respondió o llegó a su límite de uso. Arriba van los datos "
    "de mercado que sí obtuve; probá de nuevo más tarde para el análisis "
    "completo."
)

BASIC_NOTICE_SIN_BUSQUEDA = (
    "No pude confirmar {ticker} con una búsqueda por nombre (las fuentes de búsqueda "
    "no respondieron o no lo cubren), así que te muestro lo que hay con el ticker tal cual "
    "lo escribiste. Verificá que el nombre de arriba sea el de la empresa que buscabas "
    "(si no aparece nombre, no pude confirmarlo); si no lo es, probá con otro ticker. "
    "Sin estados financieros no calculo Valor Justo, ratios propios ni pilares."
)

BASIC_DISCLAIMER = (
    "_Datos de mercado informativos de fuentes gratuitas, no asesoramiento financiero "
    "ni recomendación de inversión._"
)

BASIC_NO_DATA_MSG = (
    "No pude obtener datos de {ticker} con fuentes gratuitas, ni siquiera de precio. "
    "No muestro nada estimado; revisá que el ticker sea correcto o probá de nuevo "
    "más tarde."
)

QUOTA_MSG = (
    "Se agotó el límite de uso de una de las fuentes gratuitas de respaldo. "
    "Probá de nuevo más tarde."
)

NO_MATCHES_SEARCH_LIMITED_MSG = (
    "No pude buscar “{query}” por nombre ahora mismo con las fuentes gratuitas. "
    "Probá con el ticker exacto (por ejemplo AAPL)."
)

ADV_NO_FMP_COVERAGE_MSG = (
    "No pude traer los estados financieros de {ticker} con las fuentes gratuitas disponibles, "
    "así que no hago el análisis avanzado. Podés mandarme solo el ticker para "
    "ver los datos de mercado que haya."
)

# Constante de código; jamás leer del entorno (CS-SB-9).
BASIC_RATIOS_ENABLED = False

# ---------------------------------------------------------------------------
# Internos
# ---------------------------------------------------------------------------

_SOURCE_LABEL: dict[str, str] = {"finnhub": "Finnhub", "fmp": "FMP", "yfinance": "yfinance"}

_RATIO_LABEL: dict[str, str] = {
    "peTTM": "PER (TTM)",
    "psTTM": "P/S (TTM)",
    "epsTTM": "BPA (TTM)",
    "revenuePerShareTTM": "Ingresos/acc. (TTM)",
    "netProfitMarginTTM": "Margen neto (TTM)",
    "roeTTM": "ROE (TTM)",
    "dividendYieldIndicatedAnnual": "Rendimiento dividendo",
}

_CURRENCY_RE = re.compile(r"[A-Z]{3}", re.ASCII)
_COUNTRY_RE = re.compile(r"[A-Z]{2}", re.ASCII)

ND = "N/D"


@dataclass(frozen=True)
class BasicCard:
    """Ficha básica lista para enviar. `has_data=False` -> `text` es BASIC_NO_DATA_MSG."""

    text: str
    has_data: bool


def _clean_text(value: Any) -> str:
    """Quita caracteres de control, colapsa espacios. Sin cap de longitud (el llamador trunca).

    Compatible con `finnhub_client._clean_text` pero devuelve `str` vacío en vez de `None`.
    """
    if not isinstance(value, str):
        return ""
    chars = (" " if unicodedata.category(ch)[0] == "C" else ch for ch in value)
    return " ".join("".join(chars).split())


def _num(value: Any) -> Optional[float]:
    """Número real finito (nunca bool, NaN, inf ni cadena) o None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _positive(value: Any) -> Optional[float]:
    """Número real finito estrictamente positivo o None."""
    n = _num(value)
    return n if n is not None and n > 0 else None


def _src(source: Optional[str]) -> str:
    """Etiqueta de fuente para mostrar al usuario."""
    return _SOURCE_LABEL.get(source or "", source or "?")


def build_basic_card(
    ticker: str,
    name: Optional[str],
    snapshot: Any,
    industry_sic: Optional[tuple],
    reason: str,
) -> BasicCard:
    """Construye una ficha básica a partir de un MarketSnapshot.

    Args:
        ticker: símbolo ya validado.
        name: nombre sanitizado o None.
        snapshot: MarketSnapshot con bloques quote, profile y metrics.
        industry_sic: tuple (texto_industria, etiqueta_fuente) o None.
        reason: "sin_estados" | "temporal" | "sin_busqueda".

    Returns:
        BasicCard con `has_data=True` (ficha) o `has_data=False` (BASIC_NO_DATA_MSG).
    """
    safe = summary._ticker_visible(ticker)

    profile_data: dict = snapshot.profile.data or {}
    quote_data: dict = snapshot.quote.data or {}
    metrics_data: dict = snapshot.metrics.data or {}

    # --- Moneda del perfil (allowlist: exactamente [A-Z]{3}) ---
    currency_raw = profile_data.get("currency")
    currency: Optional[str] = (
        currency_raw
        if isinstance(currency_raw, str) and _CURRENCY_RE.fullmatch(currency_raw)
        else None
    )

    # --- Precio ---
    if snapshot.quote.source in (_SRC_FINNHUB, _SRC_YF):
        # Finnhub almacena "price" (get_quote mapea "c" → "price").
        # yfinance escribe "c" (D-YF-5). Se comprueban ambas claves.
        _c = quote_data.get("c")
        price_raw = _c if _c is not None else quote_data.get("price")
    elif snapshot.quote.source == _SRC_FMP:
        price_raw = quote_data.get("price")
    else:
        price_raw = None
    price = _positive(price_raw)
    quote_src = _src(snapshot.quote.source)

    if price is None:
        price_line = f"Precio: {ND}"
    elif currency == "USD":
        price_line = f"Precio: US$ {price:,.2f}  (fuente: {quote_src})"
    elif currency is not None:
        price_line = (
            f"Precio: {price:,.2f} (moneda del perfil: {currency}, "
            f"no confirmada para la cotización)  (fuente: {quote_src})"
        )
    else:
        price_line = f"Precio: {price:,.2f}  (moneda no informada)  (fuente: {quote_src})"

    # --- Rango de 52 semanas ---
    # Finnhub usa "yearHigh"/"yearLow"; yfinance y FMP usan "52WeekHigh"/"52WeekLow".
    _hi_raw = metrics_data.get("52WeekHigh")
    if _hi_raw is None:
        _hi_raw = metrics_data.get("yearHigh")
    _lo_raw = metrics_data.get("52WeekLow")
    if _lo_raw is None:
        _lo_raw = metrics_data.get("yearLow")
    hi = _positive(_hi_raw)
    lo = _positive(_lo_raw)
    metrics_src = _src(snapshot.metrics.source)
    if hi is None or lo is None or lo > hi:
        range_line = f"Rango de 52 semanas: {ND}"
    elif currency == "USD":
        range_line = (
            f"Rango de 52 semanas: US$ {lo:,.2f} – US$ {hi:,.2f}  (fuente: {metrics_src})"
        )
    elif currency is not None:
        range_line = (
            f"Rango de 52 semanas: {lo:,.2f} – {hi:,.2f} "
            f"(moneda del perfil: {currency})  (fuente: {metrics_src})"
        )
    else:
        range_line = (
            f"Rango de 52 semanas: {lo:,.2f} – {hi:,.2f}  "
            f"(moneda no informada)  (fuente: {metrics_src})"
        )

    # --- Beta ---
    beta = _num(metrics_data.get("beta"))
    if beta is None:
        beta_line = f"Beta: {ND}"
    else:
        beta_line = f"Beta: {beta:.2f}  (fuente: {metrics_src})"

    # --- has_data: True si al menos uno de {precio, rango, beta} es válido ---
    range_valid = hi is not None and lo is not None and lo <= hi
    has_data = price is not None or range_valid or beta is not None

    if not has_data:
        return BasicCard(BASIC_NO_DATA_MSG.format(ticker=safe), False)

    # --- Capitalización (solo USD) ---
    cap_line = f"Capitalización: {ND}"
    if currency == "USD" and snapshot.profile.data is not None:
        if snapshot.profile.source in (_SRC_FINNHUB, _SRC_YF):
            # yfinance almacena marketCapitalization en millones (como Finnhub)
            # (D-YF-5 de SDD_yfinance_fallback_iter3.md).
            cap_raw = _positive(profile_data.get("marketCapitalization"))
            if cap_raw is not None:
                cap_abs = cap_raw * 1_000_000
                cap_src = _src(snapshot.profile.source)
                cap_line = f"Capitalización: US$ {cap_abs:,.0f}  (fuente: {cap_src})"
        elif snapshot.profile.source == _SRC_FMP:
            cap_raw_fmp = _positive(profile_data.get("mktCap"))
            if cap_raw_fmp is not None:
                cap_src = _src(snapshot.profile.source)
                cap_line = f"Capitalización: US$ {cap_raw_fmp:,.0f}  (fuente: {cap_src})"

    # --- Industria ---
    industry_line: Optional[str] = None
    if industry_sic is not None:
        ind_text, ind_label = industry_sic
        if isinstance(ind_text, str):
            clean_ind = summary.sanitize_third_party_name(
                _clean_text(ind_text)[:60].rstrip()
            ).strip()
            if clean_ind:
                industry_line = f"Industria: {clean_ind}  ({ind_label})"
    if industry_line is None:
        ind_raw = profile_data.get("industry")
        if isinstance(ind_raw, str):
            clean_ind2 = summary.sanitize_third_party_name(
                _clean_text(ind_raw)[:60].rstrip()
            ).strip()
            if clean_ind2:
                industry_line = (
                    f"Industria: {clean_ind2}  (clasificación de Finnhub)"
                )

    # --- País ---
    country_line: Optional[str] = None
    country_raw = profile_data.get("country")
    if isinstance(country_raw, str) and _COUNTRY_RE.fullmatch(country_raw):
        country_line = f"País: {country_raw}"

    # --- Título ---
    title_name = ""
    if isinstance(name, str):
        title_name = summary.sanitize_third_party_name(name).strip()
    if not title_name:
        cn = profile_data.get("companyName")
        if isinstance(cn, str):
            title_name = summary.sanitize_third_party_name(cn).strip()
    if not title_name:
        title_name = safe
    title = f"*{title_name} ({safe})* · ficha básica"

    # --- Ratios (apagados por defecto; BASIC_RATIOS_ENABLED es constante de código) ---
    ratio_lines: list[str] = []
    if BASIC_RATIOS_ENABLED:
        for key in RATIO_KEYS:
            val_raw = metrics_data.get(key)
            if key == "peTTM":
                val = _positive(val_raw)
            else:
                val = _num(val_raw)
            if val is None:
                continue
            label = _RATIO_LABEL.get(key, key)
            ratio_lines.append(f"{label}: {val:.2f}  (fuente: {metrics_src})")

    # --- Ensamblar ---
    body: list[str] = [price_line, range_line, beta_line, cap_line]
    if industry_line is not None:
        body.append(industry_line)
    if country_line is not None:
        body.append(country_line)
    body.extend(ratio_lines)

    notice = {
        "sin_estados": BASIC_NOTICE_SIN_ESTADOS,
        "temporal": BASIC_NOTICE_TEMPORAL,
        "sin_busqueda": BASIC_NOTICE_SIN_BUSQUEDA,
    }[reason].format(ticker=safe)

    text = "\n".join([title, *body, "", notice, BASIC_DISCLAIMER])
    return BasicCard(text, True)
