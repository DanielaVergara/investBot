"""R4a de SDD_resolver_ticker_gratuito.md: `fund_card.py` (modulo PURO), correccion de
`fmp_provider` (402 del income-statement anual) y `SymbolResolver.name_of`.

CA-RT-12 (parte pura), 13, 14 y CS-RT-20, 21 (parte pura). Sin red real (MockTransport),
datos 100 % sinteticos. Los escapes Unicode van como `\\uXXXX`.
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import httpx
import pytest

from investbot import ai_rewrite, fmp_provider, fund_card, summary
from investbot.fundamentals import ProviderUnavailable
from investbot.symbol_resolver import Candidate
from investbot import market_data as md
from investbot.fund_card import (
    FUND_DISCLAIMER,
    FUND_NO_DATA_MSG,
    FUND_NOTICE,
    FundCard,
    build_fund_card,
)

from .test_fdg_f2a_market_data import Router
from .test_rt_market_blocks import make_service
from .test_rt_resolver import World

SRC = Path(fund_card.__file__)

NOTICE_SPEC = (
    "Este instrumento es un ETF o fondo: no tiene estados financieros propios como una "
    "empresa, por eso no calculo Valor Justo (Graham, DCF, Múltiplos), ratios ni "
    "pilares. Arriba solo van datos de mercado."
)
DISCLAIMER_SPEC = (
    "_Datos de mercado informativos, no asesoramiento financiero ni recomendación de "
    "inversión._"
)
NO_DATA_SPEC = (
    "{ticker} parece ser un ETF o fondo y ahora mismo no pude obtener su precio ni su "
    "rango de 52 semanas de una fuente gratuita. No muestro nada estimado; probá de "
    "nuevo más tarde."
)


def blk(name, source, data):
    return md.Block(name, source, data)


def snap(price=187.5, hi=200.0, lo=120.0, beta=1.25, name="Fondo Sintetico", src="finnhub"):
    """Snapshot sintetico; `None` en un campo = bloque (o clave) ausente."""
    quote = blk("quote", src, {"price": price}) if price is not None else blk("quote", None, None)
    metrics_data = {k: v for k, v in (("beta", beta), ("yearHigh", hi), ("yearLow", lo)) if v is not None}
    metrics = blk("metrics", src, metrics_data) if metrics_data else blk("metrics", None, None)
    profile = blk("profile", src, {"companyName": name}) if name is not None else blk("profile", None, None)
    return md.MarketSnapshot("SMH", quote, profile, metrics, blk("vix", None, None))


def raw(price=None, metrics=None, name=None):
    """Snapshot con datos crudos arbitrarios (valores invalidos incluidos)."""
    return md.MarketSnapshot(
        "SMH",
        blk("quote", "finnhub", {"price": price}),
        blk("profile", "finnhub", {"companyName": name}),
        blk("metrics", "finnhub", metrics or {"unused": 1}),
        blk("vix", None, None),
    )


def parse_legacy(text):
    """Imita el Markdown legado de Telegram: `\\` + `_*`[` escapa; `[` suelto o un
    delimitador sin par es `BadRequest`."""
    count, i = {"*": 0, "_": 0, "`": 0}, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text) and text[i + 1] in "_*`[":
            i += 2
            continue
        if c == "[":
            raise ValueError("Can't parse entities: [ sin escapar")
        if c in count:
            count[c] += 1
        i += 1
    odd = [k for k, v in count.items() if v % 2]
    if odd:
        raise ValueError(f"Can't parse entities: {odd}")


# =============================== CA-RT-12 (parte pura) ============================


def test_rt_ca12_las_constantes_de_texto_son_exactas():
    assert FUND_NOTICE == NOTICE_SPEC
    assert FUND_DISCLAIMER == DISCLAIMER_SPEC
    assert FUND_NO_DATA_MSG == NO_DATA_SPEC
    assert summary.DISCLAIMER_NO_ASESORAMIENTO not in FUND_DISCLAIMER


def test_rt_ca12_ficha_completa_texto_exacto_con_fuente_por_linea():
    card = build_fund_card("SMH", snap(), name="Sintetico Semis ETF")
    assert card == FundCard(
        "*Sintetico Semis ETF (SMH)* · ETF/fondo\n"
        "Precio: US$ 187.50 (fuente: Finnhub)\n"
        "Rango de 52 semanas: US$ 120.00 – US$ 200.00 (fuente: Finnhub)\n"
        "Beta: 1.25 (fuente: Finnhub)\n"
        "\n" + NOTICE_SPEC + "\n" + DISCLAIMER_SPEC,
        "Markdown",
        True,
    )
    parse_legacy(card.text)


def test_rt_ca12_la_fuente_se_declara_por_bloque_finnhub_o_fmp():
    mixed = md.MarketSnapshot(
        "SMH",
        blk("quote", "fmp", {"price": 10.0}),
        blk("profile", None, None),
        blk("metrics", "finnhub", {"beta": 0.9, "yearHigh": 12.0, "yearLow": 8.0}),
        blk("vix", None, None),
    )
    lines = build_fund_card("SMH", mixed).text.splitlines()
    assert lines[1] == "Precio: US$ 10.00 (fuente: FMP)"
    assert lines[2].endswith("(fuente: Finnhub)") and lines[3] == "Beta: 0.90 (fuente: Finnhub)"


def test_rt_ca12_nombre_candidato_gana_a_perfil_y_sin_ninguno_el_titulo_es_solo_el_ticker():
    assert build_fund_card("SMH", snap(name="Del Perfil"), "Del Candidato").text.startswith(
        "*Del Candidato (SMH)*"
    )
    assert build_fund_card("SMH", snap(name="Del Perfil")).text.startswith("*Del Perfil (SMH)*")
    for blank in (None, "", "   ", "\u200b\u202e", 5):
        assert build_fund_card("SMH", snap(name=None), blank).text.startswith("*SMH* · ETF/fondo\n")
    assert build_fund_card("SMH", raw(price=1.0, name=["x"])).text.startswith("*SMH* ·")


def test_rt_ca12_el_modulo_no_depende_de_estados_ni_de_teclados_ni_de_ia():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    importados = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            importados |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            importados |= {f"{node.module}.{a.name}" for a in node.names}
    assert importados <= {
        "__future__.annotations", "math", "dataclasses.dataclass", "typing.Any",
        "typing.Optional", "investbot.summary",
    }
    codigo = SRC.read_text(encoding="utf-8").casefold()
    for prohibido in ("explanationcontext", "xp:", "esc:", "vent:", "ai_rewrite", "gemini",
                      "fundamentals", "edgar", "httpx", "telegram", "inlinekeyboard"):
        assert prohibido not in codigo.split('"""', 2)[2], prohibido
    assert {f.name for f in dataclasses.fields(FundCard)} == {"text", "parse_mode", "has_data"}


def test_rt_ca12_con_ia_parcheada_para_lanzar_la_ficha_se_arma_igual(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("la ficha no debe llamar a la IA")

    monkeypatch.setattr(ai_rewrite, "rewrite_parts", boom)
    assert build_fund_card("SMH", snap()).has_data


async def test_rt_ca12_con_bloques_reales_de_market_data_service():
    router = Router()
    svc = make_service(router)
    snapshot = await svc.fetch("SMH", blocks=frozenset({"quote", "profile", "metrics"}))
    card = build_fund_card("SMH", snapshot)
    assert card.has_data and card.parse_mode == "Markdown"
    assert "Precio: US$ 187.50 (fuente: Finnhub)" in card.text
    assert "Rango de 52 semanas: US$ 120.00 – US$ 200.00 (fuente: Finnhub)" in card.text
    assert "Beta: 1.25 (fuente: Finnhub)" in card.text and "N/D" not in card.text
    assert "Empresa Sintetica SA (SMH)" in card.text
    assert set(router.hosts()) == {"finnhub.io"}


# =============================== CA-RT-13 =========================================


def test_rt_ca13_precio_ausente_es_nd_nunca_cero():
    text = build_fund_card("SMH", snap(price=None)).text
    assert "Precio: N/D" in text and "$0" not in text and "0.00" not in text.split("Rango")[0]


def test_rt_ca13_rango_ausente_es_nd_y_beta_ausente_es_nd():
    assert "Rango de 52 semanas: N/D" in build_fund_card("SMH", snap(hi=None, lo=None)).text
    assert "Beta: N/D" in build_fund_card("SMH", snap(beta=None)).text


def test_rt_ca13_todo_ausente_es_el_mensaje_fijo_sin_parse_mode():
    for snapshot in (snap(None, None, None, None, None), raw(price=0, metrics={"beta": float("nan")})):
        card = build_fund_card("SMH", snapshot)
        assert card == FundCard(NO_DATA_SPEC.format(ticker="SMH"), None, False)
    assert "plan gratuito de FMP" not in card.text


def test_rt_ca13_sin_datos_el_ticker_se_revalida_y_el_mensaje_no_lleva_nombre():
    empty = snap(None, None, None, None, "Nombre *hostil*")
    assert build_fund_card("a b", empty).text.startswith("? parece ser")
    assert build_fund_card(None, empty).text.startswith("? parece ser")
    assert "hostil" not in build_fund_card("SMH", empty).text
    assert build_fund_card("BRK-B", snap()).text.splitlines()[0].endswith("(BRK-B)* · ETF/fondo")


# =============================== CA-RT-14 =========================================


NOMBRES_HOSTILES = [
    "a*b", "a_b", "a`b", "a[b", "a\\", "a\\*b", "*", "_", "`", "[", "\\",
    "x\ny*z", "\u202eevil*", "\u2066a_b\u2069", "\x00*\x1f_", "[link](http://x)", "*" * 300,
    "ab\\ cd", "\u0085_\u2028*", "z" * 300,
]


@pytest.mark.parametrize("hostil", NOMBRES_HOSTILES)
def test_rt_ca14_nombre_hostil_sale_escapado_acotado_y_parsea(hostil):
    for card in (build_fund_card("SMH", snap(), name=hostil), build_fund_card("SMH", snap(name=hostil))):
        parse_legacy(card.text)
        title = card.text.splitlines()[0]
        assert "\n" not in title and card.text.count("\n") == 6
        assert len(title) <= 2 * summary.MAX_NOMBRE_TERCERO + 40
        assert not any(ch in card.text for ch in "\u202e\u2066\u2069\x00\u0085\u2028")


def test_rt_ca14_el_validador_detecta_un_nombre_sin_escapar_control_positivo():
    for roto in ("*a*b (SMH)*", "a_b", "a[b", "`x"):
        with pytest.raises(ValueError):
            parse_legacy(roto)
    parse_legacy("a\\*b\\_c\\`d\\[e\\ x")


def test_rt_ca14_nombre_de_300_caracteres_se_acota_a_100_antes_de_escapar():
    title = build_fund_card("SMH", snap(), name="n" * 300).text.splitlines()[0]
    assert title == f"*{'n' * 100} (SMH)* · ETF/fondo"
    title = build_fund_card("SMH", snap(), name="*" * 300).text.splitlines()[0]
    escaped = "\\*" * 100
    assert title == f"*{escaped} (SMH)* · ETF/fondo"


# =============================== CS-RT-20 =========================================

NO_VALIDOS = [0, 0.0, -1.0, float("inf"), float("-inf"), float("nan"), True, False, "187.5", None, [], {}]


@pytest.mark.parametrize("bad", NO_VALIDOS)
def test_rt_cs20_precio_invalido_es_nd_nunca_cero_y_el_resto_se_muestra(bad):
    text = build_fund_card("SMH", raw(price=bad, metrics={"beta": 1.0})).text
    assert "Precio: N/D" in text and "US$ 0" not in text and "Beta: 1.00" in text


@pytest.mark.parametrize(
    "metrics",
    [
        {"yearHigh": 100.0, "yearLow": 120.0},  # invertido
        {"yearHigh": 100.0}, {"yearLow": 100.0},  # un solo extremo
        {"yearHigh": float("inf"), "yearLow": 1.0}, {"yearHigh": 9.0, "yearLow": float("nan")},
        {"yearHigh": 9.0, "yearLow": 0}, {"yearHigh": 0, "yearLow": 0}, {"yearHigh": -5.0, "yearLow": -9.0},
        {"yearHigh": True, "yearLow": 1.0}, {"yearHigh": "9", "yearLow": "1"},
        {"yearHigh": None, "yearLow": None},
    ],
)
def test_rt_cs20_rango_invalido_o_incompleto_es_nd(metrics):
    text = build_fund_card("SMH", raw(price=5.0, metrics={**metrics, "beta": 0.5})).text
    assert "Rango de 52 semanas: N/D" in text
    assert "Precio: US$ 5.00" in text and "Beta: 0.50" in text  # el precio se muestra sin rango


def test_rt_cs20_rango_valido_incluido_el_borde_low_igual_high():
    text = build_fund_card("SMH", raw(metrics={"yearHigh": 50.0, "yearLow": 50.0})).text
    assert "Rango de 52 semanas: US$ 50.00 – US$ 50.00 (fuente: Finnhub)" in text
    assert "Precio: N/D" in text and "Beta: N/D" in text


@pytest.mark.parametrize(
    "beta, shown",
    [(-0.35, "-0.35"), (0.0, "0.00"), (-1.0, "-1.00"), (2, "2.00"), (1.005, "1.00")],
)
def test_rt_cs20_la_beta_puede_ser_negativa_o_cero(beta, shown):
    assert f"Beta: {shown} (fuente: Finnhub)" in build_fund_card("SMH", raw(price=1.0, metrics={"beta": beta})).text


@pytest.mark.parametrize("beta", [float("inf"), float("-inf"), float("nan"), True, "1.2", None, []])
def test_rt_cs20_beta_invalida_es_nd(beta):
    assert "Beta: N/D" in build_fund_card("SMH", raw(price=1.0, metrics={"beta": beta})).text


def test_rt_cs20_formato_con_miles_y_sin_exponentes_en_valores_enormes():
    text = build_fund_card("SMH", raw(price=1234567.891, metrics={"yearHigh": 2e6, "yearLow": 1e3})).text
    assert "Precio: US$ 1,234,567.89" in text and "US$ 1,000.00 – US$ 2,000,000.00" in text
    assert "e+" not in text and "NaN" not in text and "Infinity" not in text


# =============================== CS-RT-21 (parte pura) ============================


def test_rt_cs21_nombre_hostil_con_barra_final_antes_del_espacio_parsea():
    card = build_fund_card("SMH", snap(), name="Fondo\\")
    assert card.text.splitlines()[0] == "*Fondo\\ (SMH)* · ETF/fondo"
    parse_legacy(card.text)
    assert card.parse_mode == "Markdown"


def test_rt_cs21_sin_sanear_el_nombre_hostil_romperia_el_parseo_control_negativo():
    with pytest.raises(ValueError):
        parse_legacy("*a*b (SMH)* · ETF/fondo")


def test_rt_cs21_la_ficha_no_llama_ia_ni_construye_teclado(monkeypatch):
    import investbot.gemini_client as gc

    for target in (ai_rewrite, gc):
        for attr in [a for a in dir(target) if a in ("rewrite_parts", "explain", "generate", "call")]:
            monkeypatch.setattr(target, attr, lambda *a, **k: (_ for _ in ()).throw(AssertionError(attr)))
    card = build_fund_card("SMH", snap(), name="*_`[\\\u202e")
    assert not hasattr(card, "reply_markup") and "xp:" not in card.text
    parse_legacy(card.text)


# =============================== fmp_provider (BK-2) ==============================


def _fmp_router(annual_income_status):
    seen = []

    def handler(request):
        seen.append((request.url.path.rsplit("/", 1)[-1], request.url.params.get("period")))
        path = request.url.path
        if path.endswith("/income-statement"):
            if request.url.params.get("period") == "quarter":
                return httpx.Response(200, json=[])
            return httpx.Response(annual_income_status, text="Premium Query Parameter: symbol not available")
        return httpx.Response(200, json=[])

    return handler, seen


async def test_rt_fmp_income_statement_anual_con_402_cede_al_siguiente_proveedor():
    handler, seen = _fmp_router(402)
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderUnavailable) as exc_info:
        await fmp_provider.FmpProvider(http, "k").fetch("SYNT", quarters=4)
    assert exc_info.value.code == "fmp_sin_estados"
    assert any("income-statement" in p for p, _ in seen)
    await http.aclose()


async def test_rt_fmp_income_statement_anual_con_error_de_fmp_cede_al_siguiente_proveedor():
    for status in (429, 500, 401):
        handler, _ = _fmp_router(status)
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with pytest.raises(ProviderUnavailable) as exc_info:
            await fmp_provider.FmpProvider(http, "k").fetch("SYNT", quarters=4)
        assert exc_info.value.code == "fmp_sin_estados"
        await http.aclose()


async def test_rt_fmp_income_statement_anual_con_datos_sigue_igual_control_positivo():
    def handler(request):
        if request.url.path.endswith("/income-statement") and request.url.params.get("period") != "quarter":
            return httpx.Response(200, json=[{"revenue": 1}])
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await fmp_provider.FmpProvider(http, "k").fetch("SYNT", quarters=4)
    assert result.income_a == [{"revenue": 1}]
    await http.aclose()


# =============================== SymbolResolver.name_of ===========================


async def test_rt_ca12_name_of_lee_el_nombre_cacheado_sin_red_ni_tocar_la_cache():
    w = World(sec=False)
    assert w.resolver.name_of("SMH") is None
    w.resolver._remember(Candidate("SMH", "n" * 300, "fund", "finnhub"))
    w.resolver._remember(Candidate("VOO", None, "fund", "sec"))
    before = list(w.resolver._kinds)
    assert w.resolver.name_of("smh") == "n" * 100 and w.resolver.name_of("VOO") is None
    assert list(w.resolver._kinds) == before
    for bad in (None, 5, "a b", "SMH\n", "ZZZZ"):
        assert w.resolver.name_of(bad) is None
    w.clock.advance(25 * 3600)
    assert w.resolver.name_of("SMH") is None
    assert w.n() == 0
