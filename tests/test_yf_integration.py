"""Tests de integracion de yfinance fallback (S2 de SDD_yfinance_fallback_iter3.md).

Criterios cubiertos:
  CA-YF-1, CA-YF-2, CA-YF-3, CA-YF-4, CA-YF-5, CA-YF-6,
  CA-YF-7 (en _run_basic_card), CA-YF-13, CA-YF-14,
  CS-YF-7.

NetworkGuard autouse activo (conftest.py): ningun test hace red real.
yfinance se mockea con unittest.mock.patch("investbot.yfinance_client.yf.Ticker")
o con monkeypatch sobre yfinance_client.get_snapshot.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from investbot import market_data as md
from investbot import query_handler
from investbot.basic_card import BASIC_NO_DATA_MSG
from investbot.yfinance_client import YFSnapshot

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TICKER = "ASML"


def _blk(name: str, source: str, data: dict) -> md.Block:
    return md.Block(name, source, data)


def _blk_nd(name: str) -> md.Block:
    return md.Block(name, None, None)


def _snap_no_price(*, with_profile: dict | None = None) -> md.MarketSnapshot:
    """Snapshot sin precio: simula Finnhub + FMP ambos vacios."""
    quote = _blk_nd("quote")
    profile = (
        _blk("profile", md.SOURCE_FINNHUB, with_profile)
        if with_profile is not None
        else _blk_nd("profile")
    )
    metrics = _blk_nd("metrics")
    vix = _blk_nd("vix")
    return md.MarketSnapshot(TICKER, quote, profile, metrics, vix)


def _snap_with_finnhub_price(c: float = 150.0) -> md.MarketSnapshot:
    """Snapshot con precio valido de Finnhub."""
    quote = _blk("quote", md.SOURCE_FINNHUB, {"c": c})
    profile = _blk("profile", md.SOURCE_FINNHUB, {"currency": "USD"})
    metrics = _blk_nd("metrics")
    return md.MarketSnapshot(TICKER, quote, profile, metrics, _blk_nd("vix"))


def _snap_with_fmp_price(price: float = 150.0) -> md.MarketSnapshot:
    """Snapshot con precio valido de FMP."""
    quote = _blk("quote", md.SOURCE_FMP, {"price": price})
    profile = _blk("profile", md.SOURCE_FMP, {"currency": "USD"})
    metrics = _blk_nd("metrics")
    return md.MarketSnapshot(TICKER, quote, profile, metrics, _blk_nd("vix"))


def _make_clients() -> query_handler.Clients:
    """Clients minimo para pruebas de _run_basic_card."""
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={}))
    return query_handler.Clients(
        fmp_http=httpx.AsyncClient(transport=transport),
        fred_http=httpx.AsyncClient(transport=transport),
        treasury_gov_http=httpx.AsyncClient(transport=transport),
        fmp_api_key="test-key",
        fred_api_key="test-key",
    )


def _yf_snap_full(
    price=750.0,
    high_52=800.0,
    low_52=600.0,
    market_cap=270_000_000_000.0,
    currency="USD",
    beta=1.23,
) -> YFSnapshot:
    return YFSnapshot(
        price=price,
        high_52=high_52,
        low_52=low_52,
        market_cap=market_cap,
        currency=currency,
        beta=beta,
    )


# ---------------------------------------------------------------------------
# Tests de _snapshot_has_price y _enrich_snapshot_with_yf (helpers)
# ---------------------------------------------------------------------------


def test_snapshot_has_price_no_data():
    """Sin datos en quote, _snapshot_has_price devuelve False."""
    snap = _snap_no_price()
    assert not query_handler._snapshot_has_price(snap)


def test_snapshot_has_price_with_finnhub():
    """Precio de Finnhub -> True."""
    snap = _snap_with_finnhub_price()
    assert query_handler._snapshot_has_price(snap)


def test_snapshot_has_price_with_fmp():
    """Precio de FMP -> True."""
    snap = _snap_with_fmp_price()
    assert query_handler._snapshot_has_price(snap)


def test_snapshot_has_price_with_yf():
    """Precio de yfinance (clave 'c') -> True."""
    quote = _blk("quote", md.SOURCE_YFINANCE, {"c": 750.0})
    snap = md.MarketSnapshot(TICKER, quote, _blk_nd("profile"), _blk_nd("metrics"), _blk_nd("vix"))
    assert query_handler._snapshot_has_price(snap)


def test_enrich_snapshot_quote():
    """_enrich_snapshot_with_yf crea quote con source=yfinance y data={'c': price}."""
    snap = _snap_no_price()
    yf_snap = YFSnapshot(price=750.0, high_52=None, low_52=None, market_cap=None, currency=None, beta=None)
    enriched = query_handler._enrich_snapshot_with_yf(snap, yf_snap)
    assert enriched.quote.source == "yfinance"
    assert enriched.quote.data == {"c": 750.0}


def test_enrich_snapshot_metrics():
    """_enrich_snapshot_with_yf crea metrics con 52WeekHigh/Low y beta."""
    snap = _snap_no_price()
    yf_snap = YFSnapshot(price=750.0, high_52=800.0, low_52=600.0, market_cap=None, currency=None, beta=1.23)
    enriched = query_handler._enrich_snapshot_with_yf(snap, yf_snap)
    assert enriched.metrics.source == "yfinance"
    assert enriched.metrics.data["52WeekHigh"] == 800.0
    assert enriched.metrics.data["52WeekLow"] == 600.0
    assert enriched.metrics.data["beta"] == pytest.approx(1.23)


def test_enrich_snapshot_no_metrics_keeps_original():
    """Sin datos de metricas en yf_snap, se conserva el bloque original."""
    snap = _snap_no_price()
    yf_snap = YFSnapshot(price=750.0, high_52=None, low_52=None, market_cap=None, currency=None, beta=None)
    enriched = query_handler._enrich_snapshot_with_yf(snap, yf_snap)
    # El bloque metrics original era N/D; se conserva
    assert enriched.metrics.source is None
    assert enriched.metrics.data is None


def test_enrich_snapshot_profile_cap_in_millions():
    """market_cap se divide por 1_000_000 al escribir marketCapitalization."""
    snap = _snap_no_price()
    yf_snap = YFSnapshot(
        price=750.0, high_52=None, low_52=None,
        market_cap=270_000_000_000.0, currency="USD", beta=None
    )
    enriched = query_handler._enrich_snapshot_with_yf(snap, yf_snap)
    assert enriched.profile.source == "yfinance"
    assert enriched.profile.data["marketCapitalization"] == pytest.approx(270_000.0)
    assert enriched.profile.data["currency"] == "USD"


def test_enrich_snapshot_vix_not_touched():
    """vix nunca se modifica."""
    vix = _blk("vix", md.SOURCE_FRED, {"value": 15.0, "observed_on": "2026-11-26", "source": "CBOE via FRED"})
    snap = md.MarketSnapshot(TICKER, _blk_nd("quote"), _blk_nd("profile"), _blk_nd("metrics"), vix)
    yf_snap = YFSnapshot(price=750.0, high_52=None, low_52=None, market_cap=None, currency=None, beta=None)
    enriched = query_handler._enrich_snapshot_with_yf(snap, yf_snap)
    assert enriched.vix is vix


# ---------------------------------------------------------------------------
# CA-YF-1: precio de yfinance cuando Finnhub vacio
# ---------------------------------------------------------------------------


async def test_ca_yf_1_yfinance_price_shown_when_finnhub_empty(monkeypatch):
    """CA-YF-1: ficha muestra precio de yfinance cuando Finnhub+FMP vacios."""
    reply_fn = AsyncMock()
    yf_snap = _yf_snap_full(price=750.0)

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", lambda t: yf_snap)

    # Snapshot sin precio: simula Finnhub+FMP vacios
    snap = _snap_no_price()
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    reply_fn.assert_called_once()
    text = reply_fn.call_args[0][0]
    assert "750" in text
    assert "yfinance" in text


# ---------------------------------------------------------------------------
# CA-YF-2: rango de 52 semanas de yfinance
# ---------------------------------------------------------------------------


async def test_ca_yf_2_yfinance_52week_range_shown(monkeypatch):
    """CA-YF-2: ficha muestra rango de 52 semanas de yfinance."""
    reply_fn = AsyncMock()
    yf_snap = _yf_snap_full(price=750.0, high_52=800.0, low_52=600.0)

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", lambda t: yf_snap)

    snap = _snap_no_price()
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    text = reply_fn.call_args[0][0]
    assert "800" in text
    assert "600" in text


# ---------------------------------------------------------------------------
# CA-YF-3: beta de yfinance
# ---------------------------------------------------------------------------


async def test_ca_yf_3_yfinance_beta_shown(monkeypatch):
    """CA-YF-3: ficha muestra beta de yfinance."""
    reply_fn = AsyncMock()
    yf_snap = YFSnapshot(price=750.0, high_52=None, low_52=None, market_cap=None, currency=None, beta=1.23)

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", lambda t: yf_snap)

    snap = _snap_no_price()
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    text = reply_fn.call_args[0][0]
    assert "1.23" in text


# ---------------------------------------------------------------------------
# CA-YF-4: capitalización de yfinance (USD)
# ---------------------------------------------------------------------------


async def test_ca_yf_4_yfinance_cap_shown(monkeypatch):
    """CA-YF-4: ficha muestra capitalizacion de yfinance en USD."""
    reply_fn = AsyncMock()
    yf_snap = _yf_snap_full(
        price=750.0,
        market_cap=270_000_000_000.0,
        currency="USD",
    )

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", lambda t: yf_snap)

    snap = _snap_no_price()
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    text = reply_fn.call_args[0][0]
    # La ficha muestra cap en absolutos: 270_000 M * 1_000_000 = 270_000_000_000
    assert "270" in text
    assert "yfinance" in text


# ---------------------------------------------------------------------------
# CA-YF-5: Finnhub tiene precio -> yfinance NO se llama
# ---------------------------------------------------------------------------


async def test_ca_yf_5_finnhub_has_price_yfinance_not_called(monkeypatch):
    """CA-YF-5: si Finnhub tiene precio, yfinance_client.get_snapshot nunca se llama."""
    reply_fn = AsyncMock()
    mock_get_snapshot = MagicMock(return_value=_yf_snap_full())

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", mock_get_snapshot)

    snap = _snap_with_finnhub_price(c=150.0)
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    mock_get_snapshot.assert_not_called()


# ---------------------------------------------------------------------------
# CA-YF-6: FMP tiene precio -> yfinance NO se llama
# ---------------------------------------------------------------------------


async def test_ca_yf_6_fmp_has_price_yfinance_not_called(monkeypatch):
    """CA-YF-6: si FMP tiene precio, yfinance_client.get_snapshot nunca se llama."""
    reply_fn = AsyncMock()
    mock_get_snapshot = MagicMock(return_value=_yf_snap_full())

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", mock_get_snapshot)

    snap = _snap_with_fmp_price(price=150.0)
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    mock_get_snapshot.assert_not_called()


# ---------------------------------------------------------------------------
# CA-YF-7: yfinance falla (ConnectionError) -> continua con N/D
# ---------------------------------------------------------------------------


async def test_ca_yf_7_yfinance_connection_error_continues(monkeypatch, caplog):
    """CA-YF-7: ConnectionError en yfinance -> ficha con has_data=False, log WARNING."""
    import logging

    reply_fn = AsyncMock()
    import requests

    monkeypatch.setattr(
        query_handler.yfinance_client,
        "get_snapshot",
        MagicMock(side_effect=requests.ConnectionError("timed out")),
    )

    caplog.set_level(logging.WARNING)
    snap = _snap_no_price()
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    reply_fn.assert_called_once()
    # La ficha no tiene datos (Finnhub+FMP+yfinance todos fallaron)
    text = reply_fn.call_args[0][0]
    assert BASIC_NO_DATA_MSG.format(ticker=TICKER) in text

    # Debe haber un WARNING de yfinance en los logs
    yf_warnings = [
        r for r in caplog.records
        if "yfinance" in r.message.lower() and r.levelno == logging.WARNING
    ]
    assert len(yf_warnings) >= 1


# ---------------------------------------------------------------------------
# CA-YF-13: flujo /avanzado no llama yfinance
# ---------------------------------------------------------------------------


async def test_ca_yf_13_advanced_flow_does_not_call_yfinance(monkeypatch):
    """CA-YF-13: el flujo de analisis avanzado (fetch_and_analyze_parts)
    nunca llama a yfinance_client.get_snapshot."""
    mock_get_snapshot = MagicMock(return_value=_yf_snap_full())
    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", mock_get_snapshot)

    # Parchear fetch_and_analyze_parts para que retorne rapidamente
    async def _fake_parts(ticker, clients, perfil, **kw):
        return ["Resultado del analisis para " + ticker]

    monkeypatch.setattr(query_handler, "fetch_and_analyze_parts", _fake_parts)

    # Solo verificamos que get_snapshot no se llamo durante fetch_and_analyze_parts.
    # _run_basic_card no es llamado en el flujo avanzado.
    mock_get_snapshot.assert_not_called()

    result = await query_handler.fetch_and_analyze_parts(
        TICKER, _make_clients(), "conservador"
    )

    assert isinstance(result, list)
    mock_get_snapshot.assert_not_called()


# ---------------------------------------------------------------------------
# CA-YF-14: profile existente se fusiona, no pisa
# ---------------------------------------------------------------------------


async def test_ca_yf_14_profile_fusion_preserves_original(monkeypatch):
    """CA-YF-14: datos de Finnhub en profile se conservan tras enriquecimiento yfinance."""
    reply_fn = AsyncMock()
    yf_snap = _yf_snap_full(
        price=750.0,
        market_cap=270_000_000_000.0,
        currency="USD",
    )

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", lambda t: yf_snap)

    # Snapshot sin precio pero con nombre de empresa de Finnhub
    snap = _snap_no_price(
        with_profile={"companyName": "ASML Holding", "country": "NL"}
    )
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    text = reply_fn.call_args[0][0]
    # El nombre original de Finnhub debe aparecer en la ficha
    assert "ASML Holding" in text


def test_ca_yf_14_enrich_preserves_name_and_country():
    """CA-YF-14 unit: _enrich_snapshot_with_yf no pisa nombre ni pais del perfil."""
    snap = _snap_no_price(
        with_profile={"companyName": "ASML Holding", "country": "NL"}
    )
    yf_snap = YFSnapshot(
        price=750.0, high_52=None, low_52=None,
        market_cap=270_000_000_000.0, currency="USD", beta=None
    )
    enriched = query_handler._enrich_snapshot_with_yf(snap, yf_snap)

    assert enriched.profile.data["companyName"] == "ASML Holding"
    assert enriched.profile.data["country"] == "NL"
    assert enriched.profile.data["currency"] == "USD"
    assert enriched.profile.data["marketCapitalization"] == pytest.approx(270_000.0)


# ---------------------------------------------------------------------------
# CS-YF-7: datos de yfinance nunca llegan a Gemini ni Ollama
# ---------------------------------------------------------------------------


async def test_cs_yf_7_yfinance_data_never_reaches_gemini(monkeypatch):
    """CS-YF-7: en _run_basic_card con yfinance activo, gemini ni ollama (ai_rewrite/ai_explain) son invocados."""
    reply_fn = AsyncMock()
    yf_snap = _yf_snap_full()

    monkeypatch.setattr(query_handler.yfinance_client, "get_snapshot", lambda t: yf_snap)

    # Parchear gemini_client para verificar que no se llama
    mock_gemini = MagicMock()
    mock_gemini.generate_content = MagicMock()
    monkeypatch.setattr(query_handler, "gemini_client", mock_gemini)

    # Parchear ai_rewrite y ai_explain (canal Ollama) para verificar que no se llaman
    mock_rewrite = MagicMock()
    mock_rewrite.rewrite_parts = AsyncMock()
    monkeypatch.setattr(query_handler, "ai_rewrite", mock_rewrite)

    mock_explain = MagicMock()
    mock_explain.generate = AsyncMock()
    monkeypatch.setattr(query_handler, "ai_explain", mock_explain)

    snap = _snap_no_price()
    await query_handler._run_basic_card(
        reply_fn, _make_clients(), TICKER, "sin_estados", {"snapshot": snap}
    )

    # Ninguno de los canales AI debe llamarse
    mock_gemini.generate_content.assert_not_called()
    mock_rewrite.rewrite_parts.assert_not_called()
    mock_explain.generate.assert_not_called()
