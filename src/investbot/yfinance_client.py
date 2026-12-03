"""Cliente yfinance — fuente de respaldo de market data (Iter-3).

Solo es llamado desde query_handler._run_basic_card cuando Finnhub+FMP
no tienen precio válido para un ticker. Sin caché, sin estado.

Referencia: SDD_yfinance_fallback_iter3.md, Sección 2 y D-YF-1 a D-YF-6.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import re
from typing import Optional

import yfinance as yf

logger = logging.getLogger(__name__)

SOURCE_YFINANCE = "yfinance"

# Validación de ticker como defensa en profundidad (CS-YF-1).
_TICKER_RE = re.compile(r"[A-Z0-9.\-^=]{1,20}", re.ASCII)

# Allowlist de moneda: exactamente [A-Z]{3} (CS-YF-4).
_CURRENCY_RE = re.compile(r"[A-Z]{3}", re.ASCII)


@dataclasses.dataclass(frozen=True)
class YFSnapshot:
    """Resultado limpio y validado de una consulta a yfinance.

    - `price` siempre presente (> 0, finito); si no hay precio, get_snapshot devuelve None.
    - `high_52` / `low_52`: ambos presentes y low_52 <= high_52, o ambos None.
    - `market_cap`: en USD absolutos (no en millones); None si currency != "USD".
    - `currency`: exactamente [A-Z]{3} o None.
    - `beta`: finito (puede ser negativo o cero) o None.
    """

    price: float
    high_52: Optional[float]
    low_52: Optional[float]
    market_cap: Optional[float]
    currency: Optional[str]
    beta: Optional[float]


def _num(v) -> Optional[float]:
    """Número real finito, estrictamente positivo, nunca bool. None si no cumple.

    Usado para price, high_52, low_52, market_cap (todos deben ser > 0).
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v) or v <= 0:
        return None
    return float(v)


def _num_any_sign(v) -> Optional[float]:
    """Número real finito, puede ser negativo o cero, nunca bool.

    Usado para beta (puede ser negativo: empresa inversa al mercado).
    """
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v):
        return None
    return float(v)


def get_snapshot(ticker: str) -> Optional[YFSnapshot]:
    """Consulta yfinance para un ticker y devuelve un YFSnapshot o None.

    Precondiciones:
    - `ticker` pasa por validación interna `_TICKER_RE` como defensa en profundidad
      (CS-YF-1). Si no cumple el patrón `[A-Z0-9.\\-^=]{1,20}`, devuelve None
      inmediatamente sin loguear el valor recibido y sin llamar a yf.Ticker.
    - Solo debe llamarse si Finnhub+FMP no tienen precio.

    Postcondiciones:
    - Devuelve None si fast_info no tiene precio válido o si yfinance lanza.
    - Nunca lanza (todo en try/except interno).
    - Nunca loguea precios ni datos del ticker (CS-YF-3).
    - Llama a yf.Ticker exactamente una vez.
    """
    if not isinstance(ticker, str) or not _TICKER_RE.fullmatch(ticker):
        return None

    try:
        ticker_obj = yf.Ticker(ticker)
        fi = ticker_obj.fast_info

        # Precio: si no es válido, no tiene sentido continuar (D-YF-3).
        price = _num(getattr(fi, "last_price", None))
        if price is None:
            return None

        # Rango de 52 semanas (yfinance>=1.0 usa year_high/year_low).
        high_52 = _num(getattr(fi, "year_high", None) or getattr(fi, "fifty_two_week_high", None))
        low_52 = _num(getattr(fi, "year_low", None) or getattr(fi, "fifty_two_week_low", None))

        # Invariante: si low > high, ambos se descartan (CA-YF-9).
        if high_52 is not None and low_52 is not None and low_52 > high_52:
            high_52 = None
            low_52 = None

        # Market cap: solo se incluye si la moneda es USD (CA-YF-11).
        market_cap_raw = _num(getattr(fi, "market_cap", None))

        # Moneda: allowlist [A-Z]{3} (CS-YF-4 / CA-YF-17).
        raw_curr = getattr(fi, "currency", None)
        currency: Optional[str] = (
            raw_curr
            if isinstance(raw_curr, str) and _CURRENCY_RE.fullmatch(raw_curr)
            else None
        )

        market_cap = market_cap_raw if currency == "USD" else None

    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "yfinance fast_info error %s ticker=%s",
            type(exc).__name__,
            ticker,
        )
        return None

    # Beta: bloque separado; fallo no aborta (D-YF-3, CA-YF-10).
    beta: Optional[float] = None
    try:
        beta_raw = ticker_obj.info.get("beta")
        beta = _num_any_sign(beta_raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "yfinance beta error %s ticker=%s",
            type(exc).__name__,
            ticker,
        )

    return YFSnapshot(
        price=price,
        high_52=high_52,
        low_52=low_52,
        market_cap=market_cap,
        currency=currency,
        beta=beta,
    )


@dataclasses.dataclass(frozen=True)
class YFFinancials:
    income: list[dict]
    balance: list[dict]
    cashflow: list[dict]


_INCOME_MAP = {
    "Total Revenue": "revenue",
    "Net Income": "netIncome",
    "Cost Of Revenue": "costOfRevenue",
    "Tax Provision": "incomeTaxExpense",
    "Pretax Income": "incomeBeforeTax",
    "Interest Expense": "interestExpense",
    "Diluted Average Shares": "weightedAverageShsOutDil",
    "Basic Average Shares": "weightedAverageShsOut",
    "Diluted EPS": "eps",
}

_BALANCE_MAP = {
    "Current Assets": "totalCurrentAssets",
    "Current Liabilities": "totalCurrentLiabilities",
    "Current Debt": "shortTermDebt",
    "Long Term Debt": "longTermDebt",
}

_CASHFLOW_MAP = {
    "Operating Cash Flow": "operatingCashFlow",
    "Cash Flow From Continuing Operating Activities": "operatingCashFlow",  # alias IFRS (ej. ASML)
    "Capital Expenditure": "capitalExpenditure",
    "Free Cash Flow": "freeCashFlow",
}

_MAX_PERIODS = 5


def _extract_val(df, row_label: str, col) -> Optional[float]:
    if row_label not in df.index:
        return None
    try:
        v = df.at[row_label, col]
    except Exception:
        return None
    if isinstance(v, bool):
        return None
    try:
        val = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return val


def _df_to_dicts(df, field_map: dict, required_key: str) -> list[dict]:
    if df is None or df.empty:
        return []
    cols = list(df.columns)[:_MAX_PERIODS]
    result = []
    for col in cols:
        entry: dict = {}
        for row_label, motor_key in field_map.items():
            val = _extract_val(df, row_label, col)
            if val is not None:
                entry[motor_key] = val
        if required_key in entry:
            result.append(entry)
    return result


def _df_to_income_dicts(df) -> list[dict]:
    return _df_to_dicts(df, _INCOME_MAP, "revenue")


def _df_to_balance_dicts(df) -> list[dict]:
    return _df_to_dicts(df, _BALANCE_MAP, "totalCurrentAssets")


def _df_to_cashflow_dicts(df) -> list[dict]:
    return _df_to_dicts(df, _CASHFLOW_MAP, "operatingCashFlow")


def get_financials(ticker: str) -> Optional[YFFinancials]:
    if not isinstance(ticker, str) or not _TICKER_RE.fullmatch(ticker):
        return None

    try:
        t = yf.Ticker(ticker)

        income_rows: list[dict] = []
        try:
            df = t.income_stmt
            income_rows = _df_to_income_dicts(df)
        except Exception as exc:
            logger.warning("yfinance income_stmt error %s ticker=%s", type(exc).__name__, ticker)

        balance_rows: list[dict] = []
        try:
            df = t.balance_sheet
            balance_rows = _df_to_balance_dicts(df)
        except Exception as exc:
            logger.warning("yfinance balance_sheet error %s ticker=%s", type(exc).__name__, ticker)

        cashflow_rows: list[dict] = []
        try:
            df = t.cashflow
            cashflow_rows = _df_to_cashflow_dicts(df)
        except Exception as exc:
            logger.warning("yfinance cashflow error %s ticker=%s", type(exc).__name__, ticker)

        if not income_rows or not balance_rows or not cashflow_rows:
            return None

        return YFFinancials(income=income_rows, balance=balance_rows[:1], cashflow=cashflow_rows)

    except Exception as exc:
        logger.warning("yfinance get_financials error %s ticker=%s", type(exc).__name__, ticker)
        return None
