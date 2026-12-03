# SDD — Mejora de presentación del bot Telegram (Iter-5)

**Estado:** CERRADA — security VERDE + QA VERDE + implementer VERDE + QA final VERDE + security final VERDE  
**Fecha:** 2026-12-03  
**Autor:** Architect (pipeline BMAD)  
**Revisión:** 1.0 — CERRADA  
**Tests:** 5135 passed, 0 failed, 4 skipped (preexistentes)

---

## Sección 0 — Resumen del problema y solución

### Problema

El bot presenta los resultados de forma funcional pero con cuatro deficiencias de legibilidad identificadas:

1. **Fórmulas sin valores reales**: Piotroski F-Score y Altman Z-Score en `/avanzado` muestran solo el puntaje final, sin los valores de cada componente que lo componen. El Valor Justo en texto libre muestra la fórmula como texto fijo pero sin los números del ticker concreto.
2. **Espaciado plano**: Las secciones no tienen separación visual clara. Las listas de items usan `- ` que en el Markdown legado de Telegram no tiene distinción tipográfica respecto al texto corrido.
3. **Gráficas ausentes**: No existe ningún mecanismo para enviar imágenes. El usuario no puede ver la evolución histórica de Revenue, EPS y FCF de un vistazo — solo recibe números en texto plano.
4. **Texto de Valor Justo no calculable**: El mensaje actual ("ningún modelo pudo calcularse. Igual te muestro el resto del análisis abajo.") no dice qué le falta a cada modelo ni qué mirar en su lugar.

### Solución

Cinco cambios ortogonales, todos de presentación. Ninguno toca `rules.py` ni `valuation.py`. Ninguno cambia el sistema de botones por capas (`ai_explain.py` / `ai_explain_content.py`) más que crecer sobre él.

| ID | Cambio | Archivo principal |
|---|---|---|
| D-IT5-1 | Fórmula con valores reales del Altman Z-Score en `/avanzado` | `advanced_command.py` |
| D-IT5-2 | Desglose de criterios con valores reales del Piotroski F-Score en `/avanzado` | `advanced_command.py` |
| D-IT5-3 | Fórmula de Valor Justo con valores sustituidos (texto libre) | `summary.py`, `query_handler.py` |
| D-IT5-4 | Gráfica de tendencia Revenue / EPS / FCF como imagen Telegram | `charts.py` (nuevo), `query_handler.py` |
| D-IT5-5 | Texto más claro cuando Valor Justo no calcula + qué mirar en su lugar | `summary.py` |

Los cambios de espaciado (objetivo 2) se implementan como parte de D-IT5-3 y D-IT5-5, que ya tocan las secciones más densas, en lugar de ser un barrido global que rompería tests de texto existentes.

---

## Sección 1 — Inventario de archivos afectados

| Archivo | Tipo de cambio |
|---|---|
| `src/investbot/advanced_command.py` | D-IT5-1: nueva función `_build_altman_formula_lines`; D-IT5-2: nueva función `_build_piotroski_criterios_lines`. Ambas llamadas dentro de la función `build_advanced_text` (~línea 325). Sin cambios a la firma pública del módulo. |
| `src/investbot/summary.py` | D-IT5-3: nueva función `build_valuation_formula_detail`; nuevos parámetros opcionales `eps_ttm` y `y_value` en `build_summary_parts` (línea 1331). D-IT5-5: reemplazar el bloque de texto genérico en `build_valuation_scenarios_section` (~línea 640-649). |
| `src/investbot/query_handler.py` | D-IT5-3: pasar `eps_ttm` y `y_value` a `build_summary_parts` (~línea 1035). D-IT5-4: extraer `chart_png` del sink y enviar con `reply_photo` (~línea 1642). D-IT5-4: agregar `chart_png` a `explain_context_sink.update()` (~línea 965). |
| `src/investbot/charts.py` | D-IT5-4: archivo nuevo. Función `generate_trend_chart`. Sin dependencias de otros módulos del bot. |
| `requirements.txt` | D-IT5-4: agregar `matplotlib>=3.9` |
| `tests/` | Tests nuevos para cada CA, ver Sección 4. No se modifica ningún test existente. |

---

## Sección 2 — Decisiones de diseño

### D-IT5-1: Fórmula con valores reales del Altman Z-Score

**Contexto.** `AltmanZResult` (advanced_scoring.py líneas 96-109) ya almacena los cinco componentes `a`, `b`, `c`, `d`, `e` que se usaron para calcular `z`. La fórmula es `Z = 1.2A + 1.4B + 3.3C + 0.6D + 1.0E`. Los coeficientes de `Z''` son distintos (`6.56A + 3.26B + 6.72C + 1.05D`, sin E).

**Cambio.** Nueva función `_build_altman_formula_lines(altman: AltmanZResult, variant: str = "z") -> list[str]` en `advanced_command.py`. Retorna una lista de strings, una por componente, para insertar debajo de la línea de resultado existente (~línea 328-335). Si `altman.disponible is False`, retorna lista vacía (mismo comportamiento de siempre).

Formato de cada línea componente:
```
  A (Capital de Trabajo / Activos): {a:.4f}  →  1.2 × {a:.4f} = {contribucion:.4f}
```
Seguido de una línea de suma:
```
  Z = {z:.4f}  (zona: {zona})
```

Los nombres de los componentes A–E son texto fijo en `_build_altman_formula_lines`, nunca interpolados de APIs. El ticker no se incluye en estas líneas (ya aparece en el encabezado del mensaje).

La función `build_advanced_text` (~línea 325 de `advanced_command.py`) inserta las líneas de `_build_altman_formula_lines` inmediatamente después de `linea_altman` (actual línea ~335). Para Z'' se llama con `variant="zpp"`.

**Restricción**: esta función no se pasa a Gemini ni a Ollama. El texto se agrega al mensaje del comando `/avanzado`, que usa texto plano sin `parse_mode` (SDD original `advanced_command.py` línea 7: "texto plano, SIN `parse_mode`"). Los caracteres `×`, `→` son Unicode válidos en texto plano.

### D-IT5-2: Desglose de criterios del Piotroski F-Score con valores

**Contexto.** `PiotroskiResult.criterios` (advanced_scoring.py línea 228) es `list[CriterioPiotroski]`. Cada `CriterioPiotroski` tiene:
- `nombre: str` — clave de criterio (p.ej. `"roa_positivo"`)
- `cumplido: Optional[bool]` — `True`/`False`/`None`
- `valores: Optional[dict[str, float]]` — los valores numéricos que determinaron `cumplido` (p.ej. `{"net_income_t": 12345678.0}` para `roa_positivo`)

Los valores están poblados cuando `cumplido is not None` (ver `_valores_si_evaluable` en advanced_scoring.py ~línea 404).

**Cambio.** Nueva función `_build_piotroski_criterios_lines(piotroski: PiotroskiResult) -> list[str]` en `advanced_command.py`. Retorna la lista de criterios formateada. Reemplaza las líneas ~342-349 de `advanced_command.py` (el bloque if/else actual).

Formato de cada criterio:
```
  [✓/✗/–] roa_positivo: net_income = $12.3M
  [✓/✗/–] cfo_positivo: cfo = $8.1M
  ...
```

Los nombres de criterio se traducen con un dict fijo `_CRITERIO_LABELS` en el mismo módulo (texto fijo, no interpolado de APIs):
```python
_CRITERIO_LABELS = {
    "roa_positivo": "ROA positivo (ganancia neta > 0)",
    "cfo_positivo": "CFO positivo (flujo operativo > 0)",
    "roa_creciente": "ROA creciente año a año",
    "cfo_mayor_utilidad": "CFO > utilidad contable",
    "apalancamiento_decreciente": "Apalancamiento decreciente",
    "liquidez_creciente": "Liquidez corriente creciente",
    "sin_dilucion": "Sin dilución de acciones",
    "margen_bruto_creciente": "Margen bruto creciente",
    "rotacion_activos_creciente": "Rotación de activos creciente",
}
```

Los valores numéricos de `criterio.valores` se formatean con `_fmt_num` para números grandes (usar B/M/K para escala) o con 4 decimales para ratios. Un helper `_fmt_criterio_valor(val: float) -> str` decide el formato según magnitud: `abs(val) >= 1_000_000` → millones/miles de millones; `abs(val) < 10` → 4 decimales (ratio).

**Restricción**: `criterio.nombre` es una clave interna del bot (enum cerrado en advanced_scoring.py), nunca viene de APIs. `criterio.valores` contiene solo floats calculados por el bot. No hay riesgo de inyección Markdown porque el mensaje no usa `parse_mode`.

### D-IT5-3: Fórmulas de Valor Justo con valores sustituidos (texto libre)

**Contexto.** `build_valuation_scenarios_section` (summary.py línea 531) ya muestra la fórmula de cada modelo como texto fijo (`_MODELO_FORMULAS`, líneas 408-416). Por ejemplo:
```
_(fórmula: EPS (TTM) × (8.5 + 2×g) × 4.4 / Y, con g = CAGR histórico de EPS)_
```
El ask es mostrar los valores concretos del ticker, p.ej.:
```
_(fórmula Graham: EPS TTM = $2.50, Y = 4.5%, resultado por escenario arriba)_
```

**Lo que no puede obtenerse sin tocar valuation.py.** Los valores intermedios computados internamente en `valuation.py` (el CAGR `g` por escenario, el `g_terminal` del DCF, el `WACC` exacto) no se exponen en el dict `scenarios`. Tocar `valuation.py` está fuera de scope.

**Lo que sí está disponible sin tocar valuation.py.** En `query_handler.py` los valores `eps_ttm` (línea 686-711) y `y_value` (línea 804) ya están calculados antes de llamar a `build_summary_parts` (~línea 1035). No se pasan hoy a `summary.py` pero se pasan al `explain_context_sink` (líneas 998-999).

**Cambio 1 — Nuevos parámetros opcionales en `build_summary_parts`.** Agregar `eps_ttm: Optional[float] = None` y `y_value: Optional[float] = None` a la firma de `build_summary_parts` (summary.py línea 1331, después de `market_provenance`). Ambos con default `None` para preservar compatibilidad con todos los tests existentes.

**Cambio 2 — Nueva función `build_valuation_formula_detail`.** Función pura en summary.py:

```python
def build_valuation_formula_detail(
    *,
    eps_ttm: Optional[float],
    y_value: Optional[float],
    peer_comparison: Optional[dict],
) -> Optional[str]:
```

Retorna una o dos líneas en Markdown legado (cursiva con `_`) con los valores clave conocidos:
- Siempre muestra `EPS (TTM) = $X.XX` si `eps_ttm` disponible.
- Muestra `Y (tasa libre de riesgo) = X.XX%` si `y_value` disponible.
- Muestra `PER peers (conservador) = X.X` si `peer_comparison` tiene el dato.
- Retorna `None` si ningún valor está disponible.

Esta función se llama dentro de `build_valuation_scenarios_section` o bien en `build_summary_parts` y se agrega como línea al final de `valuation_section`. No reemplaza las fórmulas de texto fijo existentes: se agrega debajo de ellas.

**Cambio 3 — Pasar los valores en `query_handler.py`.** En la llamada a `summary.build_summary_parts` (~línea 1035), agregar `eps_ttm=eps_ttm, y_value=y_value`. Ambas variables ya están en scope en ese punto.

**Cambio 4 — Espaciado en sección de Valor Justo.** En `build_valuation_scenarios_section` (summary.py línea 569), el encabezado `*Rango de Valor Justo estimado...:*` va seguido inmediatamente de las filas de modelos con `- `. Agregar una línea en blanco entre el encabezado y la primera fila de modelo, y entre la tabla de modelos y los avisos de exclusión. Esto se implementa ajustando el `\n`.join en la función.

**Restricción**: `eps_ttm` y `y_value` son floats calculados por el bot, nunca texto libre de FMP. El Markdown escapeado (`_escape_markdown_legacy`) no aplica a números formateados con `_fmt_money` / `f"{y_value*100:.2f}%"`.

### D-IT5-4: Gráfica de tendencia Revenue / EPS / FCF

#### Módulo `charts.py`

**Archivo nuevo:** `src/investbot/charts.py`

```python
def generate_trend_chart(
    ticker: str,
    labels: list[str],          # etiquetas de eje X: años o "TTTM" etc.
    revenue: list[float | None],
    eps: list[float | None],
    fcf: list[float | None],
) -> bytes:
    """Genera un PNG en memoria con 3 subplots (Revenue, EPS, FCF).
    Retorna los bytes del PNG. Nunca escribe a disco. Lanza ValueError
    si labels está vacío o si las tres series son todas None.
    """
```

Detalles de implementación requeridos:
- Backend explícito: `matplotlib.use("Agg")` antes de cualquier import de `matplotlib.pyplot`. Alternativa preferida: `import matplotlib; matplotlib.use("Agg")` al inicio del módulo, antes de `import matplotlib.pyplot as plt`.
- 3 subplots verticales (figsize=(7, 8)): Revenue en M/B USD, EPS en USD, FCF en M/B USD.
- Puntos `None` en las series se omiten del gráfico (no se plotean, no se unen con línea).
- Paleta fija: Revenue azul (#1f77b4), EPS verde (#2ca02c), FCF naranja (#ff7f0e). Colores hardcoded, no de APIs.
- Título del chart: `f"{ticker} — Tendencia histórica"`. El ticker ya es validado por `_TICKER_RE` antes de llegar acá.
- Eje X: las etiquetas de `labels`. Nunca texto libre de APIs (el llamador construye las etiquetas a partir de las fechas parseadas, ver abajo).
- `io.BytesIO` para retornar bytes. `plt.close("all")` antes de retornar (evita fuga de memoria de figuras abiertas).
- Si `matplotlib` no está instalado, el `ImportError` propaga sin catch (el bot arranca con la dependencia o no arranca).

**Construcción de las etiquetas `labels`.** El llamador (query_handler.py) construye las etiquetas a partir de los periodos de `income_statements`. Los campos `date` de los statements son strings como `"2023-09-30"`. El llamador extrae el año (`str(d[:4])`) y construye una lista `["2021","2022","2023"]` del mismo largo que las series. No se interpola texto libre de FMP en los labels.

**Generación de las series en `query_handler.py`.** `revenue_historial`, `eps_historial` y `fcf_historial` (ya calculados en `fetch_and_analyze_parts` líneas 697-734) se pasan al sink. Se agrega al `explain_context_sink.update()` (~línea 965):
```python
chart_revenue_series=revenue_historial,  # list[float | None]
chart_eps_series=eps_historial,
chart_fcf_series=fcf_historial,
chart_labels=[str(s.get("date") or "")[:4] for s in income_statements],
```
Las series ya son listas de floats calculados por el bot. `income_statements` ya es local en scope.

**Envío como foto en `_run_analysis`.** En `_run_analysis` (~línea 1642), después de `_deliver_all`, si `explain_context_sink` contiene las claves de chart y el feature flag de charts está habilitado:
```python
chart_bytes = _maybe_generate_chart(explain_context_sink, ticker)
if chart_bytes is not None:
    try:
        await update.message.reply_photo(
            photo=chart_bytes,
            caption=f"Tendencia histórica {ticker} (Revenue · EPS · FCF)",
        )
    except TelegramError as exc:
        logger.warning("No se pudo enviar el chart para %s: %s", ticker, exc)
```
`_maybe_generate_chart` es una función auxiliar en `query_handler.py` que llama a `charts.generate_trend_chart` y captura cualquier excepción (incluyendo `ValueError` para series vacías y excepciones de matplotlib), logueando a WARNING y retornando `None`. Nunca propaga hacia el usuario.

**Feature flag.** La generación de charts se controla con una variable de entorno `INVESTBOT_CHARTS_ENABLED=1` (ausente o `0` = deshabilitado). Se lee en `bot.py` al construir `Clients` y se pasa como campo booleano `charts_enabled` en el dataclass `Clients`. Si `charts_enabled is False`, `_maybe_generate_chart` retorna `None` sin llamar a matplotlib. Esto permite desplegar sin charts primero y activar con una variable de entorno.

**Seguridad.** Ver Sección 5.

#### Restricciones de la feature de charts

- El chart solo se envía para el flujo de texto libre (`handle_text`), no para `/avanzado`. El comando `/avanzado` no tiene `explain_context_sink` con las series históricas en el mismo formato.
- El chart se envía como mensaje separado, después del análisis de texto, con `reply_photo`. No reemplaza ni modifica el flujo de mensajes de texto existente.
- Si la serie tiene menos de 2 puntos no-None, `generate_trend_chart` lanza `ValueError` y `_maybe_generate_chart` lo captura sin enviar.

### D-IT5-5: Texto más claro cuando Valor Justo no calcula

**Contexto.** El bloque actual en `build_valuation_scenarios_section` (summary.py líneas 640-649) cuando `total_cons is None`:
```python
lines.append(
    "\nNo fue posible valorar la empresa con los datos disponibles "
    "(ningún modelo pudo calcularse). Igual te muestro el resto del "
    "análisis abajo."
)
return "\n".join(lines)
```

Este mensaje es genérico y no dice qué le falta a cada modelo ni qué mirar como alternativa.

**Cambio.** Reemplazar ese bloque por uno que:
1. Mantiene el mensaje inicial ("No fue posible valorar la empresa...") como primera línea.
2. Itera sobre `excluidos_base` (ya disponible en la función como la variable local `excluidos_base`) para listar cada modelo excluido con su motivo legible, usando la función existente `motivo_texto` (ya importada en este scope vía `summary.py`).
3. Agrega una línea de alternativa fija: `"Podés mirar los pilares de buena empresa, el Encaje de riesgo y los Ratios clave que aparecen más abajo."`.

Formato resultante (texto Markdown legado):
```
No fue posible valorar la empresa con los datos disponibles. Igual te muestro el resto del análisis abajo.

Por qué no se calculó ningún modelo:
- Múltiplos: no hay suficientes comparables con PER válido esta consulta (mínimo 2, hubo 0).
- Graham: la empresa tiene EPS (ganancia por acción) negativo o cero.
- DCF: no se pudo proyectar el flujo de caja con los datos disponibles.

Qué mirar en su lugar: los pilares de buena empresa, el encaje de riesgo y los ratios clave que aparecen más abajo.
```

La lista de motivos usa `motivo_texto` (ya existente en summary.py) y el dict `MOTIVO_LABELS`. Si `excluidos_base` está vacío o corrupto, se omite la lista de motivos (misma política "degradar con gracia sin ruido" del resto del módulo).

La línea de "Qué mirar en su lugar" es texto completamente fijo, sin interpolación de datos de terceros.

---

## Sección 3 — Restricciones que NO cambian

| Restricción | Dónde vive |
|---|---|
| `rules.py` y `valuation.py`: cero cambios | Se pasan datos ya calculados, no se recalcula nada |
| Sistema de botones por capas (`ai_explain.py`, `ai_explain_content.py`): solo puede crecer | D-IT5-4 agrega campos al sink pero no modifica las estructuras existentes |
| Guard de Markdown (`_escape_markdown_legacy`, `sanitize_third_party_name`) | Todos los strings nuevos son texto fijo del bot o floats formateados, nunca contenido de red |
| `parse_mode` de `/avanzado`: texto plano sin parse_mode | D-IT5-1 y D-IT5-2 respetan esto |
| Límite de 4096 caracteres por mensaje | D-IT5-3 y D-IT5-5 agregan pocas líneas; el `chunk_for_telegram` existente sigue funcionando |
| Tests existentes que ya pasan: no deben romperse | Los nuevos parámetros de `build_summary_parts` tienen `default=None`; el texto nuevo en D-IT5-5 reemplaza exactamente el bloque genérico, ver CA-IT5-10 |

---

## Sección 4 — Criterios de aceptación

### CA-IT5-1: Altman Z con componentes visibles

Dado un ticker con `altman.disponible=True` y valores `a=0.12, b=0.35, c=0.08, d=0.90, e=0.70, z=2.11`.

El mensaje de `/avanzado` contiene:
- La línea de resultado original: `Altman Z-Score: 2.11 (zona: gris)`.
- Debajo, 5 líneas de componentes (una por letra A–E) con el nombre, el valor y la contribución ponderada.
- Una línea de suma que reproduzca `Z = 2.11`.

Los valores formateados tienen exactamente 4 decimales.

### CA-IT5-2: Altman Z sin componentes cuando no disponible

Dado `altman.disponible=False`.

El mensaje de `/avanzado` contiene la línea de "no calculable" existente y NO contiene ninguna línea de componente A–E. El texto generado por `_build_altman_formula_lines` es lista vacía.

### CA-IT5-3: Piotroski con desglose de 9 criterios

Dado un resultado de Piotroski con 9 criterios, mix de `True`, `False` y `None`.

El mensaje de `/avanzado` contiene exactamente 9 líneas de criterio, una por nombre canónico (ver `_CRITERIO_LABELS`), cada una con `✓`/`✗`/`–` según `cumplido`. Las líneas con `cumplido is not None` muestran al menos un valor numérico formateado del dict `criterio.valores`.

### CA-IT5-4: Piotroski sin criterios duplicados

El texto generado por `_build_piotroski_criterios_lines` para un resultado con `criterios_totales=9` contiene exactamente 9 ítems, sin repetir ningún nombre de criterio.

### CA-IT5-5: `build_summary_parts` con eps_ttm y y_value — línea de detalle

Dado `eps_ttm=2.50`, `y_value=0.045`, la sección de Valor Justo retornada por `build_summary_parts` contiene una línea que incluye `$2.50` y `4.50%` (o equivalente con 2 decimales). La línea está en cursiva (empieza y termina con `_`).

### CA-IT5-6: `build_summary_parts` sin eps_ttm — sin regresión

Dado `eps_ttm=None, y_value=None` (defaults), `build_summary_parts` retorna exactamente la misma lista de strings que el test equivalente en HEAD (ningún test existente falla).

### CA-IT5-7: Valor Justo no calculable — motivos visibles

Dado `scenarios` con `valor_justo_total=None` en los 3 escenarios, con `modelos_excluidos_base` conteniendo entradas de Múltiplos, Graham y DCF con motivos conocidos:

`build_valuation_scenarios_section` retorna un string que contiene:
- El texto de inicio "No fue posible valorar la empresa".
- Una línea por cada modelo excluido, con el texto de motivo de `MOTIVO_LABELS`.
- La línea fija "Qué mirar en su lugar".

### CA-IT5-8: Valor Justo no calculable con excluidos_base vacío — sin crash

Dado `modelos_excluidos_base=[]` y los 3 totales en `None`.

`build_valuation_scenarios_section` no lanza excepción y no incluye lista de motivos (solo el mensaje inicial y la línea de "qué mirar"). No aparece `None` como texto en el output.

### CA-IT5-9: `generate_trend_chart` retorna bytes PNG válidos

Dado `labels=["2021","2022","2023"]`, series de 3 elementos con al menos un valor no-None por serie.

`generate_trend_chart` retorna bytes cuya cabecera comienza con `b'\x89PNG'` (firma PNG estándar). Los bytes son generados completamente en memoria (sin escritura a disco).

### CA-IT5-10: `generate_trend_chart` con todos None — ValueError

Dado series donde todos los valores son `None`.

`generate_trend_chart` lanza `ValueError`. El test verifica que `_maybe_generate_chart` captura ese `ValueError` y retorna `None` sin propagar.

### CA-IT5-11: Generación de chart no impacta al análisis de texto

Dado un fallo en `charts.generate_trend_chart` (p.ej. ValueError, RuntimeError).

La función `_maybe_generate_chart` retorna `None`. El análisis de texto completo llega al usuario normalmente. El error se logea a WARNING con el ticker sanitizado (mismo patrón que `sanitize_for_log` del módulo).

### CA-IT5-12: Feature flag de charts apagado

Dado `Clients.charts_enabled = False`.

`_maybe_generate_chart` retorna `None` sin llamar a `charts.generate_trend_chart`. No se envía ningún `reply_photo`. El módulo `charts` puede no estar importado o su import puede fallar sin afectar el arranque del bot.

### CA-IT5-13: Chart solo en texto libre, no en `/avanzado`

El handler de `/avanzado` (`build_advanced_command_handler` en `advanced_command.py`) no llama a `charts.generate_trend_chart` ni a `reply_photo`. La prueba verifica que `_run_analysis` para texto libre puede enviar foto y `/avanzado` no tiene esa ruta.

### CA-IT5-14: Ticker en caption del chart — solo ticker validado

El caption enviado con `reply_photo` para ticker `AAPL` es exactamente `"Tendencia histórica AAPL (Revenue · EPS · FCF)"`. Para un ticker con caracteres especiales que hayan pasado `_TICKER_RE`, los caracteres se incluyen literalmente (no escapados, porque la caption de Telegram no usa Markdown).

### CA-IT5-15: `_build_altman_formula_lines` para Z'' (variant="zpp") — 4 componentes, sin E

Dado un `AltmanZResult` producido por `calculate_altman_z_prime_prime` con `disponible=True` y `a=0.30, b=0.20, c=0.15, d=0.80, e=None`.

`_build_altman_formula_lines(altman, variant="zpp")` retorna exactamente 4 líneas de componente (A–D) y 1 línea de suma — nunca 5 líneas ni una línea con E=None o E="no disponible". Los coeficientes usados en las contribuciones son los de Z'' (6.56, 3.26, 6.72, 1.05), no los de Z (1.2, 1.4, 3.3, 0.6, 1.0). La línea de suma usa el valor `z''` del result, no recalcula.

Este caso de borde es crítico porque `AltmanZResult.e` es explícitamente `None` para Z'' y el implementer podría iterar los 5 campos sin verificar la variante.

### CA-IT5-16: `build_valuation_formula_detail` con solo `eps_ttm` disponible (`y_value=None`)

Dado `eps_ttm=1.80, y_value=None, peer_comparison=None`.

`build_valuation_formula_detail` retorna un string no-None que contiene `$1.80` y NO contiene ningún carácter `%`. La función no retorna `None` por falta de `y_value`: al menos un valor disponible es suficiente para retornar la línea de detalle.

Variante simétrica obligatoria: dado `eps_ttm=None, y_value=0.045, peer_comparison=None`, retorna un string que contiene `4.50%` y no contiene `$`.

### CA-IT5-17: Variable de entorno `INVESTBOT_CHARTS_ENABLED` ausente → `charts_enabled=False`

Dado que `INVESTBOT_CHARTS_ENABLED` NO está seteada en el entorno (verificado con `monkeypatch.delenv("INVESTBOT_CHARTS_ENABLED", raising=False)`), la construcción de `Clients` en `bot.py` produce un objeto con `charts_enabled=False`.

Variante habilitada: dado `INVESTBOT_CHARTS_ENABLED=1`, `charts_enabled=True`.

Este CA es distinto de CA-IT5-12 (que testea el comportamiento de `_maybe_generate_chart` dado un `Clients` ya construido): este testea la lectura correcta de la variable de entorno en `bot.py`. Sin este CA el implementer podría olvidar el default correcto (ausente = deshabilitado).

### CA-IT5-18: Backend Agg declarado antes de pyplot — verificable como unit test sin display

`charts.py` declara `matplotlib.use("Agg")` como primera instrucción de matplotlib, antes de cualquier `import matplotlib.pyplot`. El test verifica esto importando el módulo `charts` con `DISPLAY=""` (sin display X11) y confirmando que `generate_trend_chart` con datos válidos no lanza `RuntimeError`. Alternativa aceptable: inspeccionar el código fuente del módulo con `inspect.getsource(charts)` y confirmar que `matplotlib.use("Agg")` aparece antes de cualquier línea `import matplotlib.pyplot`.

Este CA hace testeable S-IT5-3: sin un test explícito, el implementer podría poner `use("Agg")` después del import de pyplot, lo que no surte efecto.

### CA-IT5-19: `_build_piotroski_criterios_lines` con `criterio.valores=None` y `cumplido=True` — sin crash ni "None" como texto

Dado un `PiotroskiResult` con al menos un `CriterioPiotroski` que tiene `cumplido=True` pero `valores=None` (caso defensivo: no debería ocurrir en producción con `_valores_si_evaluable`, pero el implementer no debe asumir que siempre está poblado).

`_build_piotroski_criterios_lines` no lanza excepción, la línea del criterio afectado muestra `✓` y el nombre traducido del `_CRITERIO_LABELS`, y no contiene las cadenas literales `"None"` ni `"{}"` como texto visible. La función degrada con gracia omitiendo el bloque de valores cuando `valores` es `None` o está vacío.


---

## Sección 5 — Seguridad (gráficas de tendencia)

### S-IT5-1: Sin escritura a disco

`generate_trend_chart` usa exclusivamente `io.BytesIO`. Ningún `tempfile`, ningún `open(...)`, ningún `NamedTemporaryFile`. El test CA-IT5-9 verifica que el retorno es `bytes` y no una ruta de archivo.

### S-IT5-2: Datos en el chart son solo floats calculados por el bot

Los únicos valores que llegan a matplotlib son `float | None` de las series `revenue_historial`, `eps_historial`, `fcf_historial` — todos calculados por el bot a partir de los estados financieros ya validados. No se plotean strings de APIs, no se plotean company names, no se plotean valores de `profile` ni de `quote` directamente. El ticker en el título del chart (`f"{ticker} — Tendencia histórica"`) usa el ticker ya validado por `_TICKER_RE` (máximo 10 caracteres alfanuméricos).

### S-IT5-3: Backend no-interactivo declarado explícitamente

`charts.py` declara `matplotlib.use("Agg")` antes de cualquier `import matplotlib.pyplot`. Esto evita que matplotlib intente conectarse a un display (X11/Wayland) en el servidor, lo que causaría `RuntimeError` en entornos Docker sin display. QA verifica este import en el test de CA-IT5-9.

### S-IT5-4: `plt.close("all")` en bloque finally

La generación del chart llama `plt.close("all")` en un bloque `finally` para liberar la figura aunque `savefig` falle. Evita fuga de descriptores de figura en matplotlib.

### S-IT5-5: Labels del eje X construidas por el bot, no por APIs

Las etiquetas del eje X son construidas en `query_handler.py` como `str(s.get("date") or "")[:4]` — extrayendo solo los 4 primeros caracteres del campo `date` (el año). Si `date` está ausente, None o no es string, colapsa a `""`. Esto evita que un valor malformado de FMP (p.ej. un string de 1000 caracteres) llegue a matplotlib.

---

## Sección 6 — Dependencia nueva: matplotlib

**Versión mínima:** `matplotlib>=3.9` (compatible con Python 3.11+, misma versión de runtime que usa el bot en producción según Dockerfile).

**Impacto en imagen Docker.** matplotlib con backend Agg no requiere dependencias de sistema adicionales (`libgl`, `libx11`, etc.) cuando se instala desde wheel en un entorno Python moderno. Verificar con `pip install matplotlib --no-deps` que no jale Tk/Qt. Si la imagen base ya tiene `Pillow` (requerido por algunos backends), confirmar que no hay conflicto de versiones.

**Alternativa sin matplotlib.** Si la imagen Docker impone restricciones de tamaño que hacen `matplotlib` prohibitivo, se puede usar `Pillow` con dibujado manual. Esta alternativa requiere más código pero elimina la dependencia de matplotlib. Esta spec elige matplotlib por legibilidad y mantenibilidad; si QA o security objetan el tamaño, la alternativa con Pillow es viable sin cambiar ningún CA.

---

## Sección 7 — Resumen de archivos nuevos y funciones nuevas

| Función / Archivo | Firma resumida | Módulo |
|---|---|---|
| `_build_altman_formula_lines` | `(altman: AltmanZResult, variant: str = "z") -> list[str]` | `advanced_command.py` |
| `_build_piotroski_criterios_lines` | `(piotroski: PiotroskiResult) -> list[str]` | `advanced_command.py` |
| `_CRITERIO_LABELS` | dict constante, 9 entradas | `advanced_command.py` |
| `build_valuation_formula_detail` | `(*, eps_ttm, y_value, peer_comparison) -> Optional[str]` | `summary.py` |
| `charts.py` | archivo nuevo | `src/investbot/charts.py` |
| `generate_trend_chart` | `(ticker, labels, revenue, eps, fcf) -> bytes` | `charts.py` |
| `_maybe_generate_chart` | `(sink: dict, ticker: str) -> Optional[bytes]` | `query_handler.py` (privada) |

---

## Sección 8 — Notas para implementer

1. **Orden de implementación sugerido** (menor riesgo a mayor):
   - D-IT5-5 (texto cuando no calcula) — solo summary.py, cero dependencias nuevas, tests fáciles.
   - D-IT5-1 y D-IT5-2 (Altman + Piotroski) — solo advanced_command.py, texto plano.
   - D-IT5-3 (Valor Justo con valores) — summary.py + query_handler.py, nuevos params opcionales.
   - D-IT5-4 (charts) — charts.py nuevo + query_handler.py, dependencia nueva, feature flag.

2. **D-IT5-4 puede ir en un PR separado** del resto si matplotlib en Docker genera problemas de tamaño de imagen. Los otros 4 cambios son independientes entre sí y entre ellos.

3. **El guard de Markdown legado no aplica a `/avanzado`** (texto plano). D-IT5-1 y D-IT5-2 no usan `_escape_markdown_legacy`. D-IT5-3 sí (vive en summary.py con `parse_mode="Markdown"`). Los valores formateados con `_fmt_money` y `f"{float:.Nf}%"` no contienen los 4 caracteres especiales (`_`, `*`, `` ` ``, `[`) bajo ninguna entrada financiera numérica, como medida defensiva obligatoria `build_valuation_formula_detail` debe pasar sus strings por `_escape_markdown_legacy`.

4. **Tests de no-regresión obligatorios**: CA-IT5-6 (build_summary_parts sin eps_ttm) y CA-IT5-10 (`generate_trend_chart` con todos None) son los más importantes para detectar regresiones. Implementer debe ejecutar la suite completa antes del PR.
