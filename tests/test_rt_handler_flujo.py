"""R3b de SDD_resolver_ticker_gratuito.md: `handle_text`/`tk:` con `Clients.resolver`.

CA-RT-2, 3, 5, 6, 7, 8, 9 (a nivel mensaje/boton), 16; CS-RT-6, 9, 10, 16 (callbacks),
23 (cota por mensaje). Sin red real: un `Dispatcher` unico (host/ruta con contador)
atiende FMP, Finnhub y la SEC; todo sintetico. Escapes Unicode como `\\uXXXX`.
Un fondo (`kind=fund`) sin `Clients.market_data` sigue el flujo normal (con capa de mercado
el desvio a la ficha es R4b: `tests/test_rt_ficha_handler.py`).
"""

from __future__ import annotations

import unicodedata
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from investbot import db, fmp_client, fund_card, query_handler
from investbot import finnhub_client as fh
from investbot.finnhub_client import FinnhubReply
from investbot.symbol_resolver import SymbolResolver

from .rt_helpers import (
    COMPANIES_PATH,
    FH_HOST,
    FH_KEY,
    FUNDS_PATH,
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
FMP_SEARCH = (FMP_HOST, "/stable/search-symbol")
SEARCH = (FH_HOST, SEARCH_PATH)
COMPANIES = (SEC_HOST, COMPANIES_PATH)
FUNDS = (SEC_HOST, FUNDS_PATH)
KIB = 1024
CHAT = 555
ZZ_FMP = [{"symbol": "ZZSM", "name": "Sintetico FMP"}]
FMP_500 = "FMP respondió con un error (500). Intenta más tarde."


@pytest.fixture(autouse=True)
def _reset():
    reset_sec_caches()
    yield
    reset_sec_caches()


@pytest.fixture
def conn_factory(tmp_path):
    path = str(tmp_path / "rt.db")

    def get_conn():
        return db.get_connection(path)

    conn = get_conn()
    db.init_db(conn)
    db.save_risk_profile(conn, [10] * 8, 80, "moderado", "2026-01-01T00:00:00+00:00")
    conn.close()
    return get_conn


class Limiter:
    def __init__(self, allow=True):
        self.allow_value = allow
        self.calls: list[str] = []

    def allow(self, key):
        self.calls.append(key)
        return self.allow_value


def fresh(factory):
    return lambda request: factory(request)


def raiser(exc_cls):
    def route(request):
        raise exc_cls("sintetico", request=request)

    return route


def text_update(text, chat_id=CHAT):
    return SimpleNamespace(
        message=SimpleNamespace(text=text, reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=chat_id, type="private"),
        callback_query=None,
    )


def callback_update(data, chat_id=CHAT):
    query = SimpleNamespace(data=data, answer=AsyncMock(), edit_message_text=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(id=chat_id, type="private"),
        message=None,
    )
    return update, query


def buttons(kwargs):
    return [b for row in kwargs["reply_markup"].inline_keyboard for b in row]


class HW:
    """Handlers sobre un `Dispatcher` unico. `resolver`: "full" (SEC+Finnhub+FMP),
    "fmp" (`SymbolResolver` solo-FMP), "none" (`Clients.resolver=None`)."""

    def __init__(self, conn_factory, routes=None, *, resolver="full", limiter=None, key=FH_KEY,
                 finnhub_search=True):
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
        self.fh_client, _ = make_finnhub_client(self.disp, self.clock, rate_per_minute=10_000)
        self.sec_client, _ = make_sec_client(self.disp, self.clock)
        full = dict(
            finnhub_http=self.fh_client,
            finnhub_api_key=key,
            sec_http=self.sec_client,
            sec_user_agent=UA,
            finnhub_search=finnhub_search,
            now=self.clock.now,
        )
        built = {
            "full": SymbolResolver(fmp_http=self.fmp, fmp_api_key="test-key", **full),
            "fmp": SymbolResolver(fmp_http=self.fmp, fmp_api_key="test-key"),
            "none": None,
        }[resolver]
        self.clients = query_handler.Clients(
            fmp_http=self.fmp,
            fred_http=self.fmp,
            treasury_gov_http=self.fmp,
            fmp_api_key="test-key",
            fred_api_key="test-fred",
            finnhub_http=self.fh_client,
            finnhub_api_key=key,
            sec_edgar_http=self.sec_client,
            sec_edgar_user_agent=UA,
            resolver=built,
        )
        self.limiter = limiter or Limiter()
        handlers = query_handler.build_query_handlers(conn_factory, self.clients, self.limiter)
        self.text, self.tk = handlers[0].callback, handlers[1].callback

    def n(self, host=None, path=None) -> int:
        return self.disp.count(host, path)

    async def say(self, text, chat_id=CHAT):
        update = text_update(text, chat_id)
        context = SimpleNamespace(user_data={}, chat_data={})
        await self.text(update, context)
        assert context.user_data == {} and context.chat_data == {}
        args, kwargs = update.message.reply_text.call_args
        return args[0], kwargs

    async def press(self, data, chat_id=CHAT):
        update, query = callback_update(data, chat_id)
        context = SimpleNamespace(user_data={}, chat_data={})
        await self.tk(update, context)
        assert context.user_data == {} and context.chat_data == {}
        args, kwargs = query.edit_message_text.call_args
        return args[0], kwargs


def esc_symbols(kwargs):
    return {b.callback_data.split(":")[1] for b in buttons(kwargs)}


def seed_both(funds=("ZZZ",)):
    seed_companies(AAPL="0000320193", **{"BRK-B": "0001067983"})
    seed_funds(funds)


MODES = ("none", "fmp")


# =============================== CA-RT-2 ==========================================


@pytest.mark.parametrize("mode", MODES)
async def test_rt_ca2_sin_resolver_llama_search_company_con_3_posicionales(
    conn_factory, monkeypatch, mode
):
    calls = []

    async def fake_search(client, key, q):  # firma de los tests de HEAD
        calls.append((client, key, q))
        return [{"symbol": "ADBE", "name": "Adobe Inc."}]

    monkeypatch.setattr(query_handler.fmp_client, "search_company", fake_search)
    w = HW(conn_factory, resolver=mode)
    text, kwargs = await w.say("  Adobe   Inc ")
    assert calls == [(w.clients.fmp_http, "test-key", "Adobe Inc")]
    assert text == query_handler.ASK_ESCENARIO_MSG
    assert esc_symbols(kwargs) == {"ADBE"}
    assert w.n() == 0


@pytest.mark.parametrize("mode", MODES)
async def test_rt_ca2_sin_resolver_mismos_textos_y_botones_de_head(conn_factory, mode):
    many = [{"symbol": f"S{i}", "name": f"Nombre {i}"} for i in range(8)]
    scenarios = {
        "Nada Aqui": ([], query_handler.NO_MATCHES_MSG.format(query="Nada Aqui")),
        "Uno Solo": ([{"symbol": "UNO", "name": "Uno"}], query_handler.ASK_ESCENARIO_MSG),
        "Varios": (many, query_handler.CHOICES_MSG),
        "uno": ([{"symbol": "UNO", "name": "x"}, {"symbol": "UNOX", "name": "y"}],
                query_handler.ASK_ESCENARIO_MSG),  # exacta (sin distinguir mayusculas)
    }
    for query, (matches, expected) in scenarios.items():
        w = HW(conn_factory, {FMP_SEARCH: matches}, resolver=mode)
        text, kwargs = await w.say(query)
        assert text == expected, query
        assert "parse_mode" not in kwargs or text == query_handler.ASK_ESCENARIO_MSG
        assert w.n(FMP_HOST) == 1 and w.n(FH_HOST) == w.n(SEC_HOST) == 0, query
        if query == "Varios":
            assert [(b.text, b.callback_data) for b in buttons(kwargs)] == [
                (f"S{i} — Nombre {i}", f"tk:S{i}") for i in range(5)
            ]
        if query == "uno":
            assert esc_symbols(kwargs) == {"UNO"}


@pytest.mark.parametrize("mode", MODES)
async def test_rt_ca2_fmp_error_se_muestra_literal(conn_factory, mode):
    w = HW(conn_factory, {FMP_SEARCH: fresh(lambda r: httpx.Response(500))}, resolver=mode)
    text, kwargs = await w.say("Adobe Inc")
    assert text == FMP_500 and "reply_markup" not in kwargs


# =============================== CA-RT-3 ==========================================


async def test_rt_ca3_ticker_de_empresa_va_a_la_pregunta_de_escenario_sin_buscar(conn_factory):
    seed_both()
    w = HW(conn_factory)
    for typed in ("AAPL", "aapl"):
        text, kwargs = await w.say(typed)
        assert text == query_handler.ASK_ESCENARIO_MSG
        assert esc_symbols(kwargs) == {"AAPL"}
    assert w.n() == 0  # ni finnhub.io, ni FMP, ni www.sec.gov (mapas cargados)


# =============================== CA-RT-5 / 6 ======================================


async def test_rt_ca5_nombre_con_7_resultados_da_5_botones_sin_fmp(conn_factory):
    seed_both()
    items = [search_item(f"SM{c}", f"Fondo Sintetico {c} " + "x" * 90, "ETP") for c in "ABCDEFG"]
    w = HW(conn_factory, {SEARCH: search_body(items)})
    text, kwargs = await w.say("semiconductor")
    assert text == query_handler.CHOICES_MSG and "parse_mode" not in kwargs
    assert [b.callback_data for b in buttons(kwargs)] == [f"tk:SM{c}" for c in "ABCDE"]
    for b in buttons(kwargs):
        assert len(b.text) <= 60 and b.text.endswith(" (ETF/fondo)")
        assert query_handler._TICKER_CALLBACK_RE.fullmatch(b.callback_data[3:])
    assert (w.n(FMP_HOST), w.n(SEC_HOST), w.n(*SEARCH)) == (0, 0, 1)


async def test_rt_ca6_exacta_unica_y_fondo(conn_factory):
    seed_both()
    items = [search_item(s, f"Sintetico {s}", "ETP" if s == "SMH" else "Common Stock")
             for s in ("SMHX", "SMH", "SMHB")]
    w = HW(conn_factory, {SEARCH: search_body(items)})
    text, kwargs = await w.say("smhz sintetico")  # NAME: 3 resultados sin exacta -> botones
    assert [b.text for b in buttons(kwargs)] == [
        "SMHX — Sintetico SMHX", "SMH — Sintetico SMH (ETF/fondo)", "SMHB — Sintetico SMHB"
    ]
    text, kwargs = await w.say("smh")  # exacta SMH (ETP/fondo) -> D-SB-1: ficha efimera
    # D-SB-1: HW no tiene market_data -> _is_fund=True -> _run_fund_card con servicio efimero
    # -> FMP 404 (sin rutas quote/profile) -> FUND_NO_DATA_MSG
    assert text == fund_card.FUND_NO_DATA_MSG.format(ticker="SMH") and kwargs == {}
    w = HW(conn_factory, {SEARCH: search_body([search_item("SEMI", "Sintetica Semi")])})
    text, kwargs = await w.say("semis sintetico")  # unico -> resuelve (empresa)
    assert (text, esc_symbols(kwargs)) == (query_handler.ASK_ESCENARIO_MSG, {"SEMI"})
    assert w.n(FMP_HOST) == 0


async def test_rt_ca6_un_fondo_resuelto_sigue_el_flujo_normal_en_r3b(conn_factory):
    """D-SB-1: fondo conocido por la SEC sin `Clients.market_data` va a la ficha (no al escenario).
    `_run_fund_card` crea un servicio efimero con respaldos FMP; sin rutas quote/profile
    configuradas el despachador devuelve 404 -> FUND_NO_DATA_MSG (texto plano, sin parse_mode).
    El desvio con capa de mercado es R4b (`tests/test_rt_ficha_handler.py`)."""
    seed_both(funds=("SMH",))
    w = HW(conn_factory)
    text, kwargs = await w.say("smh")
    assert text == fund_card.FUND_NO_DATA_MSG.format(ticker="SMH")
    assert kwargs == {}
    assert w.n(FH_HOST) == 0  # sin Finnhub: el servicio efimero no tiene cliente Finnhub


# =============================== CA-RT-7 / CS-RT-10 ================================

FAILURES = {
    "429": fresh(lambda r: httpx.Response(429, text=FH_KEY)),
    "402": fresh(lambda r: httpx.Response(402)),
    "403": fresh(lambda r: httpx.Response(403)),
    "401": fresh(lambda r: httpx.Response(401)),
    "500": fresh(lambda r: httpx.Response(500)),
    "timeout": raiser(httpx.ReadTimeout),
    "json_roto": fresh(lambda r: httpx.Response(200, content=b"{no json")),
    "tope": fresh(lambda r: httpx.Response(200, content=padded_json(300 * KIB))),
    "result_ausente": fresh(lambda r: httpx.Response(200, json={"count": 0})),
}
REJECTED = ["429", "402", "403", "401"]


@pytest.mark.parametrize("name", list(FAILURES))
async def test_rt_ca7_finnhub_degradado_continua_en_fmp_sin_error_visible(conn_factory, name):
    seed_both()
    w = HW(conn_factory, {SEARCH: FAILURES[name], FMP_SEARCH: ZZ_FMP})
    text, kwargs = await w.say("semiconductor")
    assert (text, esc_symbols(kwargs)) == (query_handler.ASK_ESCENARIO_MSG, {"ZZSM"})
    assert (w.n(*SEARCH), w.n(*FMP_SEARCH)) == (1, 1)


@pytest.mark.parametrize("name", REJECTED)
async def test_rt_cs10_rechazo_abre_el_breaker_y_los_demas_bloques_degradan(conn_factory, name):
    seed_both()
    w = HW(conn_factory, {SEARCH: FAILURES[name], FMP_SEARCH: ZZ_FMP})
    await w.say("semiconductor")
    quote = await fh.get_quote(w.fh_client, FH_KEY, "AAPL")
    assert quote == FinnhubReply(None, fh.CODE_CIRCUIT_OPEN)
    text, kwargs = await w.say("otra consulta")  # sin 2.a peticion a /search
    assert esc_symbols(kwargs) == {"ZZSM"} and text == query_handler.ASK_ESCENARIO_MSG
    assert (w.n(*SEARCH), w.n(*FMP_SEARCH)) == (1, 2)


@pytest.mark.parametrize("kw", [{"finnhub_search": False}, {"key": ""}])
async def test_rt_cs10_switch_apagado_o_sin_key_no_hace_peticiones_a_finnhub(conn_factory, kw):
    seed_both()
    w = HW(conn_factory, {FMP_SEARCH: ZZ_FMP}, **kw)
    text, kwargs = await w.say("semiconductor")
    assert esc_symbols(kwargs) == {"ZZSM"} and w.n(FH_HOST) == 0


# =============================== CA-RT-8 ==========================================


async def test_rt_ca8_textos_de_nada_encontrado_segun_las_notas(conn_factory):
    seed_both()
    q = "Nonexistent Corp"
    cases = [
        ({}, "full", query_handler.NO_MATCHES_US_MSG),
        ({SEARCH: FAILURES["429"]}, "full", query_handler.NO_MATCHES_BROAD_DOWN_MSG),
        ({SEARCH: FAILURES["json_roto"]}, "full", query_handler.NO_MATCHES_BROAD_DOWN_MSG),
        ({}, "fmp", query_handler.NO_MATCHES_MSG),
        ({}, "none", query_handler.NO_MATCHES_MSG),
    ]
    for routes, mode, template in cases:
        w = HW(conn_factory, routes, resolver=mode)
        text, kwargs = await w.say(q)
        assert text == template.format(query=q) and "parse_mode" not in kwargs, (routes, mode)
        assert "reply_markup" not in kwargs
    assert "ni fondo" in query_handler.NO_MATCHES_US_MSG and "EEUU" in query_handler.NO_MATCHES_US_MSG
    assert "ampliada" in query_handler.NO_MATCHES_BROAD_DOWN_MSG
    assert query_handler.NO_MATCHES_MSG == (
        'No encontré ninguna empresa que coincida con "{query}". Probá con el ticker exacto.'
    )


async def test_rt_ca8_fmp_error_sin_otros_resultados_es_el_mensaje_literal(conn_factory):
    seed_both()
    w = HW(conn_factory, {FMP_SEARCH: fresh(lambda r: httpx.Response(500))})
    text, kwargs = await w.say("Nonexistent Corp")
    assert text == FMP_500 and "reply_markup" not in kwargs


async def test_rt_ca8_fmp_con_error_no_se_llama_si_finnhub_encontro(conn_factory):
    seed_both()
    w = HW(conn_factory, {SEARCH: search_body([search_item("SEMI")]),
                          FMP_SEARCH: fresh(lambda r: httpx.Response(500))})
    text, kwargs = await w.say("Nonexistent Corp")
    assert esc_symbols(kwargs) == {"SEMI"} and w.n(FMP_HOST) == 0


# =============================== CA-RT-9 ==========================================


async def test_rt_ca9_brk_punto_o_guion_resuelve_a_guion_sin_llamadas(conn_factory):
    seed_both()
    w = HW(conn_factory)
    for typed in ("BRK.B", "brk-b", "Brk.b"):
        text, kwargs = await w.say(typed)
        assert esc_symbols(kwargs) == {"BRK-B"}
        data = [b.callback_data for b in buttons(kwargs)]
        assert data == ["esc:BRK-B:pesimista", "esc:BRK-B:conservador", "esc:BRK-B:optimista"]
    assert w.n() == 0


async def test_rt_ca9_candidato_de_finnhub_con_punto_se_canonicaliza_en_el_boton(conn_factory):
    seed_both()
    items = [search_item("BRK.B", "Berkshire Sintetica B"), search_item("BRK.A", "Berkshire A")]
    w = HW(conn_factory, {SEARCH: search_body(items)})
    text, kwargs = await w.say("berkshire sintetica")
    assert [b.callback_data for b in buttons(kwargs)] == ["tk:BRK-B", "tk:BRK-A"]
    for b in buttons(kwargs):
        assert query_handler._TICKER_CALLBACK_RE.fullmatch(b.callback_data[3:])


# =============================== CA-RT-16 / CS-RT-9 ================================


@pytest.mark.parametrize("mode", ["full", "fmp", "none"])
async def test_rt_ca16_el_limitador_se_llama_una_vez_por_mensaje_y_por_tk(conn_factory, mode):
    seed_both()
    w = HW(conn_factory, {FMP_SEARCH: ZZ_FMP}, resolver=mode)
    await w.say("AAPL")
    assert w.limiter.calls == [str(CHAT)]
    await w.say("semiconductor")
    assert w.limiter.calls == [str(CHAT)] * 2
    await w.press("tk:AAPL")
    assert w.limiter.calls == [str(CHAT)] * 3


async def test_rt_cs9_con_el_limitador_cerrado_no_hay_peticiones_ni_resolucion(conn_factory):
    seed_both()
    w = HW(conn_factory, limiter=Limiter(allow=False))
    text, _ = await w.say("semiconductor")
    assert text == query_handler.RATE_LIMITED_MSG
    text, _ = await w.press("tk:AAPL")
    assert text == query_handler.RATE_LIMITED_MSG
    assert w.n() == 0 and len(w.limiter.calls) == 2


# =============================== CS-RT-6 / CS-RT-16 =================================

HOSTILE_NAMES = [
    "\u202eevil\n*_`[\x00x",
    "N" * 500,
    "\u200b\u2028 \x85",
    None,
    "",
    "\U0001f600 emoji \u0301",
]


async def test_rt_cs16_etiquetas_de_fmp_acotadas_saneadas_y_sin_none(conn_factory):
    matches = [{"symbol": f"H{i}", "name": n} for i, n in enumerate(HOSTILE_NAMES)]
    for mode in MODES:
        w = HW(conn_factory, {FMP_SEARCH: matches[:5]}, resolver=mode)
        text, kwargs = await w.say("Hostil Corp")
        assert text == query_handler.CHOICES_MSG
        for b in buttons(kwargs):
            assert 0 < len(b.text) <= 60 and "None" not in b.text
            assert not any(unicodedata.category(c).startswith("C") for c in b.text), repr(b.text)
            assert len(b.callback_data.encode()) <= 64
        assert [b.callback_data for b in buttons(kwargs)] == [f"tk:H{i}" for i in range(5)]
        assert buttons(kwargs)[3].text == "H3" and buttons(kwargs)[4].text == "H4"


async def test_rt_cs16_fmp_con_simbolos_invalidos_se_descartan_sin_excepcion(conn_factory):
    hostile = [
        {"symbol": "BTC/USD", "name": "Cripto"},
        {"symbol": "EURUSD=X", "name": "Par"},
        {"symbol": None, "name": "Nada"},
        {"symbol": 5, "name": "Entero"},
        {"symbol": ["A"], "name": "Lista"},
        {"symbol": "X" * 40, "name": "Largo"},
        {"symbol": "AB CD", "name": "Espacio"},
        {"symbol": "SMH\n", "name": "Salto"},
        {"name": "sin simbolo"},
        "basura",
        None,
    ]
    for mode in MODES:
        w = HW(conn_factory, {FMP_SEARCH: hostile}, resolver=mode)
        text, kwargs = await w.say("Hostil Corp")
        assert text == query_handler.NO_MATCHES_MSG.format(query="Hostil Corp")
        w = HW(conn_factory, {FMP_SEARCH: hostile + [{"symbol": "GOOD", "name": None}]},
               resolver=mode)
        text, kwargs = await w.say("Hostil Corp")  # el unico valido se resuelve
        assert (text, esc_symbols(kwargs)) == (query_handler.ASK_ESCENARIO_MSG, {"GOOD"})
        w = HW(conn_factory, {FMP_SEARCH: hostile + [{"symbol": "GOOD", "name": "g"},
                                                      {"symbol": "OKAY", "name": "o"}]},
               resolver=mode)
        text, kwargs = await w.say("Hostil Corp")
        assert [b.callback_data for b in buttons(kwargs)] == ["tk:GOOD", "tk:OKAY"]


async def test_rt_cs6_nombres_hostiles_de_finnhub_en_botones_de_texto_plano(conn_factory):
    seed_both()
    items = [search_item(f"HS{i}", n, "ETP") for i, n in enumerate(HOSTILE_NAMES)]
    items.append(search_item("bad sym", "Simbolo con espacio"))
    items.append(search_item("smh", "Minuscula"))
    items.append(search_item("TOOLONGSYMBOL", "Largo"))
    w = HW(conn_factory, {SEARCH: search_body(items)})
    text, kwargs = await w.say("hostil sintetica")
    assert text == query_handler.CHOICES_MSG and "parse_mode" not in kwargs
    assert [b.callback_data for b in buttons(kwargs)] == [f"tk:HS{i}" for i in range(5)]
    for b in buttons(kwargs):
        assert 0 < len(b.text) <= 60 and b.text.endswith(" (ETF/fondo)") and "None" not in b.text
        assert not any(unicodedata.category(c).startswith("C") for c in b.text), repr(b.text)


FORGED = [
    "tk:../../x", "tk:aapl%0a", "tk:ſmh", "tk:" + "A" * 11, "tk:AAPL\n", "tk:", "tk",
    "tk:AB@CD", "tk:A B", "tk:\u202eAAPL", "tk:AAPL\x00", "tk:BTC/USD", "tk:EURUSD=X",
]


@pytest.mark.parametrize("data", FORGED)
async def test_rt_cs16_callbacks_forjados_son_invalidos_con_cero_peticiones(conn_factory, data):
    seed_both()
    w = HW(conn_factory)
    text, kwargs = await w.press(data)
    assert text == query_handler.INVALID_BUTTON_MSG and "reply_markup" not in kwargs
    assert w.n() == 0


async def test_rt_cs16_tk_valido_no_guarda_estado_ni_comparte_entre_chats(conn_factory):
    seed_both()
    w = HW(conn_factory)
    for chat in (CHAT, 777):
        text, kwargs = await w.press("tk:SMH", chat_id=chat)  # `press` exige user_data/chat_data vacios
        assert text == query_handler.ASK_ESCENARIO_MSG
        assert [b.callback_data for b in buttons(kwargs)][0] == "esc:SMH:pesimista"
    assert w.n() == 0


# =============================== CS-RT-23 ==========================================


async def test_rt_cs23_cota_por_mensaje_nombre(conn_factory):
    seed_both()
    w = HW(conn_factory, {SEARCH: search_body([search_item("SEMI"), search_item("SEMX")])})
    await w.say("semiconductor")
    assert (w.n(SEC_HOST), w.n(*SEARCH), w.n(*FMP_SEARCH)) == (0, 1, 0)
    w = HW(conn_factory, {SEARCH: FAILURES["500"], FMP_SEARCH: ZZ_FMP})  # degradado: <=1 FMP
    await w.say("semiconductor")
    assert (w.n(SEC_HOST), w.n(*SEARCH), w.n(*FMP_SEARCH)) == (0, 1, 1)
    w = HW(conn_factory)  # todo vacio: cada fuente a lo sumo 1 vez
    await w.say("Nonexistent Corp")
    assert (w.n(SEC_HOST), w.n(*SEARCH), w.n(*FMP_SEARCH)) == (0, 1, 1)


async def test_rt_cs23_cota_por_mensaje_ticker_con_miss_local(conn_factory):
    w = HW(conn_factory)  # mapas frios: <=2 a www.sec.gov
    await w.say("zzzzqq")
    assert (w.n(SEC_HOST), w.n(*SEARCH), w.n(*FMP_SEARCH)) == (2, 1, 1)
    seed_both()
    w = HW(conn_factory)  # ambos mapas cargados: 0 a www.sec.gov
    await w.say("zzzzqq")
    assert (w.n(SEC_HOST), w.n(*SEARCH), w.n(*FMP_SEARCH)) == (0, 1, 1)
