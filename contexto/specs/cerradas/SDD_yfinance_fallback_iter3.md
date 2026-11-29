# SDD — yfinance como fuente de respaldo de market data (Iter-3)

**Estado:** ABIERTA  
**Fecha:** 2026-11-26  
**Autor:** Architect (pipeline BMAD)  
**Revisión:** 0.2 — Revisión de seguridad: Security Engineer (2026-11-26)  

---

## Sección 0 — Resumen del problema y solución

### Problema

Para ciertos tickers de empresas extranjeras que cotizan en bolsas americanas (ej. ASML, empresa holandesa en Nasdaq), Finnhub devuelve `get_quote` vacío: el campo `c` (precio) no viene en la respuesta. Cuando FMP tampoco lo resuelve, `basic_card` muestra "Precio: N/D", "Rango de 52 semanas: N/D" y "Capitalización: N/D", degradando la experiencia para una empresa perfectamente válida y cotizada.

yfinance provee estos datos gratuitamente via `fast_info` y `.info`, sin necesidad de API key.

### Solución

Agregar un tercer nivel de fallback **exclusivo para el flujo de ficha básica** (`_run_basic_card`): si después de intentar Finnhub + FMP el bloque `quote` del `MarketSnapshot` no tiene precio válido (finito, > 0), se consulta `yfinance_client.get_snapshot(ticker)` y el resultado enriquece el snapshot antes de pasarlo a `build_basic_card`. Este enriquecimiento es **in-place sobre los datos del snapshot** (ver Sección 1, Decisión 5).

El flujo de análisis completo (`/avanzado`) **no se modifica**.

---

## Sección 1 — Decisiones de diseño

### D-YF-1: Ubicación del cliente yfinance

**Decisión:** nuevo módulo `src/investbot/yfinance_client.py`.

Función pública: `get_snapshot(ticker: str) -> YFSnapshot | None`.

Justificación: mantiene la separación de responsabilidades del proyecto (un módulo = un proveedor de datos). No se mete código de yfinance en `market_data.py` ni en `query_handler.py`.

El módulo solo importa `yfinance` (aliased `yf`) en su propio namespace para que el mock de tests sea limpio: `patch("investbot.yfinance_client.yf.Ticker")`.

### D-YF-2: Condición de activación del fallback

**Decisión:** el fallback yfinance se activa **únicamente en `_run_basic_card`**, y solo si se cumple la condición:

```
snapshot.quote.data is None
OR _positive(snapshot.quote.data.get("c")) is None   # Finnhub
AND _positive(snapshot.quote.data.get("price")) is None  # FMP
```

En términos más simples: si `build_basic_card` va a mostrar "Precio: N/D" (precio no extraíble del snapshot), se intenta yfinance. Si Finnhub o FMP ya tienen precio válido, **nunca** se llama yfinance.

La evaluación del precio válido la hace el llamador (`_run_basic_card`) leyendo el snapshot recién obtenido, **antes** de llamar a `build_basic_card`.

Helper interno en `query_handler.py`:

```python
def _snapshot_has_price(snapshot: MarketSnapshot) -> bool:
    """True si el snapshot ya tiene un precio válido (finito, > 0)."""
    if snapshot.quote.data is None:
        return False
    from investbot.finnhub_client import _positive
    for key in ("c", "price"):
        if _positive(snapshot.quote.data.get(key)) is not None:
            return True
    return False
```

### D-YF-3: Datos que trae yfinance y cómo se obtienen

Campos que se solicitan:

| Campo           | Origen yfinance              | Tipo esperado |
|-----------------|------------------------------|---------------|
| `price`         | `fast_info.last_price`       | float > 0     |
| `high_52`       | `fast_info.fifty_two_week_high` | float > 0  |
| `low_52`        | `fast_info.fifty_two_week_low`  | float > 0  |
| `market_cap`    | `fast_info.market_cap`       | float > 0     |
| `currency`      | `fast_info.currency`         | str [A-Z]{3}  |
| `beta`          | `info["beta"]`               | float finito  |

Estrategia de acceso:

1. Se llama `yf.Ticker(ticker)` una sola vez.
2. Se lee `fast_info` para los 5 primeros campos. Si `fast_info.last_price` no es un número finito > 0, se devuelve `None` inmediatamente (no tiene sentido continuar).
3. Solo si `fast_info.last_price` es válido, se intenta `ticker_obj.info.get("beta")`. El acceso a `.info` puede ser lento o fallar: si lanza cualquier excepción o si devuelve None/NaN, `beta` queda `None` en el `YFSnapshot`. **Nunca** se aborta por falta de beta.
4. Todo el bloque `get_snapshot` está envuelto en `try/except Exception` amplio (ver D-YF-6).

**Nota sobre market_cap:** yfinance expresa `market_cap` directamente en la moneda del ticker (en USD si cotiza en Nasdaq/NYSE). `basic_card` espera el `marketCapitalization` de Finnhub en millones de USD. Por eso `YFSnapshot.market_cap` almacena el valor **ya en la unidad absoluta** (no en millones); la capa de enriquecimiento lo divide por 1_000_000 al escribirlo como `marketCapitalization` en el dict del bloque profile.

### D-YF-4: Mockeo en tests

`yfinance.Ticker` se parchea con:

```python
unittest.mock.patch("investbot.yfinance_client.yf.Ticker")
```

El mock debe devolver un objeto con:
- `.fast_info`: objeto con atributos `last_price`, `fifty_two_week_high`, `fifty_two_week_low`, `market_cap`, `currency`.
- `.info`: dict con clave `"beta"`.

El NetworkGuard existente del proyecto **debe** cubrir también cualquier llamada HTTP que yfinance intente. Si el NetworkGuard funciona bloqueando a nivel de socket/httpx/requests, yfinance queda bloqueada automáticamente. Se agrega un test explícito (CA-YF-7) que verifica que sin mock de `yf.Ticker`, el NetworkGuard dispara antes que yfinance haga red.

### D-YF-5: Integración con `MarketSnapshot` — Opción elegida

**Opción A (enriquecer el snapshot in-place) — ELEGIDA.**

Razón de rechazo de Opción B (pasar datos yfinance como parámetro separado a `build_basic_card`): requeriría cambiar la firma de `build_basic_card`, rompiendo la interfaz congelada del módulo puro. `basic_card.py` no debe saber nada de yfinance.

Implementación de Opción A:

Función interna en `query_handler.py`:

```python
def _enrich_snapshot_with_yf(
    snapshot: MarketSnapshot, yf_snap: YFSnapshot
) -> MarketSnapshot:
```

Construye un **nuevo** `MarketSnapshot` (frozen dataclass) reemplazando los bloques que yfinance puede mejorar:

- **`quote`**: si `yf_snap.price` es válido, se crea `Block("quote", SOURCE_YFINANCE, {"c": yf_snap.price})`. Los bloques `quote.codes` del snapshot original se conservan (para auditabilidad).
- **`metrics`**: si hay `high_52`, `low_52` o `beta`, se crea `Block("metrics", SOURCE_YFINANCE, {"52WeekHigh": yf_snap.high_52, "52WeekLow": yf_snap.low_52, "beta": yf_snap.beta})` omitiendo los `None`.
- **`profile`**: si hay `market_cap` y `currency == "USD"`, se crea `Block("profile", SOURCE_YFINANCE, {"currency": "USD", "marketCapitalization": yf_snap.market_cap / 1_000_000})`. Si el snapshot original ya tiene un bloque profile con datos (p.ej. el nombre de la empresa de Finnhub), se **fusionan**: el dict del profile original se toma como base y los campos de yfinance que el original no tiene se agregan encima.
- **`vix`**: no se toca.

`SOURCE_YFINANCE = "yfinance"` se agrega al enum `SOURCES` de `market_data.py` (ver Sección 3).

La etiqueta de fuente en `basic_card.py` se extiende: `_SOURCE_LABEL["yfinance"] = "yfinance"`.

### D-YF-6: Manejo de errores

Regla: **nunca propagar**. Si `get_snapshot` falla por cualquier motivo, `_run_basic_card` continúa sin precio, igual que hoy.

```python
# En query_handler._run_basic_card:
if not _snapshot_has_price(snapshot):
    try:
        yf_snap = yfinance_client.get_snapshot(ticker)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "yfinance fallback fallo para %s %s",
            type(exc).__name__,
            sanitize_for_log(ticker),
        )
        yf_snap = None
    if yf_snap is not None:
        snapshot = _enrich_snapshot_with_yf(snapshot, yf_snap)
```

Dentro de `yfinance_client.get_snapshot`:
- El bloque `fast_info` está en `try/except Exception`.
- El bloque `.info["beta"]` tiene su propio `try/except Exception` interior.
- Si `fast_info.last_price` no es finito/positivo, devuelve `None` sin intentar `.info`.
- Nunca loguea precios ni datos sensibles (CS-YF-3).

### D-YF-7: Versión a pinear

Agregar a `requirements.txt`:

```
yfinance>=0.2.48
```

`fast_info` está disponible desde 0.2.18 (introducido 2022-10), pero 0.2.48 es la versión estable más reciente con correcciones de serialización JSON y comportamiento documentado de `fast_info`. Se pinea `>=0.2.48` sin cap superior para permitir parches de seguridad.

---

## Sección 2 — Contrato de `yfinance_client`

### Dataclass `YFSnapshot`

```python
@dataclass(frozen=True)
class YFSnapshot:
    price: float          # > 0, finito; nunca None aquí
    high_52: Optional[float]   # > 0, finito, o None
    low_52: Optional[float]    # > 0, finito, o None
    market_cap: Optional[float]  # > 0, finito, en USD absolutos, o None
    currency: Optional[str]    # exactamente [A-Z]{3} o None
    beta: Optional[float]      # finito (puede ser negativo), o None
```

Invariantes:

- `price` siempre presente y válido cuando se instancia (si el raw no cumple, `get_snapshot` devuelve `None` antes de construir el objeto).
- `high_52` y `low_52`: si ambos están presentes, `low_52 <= high_52` (si el raw viola esto, ambos se descartan a `None`).
- `market_cap`: en unidades absolutas de USD (ya convertido por el cliente si yfinance lo da en otra moneda — ver nota D-YF-3; si `currency != "USD"`, `market_cap` se descarta a `None`).
- `currency`: pasa por allowlist `re.fullmatch(r"[A-Z]{3}", value)`.
- `beta`: `math.isfinite(beta)` o `None`.

### Función pública

```python
def get_snapshot(ticker: str) -> Optional[YFSnapshot]:
    """Consulta yfinance para un ticker y devuelve un YFSnapshot o None.

    Precondiciones:
    - `ticker` pasa por validación interna `_TICKER_RE` como defensa en profundidad (ver CS-YF-1).
      Si no cumple el patrón `[A-Z0-9.\\-^=]{1,20}`, devuelve None inmediatamente.
    - Solo se debe llamar si Finnhub+FMP no tienen precio.

    Postcondiciones:
    - Devuelve None si fast_info no tiene precio válido o si yfinance lanza.
    - Nunca lanza (todo está en try/except interno).
    - Nunca hace logging de precios ni de datos del ticker (CS-YF-3).
    - Llama a yf.Ticker exactamente una vez.
    """
```

### Constante de fuente

```python
SOURCE_YFINANCE = "yfinance"
```

Se agrega a `market_data.SOURCES` y a `basic_card._SOURCE_LABEL`.

---

## Sección 3 — Cambios en módulos existentes

### 3.1 `market_data.py`

**Cambio mínimo:** agregar `SOURCE_YFINANCE = "yfinance"` al frozenset `SOURCES`.

```python
SOURCE_YFINANCE = "yfinance"
SOURCES = frozenset({SOURCE_FINNHUB, SOURCE_FRED, SOURCE_FMP, SOURCE_YFINANCE})
```

Esto permite que `Block.__post_init__` acepte la fuente "yfinance" sin lanzar `ValueError`.

No se modifica `MarketDataService.fetch()`. El enriquecimiento ocurre **después** de que `fetch()` retorna, en `query_handler._run_basic_card`.

### 3.2 `query_handler.py`

Cambios:

1. **Import:** `from investbot import yfinance_client` al bloque de imports.
2. **Helper `_snapshot_has_price(snapshot)`:** función privada (ver D-YF-2).
3. **Helper `_enrich_snapshot_with_yf(snapshot, yf_snap)`:** función privada (ver D-YF-5).
4. **`_run_basic_card`:** insertar bloque de fallback yfinance entre la obtención del snapshot y la llamada a `build_basic_card` (ver D-YF-6).

No se modifica ningún otro call site de `build_basic_card` (líneas 1389, 1403, 1431 del handler actual).

### 3.3 `basic_card.py`

**Cambio mínimo:** agregar entrada en `_SOURCE_LABEL`:

```python
_SOURCE_LABEL: dict[str, str] = {
    "finnhub": "Finnhub",
    "fmp": "FMP",
    "yfinance": "yfinance",   # nuevo
}
```

La lógica de formateo de precio/rango/beta/capitalización de `build_basic_card` **no cambia**: ya lee `snapshot.quote.data.get("c")` para Finnhub y `snapshot.quote.data.get("price")` para FMP. Para yfinance, el enriquecimiento escribe `{"c": price}` en el dict del bloque quote con `source="yfinance"`, por lo que `build_basic_card` lo leerá con la rama `_SRC_FINNHUB` (ambas usan la clave `"c"`).

**Aclaración de diseño:** en vez de crear una tercera rama `_SRC_YFINANCE` en `build_basic_card`, el enriquecimiento usa la clave `"c"` para ser compatible con la rama Finnhub ya existente. Esto es intencional y no es una omisión: añadir `source == "yfinance"` a `build_basic_card` requeriría cambiar un módulo puro y congelado por un mero alias. La etiqueta de fuente en el texto ("fuente: yfinance") viene correctamente de `_src(snapshot.quote.source)` que ya usará el nuevo label.

### 3.4 `requirements.txt`

```
yfinance>=0.2.48
```

---

## Sección 4 — Criterios de aceptación

### CA-YF-1 — Happy path: precio de yfinance cuando Finnhub vacío

**Dado:** snapshot con `quote.data = None` (Finnhub y FMP no tienen precio para ASML).  
**Cuando:** `yfinance_client.get_snapshot("ASML")` devuelve `YFSnapshot(price=750.0, ...)`.  
**Entonces:** `_run_basic_card` construye un snapshot enriquecido con `quote.source = "yfinance"`, `quote.data = {"c": 750.0}`, y `build_basic_card` produce un `BasicCard` con `has_data=True` y precio "US$ 750.00 (fuente: yfinance)".

### CA-YF-2 — Happy path: rango 52 semanas de yfinance

**Dado:** snapshot sin rango (`metrics.data = None`), yfinance devuelve `high_52=800.0, low_52=600.0`.  
**Entonces:** el snapshot enriquecido tiene `metrics.data = {"52WeekHigh": 800.0, "52WeekLow": 600.0}` y la ficha muestra "Rango de 52 semanas: US$ 600.00 – US$ 800.00 (fuente: yfinance)".

### CA-YF-3 — Happy path: beta de yfinance

**Dado:** snapshot sin beta, yfinance devuelve `beta=1.23`.  
**Entonces:** `metrics.data` incluye `{"beta": 1.23}` y la ficha muestra "Beta: 1.23 (fuente: yfinance)".

### CA-YF-4 — Happy path: capitalización de yfinance (USD)

**Dado:** `YFSnapshot(price=750.0, market_cap=270_000_000_000.0, currency="USD")`.  
**Entonces:** `profile.data` incluye `{"currency": "USD", "marketCapitalization": 270_000.0}` (en millones) y la ficha muestra "Capitalización: US$ 270,000,000,000 (fuente: yfinance)".

### CA-YF-5 — Finnhub tiene precio: yfinance NO se llama

**Dado:** snapshot con `quote.data = {"c": 150.0}` (Finnhub tiene precio válido).  
**Cuando:** se ejecuta `_run_basic_card`.  
**Entonces:** `yfinance_client.get_snapshot` **nunca** se llama (verificado con `assert_not_called()` en el mock).

### CA-YF-6 — FMP tiene precio: yfinance NO se llama

**Dado:** snapshot con `quote.source = "fmp"`, `quote.data = {"price": 150.0}`.  
**Entonces:** `yfinance_client.get_snapshot` nunca se llama.

### CA-YF-7 — yfinance falla: continúa sin precio (N/D)

**Dado:** `yf.Ticker` lanza `requests.ConnectionError`.  
**Entonces:** `_run_basic_card` continúa sin enriquecer el snapshot; si no hay ningún dato, `build_basic_card` devuelve `has_data=False` y el bot responde con `BASIC_NO_DATA_MSG`. El error se loguea como WARNING.

### CA-YF-8 — yfinance devuelve precio inválido (None, 0, negativo, NaN, inf)

**Dado:** `fast_info.last_price` es cualquiera de: `None`, `0`, `-50.0`, `float("nan")`, `float("inf")`.  
**Entonces:** `get_snapshot` devuelve `None` en cada caso. El snapshot no se enriquece.  
**Nota:** precio negativo no es un precio de mercado válido; se descarta igual que cero.

### CA-YF-9 — rango invertido: ambos se descartan

**Dado:** `fast_info.fifty_two_week_high = 500.0`, `fast_info.fifty_two_week_low = 600.0` (low > high).  
**Entonces:** `YFSnapshot.high_52 = None`, `YFSnapshot.low_52 = None`. `build_basic_card` muestra "Rango de 52 semanas: N/D".

### CA-YF-10 — yfinance beta falla, precio sigue

**Dado:** `fast_info.last_price = 750.0` válido, pero `ticker_obj.info` lanza `Exception`.  
**Entonces:** `get_snapshot` devuelve `YFSnapshot(price=750.0, beta=None, ...)`. El precio se muestra, el beta queda N/D.

### CA-YF-11 — capitalización no-USD: se descarta

**Dado:** `fast_info.currency = "EUR"`, `fast_info.market_cap = 250_000_000_000`.  
**Entonces:** `YFSnapshot.market_cap = None`. `build_basic_card` muestra "Capitalización: N/D".

### CA-YF-12 — NetworkGuard bloquea yfinance en tests

**Dado:** test sin mock de `yf.Ticker` (solo el NetworkGuard activo).  
**Cuando:** se llama `yfinance_client.get_snapshot("AAPL")`.  
**Entonces:** NetworkGuard dispara antes que yfinance haga red (el test pasa sin conexión real).

### CA-YF-13 — flujo análisis completo no llama yfinance

**Dado:** se ejecuta el handler de `/avanzado TICKER` con un ticker que Finnhub no cubre.  
**Entonces:** `yfinance_client.get_snapshot` nunca se llama (el mock de yfinance nunca es invocado). Solo `_run_basic_card` puede activarlo.

### CA-YF-14 — profile existente se fusiona, no pisa

**Dado:** snapshot con `profile.data = {"companyName": "ASML Holding", "country": "NL"}` (Finnhub tiene el nombre), yfinance agrega `market_cap` y `currency`.  
**Entonces:** el snapshot enriquecido tiene `profile.data` con los 4 campos: nombre original + país original + currency y marketCapitalization de yfinance.

### CA-YF-15 — Exception genérica: continúa sin precio (N/D)

**Dado:** `yf.Ticker(ticker)` lanza `Exception("error inesperado")` (excepción genérica, no de red).  
**Cuando:** se ejecuta `_run_basic_card`.  
**Entonces:** `_run_basic_card` atrapa la excepción y no la propaga; `yf_snap = None`; si no hay ningún dato del snapshot original, `build_basic_card` devuelve `has_data=False` y el bot responde con `BASIC_NO_DATA_MSG`. El error se loguea como WARNING.  
**Diferencia respecto a CA-YF-7:** CA-YF-7 cubre `ConnectionError` (excepción de red específica); este criterio cubre cualquier `Exception` base para garantizar que el `except Exception` amplio del handler también actúa.

### CA-YF-16 — beta no finito (inf, nan): se descarta, precio sigue

**Dado:** `fast_info.last_price = 750.0` (válido), `info["beta"] = float("inf")` (o `float("nan")`).  
**Entonces:** `get_snapshot` devuelve `YFSnapshot(price=750.0, beta=None, ...)`. El precio se muestra en la ficha; el beta queda N/D. No se propaga ninguna excepción.  
**Distinción con CA-YF-10:** CA-YF-10 cubre `.info` lanzando `Exception`; este criterio cubre el caso en que `.info` responde correctamente pero el valor de `beta` es no-finito y debe ser descartado por el helper `_num`/`isfinite`.

### CA-YF-17 — currency inválida: market_cap se descarta

**Dado:** `fast_info.currency = "us"` (2 chars, minúsculas) o `"USD1"` (4 chars) — cadenas que no cumplen `[A-Z]{3}`.  
**Entonces:** `YFSnapshot.currency = None` y `YFSnapshot.market_cap = None`. `build_basic_card` muestra "Capitalización: N/D".  
**Cobertura de allowlist:** verifica que la regex `_CURRENCY_RE = re.compile(r"[A-Z]{3}", re.ASCII)` rechaza longitud incorrecta y caracteres no-mayúscula.

---

## Sección 5 — Criterios de seguridad

### CS-YF-1 — ticker validado por defensa en profundidad antes de pasar a yfinance

**Amenaza:** un ticker con caracteres arbitrarios podría construir una URL inesperada en la llamada HTTP interna de yfinance a Yahoo Finance (CWE-116, URL injection). Aunque yfinance codifica el ticker en la URL, el riesgo persiste si el valor llega a logs o si una versión futura de yfinance cambia su manejo interno.

**Requisito:** `get_snapshot` debe validar el ticker como primera instrucción, antes de llamar a `yf.Ticker`. La validación es de defensa en profundidad (el llamador ya lo normalizó; el cliente no confía en esa garantía). El pattern permitido es:

```python
_TICKER_RE = re.compile(r"[A-Z0-9.\-^=]{1,20}", re.ASCII)

def get_snapshot(ticker: str) -> Optional[YFSnapshot]:
    if not isinstance(ticker, str) or not _TICKER_RE.fullmatch(ticker):
        return None
    ...
```

Un ticker que no cumpla el patrón resulta en `None` inmediato sin loguear el valor recibido y sin llamar a `yf.Ticker`.

**Verificación — test CS-YF-1a:** se llama `get_snapshot("\'; DROP TABLE")`. Se verifica que devuelve `None` y que `yf.Ticker` **nunca** se llama (mock `assert_not_called()`).

**Verificación — test CS-YF-1b:** se llama `get_snapshot("ASML")`, `get_snapshot("BRK.B")`, `get_snapshot("^GSPC")`. Se verifica que en cada caso `yf.Ticker` se llama exactamente una vez con el ticker correcto.

### CS-YF-2 — allowlist de campos numéricos

Todos los campos de `YFSnapshot` pasan por los helpers `_positive` o `_num` (equivalentes a los de `finnhub_client`) antes de poblarse. Un valor de tipo `bool`, `str`, `NaN` o `inf` que venga de yfinance nunca se propaga al snapshot enriquecido.

### CS-YF-3 — no se loguea precio ni datos externos; prohibición explícita de str(exc)

Ningún `logger.warning/error/info` dentro de `yfinance_client.py` debe incluir el precio, el market_cap, el beta ni ningún dato proveniente de la API.

**Prohibición explícita de `str(exc)` y `repr(exc)`:** los mensajes de excepción de yfinance pueden contener URLs internas de Yahoo Finance con parámetros de sesión (ej. `crumb`, cookies de autenticación, paths internos). Estos nunca deben aparecer en logs. Solo está permitido loguear `type(exc).__name__`. El patrón correcto es:

```python
logger.warning("yfinance error %s", type(exc).__name__)  # correcto
logger.warning("yfinance error %s", exc)                 # PROHIBIDO — str(exc) implícito
logger.warning("yfinance error %s", str(exc))            # PROHIBIDO
logger.warning("yfinance error %s", repr(exc))           # PROHIBIDO
```

Dentro de `query_handler._run_basic_card`, el log de fallo de yfinance usa `type(exc).__name__` y `sanitize_for_log(ticker)` (ver D-YF-6).

**Verificación:** code review del implementer confirma que ningún call a `logger.*` en `yfinance_client.py` ni en el bloque fallback de `query_handler._run_basic_card` usa `str(exc)`, `repr(exc)`, ni formatea `exc` directamente como argumento posicional. Se puede agregar un test de linting (grep del archivo generado) como parte del CI.

### CS-YF-4 — currency pasa por allowlist

```python
_CURRENCY_RE = re.compile(r"[A-Z]{3}", re.ASCII)
currency = raw_currency if isinstance(raw_currency, str) and _CURRENCY_RE.fullmatch(raw_currency) else None
```

Idéntica al check ya existente en `basic_card.py`. Un string malformado o de longitud incorrecta resulta en `currency = None`.

### CS-YF-5 — no se persiste nada

`get_snapshot` no escribe a disco, no usa caché, no guarda estado entre llamadas. Es una función sin estado (stateless).

### CS-YF-6 — scan de vulnerabilidades en dependencias transitivas antes de deploy

**Amenaza:** `yfinance>=0.2.48` introduce como dependencias transitivas `numpy`, `pandas`, `requests` (y sus sub-dependencias). Una de estas puede tener CVEs conocidos activos en el momento del deploy (OWASP A06:2025 — Vulnerable and Outdated Components).

**Requisito (gate pre-deploy, no test de código):** antes de hacer el primer deploy de Iter-3 a producción, el operador debe ejecutar:

```bash
pip-audit -r requirements.txt --desc
```

o equivalente (`safety check`, `snyk test`). Si hay CVEs con severidad MEDIUM o superior en alguna dependencia directa o transitiva de yfinance, el deploy se bloquea hasta que la versión afectada tenga un parche disponible o se documente la aceptación de riesgo en este SDD.

No es un test automatizado de CI para esta iteración (infraestructura nueva fuera del scope freeze), pero es una verificación manual documentada en el checklist de deploy.

### CS-YF-7 — datos de yfinance nunca llegan a Gemini ni a Ollama

**Amenaza:** si datos de yfinance llegaran a `gemini_client` u `ollama_client` como texto libre, un valor malformado en `fast_info` podría hacer prompt injection en el modelo (CWE-77 en el contexto de LLMs; OWASP LLM01:2025 — Prompt Injection).

**Requisito de diseño (ya garantizado por D-YF-5, pero con criterio verificable):** `_enrich_snapshot_with_yf` y `build_basic_card` son módulos puros que no importan ni llaman a ningún módulo AI. Los datos de yfinance llegan al usuario final como texto formateado por `build_basic_card`, sin pasar por ningún LLM.

**Verificación — test CS-YF-7:** en un test de integración que llama `_run_basic_card` con yfinance activo (snapshot sin precio, mock de `yf.Ticker` con precio válido), se verifica que `gemini_client.generate_content` y `ollama_client.generate` nunca son llamados (ambos mockeados con `assert_not_called()`). El test pertenece a la fase S2.

---

## Sección 6 — Fases de implementación

### S1: Cliente yfinance + tests unitarios

**Entregables:**
- `src/investbot/yfinance_client.py` con `YFSnapshot`, `get_snapshot`, `SOURCE_YFINANCE`.
- Tests unitarios de `get_snapshot`: CA-YF-7, CA-YF-8, CA-YF-9, CA-YF-10, CA-YF-11, CA-YF-12, CA-YF-15, CA-YF-16, CA-YF-17, CS-YF-1 (tests CS-YF-1a y CS-YF-1b), CS-YF-2, CS-YF-4.
- `requirements.txt` actualizado con `yfinance>=0.2.48`.
- Verificación manual CS-YF-6: `pip-audit -r requirements.txt --desc` sin CVEs MEDIUM+ en dependencias de yfinance (checklist de deploy).

**Criterio de completitud:** todos los tests de S1 en verde, NetworkGuard no dispara en ningún test de S1.

### S2: Integración en query_handler + market_data + basic_card

**Entregables:**
- `market_data.py`: `SOURCE_YFINANCE` en `SOURCES`.
- `basic_card.py`: entrada "yfinance" en `_SOURCE_LABEL`.
- `query_handler.py`: `_snapshot_has_price`, `_enrich_snapshot_with_yf`, bloque fallback en `_run_basic_card`.
- Tests de integración: CA-YF-1 a CA-YF-6, CA-YF-13, CA-YF-14, CS-YF-3, CS-YF-5, CS-YF-7.

**Criterio de completitud:** todos los tests de S1 + S2 en verde, el test de ASML (CA-YF-1) produce una ficha con precio visible.

### S3: Documentación

**Entregables:**
- Mover esta spec de `specs/abiertas/` a `specs/cerradas/`.
- Actualizar el MEMORY.md con el nuevo estado de Iter-3.
- Revisar/actualizar el README del proyecto si menciona las fuentes de datos.

---

## Sección 17 — SCOPE FREEZE

### Entra en Iter-3

| Item | Descripción |
|------|-------------|
| `yfinance_client.py` | Nuevo módulo con `get_snapshot` y `YFSnapshot` |
| `market_data.py` | Solo: agregar `SOURCE_YFINANCE` al frozenset `SOURCES` |
| `basic_card.py` | Solo: agregar `"yfinance"` a `_SOURCE_LABEL` |
| `query_handler.py` | Solo en `_run_basic_card`: helpers `_snapshot_has_price`, `_enrich_snapshot_with_yf`, bloque fallback |
| `requirements.txt` | `yfinance>=0.2.48` |
| Tests CA-YF-1 a CA-YF-17 | Tests unitarios + integración listados en Sección 4 |
| Tests CS-YF-1 a CS-YF-7 | Tests de seguridad listados en Sección 5 |

### Explícitamente fuera de Iter-3

| Item | Razón de exclusión |
|------|--------------------|
| yfinance en flujo `/avanzado` | El análisis completo tiene sus propias fuentes (Finnhub + FMP); no se probó la compatibilidad de los campos de yfinance con los modelos de valoración |
| yfinance para estados financieros | yfinance no es fuente confiable ni estructurada para income statement / balance sheet |
| Búsqueda de símbolos alternativos (ej. ASML.AS) | Complejidad no justificada en esta iteración; el ticker se prueba tal cual viene |
| Otras fuentes de market data (Twelve Data, Alpha Vantage, etc.) | Fuera de scope; evaluar en Iter-4+ si yfinance tampoco cubre |
| Caché de resultados de yfinance | Complejidad no justificada; cada request de ficha básica es independiente |
| Cambios a `MarketDataService.fetch()` | El enriquecimiento es post-fetch en el handler, no dentro del servicio |
| Cambios a la firma de `build_basic_card` | Módulo puro congelado; Opción B descartada (ver D-YF-5) |
| Logs de auditoría con precio/datos | Prohibido por CS-YF-3 |

---

*Fin de spec SDD_yfinance_fallback_iter3.md — Iter-3*
