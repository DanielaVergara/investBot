"""`YFinanceProvider`: fallback de estados financieros anuales vía yfinance
(SDD_yfinance_financials_iter4.md, Iter-4).

Posición en la cadena: siempre último, después de FmpProvider.
Sin caché, sin single-flight (D-YF4-9).
"""

from __future__ import annotations

import asyncio
from typing import Optional

from investbot import rules, yfinance_client
from investbot.fundamentals import FundamentalsResult, ProviderUnavailable


class YFinanceProvider:
    name = "yfinance"

    async def fetch(
        self, ticker: str, *, quarters: int, skip_own_metrics: bool = False
    ) -> Optional[FundamentalsResult]:
        if not isinstance(ticker, str) or not yfinance_client._TICKER_RE.fullmatch(ticker):
            raise ProviderUnavailable("yf_sin_datos")
        loop = asyncio.get_running_loop()
        try:
            yf_financials = await loop.run_in_executor(
                None, yfinance_client.get_financials, ticker
            )
        except Exception:
            raise ProviderUnavailable("yf_sin_datos")

        if yf_financials is None:
            raise ProviderUnavailable("yf_sin_datos")

        return FundamentalsResult(
            source="yfinance",
            income_q=[],
            income_a=yf_financials.income,
            balance_q=[],
            balance_a=yf_financials.balance,
            cash_q=[],
            cash_a=yf_financials.cashflow,
            own_metrics=None,
            income_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
            cash_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
            balance_fuente=rules.DATOS_FUENTE_ANUAL_FALLBACK,
        )
