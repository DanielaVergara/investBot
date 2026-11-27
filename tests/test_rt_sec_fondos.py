"""R1 de SDD_resolver_ticker_gratuito.md: mapa de fondos/ETFs de la SEC
(`FUNDS_URL`, `_validate_fund_map`, cache TTL 24 h + mapa previo 7 d, tope 2 MiB,
`lookup_ticker`, `fund_retry_at`).

CA-RT-4 (nivel `lookup_ticker`), CA-RT-18, CA-RT-19, CS-RT-11, CS-RT-19. Sin red
real (`MockTransport`), reloj inyectable y datos 100 % sinteticos.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from investbot import sec_edgar_client as sec
from investbot.sec_edgar_client import SecEdgarError, TickerLookup

from .rt_helpers import (
    COMPANIES_PATH,
    FUNDS_PATH,
    MIB,
    SEC_HOST,
    UA,
    Dispatcher,
    company_body,
    filler_symbols,
    make_sec_client,
    mf_body,
    mf_rows,
    reset_sec_caches,
    seed_companies,
    seed_funds,
)

FUNDS = (SEC_HOST, FUNDS_PATH)
COMPANIES = (SEC_HOST, COMPANIES_PATH)


@pytest.fixture(autouse=True)
def _reset():
    reset_sec_caches()
    yield
    reset_sec_caches()


def _server(funds=None, companies=None, **routes):
    return Dispatcher(
        {
            COMPANIES: company_body(AAPL=320193) if companies is None else companies,
            FUNDS: mf_body(["SMH", "VOO", "AAPL"]) if funds is None else funds,
            **routes,
        }
    )


def _tl(cik=None, is_fund=False, known=True) -> TickerLookup:
    return TickerLookup(cik, is_fund, known)


# =============================== CA-RT-4 (lookup_ticker) =========================


async def test_rt_ca4_fondo_conocido_solo_toca_la_sec():
    disp = _server()
    client, _ = make_sec_client(disp)
    assert await sec.lookup_ticker(client, UA, "smh") == _tl(None, True, True)
    assert {r.url.host for r in disp.requests} == {SEC_HOST}
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1
    assert disp.count(SEC_HOST, COMPANIES_PATH) == 1
    funds_req = [r for r in disp.requests if r.url.path == FUNDS_PATH][0]
    assert str(funds_req.url) == sec.FUNDS_URL == "https://www.sec.gov/files/company_tickers_mf.json"
    assert funds_req.headers["User-Agent"] == UA
    assert funds_req.method == "GET"


async def test_rt_ca4_el_mapa_mf_se_descarga_una_sola_vez_por_24_horas():
    disp = _server()
    client, _ = make_sec_client(disp)
    seed_companies(AAPL="0000320193")
    assert (await sec.lookup_ticker(client, UA, "smh")).is_fund is True
    assert disp.count(SEC_HOST) == 1
    for ticker in ("voo", "ZZZZ", "smh", "NOPE"):
        await sec.lookup_ticker(client, UA, ticker)
    assert disp.count(SEC_HOST) == 1  # segunda consulta: 0 peticiones a www.sec.gov
    # pasadas 24 h el mapa se vuelve a bajar (una vez)
    sec._funds_loaded_at = datetime.now(timezone.utc) - timedelta(hours=25)
    assert (await sec.lookup_ticker(client, UA, "voo")).is_fund is True
    assert disp.count(SEC_HOST, FUNDS_PATH) == 2


async def test_rt_ca4_no_descarga_el_mapa_mf_si_el_ticker_esta_en_empresas():
    disp = _server()
    client, _ = make_sec_client(disp)
    seed_companies(AAPL="0000320193")
    result = await sec.lookup_ticker(client, UA, "aapl")  # M-RT-14: descargar siempre
    assert result == _tl("0000320193", False, True)
    assert disp.requests == []
    # y con mapa de empresas frio: se descarga el de empresas, no el de fondos
    reset_sec_caches()
    disp2 = _server()
    client2, _ = make_sec_client(disp2)
    assert (await sec.lookup_ticker(client2, UA, "AAPL")).cik == "0000320193"
    assert disp2.count(SEC_HOST, FUNDS_PATH) == 0
    assert disp2.count(SEC_HOST, COMPANIES_PATH) == 1


async def test_rt_ca4_brk_b_se_normaliza_antes_de_consultar():
    disp = _server(funds=mf_body(["BRK-B"]))
    client, _ = make_sec_client(disp)
    seed_companies()
    assert (await sec.lookup_ticker(client, UA, "brk.b")).is_fund is True


# ===================================== CA-RT-18 ==================================


async def test_rt_ca18_forma_invalida_no_hace_peticiones():
    disp = _server()
    client, _ = make_sec_client(disp)
    for raw in ("", "a b", "a&token=x", "AAPL\n", "ſmh", "x" * 11, "BTC/USD", None, 5, b"SMH", ["SMH"]):
        assert await sec.lookup_ticker(client, UA, raw) == _tl(None, False, False), repr(raw)
    assert disp.requests == []


async def test_rt_ca18_empresa_y_fondo_gana_empresa():
    disp = _server()
    client, _ = make_sec_client(disp)
    seed_companies(AAPL="0000320193")
    seed_funds(["AAPL", "SMH"])
    result = await sec.lookup_ticker(client, UA, "AAPL")
    assert result.cik == "0000320193" and result.is_fund is False  # M-RT-13
    assert disp.requests == []


async def test_rt_ca18_mapa_mf_caido_es_desconocido_nunca_no_es_fondo():
    variantes = [
        httpx.Response(500),
        httpx.Response(403),
        httpx.Response(429),
        httpx.Response(404),
        httpx.Response(302, headers={"Location": "https://www.sec.gov/otro"}),
        httpx.Response(200, content=b"no es json"),
        httpx.Response(200, content=b"[]"),
        httpx.Response(200, content=b"<html></html>", headers={"content-type": "text/html"}),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"data": []}),
        httpx.Response(200, json={"data": [[1, "s", "c"]]}),  # nada valido
        httpx.ConnectError("sintetico"),
        httpx.ReadTimeout("sintetico"),
    ]
    for variante in variantes:
        reset_sec_caches()
        seed_companies(AAPL="0000320193")
        disp = _server(funds=variante)
        client, _ = make_sec_client(disp)
        result = await sec.lookup_ticker(client, UA, "SMH")  # no lanza
        assert result == _tl(None, False, False), variante
        assert sec._funds_cache == frozenset() and sec._funds_loaded_at is None


async def test_rt_ca18_mapa_de_empresas_caido_no_afirma_nada_ni_baja_el_de_fondos():
    disp = _server(companies=httpx.Response(500))
    client, _ = make_sec_client(disp)
    assert await sec.lookup_ticker(client, UA, "SMH") == _tl(None, False, False)
    assert disp.count(SEC_HOST, FUNDS_PATH) == 0


async def test_rt_ca18_mapa_previo_se_sirve_hasta_7_dias_si_el_refresco_falla():
    disp = _server(funds=httpx.Response(500))
    client, _ = make_sec_client(disp)
    seed_companies()
    seed_funds(["SMH"], age_hours=25)
    assert await sec.lookup_ticker(client, UA, "smh") == _tl(None, True, True)
    assert await sec.lookup_ticker(client, UA, "ZZZZ") == _tl(None, False, True)
    # justo bajo 7 dias (con el reintento ya vencido)
    reset_sec_caches()
    seed_companies()
    seed_funds(["SMH"], age_hours=24 * 7 - 1)
    client2, _ = make_sec_client(_server(funds=httpx.Response(500)))
    assert (await sec.lookup_ticker(client2, UA, "SMH")).is_fund is True
    # mas de 7 dias: ya no se sirve -> desconocido
    reset_sec_caches()
    seed_companies()
    seed_funds(["SMH"], age_hours=24 * 7 + 1)
    client3, _ = make_sec_client(_server(funds=httpx.Response(500)))
    assert await sec.lookup_ticker(client3, UA, "SMH") == _tl(None, False, False)


async def test_rt_ca18_refresco_incompleto_no_pisa_un_mapa_previo_grande():
    previo = filler_symbols(1500) + ["SMH"]
    disp = _server(funds=mf_body(["VOO"] * 3 + filler_symbols(10)))
    client, _ = make_sec_client(disp)
    seed_companies()
    seed_funds(previo, age_hours=25)
    result = await sec.lookup_ticker(client, UA, "SMH")
    assert result == _tl(None, True, True)  # se sirve el previo
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1
    assert len(sec._funds_cache) == 1501 and "VOO" not in sec._funds_cache


async def test_rt_ca18_refresco_completo_reemplaza_y_uno_chico_sobre_previo_chico_tambien():
    seed_companies()
    seed_funds(filler_symbols(1500), age_hours=25)
    client, _ = make_sec_client(_server(funds=mf_body(filler_symbols(1200) + ["SMH"])))
    assert (await sec.lookup_ticker(client, UA, "SMH")).is_fund is True
    assert len(sec._funds_cache) == 1201
    # previo pequeno (< 1000): el nuevo, aunque chico, lo reemplaza
    reset_sec_caches()
    seed_companies()
    seed_funds(["OLD"], age_hours=25)
    client2, _ = make_sec_client(_server(funds=mf_body(["SMH"])))
    assert (await sec.lookup_ticker(client2, UA, "SMH")).is_fund is True
    assert sec._funds_cache == frozenset({"SMH"})


async def test_rt_ca18_tickers_con_formato_distinto_se_normalizan_a_la_forma_canonica():
    disp = _server(funds=mf_body(["smh", "BRK.B", "VOO"]))  # el mapa trae minuscula y punto
    client, _ = make_sec_client(disp)
    seed_companies()
    for raw in ("SMH", "brk-b", "Brk.B", "voo"):
        assert (await sec.lookup_ticker(client, UA, raw)).is_fund is True, raw


def test_rt_ca18_ticker_lookup_es_inmutable():
    with pytest.raises(Exception):
        TickerLookup(None, False, False).is_fund = True  # type: ignore[misc]


# ===================================== CA-RT-19 ==================================


def _row(symbol, cik=1_000_001):
    return [cik, "S900000001", "C900000001", symbol]


def test_rt_ca19_validate_fund_map_camino_feliz_y_normalizacion():
    data = {"fields": ["cik", "seriesId", "classId", "symbol"], "data": mf_rows(["smh", "VOO", "brk.b"])}
    assert sec._validate_fund_map(data) == (frozenset({"SMH", "VOO", "BRK-B"}), 0)
    assert sec._validate_fund_map({"data": mf_rows(["SMH"])}) == (frozenset({"SMH"}), 0)  # sin `fields`
    assert sec._validate_fund_map({"data": [_row("SMH", "0001137360"), _row("SMH")]}) == (
        frozenset({"SMH"}),
        0,
    )  # duplicado: no cuenta como descartado
    assert sec._validate_fund_map({"data": [_row("SMH") + ["extra", 1]]})[0] == frozenset({"SMH"})


def test_rt_ca19_validate_fund_map_filas_hostiles_se_descartan_y_se_cuentan():
    hostiles = [
        [],  # lista vacia
        _row("SMH")[:3],  # longitud 3
        [1, "s", "c"],
        {"symbol": "SMH"},  # no lista
        "SMH",
        None,
        42,
        _row(123),  # simbolo no str
        _row(None),
        _row(["SMH"]),
        _row(b"SMH"),
        _row(True),
        _row("S M H"),  # espacios
        _row("SMH\n"),
        _row("ſmh"),  # unicode
        _row("ＳＭＨ"),
        _row("TOOLONGSYM"),
        _row("a_b"),
        _row(""),
        _row("-"),
        _row("SMH", -5),  # CIK negativo
        _row("SMH", 0),
        _row("SMH", True),  # bool
        _row("SMH", False),
        _row("SMH", "abc"),
        _row("SMH", None),
        _row("SMH", 1.5),
        _row("SMH", 10**11),
        _row("SMH", "12345678901"),
        _row("SMH", "١٢٣"),  # digitos Unicode
    ]
    data = {"data": hostiles + [_row("OK1"), _row("OK2", "0000000007")]}
    assert sec._validate_fund_map(data) == (frozenset({"OK1", "OK2"}), len(hostiles))


def test_rt_ca19_validate_fund_map_no_lista_o_data_ausente_da_vacio_sin_lanzar():
    for data in (
        {},
        {"data": None},
        {"data": "abc"},
        {"data": {"a": [1, 2, 3, "SMH"]}},
        {"data": 5},
        {"fields": ["symbol"]},
        [],
        [[1, 2, 3, "SMH"]],
        "texto",
        None,
        5,
    ):
        assert sec._validate_fund_map(data) == (frozenset(), 0), data


def test_rt_ca19_validate_fund_map_200000_filas_solo_procesa_100000():
    rows = [_row(f"FA{i % 9000:04d}") for i in range(200_000)]
    symbols, rejected = sec._validate_fund_map({"data": rows})
    assert len(symbols) == 9000
    assert rejected == 100_000  # las que exceden el tope
    assert sec._MAX_ENTRADAS_FONDOS == 100_000
    # el tope se aplica ANTES de validar: una fila valida pasada la 100.000 no entra
    rows2 = [["x"]] * 100_000 + [_row("LATE")]
    assert sec._validate_fund_map({"data": rows2}) == (frozenset(), 100_001)


def test_rt_ca19_validate_fund_map_fields_con_otro_orden():
    data = {
        "fields": ["symbol", "classId", "cik", "seriesId"],
        "data": [["SMH", "C1", 1137360, "S1"], [1137360, "C1", "VOO", "S1"], ["VOO", "C1", -1, "S1"]],
    }
    assert sec._validate_fund_map(data) == (frozenset({"SMH"}), 2)
    # alias `ticker` y mayusculas
    data2 = {"fields": ["CIK", "Ticker"], "data": [[1, "SMH", "x", "y"], [2, "VOO", "x", "y"]]}
    assert sec._validate_fund_map(data2)[0] == frozenset({"SMH", "VOO"})
    # una fila mas corta que el indice del simbolo se descarta sin lanzar
    data3 = {"fields": ["cik", "a", "b", "c", "d", "symbol"], "data": [[1, 2, 3, 4, 5], [1, 2, 3, 4, 5, "SMH"]]}
    assert sec._validate_fund_map(data3) == (frozenset({"SMH"}), 1)


def test_rt_ca19_validate_fund_map_fields_inutilizable_cae_a_la_posicion_3():
    filas = [_row("SMH")]
    for fields in ("symbol", {"symbol": 0}, 5, None, [], ["a", "b"], [1, None, 2.5], ["cik", "x", "y", "z"]):
        assert sec._validate_fund_map({"fields": fields, "data": filas})[0] == frozenset({"SMH"}), fields
    # `fields` con simbolo pero sin cik: el CIK sigue en la posicion 0
    assert sec._validate_fund_map({"fields": ["a", "b", "c", "symbol"], "data": filas})[0] == frozenset({"SMH"})


def test_rt_ca19_validate_fund_map_nunca_lanza_con_ruido_aleatorio():
    rng = random.Random(0)
    valores = [None, True, 0, -1, 3.5, "", "SMH", "\x00", [], [[]], {}, {"a": 1}, b"x", float("nan")]
    for _ in range(300):
        rows = [[rng.choice(valores) for _ in range(rng.randint(0, 6))] for _ in range(rng.randint(0, 8))]
        fields = rng.choice([None, [], ["cik", "symbol"], rng.sample(valores, 3)])
        symbols, rejected = sec._validate_fund_map({"fields": fields, "data": rows})
        assert isinstance(symbols, frozenset) and rejected >= 0


# ===================================== CS-RT-11 ==================================


async def test_rt_cs11_validacion_fila_a_fila_en_la_descarga_real():
    body = {"data": mf_rows(["SMH", "VOO"]) + [[1, 2], "x", _row("bad sym")]}
    disp = _server(funds=body)
    client, _ = make_sec_client(disp)
    seed_companies()
    assert (await sec.lookup_ticker(client, UA, "SMH")).is_fund is True
    assert sec._funds_cache == frozenset({"SMH", "VOO"})
    assert sec.gate_for(client).fund_rejected == 3


async def test_rt_cs11_un_refresco_incompleto_o_vacio_conserva_el_mapa_previo():
    previo = filler_symbols(1200)
    for malo in (mf_body(filler_symbols(5)), {"data": []}, {}, {"data": [[1]]}):
        reset_sec_caches()
        seed_companies()
        seed_funds(previo, age_hours=25)
        loaded_at = sec._funds_loaded_at
        client, _ = make_sec_client(_server(funds=malo))
        with pytest.raises(SecEdgarError) as exc:
            await sec._refresh_funds(client, UA)
        assert exc.value.code == sec.CODE_UNEXPECTED
        assert sec._funds_cache == frozenset(previo) and sec._funds_loaded_at == loaded_at


async def test_rt_cs11_sin_mapa_previo_un_mapa_vacio_es_un_error_y_no_se_guarda():
    client, _ = make_sec_client(_server(funds={"data": [[1, 2, 3]]}))
    with pytest.raises(SecEdgarError) as exc:
        await sec._refresh_funds(client, UA)
    assert exc.value.code == sec.CODE_UNEXPECTED
    assert sec._funds_cache == frozenset() and sec._funds_loaded_at is None


async def test_rt_cs11_fallo_del_mapa_es_desconocido_y_no_rompe_el_resto_de_edgar():
    disp = _server(funds=httpx.Response(500))
    client, _ = make_sec_client(disp)
    result = await sec.lookup_ticker(client, UA, "SMH")
    assert result.funds_known is False and result.is_fund is False
    # get_cik_for_ticker (mapa de empresas) no cambia
    assert await sec.get_cik_for_ticker(client, UA, "AAPL") == "0000320193"


def test_rt_cs11_sin_pickle_ni_disco_ni_dependencias_nuevas():
    fuente = (Path(sec.__file__)).read_text(encoding="utf-8")
    for prohibido in ("pickle", "shelve", "sqlite3", "marshal", "tempfile", "os.path", "pathlib"):
        assert prohibido not in fuente, prohibido
    assert not re.search(r"\bopen\(", fuente)
    importados = set(re.findall(r"^(?:import|from) ([a-z_]+)", fuente, flags=re.M))
    assert importados <= {
        "__future__", "asyncio", "itertools", "json", "logging", "re", "time", "weakref",
        "collections", "dataclasses", "datetime", "typing", "httpx",
    }


# ===================================== CS-RT-19 ==================================


def test_rt_cs19_constantes_congeladas():
    assert sec._MAX_BYTES_FUNDS == 2 * MIB
    assert sec._MAX_ENTRADAS_FONDOS == 100_000
    assert sec._MIN_ENTRADAS_FONDOS == 1000
    assert sec._FUND_RETRY_SECONDS == 300.0
    assert sec._CACHE_TTL_HOURS == 24
    assert sec._STALE_MAP_MAX == timedelta(days=7)
    assert sec.FUNDS_URL == "https://www.sec.gov/files/company_tickers_mf.json"
    assert httpx.URL(sec.FUNDS_URL).host in sec._ALLOWED_HOSTS
    assert sec.SecGate().fund_retry_at is None
    assert sec.SecGate().fund_retry_pending() is False


async def test_rt_cs19_sec_caida_sin_mapa_previo_reintenta_solo_cada_300_segundos():
    disp = _server(funds=httpx.Response(500))
    client, clock = make_sec_client(disp)
    seed_companies()
    tickers = [f"T{i:02d}" for i in range(50)]
    for t in tickers:
        assert (await sec.lookup_ticker(client, UA, t)).funds_known is False
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1  # 50 desconocidos -> 1 intento
    assert sec.gate_for(client).fund_retry_at == clock.t + 300.0  # usa self.now()
    clock.advance(299)
    for t in tickers:
        await sec.lookup_ticker(client, UA, t)
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1
    clock.advance(2)
    for t in tickers:
        await sec.lookup_ticker(client, UA, t)
    assert disp.count(SEC_HOST, FUNDS_PATH) == 2  # <= 1 intento cada 300 s
    # cuando por fin responde, el temporizador se limpia y el mapa queda
    disp.routes[FUNDS] = mf_body(["SMH"])
    clock.advance(301)
    assert (await sec.lookup_ticker(client, UA, "SMH")).is_fund is True
    assert sec.gate_for(client).fund_retry_at is None
    assert disp.count(SEC_HOST, FUNDS_PATH) == 3


async def test_rt_cs19_sec_caida_con_mapa_previo_tambien_respeta_los_300_segundos():
    disp = _server(funds=httpx.Response(500))
    client, clock = make_sec_client(disp)
    seed_companies()
    seed_funds(["SMH"], age_hours=25)
    for t in ["SMH"] + [f"T{i:02d}" for i in range(49)]:
        await sec.lookup_ticker(client, UA, t)
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1
    clock.advance(301)
    await sec.lookup_ticker(client, UA, "SMH")
    assert disp.count(SEC_HOST, FUNDS_PATH) == 2


async def test_rt_cs19_un_403_o_429_del_mapa_mf_abre_el_breaker_sec_edgar_compartido():
    for status in (403, 429):
        reset_sec_caches()
        seed_companies()
        disp = _server(funds=httpx.Response(status))
        client, clock = make_sec_client(disp)
        assert (await sec.lookup_ticker(client, UA, "SMH")).funds_known is False
        gate = sec.gate_for(client)
        assert gate.open_until == clock.t + sec._BREAKER_BLOCK_OPEN
        n = len(disp.requests)
        with pytest.raises(SecEdgarError) as exc:  # un estado de EDGAR queda bloqueado tambien
            await sec.get_company_facts(client, UA, "320193")
        assert exc.value.code == sec.CODE_CIRCUIT_OPEN
        assert len(disp.requests) == n


async def test_rt_cs19_la_descarga_comparte_el_semaforo_de_descargas_grandes():
    disp = _server()
    client, _ = make_sec_client(disp)
    seed_companies()
    gate = sec.gate_for(client)
    await gate.facts_sem.acquire()  # otra descarga grande en curso
    task = asyncio.ensure_future(sec.lookup_ticker(client, UA, "SMH"))
    for _ in range(10):
        await asyncio.sleep(0)
    assert disp.count(SEC_HOST, FUNDS_PATH) == 0 and not task.done()
    gate.facts_sem.release()
    assert (await task).is_fund is True
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1
    assert gate.facts_sem._value == 1  # liberado


async def test_rt_cs19_consultas_concurrentes_comparten_una_sola_descarga():
    disp = _server()
    client, _ = make_sec_client(disp)
    seed_companies()
    results = await asyncio.gather(*(sec.lookup_ticker(client, UA, t) for t in ("SMH", "VOO", "ZZZ")))
    assert [r.is_fund for r in results] == [True, True, False]
    assert disp.count(SEC_HOST, FUNDS_PATH) == 1


async def test_rt_cs19_el_tope_de_2_mib_corta_en_streaming_con_warning_fijo_sin_cuerpo(caplog):
    marcador = b"CUERPO-HOSTIL-ZZ"
    cuerpo = b'{"data":[[1,"s","c","SMH"]],"pad":"' + marcador * (2 * MIB // len(marcador)) + b'"}'
    assert len(cuerpo) > 2 * MIB
    disp = _server(funds=cuerpo)
    client, _ = make_sec_client(disp)
    seed_companies()
    with caplog.at_level(logging.DEBUG):
        result = await sec.lookup_ticker(client, UA, "SMH")
    assert result == _tl(None, False, False)
    fijo = [r for r in caplog.records if "mapa de fondos supera el tope" in r.getMessage()]
    assert len(fijo) == 1 and fijo[0].levelno == logging.WARNING
    assert marcador.decode() not in caplog.text and UA not in caplog.text
    assert sec._funds_cache == frozenset()


async def test_rt_cs19_un_cuerpo_de_exactamente_2_mib_es_aceptado_por_el_tope():
    base = b'{"data":[[1,"s","c","SMH"]],"pad":"'
    cierre = b'"}'
    cuerpo = base + b"a" * (2 * MIB - len(base) - len(cierre)) + cierre
    assert len(cuerpo) == 2 * MIB
    client, _ = make_sec_client(_server(funds=cuerpo))
    seed_companies()
    assert (await sec.lookup_ticker(client, UA, "SMH")).is_fund is True


async def test_rt_cs19_otros_errores_no_emiten_el_warning_de_tope(caplog):
    client, _ = make_sec_client(_server(funds=httpx.Response(500)))
    seed_companies()
    with caplog.at_level(logging.DEBUG):
        await sec.lookup_ticker(client, UA, "SMH")
    assert "supera el tope" not in caplog.text


async def _medir(client, esperar_error: bool):
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        if esperar_error:
            with pytest.raises(SecEdgarError):
                await sec._refresh_funds(client, UA)
        else:
            await sec._refresh_funds(client, UA)
        return tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()


MEMORIA_REALISTA_MAX = 16 * MIB  # 18.2.2: 27.000 filas (~1,3 MB)
MEMORIA_HOSTIL_MAX = 64 * MIB  # 18.2.2: 2 MiB de `[[],...]`
MEDIDAS: dict[str, int] = {}


async def test_rt_cs19_memoria_realista_27000_filas_pico_hasta_16_mib():
    rng = random.Random(0)
    simbolos: set[str] = set()
    while len(simbolos) < 27_000:
        simbolos.add("".join(rng.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ", k=rng.choice((4, 5)))))
    filas = [
        [rng.randint(1_000, 2_000_000), f"S{rng.randint(0, 10**9 - 1):09d}", f"C{rng.randint(0, 10**9 - 1):09d}", s]
        for s in sorted(simbolos)
    ]
    cuerpo = json.dumps({"fields": ["cik", "seriesId", "classId", "symbol"], "data": filas}).encode()
    assert 1_000_000 < len(cuerpo) < 2 * MIB  # tamano real ~1,3 MB
    del filas
    client, _ = make_sec_client(_server(funds=cuerpo))
    pico = await _medir(client, esperar_error=False)
    MEDIDAS["realista"] = pico
    print(f"\n[tracemalloc] realista 27000 filas ({len(cuerpo)} bytes): pico {pico / MIB:.2f} MiB")
    assert len(sec._funds_cache) == 27_000
    assert pico <= MEMORIA_REALISTA_MAX


async def test_rt_cs19_memoria_hostil_2_mib_de_listas_vacias_pico_hasta_64_mib():
    cabeza, cola = b'{"data":[', b"[]]}"
    n = (2 * MIB - len(cabeza) - len(cola)) // 3
    cuerpo = cabeza + b"[]," * n + cola
    assert len(cuerpo) <= 2 * MIB and len(cuerpo) > 2 * MIB - 3
    client, _ = make_sec_client(_server(funds=cuerpo))
    pico = await _medir(client, esperar_error=True)  # nada valido -> mapa vacio -> error
    MEDIDAS["hostil"] = pico
    print(f"\n[tracemalloc] hostil 2 MiB '[[],...]' ({len(cuerpo)} bytes): pico {pico / MIB:.2f} MiB")
    assert sec._funds_cache == frozenset()
    assert pico <= MEMORIA_HOSTIL_MAX
