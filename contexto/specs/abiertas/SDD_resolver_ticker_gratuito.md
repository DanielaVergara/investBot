
# Spec: Resolver ticker/nombre con fuentes gratuitas (SEC → Finnhub /search → FMP) y ficha honesta para ETFs/fondos [Iter-1]

**Rol:** `architect` (spec base). **Destino:** `contexto/specs/abiertas/SDD_resolver_ticker_gratuito.md`
**Pipeline:** BMAD + SDD + Ralph Loop. **Siguiente paso:** `security` (sección 5), `qa` (secciones 6 a 8), luego `implementer` por fases (sección 7). No hay `frontend`: lo visible son mensajes de texto y botones inline ya existentes.
**Relación con la spec anterior:** realiza **CA-31** (y la parte de código de CA-32) de `SDD_fuentes_datos_gratuitas.md` (4.9, 15.6, 16), que quedaron diferidas hasta decisión humana. La usuaria ahora lo pidió por escrito ("mirar otro proveedor gratuito para buscar"). Esa decisión se registra aquí como **D-RT-0**. Las condiciones de la sección 16 siguen vigentes: opt-in por `FINNHUB_API_KEY`, sin persistencia (solo memoria con TTL), fixtures sintéticos (nunca una captura real commiteada), kill-switch por 401/402/403/429, uso personal/familiar.
**Línea base medida hoy (2026-11-14):** `HEAD` real = `0840940` ("feat: improve button"), padre `9b81d3b` ("fuentes"). `git status --short` vacío. Suite reportada por la usuaria: 4294 passed, 4 skipped (no corrida por esta spec: solo lectura).
**Invariantes (no se tocan):** nunca inventar datos; `None` ≠ 0; guards de Gemini intactos; payloads a Gemini = lista cerrada (nada nuevo); sin dependencias nuevas; `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile` sin diff.

---

## 0. Resumen ejecutivo

- **Qué falla hoy con SMH (verificado leyendo el código):** (1) la resolución usa solo FMP (`/search-symbol`); (2) aun si resolviera, el análisis completo no aplica a un ETF: sin CIK en EDGAR cae a `FmpProvider`, su fallback anual lanza `FMPError` (402 "símbolo premium") y el usuario ve el texto engañoso de `fmp_client.py:113-117`. Con ETFs que FMP no rechaza el resultado sería el aborto genérico `query_handler.py:343` ("No pude obtener suficientes datos…"). Ninguno de los dos mensajes es honesto: el instrumento no tiene estados financieros.
- **Diseño recomendado:**
  - (A) Resolver con cadena local-first: validación de forma → SEC `company_tickers.json` exacto → SEC `company_tickers_mf.json` exacto (fondos/ETFs; **contiene SMH, verificado**) → Finnhub `/search` (opt-in, mismo gate/breaker/presupuesto) → FMP `/search-symbol` como último respaldo.
  - (B) Clasificación `company | fund | unknown` por candidato.
  - (C) Rama "ficha de ETF/fondo": precio, rango de 52 semanas y beta desde Finnhub (respaldo FMP), con aviso fijo de que estados, Valor Justo, ratios y pilares no aplican. Sin Gemini, sin botones de escenario/ventana, sin llamadas a estados.
- **Sin romper nada:** sin `SymbolResolver` configurado (default), `handle_text` llama exactamente `fmp_client.search_company(clients.fmp_http, clients.fmp_api_key, normalized)`. Parámetros nuevos son keyword con default.
- **Alternativa descubierta (no incluida en Iter-1, ver P-RT-1):** el directorio público de Nasdaq Trader (`nasdaqtraded.txt`, sin key) trae nombre + bandera `ETF=Y/N` y contiene SMH (verificado). Sería la mejor fuente para búsqueda por nombre sin red de pago si la captura de Finnhub `/search` decepciona.

---

## 1. Investigación (hecha 2026-11-14; todo lo no confirmado está marcado NO VERIFICADO)

### 1.1 Finnhub `GET /search` (swagger oficial descargado: https://finnhub.io/static/swagger.json, 590.688 bytes)

| Dato | Estado | Detalle |
|---|---|---|
| Existe y su contrato | VERIFICADO (swagger) | `operationId: symbol-search`, título "Global Stocks Search". Descripción: "Search for best-matching symbols based on your query. You can input anything from symbol, security's name to ISIN and Cusip." |
| Parámetros | VERIFICADO (swagger) | `q` (obligatorio, "symbol, name, isin, or cusip"), `exchange` (opcional, "Exchange limit"). Los ejemplos oficiales usan `/search?q=apple&exchange=US`. |
| Forma de respuesta | VERIFICADO (swagger) | `{"count": int, "result": [{"description","displaySymbol","symbol","type"}]}` |
| Marca premium | VERIFICADO (swagger) | Sin marca (`premium: null`, `freeTier: null`, igual que `/stock/symbol`). **Que sea gratis en la práctica: NO VERIFICADO** hasta la captura de la usuaria. |
| Ruido de la búsqueda sin filtro | VERIFICADO (sample del swagger) | La muestra de "apple" devuelve `AAPL`, `AAPL.SW`, `APC.BE`, `APC.DE`: duplicados en bolsas extranjeras. Por eso el diseño pasa `exchange=US`. |
| Autenticación por header | La doc oficial acepta `X-Finnhub-Token` (VERIFICADO en la spec anterior 1.2); el swagger lista `token` como query param. El código ya usa el header. Confirmación con la API real: NO VERIFICADO (H-5 anterior, hoy H-RT-1). |
| Valores del campo `type` para ETFs | **NO VERIFICADO.** La muestra oficial solo trae "Common Stock". `/stock/symbol` documenta `securityType` "used by OpenFigi standard"; los valores esperables ("ETP", "Closed-End Fund", "Open-End Fund", "Mutual Fund", "REIT", "ADR", "Preferred", "Unit", "Right", "Warrant") son una inferencia, no una cita. Diseño tolerante: ver 4.3. |
| ¿`exchange=US` incluye SMH (Nasdaq)? ¿cuántos resultados máximo? | NO VERIFICADO (no hay tope documentado; el código impone el suyo) |
| Límites | 30 llamadas/s de cualquier plan (doc oficial); 60/min del plan gratuito NO VERIFICADO en doc oficial (el bucket del bot es 50/min, `finnhub_client.RATE_PER_MINUTE`). |
| Términos | Uso estrictamente personal; no redistribuir "data or derived results". Ya aceptado para este bot (sección 16 de la spec anterior). `/search` devuelve metadatos (símbolo, nombre, tipo); el bot solo los guarda en memoria con TTL de 24 h (4.4). |

### 1.2 SEC EDGAR: archivos de tickers (leídos con WebFetch; `curl` sin User-Agent declarado da 403, como era de esperar)

Nota de método: WebFetch resume cada tramo con un modelo; los números y filas citados son lo que devolvió. La usuaria los reconfirma con su UA real (H-RT-1).

| Archivo | Estructura observada | ¿Tiene SMH? | Otros hallazgos |
|---|---|---|---|
| `company_tickers.json` (ya usado; CS-14) | dict `{"0": {cik_str, ticker, title}, ...}` (spec anterior) | No visible en el primer tramo; **NO VERIFICADO del todo** (esperable: un ETF 1940-Act no presenta 10-K) | Mapa ticker→CIK ya cargado y validado. |
| `company_tickers_exchange.json` (~522 mil caracteres) | `{"data":[[cik, nombre, ticker, bolsa], ...]}`; el tool no mostró una clave `fields` (NO VERIFICADO si existe) | **No encontrado** en la lectura por tramos (lectura parcial: NO VERIFICADO con certeza) | Sí contiene `[884394,"SPDR S&P 500 ETF TRUST","SPY","NYSE"]` y `[1222333,"SPDR GOLD TRUST","GLD","NYSE"]`; no se halló QQQ ni VOO. Cobertura de ETFs: parcial e inconsistente. |
| `company_tickers_mf.json` (~1,24 millones de caracteres) | `{"data":[[cik, seriesId, classId, ticker], ...]}`, 4 columnas posicionales, **sin nombre ni tipo** | **SÍ: `[1137360,"S000034411","C000105869","SMH"]`** (CIK 1137360 = trust de VanEck; ahí también están GDX, SMHX, SMHC, etc.). También VOO y VGT. | Orden por CIK. Es la mejor señal gratuita de "este ticker es un fondo/ETF/clase de fondo mutuo". No da nombre. |

### 1.3 Otras alternativas gratuitas evaluadas

| Fuente | Hallazgo | Veredicto |
|---|---|---|
| Nasdaq Trader `https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt` | Archivo de texto con `|`, ~1,0 millón de caracteres, sin key. Columnas (cabecera leída): `Nasdaq Traded|Symbol|Security Name|Listing Exchange|Market Category|ETF|Round Lot Size|Test Issue|Financial Status|CQS Symbol|NASDAQ Symbol|NextShares`. **Fila verificada: `Y|SMH|VanEck Semiconductor ETF|Q|G|Y|40|N|N||SMH|N`**: nombre completo, bolsa y `ETF=Y`. Términos de uso: **NO VERIFICADO** (solo se vieron enlaces "Copyright/Disclaimer"). Host nuevo (`www.nasdaqtrader.com`): obliga a ampliar la lista cerrada de hosts (CS-1). | **Recomendada para Iter-2** si Finnhub `/search` no rinde (P-RT-1). No entra en Iter-1: host nuevo, términos sin leer, parser nuevo. |
| Finnhub `/stock/symbol?exchange=US` | Lista completa descargable (campos `symbol`, `description`, `type`, `mic`, `figi`...); sin marca premium en el swagger. Tamaño NO VERIFICADO. | Descartada para Iter-1: descarga masiva de tamaño desconocido y mayor exposición a los términos de redistribución. |
| FMP `/search-symbol` (hoy) | Funciona en el plan gratuito para buscar, pero el análisis posterior de ETFs devuelve 402 "símbolo premium". | Se conserva como último respaldo. |
| Yahoo no oficial, scraping | Fuera de alcance (`contexto/referencia/evaluacion_scraping_datos_financieros.md`, ya descartado). | No. |

---

## 2. Estado actual (leído del código)

- `src/investbot/fmp_client.py:113-117`: texto del 402 "símbolo premium" ("El ticker X no está disponible en el plan gratuito de FMP para esta consulta. Prueba con otro ticker."). `:129-139` `search_company(client, api_key, query, limit=10)` usa `params=` (sin f-strings).
- `src/investbot/query_handler.py:1001-1031` (`handle_text`): `fmp_client.search_company(clients.fmp_http, clients.fmp_api_key, normalized)`; `FMPError` → `reply_text(str(exc))`; selección: coincidencia exacta de `symbol` (comparado en mayúsculas) → única → ninguna (`NO_MATCHES_MSG`, l.52) → varias (botones `tk:` de `matches[:5]`, etiqueta `"{symbol} — {name}"`, texto "Encontré varias coincidencias, elegí una:", sin `parse_mode`). Luego `_ask_escenario` (l.1036).
- `query_handler.py:1038-1064` (`handle_disambiguation`, `tk:`): valida con `_TICKER_CALLBACK_RE` (l.97, `^[A-Za-z0-9.\-]{1,10}$`) y encadena a `_ask_escenario`. Estado stateless: todo viaja en `callback_data`.
- `query_handler.py:279-307`: con `clients.market_data` (Finnhub) cotización/perfil/beta/52 sem. salen de Finnhub con respaldo FMP por bloque; sin él, `fmp_client.get_quote/get_profile`. `:315-328` fundamentales por cadena EDGAR→FMP. `:342-343`: si falta quote/profile/estados devuelve "No pude obtener suficientes datos de {ticker}…".
- `query_handler.py:1138-1186` (`_run_analysis`): rate limit propio, mensaje de carga, `fetch_and_analyze_parts`, `except (FMPError, TreasuryError)` → `str(exc)` (aquí aterriza el 402 de SMH), `ai_rewrite`, botones `xp:`.
- **Causa raíz del caso SMH:** `src/investbot/fmp_provider.py:44` (`annual_income = await fmp_client.get_income_statement(...)` sin `try/except`, a diferencia de la llamada trimestral de arriba) → `FMPError` → `src/investbot/fundamentals.py:214` (`raise last_exc`) → `_run_analysis`. EDGAR no cubre SMH (sin CIK en `company_tickers.json`).
- `src/investbot/advanced_command.py:69-73` (`NOT_APPLICABLE_MSG`), `:99-112` (`_is_etf_or_fund`, `isEtf`/`isFund`/`isActivelyTrading`, campos de FMP no verificados), `:522-524` y `:551-553` (rechazo). Con `market_data` activo, el perfil de un ETF puede quedar N/D y el usuario recibe `NOT_FOUND_MSG` ("No encontré esa empresa"): mensaje incorrecto para un ETF.
- `src/investbot/finnhub_client.py`: `_SYMBOL_RE` (l.182, `[A-Z0-9]{1,6}([.-][A-Z0-9]{1,2})?`), `_clean_text` (l.343, quita categorías `C*`, acota a 100), `_guarded_get` (l.352-422: opt-in por key válida, presupuesto, breaker, tasa, header `X-Finnhub-Token`, `follow_redirects=False`, **sin tope de bytes**: usa `client.get` + `response.json()`), `get_quote/get_profile2/get_metric` (l.425-526).
- `src/investbot/sec_edgar_client.py`: `TICKERS_URL` (l.37), `_MAX_BYTES_TICKERS = 2 MiB` (l.47), caché global del mapa (l.84-85), `_normalize_ticker` (l.223), `_validate_map` (l.354), `_ensure_ticker_cache` (l.398), `get_cik_for_ticker` (l.420); `_get_json` (l.308) con gate/breaker/parseo en hilo.
- `src/investbot/market_data.py:372-415` `fetch(...)`: pide siempre quote, profile, metrics y VIX.
- `src/investbot/bot.py:147-190`: construcción de `Clients`; `finnhub_http` y `sec_edgar_http` compartidos.
- `src/investbot/summary.py:39-95`: `_escape_markdown_legacy` y `sanitize_third_party_name` (control, tope 100, escape Markdown legado).
- Hallazgos laterales (no se corrigen salvo indicación): (1) los símbolos que vienen de FMP no se validan antes de ir a `callback_data` (l.1018-1025); (2) `handle_text` y `_run_analysis` consumen ambos el rate limiter por chat (comportamiento existente); (3) el README documenta 1 llamada FMP por consulta para el search.

---

## 3. Estado objetivo

```mermaid
flowchart TD
  Q[texto del usuario] --> N[normalize_query: strip + colapsar, max 100]
  N --> C{classify_query}
  C -->|invalida para proveedores nuevos| F[FMP /search-symbol como hoy]
  C -->|forma ticker| L1[SEC company_tickers exacto, 0 llamadas]
  L1 -->|hit| RC[resolved company]
  L1 -->|miss| L2[SEC company_tickers_mf exacto]
  L2 -->|hit y no esta en company| RF[resolved fund]
  L2 -->|miss| S
  C -->|forma nombre| S[Finnhub /search q + exchange=US, gate+breaker+presupuesto]
  S -->|1 resultado o exacto| R1[resolved]
  S -->|varios| CH[choices: 5 botones tk:]
  S -->|0 o error o sin key| F
  F -->|1 o exacto| R1
  F -->|varios| CH
  F -->|0| NM[NO_MATCHES_*]
  F -->|FMPError y nadie mas encontro| ER[mensaje FMP actual]
  RC --> A[escenario -> ventana -> analisis completo]
  R1 -->|kind company o unknown| A
  RF --> K[ficha ETF/fondo: precio, 52 sem, beta + aviso fijo]
  R1 -->|kind fund| K
```

Cambios de comportamiento observables:
1. Un ticker de EEUU presente en el mapa SEC no consume ninguna búsqueda (antes: 1 llamada FMP).
2. Un ETF/fondo (SMH) se reconoce y muestra una **ficha honesta** en vez del error de FMP o el aborto genérico.
3. Una búsqueda por nombre ("semiconductor", "apple") la sirve Finnhub primero (solo EEUU) y FMP queda de respaldo.
4. El mensaje "nada encontrado" distingue 3 variantes de texto fijo (4.9).

---

## 4. Diseño

### 4.1 Validación de la consulta (`classify_query`, función pura, sin red)

Entrada: el `normalized` que ya devuelve `query_handler.normalize_query` (strip, espacios colapsados, 1 a 100 caracteres). Salida: `QueryShape` en {`TICKER`, `NAME`, `INVALID`} más la forma canónica.

- **TICKER:** `fullmatch` de `[A-Z0-9]{1,6}(-[A-Z0-9]{1,2})?` sobre `normalized.upper().replace(".", "-")`, con `isascii()` evaluado ANTES de `.upper()` (`ſ`.upper() == "S"). Es la misma regla de `sec_edgar_client._normalize_ticker` (CS-14). Reusar esa función, no copiarla.
- **NAME:** 2 a **60** caracteres (`MAX_SEARCH_QUERY_CHARS`); tras `unicodedata.normalize("NFKC", ...)` cada carácter debe ser de categoría `L*` o `N*` o estar en `" .,&'-"` (sin `_`, `%`, `/`, `\`, `?`, `#`, `&=;`+control, `<`, `>`, comillas dobles, `[`, `]`, `*`, backtick). Pasa también un ISIN/CUSIP (alfanumérico).
- **INVALID:** cualquier otra cosa (control, > 60 caracteres, símbolos). **Una consulta INVALID nunca llega a SEC ni a Finnhub**: va directo al paso FMP con el texto de siempre (comportamiento actual, sin regresión). Esto mantiene idénticos los tests existentes con textos raros.
- `MAX_INPUT_LENGTH = 100` y `INPUT_TOO_LONG_MSG` no cambian.

### 4.2 `sec_edgar_client`: mapa de fondos y `lookup_ticker`

- Constantes nuevas: `FUNDS_URL = "https://www.sec.gov/files/company_tickers_mf.json"`, `_MAX_BYTES_FUNDS = 4 MiB` (hoy ~1,3 MB), `_MAX_ENTRADAS_FONDOS = 100_000`, `_MIN_ENTRADAS_FONDOS = 1000` (protege solo a un mapa previo grande, igual que `_MIN_ENTRADAS_REFRESCO`). Mismo host `www.sec.gov` (ya en `_ALLOWED_HOSTS`, CS-1), mismo gate/breaker/limitador, mismo `_get_json` (parseo en hilo, streaming con tope).
- Caché en memoria: `frozenset[str]` de tickers normalizados + `_funds_loaded_at`; TTL 24 h; si el refresco falla se sirve el mapa previo hasta 7 días (como el mapa de empresas); reintento no antes de 300 s tras un fallo (nuevo atributo `fund_retry_at` en `SecGate`, con default `None`).
- `_validate_fund_map(data) -> tuple[frozenset[str], int]` (dato de red no confiable, estilo CS-14): `data["data"]` debe ser `list` (si existe una clave `fields` lista, usar el índice de `"symbol"`/`"ticker"`; si no, posición 3); cada fila `list` con longitud >= 4; símbolo `str` que pase `_normalize_ticker`; CIK `_valid_cik` (se revalida aunque no se use para formar URL alguna); `islice` hasta `_MAX_ENTRADAS_FONDOS`; filas inválidas se cuentan y descartan; vacío o incompleto → `SecEdgarError(CODE_UNEXPECTED)` y se mantiene el mapa previo.
- API nueva, nunca lanza:
  ```python
  @dataclass(frozen=True)
  class TickerLookup:
      cik: Optional[str]        # CIK10 si esta en company_tickers
      is_fund: bool             # True solo si esta en mf Y NO en company_tickers
      funds_known: bool         # False si el mapa de fondos no pudo cargarse (desconocido != "no es fondo")
  async def lookup_ticker(client, user_agent, ticker) -> TickerLookup
  ```
  Orden: forma inválida → `TickerLookup(None, False, False)` sin red; mapa de empresas (`_ensure_ticker_cache`, ya existente); si hay CIK, devuelve sin descargar el de fondos; si no, `_ensure_funds_cache` (descarga solo en el primer miss de cada 24 h). `get_cik_for_ticker` y sus tests no cambian.
- Un ticker presente en ambos mapas (p. ej. un trust de commodities que presenta 10-K) se trata como **empresa** (comportamiento actual, ver P-RT-7).

### 4.3 `finnhub_client.search_symbols` (nuevo) y tope de bytes

```python
async def search_symbols(client, api_key, query, *, budget=None, max_results=10) -> FinnhubReply
# data = {"results": [{"symbol": str, "description": Optional[str], "type": Optional[str]}], "truncated": bool}
```
- Pasa por **`_guarded_get`** (mismo opt-in por key, presupuesto, breaker/kill-switch, bucket de tasa, header `X-Finnhub-Token`, `follow_redirects=False`). `params={"q": query, "exchange": "US"}` (dict de `httpx`, nunca f-string en la URL). `exchange` es una constante del código, no entrada del usuario.
- `_guarded_get` gana un parámetro keyword `max_bytes: Optional[int] = None`. Con `None` el camino es el actual sin cambio alguno (`client.get` + `response.json()`). Con valor (search usa 256 KiB) lee con `client.stream(...)`, corta en cuanto el acumulado supera el tope (resultado = `CODE_UNAVAILABLE` + outcome transitorio; **no se agrega ningún código al enum cerrado `FINNHUB_CODES`**) y recién entonces `json.loads`. Cubre además la deuda "tope de bytes de Finnhub" del backlog 17.3.
- Parseo defensivo (nada de la red se usa sin validar):
  - raíz `dict`; `result` `list` (si no, `sin_dato`); se iteran a lo sumo **25** ítems; cada ítem `dict`.
  - `symbol`: `str` ASCII que pase `fullmatch` `[A-Z0-9]{1,6}([.-][A-Z0-9]{1,2})?` **sin `.upper()`** (Finnhub devuelve mayúsculas; un símbolo en minúsculas se descarta) y además `_TICKER_CALLBACK_RE` (porque irá a `callback_data`).
  - `description`: `_clean_text` (control a espacio, tope 100); puede quedar `None`.
  - `type`: `_clean_text` acotado a 40; se usa solo para clasificar con `casefold()`.
  - Se descartan los tipos `right`, `warrant`, `unit` (ruido de SPACs; lista NO VERIFICADA contra la API real). Dedupe por símbolo conservando el orden de Finnhub. Se devuelven a lo sumo `max_results` (10).
  - Clasificación `kind`: `fund` solo si `type.casefold()` ∈ {`etp`, `etf`, `etn`, `fund`, `mutual fund`, `open-end fund`, `closed-end fund`}; en cualquier otro caso `unknown`/`company` (ver tabla). **Sesgo conservador y deliberado:** clasificar mal una empresa como fondo le ocultaría su análisis; clasificar mal un fondo como `unknown` deja el estado actual. Los valores reales los fija la captura H-RT-1; si difieren, es un spec patch de un frozenset constante.
- Cero logs de cuerpo, query ni token: solo endpoint, status y la cantidad de resultados (entero).

### 4.4 `symbol_resolver.py` (módulo nuevo)

```python
@dataclass(frozen=True)
class Candidate:  symbol: str; name: Optional[str]; kind: str; source: str   # kind: company|fund|unknown ; source: sec|finnhub|fmp
@dataclass(frozen=True)
class Resolution:
    status: str                      # resolved | choices | none | error
    candidates: tuple[Candidate, ...]  # resolved: 1; choices: 2..5
    source: Optional[str]
    message: Optional[str]           # status=error: str(FMPError) literal, como hoy
    notes: tuple[str, ...]           # codigos cerrados: finnhub_no_disponible, finnhub_sin_resultados ...

class SymbolResolver:
    def __init__(self, *, fmp_http, fmp_api_key, finnhub_http=None, finnhub_api_key=None,
                 sec_http=None, sec_user_agent=None, finnhub_search=True, now=time.monotonic): ...
    async def resolve(self, query: str) -> Resolution
    async def kind_of(self, symbol: str) -> str     # sin red nueva si los mapas ya estan cargados
```
- Las claves y el User-Agent se guardan privados y `__repr__` no los muestra (mismo criterio que `Clients`, `field(repr=False)`).
- **Paso FMP = lógica actual verbatim:** `await fmp_client.search_company(self._fmp_http, self._fmp_api_key, normalized)` con 3 argumentos posicionales y el módulo `fmp_client` referenciado por atributo (los tests existentes hacen `monkeypatch.setattr(query_handler.fmp_client, "search_company", fake_search)`; ese parche aplica porque es el mismo objeto módulo). Misma selección: exacta (comparación en mayúsculas) → única → ninguna → varias. `FMPError` → `status="error"` con `str(exc)`. Cambio mínimo de endurecimiento: los candidatos FMP cuyo símbolo no pase `_TICKER_CALLBACK_RE` se descartan (hallazgo lateral 1).
- **Cadena (cada paso se omite si su proveedor no está configurado):**
  1. `classify_query`. INVALID → solo FMP.
  2. TICKER + `sec_http`/`sec_user_agent` → `sec_edgar_client.lookup_ticker`. Con CIK → `resolved(kind=company)`. Con `is_fund` → `resolved(kind=fund, name=None)`. Cero llamadas a Finnhub/FMP. El símbolo resultante es la forma canónica con guion (4.6).
  3. TICKER (miss local) o NAME + Finnhub opt-in + `finnhub_search` encendido → `search_symbols` con un presupuesto propio de la resolución (`gate.new_budget()`).
     - Selección sobre los resultados: (i) coincidencia exacta de símbolo con la consulta canónica (`.`↔`-` equivalentes) gana aunque haya más; (ii) 1 resultado → resolved; (iii) 2 o más → `choices` (las 5 primeras, orden de Finnhub con la exacta primero); (iv) 0 o código de degradación → siguiente paso.
  4. FMP como arriba. Si Finnhub dio candidatos, **no se llama a FMP**. Si FMP lanza `FMPError` y ningún paso anterior encontró algo → `status="error"` con el mensaje de FMP (como hoy). Si FMP lanza error pero Finnhub o SEC ya resolvieron → se ignora el error de FMP (no se llamó).
  5. Nadie encontró: `status="none"` con `notes` que indican si Finnhub corrió bien (`finnhub_sin_resultados`) o no estuvo disponible (`finnhub_no_disponible`).
- `kind_of(symbol)`: caché en memoria (`OrderedDict`, **máx. 256 entradas, TTL 24 h**, solo símbolos validados; guarda `kind` y `name` acotado a 100) poblada por `resolve`; si falta, `lookup_ticker`; si nada lo sabe, `unknown`. Sin disco ni persistencia.
- Logging: un `INFO` por resolución con `shape`, `source`, `status` y `n` (enteros/enums). **Nunca** el texto de la consulta (el handler ya registra la consulta saneada con `sanitize_for_log`), ni cuerpos, ni la key.

### 4.5 Múltiples coincidencias (botones)

Se reutiliza el flujo `tk:` sin handlers nuevos (los 4 handlers y sus patrones `^tk:`, `^esc:`, `^vent:` no cambian, hay un test que lo fija). Etiqueta `"{symbol} — {name}"` como hoy, con nombre acotado a 60 caracteres y sufijo `" (ETF/fondo)"` si `kind == fund`. Las etiquetas son texto plano (el mensaje de elección no usa `parse_mode`), así que no requieren escape Markdown, pero sí llevan el saneo de control de `_clean_text`. El `callback_data` es `tk:{symbol}` con símbolo ya validado (a lo sumo 13 bytes).

### 4.6 Símbolos con punto o guion (BRK.B / BRK-B)

- **Forma canónica interna = con guion** (la de FMP y EDGAR: `_normalize_ticker` ya convierte `.`→`-`). El resolver canonicaliza cada símbolo resuelto (`BRK.B` → `BRK-B`). `_TICKER_CALLBACK_RE` y `_SYMBOL_RE` de Finnhub aceptan ambas formas, así que no hay cambio en validadores.
- **Riesgo declarado:** Finnhub usa (según el uso habitual, NO VERIFICADO) `BRK.B` para cotizar; hoy el bot le envía `BRK-B`, y si Finnhub no lo reconoce el bloque cae al respaldo FMP (que sí usa guion). No hay regresión.
- **Fase R6 condicional (solo si H-RT-2 confirma que `BRK-B` da cero/vacío y `BRK.B` da dato):** `to_finnhub_symbol(sym)` pura, convierte `^[A-Z]{1,5}-[A-Z]$` a punto, aplicada solo dentro de `get_quote/get_profile2/get_metric/get_peers`. Se prueba con tests nuevos; hay que revisar en el grep del punto 10 los tests de `finnhub_client` que fijan `params["symbol"]`.

### 4.7 ETFs y fondos: comportamiento honesto

- **Cuándo:** `kind == fund` viene de SEC mf (no está en empresas) o de Finnhub (`type` en el conjunto de 4.3). **FMP nunca marca `fund`** (su `/search-symbol` no trae el tipo): un ETF resuelto solo por FMP sigue el camino actual (estado actual, sin regresión).
- **Dónde se decide (choke point único):** al inicio de `_run_analysis` (cubre cualquier `vent:` viejo) y antes de preguntar escenario/ventana en `handle_text` y en `tk:` (si es fondo se salta la pregunta de escenario y de historial: no tienen sentido). En `tk:` el tipo no viaja en el `callback_data` (diseño stateless): se obtiene con `await resolver.kind_of(ticker)`.
- **Qué muestra (módulo nuevo `fund_card.py`, pura, sin red):**
  ```
  *{Nombre sanitizado o TICKER} ({TICKER})* · ETF/fondo
  Precio: US$ {p:,.2f}   (fuente: Finnhub|FMP)      | "Precio: N/D"
  Rango de 52 semanas: US$ {lo:,.2f} – US$ {hi:,.2f}  (fuente: …) | "Rango de 52 semanas: N/D"
  Beta: {b:.2f}  (fuente: …)                          | "Beta: N/D"

  {FUND_NOTICE}
  {FUND_DISCLAIMER}
  ```
  - `FUND_NOTICE` (texto fijo, exacto): "Este instrumento es un ETF o fondo: no tiene estados financieros propios como una empresa, por eso no calculo Valor Justo (Graham, DCF, Múltiplos), ratios ni pilares. Arriba solo van datos de mercado."
  - `FUND_DISCLAIMER` (texto fijo, exacto, en cursiva): "_Datos de mercado informativos, no asesoramiento financiero ni recomendación de inversión._"
  - **No se usa `summary.DISCLAIMER_NO_ASESORAMIENTO`:** menciona eventos de SEC EDGAR "listados arriba", que aquí no existen.
  - Moneda: la ficha asume USD porque `fund` solo se origina en rutas de EEUU (SEC o Finnhub con `exchange=US`). Nunca se mezclan monedas.
  - Nombre: nombre del candidato (caché de `kind_of`) → `companyName` del perfil → solo el ticker. Pasa por `summary.sanitize_third_party_name` (control, tope 100, escape de `_ * ` [`). El ticker pasa por `summary._TICKER_SEGURO_RE` (si no cuadra se muestra "?").
  - `None` ≠ 0: un valor ausente es "N/D", nunca `$0.00`.
- **Datos:** `market_data.fetch(symbol, budget=..., fmp_fallbacks=..., blocks=frozenset({quote, profile, metrics}))`. El parámetro nuevo `blocks=None` (default = los 4 bloques, comportamiento actual) evita pedir el VIX a FRED. Sin `clients.market_data` (sin key de Finnhub): intento best-effort de `fmp_client.get_quote`/`get_profile`; ante `FMPError` o vacío se usa `FUND_NO_DATA_MSG`. **Nunca** se muestra el texto "no está disponible en el plan gratuito de FMP" para un fondo.
- **No se llama:** estados (EDGAR/FMP), `key-metrics`, peers, FRED, Treasury, 8-K, `ai_rewrite`, Gemini, ni se crea `ExplanationContext` ni teclado `xp:`. El payload a Gemini no cambia.
- **Si ni precio ni rango ni beta están disponibles:** mensaje fijo `FUND_NO_DATA_MSG` (4.9), sin teclado.
- `/avanzado SMH`: sigue respondiendo `NOT_APPLICABLE_MSG`. Mejora opcional (R5, P-RT-4): si `await resolver.kind_of(ticker) == "fund"` se responde `NOT_APPLICABLE_MSG` antes de pedir datos, evitando el `NOT_FOUND_MSG` equivocado cuando el perfil de Finnhub viene vacío. `/avanzado` con datos de ETF desde Finnhub sigue en backlog (17.3 punto 4 de la spec anterior).

### 4.8 Empresas fuera de EEUU

Iter-1 busca solo en EEUU (`exchange=US`): NYSE/Nasdaq y sus ADR/ETF. Una empresa extranjera puede aparecer por el respaldo FMP (comportamiento de hoy, que luego suele degradar por EDGAR/FMP). Si Finnhub corrió bien y nadie encontró nada, el mensaje lo dice (4.9). Abrir la búsqueda sin filtro (con duplicados tipo `AAPL.SW`) es P-RT-2.

### 4.9 Qué ve el usuario (textos fijos; ninguno incluye contenido de red salvo ticker validado y nombre saneado)

| Situación | Texto |
|---|---|
| Sin resolver configurado, o FMP-only, sin resultados | `NO_MATCHES_MSG` actual, idéntico |
| Finnhub corrió bien, 0 resultados, FMP 0 | `No encontré ninguna empresa ni fondo que coincida con "{query}". Busco en mercados de EEUU (NYSE, Nasdaq y sus ADR/ETF); probá con el ticker exacto.` |
| Finnhub no disponible (breaker, cupo, error) y FMP 0 | `No encontré ninguna empresa que coincida con "{query}". La búsqueda ampliada no estuvo disponible ahora mismo; probá con el ticker exacto o intentá de nuevo en unos minutos.` |
| FMP lanza `FMPError` y nadie más encontró | el mensaje de `FMPError`, literal, como hoy |
| Varias coincidencias | "Encontré varias coincidencias, elegí una:" + hasta 5 botones |
| Fondo con datos | ficha 4.7 |
| Fondo sin ningún dato | `FUND_NO_DATA_MSG`: `{ticker} parece ser un ETF o fondo y ahora mismo no pude obtener su precio ni su rango de 52 semanas de una fuente gratuita. No muestro nada estimado; probá de nuevo más tarde.` |
| Fondo sin Finnhub y FMP no lo cubre | mismo `FUND_NO_DATA_MSG` |

Los 3 textos de "nada encontrado" y `FUND_NO_DATA_MSG` se envían **sin `parse_mode`** (la consulta del usuario nunca se interpola en un mensaje Markdown). La ficha sí va con `parse_mode="Markdown"`.

### 4.10 Cableado y flags

- `Clients` gana `resolver: Optional[symbol_resolver.SymbolResolver] = None` (default `None`, keyword; los ~14 call-sites de tests con `Clients(...)` siguen válidos). Con `None`, `handle_text` y `tk:` construyen un `SymbolResolver` solo-FMP (equivalente al código actual).
- `bot.py::build_application` construye el resolver con `fmp_http`, `finnhub_http`/`finnhub_api_key` (solo si hay key válida), `sec_edgar_http`/`sec_edgar_user_agent` (solo si hay UA válido).
- Kill-switch granular nuevo: variable de entorno `INVESTBOT_FINNHUB_SEARCH`; **solo el valor `off` desactiva la búsqueda de Finnhub**, cualquier otro valor o vacío la deja activa. Vaciar `FINNHUB_API_KEY` sigue apagando todo Finnhub. No lleva "KEY", "TOKEN", "USER_AGENT" ni "CHAT_ID" en el nombre, así que el test `test_fdg_docs_env_example_mantiene_las_lineas_secretas_vacias` no se ve afectado.

---

## 5. Seguridad (criterios para `security`)

- **CS-RT-1 Validación antes de red.** `classify_query` corre antes de cualquier llamada a SEC o Finnhub. INVALID, > 60 caracteres, control, `%`, `/`, `\`, `?`, `#`, `;`, `<`, `>`, comillas dobles, `[`, `]`, `*`, `_`, backtick: cero peticiones a esos hosts (solo FMP, como hoy).
- **CS-RT-2 Sin inyección en URL.** `q` y `exchange` viajan solo en `params=` de `httpx` (URL-encoding garantizado); URLs desde constantes (`https://finnhub.io/api/v1/search`, `https://www.sec.gov/files/company_tickers_mf.json`); host dentro de la lista cerrada (CS-1 anterior). Prohibido f-string con texto del usuario en una URL. Test: un `q` hostil (`a&token=x`, `%0d%0a`, `../`, unicode) llega a la petición como un único valor de `q` URL-codificado y sin parámetros extra; la petición lleva exactamente los parámetros `q` y `exchange`.
- **CS-RT-3 Token solo por header.** `X-Finnhub-Token` en el header, nunca en `params`/URL/log; mismo `_valid_key` (ASCII visible, sin CR/LF). Test: ninguna petición a `finnhub.io/api/v1/search` contiene la key en `url`, y `caplog` no la contiene en ningún escenario de error.
- **CS-RT-4 Redirecciones.** `follow_redirects=False` (ya en `_guarded_get`; en el mapa de fondos ya está en `_stream_body`); un 3xx es error y no se sigue (una sola petición registrada).
- **CS-RT-5 Topes.** Finnhub `/search`: 256 KiB de cuerpo (streaming), 25 ítems procesados, 10 devueltos, 5 botones. SEC mf: 4 MiB (streaming), 100.000 filas. Caché de `kind_of`: 256 entradas. Test con un stream falso que supera el tope: se corta sin acumular más de tope + 1 chunk.
- **CS-RT-6 Datos de terceros no confiables.** Nombres de Finnhub: `_clean_text` + `sanitize_third_party_name` antes de aparecer en la ficha; en botones, saneo de control y 60 caracteres (texto plano). Símbolos: regex estricta de mayúsculas + `_TICKER_CALLBACK_RE` antes de entrar en `callback_data`; los que no pasen se descartan.
- **CS-RT-7 Gemini.** Ningún dato del resolver ni de la ficha llega a Gemini: la ficha no pasa por `ai_rewrite` ni crea `ExplanationContext`. Test: con un `gemini_client` que lanza si se llama y una consulta de fondo, 0 llamadas; el conjunto de claves del payload de `ai_explain` de un análisis normal sigue idéntico (test existente CS-25/26).
- **CS-RT-8 Logs.** Solo endpoint, status, enums y enteros. Prohibido loguear cuerpos, el texto de la consulta (salvo el log existente ya saneado con `sanitize_for_log`), la key, el User-Agent. `caplog` en 6 escenarios (timeout, 401/403/429, 5xx, JSON roto, tope excedido, símbolo hostil) sin key ni cuerpo.
- **CS-RT-9 Rate limit.** El resolver no consume ni salta el limitador por chat (`security.InMemoryRateLimiter`, 10/min): `handle_text` y `tk:` lo llaman exactamente igual que hoy. La búsqueda de Finnhub comparte el bucket de 50/min y el presupuesto de 20 s del gate del cliente: 20 consultas rápidas degradan a FMP, no a error.
- **CS-RT-10 Kill-switch.** 401/402/403/429 de `/search` abren el breaker compartido (los demás bloques de Finnhub degradan a FMP), y la resolución cae a FMP sin error visible. `INVESTBOT_FINNHUB_SEARCH=off` apaga solo la búsqueda; sin key válida no hay llamadas.
- **CS-RT-11 SEC.** El mapa de fondos se valida fila a fila (`_validate_fund_map`); un refresco incompleto no pisa un mapa previo grande; fallo del mapa = "desconocido", nunca "no es fondo". Sin `pickle`, sin disco, sin dependencias nuevas.
- **CS-RT-12 Consistencia.** Test de código fuente: ningún literal con forma de email en lo que esta spec agrega (reutiliza el escaneo T-CS-6 extendido); los fixtures nuevos son sintéticos (nada capturado de Finnhub ni de la SEC, CS-26).

---

## 6. Criterios de aceptación

- [ ] **CA-RT-1** `classify_query` (tabla de ≥ 25 casos): `"smh"`, `"SMH"`, `"brk.b"`, `"BRK-B"` → TICKER canónico `SMH`/`BRK-B`; `"apple"` (5 letras) es TICKER y, al no estar en el mapa, sigue la cadena; `"semiconductor etf"`, `"Nestlé"`, `"US5949181045"` → NAME; `"a&token=x"`, `"AAPL\n"`, `"x"*61`, `"a_b"`, `"<b>"`, `"ſmh"` (no ASCII en ticker-like) → no llega a SEC/Finnhub.
- [ ] **CA-RT-2** Con `Clients.resolver=None` y los 4294 tests existentes: ninguno cambia salvo los listados en la sección 10; `handle_text` llama `fmp_client.search_company` con 3 argumentos posicionales exactos; 0 peticiones a hosts distintos de FMP; mismos textos, mismos botones, mismo `callback_data`.
- [ ] **CA-RT-3** Ticker en `company_tickers` (`AAPL` con el mapa cargado): `resolved(company, source=sec)`, **0** peticiones a `finnhub.io` y a `financialmodelingprep.com` (contador por host del `MockTransport`).
- [ ] **CA-RT-4** `"smh"` con mapa mf cargado (fixture sintético con una fila `SMH`), sin Finnhub: `resolved(fund, source=sec)`, 0 peticiones a FMP; el mapa mf se descarga **una sola vez** por 24 h (segunda consulta: 0 peticiones a `www.sec.gov`); el mapa mf **no se descarga** si el ticker está en `company_tickers`.
- [ ] **CA-RT-5** Nombre: `"semiconductor"` con Finnhub sintético que devuelve 7 resultados → `choices` con 5 candidatos, orden de Finnhub; etiquetas ≤ 60 caracteres; las 5 `callback_data` pasan `_TICKER_CALLBACK_RE`; 0 peticiones a FMP.
- [ ] **CA-RT-6** Resultado exacto: `"smh"` desconocido localmente y Finnhub devuelve `SMHX, SMH, SMHB` → resolved `SMH`. Resultado único → resolved. Con `type="ETP"` el candidato es `fund`.
- [ ] **CA-RT-7** Degradación: Finnhub 429/402/403/401, timeout, JSON roto, `sin_key`, `circuito_abierto`, tope excedido o `INVESTBOT_FINNHUB_SEARCH=off` → la resolución continúa en FMP con el comportamiento actual; el breaker queda abierto tras 401/402/403/429 y los demás bloques de Finnhub de esa consulta degradan (test compartido con el gate de `get_quote`).
- [ ] **CA-RT-8** Nadie encuentra (Finnhub OK y FMP `[]`) → el texto "ni fondo … EEUU" (4.9); Finnhub caído y FMP `[]` → el texto "búsqueda ampliada"; FMP-only → `NO_MATCHES_MSG` exacto actual; FMP `FMPError` sin otros resultados → su mensaje literal.
- [ ] **CA-RT-9** `BRK.B` y `brk-b` resuelven a `BRK-B` (SEC, 0 llamadas); un candidato Finnhub `BRK.B` se canonicaliza a `BRK-B`; el `callback_data` resultante pasa `_TICKER_CALLBACK_RE`.
- [ ] **CA-RT-10** Parser de `/search` (parametrizado, ≥ 15 cargas hostiles): `result` no lista, ítems no dict, `symbol` ausente / minúscula / con espacio / con 11 caracteres / no ASCII, `description` con `\n`, RTL y > 100 caracteres, `type` no string, 40 ítems (solo 25 procesados, 10 devueltos), duplicados, `count` incoherente. Salida siempre válida o `sin_dato`; nunca excepción.
- [ ] **CA-RT-11** Tope de bytes: respuesta de 300 KiB (stream falso) → `FinnhubReply(None, "finnhub_no_disponible")`, sin acumular más del tope; el camino sin `max_bytes` (peers, quote, profile2, metric) es idéntico al de HEAD (los tests de `finnhub_client` existentes pasan sin cambios).
- [ ] **CA-RT-12** Ficha de ETF (`SMH` como `fund`, Finnhub sintético con quote, metric y nombre): el mensaje contiene el título saneado, las 3 líneas de datos con su fuente, `FUND_NOTICE` y `FUND_DISCLAIMER` exactos; **0** peticiones a `/income-statement`, `/balance-sheet-statement`, `/cash-flow-statement`, `/key-metrics`, `companyfacts`, FRED, Treasury, `/stock/peers`, `/search-symbol`; 0 llamadas a Gemini; sin teclado `xp:` ni botones `esc:`/`vent:`.
- [ ] **CA-RT-13** Ficha con datos parciales o ausentes: precio `None` → "Precio: N/D" (nunca `$0.00`); 52 sem. `None` → "N/D"; todo `None` → `FUND_NO_DATA_MSG`. Sin `clients.market_data` y FMP con 402 "símbolo premium" → `FUND_NO_DATA_MSG`, **sin** el texto de FMP "no está disponible en el plan gratuito".
- [ ] **CA-RT-14** Nombre con `*`, `_`, `` ` ``, `[`, salto de línea y 300 caracteres en la ficha: sale escapado y acotado; el parseo Markdown no se rompe (test con el escape de `summary`).
- [ ] **CA-RT-15** Rama de fondo en los 3 puntos de entrada: `handle_text` (fund resuelto salta `_ask_escenario`), `tk:` (consulta `kind_of`, salta la pregunta) y `vent:`/`_run_analysis` (red de seguridad). Para una empresa el flujo `esc:`→`vent:` no cambia.
- [ ] **CA-RT-16** Rate limiter: el número de llamadas a `rate_limiter.allow` por mensaje es el mismo que en HEAD en la rama de empresa; el resolver no lo llama.
- [ ] **CA-RT-17** `kind_of`: caché ≤ 256 entradas (la 257.ª expulsa la más antigua), TTL 24 h con reloj inyectable, sin red si el mapa SEC ya está cargado, `unknown` si nada lo sabe.
- [ ] **CA-RT-18** `lookup_ticker`: forma inválida → 0 peticiones; empresa+fondo → empresa; mapa mf caído → `funds_known=False` e `is_fund=False` sin lanzar; mapa previo servido hasta 7 días; refresco incompleto (< 1000 filas con mapa previo grande) no pisa el mapa.
- [ ] **CA-RT-19** `_validate_fund_map` con ≥ 12 filas hostiles (no lista, longitud 3, símbolo no str, símbolo con espacios/unicode, CIK negativo, bool, 200.000 filas, `data` ausente, `fields` presente con otro orden): descarta lo inválido y cuenta; nunca lanza.
- [ ] **CA-RT-20** Wiring: `build_application` con key y UA de prueba construye el resolver; sin key/UA lo construye solo-FMP o `None`; `repr(resolver)` y `repr(clients)` no contienen keys ni UA (test).
- [ ] **CA-RT-21** Documentación: `README.md` (tabla de fuentes, presupuesto FMP "0 en camino feliz", kill-switch `INVESTBOT_FINNHUB_SEARCH`, fuentes SEC mf) y `.env.example` actualizados; los fragmentos que `tests/test_fdg_docs.py` exige siguen presentes.
- [ ] **CA-RT-22** Invariantes: `git diff --stat` sin cambios en `src/investbot/ai_rewrite.py`, `src/investbot/gemini_client.py`, `requirements.txt`, `requirements-dev.txt`, `Dockerfile`; sin dependencias nuevas.
- [ ] **CA-RT-23** Suite completa: ≥ 4294 passed + los nuevos, 4 skipped, 0 failed, sin intentos de red real (NetworkGuard) y `-W error` sobre los archivos nuevos en 3 corridas seguidas. Es un piso: cualquier baja de nodos fuera de la sección 10 es señal de problema.
- [ ] **CA-RT-24** Opcional (R5): `/avanzado SMH` con `kind_of == fund` responde `NOT_APPLICABLE_MSG` sin pedir datos de mercado; con `resolver=None` no cambia nada.
- [ ] **CS-RT-1 … CS-RT-12** de la sección 5, cada uno con su test (`test_rt_cs{n}_…`).

---

## 7. Plan de fases y puertas verdes (desde la raíz del repo, con `.venv/bin/python`)

Todas las puertas incluyen: `.venv/bin/python -m pytest -q` (suite completa) sin fallos, `-W error` sobre los archivos de test nuevos en 3 corridas, NetworkGuard limpio, y `git diff --stat` sin tocar los archivos del invariante CA-RT-22.

- **R0 (humano, no bloquea el código):** H-RT-1 (capturas, sección 14). Se implementa con fixtures sintéticos; **activar en producción exige que la captura confirme** que `/search?q=smh&exchange=US` devuelve SMH y qué `type` trae.
- **R1 (puro y local):** `classify_query`, canonicalización de símbolos, selección sobre candidatos (funciones puras en `symbol_resolver.py`) + `sec_edgar_client` (`FUNDS_URL`, `_validate_fund_map`, caché de fondos, `lookup_ticker`, `fund_retry_at`). Puerta: CA-RT-1, 4, 18, 19 + CS-RT-1, 11 verdes; tests existentes de `sec_edgar_client` intactos.
- **R2 (Finnhub y mercado):** `finnhub_client.search_symbols`, `_guarded_get(max_bytes=…)`, `market_data.MarketDataService.fetch(blocks=…)`. Puerta: CA-RT-10, 11 + CS-RT-2, 3, 4, 5, 8, 10 (parte Finnhub) verdes; tests existentes de `finnhub_client`/`market_data` intactos.
- **R3 (resolver y cableado de texto libre):** clase `SymbolResolver`, `Clients.resolver`, `handle_text` y `tk:` usan `Resolution`, mensajes 4.9, `bot.py` + `INVESTBOT_FINNHUB_SEARCH`. Puerta: CA-RT-2, 3, 5-9, 16, 17, 20 + CS-RT-6, 9, 10 verdes; los tests existentes de `handle_text` pasan sin tocarse.
- **R4 (ficha de ETF/fondo):** `fund_card.py`, `_run_fund_card`, desvío en `handle_text`/`tk:`/`_run_analysis`. Puerta: CA-RT-12-15 + CS-RT-7 verdes; 0 llamadas a Gemini.
- **R5 (docs y extras):** README, `.env.example`, `/avanzado` pre-chequeo opcional (CA-RT-24). Puerta: CA-RT-21, 22, 23.
- **R6 (condicional, solo tras H-RT-2):** `to_finnhub_symbol` para `BRK.B`. Se decide por spec patch con la evidencia de la captura.
- Cada fase se commitea por separado **solo si la usuaria lo autoriza explícitamente** (ningún agente commitea ni pushea por su cuenta).

---

## 8. Tests, fixtures y mutaciones

**Archivos de test nuevos** (prefijo `test_rt_`; nombres con id para trazabilidad futura, por ejemplo `test_rt_ca3_…`, `test_rt_cs2_…`):
- `tests/rt_helpers.py`: despachador `MockTransport` por host (`finnhub.io`, `www.sec.gov`, `financialmodelingprep.com`, `api.stlouisfed.org`) con contador de peticiones por host/ruta, reloj sintético; reutiliza `World`/`build_clients` de `tests/fdg_f2b_helpers.py` donde convenga (agregando la ruta `/api/v1/search`) y `seed()` del caché SEC con un `seed_funds()` análogo.
- `tests/test_rt_classify_y_canon.py`, `tests/test_rt_sec_fondos.py`, `tests/test_rt_finnhub_search.py`, `tests/test_rt_resolver.py`, `tests/test_rt_handler_flujo.py`, `tests/test_rt_ficha_etf.py`, `tests/test_rt_seguridad.py`, `tests/test_rt_wiring_docs.py`.
- Fixtures **sintéticos** en `tests/fixtures/rt/`: `finnhub_search_*.json` (forma del swagger; nombres inventados como "Fondo Sintetico de Semiconductores ETF", más variantes hostiles) y un `company_tickers_mf` mínimo con filas inventadas (más una fila `SMH` como dato de prueba). **Nunca** una captura real de Finnhub ni de la SEC (CS-26).

**Mutaciones manuales (cada una en copia; el test indicado debe fallar):**

| # | Mutación | Test que debe fallar |
|---|---|---|
| M-RT-1 | `fullmatch` → `match` en `classify_query` | CA-RT-1 |
| M-RT-2 | Quitar `exchange=US` | CA-RT-5 / CS-RT-2 (parámetros exactos) |
| M-RT-3 | Mover el token a `params` | CS-RT-3 |
| M-RT-4 | Quitar el corte de `max_bytes` | CA-RT-11 / CS-RT-5 |
| M-RT-5 | No escapar el nombre en la ficha | CA-RT-14 |
| M-RT-6 | Clasificar `unknown` como `fund` | CA-RT-6, CA-RT-15 (una empresa vería la ficha) |
| M-RT-7 | Llamar a FMP aunque Finnhub devolvió candidatos | CA-RT-5 (0 peticiones a FMP) |
| M-RT-8 | Quitar "exacta primero" | CA-RT-6 |
| M-RT-9 | Mostrar `0.00` en vez de N/D | CA-RT-13 |
| M-RT-10 | Aceptar símbolos sin validar contra `_TICKER_CALLBACK_RE` | CA-RT-10, CS-RT-6 |
| M-RT-11 | Que `/search` no alimente el breaker (gate propio) | CA-RT-7 |
| M-RT-12 | Caché de `kind_of` sin tope | CA-RT-17 |
| M-RT-13 | Fondo gana sobre empresa cuando está en ambos mapas | CA-RT-18 |
| M-RT-14 | Descargar el mapa mf siempre (aun con hit de empresa) | CA-RT-4 |
| M-RT-15 | La ficha llama a un proveedor de estados | CA-RT-12 |

---

## 9. Artefactos a crear/modificar

Crear:
- `src/investbot/symbol_resolver.py` → `classify_query`, `canon_symbol`, `Candidate`, `Resolution`, `SymbolResolver`, selección y caché `kind_of`.
- `src/investbot/fund_card.py` → `build_fund_card(...)`, `FUND_NOTICE`, `FUND_DISCLAIMER`, `FUND_NO_DATA_MSG`.
- Tests y fixtures de la sección 8.

Modificar:
- `src/investbot/sec_edgar_client.py` → mapa de fondos y `lookup_ticker` (sin tocar `get_cik_for_ticker`).
- `src/investbot/finnhub_client.py` → `search_symbols`, `_guarded_get(..., max_bytes=None)`.
- `src/investbot/market_data.py` → `MarketDataService.fetch(..., blocks=None)`.
- `src/investbot/query_handler.py` → `Clients.resolver`, `handle_text`/`handle_disambiguation` con `Resolution`, `_run_fund_card`, desvío al inicio de `_run_analysis`, mensajes nuevos (constantes); mantener los 4 handlers y sus patrones.
- `src/investbot/bot.py` → construir el resolver, leer `INVESTBOT_FINNHUB_SEARCH`.
- `src/investbot/advanced_command.py` → solo R5 opcional: pre-chequeo con `kind_of`.
- `README.md`, `.env.example` → ver CA-RT-21.
- `contexto/specs/abiertas/SDD_fuentes_datos_gratuitas.md` → no se modifica; al cerrar esta spec se registra allí que CA-31 quedó realizada por `SDD_resolver_ticker_gratuito.md`.

## 10. Tests de HEAD que podrían romperse (de `grep`; todos deben pasar SIN modificarse)

- `tests/test_query_handler.py` (líneas ~970, 2262, 2670, 2966, 3042 parchean `query_handler.fmp_client.search_company` con `fake_search(client, key, q)`; ~105 sirve `/stable/search-symbol` por ruta; ~469-493 y 2127-2146, 2392-2398 cubren `tk:`; ~2487-2497 fija 4 handlers y los patrones `^tk:`, `^esc:`, `^vent:`): se mantienen porque `Clients.resolver=None` ⇒ resolver solo-FMP, `fmp_client` referenciado por atributo, firma de 3 argumentos posicionales, sin handlers nuevos. Si un test usa un símbolo FMP que no pase `_TICKER_CALLBACK_RE`, hay que reportarlo (el endurecimiento 4.4 lo descartaría).
- `tests/test_rate_limit_compartido.py:77` (mismo parche y balde compartido con `/avanzado`).
- `tests/test_bot.py:181-191` (`build_application` con key y UA de prueba): el resolver se construye ahí; no puede fallar la construcción ni filtrar keys.
- `tests/test_fdg_f2b_wiring.py:269` (`dataclasses.replace(clients, sec_edgar_user_agent=None)`) y `tests/fdg_f2b_helpers.py`: `Clients` con campo nuevo con default es compatible.
- `tests/test_finnhub_client.py`, `tests/test_fdg_f2a_finnhub.py`: `_guarded_get` con `max_bytes=None` por defecto no cambia el camino actual (`client.get` + `response.json()`); `test_fdg_f2b_ca29_peers.py:271` usa `FINNHUB_CODES` (el enum no cambia).
- `tests/test_sec_edgar_client.py`, `tests/test_sec_edgar_gate.py`, `tests/test_fdg_f1b3_edgar_provider.py` (`BRK.B`→`BRK-B`, ~384): `get_cik_for_ticker` y `_normalize_ticker` no cambian; solo se agrega un atributo a `SecGate`.
- `tests/test_fdg_f2a_market_data.py`, `tests/test_fdg_f2b_*.py`: `fetch(..., blocks=None)` conserva los 4 bloques por defecto.
- `tests/test_fdg_docs.py`: el README conserva los fragmentos exigidos (`investbot-bot:prev-8b74b58`, `up -d --no-build --force-recreate`, `NVDA, JPM, AAPL, MELI, CLPT, SPY`, `docker stats`, `256m`, `SIC`, `N/D`, etc.) y el `.env.example` mantiene vacías las líneas secretas.
- `tests/test_traceability.py`, `test_traceability_fuentes.py`, `test_traceability_nd.py`: recorren los nombres de todos los `tests/*.py`; los nuevos usan el prefijo `test_rt_` y no caen en el patrón `test_fdg_(ca|tcs)<n>`. `IDS_POR_FASE` conserva `ca31`/`ca32` como de la fase F3 diferida: no nombrar tests `test_fdg_ca31_*` salvo decisión explícita.
- `tests/test_advanced_command.py`: no se toca salvo R5 opcional (con `resolver=None` queda igual).
- Escaneo de emails (T-CS-6 extendido): esta spec y los fixtures no incluyen emails reales; los tests usan `test@example.com`.

## 11. Restricciones y fuera de alcance

- No se cambia: análisis de empresas, `ai_rewrite.py`, `gemini_client.py`, payloads de Gemini, `ai_explain`, estructura de `callback_data`, rate limiter, scoring, EDGAR para estados, peers.
- Fuera de alcance de Iter-1: empresas extranjeras con bolsa propia, búsqueda local por nombre (Nasdaq Trader o `company_tickers_exchange.json`), `/avanzado` con ETFs desde Finnhub, ficha de ETF con composición/holdings/gastos (no hay fuente gratuita verificada), fondos mutuos de 5 letras con cobertura de Finnhub dudosa (la ficha dirá N/D), arreglar `fmp_provider.py:44` (el fallback anual sin `try/except` sigue siendo la causa del 402 en tickers que el resolver no marque como fondo; se registra como deuda).
- Trusts de commodities (GLD, SLV, USO) que sí presentan 10-K siguen el análisis normal (P-RT-7).
- No hay migración ni persistencia; sin dependencias nuevas; sin commits ni push sin autorización expresa.

## 12. Riesgos

- **R-RT-1** El `type` real de ETFs en Finnhub difiere de lo esperado → un ETF resuelto solo por Finnhub queda `unknown` y recibe el comportamiento de hoy. Mitigación: la SEC mf cubre exactos; la captura H-RT-1 fija el conjunto.
- **R-RT-2** Finnhub `/search` con `exchange=US` no devuelve ETFs o devuelve ruido: el diseño cae a FMP; la alternativa es Nasdaq Trader (P-RT-1).
- **R-RT-3** Finnhub cambia `/search` a pago (antecedente documentado en el repo): el 402 abre el breaker y el bot sigue con FMP.
- **R-RT-4** Un ticker mal clasificado como fondo oculta el análisis de una empresa: sesgo conservador de 4.3; el caso empresa+fondo resuelve a empresa.
- **R-RT-5** El mapa mf agrega ~1,3 MB de descarga cada 24 h y ~3 MB de memoria; el contenedor de 256 MB lo tolera (medir con `docker stats`, como pide el README).
- **R-RT-6** El estado de la SEC (403/429) puede bloquear la IP: mismo breaker y limitador que el resto de EDGAR; un fallo del mapa mf no rompe el análisis (queda "desconocido").
- **R-RT-7** Menos llamadas a FMP search cambia las cifras del README (presupuesto): se actualiza en R5.

## 13. Preguntas de producto (default recomendado)

- **P-RT-1** ¿Sumar el directorio de Nasdaq Trader (nombre + bandera ETF, sin key)? **Default: no en Iter-1**; revaluar tras la captura. Habría que leer sus términos (NO VERIFICADO) y ampliar la lista de hosts.
- **P-RT-2** ¿Buscar también fuera de EEUU (sin `exchange=US`, con duplicados `.SW/.BE/.DE`)? **Default: no** (solo EEUU, el mensaje lo dice).
- **P-RT-3** Si el usuario escribe un ETF por ticker exacto y la SEC lo reconoce, ¿hacer una búsqueda extra de Finnhub solo para mostrar el nombre? **Default: no** (el título muestra solo el ticker salvo que el perfil de Finnhub traiga nombre).
- **P-RT-4** ¿`/avanzado` de un ETF responde `NOT_APPLICABLE_MSG` por pre-chequeo? **Default: sí** (R5, pequeño).
- **P-RT-5** ¿La ficha de ETF calcula el ajuste al perfil de riesgo con la beta? **Default: no** (solo la beta como número).
- **P-RT-6** ¿`INVESTBOT_FINNHUB_SEARCH` activo por defecto cuando hay `FINNHUB_API_KEY`? **Default: sí** (apagable con `off`).
- **P-RT-7** Trusts de commodities con 10-K (GLD, SLV): ¿mantener el análisis normal? **Default: sí**, estado actual.
- **P-RT-8** Fondos mutuos de 5 letras (`VFIAX`): ¿mostrar la ficha (probablemente con N/D) o un aviso específico? **Default: la ficha, con N/D y `FUND_NO_DATA_MSG` si no hay nada**.

## 14. Pasos manuales para la usuaria

**H-RT-1 Captura real (sin commitear; no pegues tu key en el chat; pegá solo la estructura de la respuesta).** Con tu key en una variable de entorno:
```
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/search?q=smh&exchange=US" | python3 -m json.tool | head -60
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/search?q=smh"             | python3 -m json.tool | head -60
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/search?q=semiconductor&exchange=US" | python3 -m json.tool | head -80
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/search?q=apple&exchange=US"        | python3 -m json.tool | head -60
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/search?q=BRK.B&exchange=US"       | python3 -m json.tool | head -40
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/search?q=zzzzqq&exchange=US"      | python3 -m json.tool
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/quote?symbol=SMH"                 | python3 -m json.tool
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/stock/profile2?symbol=SMH"        | python3 -m json.tool
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/stock/metric?symbol=SMH&metric=all" | python3 -c 'import json,sys; m=json.load(sys.stdin).get("metric",{}); print({k:m.get(k) for k in ("beta","52WeekHigh","52WeekLow")})'
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/quote?symbol=BRK.B" | python3 -m json.tool
curl -s -H "X-Finnhub-Token: $FINNHUB_API_KEY" "https://finnhub.io/api/v1/quote?symbol=BRK-B" | python3 -m json.tool
```
Qué mirar: (1) si SMH aparece con `exchange=US` y con qué `type`; (2) cuántos resultados trae "semiconductor" y cuántos son ruido; (3) si `profile2` de SMH viene vacío; (4) si `quote` de SMH trae `c` y `t` razonables; (5) si `metric` trae beta y 52 semanas; (6) cuál de `BRK.B`/`BRK-B` devuelve datos (decide R6); (7) la respuesta de `zzzzqq` (vacía o con ruido); (8) que el header `X-Finnhub-Token` funcione (si da 401, avisá).

**H-RT-2 Verificar la SEC con tu User-Agent real (sin pegarlo en el chat):**
```
curl -s -H "User-Agent: $SEC_EDGAR_USER_AGENT" https://www.sec.gov/files/company_tickers_mf.json | python3 -c 'import json,sys; d=json.load(sys.stdin); print(list(d.keys())); print(d.get("fields")); print([r for r in d["data"] if r[3]=="SMH"])'
```
Esperado: una fila `[1137360, "S000034411", "C000105869", "SMH"]`, y la clave `fields` si existe. Pegá solo esas líneas.

**H-RT-3 Despliegue (procedimiento del README, solo imagen/JAR del bot, sin migraciones):**
1. Etiquetar la imagen actual como respaldo (`prev-<HEAD>`) antes de construir, como indica el README.
2. Agregar al `.env` del VPS (opcional) `INVESTBOT_FINNHUB_SEARCH=` vacío o `off` para apagar solo la búsqueda; `FINNHUB_API_KEY` y `SEC_EDGAR_USER_AGENT` ya deben estar configuradas.
3. Reconstruir y `up -d --no-build --force-recreate`.
4. Prueba en vivo, en este orden: `SMH` (ficha de ETF, sin escenario ni historial), `SPY`, `VOO`, `AAPL` (análisis normal, 0 búsquedas), `semiconductor` (botones), `apple`, `BRK.B`, `nestle` (mensaje de "mercados de EEUU" o respaldo FMP), `zzzzqq` (nada encontrado), `MELI`, `/avanzado SMH`.
5. Observar `docker logs` (sin keys ni cuerpos) y `docker stats` (memoria con el mapa mf cargado).
6. Rollback: `INVESTBOT_FINNHUB_SEARCH=off` (apaga solo la búsqueda), vaciar `FINNHUB_API_KEY` (apaga todo Finnhub), o volver a la imagen `prev-<HEAD>`.

## 15. NO VERIFICADO (nada se inventó)

- Que `/search` de Finnhub sea gratis y estable en tu plan, su tope de resultados, el `type` que devuelve para SMH y los ETFs, y que `exchange=US` incluya SMH (swagger solo muestra "Common Stock" y duplicados extranjeros).
- El nombre exacto de las claves de `company_tickers_mf.json` (`fields`): el tool mostró `{"data":[…]}`; el diseño es tolerante (usa `fields` si existe, si no la posición 3).
- Que SMH no esté en `company_tickers.json` ni en `company_tickers_exchange.json` (lectura por tramos con resumen, no concluyente).
- Los términos de uso del directorio de Nasdaq Trader.
- Que `BRK-B` no sea reconocido por Finnhub y que `BRK.B` sí.
- Que `profile2` de Finnhub devuelva datos para ETFs (si viene vacío, el título muestra solo el ticker).
- El límite oficial de 60 llamadas por minuto del plan gratuito.

---

## Handoff → security / qa / implementer

### Specs producidas
`SDD_resolver_ticker_gratuito.md` (esta). Realiza CA-31 de `SDD_fuentes_datos_gratuitas.md`; no modifica sus secciones 0 a 18.

### Criterios de aceptación base
CA-RT-1 a CA-RT-24 y CS-RT-1 a CS-RT-12 (secciones 5 y 6), plan por fases con puertas (sección 7), 15 mutaciones (sección 8). `security` revisa sección 5 (en particular CS-RT-2, 3, 5, 6, 11) y los textos fijos de 4.9; `qa` revisa 6 a 10 (fixtures, piso de nodos, lista de tests de HEAD).

### Decisiones de diseño tomadas (para que el `implementer` no las reabra)
- **D-RT-0** La usuaria pidió resolver sin FMP; esto habilita el paso Finnhub `/search` de F3 con las condiciones de la sección 16 anterior.
- **D-RT-1** Cadena: forma → SEC empresas exacto → SEC fondos exacto → Finnhub `/search` (`exchange=US`) → FMP. Un paso se omite si su proveedor no está configurado; sin nada configurado el comportamiento es el de HEAD.
- **D-RT-2** El mapa de fondos se descarga solo en el primer miss de empresas (24 h); un fallo del mapa = "desconocido", nunca "no es fondo".
- **D-RT-3** Clasificación conservadora: `fund` solo con evidencia (SEC mf sin CIK de empresa, o `type` en un conjunto cerrado de Finnhub); FMP nunca clasifica.
- **D-RT-4** Un ETF/fondo no entra al análisis de empresa: ficha de mercado con aviso fijo, sin Gemini, sin botones de escenario/ventana. N/D en lugar de ceros. USD asumido porque `fund` solo nace de rutas de EEUU.
- **D-RT-5** Canónico interno con guion (`BRK-B`); la adaptación a Finnhub (`BRK.B`) solo tras evidencia (R6).
- **D-RT-6** Textos de "nada encontrado": 3 variantes fijas, sin `parse_mode`; la ficha es la única con `parse_mode="Markdown"` y su nombre pasa por `sanitize_third_party_name`.
- **D-RT-7** `_guarded_get` gana `max_bytes` opcional sin tocar el camino por defecto; no se agrega ningún código a `FINNHUB_CODES`.
- **D-RT-8** `Clients.resolver` con default `None`, `fmp_client.search_company` llamado por atributo de módulo y con 3 argumentos posicionales; ningún handler nuevo.
- **D-RT-9** Solo EEUU en Iter-1; Nasdaq Trader queda como candidata de Iter-2 (P-RT-1).
- **D-RT-10** Kill-switch granular `INVESTBOT_FINNHUB_SEARCH=off`; el pipeline no commitea ni despliega sin autorización de la usuaria. Si la captura H-RT-1 contradice un supuesto (valores de `type`, `exchange=US`, símbolo con punto), se emite un spec patch Iter-2 mínimo; a la 3.ª iteración sin cierre se escala a decisión humana.


---

# Sección 16 — Security (Iter-1)  [PREVALECE sobre 0–15 donde contradiga]

Solo lectura sobre HEAD 0840940 (revisados: `finnhub_client.py:343-422`, `sec_edgar_client.py:223-420`, `query_handler.py:105-123,996-1064,1180`, `summary.py:36-100`, `fmp_client.py:95-145`, `fmp_provider.py:28-60`, `fundamentals.py:180-216`, `advanced_command.py:560-575`, `docker-compose.prod.yml:19`). **Veredicto:** diseño base sólido (`params=` de httpx, token por header, `follow_redirects=False`, hosts cerrados, validación fila a fila, cero Gemini). **4 bloqueantes, todos de texto de spec** (B-1..B-4: contradicciones o supuestos falsos que harían fallar un test o abrirían un hueco) y **10 menores**; ninguno exige cambiar la arquitectura.

## 16.1 Triage
| # | Sev. | Tipo | Hallazgo |
|---|---|---|---|
| B-1 | Media | Bloqueante (spec) | 4.1 permite `&` en NAME y CS-RT-1 lo prohíbe; NFKC puede expandir el largo y no se dice si los 60 caracteres se miden antes o después; no se dice qué string viaja en `q` |
| B-2 | Media | Bloqueante (spec) | CA-RT-1 tiene dos casos incorrectos: `"AAPL\n"` llega recortado como `AAPL` (TICKER válido) porque `normalize_query` hace strip y colapsa `\s+` (`query_handler.py:126-131`); `"ſmh"` es categoría `L`, pasa como NAME (NFKC da `smh`) y SÍ llega a Finnhub (inofensivo por `params=`) |
| B-3 | Media | Bloqueante (spec) | `_guarded_get(max_bytes)` especificado a medias: (a) el tope debe contar bytes decodificados (con gzip pocos KiB comprimidos pueden ser cientos de MB); (b) el timeout de httpx es por lectura, no total: un goteo lento consume los 20 s del presupuesto; (c) los errores de stream (`httpx.StreamError`, `DecodingError`) no son todos `RequestError` y hoy solo se captura `RequestError`; (d) sin `from None` en el camino nuevo un traceback puede arrastrar la URL con `q=` del usuario |
| B-4 | Media | Bloqueante (spec) | `INVESTBOT_FINNHUB_SEARCH` falla abierto ("solo `off` apaga"): `OFF`, `false`, `0`, ` off` dejan la búsqueda encendida; un kill-switch debe fallar cerrado |
| M-1 | Baja | Menor | `search_symbols` no revalida la consulta; depende solo de `classify_query` |
| M-2 | Baja | Menor | Nombres de FMP sin sanear en la etiqueta (`m.get('name','')` puede ser `None`); `exact[0]["symbol"]` y `matches[0]["symbol"]` van sin validar a `_ask_escenario` (callback `esc:`); `m.get("symbol","").upper()` falla si no es `str` (`query_handler.py:1011-1031`) |
| M-3 | Baja | Menor | `_MAX_BYTES_FUNDS=4 MiB`; el archivo real mide ~1,24 M caracteres; un cuerpo hostil `[[],[],…]` de 4 MiB da ~1,4 M listas, 80-90 MB transitorios con `mem_limit: 256m` (solo plausible si sec.gov o el TLS se comprometen) |
| M-4 | Baja | Menor | El "reintento no antes de 300 s" puede leerse como válido solo con mapa previo; sin mapa previo y con SEC caída cada ticker desconocido dispararía una descarga; el breaker `sec_edgar` es compartido: un 403/429 del mf bloquea también los estados de EDGAR |
| M-5 | Baja | Menor | No hay caché de resultados de búsqueda; una consulta repetida gasta el bucket de 50/min; un chat puede consumir ~40/min en modo ficha |
| M-6 | Baja | Menor | `sanitize_for_log` solo cubre control ASCII `[\r\n\t\x00-\x1f\x7f]` (no C1, U+2028/2029 ni bidi) |
| M-7 | Baja | Menor | CS-RT-7 prueba 0 llamadas a Gemini pero no que la ficha esquive `ai_rewrite.rewrite_parts` |
| M-8 | Baja | Menor | La ficha no define qué hacer con `yearHigh < yearLow` ni con un solo extremo del rango |
| M-9 | Baja | Menor | Dedupe por símbolo crudo: `BRK.B` y `BRK-B` quedarían como dos candidatos |
| M-10 | Info | Menor | Un único resultado de Finnhub NO exacto para una consulta con forma de ticker se auto-resuelve (tipear `SMHY` y analizar `SMHX` en silencio): integridad, no seguridad |
| BK-1 | Baja | Backlog | `response.json()` sin tope de bytes en quote, profile2, metric y peers (`finnhub_client.py:405`) |
| BK-2 | Baja | Backlog | `fmp_provider.py:44` sin `try/except` (ver 16.5) |

## 16.2 Criterios nuevos (continúan en CS-RT-12)
- **CS-RT-13 (B-1, B-2) Forma de consulta.** TICKER se decide sobre el texto ANTES de NFKC, con `isascii()` previo a `upper()`. NAME: tras NFKC, 2 a 60 caracteres (medido tras NFKC), cada carácter `L*`, `N*` o en `" .,&'-"`. Lo que viaja en `q` es el string NFKC colapsado, nunca el original. `=`, `;`, `%`, `/`, `\`, `?`, `#`, `<`, `>`, `"`, `[`, `]`, `*`, `_`, backtick, control, `Cf` y `M*` suelto → INVALID. Tests (≥12 casos): `"AT&T"` → NAME con un único `q` codificado; `"a&token=x"` → INVALID; `"AAPL\x00"` → INVALID; `"AA​PL"` → INVALID; `"ſmh"` → NAME con `q="smh"` y 0 consultas al mapa SEC como ticker; `"ＳＭＨ"` → NAME con `q="SMH"`; `"㎏"` y una consulta de >60 caracteres solo tras NFKC → INVALID.
- **CS-RT-14 (M-1).** `search_symbols` revalida `query` (1 a 60 caracteres, sin categoría `C*`); si no cumple devuelve `FinnhubReply(None, CODE_NO_DATA)` con 0 peticiones. Test con `"a\nb"`, `"x"*61`, `""`.
- **CS-RT-15 (B-3) Tope de cuerpo real.** (a) cuenta bytes decodificados con `aiter_bytes` (nunca `aiter_raw`); corta si `Content-Length` o el acumulado superan el tope; (b) plazo total `asyncio.wait_for(…, remaining)` sobre conexión más lectura; (c) captura `httpx.HTTPError` y lanza `FinnhubError(CODE_UNAVAILABLE) from None`; (d) sin `logger.exception`/`exc_info`; los 3xx son error. Tests: gzip de 2 KiB que descomprime a 5 MiB (se corta sin acumular más de tope + 1 chunk); goteo lento (`CODE_UNAVAILABLE` dentro del presupuesto); `ReadError` y `DecodingError` a mitad de stream (el breaker registra transitorio); `caplog` sin key ni `q`.
- **CS-RT-16 (M-2) Etiquetas y callbacks, todas las fuentes.** Una función pura `build_button(symbol, name, kind)` para SEC, Finnhub y FMP: nombre por `_clean_text`, ≤60 caracteres incluyendo el sufijo ` (ETF/fondo)`, nunca vacío ni `"None"`, `len(callback_data.encode()) <= 64`. El símbolo se valida (`isinstance(str)` y `fullmatch` de `_TICKER_CALLBACK_RE`) ANTES de decidir exacta/única/varias. Tests: FMP con nombre `"‮evil\n*_`["`, de 500 caracteres y `None`; FMP con símbolo `"BTC/USD"`, `"EURUSD=X"`, no-`str` y de 40 caracteres → descartado sin excepción; callbacks forjados `tk:../../x`, `tk:aapl%0a`, `tk:ſmh`, `tk:` + 11 caracteres, `tk:AAPL\n` → `INVALID_BUTTON_MSG`, 0 peticiones; el estado de resolución no se guarda en `context.user_data`/`chat_data` (dos chats con el mismo símbolo no comparten estado salvo la caché pública).
- **CS-RT-17 (B-4) Kill-switch cerrado.** `strip().casefold()`; `""` o `on` → activa; `off` → apagada; cualquier otro valor → apagada y `logger.warning` fijo (sin el contenido del valor). Sin `FINNHUB_API_KEY` válida no hay llamadas. Test parametrizado con `OFF`, `0`, `false`, `no`, `" off "`, `"of"`, `"on "`.
- **CS-RT-18 (M-5) Caché de búsqueda.** `OrderedDict` ≤128 entradas; TTL 600 s con candidatos, 120 s para vacíos válidos; no se cachean errores ni degradaciones. Clave = `q` NFKC colapsado en minúsculas, sin `chat_id`. Valor = solo la tupla de `Candidate` validada. Tests: reloj inyectable; la entrada 129 expulsa la más antigua; dos chats, misma consulta → 1 petición; degradación seguida de éxito no queda cacheada.
- **CS-RT-19 (M-3, M-4) Mapa mf contenido.** `_MAX_BYTES_FUNDS = 2 MiB`; descarga y parseo con el mismo semáforo que el mapa de empresas; el reintento de 300 s aplica también SIN mapa previo (`fund_retry_at` se consulta siempre); un 403/429 del mf abre el breaker `sec_edgar` compartido (documentarlo). Tests: SEC caída y 50 tickers desconocidos → ≤1 intento cada 300 s; cuerpo hostil de 2 MiB `[[],…]` medido con `tracemalloc` (el límite lo fija `qa`; referencia sugerida 50 MB); mapa mf caído → `funds_known=False`, `is_fund=False`.
- **CS-RT-20 (M-8, M-9) Integridad de la ficha.** El rango de 52 sem. se muestra solo con ambos extremos y `low <= high`; si no, "N/D". Un precio presente con rango ausente se muestra igual. La beta puede ser negativa. Dedupe por símbolo canónico (`.`→`-`). Tests: `yearHigh<yearLow`, un solo extremo, `inf`/`NaN`, `c=0` → "N/D", nunca `$0.00`.
- **CS-RT-21 (M-7) Aislamiento de la ficha.** Con `ai_rewrite.rewrite_parts` y `gemini_client` parcheados para lanzar, una consulta de fondo no los llama. Sin `ExplanationContext` ni teclado `xp:`. Una ficha con nombre hostil (`*`, `_`, `` ` ``, `[`, `\`, bidi) parsea sin `BadRequest`; incluir un test con `\` final antes del espacio.
- **CS-RT-22 (M-6) Logs.** `_CONTROL_CHARS_RE` pasa a cubrir `[\x00-\x1f\x7f-\x9f​-‏ -‮⁦-⁩﻿]`; el test CWE-117 existente sigue verde. `caplog` en los 6 escenarios de CS-RT-8 con un marcador único en la consulta: no aparece en `symbol_resolver`, `finnhub_client` ni `sec_edgar_client`.
- **CS-RT-23 Cota de llamadas por mensaje.** Contador por host en `MockTransport`. Una consulta de nombre hace ≤1 petición a `www.sec.gov`, ≤1 a `finnhub.io/api/v1/search` y ≤1 a `financialmodelingprep.com/stable/search-symbol`. Una ficha hace ≤3 a Finnhub y ≤2 a FMP y consume exactamente 1 token del limitador por mensaje. Un `tk:` de fondo no excede esa cota.
- **CS-RT-24 (M-10) Confirmación de no-exacto.** Si la consulta tiene forma de TICKER y el único resultado de Finnhub no coincide tras canonicalizar, se devuelve `choices` con 1 botón en vez de auto-resolver. Puede pasar a backlog si el producto prefiere menos fricción (decisión: BACKLOG por defecto).
- **CS-RT-25 (/avanzado, R5).** Con `kind_of == "fund"`, `NOT_APPLICABLE_MSG` se responde después del limitador existente (mismo consumo de hoy) y antes de cualquier petición a Finnhub, FMP o Gemini. Con `resolver=None` no cambia nada.

## 16.3 Correcciones puntuales a la spec (texto exacto de reemplazo; PREVALECEN)
- **C-1 (sección 4.1, viñeta NAME).** Reemplazar la viñeta completa por: "**NAME:** se calcula `nfkc = unicodedata.normalize("NFKC", normalized)` y se colapsan espacios. Debe tener entre 2 y **60** caracteres (`MAX_SEARCH_QUERY_CHARS`), medido sobre `nfkc`. Cada carácter debe ser de categoría `L*` o `N*`, o estar en `" .,&'-"`. Cualquier otro (`=`, `;`, `%`, `/`, `\`, `?`, `#`, `<`, `>`, `"`, `[`, `]`, `*`, `_`, backtick, control, `Cf`, `M*` suelto) hace la consulta INVALID. Pasa también un ISIN/CUSIP (alfanumérico). El valor que viaja como `q` es `nfkc`, nunca el texto original. La forma TICKER se decide sobre el texto ANTES de NFKC (con `isascii()` previo a `upper()`), de modo que `ſmh` o `ＳＭＨ` nunca se tratan como ticker: son NAME, con `q` igual al texto NFKC."
- **C-2 (CS-RT-1).** Reemplazar la lista de caracteres prohibidos por: "INVALID, más de 60 caracteres tras NFKC, control, `%`, `/`, `\`, `?`, `#`, `=`, `;`, `<`, `>`, comillas dobles, `[`, `]`, `*`, `_`, backtick o `Cf`: cero peticiones a esos hosts (solo FMP, como hoy). `&` está permitido en NAME (por ejemplo `AT&T`) porque viaja solo en `params=`."
- **C-3 (CA-RT-1, última parte).** Reemplazar el caso por: "`"a&token=x"`, `"AAPL\x00"`, `"AA​PL"`, `"x"*61`, `"a_b"`, `"<b>"`, `"../../x"` → INVALID, 0 peticiones a SEC/Finnhub. `"ſmh"`, `"ıbm"` y `"ＳＭＨ"` → NAME con `q` NFKC y 0 consultas al mapa SEC como ticker. `"AAPL\n"` llega ya recortado como `AAPL` (TICKER válido) porque `normalize_query` hace strip."
- **C-4 (sección 4.10, kill-switch).** Reemplazar "solo el valor `off` desactiva …" por: "`INVESTBOT_FINNHUB_SEARCH` se lee con `strip().casefold()`. Vacío o `on` la deja activa. `off` la desactiva. **Cualquier otro valor la desactiva** (falla cerrado) y emite un `warning` fijo. Vaciar `FINNHUB_API_KEY` sigue apagando todo Finnhub." Actualizar P-RT-6 y H-RT-3 punto 2 en el mismo sentido.
- **C-5 (sección 4.2).** Cambiar `_MAX_BYTES_FUNDS = 4 MiB` por `2 MiB` (hoy ~1,3 MB). Agregar al final del párrafo de caché: "El reintento de 300 s tras un fallo de descarga aplica con y sin mapa previo. La descarga y el parseo comparten con el mapa de empresas el mismo semáforo (una sola descarga+parseo grande a la vez)." En R-RT-5 añadir: "El peor caso hostil con tope de 2 MiB (`[[],…]`) se mide en CS-RT-19."
- **C-6 (sección 4.3, viñeta de `max_bytes`).** Reemplazar por: "Con valor, lee con `client.stream(...)` bajo un plazo total `asyncio.wait_for(…, remaining)`, cuenta bytes decodificados con `aiter_bytes`, corta si `Content-Length` o el acumulado superan el tope (resultado = `CODE_UNAVAILABLE` + outcome transitorio; no se agrega ningún código al enum cerrado `FINNHUB_CODES`) y recién entonces `json.loads`. Captura `httpx.HTTPError` y lanza `FinnhubError(...) from None`; no usa `logger.exception`."
- **C-7 (sección 4.3, parseo defensivo).** Añadir: "`search_symbols` revalida su `query` (1 a 60 caracteres, sin categoría `C*`) y devuelve `FinnhubReply(None, CODE_NO_DATA)` sin red si no cumple. El dedupe es por símbolo canónico (`.`→`-`)."
- **C-8 (sección 4.4, paso FMP).** Reemplazar el "cambio mínimo de endurecimiento" por: "Endurecimiento: antes de decidir exacta/única/varias, se descartan los candidatos FMP cuyo `symbol` no sea `str` o no pase `_TICKER_CALLBACK_RE` con `fullmatch`. Así ningún símbolo sin validar llega a `esc:`/`vent:`."
- **C-9 (sección 4.5).** Reemplazar por: "`build_button(symbol, name, kind)` única para SEC, Finnhub y FMP: nombre por `_clean_text`, hasta 60 caracteres incluyendo el sufijo ` (ETF/fondo)`, nunca vacío ni `"None"`, `len(callback_data.encode()) <= 64`. Las etiquetas son texto plano."
- **C-10 (CS-RT-7).** Añadir al final: "Con `ai_rewrite.rewrite_parts` parcheado para lanzar, una consulta de fondo no lo llama."
- **C-11 (CS-RT-8).** Cambiar "(salvo el log existente ya saneado con `sanitize_for_log`)" por "(salvo el log existente `Consulta recibida`, saneado con `sanitize_for_log` ampliado según CS-RT-22)".
- **C-12 (sección 8, mutaciones).** Añadir: M-RT-16 enviar el texto original en `q` en vez del NFKC → CS-RT-13; M-RT-17 `aiter_bytes` → `aiter_raw` en el stream de Finnhub → CS-RT-15 (gzip bomb); M-RT-18 kill-switch que falla abierto (solo `off` apaga) → CS-RT-17.

## 16.4 Respuestas a los puntos 1–9 (resumen)
(1) Inyección y SSRF: bien en lo esencial (`q` y `exchange` por `params=`, `BASE_URL`/`FUNDS_URL` constantes, `_check_url` valida esquema y host, `follow_redirects=False` en `_guarded_get` y `_stream_body`); con B-1..B-3 queda cerrado; mapa mf: parseo en hilo ya existe, RAM estimada ~3 MB retenidos y ~10 MB transitorios (el riesgo es solo el peor caso hostil, M-3, por eso el tope baja a 2 MiB). (2) Token: header, `_valid_key` rechaza CR/LF, los `raise … from None` existentes son correctos; falta replicarlos en el camino de stream (B-3d); el parseo de `/search` (25 ítems, 10 devueltos, tipos, largos, `type` solo para clasificar) está bien. (3) Salida: `sanitize_third_party_name` elimina `Cf`, convierte `Cc/Zl/Zp` en espacio, acota a 100 y escapa `_*`[` (`summary.py:57-86`); el callback es stateless (`tk:{símbolo}`, ≤13 bytes ASCII, límite 64) y `handle_disambiguation` valida con `fullmatch` (`query_handler.py:121`); no hay estado por `chat_id` ni IDOR; un callback forjado equivale a tipear el ticker; gap: etiquetas de FMP y camino exact/single sin validar (M-2). (4) Kill-switch/DoS: 401/402/403/429 abren el breaker compartido porque `/search` pasa por `_guarded_get`; el bucket local de 50/min evita llegar al 429 real; cota por mensaje: ≤1 búsqueda SEC mf, ≤1 Finnhub, ≤1 FMP; una ficha hace ≤3 Finnhub y ≤2 respaldos FMP; faltan caché (M-5), criterio explícito de cota (CS-RT-23) y kill-switch cerrado (B-4). (5) Ficha ETF: `_num`/`_positive` ya rechazan NaN, inf, bool y cadenas, y `_positive` convierte el 0 de símbolos desconocidos en `None`; faltan M-7 y M-8; `FUND_NOTICE` no tiene especiales Markdown y `FUND_DISCLAIMER` va entre `_…_` sin `_`/`*` internos; sin riesgo con `_classify_lines` porque la ficha no pasa por rewrite. (6) Fugas: resolver y clientes nuevos solo registran enums y enteros; el único log con texto del usuario es el existente "Consulta recibida" (`query_handler.py:1001`), ya saneado; falta M-6. (7) Compatibilidad: keyword con default y `Clients.resolver=None` correctos; `INVESTBOT_FINNHUB_SEARCH`: B-4. (8) Términos: Finnhub uso personal ya aceptado; SEC: una descarga mf cada 24 h queda muy por debajo del límite de acceso justo; el único riesgo es bloqueo de IP por 403/429 (M-4).

## 16.5 FMPError que llega crudo al usuario con texto equivocado (punto 9)
`str(FMPError)` llega al usuario en `query_handler.py:1005`, `query_handler.py:1180`, `advanced_command.py:568` y, como origen, `fmp_provider.py:44`. **`fmp_provider.py:44` (causa raíz):** es el único `get_income_statement` sin `try/except` (las llamadas en las líneas 37, 55, 77 y 120 sí lo tienen). No es bloqueante si el choke point de fondos cubre SMH, pero un ETF o fondo que ni SEC mf ni Finnhub clasifiquen (cripto-ETP, ETFs extranjeros) seguirá viendo "no está disponible en el plan gratuito de FMP". **Fix recomendado:** envolverlo con el patrón de las líneas 37-38 (`except fmp_client.FMPError: annual_income = []`); el mensaje final de ese camino pasa al aborto genérico honesto de `query_handler.py:343`; incluirlo en R4 como corrección menor si ningún test de HEAD fija el 402 de ese camino; si lo fija, queda como BK-2. **Otros caminos:** `query_handler.py:307-308` (sin `market_data`): `get_quote`/`get_profile` de un ETF con 402 muestra el mismo texto premium (el choke point de fondos lo cubre cuando el ticker es reconocido); `fundamentals.py:213-214` (`raise last_exc`) propaga la última excepción de cualquier proveedor (con EDGAR caído y FMP 402 el usuario ve el texto de FMP aunque la causa sea EDGAR; backlog, fuera de esta spec); búsqueda: `/search-symbol` con 402 "símbolo premium" produce "Este ticker no está disponible…" porque `params` no trae `symbol` (aceptable en Iter-1; un mensaje fijo propio sería una mejora de texto). Ninguna de estas rutas expone secretos: el riesgo es de honestidad del texto, no de fuga.

## 16.6 Puertas de seguridad por fase
Con C-1 a C-12 aplicadas, el implementer puede ejecutar R1 a R5 sin volver a preguntar: **R1:** CS-RT-1, 11, 13, 19; **R2:** CS-RT-2, 3, 4, 5, 8, 10, 14, 15; **R3:** CS-RT-6, 9, 16, 17, 18, 22, 23; **R4:** CS-RT-7, 20, 21; **R5:** CS-RT-25. Por la regla 3, lo que `security` encuentre en la validación post-R1..R5 es backlog del siguiente run. BK-1, BK-2 y CS-RT-24 (M-10) se registran ahora como backlog.

## 16.7 NO VERIFICADO
Finnhub: el `type` real para ETFs, que `/search` sea gratis en el plan de la usuaria, el tope real de resultados y el 60/min del plan gratuito. SEC: si `company_tickers_mf.json` trae la clave `fields` (la spec ya es tolerante). Memoria: las cifras de 3 MB retenidos, 10 MB transitorios y 80-90 MB en el peor caso son estimaciones por conteo de objetos de Python (CS-RT-19 pide medirlas con `tracemalloc`). Código existente: no se verificó si algún test de HEAD fija el 402 de `fmp_provider.py:44`, ni si `esc:`/`vent:` revalidan el símbolo con `_parse_ticker_from_callback` (relevante para M-2).

---

# Sección 17 — QA (Iter-1)  [PREVALECE sobre 0–16 donde contradiga]

Momento 1 sobre HEAD 0840940, solo lectura. Temporales en `scratchpad/rt/` (classify.py, mem.py, gz.py, repo/ = copia con 4 cambios).

## 17.0 Evidencia ejecutada
- Suite base: **4294 passed, 4 skipped en 10,4 s** (4298 nodos). `preserve.py 0840940`: OK, 93 archivos.
- Copia con 4 cambios representativos (filtro C-8 en `handle_text`; etiqueta acotada a 60 sin `None`; `_CONTROL_CHARS_RE` ampliado; `try/except FMPError` en `fmp_provider.py:44`): **4294 passed, 4 skipped; ningún test de HEAD se rompió.**
- NO VERIFICADO: parseo real de `/search` y `company_tickers_mf.json`; matriz exacta/única/varias/ninguna (solo lectura); desvío de fondos en `_run_analysis`, wiring de `bot.py`, `finnhub_client(max_bytes)`; cobertura `--cov`; reloj inyectable de `SecGate`; si `docker-compose.prod.yml` pasa `INVESTBOT_FINNHUB_SEARCH`; tamaño del frozenset (~3 MB estimado).

## 17.1 Bloqueantes de texto (reemplazos que PREVALECEN)
- **Q-B1.** `㎏` es NAME con `q="kg"`, no INVALID. En CS-RT-13 y C-3: "`"㎏"` → NAME con `q="kg"`; `"㎏"*31` (62 caracteres tras NFKC) → INVALID por largo".
- **Q-B2.** Agregar al final de C-1: "El orden es: `normalize_query` → ¿ASCII y forma TICKER? → NFKC → colapsar espacios y `strip` → largo 2..60 → alfabeto → debe contener al menos un carácter `L*` o `N*` (`"--"`, `".."` → INVALID). Los tests de `classify_query` pasan la entrada por `normalize_query` primero. Un test aparte fija que `classify_query("AAPL\n")` llamada directo devuelve INVALID."
- **Q-B3.** 4.4, paso FMP: "La selección exacta/única/varias usa la regla de HEAD (`symbol.upper() == normalized.upper()`), sin equivalencia `.`↔`-` y sin canonicalizar los símbolos de FMP. A `search_company` siempre se le pasa `normalized` (3 posicionales), nunca el NFKC. La canonicalización `.`→`-` aplica solo a SEC y Finnhub." CA-RT-2: "mismos textos, mismo `callback_data` y mismos botones salvo la etiqueta, que se acota a 60 y se sanea (C-9)."
- **Q-B4.** 4.4 paso 3 (iii) → "2 o más resultados y ninguna exacta → `choices` con los 5 primeros, en el orden de Finnhub". M-RT-8 = ignorar la exacta cuando hay más de un resultado debe fallar CA-RT-6. M-10/CS-RT-24 fuera de Iter-1.
- **Q-B5.** Test de gzip de CS-RT-15(a): respuesta con `stream=` (subclase de `httpx.AsyncByteStream`, chunks gzip de 1 KiB; `content=` decodifica eager y no sirve). El stream cuenta bytes comprimidos entregados; tras superar el tope decodificado (256 KiB) el cliente deja de iterar: `bytes_entregados < len(gzip)` y resultado `FinnhubReply(None, CODE_UNAVAILABLE)`. M-RT-17 debe fallar. Vale igual para CA-RT-11/CS-RT-5 con cuerpo plano de 300 KiB. ("tope + 1 chunk" queda derogado.)
- **Q-B6.** CS-RT-19 (límite de memoria, `tracemalloc`, pico de `json.loads` + `_validate_fund_map`): realista 27.000 filas/~1,3 MB → pico ≤ 16 MB; hostil 2 MiB `[[],…]` → pico ≤ 64 MB. Medido: realista 8,6 MB pico (7,3 retenidos); hostil 47,2 MB pico (45,1 retenidos). El tope de filas no protege memoria (islice ocurre tras `json.loads`); el tope real es el de bytes.

## 17.2 Menores
- **Q-M1.** Antes del NFKC: U+2018/2019 → `'`, U+2010–2015 → `-`. Tests `Macy’s` → NAME `Macy's`, `Coca–Cola` → NAME `Coca-Cola`. Paréntesis siguen INVALID (decisión de producto, 17.9-5).
- **Q-M2.** `ＳＭＨ`/`ſmh` son NAME sin consultar el mapa SEC (decisión TICKER previa al NFKC); aceptado, documentarlo en CA-RT-1.
- **Q-M3.** Borrar de CA-RT-1 las entradas `"AAPL\n"` y `"ſmh"` (sustituidas por C-3).
- **Q-M4.** CS-RT-23: "TICKER con miss local: ≤2 peticiones a `www.sec.gov` (empresas + mf) solo con mapas fríos, 0 con ambos cargados. NAME: 0 a `www.sec.gov`." CA-RT-4 siembra `seed()` de empresas.
- **Q-M5.** Las cachés (búsqueda y `kind_of`) son atributos de instancia de `SymbolResolver`, nunca globales de módulo (CS-RT-18 y 4.4).
- **Q-M6.** CS-RT-22: regex con escapes `\x00-\x1f\x7f-\x9f​-‏ -‮⁦-⁩﻿` (no literales invisibles).
- **Q-M7.** CA-RT-23: `passed = 4294 + N_nuevos`, `skipped = 4`, `failed = 0`; ids de HEAD (`--collect-only -q`) ⊆ ids finales.
- **Q-M8.** 4.9: `result` ausente/no lista = `sin_dato` (degradación); `{"count":0,"result":[]}` = "corrió bien".
- **Q-M9.** CA-RT-10: los 25 ítems procesados se cuentan antes de filtrar (testear con ítems válidos).
- **Q-M10.** `Clients.resolver` con `field(default=None, repr=False)` (4.10).
- **Q-M11.** Quitar el preámbulo "Tres avisos…" antes del freeze.

## 17.3 Tests de HEAD modificables
**Lista cerrada: vacía (0).** Ningún test de HEAD fija el 402 de `fmp_provider.py:44`: su corrección entra en R4a como corrección menor (no BK-2), con test propio (módulo al 100 %). Al cierre de cada fase: `collect-only` ⊇ ids de HEAD (`comm -23 head_ids.txt after.txt` vacío) y `preserve.py 0840940` OK.

## 17.4 Memoria mf
Tabla en 17.1 Q-B6. Archivo de 48.000 filas ≈ 2,28 MB no cabe en 2 MiB (margen 1,6× sobre hoy): al cortar el tope, `logger.warning` fijo sin cuerpo.

## 17.5 Criterios QA
Unit ≈65 %, integration ≈30 % (MockTransport por host con contador por host/ruta), E2E ≈5 %. Sin red real. Cobertura 100 % líneas y ramas de `symbol_resolver.py`, `fund_card.py` y lo nuevo en `sec_edgar_client`, `finnhub_client`, `market_data`, `query_handler`; módulos hoy al 100 % no bajan (tabla base antes de R1). Trazabilidad `tests/test_traceability_rt.py`: `NAME_RE = ^test_rt_(ca|cs)(\d+)(?=_|$)`, `CA_AUTO = tuple(range(1,22)) + (24,)`, `CS_AUTO = tuple(range(1,24)) + (25,)`; CA-RT-22/23 manuales; CS-RT-24 backlog; `FASES_ACTIVAS` + `IDS_POR_FASE`. Casos obligatorios: happy (AAPL por SEC, smh como fondo, semiconductor 5 botones), límite (60 casos de classify, /search 0/1/25/40 ítems, ficha `c=0`/rango inválido/NaN/inf, caché 129/257, tope 256 KiB y +1), error (401/402/403/429/500/timeout/JSON roto/ReadError/DecodingError → degrada a FMP), alto riesgo (empresa nunca recibe ficha, "plan gratuito" nunca para un fondo, sin consulta/key en logs, sin Gemini/ai_rewrite con fondos, `a&token=x` nunca llega a Finnhub). Salida: 0 flaky, `PYTHONHASHSEED` 0..9, orden inverso, `-W error` en archivos nuevos (3 corridas).

## 17.6 Fases (cada una con suite completa verde, collect ⊇ HEAD, preserve OK)
| Fase | Contenido | Tests |
|---|---|---|
| R1 | `classify_query`, `canon_symbol`, `build_button`, selección pura; SEC mf (`FUNDS_URL`, `_validate_fund_map`, caché, `lookup_ticker`, `fund_retry_at`); `rt_helpers.py`; traceability | ≈90 |
| R2 | `finnhub_client.search_symbols`, `_guarded_get(max_bytes)`, `market_data.fetch(blocks)` | ≈70 |
| R3a | `SymbolResolver` (cadena, `kind_of`, caché, notas), sin tocar handlers | ≈55 |
| R3b | `Clients.resolver`, `handle_text`/`tk:`, mensajes 4.9, `bot.py`, kill-switch, `_CONTROL_CHARS_RE` | ≈45 |
| R4a | `fund_card.py` + corrección `fmp_provider.py:44` | ≈30 |
| R4b | `_run_fund_card`, desvíos en `handle_text`, `tk:`, `_run_analysis` | ≈25 |
| R5 | README, `.env.example`, `/avanzado` pre-chequeo | ≈15 |
Delta esperado +330 nodos (250–420) ≈ 4630. Sospechoso: <+200, >+450, skipped ≠ 4, id de HEAD ausente. Suite ≤ 20 s.
Mutaciones M-RT-1..18 según sección 8 y C-12, más: **M-RT-19** canonicalización/equivalencia `.`↔`-` en el paso FMP → CA-RT-2; **M-RT-20** `search_company` con kwargs o NFKC → CA-RT-2 (fake de HEAD `fake_search(client,key,q)`); **M-RT-21** `build_button` sin tope de 60 → CS-RT-16. Mapeo mutación→test: M-RT-1→casos `AAPLXYZ9`/`SMH!`; 2→CS-RT-2; 3→CS-RT-3; 4→CA-RT-11 (300 KiB); 5→CA-RT-14; 6→CA-RT-15; 7→CA-RT-5; 8→CA-RT-6; 9→CA-RT-13; 10→CA-RT-10/CS-RT-6/16; 11→CA-RT-7; 12→CA-RT-17; 13→CA-RT-18; 14→CA-RT-4; 15→CA-RT-12; 16→CS-RT-13 (`ſmh`→`smh`); 17→CS-RT-15; 18→CS-RT-17.

## 17.7 Fixtures sintéticos
`tests/rt_helpers.py`: `search_body(items, count=None)`, `mf_body(symbols, fields=True)` (CIK/series inventados), `Clock`; variantes hostiles generadas en código; memoria con `random.Random(0)`; gzip/goteo con `AsyncByteStream`. `tests/fixtures/rt/` ≤ 2 JSON mínimos. Capturas reales de la usuaria quedan fuera del repo; si difieren, spec patch Iter-2.

## 17.8 Prueba manual en el VPS (H-RT-3; rollback imagen `prev-0840940`)
SMH/VOO/SPY → ficha de fondo (log `resolver shape=TICKER source=sec status=resolved`, descarga mf la 1ª vez, sin `search-symbol`; SPY NO VERIFICADO qué mapa); AAPL/MELI → análisis normal sin búsquedas; `semiconductor` → ≤5 botones con sufijo "(ETF/fondo)", 1 petición `/search`; `apple` → botones (o auto-resuelve si hay 1, M-10 backlog); `BRK.B` → `BRK-B` sin búsquedas; `nestle` → botones o texto de mercados EEUU, sin FMP si Finnhub dio candidatos; `zzzzqq` → "No encontré ninguna empresa ni fondo…" (`status=none`); `/avanzado SMH` → `NOT_APPLICABLE_MSG` sin llamadas externas. Rollback: `INVESTBOT_FINNHUB_SEARCH=off` → `nestle` solo FMP. `docker stats` ≈ +10 MB. Logs sin key/UA/cuerpos/consulta (salvo `Consulta recibida`).

## 17.9 Preguntas para el architect (resolver en Sección 18)
1. ¿Qué viaja en `q` para TICKER con miss local (normalized, canónico con guion, NFKC)? Sugerido: NFKC sin guion canónico.
2. Formato de log del resolver (propuesto `resolver shape=%s source=%s status=%s n=%d`).
3. Cachés como atributos de instancia (Q-M5).
4. ¿`docker-compose.prod.yml` pasa `INVESTBOT_FINNHUB_SEARCH`? (verificar)
5. Paréntesis en NAME (`Alphabet (Class A)`).
6. Reloj inyectable en `SecGate` para `fund_retry_at`.
7. Aceptar R3→R3a/R3b y R4→R4a/R4b.

---

# Sección 18 — Consolidación y SCOPE FREEZE (Iter-1)  [PREVALECE: 18 > 17 > 16 > 0–15]

Cierre del Momento 1 sobre HEAD 0840940. Sin decisiones nuevas de arquitectura. Si 16 y 17 se contradicen gana 17 (midió); si 17 y 18 se contradicen gana 18. La tabla 18.2.2 es el único texto operativo en caso de duda.

## 18.1 Respuestas a las 7 preguntas de 17.9
1. **`q`:** string NFKC con espacios colapsados (C-1 + Q-B2), sin pasar a guion canónico (`brk.b` viaja como `brk.b`). Para TICKER (ASCII) `q == normalized`. La canonicalización `.`→`-` solo compara exactitud y fija el símbolo resuelto. Clave de caché de búsqueda: `q.casefold()`.
2. **Log:** `resolver shape=%s source=%s status=%s n=%d` en INFO, una línea por resolución (`shape` TICKER|NAME|INVALID; `source` sec|finnhub|fmp|none; `status` resolved|choices|none|error; `n` entero). Nada más.
3. **Cachés** (búsqueda y `kind_of`): atributos de instancia de `SymbolResolver.__init__`; prohibido estado global. Test: dos resolvers no comparten caché.
4. **Variables en prod (verificado):** `docker-compose.prod.yml:14` y `docker-compose.yml:8` usan `env_file: - .env`, sin bloque `environment:` → NO se toca ningún compose. Ausente o vacío = búsqueda activa. El `.env` se lee al crear el contenedor: cambiarlo exige `up -d --no-build --force-recreate`. R5: agregar `INVESTBOT_FINNHUB_SEARCH=` (vacía = activa, con comentario de valores) a `.env.example`; corregir H-RT-3 punto 2 (cualquier valor distinto de vacío u `on` apaga la búsqueda). Un typo apaga la búsqueda y el `warning` fijo de arranque lo delata.
5. **Paréntesis en NAME:** INVALID en Iter-1 (va solo a FMP como hoy). Backlog BL-5.
6. **Reloj:** `SecGate` ya tiene `now` y `sleep` inyectables (`sec_edgar_client.py:105-106`); `fund_retry_at` usa `self.now()`; no cambia la firma.
7. **R3→R3a/R3b y R4→R4a/R4b:** aceptado.

## 18.2 Triage
### 18.2.1 Disposición
B-1..B-4, M-1..M-9, Q-B1..Q-B6, Q-M1..Q-M11 y C-1..C-12: **aceptados** (con precisiones de 18.2.2; M-2: la selección de FMP queda como en HEAD por Q-B3; Q-M7: CA-RT-23 como `passed = 4294 + N`, `skipped = 4`, `failed = 0`, ids de HEAD ⊆ finales; Q-M8, Q-M9, Q-M10 y Q-M11 según 17.2; el preámbulo "Tres avisos…" ya fue borrado). **M-10/CS-RT-24: rechazado para Iter-1 → BL-1.** BK-1 → BL-2. **BK-2: absorbido en R4a** (ningún test de HEAD fija el 402). M-RT-16..21 aceptadas.

### 18.2.2 Tabla de texto vigente
| Tema | Texto vigente |
|---|---|
| **Clasificación** | `classify_query` pura, orden exacto: (1) `normalize_query` (strip, colapso `\s+`, 1..100). (2) Si ASCII (`isascii()` antes de `upper()`) y `fullmatch` `[A-Z0-9]{1,6}(-[A-Z0-9]{1,2})?` sobre `normalized.upper().replace(".", "-")` → **TICKER** (reusa `_normalize_ticker`). (3) Si no: mapear U+2018/2019→`'` y U+2010..2015→`-`, NFKC, colapsar espacios y `strip`. (4) Largo 2..60. (5) Cada carácter `L*`/`N*` o en `" .,&'-"`. (6) Al menos un `L*`/`N*` (`"--"`, `".."` INVALID). Cumple todo → **NAME**; el resto **INVALID** (control, `Cf`, `M*` suelto, `= ; % / \ ? # < > " [ ] * _`, backtick, paréntesis, largo). `classify_query("AAPL\n")` directo = INVALID. `㎏` → NAME `q="kg"`; `"㎏"*31` INVALID. |
| **`q`** | TICKER con miss local: `normalized`. NAME: NFKC colapsado de (3)-(4). Nunca el original ni el canónico con guion. INVALID: sin `q`. Solo `params={"q":..., "exchange":"US"}`. `search_symbols` revalida `q` (1..60, sin `C*`) y si falla devuelve `FinnhubReply(None, CODE_NO_DATA)` sin red. |
| **Qué ve FMP** | `fmp_client.search_company(self._fmp_http, self._fmp_api_key, normalized)`: 3 posicionales, `fmp_client` por atributo de módulo; nunca NFKC, kwargs ni canónico. |
| **Selección FMP** | Regla de HEAD: exacta `symbol.upper() == normalized.upper()` (sin equivalencia `.`↔`-`), luego única, ninguna, varias (5). Antes se descartan candidatos cuyo `symbol` no sea `str` o no pase `_TICKER_CALLBACK_RE.fullmatch` (C-8). Sin canonicalizar. |
| **Selección SEC/Finnhub** | Símbolo canonicalizado `.`→`-`. SEC: con CIK empresa; sin CIK y en mf fondo; en ambos empresa. Finnhub: dedupe canónico; (i) exacta gana aunque haya más; (ii) un solo resultado se resuelve (M-10 backlog); (iii) 2+ sin exacta → `choices` con los 5 primeros en orden de Finnhub; (iv) 0 o degradación → FMP. |
| **Cadena** | D-RT-1: forma, SEC empresas, SEC mf, Finnhub `/search`, FMP. Paso omitido si el proveedor no está configurado. Con candidatos de Finnhub no se llama FMP. `FMPError` sin otros resultados → `status="error"` con `str(exc)` literal. |
| **Botones** | `build_button(symbol, name, kind)` única (SEC/Finnhub/FMP): nombre por `_clean_text`, ≤60 incluyendo sufijo ` (ETF/fondo)`, nunca vacío ni `"None"`, `tk:{symbol}` ≤64 bytes, símbolo validado antes de decidir; texto plano. |
| **Caps** | Finnhub `/search`: 256 KiB decodificados (`aiter_bytes`, nunca `aiter_raw`), corte por `Content-Length`, plazo total `asyncio.wait_for(..., remaining)`, `httpx.HTTPError`→`FinnhubError(CODE_UNAVAILABLE) from None`, sin `logger.exception`; 25 ítems procesados (contados antes de filtrar), 10 devueltos, 5 botones. SEC mf: 2 MiB streaming, 100.000 filas, `_MIN_ENTRADAS_FONDOS=1000`, mismo semáforo y breaker `sec_edgar`; si el tope corta, `logger.warning` fijo sin cuerpo. Memoria (`tracemalloc`): realista 27.000 filas ≤16 MB; hostil 2 MiB `[[],…]` ≤64 MB. Criterio gzip: el cliente deja de iterar (`bytes_entregados < len(gzip)`) y devuelve `FinnhubReply(None, CODE_UNAVAILABLE)`; test con `stream=`/`AsyncByteStream`. |
| **Kill-switch** | `INVESTBOT_FINNHUB_SEARCH` en `bot.py::build_application` con `strip().casefold()`: vacío/ausente/`on` activa; `off` apaga; otro valor apaga + `warning` fijo único al arrancar sin el valor. Sin `FINNHUB_API_KEY` válida no hay llamadas. 401/402/403/429 abren el breaker compartido y se cae a FMP sin error visible. |
| **Caché búsqueda** | Instancia, `OrderedDict` ≤128, TTL 600 s con candidatos / 120 s vacío válido; no se cachean degradaciones ni errores; clave `q.casefold()`, sin `chat_id`; valor = tupla de `Candidate` validada; solo paso Finnhub. |
| **Caché `kind_of`** | Instancia, `OrderedDict` ≤256, TTL 24 h con reloj inyectable, símbolos validados, `name` ≤100; sin red si el mapa SEC está cargado; `unknown` si nada lo sabe. |
| **Cota por mensaje** | NAME: 0 a `www.sec.gov`, ≤1 a `finnhub.io/api/v1/search`, ≤1 a `search-symbol` de FMP. TICKER con miss: ≤2 a `www.sec.gov` con mapas fríos, 0 con ambos cargados. Ficha: ≤3 Finnhub, ≤2 FMP, exactamente 1 token del limitador. |
| **Logs** | Resolver: formato de 18.1-2. Clientes: solo endpoint, status, enums, enteros. Sin consulta, cuerpo, key ni UA. Única línea con texto del usuario: `Consulta recibida`, saneada con `_CONTROL_CHARS_RE` ampliado (escapes `\x00-\x1f\x7f-\x9f​-‏ -‮⁦-⁩﻿`); test CWE-117 existente sigue verde. |
| **Ficha** | Rango 52 sem. solo con ambos extremos y `low<=high`, si no "N/D"; precio presente con rango ausente se muestra; beta puede ser negativa; `c=0`/inf/NaN → "N/D", nunca `$0.00`; nombre por `sanitize_third_party_name`; sin `ExplanationContext`, teclado `xp:`, `ai_rewrite` ni Gemini. Textos de 4.7/4.9 sin cambio. |
| **Textos 4.9** | Sin cambio. "búsqueda ampliada no disponible" cuando `result` falta, no es lista o hay degradación; "ninguna empresa ni fondo… EEUU" solo con `{"count":0,"result":[]}` válido. |

## 18.3 IDs finales
Correcciones: CA-RT-1 (sin `"AAPL\n"` ni `"ſmh"`; `ſmh`/`ıbm`/`ＳＭＨ` NAME con `q` NFKC y 0 consultas SEC como ticker; `㎏` NAME `kg`; `Macy’s`, `Coca–Cola` NAME; `"AAPL\x00"`, `"a&token=x"`, `"../../x"`, `"a_b"` INVALID; ≥60 casos); CA-RT-2 ("mismos textos, `callback_data` y botones salvo la etiqueta acotada a 60 y saneada"); CA-RT-23 (Q-M7); CA-RT-24 deja de ser opcional.
- **CA AUTO:** `tuple(range(1,22)) + (24,)`. **CA manual:** 22 (`git diff --stat` sin tocar `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`), 23 (suite completa, `PYTHONHASHSEED` 0..9, orden inverso, `-W error` en archivos nuevos x3, collect ⊇ HEAD, `preserve.py 0840940` OK).
- **CS AUTO:** `tuple(range(1,24)) + (25,)`. **CS backlog:** CS-RT-24.
- **Mutaciones:** M-RT-1..21 manuales (mapeo en 17.6).
- `tests/test_traceability_rt.py`: `NAME_RE = ^test_rt_(ca|cs)(\d+)(?=_|$)`, con `FASES_ACTIVAS` e `IDS_POR_FASE`.

## 18.4 Fases finales
Puerta común: suite completa verde; `comm -23 head_ids.txt after.txt` vacío; `preserve.py 0840940` OK; NetworkGuard limpio; `-W error` en archivos nuevos; 100 % líneas y ramas en lo nuevo; módulos al 100 % no bajan; CA-RT-22 intacto. Sin commit/push sin autorización.
| Fase | Alcance | Puerta | ≈ |
|---|---|---|---|
| R1 | `classify_query`, `canon_symbol`, `build_button`, selección pura (`symbol_resolver.py` sin clase); SEC mf (`FUNDS_URL`, `_validate_fund_map`, caché TTL + mapa previo 7 d, `lookup_ticker`, `fund_retry_at` con/sin mapa previo); `tests/rt_helpers.py`; `test_traceability_rt.py` | CA-RT-1, 18, 19; CA-RT-4 nivel `lookup_ticker`; CS-RT-1, 11, 13, 16 (unitario), 19 | 90 |
| R2 | `finnhub_client.search_symbols`, `_guarded_get(max_bytes=None)`, `MarketDataService.fetch(blocks=None)` | CA-RT-10, 11; CS-RT-2, 3, 4, 5, 8 (Finnhub), 10 (Finnhub), 14, 15 | 70 |
| R3a | `SymbolResolver` (cadena, `kind_of`, cachés de instancia, `notes`, log INFO), sin handlers | CA-RT-3, 4, 5, 6, 7, 8, 9, 17; CS-RT-6, 18, 23 (resolver) | 55 |
| R3b | `Clients.resolver` (`field(default=None, repr=False)`), `handle_text`/`tk:` con `Resolution`, mensajes 4.9, `bot.py` + kill-switch, `_CONTROL_CHARS_RE` | CA-RT-2, 3, 5-9 (handler), 16, 20; CS-RT-6, 9, 10, 16 (callbacks), 17, 22, 23 | 45 |
| R4a | `fund_card.py`, sanitize del título, corrección `fmp_provider.py:44` (`except fmp_client.FMPError: annual_income = []`, test propio) | CA-RT-12 (pura), 13, 14; CS-RT-20, 21 (pura) | 30 |
| R4b | `_run_fund_card`, desvío en `handle_text`, `tk:`, `_run_analysis` | CA-RT-12 (0 peticiones a estados/key-metrics/companyfacts/FRED/Treasury/peers/search-symbol; 0 Gemini), 15; CS-RT-7, 21, 23 (ficha) | 25 |
| R5 | README, `.env.example`, `/avanzado` pre-chequeo con `kind_of` (tras el limitador existente, antes de toda red) | CA-RT-21, 24; CS-RT-25; cierre manual CA-RT-22/23 | 15 |
Secuenciales, sin fase con la anterior en rojo. Delta esperado +330 nodos (250–420) ≈ 4630; sospechoso <+200, >+450, `skipped≠4`, id de HEAD ausente, suite >20 s. CA que aparece en R3a y R3b se cierra solo con ambas verdes. **R6 (`to_finnhub_symbol`) fuera de Iter-1.**

## 18.5 Tests de HEAD, constantes congeladas, mutaciones
**Tests de HEAD modificables: 0.** Un test de HEAD en rojo = el implementer NO lo edita; se detiene, reporta id y diff mínimo y el architect emite spec patch. Vigilados: `test_query_handler.py`, `test_rate_limit_compartido.py:77`, `test_bot.py:181-191`, `test_fdg_f2b_wiring.py:269`, `test_finnhub_client.py`, `test_fdg_f2a_*`, `test_sec_edgar_client.py`, `test_sec_edgar_gate.py`, `test_fdg_f1b3_edgar_provider.py`, `test_fdg_f2b_*`, `test_fdg_docs.py`, `test_traceability*.py`, `test_advanced_command.py`.
**Constantes congeladas (cambiar = spec patch):** `MAX_INPUT_LENGTH=100`, `INPUT_TOO_LONG_MSG`, `NO_MATCHES_MSG`; `MAX_SEARCH_QUERY_CHARS=60`, alfabeto `" .,&'-"`, mapeo Q-M1; `exchange="US"`, `/api/v1/search`, `X-Finnhub-Token`; 256 KiB, 25/10/5, etiqueta 60, `type` 40, `description` 100; tipos `fund` (`etp, etf, etn, fund, mutual fund, open-end fund, closed-end fund`) y descartados (`right, warrant, unit`); SEC mf: `FUNDS_URL`, 2 MiB, 100.000, mín 1000, TTL 24 h, previo 7 d, reintento 300 s; `kind_of` 256/24 h; caché búsqueda 128/600 s/120 s; memoria 16/64 MB; cotas por mensaje; nombre y semántica del kill-switch; tokens del limitador; textos 4.7/4.9; formato de log; patrones `^tk:`, `^esc:`, `^vent:`; `FINNHUB_CODES`; archivos sin diff: `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`.

## 18.6 Pendientes dependientes de capturas de la usuaria
Corrección de consistencia: la verificación `BRK.B`/`BRK-B` está en H-RT-1 (punto 6), no en H-RT-2; H-RT-2 es solo el mapa SEC mf.
- **H-RT-1** (`type` real de ETFs, `exchange=US` con SMH, tope de resultados, `/search` gratis): R1..R5 se hacen con fixtures sintéticos y no esperan captura. **La activación en producción de la búsqueda de Finnhub exige la captura**; hasta entonces el VPS corre con `INVESTBOT_FINNHUB_SEARCH=off` (la ficha de SMH por SEC mf funciona igual). Si difiere: spec patch Iter-2 mínimo.
- **BRK.B vs BRK-B:** decide R6 (Iter-2). Mientras tanto cae a FMP (sin regresión). **`profile2` vacío para ETFs:** ya cubierto (título solo ticker).
- **H-RT-2** (`fields`/orden de columnas de mf): `_validate_fund_map` ya es tolerante; si difiere, spec patch de la constante.
- **H-RT-3** (despliegue y prueba en vivo): solo tras suite verde, autorización explícita de la usuaria y H-RT-1 resuelta.
- NO VERIFICADO de 15, 16.7 y 17.0 sigue NO VERIFICADO. Cada spec patch incrementa Iter-N; en Iter-3 sin cierre se escala a la usuaria.

## 18.7 Backlog
BL-1 CS-RT-24/M-10 · BL-2 BK-1 (tope de bytes en quote/profile2/metric/peers) · BL-3 Nasdaq Trader (P-RT-1) · BL-4 búsqueda fuera de EEUU/duplicados (P-RT-2) · BL-5 paréntesis en NAME · BL-6 R6 `to_finnhub_symbol` · BL-7 P-RT-3/P-RT-5 · BL-8 `fundamentals.py:213-214` y mensaje propio para 402 de `/search-symbol` · BL-9 `/avanzado` con datos de ETF de Finnhub, holdings/gastos · BL-10 ajustar `_MAX_BYTES_FUNDS` si mf supera 2 MiB · BL-11 doble consumo del limitador por `handle_text` y `_run_analysis`; cifra de FMP del README (esta se actualiza en R5). Lo que `security`/`qa` hallen al validar R1..R5 entra aquí (regla 3).

## 18.8 SCOPE FREEZE
Alcance de **Iter-1 congelado**: (1) R1..R5 de 18.4 con CA/CS de 18.3 y texto vigente 18.2.2, nada más; (2) constantes de 18.5 intocables sin spec patch; (3) regla 3: todo hallazgo posterior es backlog del siguiente run, salvo un bloqueante que rompa un criterio ya aceptado (spec patch mínimo, Iter+1); (4) tests de HEAD no se modifican; (5) sin commits, push ni despliegue sin autorización explícita de la usuaria; (6) precedencia 18 > 17 > 16 > 0–15; (7) criterio que falle 3 veces o pipeline en Iter-3 sin cierre → decisión humana.

**Handoff → implementer:** D-RT-0..10 más 18.1 y 18.2.2 no se reabren: `q` = NFKC; selección FMP de HEAD; kill-switch cerrado; tope decodificado de 256 KiB; mf 2 MiB; ningún compose se toca; 0 tests de HEAD modificables; R6 y la activación en producción de la búsqueda de Finnhub fuera de R1..R5.

---

# Sección 19 — QA final (Iter-1)

QA Momento 2 (2026-11-15) sobre HEAD 0840940 + R1..R5 sin commitear; evidencia propia, no del implementer.

| Gate | Resultado |
|---|---|
| Suite en 3 entornos (normal / GEMINI dummy+REWRITE / `env -u` ambos) | PASS: 4738 passed, 4 skipped en los 3 |
| `PYTHONHASHSEED` 0..9 sobre `test_rt_*` y suite completa en 3 semillas; orden inverso | PASS |
| `-W error` x3 en archivos nuevos | PASS (444 passed x3) |
| collect ⊇ HEAD; `preserve.py 0840940` | PASS (4742 ⊇ 4298; 93 archivos) |
| CA-RT-22 (sin diff en `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`, `docker-compose*`; `git diff --name-only -- tests/` vacío) | PASS |
| Cobertura `--cov-branch` | PASS: `symbol_resolver`, `fund_card`, `finnhub_client`, `sec_edgar_client`, `market_data`, `fmp_provider` al 100 %; huecos restantes preexistentes (`bot.py:155`, `query_handler.py:478`, `advanced_command.py` 111/331/443) |
| Trazabilidad | PASS: CA 1..21 y 24, CS 1..23 y 25; 263 funciones de test, ninguna vacía/tautológica |
| Mutaciones independientes | PASS: 22/22 muertas (M-RT-1..21) |
| Flakiness del test de goteo | PASS: 40/40 (también con 12 procesos de CPU) |
| Fuga de logs httpx | PASS: `configure_logging()` con DEBUG/INFO deja httpx, httpcore y telegram en WARNING |

Bloqueantes: ninguno. Hallazgos menores: **H-1** sin `clients.market_data` (sin `FINNHUB_API_KEY`) un fondo reconocido por la SEC sigue el análisis de empresa de HEAD y CA-RT-13 (respaldo FMP / `FUND_NO_DATA_MSG`) choca con CA-RT-15; decisión de producto. **H-2** `_remember` sobrescribe incondicionalmente: un `type` ETP de Finnhub para un símbolo que la SEC conoce como empresa lo cachea como `fund` 24 h (corrección: no sobrescribir un `kind` vigente de SEC con uno de otra fuente). **H-3** `_run_fund_card` usa `logger.exception` (sin fuga hallada; preferible `logger.error` sin `exc_info`). Backlog: BL-A fondo solo-Finnhub vía `tk:` tras expirar `kind_of` pasa a `unknown`; BL-B CS-RT-22 fija loggers a mano (HEAD `test_bot.py` cubre `configure_logging`); BL-C test de goteo con reloj real.

**Veredicto QA: CERRAR CON BACKLOG.**

# Sección 20 — Security final (Iter-1)

Auditoría del código real con prototipos sin red. CS-RT-1..23 y 25 cumplidos; CS-RT-24 = BL-1. Verificado: `q`/`exchange` solo por `params=`, hosts constantes, `follow_redirects=False`, token solo en header, `q` nunca es el texto original; stream con `aiter_bytes`, `Content-Length`, plazo total, `from None` (gzip de 10 KiB→10 MiB cortado tras 1 KiB; 302 a metadata no se sigue; JSON anidado = `sin_dato`); mf 2 MiB/100.000 filas/semáforo/breaker/reintento 300 s; botones y ficha saneados; kill-switch cerrado con warning fijo; `/avanzado` de fondo: limitador → `kind_of` → `NOT_APPLICABLE_MSG` antes de toda red; cachés acotadas (128/256).

| ID | Sev. | Hallazgo | Clasificación |
|---|---|---|---|
| S20-1 | Medio (honestidad del texto, sin fuga) | Mismo punto que H-1: sin `market_data` un fondo puede ver el texto "plan gratuito de FMP"; contradicción CA-RT-13 vs CA-RT-15 | Backlog BL-12 |
| S20-2 | Bajo | Fondos `unknown` (cripto-ETP, ETF extranjeros), `fundamentals.py:213-214`, 402 de `/search-symbol` | Backlog (BL-8) |
| S20-3 | Bajo | No hay test con `LOG_LEVEL=DEBUG` que afirme httpx ≥ WARNING (funciona hoy) | Backlog BL-13 |
| S20-4 | Info | `_validate_fund_map` síncrono en el loop (decenas de ms); chunk decodificado completo en gzip de un chunk | Aceptado |

Riesgo de log señalado por el implementer: **no se materializa** (`bot.py` fija httpx/httpcore/telegram en WARNING siempre; la key de FMP en la URL es preexistente en HEAD; la key de Finnhub va en header).

**Veredicto Security: CERRAR CON BACKLOG.**

# Sección 21 — Cierre de Iter-1

Estado: implementación R1..R5 completa y validada (4738 passed / 4 skipped = 4294 de HEAD + 444 nuevos). **Sin commitear ni desplegar.** La spec permanece en `abiertas/` hasta las pruebas en vivo.

Backlog nuevo (siguiente run): **BL-12** decidir CA-RT-13 vs CA-RT-15 y respaldo FMP sin `market_data` (H-1/S20-1) · **BL-13** test `LOG_LEVEL=DEBUG` (S20-3) · **BL-14** H-2 no sobrescribir `kind` vigente de SEC · **BL-15** H-3 `logger.error` sin `exc_info` en `_run_fund_card` · **BL-16** BL-A/BL-B/BL-C de QA.

Pendientes de la usuaria antes de activar: capturas H-RT-1 (Finnhub `/search` con `exchange=US`: smh, semiconductor, apple, zzzzqq; quote/profile2 de SMH; BRK.B vs BRK-B) y H-RT-2 (mapa SEC mf); prueba manual H-RT-3 (17.8) tras autorizar el deploy. Hasta tener H-RT-1 el VPS debe correr con `INVESTBOT_FINNHUB_SEARCH=off`; la ficha de SMH vía SEC mf funciona igual.
