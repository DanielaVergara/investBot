"""R2 de SDD_resolver_ticker_gratuito.md: `finnhub_client.search_symbols` y el
tope de bytes de `_guarded_get(max_bytes=...)`.

CA-RT-10 (parser defensivo), CA-RT-11 (tope de bytes), CS-RT-2 (sin inyeccion en
URL), CS-RT-3 (token solo por header), CS-RT-4 (3xx es error), CS-RT-5 (topes),
CS-RT-8 (logs, parte Finnhub), CS-RT-10 (kill-switch, parte Finnhub), CS-RT-14
(revalidacion de la consulta) y CS-RT-15 (tope de cuerpo real: gzip, goteo,
errores a mitad de stream). Sin red real (`MockTransport`), reloj inyectable y
datos 100 % sinteticos. Los escapes Unicode van como `\\uXXXX`.
"""

from __future__ import annotations

import ast
import gzip
import inspect
import logging
import random
import re
import time
import traceback

import httpx
import pytest

from investbot import finnhub_client as fh
from investbot import market_data as md
from investbot.finnhub_client import FinnhubReply

from .rt_helpers import (
    FH_HOST,
    FH_KEY,
    QUERY_MARKER,
    SEARCH_PATH,
    ChunkStream,
    Dispatcher,
    make_finnhub_client,
    padded_json,
    search_body,
    search_item,
    split,
)

SEARCH = (FH_HOST, SEARCH_PATH)
KIB = 1024
CAP = 256 * KIB
NO_DATA = FinnhubReply(None, fh.CODE_NO_DATA)
UNAVAILABLE = FinnhubReply(None, fh.CODE_UNAVAILABLE)
SYMBOL_RE = re.compile(r"[A-Z0-9]{1,6}([.-][A-Z0-9]{1,2})?", re.ASCII)


async def run_search(route, query="semiconductor", **kw):
    """Corre `search_symbols` contra una ruta fija; devuelve `(reply, dispatcher, client)`."""
    disp = Dispatcher({SEARCH: route})
    client, _ = make_finnhub_client(disp)
    reply = await fh.search_symbols(client, FH_KEY, query, **kw)
    return reply, disp, client


def symbols_of(reply: FinnhubReply) -> list[str]:
    assert reply.data is not None, reply
    return [r["symbol"] for r in reply.data["results"]]


def assert_valid_reply(reply: FinnhubReply) -> None:
    """Invariante de CA-RT-10: siempre `sin_dato`/codigo cerrado o datos validos."""
    assert isinstance(reply, FinnhubReply)
    if reply.data is None:
        assert reply.code in fh.FINNHUB_CODES
        return
    results = reply.data["results"]
    assert isinstance(reply.data["truncated"], bool) and len(results) <= 10
    canon = [r["symbol"].replace(".", "-") for r in results]
    assert len(canon) == len(set(canon))
    for r in results:
        assert set(r) == {"symbol", "description", "type"}
        assert SYMBOL_RE.fullmatch(r["symbol"]) and r["symbol"].isascii()
        assert r["description"] is None or (
            isinstance(r["description"], str) and 0 < len(r["description"]) <= 100
        )
        assert r["type"] is None or (isinstance(r["type"], str) and 0 < len(r["type"]) <= 40)
        for text in (r["description"], r["type"]):
            assert text is None or not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text)


# =============================== CA-RT-10 (parser) ===================================

NOT_LIST = [{}, "x", None, 5, True, 1.5]
HOSTILE_ROOTS = [[], ["AAPL"], "x", None, 5, True]
BAD_ITEMS = [1, None, "AAPL", ["AAPL"], [], 1.5, True, {}, {"symbol": "AAPL "}]
INVALID_SYMBOLS = [
    "", "aapl", "Aapl", "AA PL", " AAPL", "AAPL ", "AAPL\n", "ABCDEFGHIJK", "ABCDEFG",
    "\uff33\uff2d\uff28", "\u017fmh", "S\u0301MH", "BTC/USD", "EURUSD=X", "AB.CDE", "A.B.C",
    ".AAPL", "AAPL.", "AAPL;", "<b>", "A" * 40, None, 5, ["AAPL"], {"a": 1}, True, 1.5,
]
VALID_SYMBOLS = ["A", "AAPL", "BRK.B", "SMH", "ABCDEF", "ABCDEF.AB", "X1"]


@pytest.mark.parametrize("result", NOT_LIST, ids=lambda v: type(v).__name__)
async def test_rt_ca10_result_no_lista_es_sin_dato(result):
    reply, _, _ = await run_search({"count": 3, "result": result})
    assert reply == NO_DATA


async def test_rt_ca10_result_ausente_y_raiz_no_dict_son_sin_dato():
    for body in [{"count": 3}, {}] + HOSTILE_ROOTS:
        reply, _, _ = await run_search(b"null" if body is None else body)
        assert reply == NO_DATA, body


async def test_rt_ca10_cero_resultados_validos_corrio_bien():
    reply, _, _ = await run_search({"count": 0, "result": []})
    assert reply == FinnhubReply({"results": [], "truncated": False}, None)
    assert reply.code is None  # None != sin_dato: "corrio bien y no hay nada"


async def test_rt_ca10_items_que_no_son_dict_se_descartan():
    reply, _, _ = await run_search(search_body(BAD_ITEMS + [search_item("SMH")]))
    assert symbols_of(reply) == ["SMH"]


async def test_rt_ca10_simbolos_invalidos_se_descartan_y_los_validos_pasan():
    # 27 invalidos > 25: solo se procesan 25, todos invalidos -> lista vacia
    reply, _, _ = await run_search(search_body(search_item(s) for s in INVALID_SYMBOLS))
    assert reply.data == {"results": [], "truncated": True}
    for bad in INVALID_SYMBOLS:  # uno a uno: ninguno sobrevive
        reply, _, _ = await run_search(search_body([search_item(bad)]))
        assert reply.data == {"results": [], "truncated": False}, bad
    reply, _, _ = await run_search(search_body(search_item(s) for s in VALID_SYMBOLS))
    assert symbols_of(reply) == VALID_SYMBOLS  # sin .upper(), tal cual, mismo orden
    item_sin_symbol = {"description": "x", "type": "ETF"}
    reply, _, _ = await run_search(search_body([item_sin_symbol, search_item("SMH")]))
    assert symbols_of(reply) == ["SMH"]


async def test_rt_ca10_description_se_sanea_y_se_acota_a_100():
    hostil = "Fondo\nSintetico\u202e  de\tSemis \x00\x1b " + "x" * 300
    reply, _, _ = await run_search(search_body([search_item("SMH", hostil)]))
    (r,) = reply.data["results"]
    assert r["description"].startswith("Fondo Sintetico de Semis ")
    assert len(r["description"]) == 100 and "\u202e" not in r["description"]
    for raw in [None, 5, ["x"], {}, "", " \n\t ", "\u200b"]:
        reply, _, _ = await run_search(search_body([search_item("SMH", raw)]))
        assert reply.data["results"] == [{"symbol": "SMH", "description": None, "type": "Common Stock"}]
    assert_valid_reply(reply)


async def test_rt_ca10_type_acotado_a_40_y_no_str_es_none():
    reply, _, _ = await run_search(search_body([search_item("SMH", "d", "T" * 100)]))
    assert reply.data["results"][0]["type"] == "T" * 40
    for raw in [None, 5, ["ETF"], {}, "", "   ", "\u200b\u200c"]:
        reply, _, _ = await run_search(search_body([search_item("SMH", "d", raw)]))
        assert reply.data["results"][0]["type"] is None, raw
    reply, _, _ = await run_search(search_body([search_item("SMH", "d", "ETP\n\u202e")]))
    assert reply.data["results"][0]["type"] == "ETP"


async def test_rt_ca10_tipos_right_warrant_unit_se_descartan_y_los_de_fondo_se_clasifican():
    assert fh.FUND_TYPES == frozenset(
        {"etp", "etf", "etn", "fund", "mutual fund", "open-end fund", "closed-end fund"}
    )
    assert fh.DISCARDED_TYPES == frozenset({"right", "warrant", "unit"})
    items = [
        search_item("RT", "d", "Right"),
        search_item("WT", "d", " WARRANT "),
        search_item("UN", "d", "Unit"),
        search_item("UT", "d", "Unit Trust"),
        search_item("FND", "d", "ETP"),
        search_item("EQ", "d", "Common Stock"),
    ]
    reply, _, _ = await run_search(search_body(items))
    assert symbols_of(reply) == ["UT", "FND", "EQ"]
    tipos = [r["type"] for r in reply.data["results"]]
    assert [t.casefold() in fh.FUND_TYPES for t in tipos] == [False, True, False]


async def test_rt_ca10_40_items_solo_25_procesados_y_10_devueltos():
    items = [search_item(s) for s in (f"S{i:03d}" for i in range(40))]
    reply, _, _ = await run_search(search_body(items))
    assert symbols_of(reply) == [f"S{i:03d}" for i in range(10)]
    assert reply.data["truncated"] is True
    reply, _, _ = await run_search(search_body(items[:10]))
    assert len(symbols_of(reply)) == 10 and reply.data["truncated"] is False
    reply, _, _ = await run_search(search_body(items[:11]))
    assert len(symbols_of(reply)) == 10 and reply.data["truncated"] is True
    reply, _, _ = await run_search(search_body(items), max_results=3)
    assert symbols_of(reply) == ["S000", "S001", "S002"]


async def test_rt_ca10_los_25_items_se_cuentan_antes_de_filtrar():
    invalidos = [search_item("bad%d" % i) for i in range(20)]
    validos = [search_item(s) for s in ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG")]
    reply, _, _ = await run_search(search_body(invalidos + validos))
    assert symbols_of(reply) == ["AAA", "BBB", "CCC", "DDD", "EEE"]  # FFF y GGG: item 26+
    duplicados = [search_item("AAA")] * 24 + [search_item("BBB"), search_item("CCC")]
    reply, _, _ = await run_search(search_body(duplicados))
    assert symbols_of(reply) == ["AAA", "BBB"]  # CCC es el item 26: no se procesa


async def test_rt_ca10_dedupe_por_simbolo_canonico_conservando_el_orden():
    items = [search_item(s) for s in ("SMH", "BRK.B", "SMH", "BRK-B", "AAA", "BRK.B")]
    reply, _, _ = await run_search(search_body(items))
    assert symbols_of(reply) == ["SMH", "BRK.B", "AAA"]


@pytest.mark.parametrize("count", [10**9, -1, 0, "x", None, 1.5, [1]])
async def test_rt_ca10_count_incoherente_se_ignora(count):
    items = [search_item("AAA"), search_item("BBB")]
    reply, _, _ = await run_search({"count": count, "result": items})
    assert symbols_of(reply) == ["AAA", "BBB"] and reply.data["truncated"] is False


async def test_rt_ca10_cargas_aleatorias_nunca_lanzan_y_siempre_son_validas():
    rnd = random.Random(0)
    simbolos = VALID_SYMBOLS + INVALID_SYMBOLS
    textos = ["", "x" * 500, "a\nb", "\u202e", None, 5, "Fondo ETF", "\u0000" * 3]
    tipos = ["ETP", "etf", "Right", "Common Stock", None, 7, "x" * 90, "Unit", "\n"]
    for _ in range(150):
        items = [
            rnd.choice([search_item(rnd.choice(simbolos), rnd.choice(textos), rnd.choice(tipos)),
                        rnd.choice(BAD_ITEMS), {"symbol": rnd.choice(simbolos)}])
            for _ in range(rnd.randint(0, 40))
        ]
        reply, _, _ = await run_search({"count": rnd.randint(-5, 99), "result": items})
        assert_valid_reply(reply)


# =============================== CS-RT-14 (revalidacion) =============================

INVALID_QUERIES = ["a\nb", "x" * 61, "", "a\x00b", "\u200bx", "x\u202e", "a\tb", "\x7f", None, 5, ["x"]]


@pytest.mark.parametrize("key", [FH_KEY, None, "", "con espacio\r\n"])
async def test_rt_cs14_consulta_invalida_es_sin_dato_sin_red(key):
    disp = Dispatcher({SEARCH: search_body([search_item("SMH")])})
    client, _ = make_finnhub_client(disp)
    for q in INVALID_QUERIES:
        assert await fh.search_symbols(client, key, q) == NO_DATA, repr(q)
    assert disp.requests == []


async def test_rt_cs14_limites_validos_si_viajan():
    for q in ["x", "x" * 60, "AT&T", "Coca-Cola Co.", "\u00d1and\u00fa", "a b"]:
        reply, disp, _ = await run_search(search_body([search_item("SMH")]), query=q)
        assert symbols_of(reply) == ["SMH"] and len(disp.requests) == 1, q


# =============================== CS-RT-2 (URL) =======================================


async def test_rt_cs2_params_exactamente_q_y_exchange_con_q_hostil():
    hostiles = ["a&token=x", "%0d%0a", "../", "\u00fcn\u00ef \u00e7", "a b+c#d", "x=1;y=2", "q?x", "'\"<>"]
    for q in hostiles:
        _, disp, _ = await run_search(search_body([]), query=q)
        (req,) = disp.requests
        assert req.url.params.multi_items() == [("q", q), ("exchange", "US")], q
        assert (req.url.scheme, req.url.host, req.url.path) == ("https", FH_HOST, SEARCH_PATH)
        raw = req.url.query.decode()
        assert raw.count("&") == 1 and raw.endswith("&exchange=US"), raw  # un solo `&`: el de params
        assert req.method == "GET" and req.url.fragment == ""


async def test_rt_cs2_exchange_es_constante_del_codigo_y_la_url_no_usa_fstring_con_la_consulta():
    assert fh.SEARCH_EXCHANGE == "US" and fh.BASE_URL == "https://finnhub.io/api/v1"
    assert "exchange" not in inspect.signature(fh.search_symbols).parameters
    fuente = inspect.getsource(fh.search_symbols)
    assert 'f"' not in fuente and "f'" not in fuente and ".format(" not in fuente


# =============================== CS-RT-3 (token) =====================================


async def test_rt_cs3_token_solo_en_el_header():
    reply, disp, _ = await run_search(search_body([search_item("SMH")]), query="semi")
    (req,) = disp.requests
    assert req.headers["X-Finnhub-Token"] == FH_KEY
    assert FH_KEY not in str(req.url) and FH_KEY not in req.url.query.decode()
    assert "token" not in {k.lower() for k in req.url.params}
    assert FH_KEY not in repr(reply)


@pytest.mark.parametrize(
    "key", [None, "", 5, "a b", "k\r\nX-Evil: 1", "\u00f1" * 3, "x" * 257, b"bytes"]
)
async def test_rt_cs3_sin_key_valida_no_hay_llamadas(key):
    disp = Dispatcher({SEARCH: search_body([search_item("SMH")])})
    client, _ = make_finnhub_client(disp)
    assert await fh.search_symbols(client, key, "semi") == FinnhubReply(None, fh.CODE_NO_KEY)
    assert disp.requests == []


# =============================== CS-RT-4 (3xx) =======================================


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_rt_cs4_redireccion_es_error_y_no_se_sigue(status):
    destino = ("evil.example", "/loot")
    disp = Dispatcher(
        {
            SEARCH: httpx.Response(status, headers={"Location": "https://evil.example/loot"}),
            destino: {"result": []},
        }
    )
    client, _ = make_finnhub_client(disp)
    assert await fh.search_symbols(client, FH_KEY, "semi") == UNAVAILABLE
    assert [r.url.host for r in disp.requests] == [FH_HOST]  # una sola peticion


# =============================== CA-RT-11 / CS-RT-5 (tope) ===========================


def stream_route(stream: ChunkStream, status=200, **headers) -> httpx.Response:
    return httpx.Response(status, headers=headers or None, stream=stream)


async def test_rt_ca11_cuerpo_plano_de_300_kib_se_corta():
    body = padded_json(300 * KIB)
    stream = ChunkStream(split(body))
    reply, disp, client = await run_search(stream_route(stream))
    assert reply == FinnhubReply(None, "finnhub_no_disponible")
    assert len(disp.requests) == 1
    assert CAP < stream.delivered < len(body)  # dejo de iterar: no bajo el resto
    assert stream.delivered <= CAP + KIB and stream.closed
    assert fh.gate_for(client).failures == 1  # transitorio


async def test_rt_ca11_en_el_tope_pasa_y_un_byte_mas_no():
    exacto = padded_json(CAP)
    assert len(exacto) == CAP
    reply, _, _ = await run_search(exacto)
    assert reply == FinnhubReply({"results": [], "truncated": False}, None)
    reply, _, _ = await run_search(padded_json(CAP + 1))
    assert reply == UNAVAILABLE


async def test_rt_ca11_content_length_sobre_el_tope_corta_sin_leer_nada():
    stream = ChunkStream([b"{}"])
    reply, _, _ = await run_search(stream_route(stream, **{"Content-Length": str(CAP + 1)}))
    assert reply == UNAVAILABLE and stream.delivered == 0 and stream.closed


@pytest.mark.parametrize("declared", ["abc", "", "-1", "1e9", "9" * 5000, "0x10", "12 34"])
async def test_rt_ca11_content_length_basura_se_ignora(declared):
    body = padded_json(2 * KIB)
    stream = ChunkStream(split(body))
    reply, _, _ = await run_search(stream_route(stream, **{"Content-Length": declared}))
    assert reply == FinnhubReply({"results": [], "truncated": False}, None)


async def test_rt_ca11_camino_sin_max_bytes_usa_get_y_no_tiene_tope():
    llamadas = {"get": 0, "stream": 0}

    class Spy(httpx.AsyncClient):
        async def get(self, *a, **k):
            llamadas["get"] += 1
            return await super().get(*a, **k)

        def stream(self, *a, **k):
            llamadas["stream"] += 1
            return super().stream(*a, **k)

    grande = padded_json(300 * KIB, metric={"beta": 1.25, "52WeekHigh": 200.0, "52WeekLow": 120.0})
    disp = Dispatcher({(FH_HOST, "/api/v1/stock/metric"): grande, SEARCH: search_body([])})
    client, _ = make_finnhub_client(disp, client_cls=Spy)
    reply = await fh.get_metric(client, FH_KEY, "SMH")
    assert reply.data == {"beta": 1.25, "yearHigh": 200.0, "yearLow": 120.0}  # 300 KiB sin tope
    assert llamadas == {"get": 1, "stream": 0}
    await fh.search_symbols(client, FH_KEY, "semi")
    assert llamadas == {"get": 1, "stream": 1}
    params = inspect.signature(fh._guarded_get).parameters
    assert list(params)[:6] == ["client", "api_key", "endpoint", "params", "budget", "accept"]
    assert params["max_bytes"].default is None
    assert params["max_bytes"].kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize("status,code", [(401, fh.CODE_REJECTED), (402, fh.CODE_REJECTED),
                                          (403, fh.CODE_REJECTED), (429, fh.CODE_REJECTED),
                                          (500, fh.CODE_UNAVAILABLE), (503, fh.CODE_UNAVAILABLE),
                                          (404, fh.CODE_UNAVAILABLE), (204, fh.CODE_UNAVAILABLE)])
async def test_rt_cs5_estado_no_200_no_lee_el_cuerpo(status, code):
    stream = ChunkStream([b"x" * KIB], endless=True)
    reply, _, _ = await run_search(stream_route(stream, status))
    assert reply == FinnhubReply(None, code)
    assert stream.delivered == 0 and stream.closed


@pytest.mark.parametrize(
    "body",
    [b"{not json", b"", b"\xff\xfe\x00bad", b"[" * 100_000 + b"]" * 100_000, b"{\"result\": [}"],
    ids=["roto", "vacio", "no-utf8", "anidado-recursion", "truncado"],
)
async def test_rt_cs5_json_roto_o_hostil_es_transitorio_sin_excepcion(body):
    reply, _, client = await run_search(body)
    assert reply == UNAVAILABLE
    assert fh.gate_for(client).failures == 1


# =============================== CS-RT-15 (cuerpo real) ==============================


async def test_rt_cs15_bomba_gzip_se_corta_sin_bajar_todo():
    plano = b'{"count":0,"result":[],"pad":"' + b"0" * (5 * 1024 * KIB) + b'"}'
    comprimido = gzip.compress(plano, 9)
    assert len(comprimido) < 8 * KIB and len(plano) > 5 * KIB * KIB
    chunks = split(comprimido, 1024)
    assert len(chunks) >= 2
    stream = ChunkStream(chunks)
    reply, disp, _ = await run_search(stream_route(stream, **{"Content-Encoding": "gzip"}))
    assert reply == FinnhubReply(None, fh.CODE_UNAVAILABLE)
    assert 0 < stream.delivered < len(comprimido)  # M-RT-17: con aiter_raw baja todo
    assert stream.closed and len(disp.requests) == 1


async def test_rt_cs15_gzip_legitimo_pequeno_si_se_decodifica():
    cuerpo = gzip.compress(padded_json(KIB), 9)
    reply, _, _ = await run_search(stream_route(ChunkStream(split(cuerpo, 64)), **{"Content-Encoding": "gzip"}))
    assert reply == FinnhubReply({"results": [], "truncated": False}, None)


async def test_rt_cs15_la_fuente_cuenta_bytes_decodificados_nunca_aiter_raw():
    arbol = ast.parse(inspect.getsource(fh))
    atributos = {n.attr for n in ast.walk(arbol) if isinstance(n, ast.Attribute)}
    assert "aiter_bytes" in atributos and not {"aiter_raw", "iter_raw", "exception"} & atributos
    kwargs = {k.arg for n in ast.walk(arbol) if isinstance(n, ast.Call) for k in n.keywords}
    assert "exc_info" not in kwargs


async def test_rt_cs15_goteo_lento_se_corta_por_el_plazo_total():
    # cada trozo llega a tiempo (el timeout por lectura de httpx no saltaria), pero
    # el total supera el presupuesto: `asyncio.wait_for(..., remaining)` lo corta.
    stream = ChunkStream([b" "], delay=0.02, endless=True)
    disp = Dispatcher({SEARCH: stream_route(stream)})
    client, _ = make_finnhub_client(disp)
    client_gate = fh.gate_for(client)
    client_gate.now = time.monotonic  # el plazo total es tiempo real
    budget = client_gate.new_budget(0.25)
    t0 = time.monotonic()
    reply = await fh.search_symbols(client, FH_KEY, "semi", budget=budget)
    assert reply == UNAVAILABLE
    assert 0.2 <= time.monotonic() - t0 < 2.0
    assert 3 <= stream.delivered < 40 and stream.closed
    assert client_gate.failures == 1


async def test_rt_cs15_error_de_lectura_a_mitad_de_stream_es_transitorio():
    stream = ChunkStream([b'{"result":'], after=httpx.ReadError("corte"))
    reply, _, client = await run_search(stream_route(stream))
    assert reply == UNAVAILABLE and stream.closed
    assert fh.gate_for(client).failures == 1 and fh.gate_for(client).open_until is None


async def test_rt_cs15_decoding_error_a_mitad_de_stream_es_transitorio():
    stream = ChunkStream([b"esto no es gzip" * 10])
    reply, _, client = await run_search(stream_route(stream, **{"Content-Encoding": "gzip"}))
    assert reply == UNAVAILABLE
    assert fh.gate_for(client).failures == 1


async def test_rt_cs15_tres_fallos_de_stream_abren_el_breaker():
    disp = Dispatcher({SEARCH: lambda r: stream_route(ChunkStream([b"{"], after=httpx.ReadError("x")))})
    client, clock = make_finnhub_client(disp)
    for _ in range(3):
        assert await fh.search_symbols(client, FH_KEY, "semi") == UNAVAILABLE
    gate = fh.gate_for(client)
    assert gate.open_until == clock.now() + 60.0
    assert await fh.search_symbols(client, FH_KEY, "semi") == FinnhubReply(None, fh.CODE_CIRCUIT_OPEN)
    assert len(disp.requests) == 3


@pytest.mark.parametrize(
    "route",
    [
        httpx.ReadTimeout("t"),
        httpx.ConnectError("c"),
        httpx.ReadError("r"),
        httpx.DecodingError("d"),
        httpx.RemoteProtocolError("p"),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_rt_cs15_error_httpx_se_traduce_a_finnhub_error_sin_causa(route):
    disp = Dispatcher({SEARCH: route})
    client, _ = make_finnhub_client(disp)
    with pytest.raises(fh.FinnhubError) as info:
        await fh._guarded_get(
            client, FH_KEY, "/search", {"q": QUERY_MARKER, "exchange": "US"}, None,
            max_bytes=CAP,
        )
    exc = info.value
    assert exc.code == fh.CODE_UNAVAILABLE
    assert exc.__cause__ is None and exc.__suppress_context__ is True  # `from None`
    texto = "".join(traceback.format_exception(exc))
    assert QUERY_MARKER not in texto and FH_KEY not in texto and "finnhub.io" not in texto


# =============================== CS-RT-8 (logs, Finnhub) =============================


def _scenarios():
    big = padded_json(300 * KIB)
    return {
        "timeout": lambda r: (_ for _ in ()).throw(httpx.ReadTimeout(f"t {r.url}", request=r)),
        "red": lambda r: (_ for _ in ()).throw(httpx.ConnectError(f"c {r.url}", request=r)),
        "401": httpx.Response(401, text=f"{QUERY_MARKER} {FH_KEY}"),
        "403": httpx.Response(403, text=f"{QUERY_MARKER} {FH_KEY}"),
        "429": httpx.Response(429, text=f"{QUERY_MARKER} {FH_KEY}"),
        "5xx": httpx.Response(502, text=f"{QUERY_MARKER} {FH_KEY}"),
        "json-roto": httpx.Response(200, content=f"{{{QUERY_MARKER}".encode()),
        "tope": httpx.Response(200, content=big),
        "simbolo-hostil": httpx.Response(
            200,
            json=search_body([search_item(f"{QUERY_MARKER}\n{FH_KEY}", f"{QUERY_MARKER} {FH_KEY}")]),
        ),
        "gzip-roto": httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=ChunkStream([b"no gzip"])
        ),
        "ok": httpx.Response(200, json=search_body([search_item("SMH", QUERY_MARKER)])),
    }


@pytest.mark.parametrize("name", list(_scenarios()))
async def test_rt_cs8_caplog_sin_key_ni_consulta_en_ningun_escenario(name, caplog):
    caplog.set_level(logging.DEBUG)
    disp = Dispatcher({SEARCH: _scenarios()[name]})
    client, _ = make_finnhub_client(disp)
    reply = await fh.search_symbols(client, FH_KEY, f"{QUERY_MARKER} etf")
    assert_valid_reply(reply)
    assert FH_KEY not in repr(reply) and QUERY_MARKER not in repr(reply.code)
    # `bot.py` fija el logger `httpx` en WARNING (test_bot.py:19); aqui se mira lo del bot.
    propios = [r for r in caplog.records if r.name.startswith("investbot")]
    for rec in propios:
        assert rec.exc_info is None and rec.levelno <= logging.WARNING
        texto = rec.getMessage() + " " + str(rec.args)
        assert QUERY_MARKER not in texto and FH_KEY not in texto, name
    todo = "\n".join(r.getMessage() for r in propios)
    assert "finnhub.io/api/v1/search?" not in todo


async def test_rt_cs8_el_log_solo_lleva_endpoint_status_y_enteros(caplog):
    caplog.set_level(logging.DEBUG, logger=fh.__name__)
    await run_search(httpx.Response(429, text="x"), query=f"{QUERY_MARKER}")
    items = [search_item(s) for s in ("AAA", "BBB", "CCC")]
    await run_search(search_body(items))
    mensajes = [r.getMessage() for r in caplog.records if r.name == fh.__name__]
    assert mensajes == [
        "Finnhub rechaz\u00f3 la consulta \u2014 endpoint=/search status=429",
        "Finnhub respuesta \u2014 endpoint=/search resultados=3",
    ]


# =============================== CS-RT-10 (kill-switch, Finnhub) =====================


@pytest.mark.parametrize("status", [401, 402, 403, 429])
async def test_rt_cs10_rechazo_de_search_abre_el_breaker_compartido(status):
    quote = {"c": 187.5, "t": 1}
    disp = Dispatcher({SEARCH: httpx.Response(status), (FH_HOST, "/api/v1/quote"): quote})
    client, clock = make_finnhub_client(disp)
    assert await fh.search_symbols(client, FH_KEY, "semi") == FinnhubReply(None, fh.CODE_REJECTED)
    assert fh.gate_for(client).open_until == clock.now() + 300.0
    for _ in range(2):  # el resto de Finnhub y la propia busqueda degradan sin red
        assert await fh.get_quote(client, FH_KEY, "SMH") == FinnhubReply(None, fh.CODE_CIRCUIT_OPEN)
        assert await fh.search_symbols(client, FH_KEY, "semi") == FinnhubReply(None, fh.CODE_CIRCUIT_OPEN)
    assert disp.count(FH_HOST) == 1
    clock.advance(301)  # semi-abierto: una sonda
    disp.routes[SEARCH] = search_body([search_item("SMH")])
    assert symbols_of(await fh.search_symbols(client, FH_KEY, "semi")) == ["SMH"]
    assert fh.gate_for(client).open_until is None


async def test_rt_cs10_los_demas_bloques_degradan_a_fmp_tras_un_rechazo_de_search():
    disp = Dispatcher({SEARCH: httpx.Response(429)})
    client, _ = make_finnhub_client(disp)
    dummy = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: pytest.fail("sin FRED")))

    async def fmp(symbol):
        return {"price": 10.0}

    service = md.MarketDataService(
        finnhub_http=client, finnhub_api_key=FH_KEY, fred_http=dummy, fred_api_key="k",
        fmp_fallbacks={"quote": fmp, "profile": fmp, "metrics": fmp},
    )
    await fh.search_symbols(client, FH_KEY, "semi")
    snap = await service.fetch("SMH", blocks=("quote", "profile", "metrics"))
    assert snap.provenance() == {"quote": "fmp", "profile": "fmp", "metrics": "fmp", "vix": None}
    assert fh.CODE_CIRCUIT_OPEN in snap.fallback_codes()
    assert disp.count(FH_HOST) == 1


async def test_rt_cs10_search_comparte_el_bucket_de_tasa_con_el_resto_de_finnhub():
    disp = Dispatcher({SEARCH: search_body([]), (FH_HOST, "/api/v1/quote"): {"c": 1.0}})
    client, _ = make_finnhub_client(disp, rate_per_minute=2)
    assert (await fh.search_symbols(client, FH_KEY, "a1")).code is None
    await fh.get_quote(client, FH_KEY, "SMH")
    assert await fh.search_symbols(client, FH_KEY, "a2") == FinnhubReply(None, fh.CODE_RATE)
    assert disp.count(FH_HOST) == 2


async def test_rt_cs10_presupuesto_agotado_degrada_sin_red():
    disp = Dispatcher({SEARCH: search_body([])})
    client, clock = make_finnhub_client(disp)
    budget = fh.gate_for(client).new_budget(5.0)
    clock.advance(6)
    assert await fh.search_symbols(client, FH_KEY, "semi", budget=budget) == FinnhubReply(None, fh.CODE_BUDGET)
    assert disp.requests == []
