"""R4b de SDD_resolver_ticker_gratuito.md: la ficha de ETF/fondo en el flujo real del handler.

CA-RT-12 (0 peticiones a estados/key-metrics/companyfacts/FRED/Treasury/peers/search-symbol;
0 Gemini), CA-RT-15 (un fondo salta escenario/historial en los 3 puntos de entrada; una
empresa nunca recibe la ficha) y CS-RT-7, 21, 23 (ficha). Sin red real: un `Dispatcher` unico
por host con contador; datos 100 % sinteticos. Escapes Unicode como `\\uXXXX`.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from investbot import ai_explain, ai_rewrite, fund_card, gemini_client, query_handler
from investbot import market_data as md
from investbot.fund_card import FUND_DISCLAIMER, FUND_NO_DATA_MSG, FUND_NOTICE

from .rt_helpers import FH_HOST, SEC_HOST
from .test_rt_ficha_fondos import parse_legacy
from .test_rt_handler_flujo import (
    CHAT,
    FMP_HOST,
    HW,
    SEARCH,
    buttons,
    callback_update,
    conn_factory,  # noqa: F401  (fixture reutilizada)
    esc_symbols,
    fresh,
    search_body,
    search_item,
    seed_both,
    text_update,
)
from .test_rt_handler_flujo import _reset  # noqa: F401  (autouse: limpia cachés SEC)

FH = "/api/v1"
QUOTE, PROFILE, METRIC = f"{FH}/quote", f"{FH}/stock/profile2", f"{FH}/stock/metric"
FMP_QUOTE, FMP_PROFILE = "/stable/quote", "/stable/profile"
FORBIDDEN_FMP = (
    "/stable/income-statement", "/stable/balance-sheet-statement",
    "/stable/cash-flow-statement", "/stable/key-metrics", "/stable/search-symbol",
)
FORBIDDEN_PATH_PARTS = ("companyfacts", "peers", "fred", "treasury", "key-metrics", "statement")
LOAD_EDIT = SimpleNamespace(edit_text=AsyncMock())


def fh_routes(*, name="Fondo Sintetico SA", price=187.5, quote=True, profile=True, metric=True):
    """Rutas de Finnhub (`False` = 500). Cada respuesta se arma al pedirla (`time.time`)."""
    def route(ok, body):
        if not ok:
            return fresh(lambda r: httpx.Response(500))
        return fresh(lambda r: httpx.Response(200, json=body()))

    return {
        (FH_HOST, QUOTE): route(quote, lambda: {"c": price, "t": int(time.time()) - 60}),
        (FH_HOST, PROFILE): route(profile, lambda: {
            "name": name, "currency": "USD", "marketCapitalization": 1000.0, "shareOutstanding": 10.0}),
        (FH_HOST, METRIC): route(metric, lambda: {
            "metric": {"beta": 1.25, "52WeekHigh": 200.0, "52WeekLow": 120.0}}),
    }


class FW(HW):
    """`HW` + capa de mercado (`Clients.market_data`) + los 4 handlers.
    `market`: "on" | "off" (sin `market_data`)."""

    def __init__(self, conn_factory, routes=None, *, market="on", fmp_routes=None, **kw):
        merged = {**fh_routes(), **(fmp_routes or {}), **(routes or {})}
        super().__init__(conn_factory, merged, **kw)
        if market == "on":
            self.clients.market_data = md.MarketDataService(
                finnhub_http=self.fh_client,
                finnhub_api_key=self.clients.finnhub_api_key,
                fred_http=self.fmp,  # mismo despachador: cualquier peticion a FRED se cuenta
                fred_api_key="test-fred",
            )
        self.esc, self.vent = (
            h.callback
            for h in query_handler.build_query_handlers(conn_factory, self.clients, self.limiter)[2:]
        )

    def paths(self, host):
        return sorted(r.url.path for r in self.disp.requests if r.url.host == host)

    async def vent_press(self, data, chat_id=CHAT):
        update, query = callback_update(data, chat_id)
        query.edit_message_text.return_value = LOAD_EDIT
        await self.vent(update, SimpleNamespace(user_data={}, chat_data={}))
        return query

    async def esc_press(self, data):
        update, query = callback_update(data)
        await self.esc(update, SimpleNamespace(user_data={}, chat_data={}))
        return query.edit_message_text.call_args


def is_card(text):
    return FUND_NOTICE in text and FUND_DISCLAIMER in text


def assert_no_company_flow(kwargs):
    assert "reply_markup" not in kwargs
    assert kwargs.get("parse_mode") == "Markdown"


@pytest.fixture
def analysis(monkeypatch):
    """El analisis de empresa, sustituido por un doble que registra el ticker."""
    mock = AsyncMock(return_value=["Analisis sintetico de empresa"])
    monkeypatch.setattr(query_handler, "fetch_and_analyze_parts", mock)
    return mock


# =============================== CA-RT-12 =========================================


async def test_rt_ca12_texto_libre_de_fondo_muestra_la_ficha_sin_botones(conn_factory):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    text, kwargs = await w.say("smh")
    lines = text.splitlines()
    assert lines[0] == "*Fondo Sintetico SA (SMH)* · ETF/fondo"
    assert lines[1:4] == [
        "Precio: US$ 187.50 (fuente: Finnhub)",
        "Rango de 52 semanas: US$ 120.00 – US$ 200.00 (fuente: Finnhub)",
        "Beta: 1.25 (fuente: Finnhub)",
    ]
    assert lines[-2:] == [FUND_NOTICE, FUND_DISCLAIMER]
    assert_no_company_flow(kwargs)
    assert not any("esc:" in str(v) or "vent:" in str(v) or "xp:" in str(v) for v in kwargs.values())


async def test_rt_ca12_la_ficha_no_pide_estados_keymetrics_companyfacts_fred_treasury_ni_peers(
    conn_factory,
):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    await w.say("smh")
    assert w.paths(FH_HOST) == sorted([QUOTE, PROFILE, METRIC])
    assert w.n(FMP_HOST) == 0 and w.n(SEC_HOST) == 0
    hosts = {r.url.host for r in w.disp.requests}
    assert hosts == {FH_HOST}  # ni FMP, ni FRED, ni Treasury, ni SEC (companyfacts)
    for request in w.disp.requests:
        assert not any(part in str(request.url).lower() for part in FORBIDDEN_PATH_PARTS)


async def test_rt_ca12_con_finnhub_caido_el_respaldo_fmp_pide_solo_quote_y_profile(conn_factory):
    seed_both(funds=("SMH",))
    fmp = {
        (FMP_HOST, FMP_QUOTE): [{"symbol": "SMH", "price": 190.0, "yearHigh": 210.0, "yearLow": 130.0}],
        (FMP_HOST, FMP_PROFILE): [{"symbol": "SMH", "companyName": "Fondo FMP Sintetico", "beta": 1.1}],
    }
    w = FW(conn_factory, fh_routes(quote=False, profile=False, metric=False), fmp_routes=fmp)
    text, kwargs = await w.say("smh")
    assert "Precio: US$ 190.00 (fuente: FMP)" in text and "Beta: 1.10 (fuente: FMP)" in text
    assert text.splitlines()[0] == "*Fondo FMP Sintetico (SMH)* · ETF/fondo"
    assert w.paths(FMP_HOST) == sorted([FMP_QUOTE, FMP_PROFILE])
    for path in FORBIDDEN_FMP:
        assert w.n(FMP_HOST, path) == 0


async def test_rt_ca12_el_titulo_prefiere_el_nombre_del_candidato_al_del_perfil(conn_factory):
    seed_both()
    items = [search_item("SMH", "Candidato Sintetico ETF", "ETP")]
    w = FW(conn_factory, {SEARCH: search_body(items)})
    text, _ = await w.say("semiconductor sintetico")
    assert text.splitlines()[0] == "*Candidato Sintetico ETF (SMH)* · ETF/fondo"


async def test_rt_ca12_sin_nombre_en_ninguna_parte_el_titulo_es_solo_el_ticker(conn_factory):
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fh_routes(profile=False))
    text, _ = await w.say("smh")
    assert text.splitlines()[0] == "*SMH* · ETF/fondo"


async def test_rt_ca12_sin_ningun_dato_es_el_mensaje_fijo_sin_parse_mode_y_nunca_plan_gratuito(
    conn_factory,
):
    seed_both(funds=("SMH",))
    premium = fresh(lambda r: httpx.Response(402, text="Premium Query Parameter: plan gratuito"))
    fmp = {(FMP_HOST, FMP_QUOTE): premium, (FMP_HOST, FMP_PROFILE): premium}
    w = FW(conn_factory, fh_routes(quote=False, profile=False, metric=False), fmp_routes=fmp)
    text, kwargs = await w.say("smh")
    assert text == FUND_NO_DATA_MSG.format(ticker="SMH")
    assert kwargs == {}
    assert "plan gratuito" not in text
    update, query = callback_update("tk:SMH")
    await w.tk(update, SimpleNamespace(user_data={}, chat_data={}))
    assert query.edit_message_text.call_args == ((FUND_NO_DATA_MSG.format(ticker="SMH"),), {})


async def test_rt_ca12_una_excepcion_inesperada_da_el_mensaje_generico_sin_traza(
    conn_factory, monkeypatch
):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    monkeypatch.setattr(w.clients.market_data, "fetch", AsyncMock(side_effect=RuntimeError("boom FMP 402")))
    text, kwargs = await w.say("smh")
    assert (text, kwargs) == (query_handler.GENERIC_ERROR_MSG, {})
    assert "plan gratuito" not in text and "boom" not in text


# =============================== CA-RT-15 =========================================


async def test_rt_ca15_handle_text_resuelve_fondo_de_finnhub_y_salta_el_escenario(
    conn_factory, analysis
):
    seed_both()
    items = [search_item(s, f"Sintetico {s}", "ETP" if s == "SMH" else "Common Stock")
             for s in ("SMHX", "SMH", "SMHB")]
    w = FW(conn_factory, {SEARCH: search_body(items)})
    text, kwargs = await w.say("smh")  # exacta SMH (ETP) entre varios
    assert is_card(text) and text.startswith("*Sintetico SMH (SMH)*")
    assert_no_company_flow(kwargs)
    analysis.assert_not_called()


async def test_rt_ca15_tk_de_fondo_consulta_kind_of_y_salta_la_pregunta(conn_factory, analysis):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    text, kwargs = await w.press("tk:SMH")
    assert is_card(text)
    assert_no_company_flow(kwargs)
    analysis.assert_not_called()
    assert w.paths(FH_HOST) == sorted([QUOTE, PROFILE, METRIC])


async def test_rt_ca15_tk_de_fondo_de_finnhub_en_botones_usa_la_cache_del_resolver(conn_factory):
    seed_both()
    items = [search_item("SMHX", "Sintetico X", "ETP"), search_item("SMHY", "Sintetico Y")]
    w = FW(conn_factory, {SEARCH: search_body(items)})
    _, kwargs = await w.say("semis sintetico")
    assert [b.callback_data for b in buttons(kwargs)] == ["tk:SMHX", "tk:SMHY"]
    text, _ = await w.press("tk:SMHX")  # kind=fund cacheado por el resolver (sin red SEC)
    assert text.startswith("*Sintetico X (SMHX)*") and is_card(text)
    text, kwargs = await w.press("tk:SMHY")  # empresa: sigue la pregunta de escenario
    assert text == query_handler.ASK_ESCENARIO_MSG and esc_symbols(kwargs) == {"SMHY"}


@pytest.mark.parametrize("forged", ["vent:SMH:conservador:12", "vent:SMH:optimista:20"])
async def test_rt_ca15_vent_forjado_de_un_fondo_va_a_la_ficha_y_no_al_analisis(
    conn_factory, analysis, forged
):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    query = await w.vent_press(forged)
    (text,), kwargs = query.edit_message_text.call_args
    assert is_card(text) and kwargs == {"parse_mode": "Markdown"}
    assert query.edit_message_text.await_count == 1  # sin mensaje "Analizando..."
    analysis.assert_not_called()


async def test_rt_ca15_el_flujo_esc_vent_de_un_fondo_termina_en_la_ficha(conn_factory, analysis):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    (text,), kwargs = await w.esc_press("esc:SMH:pesimista")  # `esc:` solo pregunta historial
    assert text == query_handler.ASK_VENTANA_MSG
    query = await w.vent_press("vent:SMH:pesimista:20")
    assert is_card(query.edit_message_text.call_args[0][0])
    analysis.assert_not_called()


async def test_rt_ca15_una_empresa_nunca_recibe_la_ficha_por_esc_vent(conn_factory, analysis):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    text, kwargs = await w.say("aapl")
    assert text == query_handler.ASK_ESCENARIO_MSG and esc_symbols(kwargs) == {"AAPL"}
    (text,), _ = await w.esc_press("esc:AAPL:conservador")
    assert text == query_handler.ASK_VENTANA_MSG
    query = await w.vent_press("vent:AAPL:conservador:12")
    analysis.assert_awaited_once()
    assert analysis.await_args.args[0] == "AAPL"
    edited = [c.args[0] for c in LOAD_EDIT.edit_text.call_args_list][-1]
    assert "Analisis sintetico de empresa" in edited and not is_card(edited)
    assert w.n(FH_HOST) == 0  # ni una peticion de ficha


async def test_rt_ca15_una_empresa_nunca_recibe_la_ficha_por_tk(conn_factory, analysis):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    for symbol in ("AAPL", "BRK-B"):
        text, kwargs = await w.press(f"tk:{symbol}")
        assert text == query_handler.ASK_ESCENARIO_MSG and esc_symbols(kwargs) == {symbol}
    assert w.n(FH_HOST) == 0


async def test_rt_ca15_unknown_no_se_trata_como_fondo_en_ninguna_entrada_m_rt_6(
    conn_factory, analysis
):
    seed_both(funds=("SMH",))
    w = FW(conn_factory, {("financialmodelingprep.com", "/stable/search-symbol"): [
        {"symbol": "ZZUNK", "name": "Sintetica FMP"}]})
    text, kwargs = await w.say("zzunk")  # SEC no lo conoce: FMP -> kind unknown
    assert text == query_handler.ASK_ESCENARIO_MSG and esc_symbols(kwargs) == {"ZZUNK"}
    text, kwargs = await w.press("tk:ZZUNK")
    assert text == query_handler.ASK_ESCENARIO_MSG
    await w.vent_press("vent:ZZUNK:conservador:12")
    analysis.assert_awaited_once()
    assert analysis.await_args.args[0] == "ZZUNK"
    assert set(w.paths(FH_HOST)) <= {SEARCH[1]}  # a lo sumo /search: ninguna peticion de ficha


@pytest.mark.parametrize("mode", ["sin_resolver", "sin_market_data"])
async def test_rt_ca15_sin_resolver_o_sin_market_data_el_flujo_actual_es_identico(
    conn_factory, analysis, mode
):
    # D-SB-1: los dos casos ya no son identicos. sin_resolver -> flujo de empresa
    # (resolver=None hace que _is_fund retorne False). sin_market_data -> ficha de fondo
    # con servicio efimero (resolver conoce el fondo aunque market_data sea None).
    seed_both(funds=("SMH",))
    w = FW(conn_factory, resolver="none" if mode == "sin_resolver" else "full",
           market="on" if mode == "sin_resolver" else "off",
           fmp_routes={("financialmodelingprep.com", "/stable/search-symbol"): [
               {"symbol": "SMH", "name": "Sintetico"}]})
    if mode == "sin_resolver":
        # resolver=None -> _is_fund retorna False -> flujo normal de empresa
        text, kwargs = await w.say("smh")
        assert text == query_handler.ASK_ESCENARIO_MSG and esc_symbols(kwargs) == {"SMH"}
        text, kwargs = await w.press("tk:SMH")
        assert text == query_handler.ASK_ESCENARIO_MSG
        await w.vent_press("vent:SMH:conservador:12")
        analysis.assert_awaited_once()
        assert w.n(FH_HOST) == 0
    else:
        # D-SB-1: resolver conoce el fondo (SEC) aunque market_data=None -> ficha efimera
        text, kwargs = await w.say("smh")
        assert text == FUND_NO_DATA_MSG.format(ticker="SMH") and kwargs == {}
        text, kwargs = await w.press("tk:SMH")
        assert text == FUND_NO_DATA_MSG.format(ticker="SMH") and kwargs == {}
        query = await w.vent_press("vent:SMH:conservador:12")
        (body,), kw = query.edit_message_text.call_args
        assert body == FUND_NO_DATA_MSG.format(ticker="SMH")
        analysis.assert_not_called()
        assert w.n(FH_HOST) == 0


# =============================== CS-RT-7 ==========================================


async def test_rt_cs7_un_fondo_no_llama_rewrite_gemini_ni_crea_contexto_ni_teclado_xp(
    conn_factory, monkeypatch
):
    def boom(*a, **k):
        raise AssertionError("la ficha no debe tocar IA")

    async def aboom(*a, **k):
        raise AssertionError("la ficha no debe tocar IA")

    monkeypatch.setattr(ai_rewrite, "rewrite_parts", aboom)
    monkeypatch.setattr(gemini_client, "generate_text", aboom)
    monkeypatch.setattr(ai_explain, "ExplanationContext", boom)
    monkeypatch.setattr(ai_explain, "build_keyboard", boom)
    monkeypatch.setattr(ai_explain.ExplanationContextStore, "put", boom)
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    w.clients.gemini_config = gemini_client.GeminiConfig()
    text, kwargs = await w.say("smh")
    assert is_card(text) and "reply_markup" not in kwargs
    text, kwargs = await w.press("tk:SMH")
    assert is_card(text) and "reply_markup" not in kwargs
    query = await w.vent_press("vent:SMH:conservador:12")
    assert is_card(query.edit_message_text.call_args[0][0])
    assert "reply_markup" not in query.edit_message_text.call_args[1]
    assert not any(h in str(r.url) for r in w.disp.requests for h in ("generativelanguage", "gemini"))


# =============================== CS-RT-21 =========================================

HOSTILES = [
    "a*b_c`d[e\\ f", "\\", "x\\ y", "[link](http://x)", "\u202e*evil_", "*" * 300, "\n_`[\\",
]


def strict_update(text):
    """`reply_text` que rechaza (como Telegram) un Markdown mal formado."""
    update = text_update(text)

    async def reply(body, **kwargs):
        if kwargs.get("parse_mode") == "Markdown":
            parse_legacy(body)  # ValueError == BadRequest
        return SimpleNamespace(edit_text=AsyncMock())

    update.message.reply_text = AsyncMock(side_effect=reply)
    return update


@pytest.mark.parametrize("hostile", HOSTILES)
async def test_rt_cs21_nombre_hostil_del_perfil_parsea_en_el_flujo_real(conn_factory, hostile):
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fh_routes(name=hostile))
    update = strict_update("smh")
    await w.text(update, SimpleNamespace(user_data={}, chat_data={}))
    (body,), kwargs = update.message.reply_text.call_args
    assert is_card(body) and kwargs == {"parse_mode": "Markdown"}
    assert "\u202e" not in body


@pytest.mark.parametrize("hostile", HOSTILES)
async def test_rt_cs21_nombre_hostil_del_candidato_parsea_en_el_flujo_real(conn_factory, hostile):
    seed_both()
    w = FW(conn_factory, {SEARCH: search_body([search_item("SMH", hostile, "ETP")])})
    update = strict_update("semiconductor sintetico")
    await w.text(update, SimpleNamespace(user_data={}, chat_data={}))
    (body,), kwargs = update.message.reply_text.call_args
    assert is_card(body) and kwargs == {"parse_mode": "Markdown"}


# =============================== CS-RT-23 (ficha) =================================


async def test_rt_cs23_la_ficha_hace_a_lo_sumo_3_peticiones_a_finnhub_y_cero_a_fmp(conn_factory):
    seed_both(funds=("SMH",))
    for entry in ("text", "tk", "vent"):
        w = FW(conn_factory)
        if entry == "text":
            await w.say("smh")
        elif entry == "tk":
            await w.press("tk:SMH")
        else:
            await w.vent_press("vent:SMH:conservador:12")
        assert w.n(FH_HOST) == 3, entry
        assert w.n(FMP_HOST) == 0 and w.n(SEC_HOST) == 0, entry


async def test_rt_cs23_con_finnhub_caido_la_ficha_hace_a_lo_sumo_2_peticiones_a_fmp(conn_factory):
    seed_both(funds=("SMH",))
    fmp = {
        (FMP_HOST, FMP_QUOTE): [{"symbol": "SMH", "price": 190.0, "yearHigh": 210.0, "yearLow": 130.0}],
        (FMP_HOST, FMP_PROFILE): [{"symbol": "SMH", "companyName": "Fondo FMP", "beta": 1.1}],
    }
    for entry in ("text", "tk"):
        w = FW(conn_factory, fh_routes(quote=False, profile=False, metric=False), fmp_routes=fmp)
        await (w.say("smh") if entry == "text" else w.press("tk:SMH"))
        assert w.n(FH_HOST) <= 3 and w.n(FMP_HOST) == 2, entry


async def test_rt_cs23_la_ficha_consume_exactamente_un_token_por_mensaje(conn_factory):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    await w.say("smh")
    assert w.limiter.calls == [str(CHAT)]
    w.limiter.calls.clear()
    await w.press("tk:SMH")
    assert w.limiter.calls == [str(CHAT)]
    w.limiter.calls.clear()
    await w.vent_press("vent:SMH:conservador:12")
    assert w.limiter.calls == [str(CHAT)]  # `_run_analysis` consume 1; la ficha no otro


async def test_rt_cs23_sin_cupo_la_ficha_no_pide_nada_a_ningun_proveedor(conn_factory):
    from .test_rt_handler_flujo import Limiter

    seed_both(funds=("SMH",))
    w = FW(conn_factory, limiter=Limiter(allow=False))
    text, _ = await w.say("smh")
    assert text == query_handler.RATE_LIMITED_MSG
    text, _ = await w.press("tk:SMH")
    assert text == query_handler.RATE_LIMITED_MSG
    query = await w.vent_press("vent:SMH:conservador:12")
    assert query.edit_message_text.call_args[0][0] == query_handler.RATE_LIMITED_MSG
    assert w.n() == 0


async def test_rt_cs23_la_ficha_pide_solo_los_tres_bloques_sin_vix():
    assert query_handler.fund_card is fund_card
    assert query_handler._FUND_BLOCKS == frozenset({md.BLOCK_QUOTE, md.BLOCK_PROFILE, md.BLOCK_METRICS})
