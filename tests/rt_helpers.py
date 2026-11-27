"""Helpers de SDD_resolver_ticker_gratuito.md (seccion 8 y 17.7). Todo SINTETICO:
CIK, series y simbolos inventados; nunca una captura real de Finnhub ni de la SEC.

`search_body` imita la forma del swagger de Finnhub `/search`; `mf_body` la de
`company_tickers_mf.json`; `Dispatcher` es un `httpx.MockTransport` por host con
contador de peticiones por host/ruta; `Clock` es el reloj inyectable.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

import httpx

from investbot import sec_edgar_client as sec

UA = "InvestBot test@example.com"
MIB = 1024 * 1024
SEC_HOST = "www.sec.gov"
FUNDS_PATH = "/files/company_tickers_mf.json"
COMPANIES_PATH = "/files/company_tickers.json"


class Clock:
    """Reloj falso: `sleep` solo lo adelanta; nunca duerme de verdad."""

    def __init__(self, t: float = 1000.0) -> None:
        self.t = t
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.t += delay
        await asyncio.sleep(0)


# --- cuerpos sinteticos --------------------------------------------------------


def search_item(symbol: Any, description: Any = "Sintetico SA", type_: Any = "Common Stock") -> dict:
    return {"description": description, "displaySymbol": symbol, "symbol": symbol, "type": type_}


def search_body(items: Iterable[Any], count: Optional[int] = None) -> dict:
    """`{"count", "result"}` de Finnhub `/search`; `count=None` = len(items)."""
    items = list(items)
    return {"count": len(items) if count is None else count, "result": items}


def mf_rows(symbols: Iterable[Any]) -> list[list]:
    """Filas `[cik, seriesId, classId, symbol]` con CIK/series inventados."""
    return [
        [9_000_000 + i, f"S9{i:08d}", f"C9{i:08d}", symbol] for i, symbol in enumerate(symbols)
    ]


def mf_body(symbols: Iterable[Any], fields: bool = True) -> dict:
    """`company_tickers_mf.json` sintetico; `fields=False` omite la clave `fields`."""
    body: dict = {"data": mf_rows(symbols)}
    if fields:
        body = {"fields": ["cik", "seriesId", "classId", "symbol"], **body}
    return body


def company_body(**mapa: int) -> dict:
    """`company_tickers.json` sintetico: `{"0": {"cik_str", "ticker", "title"}}`."""
    return {
        str(i): {"cik_str": cik, "ticker": ticker, "title": f"Sintetica {ticker} SA"}
        for i, (ticker, cik) in enumerate(mapa.items())
    }


def filler_symbols(n: int) -> list[str]:
    """`n` simbolos validos y distintos (`FA000`, `FA001`, ...), todos de <= 6 caracteres."""
    return [f"FA{i:04d}" for i in range(n)]


# --- estado global de la SEC ----------------------------------------------------


def reset_sec_caches() -> None:
    sec._ticker_cik_cache.clear()
    sec._cache_loaded_at = None
    sec._funds_cache = frozenset()
    sec._funds_loaded_at = None


def seed_companies(age_hours: float = 0, **mapa: str) -> None:
    """Mapa de empresas ticker->CIK10 cargado hace `age_hours` (sin red)."""
    sec._ticker_cik_cache.clear()
    sec._ticker_cik_cache.update(mapa)
    sec._cache_loaded_at = datetime.now(timezone.utc) - timedelta(hours=age_hours)


def seed_funds(symbols: Iterable[str], age_hours: float = 0) -> None:
    """Mapa de fondos cargado hace `age_hours` (sin red)."""
    sec._funds_cache = frozenset(symbols)
    sec._funds_loaded_at = datetime.now(timezone.utc) - timedelta(hours=age_hours)


# --- despachador por host ---------------------------------------------------------


class Dispatcher:
    """`handler(request)` de `MockTransport`: `routes[(host, path)]` es una
    `httpx.Response`, un dict (200 JSON), `bytes`, un callable `(request) -> Response`
    o una excepcion (se lanza). Registra cada peticion."""

    def __init__(self, routes: Optional[dict[tuple[str, str], Any]] = None) -> None:
        self.routes: dict[tuple[str, str], Any] = dict(routes or {})
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        route = self.routes.get((request.url.host, request.url.path))
        if route is None:
            return httpx.Response(404)
        if isinstance(route, Exception):
            raise route
        if callable(route):
            return route(request)
        if isinstance(route, httpx.Response):
            return route
        if isinstance(route, (bytes, bytearray)):
            return httpx.Response(200, content=bytes(route))
        return httpx.Response(200, json=route)

    def count(self, host: Optional[str] = None, path: Optional[str] = None) -> int:
        return sum(
            1
            for r in self.requests
            if (host is None or r.url.host == host) and (path is None or r.url.path == path)
        )


def make_sec_client(
    dispatcher: Callable[[httpx.Request], httpx.Response], clock: Optional[Clock] = None
) -> tuple[httpx.AsyncClient, Clock]:
    """Cliente httpx sobre el despachador, con `SecGate` de reloj inyectable."""
    clock = clock or Clock()
    client = httpx.AsyncClient(transport=httpx.MockTransport(dispatcher), follow_redirects=False)
    sec.install_gate(client, now=clock.now, sleep=clock.sleep)
    return client, clock


# --- Finnhub (R2) -------------------------------------------------------------------

FH_HOST = "finnhub.io"
SEARCH_PATH = "/api/v1/search"
FH_KEY = "CANARY-RT-FH-KEY-0123456789"
QUERY_MARKER = "zqmarkerq9"  # marcador unico: no debe aparecer en ningun log


def make_finnhub_client(
    handler: Callable[[httpx.Request], httpx.Response],
    clock: Optional[Clock] = None,
    *,
    rate_per_minute: int = 50,
    client_cls: type = httpx.AsyncClient,
) -> tuple[httpx.AsyncClient, Clock]:
    """Cliente httpx sobre `handler` con `FinnhubGate` de reloj inyectable."""
    from investbot import finnhub_client as fh

    clock = clock or Clock()
    client = client_cls(transport=httpx.MockTransport(handler), follow_redirects=False)
    fh.install_gate(client, now=clock.now, sleep=clock.sleep, rate_per_minute=rate_per_minute)
    return client, clock


class ChunkStream(httpx.AsyncByteStream):
    """Cuerpo en trozos que cuenta cuantos bytes se ENTREGARON al cliente y si se
    cerro. `after` (opcional) es una excepcion que se lanza tras los trozos;
    `delay` hace dormir (real) entre trozos; `endless` repite el ultimo trozo."""

    def __init__(
        self,
        chunks: Iterable[bytes],
        *,
        after: Optional[Exception] = None,
        delay: float = 0.0,
        endless: bool = False,
    ) -> None:
        self.chunks = list(chunks)
        self.after = after
        self.delay = delay
        self.endless = endless
        self.delivered = 0
        self.closed = False

    async def __aiter__(self):
        i = 0
        while True:
            if i >= len(self.chunks):
                if not self.endless:
                    break
                i = len(self.chunks) - 1
            if self.delay:
                await asyncio.sleep(self.delay)
            chunk = self.chunks[i]
            self.delivered += len(chunk)
            yield chunk
            i += 1
        if self.after is not None:
            raise self.after

    async def aclose(self) -> None:
        self.closed = True


def split(data: bytes, size: int = 1024) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


def padded_json(total: int, **base: Any) -> bytes:
    """JSON valido de EXACTAMENTE `total` bytes (`{"result": [], "pad": "xxx"}`)."""
    import json

    body = {"count": 0, "result": [], **base}
    head = len(json.dumps({**body, "pad": ""}).encode())
    assert total >= head
    return json.dumps({**body, "pad": "x" * (total - head)}).encode()
