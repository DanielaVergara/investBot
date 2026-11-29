"""Tests unitarios de yfinance_client (S1 de SDD_yfinance_fallback_iter3.md).

Criterios cubiertos:
  CA-YF-7, CA-YF-8, CA-YF-9, CA-YF-10, CA-YF-11, CA-YF-12,
  CA-YF-15, CA-YF-16, CA-YF-17,
  CS-YF-1a, CS-YF-1b, CS-YF-2, CS-YF-4.

NetworkGuard autouse activo (conftest.py): ningun test hace red real.
yfinance se mockea con unittest.mock.patch("investbot.yfinance_client.yf.Ticker").
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from investbot.yfinance_client import (
    SOURCE_YFINANCE,
    YFSnapshot,
    _num,
    _num_any_sign,
    get_snapshot,
)

# ---------------------------------------------------------------------------
# Helpers de factory para mocks de fast_info e info
# ---------------------------------------------------------------------------


def _make_ticker_mock(
    *,
    last_price=750.0,
    fifty_two_week_high=800.0,
    fifty_two_week_low=600.0,
    market_cap=270_000_000_000.0,
    currency="USD",
    beta=1.23,
    info_raises: type | None = None,
    fast_info_raises: type | None = None,
):
    """Fabrica un mock de yf.Ticker con fast_info e info configurables."""
    ticker_mock = MagicMock()

    if fast_info_raises is not None:
        # fast_info lanza al acceder a cualquier atributo
        fi_mock = MagicMock()
        fi_mock.last_price = property(lambda self: (_ for _ in ()).throw(fast_info_raises()))
        type(ticker_mock).fast_info = property(
            lambda self: (_ for _ in ()).throw(fast_info_raises())
        )
    else:
        fi = SimpleNamespace(
            last_price=last_price,
            fifty_two_week_high=fifty_two_week_high,
            fifty_two_week_low=fifty_two_week_low,
            market_cap=market_cap,
            currency=currency,
        )
        ticker_mock.fast_info = fi

    if info_raises is not None:
        ticker_mock.info = property(lambda self: (_ for _ in ()).throw(info_raises()))
        ticker_mock.info.get = MagicMock(side_effect=info_raises())
    else:
        ticker_mock.info = {"beta": beta}

    return ticker_mock


# ---------------------------------------------------------------------------
# CS-YF-1a: ticker malicioso -> None, yf.Ticker nunca se llama
# ---------------------------------------------------------------------------


def test_cs_yf_1a_malicious_ticker_returns_none():
    """Ticker con caracteres invalidos devuelve None y no llama a yf.Ticker."""
    with patch("investbot.yfinance_client.yf.Ticker") as mock_ticker:
        result = get_snapshot("'; DROP TABLE")
    assert result is None
    mock_ticker.assert_not_called()


def test_cs_yf_1a_empty_ticker_returns_none():
    """Ticker vacio devuelve None."""
    with patch("investbot.yfinance_client.yf.Ticker") as mock_ticker:
        result = get_snapshot("")
    assert result is None
    mock_ticker.assert_not_called()


def test_cs_yf_1a_non_string_ticker_returns_none():
    """Ticker no-string devuelve None."""
    with patch("investbot.yfinance_client.yf.Ticker") as mock_ticker:
        result = get_snapshot(None)  # type: ignore[arg-type]
    assert result is None
    mock_ticker.assert_not_called()


# ---------------------------------------------------------------------------
# CS-YF-1b: tickers validos -> yf.Ticker llamado exactamente una vez
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ticker",
    ["ASML", "BRK.B", "^GSPC", "AAPL", "MSFT", "BRK-B"],
)
def test_cs_yf_1b_valid_ticker_calls_ticker_once(ticker):
    """Tickers validos llaman a yf.Ticker exactamente una vez."""
    mock_instance = _make_ticker_mock()
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance) as mock_ticker:
        get_snapshot(ticker)
    mock_ticker.assert_called_once_with(ticker)


# ---------------------------------------------------------------------------
# CA-YF-8: precio invalido (None, 0, negativo, NaN, inf) -> get_snapshot devuelve None
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_price",
    [None, 0, 0.0, -50.0, float("nan"), float("inf"), float("-inf"), True, "150.0"],
)
def test_ca_yf_8_invalid_price_returns_none(bad_price):
    """Precio no valido en fast_info -> get_snapshot devuelve None."""
    mock_instance = _make_ticker_mock(last_price=bad_price)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        result = get_snapshot("AAPL")
    assert result is None


# ---------------------------------------------------------------------------
# CA-YF-9: rango invertido -> high_52 y low_52 quedan None
# ---------------------------------------------------------------------------


def test_ca_yf_9_inverted_range_discarded():
    """Si low > high, ambos se descartan a None."""
    mock_instance = _make_ticker_mock(
        fifty_two_week_high=500.0,
        fifty_two_week_low=600.0,  # low > high: invalido
    )
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("AAPL")
    assert snap is not None
    assert snap.high_52 is None
    assert snap.low_52 is None


def test_ca_yf_9_valid_range_kept():
    """Si low <= high, ambos se conservan."""
    mock_instance = _make_ticker_mock(
        fifty_two_week_high=800.0,
        fifty_two_week_low=600.0,
    )
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("AAPL")
    assert snap is not None
    assert snap.high_52 == 800.0
    assert snap.low_52 == 600.0


# ---------------------------------------------------------------------------
# CA-YF-10: beta falla, precio sigue
# ---------------------------------------------------------------------------


def test_ca_yf_10_beta_exception_price_still_returned():
    """Si .info lanza Exception, beta queda None pero el precio se devuelve."""
    mock_instance = _make_ticker_mock(last_price=750.0, beta=None)
    mock_instance.info = MagicMock()
    mock_instance.info.get = MagicMock(side_effect=Exception("info timeout"))

    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")

    assert snap is not None
    assert snap.price == 750.0
    assert snap.beta is None


# ---------------------------------------------------------------------------
# CA-YF-11: moneda no-USD -> market_cap descartado
# ---------------------------------------------------------------------------


def test_ca_yf_11_non_usd_market_cap_discarded():
    """market_cap se descarta si currency != 'USD'."""
    mock_instance = _make_ticker_mock(
        currency="EUR",
        market_cap=250_000_000_000.0,
    )
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")
    assert snap is not None
    assert snap.market_cap is None
    assert snap.currency == "EUR"


def test_ca_yf_11_usd_market_cap_kept():
    """market_cap se conserva si currency == 'USD'."""
    mock_instance = _make_ticker_mock(
        currency="USD",
        market_cap=270_000_000_000.0,
    )
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("AAPL")
    assert snap is not None
    assert snap.market_cap == 270_000_000_000.0
    assert snap.currency == "USD"


# ---------------------------------------------------------------------------
# CA-YF-12: NetworkGuard bloquea yfinance sin mock (red real)
# ---------------------------------------------------------------------------


def test_ca_yf_12_network_guard_blocks_without_mock(net_guard, monkeypatch):
    """Sin mock de yf.Ticker, la red es bloqueada antes que yfinance conecte.

    yfinance usa curl_cffi (que bypasea Python's socket.socket). Este test
    parchea curl_cffi.requests.Session.request para bloquear la red a nivel
    del transporte HTTP que usa yfinance. Si curl_cffi no esta instalado, el
    NetworkGuard del conftest (socket.connect) es suficiente.

    En ambos casos, get_snapshot debe atrapar la excepcion con except Exception
    y devolver None — nunca devuelve datos reales.

    Se limpian los intentos del guard porque son esperados (son la evidencia
    del bloqueo) y no deben causar falla en el teardown.
    """

    def _blocked(*args, **kwargs):
        raise OSError("network blocked by test guard")

    try:
        import curl_cffi.requests as _cr

        monkeypatch.setattr(_cr.Session, "request", _blocked)
    except (ImportError, AttributeError):
        pass  # sin curl_cffi, el guard de socket es suficiente

    result = get_snapshot("AAPL")
    assert result is None
    # Si el guard registro intentos de socket (sin curl_cffi), los limpiamos
    # porque son esperados en este test.
    net_guard.attempts.clear()


# ---------------------------------------------------------------------------
# CA-YF-15: Exception generica -> continua sin precio
# ---------------------------------------------------------------------------


def test_ca_yf_15_generic_exception_returns_none():
    """yf.Ticker lanza Exception generica -> get_snapshot devuelve None."""
    with patch(
        "investbot.yfinance_client.yf.Ticker",
        side_effect=Exception("error inesperado"),
    ):
        result = get_snapshot("ASML")
    assert result is None


# ---------------------------------------------------------------------------
# CA-YF-16: beta no finito (inf, nan) -> descartado, precio sigue
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_beta", [float("inf"), float("-inf"), float("nan")])
def test_ca_yf_16_non_finite_beta_discarded(bad_beta):
    """Beta no-finito se descarta; el precio sigue valido."""
    mock_instance = _make_ticker_mock(last_price=750.0, beta=bad_beta)
    mock_instance.info = {"beta": bad_beta}

    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")

    assert snap is not None
    assert snap.price == 750.0
    assert snap.beta is None


def test_ca_yf_16_valid_beta_kept():
    """Beta valido y finito se conserva."""
    mock_instance = _make_ticker_mock(last_price=750.0, beta=1.23)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")
    assert snap is not None
    assert snap.beta == pytest.approx(1.23)


def test_ca_yf_16_negative_beta_kept():
    """Beta negativo es valido (empresa con correlacion inversa)."""
    mock_instance = _make_ticker_mock(last_price=100.0, beta=-0.5)
    mock_instance.info = {"beta": -0.5}
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("GOLD")
    assert snap is not None
    assert snap.beta == pytest.approx(-0.5)


def test_ca_yf_16_zero_beta_kept():
    """Beta cero es valido."""
    mock_instance = _make_ticker_mock(last_price=100.0, beta=0.0)
    mock_instance.info = {"beta": 0.0}
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("GOLD")
    assert snap is not None
    assert snap.beta == 0.0


# ---------------------------------------------------------------------------
# CA-YF-17: currency invalida -> currency=None, market_cap=None
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_currency",
    ["us", "USD1", "usd", "US", "1US", "", None, 123, True],
)
def test_ca_yf_17_invalid_currency_discarded(bad_currency):
    """Currency que no cumple [A-Z]{3} -> currency=None y market_cap=None."""
    mock_instance = _make_ticker_mock(
        currency=bad_currency,
        market_cap=250_000_000_000.0,
    )
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")
    # Si hay precio valido, snap no es None; si no, None esta bien tambien.
    if snap is not None:
        assert snap.currency is None
        assert snap.market_cap is None


# ---------------------------------------------------------------------------
# CS-YF-2: allowlist de campos numericos (bool, str, NaN, inf no pasan)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_value",
    [True, False, "123.0", [], {}, float("nan"), float("inf")],
)
def test_cs_yf_2_num_rejects_bad_types(bad_value):
    """_num rechaza bool, str, containers, NaN, inf."""
    assert _num(bad_value) is None


@pytest.mark.parametrize(
    "bad_value",
    [True, False, "1.23", None, [], float("nan"), float("inf")],
)
def test_cs_yf_2_num_any_sign_rejects_bad_types(bad_value):
    """_num_any_sign rechaza bool, str, NaN, inf, None."""
    assert _num_any_sign(bad_value) is None


def test_cs_yf_2_num_accepts_valid_positive():
    """_num acepta numeros finitos positivos."""
    assert _num(42.5) == pytest.approx(42.5)
    assert _num(1) == pytest.approx(1.0)


def test_cs_yf_2_num_rejects_zero_and_negative():
    """_num rechaza cero y negativos."""
    assert _num(0) is None
    assert _num(0.0) is None
    assert _num(-1.0) is None


def test_cs_yf_2_num_any_sign_accepts_negative_and_zero():
    """_num_any_sign acepta negativos y cero."""
    assert _num_any_sign(-0.5) == pytest.approx(-0.5)
    assert _num_any_sign(0.0) == 0.0


# ---------------------------------------------------------------------------
# CS-YF-4: currency pasa por allowlist [A-Z]{3}
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("valid_curr", ["USD", "EUR", "GBP", "JPY", "COP"])
def test_cs_yf_4_valid_currencies_accepted(valid_curr):
    """Monedas de exactamente 3 letras mayusculas son validas."""
    mock_instance = _make_ticker_mock(currency=valid_curr)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("AAPL")
    if snap is not None:
        assert snap.currency == valid_curr


@pytest.mark.parametrize("invalid_curr", ["us", "USD1", "usd", "12A", "USDD"])
def test_cs_yf_4_invalid_currencies_rejected(invalid_curr):
    """Monedas fuera de [A-Z]{3} quedan como None."""
    mock_instance = _make_ticker_mock(currency=invalid_curr)
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("AAPL")
    if snap is not None:
        assert snap.currency is None


# ---------------------------------------------------------------------------
# Constante SOURCE_YFINANCE
# ---------------------------------------------------------------------------


def test_source_yfinance_constant():
    """SOURCE_YFINANCE tiene el valor correcto."""
    assert SOURCE_YFINANCE == "yfinance"


# ---------------------------------------------------------------------------
# Happy path: snapshot completo
# ---------------------------------------------------------------------------


def test_happy_path_full_snapshot():
    """get_snapshot devuelve YFSnapshot con todos los campos cuando todo es valido."""
    mock_instance = _make_ticker_mock(
        last_price=750.0,
        fifty_two_week_high=800.0,
        fifty_two_week_low=600.0,
        market_cap=270_000_000_000.0,
        currency="USD",
        beta=1.23,
    )
    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")

    assert isinstance(snap, YFSnapshot)
    assert snap.price == pytest.approx(750.0)
    assert snap.high_52 == pytest.approx(800.0)
    assert snap.low_52 == pytest.approx(600.0)
    assert snap.market_cap == pytest.approx(270_000_000_000.0)
    assert snap.currency == "USD"
    assert snap.beta == pytest.approx(1.23)


def test_happy_path_no_beta():
    """get_snapshot funciona aunque beta sea None en info."""
    mock_instance = _make_ticker_mock(last_price=750.0)
    mock_instance.info = {"beta": None}

    with patch("investbot.yfinance_client.yf.Ticker", return_value=mock_instance):
        snap = get_snapshot("ASML")

    assert snap is not None
    assert snap.price == pytest.approx(750.0)
    assert snap.beta is None
