"""R1 de SDD_resolver_ticker_gratuito.md: `classify_query`, `canon_symbol`,
`build_button` y seleccion pura (`symbol_resolver.py`, sin red).

CA-RT-1 (>= 60 casos de clasificacion), CS-RT-1, CS-RT-13 y CS-RT-16 (unitario).
Todo sintetico; los textos hostiles se generan en codigo.
"""

from __future__ import annotations

import pytest

from investbot import query_handler, sec_edgar_client as sec, symbol_resolver as sr
from investbot.symbol_resolver import Candidate, QueryShape as S, classify_query

from .rt_helpers import Dispatcher, SEC_HOST, UA, make_sec_client, reset_sec_caches

T, N, I = S.TICKER, S.NAME, S.INVALID


@pytest.fixture(autouse=True)
def _reset():
    reset_sec_caches()
    yield
    reset_sec_caches()


def _classify(raw: str):
    """Como en produccion: la entrada pasa primero por `normalize_query`."""
    normalized = query_handler.normalize_query(raw)
    assert normalized is not None, raw
    return classify_query(normalized)


# (entrada, forma, simbolo canonico (TICKER), q esperado)
_CASOS = [
    # --- TICKER (decidido sobre el texto antes de NFKC) ---
    ("smh", T, "SMH", "smh"),
    ("SMH", T, "SMH", "SMH"),
    ("  smh  ", T, "SMH", "smh"),
    ("brk.b", T, "BRK-B", "brk.b"),
    ("BRK.B", T, "BRK-B", "BRK.B"),
    ("BRK-B", T, "BRK-B", "BRK-B"),
    ("brk-b", T, "BRK-B", "brk-b"),
    ("BF.B", T, "BF-B", "BF.B"),
    ("apple", T, "APPLE", "apple"),
    ("x", T, "X", "x"),
    ("a1", T, "A1", "a1"),
    ("12345", T, "12345", "12345"),
    ("ABCDEF", T, "ABCDEF", "ABCDEF"),
    ("ABCDEF-AB", T, "ABCDEF-AB", "ABCDEF-AB"),
    ("MELI", T, "MELI", "MELI"),
    ("AAPL\n", T, "AAPL", "AAPL"),  # normalize_query ya recorta el salto de linea
    # --- NAME ---
    ("ABCDEFG", N, None, "ABCDEFG"),  # 7 caracteres: ya no es ticker
    ("AAPLXYZ9", N, None, "AAPLXYZ9"),  # M-RT-1: con `match` seria TICKER
    ("semiconductor", N, None, "semiconductor"),
    ("semiconductor etf", N, None, "semiconductor etf"),
    ("Nestlé", N, None, "Nestlé"),
    ("US5949181045", N, None, "US5949181045"),  # ISIN
    ("037833100X", N, None, "037833100X"),  # CUSIP-like de 10
    ("AT&T", N, None, "AT&T"),
    ("a b", N, None, "a b"),
    ("apple inc", N, None, "apple inc"),
    ("Procter & Gamble", N, None, "Procter & Gamble"),
    ("Johnson & Johnson", N, None, "Johnson & Johnson"),
    ("3M Company", N, None, "3M Company"),
    ("L'Oréal", N, None, "L'Oréal"),
    ("Berkshire Hathaway Inc.", N, None, "Berkshire Hathaway Inc."),
    ("A.B.C", N, None, "A.B.C"),
    ("brk.b.c", N, None, "brk.b.c"),
    ("日本電産", N, None, "日本電産"),
    ("Ñandú", N, None, "Ñandú"),
    ("Macy’s", N, None, "Macy's"),  # Q-M1: comilla tipografica
    ("Macy‘s", N, None, "Macy's"),
    ("Coca–Cola", N, None, "Coca-Cola"),  # Q-M1: guion largo
    ("Coca‐Cola", N, None, "Coca-Cola"),
    ("Coca―Cola", N, None, "Coca-Cola"),
    ("ſmh", N, None, "smh"),  # no ASCII: nunca ticker, q = NFKC
    ("ıbm", N, None, "ıbm"),
    ("ＳＭＨ", N, None, "SMH"),
    ("ｓｍｈ", N, None, "smh"),
    ("㎏", N, None, "kg"),  # Q-B1
    ("ﬁ", N, None, "fi"),  # ligadura
    ("éclair", N, None, "éclair"),  # NFKC compone
    ("a" * 60, N, None, "a" * 60),  # limite superior
    ("㎏" * 30, N, None, "kg" * 30),  # 60 tras NFKC
    ("a  b   c", N, None, "a b c"),
    # --- INVALID ---
    ("a&token=x", I, None, None),
    ("AAPL\x00", I, None, None),
    ("AA\u200bPL", I, None, None),  # Cf
    ("a_b", I, None, None),
    ("<b>", I, None, None),
    ("../../x", I, None, None),
    ("a%0d%0a", I, None, None),
    ("a/b", I, None, None),
    ("a\\b", I, None, None),
    ("a?b", I, None, None),
    ("a#b", I, None, None),
    ("a;b", I, None, None),
    ('a"b', I, None, None),
    ("a[b", I, None, None),
    ("a]b", I, None, None),
    ("a*b", I, None, None),
    ("a`b", I, None, None),
    ("a=b", I, None, None),
    ("a>b", I, None, None),
    ("Alphabet (Class A)", I, None, None),  # BL-5: parentesis fuera de Iter-1
    ("SMH!", I, None, None),  # M-RT-1: con `match` seria TICKER
    ("$AAPL", I, None, None),
    ("a@b", I, None, None),
    ("a|b", I, None, None),
    ("a:b", I, None, None),
    ("a\x07b", I, None, None),
    ("a\u202eb", I, None, None),  # bidi
    ("a\u2028b", N, None, "a b"),  # normalize_query ya lo colapsa (\\s Unicode)
    ("́́", I, None, None),  # M* suelto
    ("😀 smile", I, None, None),
    ("--", I, None, None),  # sin L/N
    ("..", I, None, None),
    ("'''", I, None, None),
    ("&&", I, None, None),
    (",,", I, None, None),
    ("a" * 61, I, None, None),  # limite + 1
    ("㎏" * 31, I, None, None),  # 62 tras NFKC (Q-B1)
    ("ａ＿ｂ", I, None, None),  # NFKC -> "a_b"
]


def test_rt_ca1_hay_al_menos_60_casos_de_clasificacion():
    assert len(_CASOS) >= 60
    assert {c[1] for c in _CASOS} == {T, N, I}


def test_rt_ca1_classify_query_tabla():
    fallos = []
    for raw, shape, symbol, q in _CASOS:
        result = _classify(raw)
        if (result.shape, result.symbol, result.q) != (shape, symbol, q):
            fallos.append((raw, (result.shape, result.symbol, result.q), (shape, symbol, q)))
    assert not fallos, fallos


def test_rt_ca1_classify_query_directo_con_salto_de_linea_es_invalid():
    # Q-B2: sin normalize_query previo, el control restante es INVALID.
    for raw in ("AAPL\n", "AAPL\t", "a\nb", "", "a\u2028b", "a\u2029b"):
        assert classify_query(raw).shape is I, repr(raw)
    assert classify_query(" ").shape is I


def test_rt_ca1_la_forma_ticker_se_decide_antes_de_nfkc_y_no_consulta_como_ticker():
    # Q-M2: `ſmh`/`ＳＭＨ`/`ıbm` son NAME (symbol=None => nunca se buscan como ticker)
    for raw in ("ſmh", "ＳＭＨ", "ıbm"):
        result = _classify(raw)
        assert result.shape is N and result.symbol is None
    # el texto original ASCII de misma letra si es ticker
    assert _classify("smh").symbol == "SMH"


def test_rt_ca1_ticker_usa_la_regla_de_sec_edgar_client():
    for raw in ("smh", "brk.b", "BRK-B", "ABCDEFG", "a_b", "x" * 6):
        esperado = sec._normalize_ticker(raw)
        assert (classify_query(raw).symbol == esperado) or esperado is None
        assert (classify_query(raw).shape is T) == (esperado is not None)


def test_rt_ca1_la_entrada_sin_normalizar_de_mas_de_100_la_rechaza_normalize_query():
    assert query_handler.normalize_query("x" * 101) is None
    assert classify_query("x" * 101).shape is I


def test_rt_ca1_canon_symbol_tabla():
    for raw, esperado in [
        ("SMH", "SMH"), ("smh", "SMH"), ("BRK.B", "BRK-B"), ("brk-b", "BRK-B"),
        ("A.B", "A-B"), ("0123456789", "0123456789"),
    ]:
        assert sr.canon_symbol(raw) == esperado
    for raw in ("", "x" * 11, "BTC/USD", "EURUSD=X", "ſmh", "AAPL\n", "a b", None, 5, b"AAPL", ["A"]):
        assert sr.canon_symbol(raw) is None, repr(raw)


def test_rt_ca1_el_regex_de_callback_replica_al_de_query_handler():
    assert sr.CALLBACK_SYMBOL_RE.pattern == query_handler._TICKER_CALLBACK_RE.pattern
    assert sr.CALLBACK_SYMBOL_RE.flags == query_handler._TICKER_CALLBACK_RE.flags


def test_rt_ca1_constantes_congeladas():
    assert sr.MAX_SEARCH_QUERY_CHARS == 60
    assert sr.MAX_BUTTONS == 5
    assert sr.MAX_BUTTON_LABEL_CHARS == 60
    assert sr.FUND_LABEL_SUFFIX == " (ETF/fondo)"
    assert query_handler.MAX_INPUT_LENGTH == 100


# --------------------------------- CS-RT-1 --------------------------------------

_PROHIBIDOS = ["%", "/", "\\", "?", "#", "=", ";", "<", ">", '"', "[", "]", "*", "_", "`", "\x00", "\u200b"]


async def test_rt_cs1_caracteres_prohibidos_son_invalid_y_no_generan_peticiones():
    disp = Dispatcher()
    client, _ = make_sec_client(disp)
    for ch in _PROHIBIDOS:
        for raw in (f"ab{ch}cd", f"smh{ch}", f"{ch}smh"):
            result = classify_query(raw)
            assert result.shape is I and result.q is None and result.symbol is None, repr(raw)
            # nada de forma ticker: la SEC tampoco recibe una consulta con esa forma
            lookup = await sec.lookup_ticker(client, UA, raw)
            assert (lookup.cik, lookup.is_fund, lookup.funds_known) == (None, False, False)
    assert disp.requests == []


def test_rt_cs1_mas_de_60_caracteres_tras_nfkc_es_invalid():
    assert classify_query("a" * 61).shape is I
    assert classify_query("㎏" * 31).shape is I
    assert classify_query("a" * 60).shape is N


# --------------------------------- CS-RT-13 -------------------------------------


def test_rt_cs13_at_t_es_name_y_viaja_como_q_unico():
    result = _classify("AT&T")
    assert (result.shape, result.q) == (N, "AT&T")


def test_rt_cs13_q_es_el_nfkc_nunca_el_texto_original():
    # M-RT-16: enviar el original en `q` romperia estas igualdades
    for raw, q in (("ſmh", "smh"), ("ＳＭＨ", "SMH"), ("㎏", "kg"), ("Macy’s", "Macy's"), ("a  b", "a b")):
        result = _classify(raw)
        assert result.q == q and result.q != raw


def test_rt_cs13_ticker_con_miss_local_viaja_como_normalized():
    result = _classify("  smh ")
    assert (result.shape, result.q) == (T, "smh")  # sin guion canonico, sin mayusculas forzadas
    assert _classify("brk.b").q == "brk.b"


def test_rt_cs13_hostiles_son_invalid_sin_q():
    for raw in ("a&token=x", "AAPL\x00", "AA\u200bPL", "--", "..", "a=b", "a;b", "a%b"):
        result = _classify(raw)
        assert result.shape is I and result.q is None, repr(raw)


def test_rt_cs13_cf_y_marcas_sueltas_son_invalid():
    assert classify_query("ab\u200dcd").shape is I  # ZWJ (Cf)
    assert classify_query("ab\ufeffcd").shape is I  # BOM (Cf)
    assert classify_query("́ab").shape is I  # M* sin base


def test_rt_cs13_orden_de_la_clasificacion_largo_se_mide_tras_nfkc_y_colapso():
    # 30 espacios internos colapsan a 1: el largo util es 3
    assert _classify("a" + " " * 30 + "b").q == "a b"
    # NFKC expande: '㎏' -> 'kg' duplica el largo
    assert classify_query("㎏" * 30).shape is N
    assert classify_query("㎏" * 31).shape is I


# --------------------------------- CS-RT-16 (unitario) --------------------------


def _label_ok(label: str) -> bool:
    return (
        0 < len(label) <= sr.MAX_BUTTON_LABEL_CHARS
        and "None" not in label
        and not any(ch in label for ch in "\r\n\t\x00")
    )


def test_rt_cs16_build_button_forma_basica():
    assert sr.build_button("AAPL", "Sintetica Inc", "company") == ("AAPL — Sintetica Inc", "tk:AAPL")
    assert sr.build_button("SMH", "Fondo Sintetico", "fund") == (
        "SMH — Fondo Sintetico (ETF/fondo)",
        "tk:SMH",
    )
    assert sr.build_button("SMH", None, "fund") == ("SMH (ETF/fondo)", "tk:SMH")
    assert sr.build_button("SMH", None, "unknown") == ("SMH", "tk:SMH")


_NOMBRES_HOSTILES = ["\u202eevil\n*_`[", "x" * 500, None, "", "   ", "\n\t", 123, ["a"], "a\x00b", "\u200b"]


def test_rt_cs16_build_button_nombres_hostiles():
    for name in _NOMBRES_HOSTILES:
        for kind in ("company", "fund", "unknown"):
            label, data = sr.build_button("AAPL", name, kind)
            assert _label_ok(label), repr(label)
            assert label.startswith("AAPL")
            assert label.endswith(sr.FUND_LABEL_SUFFIX) == (kind == "fund")
            assert data == "tk:AAPL"
            assert len(data.encode()) <= 64


def test_rt_cs16_build_button_tope_de_60_con_sufijo_y_simbolo_largo():
    for symbol in ("A", "ABCDEFGHIJ"):
        label, _ = sr.build_button(symbol, "n" * 300, "fund")
        assert len(label) == sr.MAX_BUTTON_LABEL_CHARS  # M-RT-21: sin tope seria 100+
        assert label.endswith(sr.FUND_LABEL_SUFFIX)
    label, _ = sr.build_button("ABCDEFGHIJ", "n" * 300, "company")
    assert len(label) <= sr.MAX_BUTTON_LABEL_CHARS


def test_rt_cs16_build_button_descarta_simbolos_invalidos():
    for symbol in ["BTC/USD", "EURUSD=X", "", "x" * 40, "A" * 11, "AAPL\n", "a b", "ſmh", None, 5, b"AAPL", ["A"], "tk:A"]:
        assert sr.build_button(symbol, "Nombre", "company") is None, repr(symbol)


def test_rt_cs16_callback_data_siempre_pasa_el_regex_y_cabe_en_64_bytes():
    for symbol in ("A", "BRK-B", "BRK.B", "0123456789", "a.b-c"):
        _, data = sr.build_button(symbol, "n", "company")
        assert data.startswith("tk:") and len(data.encode()) <= 64
        assert query_handler._parse_ticker_from_callback(data[3:]) == symbol


def test_rt_cs16_fmp_nombres_y_simbolos_hostiles_via_select_fmp():
    matches = [
        {"symbol": "AAA", "name": "\u202eevil\n*_`["},
        {"symbol": "BBB", "name": "x" * 500},
        {"symbol": "CCC", "name": None},
        {"symbol": "CCD"},
        {"symbol": "BTC/USD", "name": "x"},
        {"symbol": "EURUSD=X", "name": "x"},
        {"symbol": 5, "name": "x"},
        {"symbol": None},
        {"symbol": "A" * 40, "name": "x"},
        {"symbol": ["A"]},
        "no-dict",
        None,
        42,
    ]
    selection = sr.select_fmp(matches, "zzz")
    assert selection.status == "choices"
    assert [c.symbol for c in selection.candidates] == ["AAA", "BBB", "CCC", "CCD"]
    for c in selection.candidates:
        label, data = sr.build_button(c.symbol, c.name, c.kind)
        assert _label_ok(label) and data == f"tk:{c.symbol}"
    assert selection.candidates[2].name is None and selection.candidates[3].name is None
    assert selection.candidates[1].name == "x" * 100
    assert all(ch not in selection.candidates[0].name for ch in "\n\u202e")


# --------------------------------- seleccion pura -------------------------------


def _c(symbol, name=None, kind="unknown", source="finnhub"):
    return Candidate(symbol, name, kind, source)


def test_rt_ca1_select_fmp_regla_de_head():
    exacta = sr.select_fmp([{"symbol": "SMHX"}, {"symbol": "smh", "name": "n"}, {"symbol": "SMHB"}], "SMH")
    assert exacta.status == "resolved" and exacta.candidates[0].symbol == "smh"  # sin canonicalizar
    assert exacta.candidates[0].source == "fmp" and exacta.candidates[0].kind == "unknown"
    unica = sr.select_fmp([{"symbol": "OTRO"}], "smh")
    assert unica.status == "resolved" and unica.candidates[0].symbol == "OTRO"
    assert sr.select_fmp([], "smh") == sr.Selection("none", ())
    assert sr.select_fmp([{"symbol": "BTC/USD"}], "smh").status == "none"
    muchas = sr.select_fmp([{"symbol": f"S{i}"} for i in range(8)], "x")
    assert muchas.status == "choices" and len(muchas.candidates) == 5
    assert [c.symbol for c in muchas.candidates] == [f"S{i}" for i in range(5)]
    # sin equivalencia `.` <-> `-`: BRK-B no es exacta para "BRK.B" en FMP
    sin_equiv = sr.select_fmp([{"symbol": "BRK-B"}, {"symbol": "BRK-A"}], "BRK.B")
    assert sin_equiv.status == "choices"


def test_rt_ca1_select_search_exacta_gana_unica_varias_ninguna():
    cands = [_c("SMHX"), _c("SMH", "Fondo", "fund"), _c("SMHB")]
    exacta = sr.select_search(cands, "smh")
    assert exacta.status == "resolved" and exacta.candidates[0].symbol == "SMH"
    assert exacta.candidates[0].kind == "fund"
    assert sr.select_search([_c("ZZZ")], "smh").candidates[0].symbol == "ZZZ"  # M-10 en backlog
    varias = sr.select_search([_c(f"S{i}") for i in range(7)], "semiconductor")
    assert varias.status == "choices"
    assert [c.symbol for c in varias.candidates] == [f"S{i}" for i in range(5)]
    assert sr.select_search([], "x") == sr.Selection("none", ())


def test_rt_ca1_select_search_canonicaliza_dedupe_y_descarta_invalidos():
    cands = [_c("BRK.B", "A"), _c("BRK-B", "B"), _c("brk-a"), _c("BTC/USD"), _c("x" * 40), _c("")]
    out = sr.select_search(cands, "brk.b")
    assert out.status == "resolved"
    assert out.candidates == (Candidate("BRK-B", "A", "unknown", "finnhub"),)
    # dedupe conserva el orden de Finnhub
    out2 = sr.select_search([_c("B.X"), _c("A"), _c("B-X"), _c("C")], "nombre largo")
    assert [c.symbol for c in out2.candidates] == ["B-X", "A", "C"]
    # nombre largo: no hay simbolo exacto posible
    assert sr.select_search([_c("A"), _c("B")], "semiconductor etf").status == "choices"


def test_rt_ca1_select_sec_empresa_fondo_ambos_ninguno():
    L = sec.TickerLookup
    assert sr.select_sec("smh", L(None, True, True)) == Candidate("SMH", None, "fund", "sec")
    assert sr.select_sec("brk.b", L("0000000001", False, True)) == Candidate("BRK-B", None, "company", "sec")
    assert sr.select_sec("X", L("0000000001", True, True)).kind == "company"  # ambos: empresa
    assert sr.select_sec("X", L(None, False, True)) is None
    assert sr.select_sec("X", L(None, False, False)) is None
    assert sr.select_sec("BTC/USD", L(None, True, True)) is None
