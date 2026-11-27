"""R2 de SDD_resolver_ticker_gratuito.md: `MarketDataService.fetch(blocks=...)`.

El parametro opcional limita que bloques se piden (la ficha de fondos no necesita
el VIX); sin el, el comportamiento es el de siempre. Sin red real, datos sinteticos.
"""

from __future__ import annotations

import httpx
import pytest

from investbot import finnhub_client as fh
from investbot import market_data as md

from .fdg_f2a_helpers import KEY, ROUTES, Clock
from .test_fdg_f2a_market_data import FRED_KEY, Router


def make_service(router, fallbacks=None):
    clock = Clock()
    finnhub_http = httpx.AsyncClient(transport=httpx.MockTransport(router))
    fh.install_gate(finnhub_http, now=clock.now, sleep=clock.sleep, wall=clock.wall)
    fred_http = httpx.AsyncClient(transport=httpx.MockTransport(router))
    return md.MarketDataService(
        finnhub_http=finnhub_http,
        finnhub_api_key=KEY,
        fred_http=fred_http,
        fred_api_key=FRED_KEY,
        fmp_fallbacks=fallbacks,
        wall=clock.wall,
    )


def paths(router):
    return [(r.url.host, r.url.path) for r in router.requests]


async def test_blocks_por_defecto_pide_los_cuatro_bloques():
    for kwargs in ({}, {"blocks": None}, {"blocks": md.BLOCK_NAMES}):
        router = Router()
        snap = await make_service(router).fetch("SYNT", **kwargs)
        assert [b.source for b in (snap.quote, snap.profile, snap.metrics)] == ["finnhub"] * 3
        assert [p for _, p in paths(router)] == [
            "/api/v1/quote", "/api/v1/stock/profile2", "/api/v1/stock/metric",
            "/fred/series/observations",
        ]


async def test_blocks_limita_las_peticiones_a_los_bloques_pedidos():
    router = Router()
    snap = await make_service(router).fetch("SYNT", blocks=("quote", "metrics"))
    assert [p for _, p in paths(router)] == ["/api/v1/quote", "/api/v1/stock/metric"]
    assert snap.quote.source == "finnhub" and snap.metrics.source == "finnhub"
    for skipped in (snap.profile, snap.vix):  # N/D sin codigos: no se pidio
        assert (skipped.source, skipped.data, skipped.codes) == (None, None, ())
    assert snap.provenance() == {"quote": "finnhub", "profile": None, "metrics": "finnhub", "vix": None}
    assert snap.fallback_codes() == ()


async def test_blocks_sin_vix_no_toca_fred_y_sin_quote_el_perfil_no_recibe_precio():
    router = Router(finnhub=lambda r: httpx.Response(200, json=ROUTES[r.url.path]()))
    service = make_service(router)
    snap = await service.fetch("SYNT", blocks={"profile"})
    assert paths(router) == [("finnhub.io", "/api/v1/stock/profile2")]
    assert snap.profile.data["marketCap"] is not None and snap.profile.data["marketCapCode"] is None
    assert snap.quote.data is None and snap.metrics.data is None and snap.vix.data is None


async def test_blocks_vacio_no_hace_ninguna_peticion():
    router = Router()
    snap = await make_service(router).fetch("SYNT", blocks=())
    assert router.requests == []
    assert snap.provenance() == {"quote": None, "profile": None, "metrics": None, "vix": None}


@pytest.mark.parametrize("blocks", [("nope",), ("quote", "VIX"), "quote", ["quote", 5]])
async def test_blocks_fuera_del_enum_es_error_de_programacion(blocks):
    router = Router()
    with pytest.raises(ValueError):
        await make_service(router).fetch("SYNT", blocks=blocks)
    assert router.requests == []


async def test_blocks_no_pedido_no_usa_su_respaldo_fmp():
    llamadas = []

    async def fmp(symbol):
        llamadas.append(symbol)
        return {"price": 1.0}

    router = Router(finnhub=lambda r: httpx.Response(500, json={}))
    service = make_service(router, {"quote": fmp, "profile": fmp, "metrics": fmp})
    snap = await service.fetch("SYNT", blocks=("quote",))
    assert llamadas == ["SYNT"] and snap.quote.source == "fmp"
    assert snap.profile.codes == () and snap.metrics.codes == ()
