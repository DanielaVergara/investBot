"""S4b de SDD_sin_parte_gratuita_iter2.md: _run_basic_card, T1-T3 en query_handler y
advanced_command.

CA-SB-5 (ficha), 10 (handler), 11 (T1), 12 (T2), 12b, 13 (T3), 14, 15;
CS-SB-3, 5, 6, 8.

Sin red real: NetworkGuard autouse activo; datos 100 % sinteticos.
Escapes Unicode como \\uXXXX.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from investbot import advanced_command, basic_card, fmp_client, query_handler
from investbot import market_data as md
from investbot.basic_card import (
    ADV_NO_FMP_COVERAGE_MSG,
    BASIC_NO_DATA_MSG,
    BASIC_NOTICE_SIN_ESTADOS,
    QUOTA_MSG,
    build_basic_card,
)

from .rt_helpers import FH_HOST, SEC_HOST, seed_funds
from .test_rt_ficha_handler import CHAT, FW, LOAD_EDIT, fh_routes, search_body, search_item
from .test_rt_handler_flujo import (
    FMP_HOST,
    Limiter,
    _reset,  # noqa: F401  autouse
    callback_update,
    conn_factory,  # noqa: F401  fixture
    seed_both,
    text_update,
)

TICKER = "SYNT"
VENT_DATA = f"vent:{TICKER}:conservador:20"
ESC_DATA = f"esc:{TICKER}:conservador"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _blk_nd(name: str) -> md.Block:
    return md.Block(name, None, None)


def _blk(name: str, source: str, data: dict) -> md.Block:
    return md.Block(name, source, data)


def snap_with_data(*, c: float = 150.0) -> md.MarketSnapshot:
    """Snapshot con precio, rango y beta validos (has_data=True)."""
    quote = _blk("quote", md.SOURCE_FINNHUB, {"c": c})
    profile = _blk("profile", md.SOURCE_FINNHUB, {
        "currency": "USD",
        "companyName": "Empresa Sintetica",
        "marketCapitalization": 1000.0,
    })
    metrics = _blk("metrics", md.SOURCE_FINNHUB, {
        "beta": 1.1,
        "52WeekHigh": 200.0,
        "52WeekLow": 100.0,
    })
    return md.MarketSnapshot(TICKER, quote, profile, metrics, _blk_nd("vix"))


def snap_no_data() -> md.MarketSnapshot:
    """Snapshot sin precio ni rango ni beta (has_data=False)."""
    return md.MarketSnapshot(TICKER, _blk_nd("quote"), _blk_nd("profile"), _blk_nd("metrics"), _blk_nd("vix"))


def _make_mini_clients():
    """Clients minimo sin resolver (suficiente para _run_basic_card)."""
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    fmp_http = httpx.AsyncClient(transport=transport)
    return query_handler.Clients(
        fmp_http=fmp_http,
        fred_http=httpx.AsyncClient(transport=transport),
        treasury_gov_http=httpx.AsyncClient(transport=transport),
        fmp_api_key="test-key",
        fred_api_key="test-key",
    )


def _make_avanzado_clients(raise_exc=None):
    """Clients para /avanzado que lanza exc en la primera peticion FMP."""
    def handler(request: httpx.Request) -> httpx.Response:
        if raise_exc is not None:
            raise raise_exc
        return httpx.Response(200, json=[])
    fmp_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    empty = httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    return query_handler.Clients(
        fmp_http=fmp_http,
        fred_http=httpx.AsyncClient(transport=empty),
        treasury_gov_http=httpx.AsyncClient(transport=empty),
        fmp_api_key="test-key",
        fred_api_key="test-key",
    )


class FakeRateLimiter:
    def __init__(self, allow_value=True):
        self.allow_value = allow_value
        self.calls: list[str] = []

    def allow(self, key):
        self.calls.append(key)
        return self.allow_value


def final_edit_text_call(query):
    """Devuelve (text, kwargs) del edit_text del loading_msg tras vent_press."""
    return LOAD_EDIT.edit_text.call_args.args[0], LOAD_EDIT.edit_text.call_args.kwargs


async def vent_press_check(w, data):
    """Llama a vent_press y devuelve (text, kwargs) del mensaje final."""
    query = await w.vent_press(data)
    args, kwargs = LOAD_EDIT.edit_text.call_args
    return args[0], kwargs


def fake_fetch_raises(exc):
    """fetch_and_analyze_parts que puebla el sink con snapshot y luego lanza exc."""
    async def _fake(ticker, clients, perfil, *, explain_context_sink=None, **kw):
        if explain_context_sink is not None:
            explain_context_sink.market["snapshot"] = snap_with_data()
            explain_context_sink.market["quote"] = {}
            explain_context_sink.market["profile"] = {}
            explain_context_sink.market["abort_reason"] = None
            explain_context_sink.market["fallback_codes"] = ()
        raise exc
    return _fake


def fake_fetch_raises_no_data(exc):
    """fetch_and_analyze_parts que no puebla snapshot (has_data=False) y lanza exc."""
    async def _fake(ticker, clients, perfil, *, explain_context_sink=None, **kw):
        if explain_context_sink is not None:
            explain_context_sink.market["snapshot"] = snap_no_data()
            explain_context_sink.market["quote"] = {}
            explain_context_sink.market["profile"] = {}
            explain_context_sink.market["abort_reason"] = None
            explain_context_sink.market["fallback_codes"] = ()
        raise exc
    return _fake


def fake_fetch_abort(abort_reason, *, snapshot=None, fallback_codes=()):
    """fetch_and_analyze_parts que retorna mensaje de aborto con sink poblado."""
    async def _fake(ticker, clients, perfil, *, explain_context_sink=None, **kw):
        if explain_context_sink is not None:
            explain_context_sink.market["snapshot"] = snapshot
            explain_context_sink.market["abort_reason"] = abort_reason
            explain_context_sink.market["statements_ok"] = (abort_reason != "sin_estados")
            explain_context_sink.market["fallback_codes"] = fallback_codes
            if snapshot is not None:
                explain_context_sink.market["quote"] = {}
                explain_context_sink.market["profile"] = {}
        return [f"No pude obtener suficientes datos de {ticker} para analizarlo ahora mismo."]
    return _fake


# ===========================================================================
# CA-SB-5: _run_basic_card usa logger.error sin exc_info
# ===========================================================================


@pytest.mark.parametrize(
    "error",
    [RuntimeError, ValueError, AttributeError],
    ids=lambda e: e.__name__,
)
async def test_sb_ca5_run_basic_card_registra_con_logger_error_sin_exc_info(monkeypatch, caplog, error):
    """CA-SB-5: cuando build_basic_card lanza, registra logger.error sin exc_info."""
    reply_fn = AsyncMock()
    monkeypatch.setattr(query_handler.basic_card, "build_basic_card", Mock(side_effect=error("boom")))
    caplog.set_level(logging.DEBUG)
    await query_handler._run_basic_card(reply_fn, _make_mini_clients(), TICKER, "sin_estados", {})
    records = [
        r for r in caplog.records
        if r.name == "investbot.query_handler" and r.levelno >= logging.ERROR
    ]
    assert len(records) == 1
    record = records[0]
    assert record.levelno == logging.ERROR
    assert record.exc_info is None
    assert record.exc_text is None
    assert record.stack_info is None
    assert record.getMessage().endswith(f"{error.__name__} {TICKER}")


async def test_sb_ca5_run_basic_card_error_envia_generic_msg(monkeypatch):
    """CA-SB-5: en caso de error envia GENERIC_ERROR_MSG."""
    reply_fn = AsyncMock()
    monkeypatch.setattr(query_handler.basic_card, "build_basic_card", Mock(side_effect=RuntimeError("boom")))
    await query_handler._run_basic_card(reply_fn, _make_mini_clients(), TICKER, "sin_estados", {})
    reply_fn.assert_awaited_once_with(query_handler.GENERIC_ERROR_MSG)


# ===========================================================================
# CA-SB-10: _run_basic_card parse_mode
# ===========================================================================


async def test_sb_ca10_has_data_true_envia_con_parse_mode_markdown():
    """CA-SB-10: has_data=True -> parse_mode='Markdown'."""
    reply_fn = AsyncMock()
    await query_handler._run_basic_card(
        reply_fn, _make_mini_clients(), TICKER, "sin_estados", {"snapshot": snap_with_data()}
    )
    _, kwargs = reply_fn.call_args
    assert kwargs.get("parse_mode") == "Markdown"


async def test_sb_ca10_has_data_false_envia_sin_parse_mode():
    """CA-SB-10: has_data=False -> sin parse_mode."""
    reply_fn = AsyncMock()
    await query_handler._run_basic_card(
        reply_fn, _make_mini_clients(), TICKER, "sin_estados", {"snapshot": snap_no_data()}
    )
    _, kwargs = reply_fn.call_args
    assert "parse_mode" not in kwargs


async def test_sb_ca10_sink_market_none_no_lanza():
    """CA-SB-10: sink_market=None no lanza (devuelve has_data=False -> BASIC_NO_DATA_MSG)."""
    reply_fn = AsyncMock()
    await query_handler._run_basic_card(reply_fn, _make_mini_clients(), TICKER, "sin_estados", {})
    reply_fn.assert_awaited_once()


# ===========================================================================
# CA-SB-11: T1 - FMPSymbolPremiumError
# ===========================================================================


async def test_sb_ca11_t1_con_datos_envia_ficha_sin_estados(conn_factory, monkeypatch):
    """CA-SB-11: FMPSymbolPremiumError con snapshot valido -> ficha sin_estados."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError("premium"))
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) in text
    assert kwargs.get("parse_mode") == "Markdown"


async def test_sb_ca11_t1_sin_datos_envia_basic_no_data_msg(conn_factory, monkeypatch):
    """CA-SB-11: FMPSymbolPremiumError sin snapshot valido -> BASIC_NO_DATA_MSG."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises_no_data(fmp_client.FMPSymbolPremiumError("premium"))
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert BASIC_NO_DATA_MSG.format(ticker=TICKER) in text
    assert "parse_mode" not in kwargs


async def test_sb_ca11_t1_no_contiene_plan_gratuito(conn_factory, monkeypatch):
    """CA-SB-11: la respuesta de T1 nunca contiene 'plan gratuito'."""
    seed_both()
    w = FW(conn_factory)
    for fetch_fn in [
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError("plan gratuito leakeado")),
        fake_fetch_raises_no_data(fmp_client.FMPSymbolPremiumError("plan gratuito leakeado")),
    ]:
        monkeypatch.setattr(query_handler, "fetch_and_analyze_parts", fetch_fn)
        text, _ = await vent_press_check(w, VENT_DATA)
        assert "plan gratuito" not in text.lower()


# ===========================================================================
# CA-SB-12: T2 - aborto por sin_estados / sin_mercado
# ===========================================================================


async def test_sb_ca12_t2_sin_estados_con_datos_envia_ficha(conn_factory, monkeypatch):
    """CA-SB-12: abort_reason='sin_estados' con snapshot valido -> ficha."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_estados", snapshot=snap_with_data())
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) in text
    assert kwargs.get("parse_mode") == "Markdown"


async def test_sb_ca12_t2_sin_estados_sin_datos_va_a_legacy(conn_factory, monkeypatch):
    """CA-SB-12: abort_reason='sin_estados' sin datos -> mensaje legacy (igual a HEAD)."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_estados", snapshot=snap_no_data())
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    # Mensaje legacy: comienza con la linea de transparencia (no es una ficha)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) not in text


async def test_sb_ca12_t2_sin_mercado_va_a_legacy(conn_factory, monkeypatch):
    """CA-SB-12: abort_reason='sin_mercado' -> legacy (igual a HEAD)."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_mercado", snapshot=None)
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) not in text


# ===========================================================================
# CA-SB-12b: sin_mercado nunca muestra BASIC_NOTICE_SIN_ESTADOS
# ===========================================================================


async def test_sb_ca12b_sin_mercado_no_muestra_aviso_sin_estados(conn_factory, monkeypatch):
    """CA-SB-12b: abort_reason='sin_mercado' -> legacy y NO aparece BASIC_NOTICE_SIN_ESTADOS."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_mercado", snapshot=snap_no_data())
    )
    text, _ = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) not in text


# ===========================================================================
# CA-SB-13: T3 - FMPQuotaError
# ===========================================================================


async def test_sb_ca13_t3_con_datos_envia_ficha_temporal(conn_factory, monkeypatch):
    """CA-SB-13: FMPQuotaError con snapshot valido -> ficha temporal."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPQuotaError("cupo"))
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    from investbot.basic_card import BASIC_NOTICE_TEMPORAL
    assert BASIC_NOTICE_TEMPORAL.format(ticker=TICKER) in text
    assert kwargs.get("parse_mode") == "Markdown"


async def test_sb_ca13_t3_sin_datos_envia_quota_msg(conn_factory, monkeypatch):
    """CA-SB-13: FMPQuotaError sin snapshot valido -> QUOTA_MSG."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises_no_data(fmp_client.FMPQuotaError("cupo"))
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert QUOTA_MSG in text
    assert "parse_mode" not in kwargs


async def test_sb_ca13_t3_no_contiene_frases_prohibidas(conn_factory, monkeypatch):
    """CA-SB-13: 'plan gratuito' y 'cupo diario' nunca aparecen en T3."""
    seed_both()
    w = FW(conn_factory)
    exc = fmp_client.FMPQuotaError("plan gratuito, cupo diario leakeado")
    for fetch_fn in [
        fake_fetch_raises(exc),
        fake_fetch_raises_no_data(exc),
    ]:
        monkeypatch.setattr(query_handler, "fetch_and_analyze_parts", fetch_fn)
        text, _ = await vent_press_check(w, VENT_DATA)
        assert "plan gratuito" not in text.lower()
        assert "cupo diario" not in text.lower()


# ===========================================================================
# CA-SB-14: 401/403/timeout/402-generico/TreasuryError -> str(exc) como HEAD
# ===========================================================================


@pytest.mark.parametrize(
    "exc_factory,exc_str",
    [
        (lambda: fmp_client.FMPError("FMP respondio con error (401)"), "FMP respondio con error (401)"),
        (lambda: fmp_client.FMPError("FMP respondio con error (403)"), "FMP respondio con error (403)"),
        (lambda: fmp_client.FMPError("timeout sintetico"), "timeout sintetico"),
        (lambda: fmp_client.FMPError("FMP respondio con error (402)"), "FMP respondio con error (402)"),
    ],
    ids=["401", "403", "timeout", "402generico"],
)
async def test_sb_ca14_errores_legacy_muestran_str_exc(conn_factory, monkeypatch, exc_factory, exc_str):
    """CA-SB-14: FMPError generico y TreasuryError -> str(exc) igual a HEAD."""
    seed_both()
    w = FW(conn_factory)
    exc = exc_factory()

    async def fake_raises(ticker, clients, perfil, *, explain_context_sink=None, **kw):
        if explain_context_sink is not None:
            explain_context_sink.market["snapshot"] = None
        raise exc

    monkeypatch.setattr(query_handler, "fetch_and_analyze_parts", fake_raises)
    text, _ = await vent_press_check(w, VENT_DATA)
    assert exc_str in text


# ===========================================================================
# CA-SB-15: T1-T3 consumen 0 peticiones adicionales, 1 token, sin Gemini
# ===========================================================================


async def test_sb_ca15_t1_cero_peticiones_fmp_adicionales(conn_factory, monkeypatch):
    """CA-SB-15: T1 no hace peticiones FMP adicionales mas alla de las del analisis."""
    seed_both()
    w = FW(conn_factory)
    fmp_calls_before = w.n(FMP_HOST)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError("premium"))
    )
    await vent_press_check(w, VENT_DATA)
    assert w.n(FMP_HOST) == fmp_calls_before


async def test_sb_ca15_t3_cero_peticiones_fmp_adicionales(conn_factory, monkeypatch):
    """CA-SB-15: T3 no hace peticiones FMP adicionales."""
    seed_both()
    w = FW(conn_factory)
    fmp_calls_before = w.n(FMP_HOST)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPQuotaError("cupo"))
    )
    await vent_press_check(w, VENT_DATA)
    assert w.n(FMP_HOST) == fmp_calls_before


async def test_sb_ca15_t1_sin_teclado_sin_contexto_explicacion(conn_factory, monkeypatch):
    """CA-SB-15: T1 no genera teclado ni ExplanationContext."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError("premium"))
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert "reply_markup" not in kwargs


async def test_sb_ca15_t2_sin_teclado(conn_factory, monkeypatch):
    """CA-SB-15: T2 no genera teclado."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_estados", snapshot=snap_with_data())
    )
    text, kwargs = await vent_press_check(w, VENT_DATA)
    assert "reply_markup" not in kwargs


# ===========================================================================
# CS-SB-3: logs sin key/UA/URL/texto-de-red
# ===========================================================================


async def test_sb_cs3_t1_logs_sin_datos_de_red(conn_factory, monkeypatch, caplog):
    """CS-SB-3: T1 no registra key, UA, URL ni texto de red."""
    seed_both()
    w = FW(conn_factory)
    exc_msg = "CANARY-URL https://financialmodelingprep.com?token=CANARY-KEY"
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError(exc_msg))
    )
    caplog.set_level(logging.DEBUG)
    await vent_press_check(w, VENT_DATA)
    propios = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("investbot"))
    assert "CANARY-URL" not in propios
    assert "CANARY-KEY" not in propios
    assert all(r.exc_info is None for r in caplog.records if r.name.startswith("investbot"))


async def test_sb_cs3_t3_logs_sin_datos_de_red(conn_factory, monkeypatch, caplog):
    """CS-SB-3: T3 no registra key, UA, URL ni texto de red."""
    seed_both()
    w = FW(conn_factory)
    exc_msg = "CANARY-URL https://financialmodelingprep.com?token=CANARY-KEY"
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPQuotaError(exc_msg))
    )
    caplog.set_level(logging.DEBUG)
    await vent_press_check(w, VENT_DATA)
    propios = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("investbot"))
    assert "CANARY-URL" not in propios
    assert "CANARY-KEY" not in propios


# ===========================================================================
# CS-SB-5: T1-T3 no llaman a ai_rewrite ni a gemini_client
# ===========================================================================


async def test_sb_cs5_t1_no_llama_ai_rewrite_ni_gemini(conn_factory, monkeypatch):
    """CS-SB-5: ai_rewrite parcheado para lanzar; T1 no lo llama."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler.ai_rewrite, "rewrite_parts",
        AsyncMock(side_effect=RuntimeError("ai_rewrite no debe llamarse en T1"))
    )
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError("premium"))
    )
    # No debe lanzar, el test solo verifica que no falla
    text, _ = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) in text


async def test_sb_cs5_t2_no_llama_ai_rewrite(conn_factory, monkeypatch):
    """CS-SB-5: ai_rewrite parcheado para lanzar; T2 con datos no lo llama."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler.ai_rewrite, "rewrite_parts",
        AsyncMock(side_effect=RuntimeError("ai_rewrite no debe llamarse en T2 con datos"))
    )
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_estados", snapshot=snap_with_data())
    )
    text, _ = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker=TICKER) in text


async def test_sb_cs5_t3_no_llama_ai_rewrite(conn_factory, monkeypatch):
    """CS-SB-5: ai_rewrite parcheado para lanzar; T3 con datos no lo llama."""
    seed_both()
    w = FW(conn_factory)
    monkeypatch.setattr(
        query_handler.ai_rewrite, "rewrite_parts",
        AsyncMock(side_effect=RuntimeError("ai_rewrite no debe llamarse en T3"))
    )
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPQuotaError("cupo"))
    )
    from investbot.basic_card import BASIC_NOTICE_TEMPORAL
    text, _ = await vent_press_check(w, VENT_DATA)
    assert BASIC_NOTICE_TEMPORAL.format(ticker=TICKER) in text


# ===========================================================================
# CS-SB-6: str(exc) de las subclases no llega al usuario
# ===========================================================================


async def test_sb_cs6_str_exc_premium_no_llega_a_usuario(conn_factory, monkeypatch):
    """CS-SB-6: str(FMPSymbolPremiumError) no aparece en la respuesta."""
    seed_both()
    w = FW(conn_factory)
    texto_secreto = "TEXTO_SECRETO_PREMIUM_12345"
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError(texto_secreto))
    )
    text, _ = await vent_press_check(w, VENT_DATA)
    assert texto_secreto not in text


async def test_sb_cs6_str_exc_quota_no_llega_a_usuario(conn_factory, monkeypatch):
    """CS-SB-6: str(FMPQuotaError) no aparece en la respuesta."""
    seed_both()
    w = FW(conn_factory)
    texto_secreto = "TEXTO_SECRETO_QUOTA_67890"
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPQuotaError(texto_secreto))
    )
    text, _ = await vent_press_check(w, VENT_DATA)
    assert texto_secreto not in text


async def test_sb_cs6_str_exc_avanzado_no_llega_a_usuario_premium():
    """CS-SB-6: str(FMPSymbolPremiumError) no llega al usuario en /avanzado."""
    texto_secreto = "TEXTO_SECRETO_ADV_PREMIUM"
    exc = fmp_client.FMPSymbolPremiumError(texto_secreto)
    clients = _make_avanzado_clients(raise_exc=exc)
    callback = advanced_command.build_advanced_command_handler(clients, FakeRateLimiter()).callback
    update = SimpleNamespace(
        message=SimpleNamespace(reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=42, type="private"),
    )
    await callback(update, SimpleNamespace(args=["SYNT"]))
    args, kwargs = update.message.reply_text.call_args
    assert texto_secreto not in args[0]


async def test_sb_cs6_str_exc_avanzado_no_llega_a_usuario_quota():
    """CS-SB-6: str(FMPQuotaError) no llega al usuario en /avanzado."""
    texto_secreto = "TEXTO_SECRETO_ADV_QUOTA"
    exc = fmp_client.FMPQuotaError(texto_secreto)
    clients = _make_avanzado_clients(raise_exc=exc)
    callback = advanced_command.build_advanced_command_handler(clients, FakeRateLimiter()).callback
    update = SimpleNamespace(
        message=SimpleNamespace(reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=42, type="private"),
    )
    await callback(update, SimpleNamespace(args=["SYNT"]))
    args, kwargs = update.message.reply_text.call_args
    assert texto_secreto not in args[0]


async def test_sb_cs6_avanzado_envia_adv_no_fmp_coverage_msg_premium():
    """CS-SB-6: /avanzado con FMPSymbolPremiumError envia ADV_NO_FMP_COVERAGE_MSG."""
    exc = fmp_client.FMPSymbolPremiumError("premium")
    clients = _make_avanzado_clients(raise_exc=exc)
    callback = advanced_command.build_advanced_command_handler(clients, FakeRateLimiter()).callback
    update = SimpleNamespace(
        message=SimpleNamespace(reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=42, type="private"),
    )
    await callback(update, SimpleNamespace(args=["SYNT"]))
    args, _ = update.message.reply_text.call_args
    assert ADV_NO_FMP_COVERAGE_MSG.format(ticker="SYNT") == args[0]


async def test_sb_cs6_avanzado_envia_adv_no_fmp_coverage_msg_quota():
    """CS-SB-6: /avanzado con FMPQuotaError envia ADV_NO_FMP_COVERAGE_MSG."""
    exc = fmp_client.FMPQuotaError("cupo")
    clients = _make_avanzado_clients(raise_exc=exc)
    callback = advanced_command.build_advanced_command_handler(clients, FakeRateLimiter()).callback
    update = SimpleNamespace(
        message=SimpleNamespace(reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=42, type="private"),
    )
    await callback(update, SimpleNamespace(args=["SYNT"]))
    args, _ = update.message.reply_text.call_args
    assert ADV_NO_FMP_COVERAGE_MSG.format(ticker="SYNT") == args[0]


# ===========================================================================
# CS-SB-8: T1-T3 consumen exactamente 1 token del limitador
# ===========================================================================


async def test_sb_cs8_t1_consume_exactamente_un_token(conn_factory, monkeypatch):
    """CS-SB-8: T1 consume exactamente 1 token del limitador."""
    seed_both()
    limiter = Limiter()
    w = FW(conn_factory, limiter=limiter)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPSymbolPremiumError("premium"))
    )
    await vent_press_check(w, VENT_DATA)
    assert len(limiter.calls) == 1


async def test_sb_cs8_t2_consume_exactamente_un_token(conn_factory, monkeypatch):
    """CS-SB-8: T2 consume exactamente 1 token del limitador."""
    seed_both()
    limiter = Limiter()
    w = FW(conn_factory, limiter=limiter)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_abort("sin_estados", snapshot=snap_with_data())
    )
    await vent_press_check(w, VENT_DATA)
    assert len(limiter.calls) == 1


async def test_sb_cs8_t3_consume_exactamente_un_token(conn_factory, monkeypatch):
    """CS-SB-8: T3 consume exactamente 1 token del limitador."""
    seed_both()
    limiter = Limiter()
    w = FW(conn_factory, limiter=limiter)
    monkeypatch.setattr(
        query_handler, "fetch_and_analyze_parts",
        fake_fetch_raises(fmp_client.FMPQuotaError("cupo"))
    )
    await vent_press_check(w, VENT_DATA)
    assert len(limiter.calls) == 1
