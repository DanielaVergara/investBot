"""R5 de SDD_resolver_ticker_gratuito.md: documentacion (CA-RT-21) y consistencia (CS-RT-12).

CA-RT-21: README, `.env.example` y SETUP documentan la busqueda por nombre, la ficha de
ETF/fondo, su limite y el interruptor; los fragmentos que exige `tests/test_fdg_docs.py`
(HEAD, sin editar) siguen presentes. CS-RT-12: ningun literal con forma de email en lo que
agrega esta spec (reutiliza el escaneo T-CS-6) y fixtures 100 % sinteticos. Sin red.
"""

from __future__ import annotations

import re
from pathlib import Path

from investbot import bot

from .test_fdg_f1b2_hardening import _emails_no_permitidos

REPO = Path(__file__).resolve().parent.parent
README = (REPO / "README.md").read_text(encoding="utf-8")
ENV = (REPO / ".env.example").read_text(encoding="utf-8")
SETUP = (REPO / "contexto" / "referencia" / "SETUP_TELEGRAM_BOT.md").read_text(encoding="utf-8")
VAR = "INVESTBOT_FINNHUB_SEARCH"
RECREATE = "up -d --no-build --force-recreate"


def _seccion_readme() -> str:
    inicio = README.index("## Búsqueda por nombre y fichas de ETF/fondo")
    return README[inicio : README.index("\n## ", inicio + 5)]


def _comentario_previo_env() -> str:
    lineas = ENV.splitlines()
    i = lineas.index(f"{VAR}=")
    bloque = []
    while i > 0 and lineas[i - 1].startswith("#"):
        i -= 1
        bloque.append(lineas[i])
    return "\n".join(reversed(bloque))


# =============================== CA-RT-21 =========================================


def test_rt_ca21_env_example_tiene_la_linea_vacia_y_enumera_los_valores():
    assert f"\n{VAR}=\n" in ENV  # vacia = activa
    comentario = _comentario_previo_env()
    for frag in ("(vacío) u on", "off", "cualquier otro valor", "apagada", RECREATE):
        assert frag in comentario, frag
    assert VAR == bot.FINNHUB_SEARCH_ENV


def test_rt_ca21_env_example_sigue_con_las_lineas_secretas_vacias():
    for linea in ENV.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", linea)
        if m and any(k in m.group(1) for k in ("KEY", "TOKEN", "USER_AGENT", "CHAT_ID")):
            assert m.group(2) == "", m.group(1)


def test_rt_ca21_readme_documenta_busqueda_ficha_limites_e_interruptor():
    s = _seccion_readme()
    for frag in (
        "SEC",
        "Finnhub",
        "/search",
        "FMP",
        "/search-symbol",
        "último respaldo",
        "ficha de mercado",
        "sin estados financieros",
        "sin análisis profundo",
        "`/avanzado`",
        "N/D",
        VAR,
        "`off`",
        "cualquier\notro valor",
        RECREATE,
    ):
        assert frag in s, frag


def test_rt_ca21_readme_actualiza_la_cifra_de_fmp_y_la_tabla_de_fuentes():
    assert "| Resolución nombre→ticker (solo si no mandaste el ticker exacto) | 0-1 | 0-1 | `/search` |" not in README
    assert "| Resolución nombre→ticker (solo si no mandaste el ticker exacto) | **0** | 0-1 |" in README
    assert "| Búsqueda por nombre o ticker | **SEC**" in README
    assert "**Finnhub** `/search`" in README
    assert "symbol_resolver.py" in README and "fund_card.py" in README
    assert f"{VAR}=off" in README


def test_rt_ca21_setup_menciona_el_interruptor_y_el_recreate():
    assert VAR in SETUP and RECREATE in SETUP


def test_rt_ca21_los_fragmentos_que_exige_test_fdg_docs_siguen_presentes():
    for frag in (
        "investbot-bot:prev-8b74b58",
        RECREATE,
        "SEC_EDGAR_USER_AGENT",
        "FINNHUB_API_KEY",
        "FRED_API_KEY",
        "scripts/compare_edgar_fmp.py",
        "COMPARE_CONFIRM=yes",
        "NO activar EDGAR",
        "NVDA, JPM, AAPL, MELI, CLPT, SPY",
        "docker stats",
        "256m",
        "SIC",
        "N/D",
    ):
        assert frag in README, frag
    assert "ya no viene de FMP" in README and "symbol=^VIX" not in README


def test_rt_ca21_la_documentacion_no_trae_keys_ni_emails_reales():
    for texto in (README, ENV, SETUP):
        assert _emails_no_permitidos(texto) == []
        assert not re.search(r"(?i)(api[_-]?key|token)\s*[=:]\s*[A-Za-z0-9_\-]{16,}", texto)


# =============================== CS-RT-12 =========================================


def _archivos_de_la_spec():
    tests = REPO / "tests"
    archivos = [
        REPO / "src" / "investbot" / "symbol_resolver.py",
        REPO / "src" / "investbot" / "fund_card.py",
        tests / "rt_helpers.py",
        *sorted(tests.glob("test_rt_*.py")),
        tests / "test_traceability_rt.py",
        REPO / "contexto" / "specs" / "abiertas" / "SDD_resolver_ticker_gratuito.md",
    ]
    fixtures = tests / "fixtures" / "rt"
    if fixtures.is_dir():
        archivos += sorted(p for p in fixtures.rglob("*") if p.is_file())
    return [a for a in archivos if a.is_file()]


def test_rt_cs12_ningun_literal_con_forma_de_email_en_lo_que_agrega_la_spec():
    archivos = _archivos_de_la_spec()
    assert len(archivos) >= 12  # control positivo: el recorrido vio los archivos nuevos
    hallazgos = []
    for a in archivos:
        for i, linea in enumerate(a.read_text(encoding="utf-8").splitlines(), 1):
            if _emails_no_permitidos(linea):
                hallazgos.append(f"{a.relative_to(REPO)}:{i}")  # valores omitidos a proposito
    assert hallazgos == []


def test_rt_cs12_el_detector_ve_un_email_real_armado_a_trozos():
    real = "alguien" + "@" + "proveedor-real.org"
    assert _emails_no_permitidos(f"UA: {real}") == [real]
    assert _emails_no_permitidos("canary-rt@example.com") == []


def test_rt_cs12_los_fixtures_nuevos_son_sinteticos_y_no_capturas_reales():
    carpeta = REPO / "tests" / "fixtures" / "rt"
    if not carpeta.is_dir():
        # Los fixtures de la spec se generan en codigo (`rt_helpers`): nada que capturar.
        assert (REPO / "tests" / "rt_helpers.py").is_file()
        return
    for p in carpeta.rglob("*"):
        if p.is_file():
            texto = p.read_text(encoding="utf-8")
            assert "sintetic" in texto.lower(), p.name
