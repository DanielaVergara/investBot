"""S3 de SDD_sin_parte_gratuita_iter2.md: basic_card.py puro (CA-SB-9, 10, 20; CS-SB-1, 9).

Fixtures sinteticos; net_guard autouse activo; sin red real.
Todo texto constante usa escapes \\uXXXX donde aplica.
"""

from __future__ import annotations

import os

import pytest

import investbot.basic_card as bc
from investbot import market_data as md
from investbot.basic_card import (
    BASIC_DISCLAIMER,
    BASIC_NO_DATA_MSG,
    BASIC_NOTICE_SIN_BUSQUEDA,
    BASIC_NOTICE_SIN_ESTADOS,
    BASIC_NOTICE_TEMPORAL,
    BASIC_RATIOS_ENABLED,
    BasicCard,
    build_basic_card,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SOURCE_FINNHUB = md.SOURCE_FINNHUB
SOURCE_FMP = md.SOURCE_FMP


def blk(name: str, source, data):
    return md.Block(name, source, data)


def blk_nd(name: str):
    return md.Block(name, None, None)


def snap_finnhub(
    *,
    c=150.0,
    hi=200.0,
    lo=100.0,
    beta=1.10,
    currency="USD",
    cap_m=50_000.0,
    country="US",
    company_name="Empresa Sintetica",
    industry=None,
):
    """Snapshot Finnhub sintetico.

    cap_m: marketCapitalization en millones (Finnhub).
    """
    quote_data = {}
    if c is not None:
        quote_data["c"] = c
    quote = blk("quote", SOURCE_FINNHUB, quote_data)

    metrics_data: dict = {}
    if hi is not None:
        metrics_data["52WeekHigh"] = hi
    if lo is not None:
        metrics_data["52WeekLow"] = lo
    if beta is not None:
        metrics_data["beta"] = beta
    metrics = blk("metrics", SOURCE_FINNHUB, metrics_data) if metrics_data else blk_nd("metrics")

    profile_data: dict = {}
    if currency is not None:
        profile_data["currency"] = currency
    if cap_m is not None:
        profile_data["marketCapitalization"] = cap_m
    if country is not None:
        profile_data["country"] = country
    if company_name is not None:
        profile_data["companyName"] = company_name
    if industry is not None:
        profile_data["industry"] = industry
    profile = blk("profile", SOURCE_FINNHUB, profile_data) if profile_data else blk_nd("profile")

    return md.MarketSnapshot("SYNT", quote, profile, metrics, blk_nd("vix"))


def snap_fmp(
    *,
    price=150.0,
    hi=200.0,
    lo=100.0,
    beta=1.10,
    currency="USD",
    mkt_cap=50_000_000_000.0,
    country="US",
    company_name="Empresa Sintetica",
):
    """Snapshot FMP sintetico."""
    quote_data = {}
    if price is not None:
        quote_data["price"] = price
    quote = blk("quote", SOURCE_FMP, quote_data)

    metrics_data: dict = {}
    if hi is not None:
        metrics_data["52WeekHigh"] = hi
    if lo is not None:
        metrics_data["52WeekLow"] = lo
    if beta is not None:
        metrics_data["beta"] = beta
    metrics = blk("metrics", SOURCE_FMP, metrics_data) if metrics_data else blk_nd("metrics")

    profile_data: dict = {}
    if currency is not None:
        profile_data["currency"] = currency
    if mkt_cap is not None:
        profile_data["mktCap"] = mkt_cap
    if country is not None:
        profile_data["country"] = country
    if company_name is not None:
        profile_data["companyName"] = company_name
    profile = blk("profile", SOURCE_FMP, profile_data) if profile_data else blk_nd("profile")

    return md.MarketSnapshot("SYNT", quote, profile, metrics, blk_nd("vix"))


def parse_legacy(text: str) -> None:
    """Falla si el texto rompe el Markdown legado de Telegram."""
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


# ===========================================================================
# CA-SB-9: build_basic_card pura
# ===========================================================================


def test_sb_ca9_ficha_completa_has_data_true():
    """Fixture normal USD Finnhub -> ficha correcta con has_data=True."""
    card = build_basic_card(
        "SYNT",
        "Empresa Sintetica",
        snap_finnhub(c=150.0, hi=200.0, lo=100.0, beta=1.10, cap_m=50_000.0),
        None,
        "sin_estados",
    )
    assert card.has_data is True
    assert "Precio: US$ 150.00  (fuente: Finnhub)" in card.text
    assert "Rango de 52 semanas: US$ 100.00 – US$ 200.00  (fuente: Finnhub)" in card.text
    assert "Beta: 1.10  (fuente: Finnhub)" in card.text
    assert "Capitalización: US$ 50,000,000,000  (fuente: Finnhub)" in card.text
    assert "País: US" in card.text
    assert BASIC_DISCLAIMER in card.text


def test_sb_ca9_precio_cero_es_nd():
    """c=0 -> 'Precio: N/D', nunca 'Precio: US$ 0.00'."""
    card = build_basic_card("SYNT", None, snap_finnhub(c=0), None, "sin_estados")
    assert "Precio: N/D" in card.text
    assert "Precio: US$ 0.00" not in card.text
    assert "Precio: 0.00" not in card.text


def test_sb_ca9_precio_none_es_nd():
    """c=None -> 'Precio: N/D'."""
    snapshot = snap_finnhub(c=None)
    # quote data sin clave 'c'
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "Precio: N/D" in card.text


def test_sb_ca9_precio_bool_es_nd():
    """c=True (bool) -> 'Precio: N/D'."""
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": True}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD", "country": "US", "marketCapitalization": 1.0}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.0, "52WeekHigh": 2.0, "52WeekLow": 1.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "Precio: N/D" in card.text


def test_sb_ca9_precio_string_es_nd():
    """c='150' (str) -> 'Precio: N/D'."""
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": "150"}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD", "country": "US", "marketCapitalization": 1.0}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.0, "52WeekHigh": 2.0, "52WeekLow": 1.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "Precio: N/D" in card.text


def test_sb_ca9_precio_inf_es_nd():
    """c=inf -> 'Precio: N/D'."""
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": float("inf")}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD", "country": "US", "marketCapitalization": 1.0}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.0, "52WeekHigh": 2.0, "52WeekLow": 1.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "Precio: N/D" in card.text


def test_sb_ca9_precio_nan_es_nd():
    """c=NaN -> 'Precio: N/D'."""
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": float("nan")}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD", "country": "US", "marketCapitalization": 1.0}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.0, "52WeekHigh": 2.0, "52WeekLow": 1.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "Precio: N/D" in card.text


def test_sb_ca9_rango_low_mayor_que_high_es_nd():
    """lo > hi -> 'Rango de 52 semanas: N/D'."""
    card = build_basic_card(
        "SYNT", None, snap_finnhub(hi=100.0, lo=200.0), None, "sin_estados"
    )
    assert "Rango de 52 semanas: N/D" in card.text


def test_sb_ca9_rango_extremo_unico_es_nd():
    """Solo un extremo del rango (hi sin lo, o lo sin hi) -> 'Rango de 52 semanas: N/D'."""
    for hi_v, lo_v in [(200.0, None), (None, 100.0)]:
        card = build_basic_card("SYNT", None, snap_finnhub(hi=hi_v, lo=lo_v), None, "sin_estados")
        assert "Rango de 52 semanas: N/D" in card.text


def test_sb_ca9_beta_negativa_es_valida():
    """Beta negativa es valida (no N/D)."""
    card = build_basic_card(
        "SYNT", None, snap_finnhub(beta=-0.42), None, "sin_estados"
    )
    assert "Beta: -0.42  (fuente: Finnhub)" in card.text


def test_sb_ca9_cap_no_usd_es_nd():
    """currency=TWD -> 'Capitalizacion: N/D'."""
    card = build_basic_card(
        "SYNT", None, snap_finnhub(currency="TWD", cap_m=5_000.0), None, "sin_estados"
    )
    assert "Capitalización: N/D" in card.text


def test_sb_ca9_moneda_no_informada():
    """Sin currency en perfil -> '(moneda no informada)' en precio."""
    card = build_basic_card(
        "SYNT", None, snap_finnhub(currency=None, cap_m=None), None, "sin_estados"
    )
    assert "(moneda no informada)" in card.text


def test_sb_ca9_adr_twd_precio_con_etiqueta_moneda():
    """ADR con currency=TWD -> precio con '(moneda del perfil: TWD, no confirmada...)'."""
    card = build_basic_card(
        "SYNT", None, snap_finnhub(currency="TWD", cap_m=None), None, "sin_estados"
    )
    assert "(moneda del perfil: TWD, no confirmada para la cotización)" in card.text


def test_sb_ca9_aviso_sin_estados():
    """reason='sin_estados' -> BASIC_NOTICE_SIN_ESTADOS interpolado."""
    card = build_basic_card("SYNT", None, snap_finnhub(), None, "sin_estados")
    assert BASIC_NOTICE_SIN_ESTADOS.format(ticker="SYNT") in card.text


def test_sb_ca9_aviso_temporal():
    """reason='temporal' -> BASIC_NOTICE_TEMPORAL interpolado."""
    card = build_basic_card("SYNT", None, snap_finnhub(), None, "temporal")
    assert BASIC_NOTICE_TEMPORAL.format(ticker="SYNT") in card.text


def test_sb_ca9_aviso_sin_busqueda():
    """reason='sin_busqueda' -> BASIC_NOTICE_SIN_BUSQUEDA interpolado."""
    card = build_basic_card("SYNT", None, snap_finnhub(), None, "sin_busqueda")
    assert BASIC_NOTICE_SIN_BUSQUEDA.format(ticker="SYNT") in card.text


def test_sb_ca9_sin_texto_plan_gratuito_ni_fmp_suelto():
    """El texto no contiene 'plan gratuito'; 'FMP' solo en '(fuente: FMP)'."""
    card = build_basic_card("SYNT", None, snap_finnhub(), None, "sin_estados")
    assert "plan gratuito" not in card.text
    # En ficha Finnhub no hay 'FMP' en absoluto
    assert "FMP" not in card.text


def test_sb_ca9_fmp_precio_desde_price():
    """Snapshot FMP -> precio desde 'price', no 'c'."""
    card = build_basic_card("SYNT", None, snap_fmp(price=200.0), None, "sin_estados")
    assert "Precio: US$ 200.00  (fuente: FMP)" in card.text


def test_sb_ca9_fmp_cap_desde_mktcap():
    """Snapshot FMP USD -> cap desde 'mktCap' en unidades absolutas."""
    card = build_basic_card("SYNT", None, snap_fmp(mkt_cap=100_000_000_000.0), None, "sin_estados")
    assert "Capitalización: US$ 100,000,000,000  (fuente: FMP)" in card.text


def test_sb_ca9_industry_sic_tuple():
    """industry_sic=(texto, label) -> 'Industria: ... (label)'."""
    card = build_basic_card(
        "SYNT", None, snap_finnhub(industry=None),
        ("Technology Hardware", "SIC de la SEC"),
        "sin_estados",
    )
    assert "Industria: Technology Hardware  (SIC de la SEC)" in card.text


def test_sb_ca9_pais_aparece_cuando_es_valido():
    """country='US' -> 'Pais: US' en la ficha."""
    card = build_basic_card("SYNT", None, snap_finnhub(country="US"), None, "sin_estados")
    assert "País: US" in card.text


# ===========================================================================
# CA-SB-10 (parte pura)
# ===========================================================================


def test_sb_ca10_sin_precio_rango_beta_no_data():
    """Sin precio, rango ni beta -> BASIC_NO_DATA_MSG, has_data=False."""
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": float("nan"), "52WeekHigh": 0, "52WeekLow": 0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert card.has_data is False
    assert card.text == BASIC_NO_DATA_MSG.format(ticker="SYNT")


def test_sb_ca10_con_datos_has_data_true():
    """Con precio valido -> has_data=True."""
    card = build_basic_card("SYNT", None, snap_finnhub(c=100.0), None, "sin_estados")
    assert card.has_data is True


def test_sb_ca10_solo_beta_sin_precio_rango_has_data_true():
    """Solo beta valida (sin precio ni rango) -> has_data=True."""
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.5, "52WeekHigh": 0, "52WeekLow": 0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert card.has_data is True


def test_sb_ca10_nombre_hostil_no_rompe_markdown():
    """Nombre con *, _, backtick, [, bidi -> texto no rompe Markdown."""
    hostile = "*Bold* _italic_ `code` [link] ‮ RTL ​"
    card = build_basic_card("SYNT", hostile, snap_finnhub(), None, "sin_estados")
    assert card.has_data is True
    parse_legacy(card.text)


def test_sb_ca10_nombre_backtick_escapado():
    """Nombre con backtick -> escapado; no rompe Markdown."""
    card = build_basic_card("SYNT", "Apple`s Inc", snap_finnhub(), None, "sin_estados")
    parse_legacy(card.text)


def test_sb_ca10_nombre_backslash_escapado():
    """Nombre con backslash -> escapado correctamente."""
    card = build_basic_card("SYNT", "A\\B Corp", snap_finnhub(), None, "sin_estados")
    parse_legacy(card.text)


# ===========================================================================
# CA-SB-20: BASIC_RATIOS_ENABLED y ratios
# ===========================================================================


def test_sb_ca20_ratios_disabled_no_aparecen():
    """BASIC_RATIOS_ENABLED=False -> sin lineas de ratio aunque el snapshot las tenga."""
    assert BASIC_RATIOS_ENABLED is False
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "peTTM": 25.0, "psTTM": 5.0, "epsTTM": 3.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "PER" not in card.text
    assert "peTTM" not in card.text
    assert "P/S" not in card.text


def test_sb_ca20_ratios_enabled_per_positivo_aparece(monkeypatch):
    """Con BASIC_RATIOS_ENABLED=True: peTTM>0 -> linea PER aparece."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "peTTM": 25.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "PER (TTM)" in card.text


def test_sb_ca20_ratios_enabled_per_negativo_no_aparece(monkeypatch):
    """peTTM<0 -> sin linea PER."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "peTTM": -5.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "PER (TTM)" not in card.text


def test_sb_ca20_ratios_enabled_per_cero_no_aparece(monkeypatch):
    """peTTM=0 -> sin linea PER."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "peTTM": 0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "PER (TTM)" not in card.text


def test_sb_ca20_ratios_enabled_per_nan_no_aparece(monkeypatch):
    """peTTM=NaN -> sin linea PER."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "peTTM": float("nan")}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "PER (TTM)" not in card.text


def test_sb_ca20_ratios_enabled_otro_ratio_negativo_aparece(monkeypatch):
    """epsTTM negativo -> aparece (ratios no-PER pueden ser negativos)."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "epsTTM": -1.5}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "BPA (TTM)" in card.text
    assert "-1.50" in card.text


def test_sb_ca20_sin_veredicto_cara_barata(monkeypatch):
    """Nunca aparece 'cara' ni 'barata' en la ficha basica."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "peTTM": 10.0, "psTTM": 2.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "cara" not in card.text.lower()
    assert "barata" not in card.text.lower()


def test_sb_ca20_ratios_enabled_ratio_inf_no_aparece(monkeypatch):
    """ratio con valor inf -> no aparece (no es finito)."""
    monkeypatch.setattr(bc, "BASIC_RATIOS_ENABLED", True)
    snapshot = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                         "psTTM": float("inf")}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
    assert "P/S (TTM)" not in card.text


# ===========================================================================
# CS-SB-1: allowlist de currency, country, industry, nombre
# ===========================================================================


def test_sb_cs1_currency_lowercase_es_moneda_no_informada():
    """currency='usd' (minusculas) -> falla regex -> '(moneda no informada)'."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(currency="usd"),
        None, "sin_estados",
    )
    assert "(moneda no informada)" in card.text


def test_sb_cs1_currency_con_espacio_es_moneda_no_informada():
    """currency='TWD ' (con espacio) -> falla regex -> '(moneda no informada)'."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(currency="TWD "),
        None, "sin_estados",
    )
    assert "(moneda no informada)" in card.text


def test_sb_cs1_currency_vacio_es_moneda_no_informada():
    """currency='' -> falla regex -> '(moneda no informada)'."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(currency=""),
        None, "sin_estados",
    )
    assert "(moneda no informada)" in card.text


def test_sb_cs1_country_lowercase_sin_linea():
    """country='tw' (2 letras minusculas) -> falla regex -> sin linea de pais."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(country="tw"),
        None, "sin_estados",
    )
    assert "País:" not in card.text


def test_sb_cs1_country_tres_letras_sin_linea():
    """country='TWN' (3 letras) -> falla regex [A-Z]{2} -> sin linea de pais."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(country="TWN"),
        None, "sin_estados",
    )
    assert "País:" not in card.text


def test_sb_cs1_industry_larga_truncada_a_60():
    """industry con 500 chars -> truncada a 60 en la ficha."""
    long_ind = "A" * 500
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(industry=long_ind),
        None, "sin_estados",
    )
    assert "Industria:" in card.text
    # El valor mostrado tiene max 60 chars (mas el sanitize que no agrega longitud extra aqui)
    for line in card.text.splitlines():
        if line.startswith("Industria:"):
            ind_val = line.split("  (")[0].replace("Industria: ", "")
            assert len(ind_val) <= 60


def test_sb_cs1_industry_con_newline_limpiada():
    """industry con '\\n' -> limpiada por _clean_text."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(industry="Tech\nHardware"),
        None, "sin_estados",
    )
    assert "Industria:" in card.text
    for line in card.text.splitlines():
        if line.startswith("Industria:"):
            assert "\n" not in line


def test_sb_cs1_industry_con_null_char_limpiada():
    """industry con '\\x00' -> limpiada por _clean_text."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(industry="Tech\x00Hardware"),
        None, "sin_estados",
    )
    assert "Industria:" in card.text
    for line in card.text.splitlines():
        if line.startswith("Industria:"):
            assert "\x00" not in line


def test_sb_cs1_nombre_hostil_sanitizado_no_bidi():
    """Nombre con bidi (RTL override) -> sanitizado; no hay marcas bidi en texto."""
    hostile = "Empresa‮ S.A."
    card = build_basic_card("SYNT", hostile, snap_finnhub(), None, "sin_estados")
    assert "‮" not in card.text
    parse_legacy(card.text)


def test_sb_cs1_nombre_con_corchete_escapado():
    """Nombre con '[' -> escapado para Markdown."""
    card = build_basic_card("SYNT", "Corp [X]", snap_finnhub(), None, "sin_estados")
    parse_legacy(card.text)


def test_sb_cs1_fmp_cap_no_usd_es_nd():
    """FMP con currency=TWD -> 'Capitalizacion: N/D'."""
    card = build_basic_card(
        "SYNT", None,
        snap_fmp(currency="TWD", mkt_cap=50_000_000_000.0),
        None, "sin_estados",
    )
    assert "Capitalización: N/D" in card.text


def test_sb_cs1_industry_sic_texto_vacio_sin_linea():
    """industry_sic con texto vacio/solo espacios -> sin linea de industria."""
    card = build_basic_card(
        "SYNT", None,
        snap_finnhub(industry=None),
        ("   ", "SIC de la SEC"),
        "sin_estados",
    )
    assert "Industria:" not in card.text


# ===========================================================================
# Cobertura auxiliar de ramas internas
# ===========================================================================


def test_sb_ca9_ramas_internas_de_cobertura():
    """Cubre varias ramas defensivas: _clean_text no-str, quote N/D, FMP cap sin mktCap,
    industry_sic con ind_text no-str, industry de perfil vacia despues de sanitize."""
    from investbot.basic_card import _clean_text

    # _clean_text con valor no-string
    assert _clean_text(None) == ""
    assert _clean_text(42) == ""

    # quote block N/D con beta valida -> has_data=True, Precio: N/D
    snap_nd_quote = md.MarketSnapshot(
        "SYNT",
        blk_nd("quote"),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.5, "52WeekHigh": 200.0, "52WeekLow": 100.0}),
        blk_nd("vix"),
    )
    card = build_basic_card("SYNT", None, snap_nd_quote, None, "sin_estados")
    assert card.has_data is True
    assert "Precio: N/D" in card.text

    # FMP source con mktCap None -> cap N/D
    snap_fmp_no_cap = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FMP, {"price": 100.0}),
        blk("profile", SOURCE_FMP, {"currency": "USD"}),
        blk("metrics", SOURCE_FMP, {"beta": 1.0, "52WeekHigh": 150.0, "52WeekLow": 80.0}),
        blk_nd("vix"),
    )
    card2 = build_basic_card("SYNT", None, snap_fmp_no_cap, None, "sin_estados")
    assert "Capitaliz" in card2.text and "N/D" in card2.text

    # industry_sic con ind_text no-str -> sin linea de industria (cae a perfil)
    card3 = build_basic_card(
        "SYNT", None,
        snap_finnhub(industry=None),
        (None, "SIC de la SEC"),
        "sin_estados",
    )
    assert "Industria:" not in card3.text

    # industry de perfil que queda vacia tras _clean_text + sanitize
    snap_ind_empty = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 100.0}),
        blk("profile", SOURCE_FINNHUB, {"currency": "USD", "industry": "\x00\x01\x02"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.0}),
        blk_nd("vix"),
    )
    card4 = build_basic_card("SYNT", None, snap_ind_empty, None, "sin_estados")
    assert "Industria:" not in card4.text

    # profile source ni FINNHUB ni FMP con currency USD -> cap N/D (rama else del elif FMP)
    snap_fred_prof = md.MarketSnapshot(
        "SYNT",
        blk("quote", SOURCE_FINNHUB, {"c": 100.0}),
        blk("profile", "fred", {"currency": "USD"}),
        blk("metrics", SOURCE_FINNHUB, {"beta": 1.0}),
        blk_nd("vix"),
    )
    card5 = build_basic_card("SYNT", None, snap_fred_prof, None, "sin_estados")
    assert "Capitaliz" in card5.text and "N/D" in card5.text


# ===========================================================================
# CS-SB-9: BASIC_RATIOS_ENABLED constante, nunca del entorno
# ===========================================================================


def test_sb_cs9_atributo_existe_y_es_false():
    """BASIC_RATIOS_ENABLED existe como atributo de modulo y es False."""
    assert hasattr(bc, "BASIC_RATIOS_ENABLED")
    assert bc.BASIC_RATIOS_ENABLED is False


def test_sb_cs9_env_var_no_activa_ratios():
    """os.environ['BASIC_RATIOS_ENABLED']='true' -> ratios siguen apagados."""
    old = os.environ.get("BASIC_RATIOS_ENABLED")
    try:
        os.environ["BASIC_RATIOS_ENABLED"] = "true"
        snapshot = md.MarketSnapshot(
            "SYNT",
            blk("quote", SOURCE_FINNHUB, {"c": 150.0}),
            blk("profile", SOURCE_FINNHUB, {"currency": "USD"}),
            blk("metrics", SOURCE_FINNHUB, {"beta": 1.1, "52WeekHigh": 200.0, "52WeekLow": 100.0,
                                             "peTTM": 25.0}),
            blk_nd("vix"),
        )
        card = build_basic_card("SYNT", None, snapshot, None, "sin_estados")
        assert "PER (TTM)" not in card.text
    finally:
        if old is None:
            os.environ.pop("BASIC_RATIOS_ENABLED", None)
        else:
            os.environ["BASIC_RATIOS_ENABLED"] = old
