"""S4c de SDD_sin_parte_gratuita_iter2.md: resolucion por forma,
NO_MATCHES_SEARCH_LIMITED_MSG, T4.

CA-SB-17, 17b, 18, 15; CS-SB-3, 5, 7, 8 (T4). Sin red real:
NetworkGuard autouse activo; datos 100 % sinteticos. Escapes Unicode como \\uXXXX.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest

from investbot import fmp_client, query_handler
from investbot import market_data as md
from investbot import symbol_resolver as sr
from investbot.basic_card import BASIC_NO_DATA_MSG, NO_MATCHES_SEARCH_LIMITED_MSG
from investbot.query_handler import NO_MATCHES_US_MSG
from investbot.symbol_resolver import (
    NOTE_FMP_LIMITADO,
    NOTE_FINNHUB_EMPTY,
    Candidate,
    Resolution,
    SymbolResolver,
)

from .rt_helpers import (
    COMPANIES_PATH,
    FH_HOST,
    FH_KEY,
    FUNDS_PATH,
    SEC_HOST,
    SEARCH_PATH,
    Clock,
    Dispatcher,
    company_body,
    make_finnhub_client,
    make_sec_client,
    mf_body,
    reset_sec_caches,
    search_body,
    seed_funds,
)
from .test_rt_resolver import (
    FMP_HOST,
    FMP_KEY,
    FMP_SEARCH,
    SEARCH as FH_SEARCH,
    World,
    seed_both,
)
from .test_rt_resolver import _reset  # noqa: F401  autouse: limpia caches SEC
from .test_rt_handler_flujo import (
    CHAT,
    HW,
    Limiter,
    callback_update,
    conn_factory,  # noqa: F401  fixture
    text_update,
)
from .test_rt_ficha_handler import FW, fh_routes

TICKER = "ZZTK"
TICKER_BRK = "BRK-B"
FH_QUOTE = "/api/v1/quote"
FH_PROFILE = "/api/v1/stock/profile2"
FH_METRIC = "/api/v1/stock/metric"
FMP_QUOTE = "/stable/quote"
FMP_PROFILE = "/stable/profile"


# ---------------------------------------------------------------------------
# Helpers de resolver
# ---------------------------------------------------------------------------


def _make_premium_raiser():
    async def raise_premium(client, key, q):
        raise fmp_client.FMPSymbolPremiumError("sintetico-premium")
    return raise_premium


def _make_quota_raiser():
    async def raise_quota(client, key, q):
        raise fmp_client.FMPQuotaError("sintetico-quota")
    return raise_quota


def _make_generic_raiser():
    async def raise_generic(client, key, q):
        raise fmp_client.FMPError("FMP respondio con un error (402). Intenta mas tarde.")
    return raise_generic


# ---------------------------------------------------------------------------
# CA-SB-17: resolucion por forma en el resolver
# ---------------------------------------------------------------------------


async def test_sb_ca17_ticker_finnhub_off_fmp_premium_da_form(monkeypatch):
    """CA-SB-17: TICKER sin hit SEC, Finnhub apagado, FMP premium -> source=form."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    w = World(sec=False, finnhub=False)
    res = await w.resolve(TICKER)
    assert res.status == "resolved"
    assert res.source == "form"
    assert len(res.candidates) == 1
    c = res.candidates[0]
    assert c.symbol == TICKER
    assert c.name is None
    assert c.kind == "unknown"
    assert c.source == "form"
    assert NOTE_FMP_LIMITADO in res.notes
    assert NOTE_FINNHUB_EMPTY not in res.notes


async def test_sb_ca17_ticker_finnhub_off_fmp_quota_da_form(monkeypatch):
    """CA-SB-17: TICKER sin hit SEC, Finnhub apagado, FMP cupo -> source=form."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_quota_raiser())
    w = World(sec=False, finnhub=False)
    res = await w.resolve(TICKER)
    assert res.status == "resolved"
    assert res.source == "form"
    assert NOTE_FMP_LIMITADO in res.notes


async def test_sb_ca17_ticker_finnhub_down_fmp_premium_da_form(monkeypatch):
    """CA-SB-17: TICKER sin hit SEC, Finnhub caido (NOTE_FINNHUB_DOWN), FMP premium -> source=form."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    # Finnhub on pero la ruta devuelve 500 -> NOTE_FINNHUB_DOWN (no concluyente)
    w = World(
        {FH_SEARCH: httpx.Response(500)},
        sec=False,
        finnhub=True,
    )
    res = await w.resolve(TICKER)
    assert res.status == "resolved"
    assert res.source == "form"
    assert NOTE_FMP_LIMITADO in res.notes


async def test_sb_ca17_name_fmp_premium_da_none_con_fmp_limitado(monkeypatch):
    """CA-SB-17: NAME + premium -> none + NOTE_FMP_LIMITADO."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    w = World(finnhub=False, sec=False)
    res = await w.resolve("empresa sintetica")
    assert res.status == "none"
    assert NOTE_FMP_LIMITADO in res.notes
    assert res.source is None
    assert len(res.candidates) == 0


async def test_sb_ca17_finnhub_empty_valido_fmp_premium_da_none_finnhub_empty(monkeypatch):
    """CA-SB-17: Finnhub empty valido (NOTE_FINNHUB_EMPTY) + FMP premium -> none + NOTE_FINNHUB_EMPTY, sin NOTE_FMP_LIMITADO."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    # Finnhub on y retorna resultado vacio valido (count=0)
    w = World({FH_SEARCH: search_body([])}, sec=False, finnhub=True)
    res = await w.resolve(TICKER)
    assert res.status == "none"
    assert NOTE_FINNHUB_EMPTY in res.notes
    assert NOTE_FMP_LIMITADO not in res.notes


async def test_sb_ca17_error_generico_fmp_produce_status_error(monkeypatch):
    """CA-SB-17: FMPError generico (no premium/quota) -> status=error + str(exc)."""
    exc_msg = "FMP respondio con un error (402). Intenta mas tarde."

    async def raise_generic(client, key, q):
        raise fmp_client.FMPError(exc_msg)

    monkeypatch.setattr(sr.fmp_client, "search_company", raise_generic)
    w = World(finnhub=False, sec=False)
    res = await w.resolve(TICKER)
    assert res.status == "error"
    assert res.message == exc_msg
    assert NOTE_FMP_LIMITADO not in res.notes


# ---------------------------------------------------------------------------
# CA-SB-17b: INVALID + premium/quota
# ---------------------------------------------------------------------------


async def test_sb_ca17b_invalid_fmp_premium_da_none_fmp_limitado(monkeypatch):
    """CA-SB-17b: INVALID + FMPSymbolPremiumError -> none + NOTE_FMP_LIMITADO, sin str(exc)."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    w = World(finnhub=False, sec=False)
    # "!!!!" es INVALID (no es ticker ni nombre valido)
    res = await w.resolve("!!!!")
    assert res.status == "none"
    assert NOTE_FMP_LIMITADO in res.notes
    assert res.message is None


async def test_sb_ca17b_invalid_fmp_quota_da_none_fmp_limitado(monkeypatch):
    """CA-SB-17b: INVALID + FMPQuotaError -> none + NOTE_FMP_LIMITADO, sin str(exc)."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_quota_raiser())
    w = World(finnhub=False, sec=False)
    res = await w.resolve("!!!!")
    assert res.status == "none"
    assert NOTE_FMP_LIMITADO in res.notes
    assert res.message is None


async def test_sb_ca17b_invalid_fmp_premium_handler_envia_search_limited_msg(
    conn_factory, monkeypatch
):
    """CA-SB-17b: INVALID en handle_text con FMP premium -> NO_MATCHES_SEARCH_LIMITED_MSG, sin str(exc)."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    w = HW(conn_factory, {FH_SEARCH: search_body([])}, resolver="full", finnhub_search=False)
    text, kwargs = await w.say("!!!!")
    assert NO_MATCHES_SEARCH_LIMITED_MSG.format(query="!!!!") == text
    assert "parse_mode" not in kwargs
    assert "sintetico-premium" not in text


# ---------------------------------------------------------------------------
# CA-SB-18: log del resolver con source=form
# ---------------------------------------------------------------------------


async def test_sb_ca18_log_resolver_source_form(monkeypatch, caplog):
    """CA-SB-18: el log del resolver usa source=form con el formato correcto."""
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    caplog.set_level(logging.INFO)
    w = World(sec=False, finnhub=False)
    await w.resolve(TICKER)
    msgs = [r.getMessage() for r in caplog.records if r.name == "investbot.symbol_resolver"]
    assert any(
        f"resolver shape=TICKER source=form status=resolved n=1" in m
        for m in msgs
    ), msgs


# ---------------------------------------------------------------------------
# CA-SB-15: T4 en handle_text
# ---------------------------------------------------------------------------


def _form_resolution(ticker):
    return Resolution(
        "resolved",
        (Candidate(ticker, None, "unknown", "form"),),
        "form",
        notes=(NOTE_FMP_LIMITADO,),
    )


def _patch_resolver_form(monkeypatch, w, ticker):
    """Hace que el resolver de w devuelva source=form para cualquier consulta."""
    async def mock_resolve(query):
        return _form_resolution(ticker)
    monkeypatch.setattr(w.clients.resolver, "resolve", mock_resolve)


async def test_sb_ca15_t4_envia_ficha_basica(conn_factory, monkeypatch):
    """CA-SB-15: T4 llama a _run_basic_card con reason=sin_busqueda."""
    w = FW(conn_factory)
    _patch_resolver_form(monkeypatch, w, TICKER)
    text, kwargs = await w.say(TICKER)
    # Con Finnhub devolviendo datos validos, has_data=True -> Markdown
    assert kwargs.get("parse_mode") == "Markdown"


async def test_sb_ca15_t4_sin_precio_envia_basic_no_data_msg(conn_factory, monkeypatch):
    """CA-SB-15: T4 sin precio en Finnhub -> BASIC_NO_DATA_MSG (no afirma que el simbolo exista)."""
    # FH routes sin datos validos de precio
    routes = {
        (FH_HOST, FH_QUOTE): {"c": 0, "t": 0},
        (FH_HOST, FH_PROFILE): {},
        (FH_HOST, FH_METRIC): {"metric": {}},
        (FMP_HOST, FMP_QUOTE): [],
        (FMP_HOST, FMP_PROFILE): [],
    }
    w = FW(conn_factory, routes=routes)
    _patch_resolver_form(monkeypatch, w, TICKER)
    text, kwargs = await w.say(TICKER)
    assert BASIC_NO_DATA_MSG.format(ticker=TICKER) == text
    assert "parse_mode" not in kwargs


async def test_sb_ca15_t4_maximo_3_peticiones_finnhub(conn_factory, monkeypatch):
    """CA-SB-15: T4 hace <= 3 peticiones a Finnhub (quote + profile2 + metric)."""
    w = FW(conn_factory)
    _patch_resolver_form(monkeypatch, w, TICKER)
    await w.say(TICKER)
    n_fh = w.n(FH_HOST)
    assert n_fh <= 3, f"Esperaba <= 3 peticiones a Finnhub, se hicieron {n_fh}"


async def test_sb_ca15_t4_maximo_2_peticiones_fmp_adicionales(conn_factory, monkeypatch):
    """CA-SB-15: T4 hace <= 2 peticiones FMP de mercado (fallbacks de quote/profile).

    Los fallbacks retornan [] (None), que queda en el memo de build_fmp_fallbacks;
    la llamada de metrics() reutiliza el memo sin generar una tercera peticion FMP.
    """
    # Finnhub falla para todos los bloques; FMP retorna [] (not raise) -> None en memo
    routes = {
        (FH_HOST, FH_QUOTE): httpx.Response(500),
        (FH_HOST, FH_PROFILE): httpx.Response(500),
        (FH_HOST, FH_METRIC): httpx.Response(500),
        (FMP_HOST, FMP_QUOTE): [],   # get_quote -> None, se cachea en memo
        (FMP_HOST, FMP_PROFILE): [], # get_profile -> None, se cachea en memo
    }
    w = FW(conn_factory, routes=routes)
    _patch_resolver_form(monkeypatch, w, TICKER)
    await w.say(TICKER)
    n_fmp = w.n(FMP_HOST)
    # Exactamente 2 peticiones FMP de mercado (quote + profile como fallback)
    assert n_fmp <= 2, f"Esperaba <= 2 peticiones FMP de mercado, se hicieron {n_fmp}"


# ---------------------------------------------------------------------------
# CS-SB-7: T4 no tiene ExplanationContext ni teclado xp:
# ---------------------------------------------------------------------------


async def test_sb_cs7_t4_no_genera_teclado_xp(conn_factory, monkeypatch):
    """CS-SB-7: T4 no produce botones xp: en la respuesta."""
    w = FW(conn_factory)
    _patch_resolver_form(monkeypatch, w, TICKER)
    text, kwargs = await w.say(TICKER)
    assert "reply_markup" not in kwargs


async def test_sb_cs7_name_invalid_no_dispara_t4(conn_factory, monkeypatch):
    """CS-SB-7: forma NAME/INVALID nunca dispara T4 (no llega a _run_basic_card via source=form)."""
    # NAME y INVALID no dan source=form -> van a none -> NO_MATCHES_*
    monkeypatch.setattr(sr.fmp_client, "search_company", _make_premium_raiser())
    w = HW(conn_factory, {FH_SEARCH: search_body([])}, resolver="full", finnhub_search=False)

    # NAME
    text_name, _ = await w.say("empresa sintetica SA")
    assert NO_MATCHES_SEARCH_LIMITED_MSG.format(query="empresa sintetica SA") == text_name

    # INVALID
    text_inv, _ = await w.say("!!!!")
    assert NO_MATCHES_SEARCH_LIMITED_MSG.format(query="!!!!") == text_inv


# ---------------------------------------------------------------------------
# CS-SB-5: T4 no llama a ai_rewrite ni gemini_client
# ---------------------------------------------------------------------------


async def test_sb_cs5_t4_no_llama_ai_rewrite_ni_gemini(conn_factory, monkeypatch):
    """CS-SB-5: T4 no llama ai_rewrite.rewrite_parts ni gemini_client.generate_text."""
    w = FW(conn_factory)
    _patch_resolver_form(monkeypatch, w, TICKER)

    rewrite_calls = []
    gemini_calls = []

    async def spy_rewrite(parts, config, **kw):
        rewrite_calls.append(parts)
        raise AssertionError("ai_rewrite no debe llamarse en T4")

    async def spy_gemini(*a, **kw):
        gemini_calls.append(a)
        raise AssertionError("gemini_client no debe llamarse en T4")

    monkeypatch.setattr(query_handler.ai_rewrite, "rewrite_parts", spy_rewrite)
    monkeypatch.setattr(query_handler.gemini_client, "generate_text", spy_gemini)

    await w.say(TICKER)  # no debe lanzar
    assert not rewrite_calls
    assert not gemini_calls


# ---------------------------------------------------------------------------
# CS-SB-8: exactamente 1 token del limitador en T4
# ---------------------------------------------------------------------------


async def test_sb_cs8_t4_consume_exactamente_1_token(conn_factory, monkeypatch):
    """CS-SB-8: T4 consume exactamente 1 token del limitador de tasa."""
    w = FW(conn_factory)
    _patch_resolver_form(monkeypatch, w, TICKER)
    await w.say(TICKER)
    assert len(w.limiter.calls) == 1


# ---------------------------------------------------------------------------
# CS-SB-3: caplog de T4 sin key/UA/URL/texto de red
# ---------------------------------------------------------------------------


async def test_sb_cs3_t4_caplog_sin_datos_sensibles(conn_factory, monkeypatch, caplog):
    """CS-SB-3: T4 no loguea key, UA, URL ni texto de red."""
    from .rt_helpers import UA
    from .test_rt_resolver import FMP_KEY

    w = FW(conn_factory)
    _patch_resolver_form(monkeypatch, w, TICKER)

    # Forzar error de red para provocar un log de error
    async def raise_fetch(*a, **kw):
        raise RuntimeError("CANARY-URL https://finnhub.io/api/v1?token=" + FH_KEY)

    monkeypatch.setattr(w.clients.market_data, "fetch", raise_fetch)

    caplog.set_level(logging.DEBUG)
    await w.say(TICKER)

    propios = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("investbot"))
    for prohibido in ("CANARY", FH_KEY, FMP_KEY, UA, "http", "token"):
        assert prohibido not in propios, f"Encontrado prohibido: {prohibido!r}"
    assert all(r.exc_info is None for r in caplog.records if r.name.startswith("investbot"))
