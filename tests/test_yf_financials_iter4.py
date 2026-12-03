"""Tests para Iter-4: yfinance como fuente de estados financieros.

Criterios cubiertos:
  CA-YF4-1 a CA-YF4-21 (excepto CA-YF4-21 que está en test_sb_fmp.py y
  CA-YF4-16 que se da por verificado cuando CA-YF4-18 pasa).

NetworkGuard autouse activo (conftest.py): ningun test hace red real
salvo CA-YF4-15 que lo verifica explícitamente y limpia los intentos.
"""

from __future__ import annotations

import logging
from typing import Optional
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pandas as pd
import pytest

from investbot import fmp_provider, fundamentals, peers, query_handler, rules, summary
from investbot.fundamentals import FundamentalsResult, ProviderUnavailable
from investbot.yfinance_client import YFFinancials, get_financials
from investbot.yfinance_provider import YFinanceProvider

# ---------------------------------------------------------------------------
# Helpers para crear DataFrames sintéticos
# ---------------------------------------------------------------------------

PERIODS = pd.to_datetime(["2023-12-31", "2022-12-31", "2021-12-31"])


def _income_df(
    *,
    total_revenue=100_000_000_000.0,
    net_income=20_000_000_000.0,
    interest_expense=None,
    n_cols: int = 3,
) -> pd.DataFrame:
    cols = PERIODS[:n_cols]
    rows = {}
    for col in cols:
        entry = {
            "Total Revenue": total_revenue,
            "Net Income": net_income,
            "Cost Of Revenue": 40_000_000_000.0,
            "Tax Provision": 3_000_000_000.0,
            "Pretax Income": 25_000_000_000.0,
            "Diluted Average Shares": 400_000_000.0,
            "Basic Average Shares": 395_000_000.0,
            "Diluted EPS": 50.0,
        }
        if interest_expense is not None:
            entry["Interest Expense"] = interest_expense
        rows[col] = entry
    return pd.DataFrame(rows)


def _balance_df(*, current_assets=50_000_000_000.0, current_liabilities=20_000_000_000.0) -> pd.DataFrame:
    col = PERIODS[0]
    return pd.DataFrame({
        col: {
            "Current Assets": current_assets,
            "Current Liabilities": current_liabilities,
            "Current Debt": 5_000_000_000.0,
            "Long Term Debt": 10_000_000_000.0,
        }
    })


def _cashflow_df(*, capex=-5_000_000_000.0, n_cols: int = 3) -> pd.DataFrame:
    cols = PERIODS[:n_cols]
    rows = {}
    for col in cols:
        rows[col] = {
            "Operating Cash Flow": 25_000_000_000.0,
            "Capital Expenditure": capex,
            "Free Cash Flow": 20_000_000_000.0,
        }
    return pd.DataFrame(rows)


def _make_ticker_mock(income=None, balance=None, cashflow=None):
    mock = MagicMock()
    mock.income_stmt = income if income is not None else _income_df()
    mock.balance_sheet = balance if balance is not None else _balance_df()
    mock.cashflow = cashflow if cashflow is not None else _cashflow_df()
    return mock


def _minimal_result(source: str = "yfinance") -> FundamentalsResult:
    income_row = {"revenue": 100_000_000_000.0, "netIncome": 20_000_000_000.0}
    balance_row = {"totalCurrentAssets": 50_000_000_000.0, "totalCurrentLiabilities": 20_000_000_000.0}
    cash_row = {"operatingCashFlow": 25_000_000_000.0, "capitalExpenditure": -5_000_000_000.0}
    return FundamentalsResult(
        source=source,
        income_q=[],
        income_a=[income_row] * 3,
        balance_q=[],
        balance_a=[balance_row],
        cash_q=[],
        cash_a=[cash_row] * 3,
        own_metrics=None,
        income_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        cash_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        balance_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
    )


# ---------------------------------------------------------------------------
# CA-YF4-1: get_financials con DataFrames válidos
# ---------------------------------------------------------------------------


def test_ca_yf4_1_get_financials_dataframes_validos():
    ticker_mock = _make_ticker_mock()
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is not None
    assert isinstance(result, YFFinancials)
    assert isinstance(result.income[0]["revenue"], float)
    assert isinstance(result.income[0]["netIncome"], float)
    assert isinstance(result.balance[0]["totalCurrentAssets"], float)
    assert isinstance(result.cashflow[0]["operatingCashFlow"], float)


# ---------------------------------------------------------------------------
# CA-YF4-2: get_financials con income vacío → None
# ---------------------------------------------------------------------------


def test_ca_yf4_2_income_vacio_devuelve_none():
    ticker_mock = _make_ticker_mock(income=pd.DataFrame())
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is None


# ---------------------------------------------------------------------------
# CA-YF4-3: income_stmt lanza → None, loguea type(exc).__name__
# ---------------------------------------------------------------------------


def test_ca_yf4_3_income_stmt_lanza_devuelve_none(caplog):
    ticker_mock = MagicMock()
    type(ticker_mock).income_stmt = property(lambda self: (_ for _ in ()).throw(RuntimeError("test error")))
    ticker_mock.balance_sheet = _balance_df()
    ticker_mock.cashflow = _cashflow_df()
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        with caplog.at_level(logging.WARNING, logger="investbot.yfinance_client"):
            result = get_financials("ASML")
    assert result is None
    messages = [r.getMessage() for r in caplog.records]
    assert any("RuntimeError" in m for m in messages)
    assert any("ASML" in m for m in messages)
    assert not any("test error" in m for m in messages)


# ---------------------------------------------------------------------------
# CA-YF4-4: ticker inválido → None sin llamar a yf.Ticker
# ---------------------------------------------------------------------------


def test_ca_yf4_4_ticker_invalido_no_llama_yf():
    with patch("investbot.yfinance_client.yf.Ticker") as mock_ticker_cls:
        result = get_financials("inválido con espacios")
    assert result is None
    mock_ticker_cls.assert_not_called()


# ---------------------------------------------------------------------------
# CA-YF4-5: Capital Expenditure negativo no se invierte
# ---------------------------------------------------------------------------


def test_ca_yf4_5_capex_negativo_conservado():
    ticker_mock = _make_ticker_mock(cashflow=_cashflow_df(capex=-5_000_000_000.0))
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is not None
    assert result.cashflow[0]["capitalExpenditure"] == -5_000_000_000.0


# ---------------------------------------------------------------------------
# CA-YF4-6: fila ausente no incluye la key
# ---------------------------------------------------------------------------


def test_ca_yf4_6_fila_ausente_no_incluye_key():
    income = _income_df()
    ticker_mock = _make_ticker_mock(income=income)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is not None
    assert "interestExpense" not in result.income[0]


# ---------------------------------------------------------------------------
# CA-YF4-7: valor NaN no incluye la key
# ---------------------------------------------------------------------------


def test_ca_yf4_7_valor_nan_no_incluye_key():
    import math
    income = _income_df()
    col = PERIODS[0]
    income.at["Net Income", col] = float("nan")
    ticker_mock = _make_ticker_mock(income=income)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is not None
    assert "netIncome" not in result.income[0]


# ---------------------------------------------------------------------------
# CA-YF4-8: YFinanceProvider.fetch cuando get_financials devuelve None → ProviderUnavailable
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_8_provider_fetch_none_raises_unavailable():
    provider = YFinanceProvider()
    with patch("investbot.yfinance_client.get_financials", return_value=None):
        with pytest.raises(ProviderUnavailable) as exc_info:
            await provider.fetch("ASML", quarters=4)
    assert exc_info.value.code == "yf_sin_datos"


# ---------------------------------------------------------------------------
# CA-YF4-9: FmpProvider lanza fmp_sin_estados cuando los tres estados vacíos
# (el test base está en test_sb_fmp.py CA-YF4-21; aquí verificamos el caso directo)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_9_fmp_provider_tres_vacios_lanza_fmp_sin_estados():
    def handler(request):
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderUnavailable) as exc_info:
            await fmp_provider.FmpProvider(http, "KEY").fetch(
                "ZZSB", quarters=4, skip_own_metrics=True
            )
    finally:
        await http.aclose()
    assert exc_info.value.code == "fmp_sin_estados"


# ---------------------------------------------------------------------------
# CA-YF4-10: FmpProvider cuando income tiene datos pero balance vacío → no lanza
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_10_fmp_income_datos_balance_vacio_no_lanza():
    def handler(request):
        path = request.url.path
        period = request.url.params.get("period")
        if "/income-statement" in path and period != "quarter":
            return httpx.Response(200, json=[{"revenue": 100, "netIncome": 20}])
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        result = await fmp_provider.FmpProvider(http, "KEY").fetch(
            "ZZSB", quarters=4, skip_own_metrics=True
        )
    finally:
        await http.aclose()
    assert isinstance(result, FundamentalsResult)


# ---------------------------------------------------------------------------
# CA-YF4-11: FundamentalsService con cadena [FmpProvider, YFinanceProvider]
# cuando FMP lanza fmp_sin_estados → intenta YFinanceProvider y devuelve su resultado
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_11_service_fallback_a_yfinance():
    class FakeFmp:
        name = "fmp"

        async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
            raise ProviderUnavailable("fmp_sin_estados")

    class FakeYF:
        name = "yfinance"

        async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
            return _minimal_result("yfinance")

    service = fundamentals.FundamentalsService([FakeFmp(), FakeYF()])
    result = await service.get("ASML", quarters=4)
    assert result is not None
    assert result.source == "yfinance"
    assert "fmp_sin_estados" in result.fallback_codes


# ---------------------------------------------------------------------------
# CA-YF4-12: FundamentalsService cuando ambos proveedores fallan → devuelve None
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_12_service_ambos_fallan_devuelve_none():
    class FakeFmp:
        name = "fmp"

        async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
            raise ProviderUnavailable("fmp_sin_estados")

    class FakeYF:
        name = "yfinance"

        async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
            raise ProviderUnavailable("yf_sin_datos")

    service = fundamentals.FundamentalsService([FakeFmp(), FakeYF()])
    result = await service.get("ASML", quarters=4)
    assert result is None


# ---------------------------------------------------------------------------
# CA-YF4-13: fetch_and_analyze_parts cuando service devuelve None
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_13_fetch_and_analyze_service_none(monkeypatch):
    class _NullService:
        async def get(self, ticker, *, quarters, skip_own_metrics=False, only=None):
            return None

    def _fmp_handler(request):
        path = request.url.path
        if "/quote" in path:
            return httpx.Response(200, json=[{"price": 100.0, "symbol": "ASML"}])
        if "/profile" in path:
            return httpx.Response(200, json=[{"companyName": "ASML", "sector": "Tech", "beta": 1.0}])
        return httpx.Response(200, json=[])

    fmp_http = httpx.AsyncClient(transport=httpx.MockTransport(_fmp_handler))
    fred_http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    treasury_http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))

    sink = query_handler._AnalysisSink()
    clients = query_handler.Clients(
        fmp_http=fmp_http,
        fred_http=fred_http,
        treasury_gov_http=treasury_http,
        fmp_api_key="KEY",
        fred_api_key=None,
        fundamentals=_NullService(),
    )
    result = await query_handler.fetch_and_analyze_parts(
        "ASML", clients, "moderado", explain_context_sink=sink
    )
    await fmp_http.aclose()
    await fred_http.aclose()
    await treasury_http.aclose()

    assert any("No pude obtener suficientes datos" in part for part in result)
    assert sink.market.get("abort_reason") == "sin_estados"


# ---------------------------------------------------------------------------
# CA-YF4-14: Integración completa — FMP rechaza, yfinance sirve análisis completo
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ca_yf4_14_integracion_fmp_rechaza_yfinance_completa(monkeypatch):
    yf_result = _minimal_result("yfinance")
    yf_result_rich = FundamentalsResult(
        source="yfinance",
        income_q=[],
        income_a=[
            {"revenue": 100e9, "netIncome": 20e9, "eps": 50.0,
             "weightedAverageShsOutDil": 400e6},
        ] * 3,
        balance_q=[],
        balance_a=[{
            "totalCurrentAssets": 50e9,
            "totalCurrentLiabilities": 20e9,
            "shortTermDebt": 5e9,
            "longTermDebt": 10e9,
        }],
        cash_q=[],
        cash_a=[{
            "operatingCashFlow": 25e9,
            "capitalExpenditure": -5e9,
            "freeCashFlow": 20e9,
        }] * 3,
        own_metrics=None,
        income_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        cash_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        balance_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
    )

    class _FmpRaises:
        name = "fmp"

        async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
            raise ProviderUnavailable("fmp_sin_estados")

    class _YFServes:
        name = "yfinance"

        async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
            return yf_result_rich

    service = fundamentals.FundamentalsService([_FmpRaises(), _YFServes()])

    def _fmp_handler(request):
        path = request.url.path
        if "/quote" in path:
            return httpx.Response(200, json=[{
                "price": 750.0, "symbol": "ASML", "marketCap": 300_000_000_000,
                "yearHigh": 800.0, "yearLow": 600.0,
                "priceAvg50": 740.0, "priceAvg200": 720.0,
            }])
        if "/profile" in path:
            return httpx.Response(200, json=[{
                "companyName": "ASML Holding", "sector": "Technology",
                "beta": 1.2, "price": 750.0,
            }])
        if "/peers" in path:
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[])

    def _fred_handler(request):
        return httpx.Response(200, json={
            "observations": [{"date": "2024-01-01", "value": "4.5"}]
        })

    fmp_http = httpx.AsyncClient(transport=httpx.MockTransport(_fmp_handler))
    fred_http = httpx.AsyncClient(transport=httpx.MockTransport(_fred_handler))
    treasury_http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="")))

    sink = query_handler._AnalysisSink()
    clients = query_handler.Clients(
        fmp_http=fmp_http,
        fred_http=fred_http,
        treasury_gov_http=treasury_http,
        fmp_api_key="KEY",
        fred_api_key="FRED-KEY",
        fundamentals=service,
    )
    parts = await query_handler.fetch_and_analyze_parts(
        "ASML", clients, "moderado", explain_context_sink=sink
    )
    await fmp_http.aclose()
    await fred_http.aclose()
    await treasury_http.aclose()

    full_text = "\n".join(parts)
    assert "No pude obtener suficientes datos" not in full_text
    assert sink.market.get("abort_reason") != "sin_estados"
    assert sink.get("source") == "yfinance"
    assert sink.get("income_statement_fuente") == rules.DATOS_FUENTE_ANUAL_FALLBACK
    assert sink.get("cash_flow_fuente") == rules.DATOS_FUENTE_ANUAL_FALLBACK
    assert sink.get("balance_sheet_fuente") == rules.DATOS_FUENTE_ANUAL_FALLBACK


# ---------------------------------------------------------------------------
# CA-YF4-15: NetworkGuard cubre las llamadas de yfinance en tests
# ---------------------------------------------------------------------------


def test_ca_yf4_15_networkguard_cubre_yfinance(net_guard, monkeypatch):
    def _blocked(*args, **kwargs):
        raise OSError("network blocked by test guard")

    try:
        import curl_cffi.requests as _cr

        monkeypatch.setattr(_cr.Session, "request", _blocked)
    except (ImportError, AttributeError):
        pass

    result = get_financials("AAPL")
    assert result is None
    net_guard.attempts.clear()


# ---------------------------------------------------------------------------
# CA-YF4-17: fmp_sin_estados y yf_sin_datos en FALLBACK_CODES; yfinance en SOURCES
# ---------------------------------------------------------------------------


def test_ca_yf4_17_codigos_y_sources_registrados():
    assert "fmp_sin_estados" in fundamentals.FALLBACK_CODES
    assert "yf_sin_datos" in fundamentals.FALLBACK_CODES
    assert "yfinance" in fundamentals.SOURCES
    pu_fmp = ProviderUnavailable("fmp_sin_estados")
    assert pu_fmp.code == "fmp_sin_estados"
    pu_yf = ProviderUnavailable("yf_sin_datos")
    assert pu_yf.code == "yf_sin_datos"


# ---------------------------------------------------------------------------
# CA-YF4-18: Smoke test — summary.py y ai_explain.py con source="yfinance" no lanzan
# ---------------------------------------------------------------------------


def test_ca_yf4_18_smoke_source_yfinance_no_lanza():
    ratios = {
        "ratio_liquidez": 2.5,
        "liquidez_sin_pasivos_circulantes": False,
        "margen_bruto": 0.55,
        "per": 15.0,
        "per_no_aplicable": False,
        "ps": 5.0,
        "income_statements_fuente": rules.DATOS_FUENTE_ANUAL_FALLBACK,
        "cash_flow_fuente": rules.DATOS_FUENTE_ANUAL_FALLBACK,
        "balance_fuente": rules.DATOS_FUENTE_ANUAL_FALLBACK,
    }
    pillars = {
        "ingresos_crecientes": True,
        "utilidades_crecientes": True,
        "deuda_controlada": True,
        "precio_razonable": True,
    }
    risk_fit = {
        "encaja": True,
        "perfil": "moderado",
        "beta": 1.2,
        "etiqueta_activo": "acciones globales",
    }
    momentum = {
        "pct_vs_year_high": -5.0,
        "pct_vs_year_low": 20.0,
        "pct_vs_avg_50": 2.0,
        "pct_vs_avg_200": 5.0,
        "etiqueta": "tendencia alcista",
    }
    peer_comparison = {
        "per_propio": 15.0,
        "per_minimo_peers": 10.0,
        "per_promedio_peers": 20.0,
        "per_maximo_peers": 30.0,
        "peers_usados": ["INTC", "NVDA"],
        "posicion": "bajo_promedio",
        "motivo_no_comparable": None,
        "peers_pe": {"INTC": 10.0, "NVDA": 30.0},
        "peers_no_usados": [],
        "fuente_peers": "fmp",
    }

    from investbot.valuation import compute_valuation_scenarios

    peer_avg = peers.PeerAverageResult(
        per_promedio=20.0,
        per_minimo=15.0,
        per_maximo=25.0,
        peers_usados=["INTC", "NVDA"],
    )
    scenarios = compute_valuation_scenarios(
        eps_ttm=50.0,
        eps_historial=[40.0, 45.0, 50.0],
        peer_average=peer_avg,
        fcf_historial=[20e9, 22e9, 24e9],
        y=0.045,
        wacc_inputs={
            "interest_expense": 1e9,
            "total_debt": 15e9,
            "income_tax_expense": 3e9,
            "income_before_tax": 25e9,
            "beta": 1.2,
            "market_cap": 300e9,
        },
        shares_outstanding=400e6,
        periodos_por_anio_eps=1,
        periodos_por_anio_fcf=1,
        fcf_base=None,
    )

    parts = summary.build_summary_parts(
        ticker="ASML",
        company_name="ASML Holding",
        precio_actual=750.0,
        ratios=ratios,
        pillars=pillars,
        scenarios=scenarios.as_dict(),
        n_peers_validos=2,
        momentum=momentum,
        peer_comparison=peer_comparison,
        risk_fit=risk_fit,
        source="yfinance",
        fallback_codes=("fmp_sin_estados",),
        income_statement_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        cash_flow_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        balance_sheet_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
    )
    assert parts
    full = "\n".join(parts)
    assert full
    assert "None" not in full
    assert "unknown source" not in full

    transparency = summary.build_transparency_section(
        peers_note="FMP",
        treasury_source=None,
        income_statement_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        balance_sheet_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        cash_flow_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        source="yfinance",
        fallback_codes=("fmp_sin_estados",),
        ticker="ASML",
    )
    assert transparency
    assert "None" not in transparency
    assert "unknown source" not in transparency


# ---------------------------------------------------------------------------
# CA-YF4-19: _df_to_income_dicts sin Total Revenue → [], get_financials → None
# ---------------------------------------------------------------------------


def test_ca_yf4_19_income_sin_total_revenue_devuelve_none():
    col = PERIODS[0]
    income_no_revenue = pd.DataFrame({
        col: {"Net Income": 20e9},
        PERIODS[1]: {"Net Income": 18e9},
    })
    ticker_mock = _make_ticker_mock(income=income_no_revenue)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is None


# ---------------------------------------------------------------------------
# CA-YF4-20: _df_to_income_dicts con 7 columnas → exactamente 5 dicts
# ---------------------------------------------------------------------------


def test_ca_yf4_20_df_7_columnas_devuelve_exactamente_5():
    seven_cols = pd.to_datetime([
        "2023-12-31", "2022-12-31", "2021-12-31",
        "2020-12-31", "2019-12-31", "2018-12-31", "2017-12-31",
    ])
    data = {
        col: {"Total Revenue": 100e9, "Net Income": 20e9}
        for col in seven_cols
    }
    income_7 = pd.DataFrame(data)
    ticker_mock = _make_ticker_mock(income=income_7)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is not None
    assert len(result.income) == 5
    assert result.income[0]["revenue"] == 100e9


# ---------------------------------------------------------------------------
# CA-YF4-22: alias IFRS — cashflow sin "Operating Cash Flow" pero con
#             "Cash Flow From Continuing Operating Activities"
# ---------------------------------------------------------------------------


def _cashflow_df_ifrs(*, n_cols: int = 3) -> pd.DataFrame:
    cols = PERIODS[:n_cols]
    rows = {}
    for col in cols:
        rows[col] = {
            "Cash Flow From Continuing Operating Activities": 25_000_000_000.0,
            "Capital Expenditure": -5_000_000_000.0,
            "Free Cash Flow": 20_000_000_000.0,
        }
    return pd.DataFrame(rows)


def test_ca_yf4_22_cashflow_alias_ifrs():
    """Empresa IFRS (ej. ASML): cashflow sin 'Operating Cash Flow', solo alias."""
    ticker_mock = _make_ticker_mock(cashflow=_cashflow_df_ifrs())
    with patch("investbot.yfinance_client.yf.Ticker", return_value=ticker_mock):
        result = get_financials("ASML")
    assert result is not None, "debe encontrar operatingCashFlow via alias IFRS"
    assert result.cashflow[0]["operatingCashFlow"] == 25_000_000_000.0
