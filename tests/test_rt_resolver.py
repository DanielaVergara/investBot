"""R3a de SDD_resolver_ticker_gratuito.md: la clase `SymbolResolver` (cadena D-RT-1,
`Resolution`, `kind_of` y cachés de instancia), sin handlers ni `bot.py`.

CA-RT-3, 4, 5, 6, 7, 8, 9, 17 (a nivel resolver) y CS-RT-6, 18, 23; ademas
partes de CA-RT-2/20 y CS-RT-1/8 que ya son verificables aqui. Sin red real
(`MockTransport` por host con contador), reloj inyectable y datos 100 % sinteticos.
Los escapes Unicode van como `\\uXXXX`.
"""

from __future__ import annotations

import logging
import re

import httpx
import pytest

from investbot import finnhub_client as fh
from investbot import fmp_client, query_handler, sec_edgar_client as sec
from investbot import symbol_resolver as sr
from investbot.finnhub_client import FinnhubReply
from investbot.symbol_resolver import (
    NOTE_FINNHUB_DOWN as DOWN,
    NOTE_FINNHUB_EMPTY as EMPTY,
    Candidate,
    Resolution,
    SymbolResolver,
)

from .rt_helpers import (
    COMPANIES_PATH,
    FH_HOST,
    FH_KEY,
    FUNDS_PATH,
    QUERY_MARKER,
    SEARCH_PATH,
    SEC_HOST,
    UA,
    Clock,
    Dispatcher,
    company_body,
    make_finnhub_client,
    make_sec_client,
    mf_body,
    padded_json,
    reset_sec_caches,
    search_body,
    search_item,
    seed_companies,
    seed_funds,
)

FMP_HOST = "financialmodelingprep.com"
FMP_KEY = "CANARY-RT-FMP-KEY-0123456789"
FMP_SEARCH = (FMP_HOST, "/stable/search-symbol")
SEARCH = (FH_HOST, SEARCH_PATH)
COMPANIES = (SEC_HOST, COMPANIES_PATH)
FUNDS = (SEC_HOST, FUNDS_PATH)
KIB = 1024
APPLE = "0000320193"
CIK_BRK = "0001067983"
ZZ_FMP = [{"symbol": "ZZSM", "name": "Sintetico FMP"}]


@pytest.fixture(autouse=True)
def _reset():
    reset_sec_caches()
    yield
    reset_sec_caches()


class World:
    """Resolver sobre un `Dispatcher` unico (host/ruta con contador). Cada proveedor
    tiene su propio `httpx.AsyncClient` (los gates de SEC y Finnhub son por cliente)."""

    def __init__(self, routes=None, *, sec=True, finnhub=True, key=FH_KEY, rate=10_000, **kw):
        self.disp = Dispatcher(
            {
                COMPANIES: company_body(AAPL=320193),
                FUNDS: mf_body(["SMH", "VOO"]),
                FMP_SEARCH: [],
                SEARCH: search_body([]),
                **(routes or {}),
            }
        )
        self.clock = Clock()
        self.fmp = httpx.AsyncClient(transport=httpx.MockTransport(self.disp))
        self.fh_client, _ = make_finnhub_client(self.disp, self.clock, rate_per_minute=rate)
        self.sec_client, _ = make_sec_client(self.disp, self.clock)
        self.kw = dict(
            fmp_http=self.fmp,
            fmp_api_key=FMP_KEY,
            finnhub_http=self.fh_client if finnhub else None,
            finnhub_api_key=key if finnhub else None,
            sec_http=self.sec_client if sec else None,
            sec_user_agent=UA if sec else None,
            now=self.clock.now,
            **kw,
        )
        self.resolver = SymbolResolver(**self.kw)

    def n(self, host=None, path=None) -> int:
        return self.disp.count(host, path)

    async def resolve(self, q):
        return await self.resolver.resolve(q)


def seed_both(companies=None, funds=("ZZZ",)):
    seed_companies(**(companies or {"AAPL": APPLE}))
    seed_funds(funds)


def syms(res: Resolution) -> list[str]:
    return [c.symbol for c in res.candidates]


def fresh(factory):
    """Ruta que produce una respuesta nueva en cada peticion."""
    return lambda request: factory(request)


def raiser(exc_cls):
    def route(request):
        raise exc_cls("sintetico", request=request)

    return route


# =============================== CA-RT-3 ==========================================


async def test_rt_ca3_ticker_en_company_tickers_es_empresa_y_no_toca_finnhub_ni_fmp():
    seed_both()
    w = World()
    for text in ("AAPL", "aapl", "Aapl"):
        res = await w.resolve(text)
        assert res == Resolution("resolved", (Candidate("AAPL", None, "company", "sec"),), "sec")
    assert w.n() == 0


async def test_rt_ca3_con_el_mapa_frio_solo_se_toca_la_sec_una_vez():
    w = World()
    res = await w.resolve("AAPL")
    assert (res.status, res.source, syms(res)) == ("resolved", "sec", ["AAPL"])
    assert {r.url.host for r in w.disp.requests} == {SEC_HOST}
    assert (w.n(SEC_HOST, COMPANIES_PATH), w.n(SEC_HOST, FUNDS_PATH)) == (1, 0)


# =============================== CA-RT-4 ==========================================


async def test_rt_ca4_smh_con_el_mapa_mf_cargado_es_fondo_sin_fmp():
    seed_both(funds=("SMH",))
    for finnhub in (False, True):
        w = World(finnhub=finnhub)
        res = await w.resolve("smh")
        assert res == Resolution("resolved", (Candidate("SMH", None, "fund", "sec"),), "sec")
        assert w.n() == 0


async def test_rt_ca4_el_mapa_mf_se_descarga_una_sola_vez():
    w = World()
    for text in ("smh", "voo", "SMH"):
        res = await w.resolve(text)
        assert (res.status, res.candidates[0].kind) == ("resolved", "fund")
    assert (w.n(SEC_HOST, FUNDS_PATH), w.n(SEC_HOST, COMPANIES_PATH)) == (1, 1)
    assert w.n(FMP_HOST) == 0
    before = w.n(SEC_HOST)
    await w.resolve("voo")
    assert w.n(SEC_HOST) == before  # 2.a consulta: 0 peticiones a www.sec.gov


async def test_rt_ca4_el_mapa_mf_no_se_descarga_si_el_ticker_es_de_empresa():
    w = World({FUNDS: mf_body(["AAPL", "SMH"])})
    assert syms(await w.resolve("AAPL")) == ["AAPL"]
    assert w.n(SEC_HOST, FUNDS_PATH) == 0


async def test_rt_ca4_ticker_en_ambos_mapas_es_empresa_no_fondo():
    seed_both({"AAPL": APPLE}, funds=("AAPL", "SMH"))
    res = await World().resolve("aapl")
    assert res.candidates == (Candidate("AAPL", None, "company", "sec"),)


# =============================== CA-RT-5 ==========================================


async def test_rt_ca5_nombre_con_7_resultados_da_5_botones_en_orden_de_finnhub_sin_fmp():
    seed_both()
    items = [search_item(f"SM{c}", f"Fondo Sintetico {c} " + "x" * 90, "ETP") for c in "ABCDEFG"]
    w = World({SEARCH: search_body(items)})
    res = await w.resolve("semiconductor")
    assert (res.status, res.source, res.notes) == ("choices", "finnhub", ())
    assert syms(res) == [f"SM{c}" for c in "ABCDE"]
    for cand in res.candidates:
        label, data = sr.build_button(cand.symbol, cand.name, cand.kind)
        assert len(label) <= 60 and label.endswith(" (ETF/fondo)")
        assert query_handler._TICKER_CALLBACK_RE.fullmatch(data[len("tk:") :])
        assert len(data.encode()) <= 64
    assert (w.n(FMP_HOST), w.n(SEC_HOST), w.n(*SEARCH)) == (0, 0, 1)
    params = dict(w.disp.requests[0].url.params)
    assert params == {"q": "semiconductor", "exchange": "US"}


# =============================== CA-RT-6 ==========================================


async def test_rt_ca6_la_exacta_gana_aunque_haya_varios_resultados():
    seed_both()
    items = [search_item(s, f"Sintetico {s}", "ETP" if s == "SMH" else "Common Stock")
             for s in ("SMHX", "SMH", "SMHB")]
    w = World({SEARCH: search_body(items)})
    res = await w.resolve("smh")
    assert res == Resolution(
        "resolved", (Candidate("SMH", "Sintetico SMH", "fund", "finnhub"),), "finnhub"
    )
    assert (w.n(FMP_HOST), w.n(SEC_HOST, FUNDS_PATH)) == (0, 0)


async def test_rt_ca6_resultado_unico_no_exacto_se_resuelve_y_dos_sin_exacta_son_botones():
    seed_both()
    w = World({SEARCH: search_body([search_item("SEMI", "Sintetica Semi", "Common Stock")])})
    assert syms(await w.resolve("semis sintetico")) == ["SEMI"]
    w = World({SEARCH: search_body([search_item("SEMI"), search_item("SEMX")])})
    res = await w.resolve("semis sintetico")
    assert (res.status, syms(res)) == ("choices", ["SEMI", "SEMX"])


async def test_rt_ca6_los_tipos_de_fondo_marcan_fund_y_cualquier_otro_es_unknown():
    seed_both()
    cases = [(t, "fund") for t in sorted(fh.FUND_TYPES) + ["ETP", "Mutual Fund", "CLOSED-END FUND"]]
    cases += [(t, "unknown") for t in ("Common Stock", None, "ADR", "REIT", "", "etp x", 5)]
    for type_, kind in cases:
        w = World({SEARCH: search_body([search_item("SMH", "Sintetico", type_)])})
        assert (await w.resolve("smh")).candidates[0].kind == kind, type_


# =============================== CA-RT-7 ==========================================

FAILURES = {
    "429": fresh(lambda r: httpx.Response(429, text=FH_KEY)),
    "402": fresh(lambda r: httpx.Response(402)),
    "403": fresh(lambda r: httpx.Response(403)),
    "401": fresh(lambda r: httpx.Response(401)),
    "500": fresh(lambda r: httpx.Response(500)),
    "timeout": raiser(httpx.ReadTimeout),
    "red": raiser(httpx.ConnectError),
    "json_roto": fresh(lambda r: httpx.Response(200, content=b"{no json")),
    "tope": fresh(lambda r: httpx.Response(200, content=padded_json(300 * KIB))),
    "result_ausente": fresh(lambda r: httpx.Response(200, json={"count": 0})),
    "result_no_lista": fresh(lambda r: httpx.Response(200, json={"count": 1, "result": "x"})),
}
REJECTED = ["429", "402", "403", "401"]


async def test_rt_ca7_finnhub_degradado_continua_en_fmp():
    seed_both()
    for name, route in FAILURES.items():
        w = World({SEARCH: route, FMP_SEARCH: ZZ_FMP})
        res = await w.resolve("semiconductor")
        assert res == Resolution("resolved", (Candidate("ZZSM", "Sintetico FMP", "unknown", "fmp"),),
                                 "fmp", None, (DOWN,)), name
        assert (w.n(*SEARCH), w.n(*FMP_SEARCH)) == (1, 1), name


async def test_rt_ca7_el_rechazo_abre_el_breaker_compartido_y_los_demas_bloques_degradan():
    seed_both()
    for name in REJECTED:
        w = World({SEARCH: FAILURES[name], FMP_SEARCH: ZZ_FMP})
        assert (await w.resolve("semiconductor")).notes == (DOWN,), name
        quote = await fh.get_quote(w.fh_client, FH_KEY, "AAPL")  # mismo gate que /search
        assert quote == FinnhubReply(None, fh.CODE_CIRCUIT_OPEN), name
        res = await w.resolve("otra consulta")  # breaker abierto: sin 2.a peticion a /search
        assert (res.source, res.notes) == ("fmp", (DOWN,)), name
        assert w.n(*SEARCH) == 1 and w.n(*FMP_SEARCH) == 2, name


async def test_rt_ca7_un_fallo_transitorio_no_abre_el_breaker():
    seed_both()
    w = World({SEARCH: FAILURES["500"], FMP_SEARCH: ZZ_FMP})
    await w.resolve("semiconductor")
    await w.resolve("otra consulta")
    assert w.n(*SEARCH) == 2


async def test_rt_ca7_sin_key_valida_degrada_sin_red_y_con_el_switch_apagado_no_hay_nota():
    seed_both()
    w = World({FMP_SEARCH: ZZ_FMP}, key="clave con espacios")
    res = await w.resolve("semiconductor")
    assert (res.source, res.notes, w.n(FH_HOST)) == ("fmp", (DOWN,), 0)
    for kw in ({"finnhub_search": False}, {"key": ""}, {"finnhub": False}):
        w = World({FMP_SEARCH: ZZ_FMP}, **kw)
        res = await w.resolve("semiconductor")
        assert (res.source, res.notes, w.n(FH_HOST)) == ("fmp", (), 0), kw


# =============================== CA-RT-8 ==========================================


async def test_rt_ca8_finnhub_ok_sin_resultados_y_fmp_vacio():
    seed_both()
    for text in ("zzzzqq", "zzzz qq nada"):  # ticker con miss local y nombre
        w = World()
        assert await w.resolve(text) == Resolution("none", (), None, None, (EMPTY,))
        assert (w.n(*SEARCH), w.n(*FMP_SEARCH)) == (1, 1)


async def test_rt_ca8_finnhub_caido_y_fmp_vacio_pide_el_texto_de_busqueda_ampliada():
    seed_both()
    w = World({SEARCH: FAILURES["429"]})
    assert await w.resolve("zzzz qq nada") == Resolution("none", (), None, None, (DOWN,))


async def test_rt_ca8_solo_fmp_y_nada_encontrado_no_lleva_notas():
    w = World(sec=False, finnhub=False)
    assert await w.resolve("zzzz qq nada") == Resolution("none", (), None, None, ())
    assert w.n(FH_HOST) == w.n(SEC_HOST) == 0


async def test_rt_ca8_fmp_error_sin_otros_resultados_conserva_el_mensaje_literal():
    seed_both()
    literal = "FMP respondió con un error (500). Intenta más tarde."
    w = World({FMP_SEARCH: fresh(lambda r: httpx.Response(500))})
    res = await w.resolve("zzzz qq nada")
    assert res == Resolution("error", (), None, literal, (EMPTY,))
    w = World({FMP_SEARCH: fresh(lambda r: httpx.Response(500)), SEARCH: FAILURES["500"]})
    res = await w.resolve("zzzz qq nada")
    assert (res.status, res.message, res.notes) == ("error", literal, (DOWN,))
    w = World({FMP_SEARCH: fresh(lambda r: httpx.Response(500))}, sec=False, finnhub=False)
    assert (await w.resolve("zzzz qq nada")).message == literal


async def test_rt_ca8_fmp_error_se_ignora_si_otro_paso_ya_resolvio():
    seed_both()
    w = World(
        {SEARCH: search_body([search_item("SMHX"), search_item("SMHY")]),
         FMP_SEARCH: fresh(lambda r: httpx.Response(500))}
    )
    assert (await w.resolve("semiconductor")).status == "choices"
    assert w.n(FMP_HOST) == 0


# =============================== CA-RT-9 ==========================================


async def test_rt_ca9_brk_b_resuelve_a_brk_guion_por_la_sec_sin_llamadas():
    seed_both({"BRK-B": CIK_BRK})
    w = World()
    for text in ("BRK.B", "brk-b", "brk.b", "BRK-B"):
        res = await w.resolve(text)
        assert res == Resolution("resolved", (Candidate("BRK-B", None, "company", "sec"),), "sec")
    assert w.n() == 0


async def test_rt_ca9_candidatos_de_finnhub_con_punto_se_canonicalizan_y_pasan_el_regex():
    seed_both()
    body = search_body([search_item("BRK.B", "Sintetica B"), search_item("BRK-B", "dup"),
                        search_item("BRK.A", "Sintetica A")])
    w = World({SEARCH: body})
    res = await w.resolve("berkshire sintetica")
    assert syms(res) == ["BRK-B", "BRK-A"] and res.status == "choices"
    for cand in res.candidates:
        _, data = sr.build_button(cand.symbol, cand.name, cand.kind)
        assert query_handler._TICKER_CALLBACK_RE.fullmatch(data[3:])
    w = World({SEARCH: search_body([search_item("BRK.B", "Sintetica B")])})
    assert syms(await w.resolve("berkshire sintetica")) == ["BRK-B"]


# =============================== CA-RT-17 (kind_of) ================================


async def test_rt_ca17_sin_red_si_los_mapas_ya_estan_cargados_y_unknown_si_nada_lo_sabe():
    seed_both({"AAPL": APPLE}, funds=("SMH",))
    w = World()
    assert await w.resolver.kind_of("AAPL") == "company"
    assert await w.resolver.kind_of("smh") == "fund"
    assert await w.resolver.kind_of("ZZZZ") == "unknown"
    assert w.n() == 0


async def test_rt_ca17_forma_invalida_o_sin_sec_es_unknown_sin_red():
    w = World(sec=False)
    for symbol in ("AAPL", "a/b", "x" * 11, "", None, 5, "SMH\n"):
        assert await w.resolver.kind_of(symbol) == "unknown"
    assert w.n() == 0
    assert await World().resolver.kind_of("a b") == "unknown"


async def test_rt_ca17_mapas_cargados_por_la_red_una_sola_vez():
    w = World()
    assert await w.resolver.kind_of("SMH") == "fund"
    assert await w.resolver.kind_of("AAPL") == "company"
    assert await w.resolver.kind_of("ZZZZ") == "unknown"
    assert w.n(SEC_HOST) == 2


async def test_rt_ca17_sec_caida_es_unknown_nunca_fondo():
    w = World({COMPANIES: httpx.Response(500), FUNDS: httpx.Response(500)})
    assert await w.resolver.kind_of("SMH") == "unknown"


async def test_rt_ca17_resolve_puebla_la_cache_con_fondos_de_finnhub():
    seed_both()
    items = [search_item("SMH", "Sintetico ETF", "ETF"), search_item("SMHX", "x", "Common Stock")]
    w = World({SEARCH: search_body(items)}, sec=False)
    assert (await w.resolve("semis")).status == "choices"
    assert await w.resolver.kind_of("SMH") == "fund"
    assert w.resolver._kinds["SMH"][1:] == ("fund", "Sintetico ETF")
    assert await w.resolver.kind_of("SMHX") == "unknown"  # unknown no se cachea
    assert "SMHX" not in w.resolver._kinds


async def test_rt_ca17_candidatos_de_fmp_no_se_cachean_y_una_cache_unknown_no_oculta_a_la_sec():
    seed_both({"AAPL": APPLE}, funds=("SMH",))
    w = World({FMP_SEARCH: [{"symbol": "SMH", "name": "X"}]}, finnhub=False, sec=False)
    assert (await w.resolve("nombre sintetico")).source == "fmp"
    assert not w.resolver._kinds
    w2 = World({FMP_SEARCH: [{"symbol": "SMH", "name": "X"}]})
    await w2.resolve("nombre sintetico")
    assert await w2.resolver.kind_of("SMH") == "fund"  # la SEC si lo sabe


async def test_rt_ca17_la_cache_expulsa_la_mas_antigua_al_pasar_de_256():
    syms256 = [f"FA{i:04d}" for i in range(257)]
    seed_both({s: APPLE for s in syms256})
    w = World()
    for s in syms256:
        assert (await w.resolve(s)).status == "resolved"
    assert len(w.resolver._kinds) == 256 and "FA0000" not in w.resolver._kinds
    seed_companies()  # la SEC ya no sabe nada: solo responde lo que esta en cache
    seed_funds(["ZZZ"])
    assert await w.resolver.kind_of("FA0000") == "unknown"  # expulsada
    assert await w.resolver.kind_of("FA0001") == "company"
    assert await w.resolver.kind_of("FA0256") == "company"


async def test_rt_ca17_ttl_de_24_horas_con_reloj_inyectable():
    seed_both()
    w = World()
    assert (await w.resolve("AAPL")).status == "resolved"
    seed_companies()  # la SEC ya no sabe nada
    seed_funds(["ZZZ"])
    w.clock.advance(24 * 3600 - 1)
    assert await w.resolver.kind_of("AAPL") == "company"
    w.clock.advance(1)
    assert await w.resolver.kind_of("AAPL") == "unknown"
    assert "AAPL" not in w.resolver._kinds


async def test_rt_ca17_el_nombre_se_acota_a_100_y_la_clave_es_el_simbolo_canonico():
    w = World(sec=False)
    w.resolver._remember(Candidate("BRK-B", "n" * 300, "fund", "finnhub"))
    w.resolver._remember(Candidate("BRK-B", None, "fund", "finnhub"))  # refresca sin duplicar
    w.resolver._remember(Candidate("BRK-A", "n" * 300, "company", "sec"))
    assert w.resolver._kinds["BRK-A"][2] == "n" * 100
    assert await w.resolver.kind_of("brk.b") == "fund"


# =============================== CS-RT-6 (datos hostiles) =========================

HOSTILE_NAME = "\u202eevil\n*_`[\x00\u200b " + "n" * 300


def _assert_candidates_safe(res: Resolution) -> None:
    assert len(res.candidates) <= 5
    for cand in res.candidates:
        assert isinstance(cand.symbol, str) and sr.CALLBACK_SYMBOL_RE.fullmatch(cand.symbol)
        assert cand.name is None or (
            len(cand.name) <= 100 and not any(ord(ch) < 32 or ch in "\u202e\u200b" for ch in cand.name)
        )
        label, data = sr.build_button(cand.symbol, cand.name, cand.kind)
        assert len(label) <= 60 and "None" not in label and len(data.encode()) <= 64


async def test_rt_cs6_simbolos_y_nombres_hostiles_de_finnhub_nunca_llegan_a_los_botones():
    seed_both()
    bad = ["aapl", "AA PL", "A" * 11, "BTC/USD", "EURUSD=X", "\u017fmh", "SM\u200bH", None, 5,
           "SMH\n", "<b>", "", "AB.CDE"]
    items = [search_item(s, HOSTILE_NAME) for s in bad]
    items += [search_item("GOOD", HOSTILE_NAME, "ETF"), search_item("GOOE", None, 5),
              search_item("GOOF", "x" * 500, "ETP")]
    w = World({SEARCH: search_body(items)})
    res = await w.resolve("nombre hostil")
    assert (res.status, syms(res)) == ("choices", ["GOOD", "GOOE", "GOOF"])
    _assert_candidates_safe(res)


async def test_rt_cs6_simbolos_y_nombres_hostiles_de_fmp_se_descartan_o_se_sanean(monkeypatch):
    async def fake(client, key, q):
        return [
            {"symbol": "BTC/USD", "name": "x"}, {"symbol": "EURUSD=X", "name": "x"},
            {"symbol": 5, "name": "x"}, {"symbol": None}, {"symbol": "A" * 40, "name": "x"},
            {"symbol": "tk:../x", "name": "x"}, "AAPL", None, {"name": "sin simbolo"},
            {"symbol": "OKA", "name": HOSTILE_NAME}, {"symbol": "OKB", "name": None},
            {"symbol": "OKC"},
        ]

    monkeypatch.setattr(fmp_client, "search_company", fake)
    res = await World(sec=False, finnhub=False).resolve("nombre hostil")
    assert (res.status, syms(res)) == ("choices", ["OKA", "OKB", "OKC"])
    _assert_candidates_safe(res)


# =============================== CS-RT-18 (cache de busqueda) ======================


def _named_search(w, i):
    return w.resolve(f"fondo sintetico {i}")


async def test_rt_cs18_la_entrada_129_expulsa_la_mas_antigua():
    seed_both()
    w = World({SEARCH: search_body([search_item("SMHX"), search_item("SMHY")])})
    for i in range(129):
        await _named_search(w, i)
    assert w.n(*SEARCH) == 129 and len(w.resolver._search_cache) == 128
    await _named_search(w, 128)  # la mas reciente sigue en cache
    assert w.n(*SEARCH) == 129
    await _named_search(w, 0)  # la mas antigua fue expulsada
    assert w.n(*SEARCH) == 130


async def test_rt_cs18_dos_chats_con_la_misma_consulta_son_una_sola_peticion():
    seed_both()
    w = World({SEARCH: search_body([search_item("SMHX"), search_item("SMHY")])})
    first = await w.resolve("Semiconductor Sintetico")
    for text in ("semiconductor sintetico", "SEMICONDUCTOR SINTETICO", "Semiconductor Sintetico"):
        assert await w.resolve(text) == first
    assert w.n(*SEARCH) == 1


async def test_rt_cs18_degradacion_seguida_de_exito_no_queda_cacheada():
    seed_both()
    calls = []

    def route(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(500)
        return httpx.Response(200, json=search_body([search_item("SMHX"), search_item("SMHY")]))

    w = World({SEARCH: route, FMP_SEARCH: ZZ_FMP})
    assert (await w.resolve("semiconductor")).notes == (DOWN,)
    assert not w.resolver._search_cache
    res = await w.resolve("semiconductor")
    assert (res.source, syms(res)) == ("finnhub", ["SMHX", "SMHY"])
    assert len(calls) == 2 and len(w.resolver._search_cache) == 1


async def test_rt_cs18_ttl_600_s_con_candidatos_y_120_s_vacio_valido():
    seed_both()
    for body, ttl in ((search_body([search_item("SMHX"), search_item("SMHY")]), 600),
                      (search_body([]), 120)):
        w = World({SEARCH: body})
        await w.resolve("semiconductor")
        w.clock.advance(ttl - 1)
        await w.resolve("semiconductor")
        assert w.n(*SEARCH) == 1, ttl
        w.clock.advance(1)
        await w.resolve("semiconductor")
        assert w.n(*SEARCH) == 2, ttl


async def test_rt_cs18_solo_se_cachea_el_paso_finnhub_fmp_se_consulta_cada_vez():
    seed_both()
    w = World()
    for _ in range(3):
        assert (await w.resolve("zzzz qq nada")).notes == (EMPTY,)
    assert (w.n(*SEARCH), w.n(*FMP_SEARCH)) == (1, 3)


async def test_rt_cs18_dos_resolvers_no_comparten_cache():
    seed_both()
    body = search_body([search_item("SMH", "Sintetico ETF", "ETF"), search_item("SMHX")])
    w = World({SEARCH: body}, sec=False)
    other = SymbolResolver(**w.kw)
    await w.resolver.resolve("semis sintetico")
    await w.resolver.resolve("semis sintetico")
    assert w.n(*SEARCH) == 1
    await other.resolve("semis sintetico")
    assert w.n(*SEARCH) == 2
    assert w.resolver._search_cache is not other._search_cache
    fresh_one = SymbolResolver(**w.kw)
    assert await w.resolver.kind_of("SMH") == "fund"
    assert await fresh_one.kind_of("SMH") == "unknown"


# =============================== CS-RT-23 (cota por mensaje) =======================


@pytest.mark.parametrize(
    "routes,sec_expected,fmp_expected",
    [
        ({SEARCH: search_body([search_item("SMHX"), search_item("SMHY")])}, 0, 0),
        ({SEARCH: search_body([])}, 0, 1),
        ({SEARCH: FAILURES["500"]}, 0, 1),
        ({SEARCH: FAILURES["429"], FMP_SEARCH: ZZ_FMP}, 0, 1),
    ],
    ids=["finnhub-con-resultados", "finnhub-vacio", "finnhub-caido", "finnhub-rechazado"],
)
async def test_rt_cs23_una_consulta_de_nombre_cumple_la_cota(routes, sec_expected, fmp_expected):
    w = World(routes)  # mapas SEC frios: un nombre no debe tocarlos
    await w.resolve("semiconductor sintetico")
    assert w.n(SEC_HOST) == sec_expected
    assert w.n(*SEARCH) <= 1 and w.n(*FMP_SEARCH) == fmp_expected <= 1


async def test_rt_cs23_ticker_con_miss_y_mapas_frios_hace_a_lo_sumo_2_peticiones_a_la_sec():
    w = World()
    await w.resolve("zzzzqq")
    assert w.n(SEC_HOST) == 2 and w.n(*SEARCH) <= 1 and w.n(*FMP_SEARCH) <= 1
    await w.resolve("zzzzqr")  # mapas ya cargados: 0 a www.sec.gov
    assert w.n(SEC_HOST) == 2
    assert w.n(*SEARCH) == 2 and w.n(*FMP_SEARCH) == 2


async def test_rt_cs23_ticker_de_empresa_con_mapa_frio_hace_una_sola_peticion_a_la_sec():
    w = World()
    await w.resolve("AAPL")
    assert w.n(SEC_HOST) == 1 and w.n(*SEARCH) == 0 and w.n(*FMP_SEARCH) == 0


# =============================== piezas verificables a este nivel ==================


async def test_rt_cs1_consulta_invalida_va_solo_a_fmp_con_el_texto_original():
    for text in ("a&token=x", "a_b", "<b>", "x" * 61, "../../x", "AAPL\x00", "(a b)"):
        w = World()
        res = await w.resolve(text)
        assert res.status == "none" and res.notes == (), text
        assert (w.n(SEC_HOST), w.n(FH_HOST), w.n(*FMP_SEARCH)) == (0, 0, 1), text
        assert w.disp.requests[0].url.params["query"] == text


async def test_rt_ca2_fmp_se_llama_por_atributo_de_modulo_con_3_posicionales_y_el_texto_original(
    monkeypatch,
):
    seen = []

    async def fake_search(client, key, q):  # firma de HEAD: sin kwargs
        seen.append((client, key, q))
        return []

    monkeypatch.setattr(query_handler.fmp_client, "search_company", fake_search)
    seed_both()
    w = World()
    for text in ("\uff33\uff4d\uff48 \uff41", "a_b", "Macy\u2019s sintetico", "zzzzqq"):
        await w.resolve(text)
    assert [s[2] for s in seen] == ["\uff33\uff4d\uff48 \uff41", "a_b", "Macy\u2019s sintetico", "zzzzqq"]
    assert all(s[0] is w.fmp and s[1] == FMP_KEY for s in seen)


async def test_rt_ca2_la_seleccion_de_fmp_es_la_de_head_sin_equivalencia_punto_guion(monkeypatch):
    matches = [{"symbol": "BRK-B", "name": "B"}, {"symbol": "BRK-A", "name": "A"}]

    async def fake(client, key, q):
        return matches if q != "berkshire" else [{"symbol": "BRK.B", "name": "B"}]

    monkeypatch.setattr(fmp_client, "search_company", fake)
    w = World(sec=False, finnhub=False)
    res = await w.resolve("BRK.B")  # sin exacta (BRK.B != BRK-B): botones, sin canonicalizar
    assert (res.status, syms(res)) == ("choices", ["BRK-B", "BRK-A"])
    assert syms(await w.resolve("brk-b")) == ["BRK-B"]  # exacta en mayusculas
    res = await w.resolve("berkshire")
    assert (res.status, syms(res)) == ("resolved", ["BRK.B"])  # el simbolo de FMP no se canonicaliza


async def test_rt_ca2_sin_sec_ni_finnhub_el_comportamiento_es_el_de_head():
    w = World({FMP_SEARCH: ZZ_FMP}, sec=False, finnhub=False)
    res = await w.resolve("AAPL")
    assert res == Resolution("resolved", (Candidate("ZZSM", "Sintetico FMP", "unknown", "fmp"),), "fmp")
    assert (w.n(SEC_HOST), w.n(FH_HOST), w.n(*FMP_SEARCH)) == (0, 0, 1)


async def test_rt_cs8_el_resolver_registra_una_linea_info_sin_texto_de_la_consulta(caplog):
    seed_both({"AAPL": APPLE}, funds=("SMH",))
    caplog.set_level(logging.DEBUG)
    cases = [
        ("AAPL", {}, "resolver shape=TICKER source=sec status=resolved n=1"),
        (f"{QUERY_MARKER} etf", {SEARCH: search_body([search_item("SMHX"), search_item("SMHY")])},
         "resolver shape=NAME source=finnhub status=choices n=2"),
        (f"{QUERY_MARKER} etf", {}, "resolver shape=NAME source=none status=none n=0"),
        (f"{QUERY_MARKER}_", {FMP_SEARCH: ZZ_FMP}, "resolver shape=INVALID source=fmp status=resolved n=1"),
        (f"{QUERY_MARKER} etf", {FMP_SEARCH: fresh(lambda r: httpx.Response(500))},
         "resolver shape=NAME source=none status=error n=0"),
    ]
    for text, routes, expected in cases:
        caplog.clear()
        await World(routes).resolve(text)
        own = [r for r in caplog.records if r.name == "investbot.symbol_resolver"]
        assert [r.getMessage() for r in own] == [expected] and own[0].levelno == logging.INFO
        for rec in caplog.records:
            if rec.name.startswith("investbot"):
                text_ = rec.getMessage()
                assert QUERY_MARKER not in text_ and FH_KEY not in text_ and FMP_KEY not in text_


async def test_rt_ca20_repr_del_resolver_no_muestra_claves_ni_user_agent():
    w = World()
    text = repr(w.resolver)
    assert FH_KEY not in text and FMP_KEY not in text and UA not in text
    assert text == "SymbolResolver(sec=True, finnhub_search=True)"
    assert repr(World(sec=False, finnhub=False).resolver) == "SymbolResolver(sec=False, finnhub_search=False)"
