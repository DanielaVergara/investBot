"""S1 de SDD_sin_parte_gratuita_iter2.md: subclases de `FMPError` (CA-SB-1), premium anual en
`FmpProvider` (CA-SB-2) y las partes de unidad de CS-SB-3 y CS-SB-6. Sin red real
(`MockTransport`); datos sinteticos. Escapes Unicode como `\\uXXXX`."""

from __future__ import annotations

import logging
import traceback

import httpx
import pytest

from investbot import fmp_client, fmp_provider
from investbot.fundamentals import ProviderUnavailable

KEY = "CANARY-SB-FMP-KEY-0123456789"
PREMIUM_BODY = "Special Endpoint : this symbol is not available under your current subscription"
QUOTA_STR = (
    "Parece que se acab\u00f3 el cupo diario de FMP (250 requests/d\u00eda "
    "del plan gratuito). Intenta ma\u00f1ana."
)
PREMIUM_STR = (
    "El ticker ZZSB no est\u00e1 disponible en el plan gratuito de FMP para esta "
    "consulta. Prueba con otro ticker."
)
GENERIC_BASE_STR = "FMP respondi\u00f3 con un error (402). Intenta m\u00e1s tarde."


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def call(handler, params=None):
    http = client(handler)
    try:
        return await fmp_client._get(
            http, "/quote", params if params is not None else {"symbol": "ZZSB", "apikey": KEY},
            endpoint_label="quote",
        )
    finally:
        await http.aclose()


async def raised(handler, params=None) -> fmp_client.FMPError:
    with pytest.raises(fmp_client.FMPError) as info:
        await call(handler, params)
    return info.value


def resp(status, text=""):
    return lambda request: httpx.Response(status, text=text)


def boom(exc):
    def handler(request):
        raise exc

    return handler


# =============================== CA-SB-1 ==========================================


def test_sb_ca1_las_subclases_son_de_fmperror_y_distintas_entre_si():
    assert issubclass(fmp_client.FMPSymbolPremiumError, fmp_client.FMPError)
    assert issubclass(fmp_client.FMPQuotaError, fmp_client.FMPError)
    assert not issubclass(fmp_client.FMPQuotaError, fmp_client.FMPSymbolPremiumError)
    assert not issubclass(fmp_client.FMPSymbolPremiumError, fmp_client.FMPQuotaError)


async def test_sb_ca1_429_es_fmpquotaerror_con_el_str_de_head():
    exc = await raised(resp(429))
    assert type(exc) is fmp_client.FMPQuotaError
    assert str(exc) == QUOTA_STR and exc.args == (QUOTA_STR,)


async def test_sb_ca1_402_de_simbolo_premium_es_la_subclase_con_el_str_de_head():
    exc = await raised(resp(402, PREMIUM_BODY))
    assert type(exc) is fmp_client.FMPSymbolPremiumError
    assert str(exc) == PREMIUM_STR


async def test_sb_ca1_402_premium_sin_symbol_en_params_usa_este_ticker():
    exc = await raised(resp(402, PREMIUM_BODY), params={"query": "x", "apikey": KEY})
    assert type(exc) is fmp_client.FMPSymbolPremiumError
    assert str(exc).startswith("Este ticker no est\u00e1 disponible en el plan gratuito de FMP")


@pytest.mark.parametrize(
    "handler,texto",
    [
        (resp(402, "Payment Required"), GENERIC_BASE_STR),
        (resp(402, ""), GENERIC_BASE_STR),
        (resp(402, "special endpoint"), GENERIC_BASE_STR),  # sin "symbol": no es premium
        (resp(401), "La API key de FMP parece inv\u00e1lida o vencida. Revisa la configuraci\u00f3n del bot."),
        (resp(403), "La API key de FMP parece inv\u00e1lida o vencida. Revisa la configuraci\u00f3n del bot."),
        (resp(500), "FMP respondi\u00f3 con un error (500). Intenta m\u00e1s tarde."),
        (boom(httpx.ReadTimeout("t")), "FMP no respondi\u00f3 a tiempo. Intenta de nuevo en unos minutos."),
        (boom(httpx.ConnectError("c")), "No pude conectarme a FMP ahora mismo. Intenta m\u00e1s tarde."),
        (lambda request: httpx.Response(200, content=b"no-json"),
         "FMP devolvi\u00f3 una respuesta inesperada. Intenta m\u00e1s tarde."),
    ],
    ids=["402-generico", "402-vacio", "402-sin-symbol", "401", "403", "500", "timeout", "red", "no-json"],
)
async def test_sb_ca1_el_resto_de_errores_siguen_siendo_fmperror_base(handler, texto):
    exc = await raised(handler)
    assert type(exc) is fmp_client.FMPError
    assert str(exc) == texto


async def test_sb_ca1_402_con_cuerpo_ilegible_sigue_siendo_fmperror_base(monkeypatch):
    class Bad(httpx.Response):
        @property
        def text(self):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "x")

    exc = await raised(lambda request: Bad(402, content=b"\xff"))
    assert type(exc) is fmp_client.FMPError and str(exc) == GENERIC_BASE_STR


# =============================== CS-SB-6 / CS-SB-3 (unidad) ======================


@pytest.mark.parametrize("handler", [resp(429), resp(402, PREMIUM_BODY)], ids=["cupo", "premium"])
async def test_sb_cs6_las_subclases_se_lanzan_from_none_sin_url_ni_key_en_la_traza(handler):
    exc = await raised(handler)
    assert exc.__cause__ is None and exc.__suppress_context__ is True
    texto = "".join(traceback.format_exception(exc))
    assert KEY not in texto and "financialmodelingprep" not in texto and "apikey" not in texto
    assert KEY not in str(exc) and KEY not in repr(exc)


@pytest.mark.parametrize("handler", [resp(429), resp(402, PREMIUM_BODY)], ids=["cupo", "premium"])
async def test_sb_cs3_los_logs_del_cliente_fmp_no_llevan_key_url_ni_exc_info(caplog, handler):
    caplog.set_level(logging.DEBUG)
    await raised(handler)
    propios = [r for r in caplog.records if r.name.startswith("investbot")]
    assert propios  # el cliente si registro; httpx (suprimido por configure_logging) queda fuera
    for record in propios:
        assert record.exc_info is None
        mensaje = record.getMessage()
        assert KEY not in mensaje and "http" not in mensaje and "apikey" not in mensaje


# =============================== CA-SB-2 (FmpProvider) ===========================

ANNUAL_PATHS = {"cash": "/stable/cash-flow-statement", "balance": "/stable/balance-sheet-statement"}


def router(failing, status, body="", exc=None):
    """Trimestral siempre `[]`; el anual de `failing` falla con `status`/`exc`; lo demas `[]`."""
    seen = []

    def handler(request):
        seen.append((request.url.path, request.url.params.get("period")))
        if request.url.path == ANNUAL_PATHS[failing] and request.url.params.get("period") != "quarter":
            if exc is not None:
                raise exc
            return httpx.Response(status, text=body)
        return httpx.Response(200, json=[])

    return handler, seen


async def fetch(handler):
    http = client(handler)
    try:
        return await fmp_provider.FmpProvider(http, KEY).fetch("ZZSB", quarters=4, skip_own_metrics=True)
    finally:
        await http.aclose()


@pytest.mark.parametrize("which,attr", [("cash", "cash_a"), ("balance", "balance_a")])
async def test_sb_ca2_premium_en_el_anual_deja_vacio_sin_excepcion(which, attr):
    handler, seen = router(which, 402, PREMIUM_BODY)
    with pytest.raises(ProviderUnavailable) as exc_info:
        await fetch(handler)
    assert exc_info.value.code == "fmp_sin_estados"
    assert any(path == ANNUAL_PATHS[which] and period != "quarter" for path, period in seen)


CASES_PROPAGAN = [
    (429, "", None, fmp_client.FMPQuotaError),
    (401, "", None, fmp_client.FMPError),
    (402, "Payment Required", None, fmp_client.FMPError),
    (500, "", None, fmp_client.FMPError),
    (0, "", httpx.ReadTimeout("t"), fmp_client.FMPError),
    (0, "", httpx.ConnectError("c"), fmp_client.FMPError),
]


@pytest.mark.parametrize("which", ["cash", "balance"])
@pytest.mark.parametrize(
    "status,body,exc,expected", CASES_PROPAGAN, ids=["429", "401", "402-generico", "500", "timeout", "red"]
)
async def test_sb_ca2_el_resto_de_errores_anuales_siguen_propagando(which, status, body, exc, expected):
    handler, _ = router(which, status, body, exc)
    with pytest.raises(fmp_client.FMPError) as info:
        await fetch(handler)
    assert type(info.value) is expected


async def test_sb_ca2_control_positivo_el_anual_con_datos_sigue_igual():
    def handler(request):
        if request.url.path == ANNUAL_PATHS["cash"] and request.url.params.get("period") != "quarter":
            return httpx.Response(200, json=[{"operatingCashFlow": 5}])
        return httpx.Response(200, json=[])

    result = await fetch(handler)
    assert result.cash_a == [{"operatingCashFlow": 5}]
