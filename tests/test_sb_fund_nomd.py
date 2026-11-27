"""CA-SB-16: fondo conocido por la SEC sin `Clients.market_data` (D-SB-1).

`_is_fund` ya no requiere `market_data`; `_run_fund_card` crea un servicio
efimero con respaldos FMP cuando `clients.market_data is None`.

Sin red real: `Dispatcher` con rutas sinteticas; datos 100 % sinteticos.
Escapes Unicode como `\\uXXXX`. Reutiliza `rt_helpers.py`, `Dispatcher`,
`fh_routes`, `FW` de `test_rt_ficha_handler.py`.
"""

from __future__ import annotations

import httpx
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from investbot import query_handler
from investbot.fund_card import FUND_NO_DATA_MSG

from .rt_helpers import FH_HOST, seed_funds
from .test_rt_ficha_handler import (
    FMP_PROFILE,
    FMP_QUOTE,
    FW,
    fresh,
    fh_routes,
    is_card,
    seed_both,
)
from .test_rt_handler_flujo import (
    FMP_HOST,
    conn_factory,  # noqa: F401  (fixture reutilizada)
    _reset,  # noqa: F401  (autouse: limpia caches SEC)
)

FMP_QUOTE_ROUTE = (FMP_HOST, FMP_QUOTE)
FMP_PROFILE_ROUTE = (FMP_HOST, FMP_PROFILE)

# Respuestas sinteticas de FMP para un fondo con datos de precio validos.
_FMP_FUND_QUOTE = {"price": 123.45, "yearHigh": 150.0, "yearLow": 100.0}
_FMP_FUND_PROFILE = {"companyName": "Fondo Sintetico SA", "currency": "USD"}


def _fmp_routes_datos():
    """Rutas FMP con precio real: verifica que el servicio efimero obtiene datos."""
    return {
        FMP_QUOTE_ROUTE: fresh(lambda r: httpx.Response(200, json=[_FMP_FUND_QUOTE])),
        FMP_PROFILE_ROUTE: fresh(lambda r: httpx.Response(200, json=[_FMP_FUND_PROFILE])),
    }


def _fmp_routes_premium():
    """Rutas FMP que devuelven 402 premium (FMPSymbolPremiumError)."""
    body = "This is a special endpoint query: symbol not available on this plan"
    premium = fresh(lambda r: httpx.Response(402, text=body))
    return {
        FMP_QUOTE_ROUTE: premium,
        FMP_PROFILE_ROUTE: premium,
    }


# ===================== Tres puntos de entrada: handle_text, tk:, vent: =====================


async def test_sb_ca16_handle_text_entra_a_fund_card_sin_market_data(conn_factory):
    """D-SB-1: handle_text va a la ficha de fondo aunque market_data=None.
    Mutacion M-SB-2 detectada: si _is_fund vuelve a exigir market_data,
    el flujo va al escenario en vez de a la ficha y este test falla."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, market="off")
    text, kwargs = await w.say("smh")
    # Con market_data=None y sin rutas FMP configuradas, el servicio efimero
    # obtiene 404 de FMP -> FUND_NO_DATA_MSG (texto plano, sin parse_mode).
    assert text == FUND_NO_DATA_MSG.format(ticker="SMH")
    assert kwargs == {}
    assert w.n(FH_HOST) == 0  # ningun llamado a Finnhub: servicio efimero sin cliente FH


async def test_sb_ca16_tk_entra_a_fund_card_sin_market_data(conn_factory):
    """D-SB-1: callback tk: va a la ficha de fondo aunque market_data=None."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, market="off")
    text, kwargs = await w.press("tk:SMH")
    assert text == FUND_NO_DATA_MSG.format(ticker="SMH")
    assert kwargs == {}
    assert w.n(FH_HOST) == 0


async def test_sb_ca16_vent_entra_a_fund_card_sin_market_data(conn_factory):
    """D-SB-1: _run_analysis detecta el fondo y va a la ficha (sin analysis de empresa)."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, market="off")
    query = await w.vent_press("vent:SMH:conservador:12")
    (body,), kw = query.edit_message_text.call_args
    assert body == FUND_NO_DATA_MSG.format(ticker="SMH")
    assert w.n(FH_HOST) == 0


# ===================== Servicio efimero y FMP fallbacks ===========================


async def test_sb_ca16_ephemeral_service_usa_fmp_fallbacks_con_datos(conn_factory):
    """D-SB-1: el servicio efimero obtiene precio real desde FMP -> ficha con datos."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fmp_routes=_fmp_routes_datos(), market="off")
    text, kwargs = await w.say("smh")
    # Con datos de FMP, build_fund_card devuelve la ficha completa (no FUND_NO_DATA_MSG).
    assert is_card(text)
    assert "123.45" in text  # precio de _FMP_FUND_QUOTE
    assert w.n(FH_HOST) == 0  # servicio efimero no tiene cliente Finnhub


async def test_sb_ca16_fmp_premium_da_fund_no_data_msg(conn_factory):
    """D-SB-1: FMPSymbolPremiumError -> FUND_NO_DATA_MSG (texto del plan no aparece)."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fmp_routes=_fmp_routes_premium(), market="off")
    text, kwargs = await w.say("smh")
    assert text == FUND_NO_DATA_MSG.format(ticker="SMH")
    assert kwargs == {}
    assert "plan gratuito" not in text
    # El texto crudo de FMP (mensaje de error) no debe colarse en la respuesta.
    assert "special endpoint" not in text
    assert "symbol not available" not in text


async def test_sb_ca16_nunca_plan_gratuito_ni_texto_fmp_en_tk(conn_factory):
    """D-SB-1: nunca aparece texto de FMP ni 'plan gratuito' via tk:."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fmp_routes=_fmp_routes_premium(), market="off")
    text, kwargs = await w.press("tk:SMH")
    assert "plan gratuito" not in text
    assert "special endpoint" not in text
    assert "symbol not available" not in text


# ===================== _is_fund sin resolver ======================================


async def test_sb_ca16_is_fund_false_sin_resolver(conn_factory):
    """D-SB-1: _is_fund retorna False si clients.resolver es None, incluso sin market_data.
    La raiz es que M-RT-6 requiere evidencia positiva de fondo; sin resolver no la hay."""
    seed_funds(["SMH"])
    w = FW(conn_factory, resolver="none", market="off")
    # _is_fund debe retornar False directamente cuando resolver=None.
    result = await query_handler._is_fund(w.clients, "SMH")
    assert result is False


async def test_sb_ca16_sin_resolver_sigue_flujo_de_empresa(conn_factory):
    """D-SB-1: sin resolver el fondo no da la ficha; va al flujo normal (escenario)."""
    seed_funds(["SMH"])
    w = FW(conn_factory, resolver="none", market="off",
           fmp_routes={("financialmodelingprep.com", "/stable/search-symbol"): [
               {"symbol": "SMH", "name": "Fondo Sintetico"}]})
    text, kwargs = await w.say("smh")
    # Sin resolver -> _is_fund False -> pregunta escenario (no ficha de fondo).
    assert text == query_handler.ASK_ESCENARIO_MSG


# ===================== Servicio efimero via tk: y vent: con datos =================


async def test_sb_ca16_tk_ephemeral_con_datos_muestra_ficha_real(conn_factory):
    """D-SB-1: el servicio efimero obtiene datos via tk: -> ficha real (no FUND_NO_DATA_MSG)."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fmp_routes=_fmp_routes_datos(), market="off")
    text, kwargs = await w.press("tk:SMH")
    assert is_card(text)
    assert "123.45" in text
    assert w.n(FH_HOST) == 0


async def test_sb_ca16_vent_ephemeral_con_datos_muestra_ficha_real(conn_factory):
    """D-SB-1: el servicio efimero obtiene datos via vent: -> ficha real."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fmp_routes=_fmp_routes_datos(), market="off")
    query = await w.vent_press("vent:SMH:conservador:12")
    (body,), kw = query.edit_message_text.call_args
    assert is_card(body)
    assert "123.45" in body
    assert w.n(FH_HOST) == 0


# ===================== _AnalysisSink ============================================


async def test_sb_ca16_analysis_sink_es_falso_cuando_vacio():
    """D-SB-1: _AnalysisSink vacio es falso (compatibilidad con el guard de Gemini)."""
    sink = query_handler._AnalysisSink()
    assert not sink  # dict vacio -> falsy


async def test_sb_ca16_analysis_sink_tiene_atributo_market():
    """D-SB-1: _AnalysisSink expone el atributo market para el poblado incremental."""
    sink = query_handler._AnalysisSink()
    assert hasattr(sink, "market")
    assert isinstance(sink.market, dict)
    assert len(sink.market) == 0


async def test_sb_ca16_analysis_sink_acepta_operaciones_de_dict():
    """D-SB-1: _AnalysisSink es un dict real (update, [], bool post-update)."""
    sink = query_handler._AnalysisSink()
    sink.update(company_name="Acme", precio_actual=100.0)
    assert sink["company_name"] == "Acme"
    assert bool(sink)  # truthy despues de update


async def test_sb_ca16_market_attr_no_afecta_bool_del_sink():
    """D-SB-1: escribir en sink.market no convierte el sink en truthy."""
    sink = query_handler._AnalysisSink()
    sink.market["quote"] = {"price": 50.0}
    # solo el atributo market fue modificado, no el dict (sink) en si
    assert not sink  # sigue falso hasta que se llame a sink.update(...)


async def test_sb_ca16_fmp_premium_via_vent_da_fund_no_data_msg(conn_factory):
    """D-SB-1: FMPSymbolPremiumError via vent: -> FUND_NO_DATA_MSG (texto plano)."""
    seed_both(funds=("SMH",))
    w = FW(conn_factory, fmp_routes=_fmp_routes_premium(), market="off")
    query = await w.vent_press("vent:SMH:optimista:20")
    (body,), kw = query.edit_message_text.call_args
    assert body == FUND_NO_DATA_MSG.format(ticker="SMH")
    assert "plan gratuito" not in body


# ===================== Cobertura D-SB-1: anotacion de excepcion en _mkt ============


async def test_sb_ca16_analysis_sink_market_anotado_en_excepcion_de_fundamentals():
    """D-SB-1: cuando fundamentals.get() lanza, el except block anota _mkt.
    Cubre las lineas 434-435 de query_handler (abort_reason y fallback_codes)."""
    from investbot import fmp_client, fundamentals as fundamentals_mod
    from investbot.query_handler import Clients, _AnalysisSink, fetch_and_analyze_parts

    class _FundamentalsRaises:
        """Stub que lanza RuntimeError con fallback_codes al llamar a .get()."""
        async def get(self, ticker, *, quarters, skip_own_metrics):
            exc = RuntimeError("fundamentals no disponibles")
            exc.fallback_codes = ("CODE_TEST",)
            raise exc

    mock_http = MagicMock(spec=httpx.AsyncClient)

    with patch.object(fmp_client, "get_quote", new=AsyncMock(return_value={})), \
         patch.object(fmp_client, "get_profile", new=AsyncMock(return_value={})):
        clients = Clients(
            fmp_http=mock_http,
            fred_http=mock_http,
            treasury_gov_http=mock_http,
            fmp_api_key="test_key",
            fred_api_key=None,
            fundamentals=_FundamentalsRaises(),
            market_data=None,
        )
        sink = _AnalysisSink()
        with pytest.raises(RuntimeError):
            await fetch_and_analyze_parts("AAPL", clients, "conservador",
                                          explain_context_sink=sink)

    # Las lineas 434-435 deben haber anotado el sink antes de relanzar.
    assert sink.market.get("abort_reason") is None
    assert sink.market.get("fallback_codes") == ("CODE_TEST",)
