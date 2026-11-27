"""R3b de SDD_resolver_ticker_gratuito.md: CS-RT-22 (logs). `_CONTROL_CHARS_RE` ampliado
(CWE-117) y `caplog` en los 6 escenarios de CS-RT-8 con un marcador unico en la consulta:
ni el marcador ni la key aparecen en `symbol_resolver`, `finnhub_client` ni
`sec_edgar_client`. Sin red real; todo sintetico. Escapes Unicode como `\\uXXXX`.
"""

from __future__ import annotations

import logging
import re

import httpx
import pytest

from investbot import query_handler

from .rt_helpers import (
    FH_KEY,
    QUERY_MARKER,
    ChunkStream,
    padded_json,
    search_body,
    search_item,
    split,
)
from .test_rt_handler_flujo import (  # noqa: F401  (fixtures y helpers compartidos)
    FAILURES,
    FMP_SEARCH,
    SEARCH,
    ZZ_FMP,
    HW,
    _reset,
    conn_factory,
    esc_symbols,
    fresh,
    seed_both,
)

WATCHED = ("investbot.symbol_resolver", "investbot.finnhub_client", "investbot.sec_edgar_client")
QUERY = f"{QUERY_MARKER} corp"


def _gz_drip(request):
    return httpx.Response(200, stream=ChunkStream(split(padded_json(300 * 1024), 1024)))


# Los 6 escenarios de CS-RT-8: timeout, 401/403/429, 5xx, JSON roto, tope excedido, simbolo hostil.
SCENARIOS = {
    "timeout": FAILURES["timeout"],
    "401": FAILURES["401"],
    "403": FAILURES["403"],
    "429": FAILURES["429"],
    "5xx": FAILURES["500"],
    "json_roto": FAILURES["json_roto"],
    "tope": _gz_drip,
    "simbolo_hostil": fresh(
        lambda r: httpx.Response(
            200, json=search_body([search_item("a b\nc", "Hostil"), search_item("../x")])
        )
    ),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
async def test_rt_cs22_logs_sin_consulta_ni_key_en_los_modulos_de_la_cadena(
    conn_factory, caplog, name
):
    seed_both()
    w = HW(conn_factory, {SEARCH: SCENARIOS[name], FMP_SEARCH: ZZ_FMP})
    for noisy in ("httpx", "httpcore"):  # como `bot.configure_logging` en produccion
        caplog.set_level(logging.WARNING, logger=noisy)
    with caplog.at_level(logging.DEBUG):
        await w.say(QUERY)
        await w.say(f"{QUERY.upper()} dos")  # una 2.a consulta (breaker abierto, cache, etc.)
    watched = [r for r in caplog.records if r.name in WATCHED]
    assert any(r.name == "investbot.symbol_resolver" for r in watched)  # el INFO del resolver
    for r in watched:
        rendered = r.getMessage() + " " + str(r.args) + " " + (r.exc_text or "")
        assert QUERY_MARKER not in rendered.casefold() and FH_KEY not in rendered, r.name
        assert r.exc_info is None
    # la key ni el marcador en NINGUN log salvo "Consulta recibida" (query_handler)
    for r in caplog.records:
        assert FH_KEY not in r.getMessage()
        if QUERY_MARKER in r.getMessage().casefold():
            assert r.name == "investbot.query_handler"
            assert r.getMessage().startswith("Consulta recibida: ")


async def test_rt_cs22_el_log_del_resolver_solo_lleva_enums_y_enteros(conn_factory, caplog):
    seed_both()
    w = HW(conn_factory, {SEARCH: search_body([search_item("SEMI"), search_item("SEMX")])})
    with caplog.at_level(logging.INFO, logger="investbot.symbol_resolver"):
        await w.say(QUERY)
    msgs = [r.getMessage() for r in caplog.records if r.name == "investbot.symbol_resolver"]
    assert msgs == ["resolver shape=NAME source=finnhub status=choices n=2"]


INVISIBLES = "\x00\x1f\x7f\x85\x9f\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202e\u2066\u2069\ufeff"


def test_rt_cs22_control_chars_re_cubre_c1_cero_ancho_y_bidi_con_escapes():
    for ch in INVISIBLES + "\r\n\t":
        assert query_handler._CONTROL_CHARS_RE.fullmatch(ch), hex(ord(ch))
    for ch in "aZ0 -.éñ\u2010\u2012\u202f\u2030\u206a\u2070\u00a0\u00a1\u00a0":
        assert not query_handler._CONTROL_CHARS_RE.fullmatch(ch), hex(ord(ch))
    assert query_handler.sanitize_for_log(f"A{INVISIBLES}B") == "A" + " " * len(INVISIBLES) + "B"


def test_rt_cs22_el_fuente_de_la_regex_usa_escapes_y_no_literales_invisibles():
    from pathlib import Path

    src = Path(query_handler.__file__).read_text(encoding="utf-8")
    block = re.search(r"_CONTROL_CHARS_RE = re\.compile\((.*?)\n\)", src, re.S).group(1)
    assert block.isascii()
    for escape in ("\\x7f-\\x9f", "\\u200b-\\u200f", "\\u2028-\\u202e", "\\u2066-\\u2069", "\\ufeff"):
        assert escape in block


async def test_rt_cs22_consulta_recibida_se_sanea_con_la_regex_ampliada(
    conn_factory, caplog
):
    seed_both()
    w = HW(conn_factory)
    hostile = "AA\u202e\u200bPL\x9f \u2028fake\ufeffline"
    with caplog.at_level(logging.INFO, logger="investbot.query_handler"):
        await w.say(hostile)
    line = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Consulta recibida")]
    assert len(line) == 1
    assert not re.search("[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]", line[0])
    assert "fake" in line[0]
