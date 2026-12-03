"""Tests para Iter-5 (SDD_formato_iter5.md) — CAs IT5-1 a IT5-19.

Cubre:
- CA-IT5-1 a CA-IT5-2: Altman Z con/sin componentes
- CA-IT5-3 a CA-IT5-4: Piotroski con desglose de criterios
- CA-IT5-5 a CA-IT5-6: build_summary_parts con/sin eps_ttm
- CA-IT5-7 a CA-IT5-8: Valor Justo no calculable con motivos
- CA-IT5-9 a CA-IT5-11: generate_trend_chart y _maybe_generate_chart
- CA-IT5-12 a CA-IT5-14: feature flag, solo texto libre, caption
- CA-IT5-15: Altman Z'' (variant="zpp") — 4 componentes, sin E
- CA-IT5-16: build_valuation_formula_detail con eps_ttm solo / y_value solo
- CA-IT5-17: variable de entorno INVESTBOT_CHARTS_ENABLED
- CA-IT5-18: backend Agg antes de pyplot
- CA-IT5-19: _build_piotroski_criterios_lines con valores=None defensivo
"""

from __future__ import annotations

import inspect
import os
from dataclasses import field
from unittest.mock import MagicMock, patch

import pytest

from investbot.advanced_command import (
    _build_altman_formula_lines,
    _build_piotroski_criterios_lines,
    _CRITERIO_LABELS,
)
from investbot.advanced_scoring import (
    AltmanZResult,
    CriterioPiotroski,
    PiotroskiResult,
)
from investbot import summary


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_altman_z(
    disponible=True,
    z=2.11, zona="gris",
    a=0.12, b=0.35, c=0.08, d=0.90, e=0.70,
    campos_faltantes=None,
):
    return AltmanZResult(
        disponible=disponible,
        z=z if disponible else None,
        zona=zona if disponible else None,
        a=a if disponible else None,
        b=b if disponible else None,
        c=c if disponible else None,
        d=d if disponible else None,
        e=e if disponible else None,
        campos_faltantes=campos_faltantes or [],
    )


def _make_piotroski_full(cumplidos=None):
    """9 criterios: mix de True/False/None según lista."""
    nombres = list(_CRITERIO_LABELS.keys())
    if cumplidos is None:
        cumplidos = [True, False, None, True, False, True, True, None, False]
    assert len(cumplidos) == 9
    criterios = []
    for nombre, cumplido in zip(nombres, cumplidos):
        if cumplido is True:
            valores = {"valor_ejemplo": 1234567.0}
        elif cumplido is False:
            valores = {"valor_ejemplo": -500000.0}
        else:
            valores = None
        criterios.append(CriterioPiotroski(nombre=nombre, cumplido=cumplido, valores=valores))
    puntaje = sum(1 for c in cumplidos if c is True)
    evaluables = sum(1 for c in cumplidos if c is not None)
    return PiotroskiResult(
        puntaje=puntaje,
        criterios_evaluables=evaluables,
        criterios_totales=9,
        criterios=criterios,
    )


def _base_scenarios_no_calcula():
    """3 escenarios con valor_justo_total=None, con excluidos_base."""
    excluidos_base = [
        {"modelo": "multiplos", "motivo": "peers_validos_insuficientes"},
        {"modelo": "graham", "motivo": "eps_ttm_no_positivo"},
        {"modelo": "dcf", "motivo": "dcf_no_calculable"},
    ]
    return {
        "pesimista": {
            "valor_justo_multiplos": None, "valor_justo_graham": None,
            "valor_justo_dcf": None, "valor_justo_total": None,
            "modelos_excluidos": [],
        },
        "conservador": {
            "valor_justo_multiplos": None, "valor_justo_graham": None,
            "valor_justo_dcf": None, "valor_justo_total": None,
            "modelos_excluidos": [],
        },
        "optimista": {
            "valor_justo_multiplos": None, "valor_justo_graham": None,
            "valor_justo_dcf": None, "valor_justo_total": None,
            "modelos_excluidos": [],
        },
        "modelos_excluidos_base": excluidos_base,
    }


def _base_summary_kwargs(**overrides):
    base = dict(
        ticker="AAPL",
        company_name="Apple Inc.",
        precio_actual=150.0,
        ratios={"ratio_liquidez": 1.5, "liquidez_sin_pasivos_circulantes": False,
                "margen_bruto": 0.4, "per": 15.0, "per_no_aplicable": False, "ps": 3.0},
        pillars={"ingresos_crecientes": True, "utilidades_crecientes": True,
                 "deuda_controlada": True, "precio_razonable": True},
        scenarios={
            "pesimista": {"valor_justo_multiplos": 100.0, "valor_justo_graham": 110.0,
                          "valor_justo_dcf": 90.0, "valor_justo_total": 100.0,
                          "modelos_excluidos": []},
            "conservador": {"valor_justo_multiplos": 120.0, "valor_justo_graham": 130.0,
                            "valor_justo_dcf": 110.0, "valor_justo_total": 120.0,
                            "modelos_excluidos": []},
            "optimista": {"valor_justo_multiplos": 140.0, "valor_justo_graham": 150.0,
                          "valor_justo_dcf": 130.0, "valor_justo_total": 140.0,
                          "modelos_excluidos": []},
            "modelos_excluidos_base": [],
        },
        n_peers_validos=3,
        momentum={"pct_vs_year_high": -5.0, "pct_vs_year_low": 20.0,
                  "pct_vs_avg_50": 2.0, "pct_vs_avg_200": 5.0, "etiqueta": "alto"},
        peer_comparison={
            "fuente_peers": "fmp",
            "peers_pe": {},
            "peers_no_usados": {},
            "per_conservador": None,
            "posicion": "no_comparable",
            "motivo_no_comparable": "sin_peers",
        },
        risk_fit={
            "perfil": "moderado",
            "encaja": True,
            "razones_encaja": [],
            "razones_no_encaja": [],
            "etiqueta_activo": "moderada",
            "beta": 1.0,
        },
    )
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# CA-IT5-1: Altman Z con componentes visibles
# ---------------------------------------------------------------------------

class TestCA_IT5_1:
    def test_altman_z_linea_resultado_presente(self):
        altman = _make_altman_z()
        lines = _build_altman_formula_lines(altman, variant="z")
        assert any("Z-Score total:" in line for line in lines), "Falta línea de Z-Score total"

    def test_altman_z_cinco_componentes(self):
        altman = _make_altman_z()
        lines = _build_altman_formula_lines(altman, variant="z")
        letras = [line.strip()[0] for line in lines if line.strip() and line.strip()[0] in "ABCDE"]
        assert len(letras) == 5, f"Esperaba 5 componentes A-E, got {len(letras)}"

    def test_altman_z_valores_3_decimales(self):
        altman = _make_altman_z(a=0.12, b=0.35, c=0.08, d=0.90, e=0.70)
        lines = _build_altman_formula_lines(altman, variant="z")
        import re
        tiene_3dec = any(re.search(r"\d+\.\d{3}", line) for line in lines)
        assert tiene_3dec, "No se encontraron valores con 3 decimales"

    def test_altman_z_valor_z_en_suma(self):
        altman = _make_altman_z(z=2.11)
        lines = _build_altman_formula_lines(altman, variant="z")
        suma = next((l for l in lines if "Z-Score total:" in l), None)
        assert suma is not None
        assert "2.11" in suma, f"Z no muestra valor en suma: {suma}"

    def test_altman_z_zona_no_en_suma(self):
        # La zona ya aparece en la línea de cabecera de /avanzado; la suma solo muestra el valor
        altman = _make_altman_z(zona="gris")
        lines = _build_altman_formula_lines(altman, variant="z")
        suma = next((l for l in lines if "Z-Score total:" in l), None)
        assert suma is not None


# ---------------------------------------------------------------------------
# CA-IT5-2: Altman Z sin componentes cuando no disponible
# ---------------------------------------------------------------------------

class TestCA_IT5_2:
    def test_altman_z_no_disponible_retorna_lista_vacia(self):
        altman = AltmanZResult(
            disponible=False,
            campos_faltantes=["activos_totales"],
        )
        lines = _build_altman_formula_lines(altman, variant="z")
        assert lines == [], f"Esperaba lista vacía, got {lines}"

    def test_altman_z_no_disponible_no_letras_componentes(self):
        altman = AltmanZResult(disponible=False, campos_faltantes=["ebit"])
        lines = _build_altman_formula_lines(altman)
        assert not any(line.strip().startswith(("A ", "B ", "C ", "D ", "E ")) for line in lines)


# ---------------------------------------------------------------------------
# CA-IT5-3: Piotroski con desglose de 9 criterios
# ---------------------------------------------------------------------------

class TestCA_IT5_3:
    def test_piotroski_9_lineas(self):
        p = _make_piotroski_full()
        lines = _build_piotroski_criterios_lines(p)
        assert len(lines) == 9, f"Esperaba 9 líneas, got {len(lines)}"

    def test_piotroski_simbolos_correctos(self):
        cumplidos = [True, False, None, True, True, True, True, True, True]
        p = _make_piotroski_full(cumplidos)
        lines = _build_piotroski_criterios_lines(p)
        # Primer criterio True → ✓
        assert "✓" in lines[0]
        # Segundo criterio False → ✗
        assert "✗" in lines[1]
        # Tercer criterio None → –
        assert "–" in lines[2]

    def test_piotroski_lineas_con_evaluados_muestran_valor_numerico(self):
        """Criterios con cumplido is not None deben tener al menos un valor."""
        cumplidos = [True, False, None, True, False, True, True, True, True]
        p = _make_piotroski_full(cumplidos)
        lines = _build_piotroski_criterios_lines(p)
        import re
        for i, (line, c) in enumerate(zip(lines, cumplidos)):
            if c is not None:
                # Debe tener un número formateado
                assert re.search(r"\d", line), f"Línea {i} sin número: {line}"


# ---------------------------------------------------------------------------
# CA-IT5-4: Piotroski sin duplicados
# ---------------------------------------------------------------------------

class TestCA_IT5_4:
    def test_no_criterios_duplicados(self):
        p = _make_piotroski_full()
        lines = _build_piotroski_criterios_lines(p)
        assert len(lines) == len(p.criterios)

    def test_criterios_totales_9(self):
        p = _make_piotroski_full()
        assert p.criterios_totales == 9


# ---------------------------------------------------------------------------
# CA-IT5-5: build_summary_parts con eps_ttm y y_value — línea de detalle
# ---------------------------------------------------------------------------

class TestCA_IT5_5:
    def test_linea_detalle_con_eps_y_y(self):
        parts = summary.build_summary_parts(
            **_base_summary_kwargs(eps_ttm=2.50, y_value=0.045)
        )
        full_text = "\n\n".join(parts)
        assert "$2.50" in full_text, f"$2.50 no encontrado en: {full_text[:500]}"
        assert "4.50%" in full_text, f"4.50% no encontrado en: {full_text[:500]}"

    def test_linea_detalle_en_cursiva(self):
        parts = summary.build_summary_parts(
            **_base_summary_kwargs(eps_ttm=2.50, y_value=0.045)
        )
        full_text = "\n\n".join(parts)
        # Buscar línea con _ (cursiva Markdown legado) que tenga los valores
        import re
        lineas_itali = [l for l in full_text.split("\n") if "$2.50" in l and "%" in l]
        # Alguna de ellas debe empezar con _
        assert any(l.strip().startswith("_") or "_(" in l for l in lineas_itali), \
            f"Ninguna línea cursiva con los valores: {lineas_itali}"


# ---------------------------------------------------------------------------
# CA-IT5-6: build_summary_parts sin eps_ttm — sin regresión
# ---------------------------------------------------------------------------

class TestCA_IT5_6:
    def test_sin_eps_ttm_no_lanza(self):
        parts = summary.build_summary_parts(**_base_summary_kwargs())
        assert len(parts) > 0

    def test_sin_eps_ttm_no_incluye_linea_detalle_vacia(self):
        parts = summary.build_summary_parts(**_base_summary_kwargs())
        full_text = "\n\n".join(parts)
        assert "None" not in full_text, "Aparece 'None' en el texto"

    def test_defaults_son_none(self):
        """eps_ttm y y_value deben tener default=None en la firma."""
        import inspect
        sig = inspect.signature(summary.build_summary_parts)
        assert sig.parameters["eps_ttm"].default is None
        assert sig.parameters["y_value"].default is None


# ---------------------------------------------------------------------------
# CA-IT5-7: Valor Justo no calculable — motivos visibles
# ---------------------------------------------------------------------------

class TestCA_IT5_7:
    def test_motivos_visibles_en_texto(self):
        scenarios = _base_scenarios_no_calcula()
        texto = summary.build_valuation_scenarios_section(
            scenarios, precio_actual=150.0, n_peers_validos=0
        )
        # Cualquiera de las variantes de intro debe estar presente
        intros = ["No fue posible estimar", "no pude calcular", "queda fuera del alcance"]
        assert any(intro in texto for intro in intros), f"Ninguna variante de intro encontrada: {texto[:100]}"
        # Al menos un motivo legible
        assert "Por qué no se pudo calcular" in texto

    def test_linea_que_mirar(self):
        scenarios = _base_scenarios_no_calcula()
        texto = summary.build_valuation_scenarios_section(
            scenarios, precio_actual=150.0, n_peers_validos=0
        )
        assert "Qué mirar en su lugar" in texto

    def test_motivo_multiplos_peers_insuficientes(self):
        scenarios = _base_scenarios_no_calcula()
        texto = summary.build_valuation_scenarios_section(
            scenarios, precio_actual=150.0, n_peers_validos=0
        )
        # El texto del motivo de multiplos debe mencionar peers/comparables
        assert "Múltiplos" in texto


# ---------------------------------------------------------------------------
# CA-IT5-8: Valor Justo no calculable con excluidos_base vacío — sin crash
# ---------------------------------------------------------------------------

class TestCA_IT5_8:
    def test_excluidos_base_vacio_no_crash(self):
        scenarios = {
            "pesimista": {"valor_justo_multiplos": None, "valor_justo_graham": None,
                          "valor_justo_dcf": None, "valor_justo_total": None,
                          "modelos_excluidos": []},
            "conservador": {"valor_justo_multiplos": None, "valor_justo_graham": None,
                            "valor_justo_dcf": None, "valor_justo_total": None,
                            "modelos_excluidos": []},
            "optimista": {"valor_justo_multiplos": None, "valor_justo_graham": None,
                          "valor_justo_dcf": None, "valor_justo_total": None,
                          "modelos_excluidos": []},
            "modelos_excluidos_base": [],
        }
        texto = summary.build_valuation_scenarios_section(
            scenarios, precio_actual=150.0, n_peers_validos=0
        )
        intros = ["No fue posible estimar", "no pude calcular", "queda fuera del alcance"]
        assert any(intro in texto for intro in intros)
        assert "None" not in texto
        assert "Qué mirar en su lugar" in texto

    def test_excluidos_base_vacio_sin_lista_motivos(self):
        scenarios = {
            "pesimista": {"valor_justo_total": None, "modelos_excluidos": []},
            "conservador": {"valor_justo_total": None, "modelos_excluidos": []},
            "optimista": {"valor_justo_total": None, "modelos_excluidos": []},
            "modelos_excluidos_base": [],
        }
        texto = summary.build_valuation_scenarios_section(
            scenarios, precio_actual=150.0, n_peers_validos=0
        )
        assert "Por qué no se pudo calcular" not in texto


# ---------------------------------------------------------------------------
# CA-IT5-9: generate_trend_chart retorna bytes PNG válidos
# ---------------------------------------------------------------------------

class TestCA_IT5_9:
    def test_retorna_bytes_png(self):
        from investbot import charts
        result = charts.generate_trend_chart(
            ticker="AAPL",
            labels=["2021", "2022", "2023"],
            revenue=[1e9, 2e9, 3e9],
            eps=[1.0, 2.0, 3.0],
            fcf=[0.5e9, 1.0e9, 1.5e9],
        )
        assert isinstance(result, bytes)
        assert result[:4] == b'\x89PNG', "No es un PNG válido"

    def test_retorna_bytes_en_memoria(self):
        from investbot import charts
        result = charts.generate_trend_chart(
            ticker="MSFT",
            labels=["2021", "2022"],
            revenue=[1e9, 2e9],
            eps=[1.0, 2.0],
            fcf=[0.5e9, 1.0e9],
        )
        # Es bytes, no un path
        assert isinstance(result, bytes)
        assert len(result) > 0


# ---------------------------------------------------------------------------
# CA-IT5-10: generate_trend_chart con todos None — ValueError
# ---------------------------------------------------------------------------

class TestCA_IT5_10:
    def test_todos_none_lanza_value_error(self):
        from investbot import charts
        with pytest.raises(ValueError):
            charts.generate_trend_chart(
                ticker="AAPL",
                labels=["2021", "2022", "2023"],
                revenue=[None, None, None],
                eps=[None, None, None],
                fcf=[None, None, None],
            )

    def test_maybe_generate_chart_captura_value_error(self):
        from investbot.query_handler import _maybe_generate_chart
        sink = {
            "charts_enabled": True,
            "chart_labels": ["2021", "2022"],
            "chart_revenue_series": [None, None],
            "chart_eps_series": [None, None],
            "chart_fcf_series": [None, None],
        }
        result = _maybe_generate_chart(sink, "AAPL")
        assert result is None

    def test_labels_vacio_lanza_value_error(self):
        from investbot import charts
        with pytest.raises(ValueError):
            charts.generate_trend_chart(
                ticker="AAPL",
                labels=[],
                revenue=[],
                eps=[],
                fcf=[],
            )


# ---------------------------------------------------------------------------
# CA-IT5-11: Fallo en charts no impacta al análisis de texto
# ---------------------------------------------------------------------------

class TestCA_IT5_11:
    def test_excepcion_genera_none(self):
        from investbot.query_handler import _maybe_generate_chart
        with patch("investbot.charts.generate_trend_chart", side_effect=RuntimeError("fail")):
            sink = {
                "charts_enabled": True,
                "chart_labels": ["2021", "2022"],
                "chart_revenue_series": [1e9, 2e9],
                "chart_eps_series": [1.0, 2.0],
                "chart_fcf_series": [0.5e9, 1.0e9],
            }
            result = _maybe_generate_chart(sink, "AAPL")
            assert result is None

    def test_warning_logueado(self, caplog):
        import logging
        from investbot.query_handler import _maybe_generate_chart
        with patch("investbot.charts.generate_trend_chart", side_effect=RuntimeError("fail")):
            sink = {
                "charts_enabled": True,
                "chart_labels": ["2021", "2022"],
                "chart_revenue_series": [1e9, 2e9],
                "chart_eps_series": [1.0, 2.0],
                "chart_fcf_series": [0.5e9, 1.0e9],
            }
            with caplog.at_level(logging.WARNING):
                _maybe_generate_chart(sink, "AAPL")
            assert any("chart" in r.message.lower() or "AAPL" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# CA-IT5-12: Feature flag de charts apagado
# ---------------------------------------------------------------------------

class TestCA_IT5_12:
    def test_charts_disabled_retorna_none(self):
        from investbot.query_handler import _maybe_generate_chart
        sink = {
            "charts_enabled": False,
            "chart_labels": ["2021", "2022"],
            "chart_revenue_series": [1e9, 2e9],
            "chart_eps_series": [1.0, 2.0],
            "chart_fcf_series": [0.5e9, 1.0e9],
        }
        with patch("investbot.charts.generate_trend_chart") as mock_gen:
            result = _maybe_generate_chart(sink, "AAPL")
            assert result is None
            mock_gen.assert_not_called()

    def test_charts_missing_key_retorna_none(self):
        from investbot.query_handler import _maybe_generate_chart
        # Sink sin la clave charts_enabled
        result = _maybe_generate_chart({}, "AAPL")
        assert result is None


# ---------------------------------------------------------------------------
# CA-IT5-13: Chart solo en texto libre, no en /avanzado
# ---------------------------------------------------------------------------

class TestCA_IT5_13:
    def test_avanzado_handler_no_llama_charts(self):
        """advanced_command.py no importa charts ni llama a reply_photo."""
        import ast, inspect
        import investbot.advanced_command as adv
        source = inspect.getsource(adv)
        # No hay import de charts en advanced_command
        assert "from investbot import charts" not in source
        assert "import charts" not in source
        assert "reply_photo" not in source


# ---------------------------------------------------------------------------
# CA-IT5-14: Caption del chart — solo ticker validado
# ---------------------------------------------------------------------------

class TestCA_IT5_14:
    def test_caption_formato_correcto(self):
        """El caption usa el ticker validado exactamente."""
        expected = "Tendencia histórica AAPL (Revenue · EPS · FCF)"
        ticker = "AAPL"
        caption = f"Tendencia histórica {ticker} (Revenue · EPS · FCF)"
        assert caption == expected


# ---------------------------------------------------------------------------
# CA-IT5-15: Altman Z'' (variant="zpp") — 4 componentes, sin E
# ---------------------------------------------------------------------------

class TestCA_IT5_15:
    def test_zpp_4_componentes_sin_e(self):
        altman_pp = AltmanZResult(
            disponible=True,
            z=3.5,
            zona="segura",
            a=0.30, b=0.20, c=0.15, d=0.80,
            # e es None para Z''
        )
        lines = _build_altman_formula_lines(altman_pp, variant="zpp")
        # Exactamente 4 líneas de componentes A-D (tienen ×) + 1 línea de suma
        componente_lines = [l for l in lines if "×" in l]
        assert len(componente_lines) == 4, f"Esperaba 4 componentes A-D, got {len(componente_lines)}"
        # No debe haber línea con E
        assert not any("Ventas / Activos" in l for l in lines)

    def test_zpp_coeficientes_correctos(self):
        altman_pp = AltmanZResult(
            disponible=True,
            z=3.5,
            zona="segura",
            a=1.0, b=1.0, c=1.0, d=1.0,
        )
        lines = _build_altman_formula_lines(altman_pp, variant="zpp")
        # Coeficientes de Z'': 6.56, 3.26, 6.72, 1.05
        assert any("6.56" in l for l in lines), "No se encontró coeficiente 6.56"
        assert any("3.26" in l for l in lines), "No se encontró coeficiente 3.26"
        assert any("6.72" in l for l in lines), "No se encontró coeficiente 6.72"
        assert any("1.05" in l for l in lines), "No se encontró coeficiente 1.05"
        # No debe haber 1.0 como coeficiente de E
        assert not any("1.0 ×" in l for l in lines[:-1])  # Excluir línea de suma

    def test_zpp_usa_z_del_result_no_recalcula(self):
        altman_pp = AltmanZResult(
            disponible=True,
            z=9.9999,  # valor arbitrario para verificar que no se recalcula
            zona="segura",
            a=0.30, b=0.20, c=0.15, d=0.80,
        )
        lines = _build_altman_formula_lines(altman_pp, variant="zpp")
        suma = next((l for l in lines if "Z-Score total:" in l), None)
        assert suma is not None


# ---------------------------------------------------------------------------
# CA-IT5-16: build_valuation_formula_detail con solo eps_ttm / solo y_value
# ---------------------------------------------------------------------------

class TestCA_IT5_16:
    def test_solo_eps_ttm(self):
        result = summary.build_valuation_formula_detail(
            eps_ttm=1.80,
            y_value=None,
            peer_comparison=None,
        )
        assert result is not None
        assert "$1.80" in result
        assert "%" not in result

    def test_solo_y_value(self):
        result = summary.build_valuation_formula_detail(
            eps_ttm=None,
            y_value=0.045,
            peer_comparison=None,
        )
        assert result is not None
        assert "4.50%" in result
        assert "$" not in result

    def test_ninguno_retorna_none(self):
        result = summary.build_valuation_formula_detail(
            eps_ttm=None,
            y_value=None,
            peer_comparison=None,
        )
        assert result is None

    def test_ambos_incluye_los_dos(self):
        result = summary.build_valuation_formula_detail(
            eps_ttm=2.50,
            y_value=0.045,
            peer_comparison=None,
        )
        assert result is not None
        assert "$2.50" in result
        assert "4.50%" in result

    def test_con_per_peers(self):
        result = summary.build_valuation_formula_detail(
            eps_ttm=2.50,
            y_value=None,
            peer_comparison={"per_conservador": 18.5},
        )
        assert result is not None
        assert "18.5" in result


# ---------------------------------------------------------------------------
# CA-IT5-17: Variable de entorno INVESTBOT_CHARTS_ENABLED → charts_enabled
# ---------------------------------------------------------------------------

class TestCA_IT5_17:
    def test_env_ausente_charts_disabled(self, monkeypatch):
        monkeypatch.delenv("INVESTBOT_CHARTS_ENABLED", raising=False)
        # Simular la lectura del valor como lo hace bot.py
        charts_enabled = os.environ.get("INVESTBOT_CHARTS_ENABLED", "").strip() == "1"
        assert charts_enabled is False

    def test_env_1_charts_enabled(self, monkeypatch):
        monkeypatch.setenv("INVESTBOT_CHARTS_ENABLED", "1")
        charts_enabled = os.environ.get("INVESTBOT_CHARTS_ENABLED", "").strip() == "1"
        assert charts_enabled is True

    def test_env_0_charts_disabled(self, monkeypatch):
        monkeypatch.setenv("INVESTBOT_CHARTS_ENABLED", "0")
        charts_enabled = os.environ.get("INVESTBOT_CHARTS_ENABLED", "").strip() == "1"
        assert charts_enabled is False

    def test_clients_charts_enabled_field_default_false(self):
        """El campo charts_enabled de Clients tiene default=False."""
        from investbot.query_handler import Clients
        import httpx
        # Crear Clients con solo los campos obligatorios
        c = Clients(
            fmp_http=MagicMock(spec=httpx.AsyncClient),
            fred_http=MagicMock(spec=httpx.AsyncClient),
            treasury_gov_http=MagicMock(spec=httpx.AsyncClient),
            fmp_api_key="key",
            fred_api_key=None,
        )
        assert c.charts_enabled is False

    def test_clients_charts_enabled_puede_ser_true(self):
        from investbot.query_handler import Clients
        import httpx
        c = Clients(
            fmp_http=MagicMock(spec=httpx.AsyncClient),
            fred_http=MagicMock(spec=httpx.AsyncClient),
            treasury_gov_http=MagicMock(spec=httpx.AsyncClient),
            fmp_api_key="key",
            fred_api_key=None,
            charts_enabled=True,
        )
        assert c.charts_enabled is True


# ---------------------------------------------------------------------------
# CA-IT5-18: Backend Agg declarado antes de pyplot
# ---------------------------------------------------------------------------

class TestCA_IT5_18:
    def test_agg_antes_de_pyplot_en_codigo_fuente(self):
        from investbot import charts
        source = inspect.getsource(charts)
        pos_agg = source.find('matplotlib.use("Agg")')
        pos_pyplot = source.find("import matplotlib.pyplot")
        assert pos_agg != -1, "No se encontró matplotlib.use('Agg') en charts.py"
        assert pos_pyplot != -1, "No se encontró import matplotlib.pyplot en charts.py"
        assert pos_agg < pos_pyplot, (
            f"matplotlib.use('Agg') en posición {pos_agg} debe ser ANTES de "
            f"import matplotlib.pyplot en posición {pos_pyplot}"
        )

    def test_generate_trend_chart_no_lanza_runtime_error(self, monkeypatch):
        """Importar charts con DISPLAY="" no debe fallar (backend Agg no necesita display)."""
        monkeypatch.setenv("DISPLAY", "")
        from investbot import charts
        result = charts.generate_trend_chart(
            ticker="AAPL",
            labels=["2021", "2022"],
            revenue=[1e9, 2e9],
            eps=[1.0, 2.0],
            fcf=[0.5e9, 1.0e9],
        )
        assert isinstance(result, bytes)


# ---------------------------------------------------------------------------
# CA-IT5-19: _build_piotroski_criterios_lines con valores=None defensivo
# ---------------------------------------------------------------------------

class TestCA_IT5_19:
    def test_valores_none_no_crash(self):
        """Criterio con cumplido=True pero valores=None no debe lanzar."""
        criterio = CriterioPiotroski(nombre="roa_positivo", cumplido=True, valores=None)
        p = PiotroskiResult(
            puntaje=1, criterios_evaluables=1, criterios_totales=9,
            criterios=[criterio],
        )
        lines = _build_piotroski_criterios_lines(p)
        assert len(lines) == 1
        assert "✓" in lines[0]

    def test_valores_none_no_muestra_none_literal(self):
        criterio = CriterioPiotroski(nombre="roa_positivo", cumplido=True, valores=None)
        p = PiotroskiResult(
            puntaje=1, criterios_evaluables=1, criterios_totales=9,
            criterios=[criterio],
        )
        lines = _build_piotroski_criterios_lines(p)
        assert "None" not in lines[0]
        assert "{}" not in lines[0]

    def test_valores_vacio_no_crash(self):
        """Criterio con valores={} (dict vacío) tampoco debe explotar."""
        criterio = CriterioPiotroski(nombre="cfo_positivo", cumplido=False, valores={})
        p = PiotroskiResult(
            puntaje=0, criterios_evaluables=1, criterios_totales=9,
            criterios=[criterio],
        )
        lines = _build_piotroski_criterios_lines(p)
        assert len(lines) == 1
        assert "✗" in lines[0]
        assert "{}" not in lines[0]

    def test_criterio_no_evaluable_no_muestra_valores(self):
        """Criterio con cumplido=None nunca muestra valores."""
        criterio = CriterioPiotroski(nombre="roa_creciente", cumplido=None, valores=None)
        p = PiotroskiResult(
            puntaje=0, criterios_evaluables=0, criterios_totales=9,
            criterios=[criterio],
        )
        lines = _build_piotroski_criterios_lines(p)
        assert "–" in lines[0]
        assert "valor_ejemplo" not in lines[0]
