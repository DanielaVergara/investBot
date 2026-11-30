# SDD — yfinance como fuente de estados financieros (Iter-4)

**Estado:** CERRADA — implementada, QA y security finales VERDE  
**Fecha:** 2026-11-29  
**Autor:** Architect (pipeline BMAD)  
**Revisión:** 0.3 — security (get_running_loop, numpy float, try/except exterior, NetworkGuard, CA-YF4-16) + QA (CA-YF4-17 a CA-YF4-21, corrección CA-YF4-14, regresión test_sb_fmp)  
**Siguiente paso:** `implementer`

---

## Sección 0 — Resumen del problema y solución

### Problema

Para ciertos tickers (ej. ASML — empresa holandesa en Nasdaq), el plan gratuito de FMP devuelve 402 en los endpoints `/income-statement`, `/balance-sheet-statement` y `/cash-flow-statement`. El cliente `fmp_provider.FmpProvider` captura esas excepciones y devuelve listas vacías. El motor de análisis detecta las listas vacías en su abort-check y activa la condición T2 (`abort_reason = "sin_estados"`), lo que lleva a mostrar solo la ficha básica de mercado en lugar del análisis completo (Valor Justo, ratios, pilares).

yfinance provee gratuitamente `income_stmt`, `balance_sheet` y `cashflow` para la mayoría de estas empresas, incluidas ASML y otras que cotizan en mercados no-US. Esta spec integra yfinance como segundo nivel de fallback para estados financieros anuales, permitiendo el análisis completo cuando FMP no tiene cobertura.

### Solución

Agregar `YFinanceProvider` como nuevo proveedor en la cadena `FundamentalsService`. Cuando `FmpProvider` detecta que los tres bloques de estados financieros están vacíos, lanza `ProviderUnavailable("fmp_sin_estados")` en lugar de devolver el resultado vacío. El servicio avanza entonces a `YFinanceProvider`, que extrae los estados de yfinance, los normaliza al formato de dicts que el motor ya espera, y construye un `FundamentalsResult` con `source = "yfinance"` y `*_fuente = DATOS_FUENTE_ANUAL_FALLBACK`. Si yfinance también falla, el servicio devuelve `None`; `query_handler` detecta ese `None` explícitamente y activa el camino de ficha básica.

---

## Sección 1 — Inventario de archivos afectados

| Archivo | Tipo de cambio |
|---|---|
| `src/investbot/fundamentals.py` | Agregar `"fmp_sin_estados"` y `"yf_sin_datos"` a `FALLBACK_CODES`; agregar `"yfinance"` a `SOURCES` |
| `src/investbot/fmp_provider.py` | Levantar `ProviderUnavailable("fmp_sin_estados")` cuando los tres estados son vacíos |
| `src/investbot/yfinance_client.py` | Agregar `YFFinancials` dataclass y función `get_financials` |
| `src/investbot/yfinance_provider.py` | Archivo nuevo: `YFinanceProvider` |
| `src/investbot/query_handler.py` | Manejar `fundamentals_result is None` después de `fundamentals_service.get` |
| `src/investbot/bot.py` | Agregar `YFinanceProvider` a la cadena de proveedores en ambos puntos de construcción |

---

## Sección 2 — Decisiones de diseño

### D-YF4-1: `YFinanceProvider` como proveedor en la cadena `FundamentalsService`, NO como lógica ad-hoc en `query_handler`

La arquitectura existente tiene `FundamentalsService` como chain-of-responsibility: cada proveedor implementa `FundamentalsProvider.fetch` y el servicio recorre la cadena hasta el primero que sirve. Integrar yfinance como un proveedor más mantiene la cohesión del diseño y evita dispersar lógica de fuentes en `query_handler`.

La alternativa (interceptar T2 en `_run_analysis` y relanzar `fetch_and_analyze_parts` con un resultado sintético) requeriría duplicar lógica de análisis o exponer el resultado de yfinance como parámetro, complicando un flujo ya largo.

Posición en la cadena: `[EdgarProvider?, FmpProvider, YFinanceProvider]`. `YFinanceProvider` siempre va último, después de FMP.

### D-YF4-2: `FmpProvider` levanta `ProviderUnavailable("fmp_sin_estados")` cuando todos los estados son vacíos

**Condición exacta:** al final de `FmpProvider.fetch`, antes del bloque de `own_metrics`, si `result.income_statements`, `result.balance_sheets` y `result.cash_flows` son todos vacíos simultáneamente, levantar `ProviderUnavailable("fmp_sin_estados")`.

Esta condición cubre tanto el caso 402 (FMP rechaza el ticker) como el caso de listas genuinamente vacías (FMP no tiene datos). En ambos casos la semántica es la misma: FMP no puede servir este ticker; tiene sentido intentar con el siguiente proveedor.

**Importante:** si alguno de los tres tiene datos (p. ej. income devuelve algo pero balance está vacío), `FmpProvider` devuelve el resultado tal cual, sin `ProviderUnavailable`. El abort-check existente en `query_handler` maneja ese caso parcial como antes. No se trata de mezclar fuentes a nivel de campo individual.

### D-YF4-3: `get_financials` es una función síncrona en `yfinance_client.py`

Consistente con `get_snapshot`, que también es síncrona. yfinance es una biblioteca síncrona; forzar una interfaz async en el módulo requeriría wrappers artificiales.

`YFinanceProvider.fetch` (async, por el protocolo) llama a `get_financials` mediante `asyncio.get_running_loop().run_in_executor(None, get_financials, ticker)`. **Usar `get_running_loop()`, no `get_event_loop()`** — dentro de una corrutina activa, `get_event_loop()` está deprecado desde Python 3.10 y puede devolver un loop incorrecto en contextos de test (CWE-477, Hallazgo 1 de security). `get_running_loop()` está disponible desde Python 3.7 y es la API correcta. Esto evita bloquear el event loop durante los HTTP calls de yfinance (que son más costosos que `fast_info`, pues descargan hojas de cálculo financieras completas).

### D-YF4-4: Nuevo dataclass `YFFinancials` en `yfinance_client.py`

```python
@dataclasses.dataclass(frozen=True)
class YFFinancials:
    income: list[dict]      # series anual, más reciente primero, dicts con keys FMP
    balance: list[dict]     # series anual (mínimo 1 entrada), misma convención
    cashflow: list[dict]    # series anual, más reciente primero, dicts con keys FMP
```

Cada elemento es un dict de Python con las mismas keys que usa el motor (ver Sección 3). La normalización ocurre dentro de `get_financials` antes de retornar el dataclass; `YFinanceProvider` solo construye el `FundamentalsResult` sin más transformación.

### D-YF4-5: Períodos — hasta 5 anuales para income y cashflow; 1 (el más reciente) para balance

yfinance expone hasta 4-5 columnas en `income_stmt` y `cashflow`, y hasta 4-5 en `balance_sheet`. Usar todas las columnas disponibles, con límite de 5. `balance` solo necesita 1 entrada (la más reciente) porque `query_handler` solo lee `balance_sheets[0]` para activos/pasivos circulantes y deuda.

Los tres flags `*_fuente` del `FundamentalsResult` deben ser `rules.DATOS_FUENTE_ANUAL_FALLBACK`. Los campos `*_q` del resultado quedan como listas vacías.

Consecuencia para el motor: el análisis usa la rama `else` de `fetch_and_analyze_parts` (datos anuales), lo que ya funciona hoy para FMP con datos anuales. No hay regresión en la lógica de cálculo.

### D-YF4-6: `source = "yfinance"` requiere agregar `"yfinance"` a `SOURCES`

`FundamentalsResult.__post_init__` valida que `source in SOURCES`. Hoy `SOURCES = frozenset({"sec_edgar", "fmp"})`. Se agrega `"yfinance"` al conjunto.

Impacto en `summary.py` y `ai_explain.py`: cualquier código que haga `switch/match` sobre `source` debe tratar `"yfinance"` igual que `"fmp"` (ninguna marca especial de procedencia, misma nota de pie que FMP). Se debe auditar la aparición de `result.source` en `summary.py` y `ai_explain.py` para asegurarse de que `"yfinance"` no queda como rama no cubierta.

### D-YF4-7: `own_metrics = None` para `YFinanceProvider`

yfinance no expone key-metrics en el formato de FMP (ROE, Debt-to-Equity, Net Debt/EBITDA, Dividend Yield, Payout Ratio). `own_metrics = None` es el valor correcto; el motor ya maneja `None` en `rules.extract_key_metrics_extras`. Los cinco campos de extras quedarán como `None` en el análisis, igual que hoy cuando FMP no devuelve `own_metrics`.

### D-YF4-8: Manejar `fundamentals_result = None` en `query_handler`

Hoy, `fundamentals_service.get` nunca devuelve `None` en producción (FmpProvider siempre devuelve un resultado no-None). Con la modificación de D-YF4-2, si todos los proveedores lanzan `ProviderUnavailable`, `get` devuelve `None`. En ese caso, la línea `income_statements = fundamentals_result.income_statements` crashea con `AttributeError`.

**Fix:** inmediatamente después de `fundamentals_result = await fundamentals_service.get(...)` y antes de acceder a sus propiedades, agregar:

```python
if fundamentals_result is None:
    if _mkt is not None:
        _mkt["abort_reason"] = "sin_estados"
        _mkt["fallback_codes"] = ()
    return [f"No pude obtener suficientes datos de {ticker} para analizarlo ahora mismo."]
```

Este es el mismo mensaje y el mismo abort_reason que usa el abort-check existente; el comportamiento visible para el usuario es idéntico al T2 de hoy.

### D-YF4-9: `YFinanceProvider` no es cacheable (no implementa `cacheable = True`)

La caché de `FundamentalsService` solo aplica a proveedores con `cacheable = True` (hoy solo EdgarProvider). yfinance es más rápido que EDGAR (no parsea XBRL) y el plan free de yfinance no tiene un límite de tasa documentado que justifique el overhead de caché. Comportamiento sin caché es idéntico a `FmpProvider` hoy: sin estado, sin caché, sin single-flight.

---

## Sección 3 — Mapeo de campos yfinance → keys del motor

El motor (a través de `rules.py` y `fmp_provider.py`) consume dicts con estas keys exactas. `get_financials` debe producir dicts con esas keys o dejar los campos ausentes como `None` (el motor maneja `dict.get(key)` → `None`).

### 3.1 Income statement

| Key del motor (FMP) | Fila en `yf.Ticker.income_stmt` | Obligatorio para el motor |
|---|---|---|
| `revenue` | `Total Revenue` | Sí (abort-check) |
| `netIncome` | `Net Income` | Sí (abort-check; EPS) |
| `costOfRevenue` | `Cost Of Revenue` | No (margen bruto = None si falta) |
| `incomeTaxExpense` | `Tax Provision` | No (TTM queda unavailable si falta) |
| `incomeBeforeTax` | `Pretax Income` | No (ídem) |
| `interestExpense` | `Interest Expense` | No (WACC Kd = None si falta) |
| `weightedAverageShsOutDil` | `Diluted Average Shares` | No (EPS directo si no hay shares) |
| `weightedAverageShsOut` | `Basic Average Shares` | No (fallback de shares) |
| `eps` | `Diluted EPS` | No (fallback de EPS directo) |

**Nota:** yfinance puede no tener `Interest Expense` para empresas financieras o que no reportan ese renglón explícitamente. Debe mapearse a `None` si la fila no existe en el DataFrame, no a `0`.

**Nota sobre shares:** `income_stmt` de yfinance puede no incluir `Diluted Average Shares` y `Basic Average Shares` para todos los tickers. Si no están presentes, `weightedAverageShsOutDil` y `weightedAverageShsOut` quedan ausentes del dict (no se incluyen). El motor calculará EPS directo desde `eps` si está disponible.

### 3.2 Balance sheet

Solo se usa una entrada (la más reciente). Se leen estos campos del `balance_sheet` DataFrame:

| Key del motor (FMP) | Fila en `yf.Ticker.balance_sheet` | Obligatorio para el motor |
|---|---|---|
| `totalCurrentAssets` | `Current Assets` | No (ratio liquidez = None si falta) |
| `totalCurrentLiabilities` | `Current Liabilities` | No (ídem) |
| `shortTermDebt` | `Current Debt` | No (deuda total = None si falta alguno) |
| `longTermDebt` | `Long Term Debt` | No (ídem) |

### 3.3 Cash flow

| Key del motor (FMP) | Fila en `yf.Ticker.cashflow` | Obligatorio para el motor |
|---|---|---|
| `operatingCashFlow` | `Operating Cash Flow` | No (FCF = 0 si falta, con `strict=False`) |
| `capitalExpenditure` | `Capital Expenditure` | No (ídem; yfinance lo reporta negativo — el motor aplica `abs()`) |
| `freeCashFlow` | `Free Cash Flow` | No (informativo; el motor no lo usa directamente) |

**Nota sobre CapEx:** yfinance reporta `Capital Expenditure` como valor negativo (salida de efectivo). El motor ya aplica `abs(s.get("capitalExpenditure") or 0)` en `rules.build_fcf_historial`. Almacenar el valor exacto de yfinance (negativo) es correcto; no se debe invertir el signo.

---

## Sección 4 — Especificación de `get_financials`

### Firma

```python
def get_financials(ticker: str) -> Optional[YFFinancials]:
```

### Precondiciones

- `ticker` debe pasar `_TICKER_RE.fullmatch(ticker)`. Si no cumple, devolver `None` inmediatamente sin llamar a `yf.Ticker` (CS-YF4-1).
- Solo debe llamarse desde `YFinanceProvider.fetch` vía `run_in_executor`.

### Postcondiciones

- Devuelve `None` si yfinance no tiene datos financieros (DataFrames vacíos o ausentes).
- Devuelve `YFFinancials` con al menos una fila en `income` y una en `balance` y una en `cashflow`. Si alguna de las tres está vacía, devuelve `None` (mismo criterio del abort-check del motor: los tres son necesarios).
- Nunca lanza (todo el cuerpo en `try/except Exception`, CS-YF4-2).
- Nunca loguea valores financieros; solo loguea `type(exc).__name__` y `ticker` (CS-YF4-3).
- Llama a `yf.Ticker(ticker)` exactamente una vez.
- Accede a `.income_stmt`, `.balance_sheet`, `.cashflow` en un bloque try/except cada uno (CS-YF4-4): si uno falla, los otros no se abortan.

### Algoritmo

```
1. Validar ticker con _TICKER_RE.fullmatch. Si falla → None.
2. try:  # bloque exterior — cubre yf.Ticker(ticker) y lo que sigue (CS-YF4-2)
   t = yf.Ticker(ticker)  # una sola instancia
3. income_rows = []
   try:
       df = t.income_stmt  # DataFrame, columnas = fechas (reciente primero), filas = conceptos
       income_rows = _df_to_income_dicts(df)
   except Exception as exc:
       logger.warning("yfinance income_stmt error %s ticker=%s", type(exc).__name__, ticker)
4. balance_rows = []
   try:
       df = t.balance_sheet
       balance_rows = _df_to_balance_dicts(df)
   except Exception as exc:
       logger.warning("yfinance balance_sheet error %s ticker=%s", type(exc).__name__, ticker)
5. cashflow_rows = []
   try:
       df = t.cashflow
       cashflow_rows = _df_to_cashflow_dicts(df)
   except Exception as exc:
       logger.warning("yfinance cashflow error %s ticker=%s", type(exc).__name__, ticker)
6. Si income_rows vacío OR balance_rows vacío OR cashflow_rows vacío → None
7. Devolver YFFinancials(income=income_rows, balance=balance_rows[:1], cashflow=cashflow_rows)
```

Nota: `balance` se recorta a 1 entrada en el paso 7 (solo se necesita la más reciente). `income` y `cashflow` se pasan completos (hasta 5 períodos); el llamador usa todos para el historial de CAGR.

### Funciones auxiliares privadas

```
_df_to_income_dicts(df: DataFrame) -> list[dict]
_df_to_balance_dicts(df: DataFrame) -> list[dict]
_df_to_cashflow_dicts(df: DataFrame) -> list[dict]
```

Estas funciones:
1. Verifican que el DataFrame no es vacío (`df is None or df.empty`); si está vacío, retornan `[]`.
2. Iteran sobre las columnas del DataFrame (cada columna = un período, reciente primero, hasta 5).
3. Para cada columna, construyen un dict extrayendo solo las keys de la tabla de mapeo (Sección 3).
4. Para extraer un valor: `df.at[row_label, col]` si `row_label in df.index`, de lo contrario no incluir la key en el dict (no incluir `None` explícito, dejar ausente).
5. Validar cada valor con conversión explícita a `float` (Hallazgo 2 security — numpy >= 2.0 ya no hereda de `float`):
   ```python
   if isinstance(v, bool):
       continue  # excluir bools primero
   try:
       val = float(v)  # convierte numpy.float64/int64 y Python int/float
   except (TypeError, ValueError):
       continue  # excluir si no convertible
   if not math.isfinite(val):
       continue  # excluir NaN e Inf
   # usar val (ya es Python float)
   ```
   No usar `isinstance(v, (int, float))` directamente: falla con `numpy.float64` en numpy >= 2.0.
6. No incluir dicts que no tengan al menos `revenue` (income) / `totalCurrentAssets` (balance) / `operatingCashFlow` (cashflow). Estos son los campos mínimos para que el dict sea útil.

---

## Sección 5 — Especificación de `YFinanceProvider`

Archivo nuevo: `src/investbot/yfinance_provider.py`.

```python
class YFinanceProvider:
    name = "yfinance"
    # Sin `cacheable = True`: sin caché, sin single-flight (D-YF4-9).

    async def fetch(
        self, ticker: str, *, quarters: int, skip_own_metrics: bool = False
    ) -> Optional[FundamentalsResult]:
        """
        1. Llamar get_financials(ticker) via run_in_executor.
        2. Si devuelve None, raise ProviderUnavailable("yf_sin_datos").
        3. Construir FundamentalsResult con:
           - source = "yfinance"
           - income_q = []  (no hay trimestrales)
           - income_a = yf_financials.income
           - balance_q = []
           - balance_a = yf_financials.balance
           - cash_q = []
           - cash_a = yf_financials.cashflow
           - own_metrics = None  (D-YF4-7)
           - income_fuente = rules.DATOS_FUENTE_ANUAL_FALLBACK
           - cash_fuente = rules.DATOS_FUENTE_ANUAL_FALLBACK
           - balance_fuente = rules.DATOS_FUENTE_ANUAL_FALLBACK
        4. Devolver el FundamentalsResult.
        """
```

Comportamiento de `skip_own_metrics`: ignorado (siempre `own_metrics = None`; no hay llamada que condicionar).

Comportamiento de `quarters`: ignorado (yfinance solo tiene datos anuales). No se silencia este parámetro — se acepta y se descarta, igual que EdgarProvider lo usa para la selección de trimestres.

---

## Sección 6 — Cambios a archivos existentes

### 6.1 `fundamentals.py`

```python
# Cambio 1: agregar a SOURCES
SOURCES = frozenset({"sec_edgar", "fmp", "yfinance"})

# Cambio 2: agregar a FALLBACK_CODES (dentro del frozenset literal)
"fmp_sin_estados",   # FmpProvider: tres bloques vacíos -> cedió paso al siguiente
"yf_sin_datos",      # YFinanceProvider: yfinance no tiene datos para este ticker
```

Ningún otro cambio en este archivo.

### 6.2 `fmp_provider.py`

Al final de `FmpProvider.fetch`, inmediatamente antes del bloque de `own_metrics` y después de que `result` está construido, agregar:

```python
# D-YF4-2: si los tres bloques están vacíos, ceder paso al siguiente proveedor.
if (
    not result.income_statements
    and not result.balance_sheets
    and not result.cash_flows
):
    raise ProviderUnavailable("fmp_sin_estados")
```

Importar `ProviderUnavailable` de `fundamentals`. Este import ya existe si `FmpProvider` ya importa del módulo; si no, agregar.

### 6.3 `query_handler.py`

En `fetch_and_analyze_parts`, inmediatamente después del bloque `try/except` que llama a `fundamentals_service.get`:

```python
# D-YF4-8: todos los proveedores en la cadena cedieron (ninguno pudo servir).
if fundamentals_result is None:
    if _mkt is not None:
        _mkt["abort_reason"] = "sin_estados"
        _mkt["fallback_codes"] = ()
    return [f"No pude obtener suficientes datos de {ticker} para analizarlo ahora mismo."]
```

Este bloque va después del `except Exception as _exc: raise` existente y antes de `income_statements = fundamentals_result.income_statements`.

### 6.4 `bot.py`

En la función que construye el `FundamentalsService`, agregar `YFinanceProvider` como último elemento de la lista de proveedores en ambos puntos:

**Con `sec_edgar_user_agent` (cadena completa):**

```python
fundamentals_service = fundamentals.FundamentalsService(
    [
        edgar_provider.EdgarProvider(sec_edgar_http, sec_edgar_user_agent),
        fmp_provider.FmpProvider(fmp_http, fmp_api_key),
        yfinance_provider.YFinanceProvider(),   # Iter-4: nuevo
    ]
)
```

**En `query_handler.py` (cadena inline sin EDGAR):**

```python
fundamentals_service = clients.fundamentals or fundamentals.FundamentalsService(
    [
        fmp_provider.FmpProvider(clients.fmp_http, clients.fmp_api_key),
        yfinance_provider.YFinanceProvider(),   # Iter-4: nuevo
    ]
)
```

Agregar `from investbot import yfinance_provider` en los imports de `bot.py` y `query_handler.py`.

---

## Sección 7 — Criterios de seguridad

### CS-YF4-1: Validación del ticker antes de llamar a yfinance

`get_financials` aplica `_TICKER_RE.fullmatch(ticker)` antes de cualquier llamada a `yf.Ticker`. La regex existente `[A-Z0-9.\-^=]{1,20}` cubre los tickers válidos. Si el ticker no cumple, `get_financials` devuelve `None` inmediatamente sin loguear el valor recibido (misma convención que `get_snapshot`, CS-YF-1 de Iter-3).

### CS-YF4-2: Nunca dejar burbujear excepciones de yfinance

`get_financials` envuelve la llamada a `yf.Ticker(ticker)` y cada acceso a `.income_stmt`/`.balance_sheet`/`.cashflow` en su propio `try/except Exception` (ver algoritmo en Sección 4). `YFinanceProvider.fetch` envuelve `get_financials` en un try/except que convierte cualquier excepción no capturada en `ProviderUnavailable("yf_sin_datos")`.

### CS-YF4-3: Logging seguro — nunca loguear valores financieros

Idéntico a CS-YF-3 de Iter-3: solo se puede loguear `type(exc).__name__` y el `ticker` (que ya pasó `_TICKER_RE`). No loguear DataFrames, arrays, valores numéricos, ni mensajes de error de yfinance que puedan incluir texto del ticker o datos financieros.

### CS-YF4-4: Acceso defensivo a DataFrames por columna

Los DataFrames de yfinance pueden tener columnas faltantes, índices con nombres distintos entre versiones o regiones, o celdas con `NaN`/`None`. El acceso debe ser:
- Comprobar `row_label in df.index` antes de `df.at[row_label, col]`.
- Validar el tipo y finitud del valor extraído (igual que `_num` en `get_snapshot`).
- Nunca asumir que un DataFrame tiene al menos N columnas sin verificarlo.

### CS-YF4-5: `yfinance` solo llamado vía `get_financials`

`yf.Ticker` NO debe llamarse directamente desde `YFinanceProvider` ni desde ningún módulo que no sea `yfinance_client.py`. El patrón de mock `patch("investbot.yfinance_client.yf.Ticker")` cubre toda la superficie de red si se respeta esta regla.

### CS-YF4-6: `run_in_executor` sin parámetros de usuario no validados

`get_financials` recibe solo `ticker` como argumento, que ya fue validado por `_TICKER_RE` tanto en `get_financials` mismo (CS-YF4-1) como previamente en `query_handler` antes de llegar al provider. No se pasan lambdas con closures sobre datos de usuario a `run_in_executor`.

---

## Sección 8 — Tests requeridos (criterios de aceptación para QA)

### CA-YF4-1: `get_financials` con DataFrame válido de las tres hojas — devuelve `YFFinancials` con income/balance/cashflow correctamente mapeados

Setup: mock de `yf.Ticker` con DataFrames sintéticos que tengan al menos `Total Revenue`, `Net Income`, `Current Assets`, `Current Liabilities`, `Operating Cash Flow`, `Capital Expenditure`.

Verificar: `income[0]["revenue"]` y `income[0]["netIncome"]` son `float`; `balance[0]["totalCurrentAssets"]` es `float`; `cashflow[0]["operatingCashFlow"]` es `float`.

### CA-YF4-2: `get_financials` con DataFrame de income vacío — devuelve `None`

Setup: `income_stmt` devuelve DataFrame vacío; `balance_sheet` y `cashflow` tienen datos.

Verificar: resultado es `None`.

### CA-YF4-3: `get_financials` con `income_stmt` que lanza — devuelve `None`, loguea `type(exc).__name__`

Setup: `ticker_obj.income_stmt` lanza `RuntimeError("…")`.

Verificar: resultado es `None`; capturar logs y verificar que se logueó `RuntimeError` y el ticker, pero no el mensaje de la excepción ni ningún valor financiero.

### CA-YF4-4: `get_financials` con ticker inválido — devuelve `None` sin llamar a `yf.Ticker`

Setup: pasar `ticker = "inválido con espacios"` (no pasa `_TICKER_RE`).

Verificar: `yf.Ticker` nunca fue llamado.

### CA-YF4-5: `get_financials` con `Capital Expenditure` negativo — no invierte el signo

Setup: `cashflow` DataFrame con `Capital Expenditure = -5_000_000_000`.

Verificar: `cashflow[0]["capitalExpenditure"] == -5_000_000_000` (valor negativo conservado).

### CA-YF4-6: `get_financials` con fila de concepto ausente — no incluye la key en el dict

Setup: DataFrame sin fila `Interest Expense`.

Verificar: `"interestExpense" not in income[0]` (ausente, no `None` explícito).

### CA-YF4-7: `get_financials` con valor NaN en celda — no incluye la key

Setup: DataFrame con `Net Income = NaN`.

Verificar: `"netIncome" not in income[0]`.

### CA-YF4-8: `YFinanceProvider.fetch` cuando `get_financials` devuelve `None` — levanta `ProviderUnavailable("yf_sin_datos")`

Setup: mock de `get_financials` que devuelve `None`.

Verificar: `fetch` levanta `ProviderUnavailable` con `code = "yf_sin_datos"`.

### CA-YF4-9: `FmpProvider.fetch` cuando los tres estados son vacíos — levanta `ProviderUnavailable("fmp_sin_estados")`

Setup: FMP responde con listas vacías en los seis endpoints (quarterly + annual para los tres estados).

Verificar: `fetch` levanta `ProviderUnavailable` con `code = "fmp_sin_estados"`. (El prerequisito CA-YF4-17 debe pasar primero para garantizar que el constructor no lance `ValueError`.)

### CA-YF4-10: `FmpProvider.fetch` cuando income tiene datos pero balance está vacío — devuelve `FundamentalsResult` sin `ProviderUnavailable`

Setup: FMP devuelve income con 1 elemento, balance y cashflow vacíos.

Verificar: `fetch` devuelve un `FundamentalsResult` (no levanta). El abort-check de `query_handler` manejará este caso como T2.

### CA-YF4-11: `FundamentalsService` con cadena `[FmpProvider, YFinanceProvider]` cuando FMP levanta `fmp_sin_estados` — intenta `YFinanceProvider` y devuelve su resultado

Setup: `FmpProvider.fetch` levanta `ProviderUnavailable("fmp_sin_estados")`; `YFinanceProvider.fetch` devuelve un `FundamentalsResult` válido con `source = "yfinance"`.

Verificar: `service.get(...)` devuelve el `FundamentalsResult` de yfinance con `fallback_codes = ("fmp_sin_estados",)`.

### CA-YF4-12: `FundamentalsService` cuando ambos proveedores fallan — devuelve `None`

Setup: `FmpProvider` levanta `ProviderUnavailable("fmp_sin_estados")`; `YFinanceProvider` levanta `ProviderUnavailable("yf_sin_datos")`.

Verificar: `service.get(...)` devuelve `None`.

### CA-YF4-13: `fetch_and_analyze_parts` cuando `fundamentals_service.get` devuelve `None` — retorna mensaje de datos insuficientes, sink tiene `abort_reason = "sin_estados"`

Setup: `FundamentalsService` mockeado que devuelve `None` para cualquier ticker; market data disponible (quote y profile tienen datos).

Verificar: retorna lista con el mensaje "No pude obtener suficientes datos…"; `explain_context_sink.market["abort_reason"] == "sin_estados"`.

### CA-YF4-14: Integración completa — ticker que FMP rechaza (mock 402 en los tres estados) termina con análisis completo gracias a yfinance

Setup: `FmpProvider.fetch` levanta `ProviderUnavailable("fmp_sin_estados")`; `YFinanceProvider.fetch` devuelve `FundamentalsResult` con datos realistas de un ticker como ASML (revenue, netIncome, etc.).

Verificar: `fetch_and_analyze_parts` completa sin abort, devuelve partes del análisis (Valor Justo, ratios, pilares), y el `FundamentalsResult` del sink tiene `source = "yfinance"`, `income_fuente == rules.DATOS_FUENTE_ANUAL_FALLBACK`, `cash_fuente == rules.DATOS_FUENTE_ANUAL_FALLBACK`, `balance_fuente == rules.DATOS_FUENTE_ANUAL_FALLBACK`.

### CA-YF4-15: NetworkGuard cubre las llamadas de yfinance en tests — sin `patch("investbot.yfinance_client.yf.Ticker")`, el NetworkGuard dispara antes que yfinance haga red

Este test verifica que el NetworkGuard existente bloquea la red para yfinance igual que para FMP/Finnhub. Sin mock de `yf.Ticker`, al llamar `get_financials("AAPL")`, debe lanzarse la excepción del NetworkGuard (no una excepción de red real de yfinance).

**Nota (Hallazgo 5 security):** yfinance >= 0.2 usa `requests` → `urllib3` → `socket`, por lo que `socket.socket.connect` del NetworkGuard lo cubre. Verificar que yfinance no usa `curl_cffi`; si lo usara, habría que agregar `curl_cffi.requests.Session.request` al NetworkGuard (igual que se hizo en Iter-3 para el `get_snapshot`).

### CA-YF4-16: `source = "yfinance"` no produce texto incorrecto en `summary.py` y `ai_explain.py`

Ver CA-YF4-18 para el test concreto. Este criterio se da por verificado cuando CA-YF4-18 pasa.

### CA-YF4-17: `"fmp_sin_estados"` y `"yf_sin_datos"` están en `FALLBACK_CODES`; `"yfinance"` está en `SOURCES`

Setup: importar `fundamentals.FALLBACK_CODES` y `fundamentals.SOURCES`.

Verificar:
- `"fmp_sin_estados" in fundamentals.FALLBACK_CODES`
- `"yf_sin_datos" in fundamentals.FALLBACK_CODES`
- `"yfinance" in fundamentals.SOURCES`
- `ProviderUnavailable("fmp_sin_estados")` construye sin `ValueError` (el constructor no lanza)
- `ProviderUnavailable("yf_sin_datos")` construye sin `ValueError`

Archivo: `tests/test_yf_financials_iter4.py`

### CA-YF4-18: Smoke test: `summary.py` y `ai_explain.py` con `source="yfinance"` no lanzan ni producen texto inválido

Setup: construir `FundamentalsResult` mínimo con `source="yfinance"`, todos los `*_fuente` en `rules.DATOS_FUENTE_ANUAL_FALLBACK`, al menos 1 elemento en `income_a`, `balance_a`, `cash_a`. Llamar las funciones que usan `result.source` en `summary.py` y en `ai_explain.py`.

Verificar: ninguna llamada lanza excepción. El texto retornado no es vacío y no contiene literales de error como `"None"` o `"unknown source"`. Si existe `match`/`if-elif` sobre `source`, la rama `"yfinance"` no cae en `else` que produzca texto inesperado.

Archivo: `tests/test_yf_financials_iter4.py`

### CA-YF4-19: `_df_to_income_dicts` con DataFrame sin `Total Revenue` — devuelve `[]`, `get_financials` devuelve `None`

Setup: `income_stmt` DataFrame con 2 columnas, ambas sin fila `Total Revenue` (solo tiene `Net Income`). `balance_sheet` y `cashflow` tienen datos completos.

Verificar: `get_financials` devuelve `None` (income_rows queda `[]` tras filtrado por campo mínimo).

Archivo: `tests/test_yf_financials_iter4.py`

### CA-YF4-20: `_df_to_income_dicts` con 7 columnas — devuelve exactamente 5 dicts

Setup: `income_stmt` DataFrame con 7 columnas (7 períodos anuales), todas con `Total Revenue` y `Net Income` válidos.

Verificar: `len(income_rows) == 5`. El dict `income_rows[0]` corresponde a la columna más reciente (primera columna del DataFrame de yfinance).

Archivo: `tests/test_yf_financials_iter4.py`

### CA-YF4-21: Regresión — `test_sb_ca2_premium_en_el_anual_deja_vacio_sin_excepcion` actualizado para D-YF4-2

Los tests parametrizados `test_sb_ca2_premium_en_el_anual_deja_vacio_sin_excepcion` para `which="cash"` y `which="balance"` en `tests/test_sb_fmp.py` producen income=[], balance=[], cashflow=[] simultáneamente, disparando D-YF4-2. El implementer debe modificar estos tests para esperar `ProviderUnavailable(code="fmp_sin_estados")` en vez de `FundamentalsResult` con atributos vacíos, o ajustar el router del test para que income tenga al menos 1 elemento.

Verificar: `pytest tests/test_sb_fmp.py -k premium_en_el_anual` pasa con los tests actualizados.

---

## Sección 9 — Lo que esta spec NO cubre (fuera de alcance)

- **Estados trimestrales desde yfinance:** `yf.Ticker.quarterly_income_stmt` existe pero los DataFrames trimestrales son menos estables entre versiones de yfinance. Esta spec usa solo los DataFrames anuales. TTM queda como `None` cuando la fuente es yfinance; el motor ya maneja ese caso mediante la rama `anual_fallback`.
- **`own_metrics` desde yfinance:** yfinance no tiene un equivalente de `/key-metrics` de FMP. Los cinco campos extras (ROE, D/E, Net Debt/EBITDA, Dividend Yield, Payout Ratio) quedan como `N/D` cuando la fuente es yfinance.
- **Caché para yfinance:** se puede agregar en una iteración posterior si el rendimiento lo justifica.
- **Texto de procedencia específico para yfinance en el resumen:** `summary.py` puede mostrar una nota "Fuente: Yahoo Finance" en el pie del análisis cuando `source = "yfinance"`. Esta spec no incluye ese cambio; el comportamiento con `source = "yfinance"` debe ser idéntico al de `source = "fmp"` a nivel de texto de salida.
- **Empresas con moneda no-USD:** yfinance reporta valores en la moneda de cotización del ticker (EUR para ASML). El motor no hace conversión de moneda (tampoco lo hace FMP). Esta spec no introduce conversión; los valores se usan tal cual. Si el motor ya tolera reportes en EUR cuando la fuente es FMP, también los tolerará de yfinance.

---

## Sección 10 — Convención de IDs de esta spec

| ID | Tipo | Descripción |
|---|---|---|
| D-YF4-1 | Decisión | YFinanceProvider en la cadena FundamentalsService |
| D-YF4-2 | Decisión | FmpProvider lanza ProviderUnavailable cuando todos los estados están vacíos |
| D-YF4-3 | Decisión | get_financials es síncrona; YFinanceProvider.fetch usa run_in_executor |
| D-YF4-4 | Decisión | Dataclass YFFinancials en yfinance_client.py |
| D-YF4-5 | Decisión | 5 períodos anuales para income/cashflow, 1 para balance |
| D-YF4-6 | Decisión | "yfinance" se agrega a SOURCES |
| D-YF4-7 | Decisión | own_metrics = None para YFinanceProvider |
| D-YF4-8 | Decisión | Manejar fundamentals_result = None en query_handler |
| D-YF4-9 | Decisión | YFinanceProvider sin caché |
| CS-YF4-1 | Seguridad | Validación de ticker con _TICKER_RE antes de llamar yf.Ticker |
| CS-YF4-2 | Seguridad | try/except en cada acceso a DataFrame y en fetch |
| CS-YF4-3 | Seguridad | Logging seguro: solo type(exc).__name__ y ticker |
| CS-YF4-4 | Seguridad | Acceso defensivo a DataFrames: comprobar index, validar tipo/finitud |
| CS-YF4-5 | Seguridad | yf.Ticker solo desde yfinance_client.py |
| CS-YF4-6 | Seguridad | run_in_executor solo con ticker ya validado |
| CA-YF4-1..15 | Test | Criterios de aceptación para QA |
