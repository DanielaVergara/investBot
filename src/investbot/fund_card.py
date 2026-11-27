"""Ficha de ETF/fondo (SDD_resolver_ticker_gratuito.md, 4.7, 4.9 y 18.2.2 "Ficha").

Modulo PURO: recibe un `MarketSnapshot` ya armado (bloques `quote`, `profile` y
`metrics` de `MarketDataService`) y devuelve el texto. Sin red, sin Telegram, sin
Gemini, sin `ExplanationContext` ni teclado `xp:`; no importa estados financieros.

Reglas congeladas:
- `None` != 0: un dato ausente o invalido (`c=0`, inf, NaN, bool, str) es "N/D",
  nunca `$0.00`.
- Rango de 52 semanas solo con ambos extremos validos y `low <= high`.
- Un precio presente con rango ausente se muestra; la beta puede ser negativa.
- Titulo: nombre del candidato -> `companyName` del perfil -> solo el ticker; el
  nombre pasa por `summary.sanitize_third_party_name`.
- Sin ningun dato: `FUND_NO_DATA_MSG` (texto plano, SIN `parse_mode`); la ficha va
  con `parse_mode="Markdown"`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

from investbot import summary

FUND_NOTICE = (
    "Este instrumento es un ETF o fondo: no tiene estados financieros propios como "
    "una empresa, por eso no calculo Valor Justo (Graham, DCF, Múltiplos), ratios "
    "ni pilares. Arriba solo van datos de mercado."
)
FUND_DISCLAIMER = (
    "_Datos de mercado informativos, no asesoramiento financiero ni recomendación "
    "de inversión._"
)
FUND_NO_DATA_MSG = (
    "{ticker} parece ser un ETF o fondo y ahora mismo no pude obtener su precio ni "
    "su rango de 52 semanas de una fuente gratuita. No muestro nada estimado; "
    "probá de nuevo más tarde."
)

PARSE_MODE_CARD = "Markdown"
ND = "N/D"

_SOURCE_LABEL = {"finnhub": "Finnhub", "fmp": "FMP", "fred": "FRED"}


@dataclass(frozen=True)
class FundCard:
    """`parse_mode` es `"Markdown"` para la ficha y `None` para `FUND_NO_DATA_MSG`."""

    text: str
    parse_mode: Optional[str]
    has_data: bool


def _num(value: Any) -> Optional[float]:
    """Numero real finito (nunca `bool`, `NaN`, `inf` ni cadena) o `None`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _positive(value: Any) -> Optional[float]:
    number = _num(value)
    return number if number is not None and number > 0 else None


def _data(block: Any) -> dict:
    data = block.data
    return data if isinstance(data, dict) else {}


def _source(block: Any) -> str:
    return _SOURCE_LABEL[block.source]


def _price_line(quote: Any) -> Optional[str]:
    price = _positive(_data(quote).get("price"))
    if price is None:
        return None
    return f"Precio: US$ {price:,.2f} (fuente: {_source(quote)})"


def _range_line(metrics: Any) -> Optional[str]:
    data = _data(metrics)
    low, high = _positive(data.get("yearLow")), _positive(data.get("yearHigh"))
    if low is None or high is None or low > high:
        return None
    return (
        f"Rango de 52 semanas: US$ {low:,.2f} – US$ {high:,.2f} "
        f"(fuente: {_source(metrics)})"
    )


def _beta_line(metrics: Any) -> Optional[str]:
    beta = _num(_data(metrics).get("beta"))
    if beta is None:
        return None
    return f"Beta: {beta:.2f} (fuente: {_source(metrics)})"


def _title(ticker: str, name: object, profile: Any) -> str:
    """`*Nombre (TICKER)* · ETF/fondo`; sin nombre utilizable, `*TICKER* · ETF/fondo`."""
    for candidate in (name, _data(profile).get("companyName")):
        clean = summary.sanitize_third_party_name(candidate).strip()
        if clean:
            return f"*{clean} ({ticker})* · ETF/fondo"
    return f"*{ticker}* · ETF/fondo"


def build_fund_card(ticker: object, snapshot: Any, name: object = None) -> FundCard:
    """Ficha o `FUND_NO_DATA_MSG` (sin precio, rango ni beta). `ticker` se revalida
    con `summary._ticker_visible` (si no cuadra se muestra "?")."""
    safe = summary._ticker_visible(ticker)
    lines = [
        (label, line)
        for label, line in (
            ("Precio", _price_line(snapshot.quote)),
            ("Rango de 52 semanas", _range_line(snapshot.metrics)),
            ("Beta", _beta_line(snapshot.metrics)),
        )
    ]
    if all(line is None for _, line in lines):
        return FundCard(FUND_NO_DATA_MSG.format(ticker=safe), None, False)
    body = [line if line is not None else f"{label}: {ND}" for label, line in lines]
    text = "\n".join(
        [_title(safe, name, snapshot.profile), *body, "", FUND_NOTICE, FUND_DISCLAIMER]
    )
    return FundCard(text, PARSE_MODE_CARD, True)
