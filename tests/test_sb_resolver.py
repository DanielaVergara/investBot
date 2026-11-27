"""S1 de SDD_sin_parte_gratuita_iter2.md: D-SB-2 (CA-SB-4). `_remember` no sobrescribe un `kind`
vigente de origen SEC con otro origen; el origen vive aparte en `_kind_origin` (`_kinds` sigue
siendo la tupla de 3 elementos) y se mantiene sincronizado con TTL y LRU. Sin red real."""

from __future__ import annotations

from investbot import symbol_resolver as sr
from investbot.symbol_resolver import Candidate

from .rt_helpers import search_body, search_item
from .test_rt_resolver import APPLE, SEARCH as FH_SEARCH, World, seed_both
from .test_rt_resolver import _reset  # noqa: F401  (autouse: limpia caches SEC)

DIA = 24 * 3600.0


def resolver():
    w = World(sec=False)
    return w.resolver, w.clock


def sincronizado(r) -> bool:
    return set(r._kind_origin) == set(r._kinds)


def entrada(r, symbol):
    return r._kinds[symbol][1:], r._kind_origin[symbol]


def test_sb_ca4_finnhub_fund_no_pisa_un_company_vigente_de_la_sec_ni_refresca_su_ttl():
    r, clock = resolver()
    r._remember(Candidate("ZZSB", "Sintetica SA", "company", "sec"))
    vence = r._kinds["ZZSB"][0]
    clock.advance(3600)
    r._remember(Candidate("ZZSB", "Otro ETF", "fund", "finnhub"))
    assert entrada(r, "ZZSB") == (("company", "Sintetica SA"), "sec")
    assert r._kinds["ZZSB"][0] == vence and len(r._kinds["ZZSB"]) == 3
    r._remember(Candidate("ZZSB", None, "fund", "fmp"))
    assert entrada(r, "ZZSB") == (("company", "Sintetica SA"), "sec") and sincronizado(r)


def test_sb_ca4_la_sec_pisa_a_finnhub_y_el_mismo_origen_refresca_el_ttl():
    r, clock = resolver()
    r._remember(Candidate("ZZSB", "ETF Finnhub", "fund", "finnhub"))
    clock.advance(100)
    r._remember(Candidate("ZZSB", "ETF Finnhub 2", "fund", "finnhub"))
    assert entrada(r, "ZZSB") == (("fund", "ETF Finnhub 2"), "finnhub")
    assert r._kinds["ZZSB"][0] == clock.now() + DIA
    clock.advance(100)
    r._remember(Candidate("ZZSB", "Sintetica SA", "company", "sec"))
    assert entrada(r, "ZZSB") == (("company", "Sintetica SA"), "sec")
    clock.advance(100)
    r._remember(Candidate("ZZSB", "Sintetica SA B", "fund", "sec"))
    assert entrada(r, "ZZSB") == (("fund", "Sintetica SA B"), "sec")
    assert r._kinds["ZZSB"][0] == clock.now() + DIA and sincronizado(r)


def test_sb_ca4_una_entrada_sec_vencida_si_la_pisa_otro_origen():
    r, clock = resolver()
    r._remember(Candidate("ZZSB", "Sintetica SA", "company", "sec"))
    clock.advance(DIA)  # vence exactamente
    r._remember(Candidate("ZZSB", "ETF Finnhub", "fund", "finnhub"))
    assert entrada(r, "ZZSB") == (("fund", "ETF Finnhub"), "finnhub") and sincronizado(r)


def test_sb_ca4_unknown_no_se_recuerda_ni_deja_origen():
    r, _ = resolver()
    r._remember(Candidate("ZZSB", None, "unknown", "finnhub"))
    assert not r._kinds and not r._kind_origin


async def test_sb_ca4_la_expiracion_en_kind_of_borra_tambien_el_origen():
    seed_both({"AAPL": APPLE})
    w = World()
    assert await w.resolver.kind_of("AAPL") == "company"
    assert w.resolver._kind_origin == {"AAPL": "sec"}
    w.clock.advance(DIA + 1)
    seed_both({"AAPL": APPLE})
    assert await w.resolver.kind_of("AAPL") == "company"  # expiro, se volvio a pedir a la SEC
    assert w.resolver._kind_origin == {"AAPL": "sec"} and sincronizado(w.resolver)
    w.resolver._sec_on = False
    w.clock.advance(DIA + 1)
    assert await w.resolver.kind_of("AAPL") == "unknown"
    assert not w.resolver._kinds and not w.resolver._kind_origin


def test_sb_ca4_el_lru_de_256_expulsa_tambien_el_origen():
    r, _ = resolver()
    for i in range(sr.KIND_CACHE_MAX + 5):
        r._remember(Candidate(f"FA{i:04d}", None, "company", "sec" if i % 2 else "finnhub"))
    assert len(r._kinds) == sr.KIND_CACHE_MAX == len(r._kind_origin)
    assert "FA0000" not in r._kind_origin and "FA0260" in r._kind_origin and sincronizado(r)
    r._remember(Candidate("FA0010", None, "company", "sec"))  # reinsertar la mueve al final
    assert next(reversed(r._kinds)) == "FA0010" and sincronizado(r)


async def test_sb_ca4_en_el_flujo_real_la_busqueda_de_finnhub_no_pisa_a_la_sec():
    seed_both({"AAPL": APPLE})
    w = World({FH_SEARCH: search_body([search_item("AAPL", "Impostor ETF", "ETF")])})
    assert await w.resolver.kind_of("AAPL") == "company"
    await w.resolve("impostor sintetico")
    assert await w.resolver.kind_of("AAPL") == "company"
    assert w.resolver._kind_origin["AAPL"] == "sec" and w.resolver._kinds["AAPL"][1] == "company"
