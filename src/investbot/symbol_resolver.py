"""Resolucion ticker/nombre con fuentes gratuitas (SDD_resolver_ticker_gratuito.md).

Fase R1: funciones puras y sin red (clasificacion de la consulta,
canonicalizacion de simbolos, botones y seleccion sobre candidatos). Fase R3a: la
clase `SymbolResolver` (cadena forma -> SEC empresas -> SEC fondos -> Finnhub
`/search` -> FMP, `Resolution`, `kind_of` y cachés de instancia), sin tocar handlers.

Este modulo NO importa `query_handler` (lo importara el): el regex de simbolos
de `callback_data` se replica aqui y un test fija que es identico al de HEAD.
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Iterable, Optional

import httpx

from investbot import fmp_client, finnhub_client, sec_edgar_client
from investbot.finnhub_client import FUND_TYPES, _clean_text
from investbot.sec_edgar_client import TickerLookup, _normalize_ticker

logger = logging.getLogger(__name__)

MAX_SEARCH_QUERY_CHARS = 60
MIN_SEARCH_QUERY_CHARS = 2
MAX_BUTTONS = 5
MAX_BUTTON_LABEL_CHARS = 60
FUND_LABEL_SUFFIX = " (ETF/fondo)"

# Identico a `query_handler._TICKER_CALLBACK_RE` (un test lo fija).
CALLBACK_SYMBOL_RE = re.compile(r"^[A-Za-z0-9.\-]{1,10}$")

_NAME_EXTRA_CHARS = frozenset(" .,&'-")
# Q-M1: comillas tipograficas y guiones Unicode, antes del NFKC.
_PUNCT_MAP = {0x2018: "'", 0x2019: "'", **{cp: "-" for cp in range(0x2010, 0x2016)}}
_MULTI_SPACE_RE = re.compile(r" +")


class QueryShape(str, Enum):
    TICKER = "TICKER"
    NAME = "NAME"
    INVALID = "INVALID"


@dataclass(frozen=True)
class Classification:
    shape: QueryShape
    symbol: Optional[str]  # TICKER: forma canonica con guion (`BRK-B`); si no, None
    q: Optional[str]  # TICKER: el texto normalizado; NAME: NFKC colapsado; INVALID: None


_INVALID = Classification(QueryShape.INVALID, None, None)


def classify_query(normalized: str) -> Classification:
    """Clasifica el texto YA normalizado por `query_handler.normalize_query`
    (18.2.2). Pura y sin red. No recorta ni colapsa espacios que no sean ' ':
    un control restante (p. ej. `"AAPL\\n"` llamado directo) es INVALID."""
    symbol = _normalize_ticker(normalized)  # isascii() antes de upper(), fullmatch
    if symbol is not None:
        return Classification(QueryShape.TICKER, symbol, normalized)
    text = unicodedata.normalize("NFKC", normalized.translate(_PUNCT_MAP))
    text = _MULTI_SPACE_RE.sub(" ", text).strip(" ")
    if not MIN_SEARCH_QUERY_CHARS <= len(text) <= MAX_SEARCH_QUERY_CHARS:
        return _INVALID
    has_alnum = False
    for ch in text:
        major = unicodedata.category(ch)[0]
        if major in "LN":
            has_alnum = True
        elif ch not in _NAME_EXTRA_CHARS:
            return _INVALID
    if not has_alnum:
        return _INVALID
    return Classification(QueryShape.NAME, None, text)


def canon_symbol(symbol: Any) -> Optional[str]:
    """Forma canonica interna (con guion, mayusculas) de un simbolo de SEC o
    Finnhub; `None` si no es `str` o no pasa el regex de `callback_data`."""
    if not isinstance(symbol, str) or not CALLBACK_SYMBOL_RE.fullmatch(symbol):
        return None
    return symbol.upper().replace(".", "-")


def build_button(symbol: Any, name: Any, kind: str) -> Optional[tuple[str, str]]:
    """(etiqueta, callback_data) unica para SEC, Finnhub y FMP; `None` si el
    simbolo no es valido. Etiqueta de texto plano, <= 60 caracteres incluyendo
    el sufijo de fondo, nunca vacia ni con "None"."""
    if not isinstance(symbol, str) or not CALLBACK_SYMBOL_RE.fullmatch(symbol):
        return None
    suffix = FUND_LABEL_SUFFIX if kind == "fund" else ""
    label = symbol
    clean = _clean_text(name)
    if clean is not None:
        room = MAX_BUTTON_LABEL_CHARS - len(symbol) - len(" — ") - len(suffix)
        label = f"{symbol} — {clean[:room].rstrip()}"  # `clean` no empieza con espacio
    return label + suffix, f"tk:{symbol}"


@dataclass(frozen=True)
class Candidate:
    symbol: str
    name: Optional[str]
    kind: str  # company | fund | unknown
    source: str  # sec | finnhub | fmp


@dataclass(frozen=True)
class Selection:
    status: str  # resolved | choices | none
    candidates: tuple[Candidate, ...]  # resolved: 1; choices: 2..5; none: ()


_NONE = Selection("none", ())


def _decide(candidates: list[Candidate], exact: Optional[Candidate]) -> Selection:
    if exact is not None:
        return Selection("resolved", (exact,))
    if len(candidates) == 1:
        return Selection("resolved", (candidates[0],))
    if not candidates:
        return _NONE
    return Selection("choices", tuple(candidates[:MAX_BUTTONS]))


def select_fmp(matches: Iterable[Any], normalized: str) -> Selection:
    """Regla de HEAD para FMP: exacta (`symbol.upper() == normalized.upper()`,
    sin equivalencia `.`<->`-` ni canonicalizar), luego unica, ninguna, varias.
    Antes se descartan los candidatos cuyo `symbol` no sea `str` o no pase el
    regex de `callback_data` (C-8)."""
    candidates = [
        Candidate(m["symbol"], _clean_text(m.get("name")), "unknown", "fmp")
        for m in matches
        if isinstance(m, dict)
        and isinstance(m.get("symbol"), str)
        and CALLBACK_SYMBOL_RE.fullmatch(m["symbol"])
    ]
    target = normalized.upper()
    exact = next((c for c in candidates if c.symbol.upper() == target), None)
    return _decide(candidates, exact)


def select_search(candidates: Iterable[Candidate], query: str) -> Selection:
    """Seleccion sobre resultados de Finnhub (o cualquier fuente con simbolos
    `.`/`-` equivalentes): canonicaliza, descarta invalidos, dedupe por simbolo
    canonico conservando el orden; la exacta gana aunque haya mas; un unico
    resultado se resuelve; 2+ sin exacta -> `choices` con los 5 primeros."""
    seen: dict[str, Candidate] = {}
    for c in candidates:
        canon = canon_symbol(c.symbol)
        if canon is not None and canon not in seen:
            seen[canon] = Candidate(canon, c.name, c.kind, c.source)
    return _decide(list(seen.values()), seen.get(canon_symbol(query)))


def select_sec(symbol: str, lookup: TickerLookup) -> Optional[Candidate]:
    """Candidato desde `sec_edgar_client.lookup_ticker`: con CIK -> empresa; sin
    CIK y en el mapa de fondos -> fondo (sin nombre); si no, `None`."""
    canon = canon_symbol(symbol)
    if canon is None:
        return None
    if lookup.cik is not None:
        return Candidate(canon, None, "company", "sec")
    if lookup.is_fund:
        return Candidate(canon, None, "fund", "sec")
    return None


# --- R3a: SymbolResolver --------------------------------------------------------

SEARCH_CACHE_MAX = 128
SEARCH_TTL_FOUND = 600.0  # segundos, con candidatos
SEARCH_TTL_EMPTY = 120.0  # segundos, vacio valido ({"count": 0, "result": []})
KIND_CACHE_MAX = 256
KIND_TTL = 24 * 3600.0
KIND_NAME_MAX_CHARS = 100

NOTE_FINNHUB_DOWN = "finnhub_no_disponible"
NOTE_FINNHUB_EMPTY = "finnhub_sin_resultados"
NOTE_FMP_LIMITADO = "fmp_limitado"


@dataclass(frozen=True)
class Resolution:
    status: str  # resolved | choices | none | error
    candidates: tuple[Candidate, ...] = ()  # resolved: 1; choices: 2..5
    source: Optional[str] = None  # sec | finnhub | fmp | None
    message: Optional[str] = None  # status=error: str(FMPError) literal
    notes: tuple[str, ...] = ()  # codigos cerrados: NOTE_*


class SymbolResolver:
    """Cadena D-RT-1: forma -> SEC empresas -> SEC fondos -> Finnhub `/search` ->
    FMP. Cada paso se omite si su proveedor no esta configurado; sin SEC ni
    Finnhub el comportamiento es el de HEAD (solo FMP). Las cachés son atributos
    de INSTANCIA (nunca globales de modulo) y viven solo en memoria."""

    def __init__(
        self,
        *,
        fmp_http: httpx.AsyncClient,
        fmp_api_key: str,
        finnhub_http: Optional[httpx.AsyncClient] = None,
        finnhub_api_key: Optional[str] = None,
        sec_http: Optional[httpx.AsyncClient] = None,
        sec_user_agent: Optional[str] = None,
        finnhub_search: bool = True,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fmp_http = fmp_http
        self._fmp_api_key = fmp_api_key
        self._finnhub_http = finnhub_http
        self._finnhub_api_key = finnhub_api_key
        self._sec_http = sec_http
        self._sec_user_agent = sec_user_agent
        self._sec_on = sec_http is not None and bool(sec_user_agent)
        self._finnhub_on = finnhub_search and finnhub_http is not None and bool(finnhub_api_key)
        self._now = now
        # clave -> (vence, candidatos)
        self._search_cache: OrderedDict[str, tuple[float, tuple[Candidate, ...]]] = OrderedDict()
        # simbolo canonico -> (vence, kind, name)
        self._kinds: OrderedDict[str, tuple[float, str, Optional[str]]] = OrderedDict()
        # simbolo canonico -> origen del kind ("sec", "finnhub", ...); misma vida que `_kinds`
        self._kind_origin: dict[str, str] = {}

    def __repr__(self) -> str:  # nunca muestra claves ni User-Agent
        return f"SymbolResolver(sec={self._sec_on}, finnhub_search={self._finnhub_on})"

    async def resolve(self, query: str) -> Resolution:
        """`query` es el texto YA normalizado por `query_handler.normalize_query`.
        Un INFO por resolucion con enums y enteros; nunca el texto, cuerpos ni claves."""
        cls = classify_query(query)
        result = await self._chain(query, cls)
        logger.info(
            "resolver shape=%s source=%s status=%s n=%d",
            cls.shape.value,
            result.source or "none",
            result.status,
            len(result.candidates),
        )
        return result

    async def kind_of(self, symbol: str) -> str:
        """`company` | `fund` | `unknown`. Cache de instancia (256, TTL 24 h); si falta,
        `lookup_ticker` (sin red si los mapas SEC ya estan cargados); si nada lo
        sabe, `unknown`."""
        canon = canon_symbol(symbol)
        if canon is None:
            return "unknown"
        entry = self._kinds.get(canon)
        if entry is not None:
            if self._now() < entry[0]:
                return entry[1]
            del self._kinds[canon]
            self._kind_origin.pop(canon, None)
        if self._sec_on:
            found = select_sec(
                canon,
                await sec_edgar_client.lookup_ticker(self._sec_http, self._sec_user_agent, canon),
            )
            if found is not None:
                self._remember(found)
                return found.kind
        return "unknown"

    def name_of(self, symbol: str) -> Optional[str]:
        """Nombre cacheado por `kind_of`/`resolve` (<= 100 caracteres) o `None`.
        Solo lectura de cache: sin red, sin tocar el LRU ni el TTL de la entrada."""
        canon = canon_symbol(symbol)
        entry = None if canon is None else self._kinds.get(canon)
        if entry is None or self._now() >= entry[0]:
            return None
        return entry[2]

    # -- internos --------------------------------------------------------------

    def _remember(self, candidate: Candidate) -> None:
        """Solo con evidencia (company|fund): un `unknown` forzaria un resultado
        sin consultar la SEC cuando luego llegue un `tk:`."""
        if candidate.kind == "unknown":
            return
        current = self._kinds.get(candidate.symbol)
        if (
            current is not None
            and self._now() < current[0]
            and self._kind_origin.get(candidate.symbol) == "sec"
            and candidate.source != "sec"
        ):
            return  # la SEC vigente no la pisa otro origen (D-SB-2)
        name = None if candidate.name is None else candidate.name[:KIND_NAME_MAX_CHARS]
        self._kinds.pop(candidate.symbol, None)
        self._kinds[candidate.symbol] = (self._now() + KIND_TTL, candidate.kind, name)
        self._kind_origin[candidate.symbol] = candidate.source
        while len(self._kinds) > KIND_CACHE_MAX:
            evicted, _ = self._kinds.popitem(last=False)
            self._kind_origin.pop(evicted, None)

    async def _search(self, q: str) -> Optional[tuple[Candidate, ...]]:
        """Paso Finnhub. `None` = degradacion (no se cachea); `()` = corrio bien, sin resultados."""
        key = q.casefold()
        hit = self._search_cache.get(key)
        if hit is not None:
            if self._now() < hit[0]:
                return hit[1]
            del self._search_cache[key]
        reply = await finnhub_client.search_symbols(
            self._finnhub_http,
            self._finnhub_api_key,
            q,
            budget=finnhub_client.gate_for(self._finnhub_http).new_budget(),
        )
        if reply.data is None:
            return None
        found = tuple(
            Candidate(
                r["symbol"],
                r["description"],
                "fund" if (r["type"] or "").casefold() in FUND_TYPES else "unknown",
                "finnhub",
            )
            for r in reply.data["results"]
        )
        ttl = SEARCH_TTL_FOUND if found else SEARCH_TTL_EMPTY
        self._search_cache[key] = (self._now() + ttl, found)
        while len(self._search_cache) > SEARCH_CACHE_MAX:
            self._search_cache.popitem(last=False)
        return found

    async def _chain(self, query: str, cls: Classification) -> Resolution:
        notes: list[str] = []
        if cls.shape is QueryShape.TICKER and self._sec_on:
            local = select_sec(
                cls.symbol,
                await sec_edgar_client.lookup_ticker(
                    self._sec_http, self._sec_user_agent, cls.symbol
                ),
            )
            if local is not None:
                self._remember(local)
                return Resolution("resolved", (local,), "sec")
        if cls.shape is not QueryShape.INVALID and self._finnhub_on:
            found = await self._search(cls.q)
            if found is None:
                notes.append(NOTE_FINNHUB_DOWN)
            else:
                chosen = select_search(found, cls.q)
                if chosen.status != "none":
                    for candidate in chosen.candidates:
                        self._remember(candidate)
                    return Resolution(chosen.status, chosen.candidates, "finnhub")
                notes.append(NOTE_FINNHUB_EMPTY)
        try:
            # Verbatim de HEAD: 3 posicionales, `fmp_client` por atributo de modulo.
            matches = await fmp_client.search_company(
                self._fmp_http, self._fmp_api_key, query
            )
        except fmp_client.FMPError as exc:
            if isinstance(exc, (fmp_client.FMPSymbolPremiumError, fmp_client.FMPQuotaError)):
                # S4c: busqueda limitada — NOTE_FINNHUB_EMPTY gana; si no, despachar por forma.
                if NOTE_FINNHUB_EMPTY in notes:
                    return Resolution("none", (), None, None, (NOTE_FINNHUB_EMPTY,))
                if cls.shape is QueryShape.TICKER:
                    return Resolution(
                        "resolved",
                        (Candidate(cls.symbol, None, "unknown", "form"),),
                        "form",
                        notes=(NOTE_FMP_LIMITADO,),
                    )
                # NAME o INVALID
                return Resolution("none", (), None, None, (NOTE_FMP_LIMITADO,))
            return Resolution("error", message=str(exc), notes=tuple(notes))
        chosen = select_fmp(matches, query)
        return Resolution(
            chosen.status,
            chosen.candidates,
            "fmp" if chosen.candidates else None,
            notes=tuple(notes),
        )
