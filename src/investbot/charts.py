"""Generación de gráficas de tendencia histórica en memoria (D-IT5-4).

Backend explícito Agg declarado ANTES de cualquier import de pyplot para
evitar RuntimeError en servidores sin display (S-IT5-3).  Nunca escribe a
disco — solo `io.BytesIO` (S-IT5-1).  Los datos que llegan son únicamente
floats calculados por el bot (S-IT5-2).
"""

from __future__ import annotations

import io
from typing import Optional

import matplotlib
matplotlib.use("Agg")  # noqa: E402 — debe ser ANTES de pyplot (S-IT5-3)
import matplotlib.pyplot as plt  # noqa: E402


# Paleta fija (texto del SDD, Sección 2 D-IT5-4) — colores hardcoded.
_COLOR_REVENUE = "#1f77b4"
_COLOR_EPS = "#2ca02c"
_COLOR_FCF = "#ff7f0e"


def generate_trend_chart(
    ticker: str,
    labels: list[str],
    revenue: list[Optional[float]],
    eps: list[Optional[float]],
    fcf: list[Optional[float]],
) -> bytes:
    """Genera un PNG en memoria con 3 subplots (Revenue, EPS, FCF).

    Retorna los bytes del PNG.  Nunca escribe a disco.  Lanza ValueError
    si labels está vacío o si las tres series son todas None.

    Parámetros
    ----------
    ticker:
        Ticker ya validado por ``_TICKER_RE`` (máximo 10 chars alfanum).
    labels:
        Etiquetas del eje X (años "YYYY" o "TTM"), mismo largo que las series.
    revenue, eps, fcf:
        Series de floats (o None para puntos ausentes).  Mismo largo que labels.
    """
    if not labels:
        raise ValueError("labels no puede estar vacío")

    # Verificar que al menos una serie tiene algún punto no-None
    def _has_data(series: list[Optional[float]]) -> bool:
        return any(v is not None for v in series)

    if not _has_data(revenue) and not _has_data(eps) and not _has_data(fcf):
        raise ValueError("Las tres series están completamente vacías (todos None)")

    # Verificar que al menos 2 puntos no-None por serie (el que tiene datos)
    def _count_non_none(series: list[Optional[float]]) -> int:
        return sum(1 for v in series if v is not None)

    series_con_datos = [s for s in (revenue, eps, fcf) if _has_data(s)]
    if any(_count_non_none(s) < 2 for s in series_con_datos):
        raise ValueError("Se necesitan al menos 2 puntos no-None por serie")

    # Construir índices de puntos válidos para cada serie
    def _filter_series(
        series: list[Optional[float]],
    ) -> tuple[list[int], list[float]]:
        """Retorna (índices, valores) de los puntos no-None."""
        idx = [i for i, v in enumerate(series) if v is not None]
        vals = [series[i] for i in idx]  # type: ignore[index]
        return idx, vals  # type: ignore[return-value]

    def _scale_revenue_fcf(values: list[float]) -> tuple[list[float], str]:
        """Escala a B o M según magnitud máxima."""
        max_abs = max(abs(v) for v in values) if values else 0
        if max_abs >= 1_000_000_000:
            return [v / 1_000_000_000 for v in values], "B USD"
        return [v / 1_000_000 for v in values], "M USD"

    fig, axes = plt.subplots(3, 1, figsize=(8, 5.5))
    fig.suptitle(f"{ticker} — Tendencia histórica", fontsize=12)

    x_ticks = list(range(len(labels)))

    try:
        # Subplot 0: Revenue
        ax0 = axes[0]
        rev_idx, rev_vals = _filter_series(revenue)
        if rev_vals:
            rev_scaled, rev_unit = _scale_revenue_fcf(rev_vals)
            ax0.plot(rev_idx, rev_scaled, color=_COLOR_REVENUE, marker="o")
        ax0.grid(True, alpha=0.3)
        ax0.set_title("Revenue")
        ax0.set_ylabel(rev_unit if rev_vals else "M USD")
        ax0.set_xticks(x_ticks)
        ax0.set_xticklabels(labels, fontsize=8)

        # Subplot 1: EPS
        ax1 = axes[1]
        eps_idx, eps_vals = _filter_series(eps)
        if eps_vals:
            ax1.plot(eps_idx, eps_vals, color=_COLOR_EPS, marker="o")
        ax1.axhline(0, color="gray", linewidth=0.5, linestyle="--")
        ax1.grid(True, alpha=0.3)
        ax1.set_title("EPS")
        ax1.set_ylabel("USD")
        ax1.set_xticks(x_ticks)
        ax1.set_xticklabels(labels, fontsize=8)

        # Subplot 2: FCF
        ax2 = axes[2]
        fcf_idx, fcf_vals = _filter_series(fcf)
        if fcf_vals:
            fcf_scaled, fcf_unit = _scale_revenue_fcf(fcf_vals)
            ax2.plot(fcf_idx, fcf_scaled, color=_COLOR_FCF, marker="o")
        ax2.axhline(0, color="gray", linewidth=0.5, linestyle="--")
        ax2.grid(True, alpha=0.3)
        ax2.set_title("FCF")
        ax2.set_ylabel(fcf_unit if fcf_vals else "M USD")
        ax2.set_xticks(x_ticks)
        ax2.set_xticklabels(labels, fontsize=8)

        fig.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        buf.seek(0)
        return buf.read()
    finally:
        plt.close("all")  # S-IT5-4: evitar fuga de descriptores de figura
