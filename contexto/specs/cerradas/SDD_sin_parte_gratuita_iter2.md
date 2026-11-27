# Spec: Respuesta honesta cuando un símbolo no se puede analizar a fondo ("ficha básica de respaldo") y cierre del backlog de Iter-1 [Iter-2]

**Rol:** `architect` (spec base). **Destino:** `contexto/specs/abiertas/SDD_sin_parte_gratuita_iter2.md`
**Pipeline:** BMAD + SDD + Ralph Loop. **Siguiente:** `security` (sección 6), `qa` (secciones 7 a 9), luego `implementer` por fases (sección 10). No hay `frontend`: son mensajes de texto, sin botones nuevos.
**Relación:** continúa `SDD_resolver_ticker_gratuito.md` (Iter-1, secciones 0 a 21, implementada y validada, sin commitear). Cierra BL-8, BL-12, BL-13, BL-14 y BL-15 de su backlog y atiende el pedido textual de la usuaria: "continua, mejoralo... porque es que me sale un monton que no tiene parte gratuita".
**Precedencia:** sección 14 > esta spec > secciones 18, 17, 16, 0-15 de Iter-1 SOLO donde se contradigan, y únicamente en: CA-RT-15 (D-SB-1), `kind_of`/`_remember` (D-SB-2), `logger.exception` de la ficha (D-SB-3), fuente `form` del log del resolver (D-SB-5). Lo demás de Iter-1 sigue vigente.
**Línea base:** HEAD `0840940` + árbol de trabajo de Iter-1 sin commitear (reportado: 4738 passed, 4 skipped; no corrido por esta spec, solo lectura). Recomendación operativa: que la usuaria autorice el commit de Iter-1 ANTES de empezar S1, para que `git diff` de Iter-2 sea limpio. El implementer NO commitea.
**Invariantes (no se tocan):** nunca inventar datos; `None` != 0 (N/D, nunca `$0.00`); guards de Gemini intactos; payloads a Gemini = lista cerrada; sin dependencias nuevas; `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile` y `docker-compose*` sin diff; sin commit, push ni deploy sin autorización explícita; sub-agentes nunca commitean; ninguna key, email ni User-Agent en chat ni en logs.

---

## 0. Resumen ejecutivo

- **Diagnóstico (auditoría del código real):** los mensajes "plan gratuito / no disponible / sin información" salen de 5 causas: (1) FMP `/search-symbol` 402/429 en la resolución (R-1, R-2); (2) `get_quote`/`get_profile` de FMP sin `market_data` (A-1); (3) cash-flow o balance anual de FMP sin `try` en `fmp_provider.py:69,87` (A-5); (4) aborto "No pude obtener suficientes datos" aun cuando hay precio y perfil gratis de Finnhub (A-2, A-3, A-4); (5) mensajes engañosos de `/avanzado` (V-1, V-2). Causa de fondo: sin estados (EDGAR rechaza y FMP no cubre) se tira todo el resultado en vez de mostrar lo que sí hay gratis.
- **Qué entrega Iter-2:** una **ficha básica de respaldo** para cualquier símbolo que no se pueda analizar a fondo: precio, rango de 52 semanas, beta, capitalización (si es USD y coherente), sector o industria y país, y (apagado hasta captura) ratios de Finnhub, con un aviso fijo y honesto de qué falta y por qué. Nunca dice "plan gratuito de FMP", no usa Gemini y no inventa nada.
- **Además:** (a) un ticker escrito exacto que ninguna fuente de búsqueda puede confirmar ya no termina en el texto 402: se intenta la ficha con ese ticker; (b) el fondo reconocido por la SEC recibe su ficha aunque no haya `market_data`; (c) BRK-B y similares reintentan con punto en Finnhub si el guion no da dato; (d) los 402/429 de FMP dejan de mostrarse crudos; (e) BL-8, BL-12 a BL-15.
- **Mini-valoración relativa con Finnhub `/stock/metric`: NO se recomienda como veredicto.** Sin pares ni estados no hay base para decir "cara/barata". Los ratios se muestran como dato informativo, detrás de una constante apagada hasta que una captura real confirme nombres y escala (sección 4).

## 1. Mapa de caminos hacia "plan gratuito / no disponible / sin información"

Sitios donde `str(FMPError)` llega crudo al usuario: `query_handler.py:1083` (resolver), `:1265` (`_run_analysis`), `:387-388` (sin `market_data`), `advanced_command.py:575`. Textos con "plan gratuito": `fmp_client.py:86` (429) y `:114` (402 símbolo premium).

### 1.1 Por tipo de activo

| # | Tipo | Camino y mensaje | Cobertura gratuita hoy | Falta |
|---|---|---|---|---|
| T1 | Empresa US con CIK y EDGAR sirve | Aborta con "No pude obtener suficientes datos" (`query_handler.py:423`) si el precio es N/D (Finnhub `t` > 5 días o `c=0`, breaker o cupo, y FMP falla) o si el perfil es N/D, aun con estados completos de la SEC | Finnhub quote/profile2 + respaldo FMP | Segunda fuente de precio; ficha desde la SEC sin precio (BL-S2-1) |
| T2 | Empresa US con CIK que EDGAR rechaza (`datos_insuficientes`: IPO < 4 trimestres, bancos/aseguradoras/REIT sin `totalCurrentAssets` o `costOfRevenue` [probable, NO VERIFICADO], capex ausente; `desactualizado` > 180 d) | Sigue FMP; con 402 o vacío ve A-4 o A-5 | Ficha de mercado (Finnhub + SIC de la SEC) | EDGAR solo-anual (BL-S2-2) |
| T3 | ADR/extranjera con CIK (TSM, ASML, SAP, NVO) | `_FORMS_OK` solo 10-K/10-Q (`edgar_xbrl.py:50`); 20-F/IFRS da `datos_insuficientes`/`no_us_gaap`/`sin_usd`; FMP free no cubre símbolos puntuales (MELI/DRAM 402, `fmp_client.py:47`; TSM/ASML/SAP NO VERIFICADO) | Precio, 52 sem., beta, cap (si USD coherente) de Finnhub | Parser IFRS/20-F (BL-S2-4) |
| T4 | Extranjera sin CIK (NESN.SW, 7203.T, NSRGY OTC) | SEC miss; Finnhub `/search` solo `exchange=US`; FMP 402 (R-1) o vacío (R-4, honesto) | Nada gratis fuera de EEUU | BL-4 / BL-S2-8 |
| T5 | ETF/fondo US conocido por SEC mf | Con `market_data` ficha OK; sin `market_data` `_is_fund` da False (`query_handler.py:212`, `:1102`) y ve texto 402 (H-1) | SEC mf + Finnhub/FMP | `_is_fund` sin `market_data` (D-SB-1) |
| T6 | Cripto-ETP / ETF extranjero `unknown` | Entra al análisis de empresa: EDGAR `sin_cik` o `datos_insuficientes`, FMP 402, A-4/A-5 | Ficha de mercado | Ficha de respaldo (núcleo de Iter-2) |
| T7 | Small/micro caps | Mezcla de T2, T1 (cotización vieja) y FMP sin cobertura | Ficha parcial | Igual que T2 |
| T8 | Empresas con pérdidas (CLPT) | NO es "sin información": análisis completo con N/D y motivos (`MOTIVO_LABELS`) | Ya cubierto | A-8 |
| T9 | Clase (BRK-B) | Finnhub probablemente usa `BRK.B` (NO VERIFICADO); con guion da N/D y cae a FMP | FMP respaldo | Reintento con punto (D-SB-6) |
| T10 | OTC | Puede tener CIK; quote/profile OTC en Finnhub gratis NO VERIFICADO; FMP free probable 402 | Ficha si Finnhub responde | Fuente OTC (BL-S2-8) |

### 1.2 Por sitio del código

| Id | Origen | Texto | Tipos |
|---|---|---|---|
| R-1 | `symbol_resolver.py:352` → `query_handler.py:1083` (FMP `/search-symbol` 402) | "Este ticker no está disponible en el plan gratuito de FMP..." | T4, T6, fuera del mapa SEC con Finnhub apagado |
| R-2 | idem 429 | "se acabó el cupo diario de FMP..." | cualquiera que llegue al paso FMP |
| R-3 | NAME, Finnhub caído y FMP vacío | `NO_MATCHES_BROAD_DOWN_MSG` | búsquedas por nombre |
| R-4 | Finnhub vacío válido y FMP vacío | `NO_MATCHES_US_MSG` (honesto) | T4 |
| A-1 | sin `market_data`: `query_handler.py:387-388` lanza → `:1265` `str(exc)` | texto 402/429 | sin key de Finnhub |
| A-2 | quote N/D → `:423` | "No pude obtener suficientes datos de X..." | T1, T7, T9, T10 |
| A-3 | perfil N/D → `:423` | idem | T1, T3 |
| A-4 | estados vacíos EDGAR y FMP → `:423` | idem | T2, T3, T6, T7 |
| A-5 | `fmp_provider.py:69` (cash anual) y `:87` (balance anual) sin `try` → `fundamentals.py:213-214` relanza → `:1265` | texto 402/429 | T2, T3, T6, T7 |
| A-6 | FMP 429 en la cadena | texto de cupo | EDGAR no cubierto |
| A-7 | fondo `unknown` o sin `market_data` | A-1 a A-5 | T5, T6 |
| A-8 | análisis con N/D parciales | avisos fijos de `summary.py` | todos |
| F-1 | `FUND_NO_DATA_MSG` | honesto | T5 |
| V-1 | `/avanzado` `advanced_command.py:526` perfil vacío | `NOT_FOUND_MSG` (falso para símbolo válido sin perfil gratis) | T3, T4, T10 |
| V-2 | `/avanzado` `:530` y `:559` | `NOT_APPLICABLE_MSG` (engañoso para small cap/ADR) | T2, T3, T6, T7 |
| V-3 | `/avanzado` `:575` | texto 402/429 | cadena EDGAR → FMP |

## 2. Decisiones de diseño (D-SB-*, el implementer no las reabre)

- **D-SB-0** La usuaria pidió que todo sea gratis y FMP solo como último respaldo. Se habilita la ficha de respaldo con Finnhub (quote/profile2/metric, sin llamadas nuevas en el camino de fallo) y la SEC (SIC).
- **D-SB-1 (BL-12).** CA-RT-15 se reformula: la rama de fondo aplica en los 3 puntos de entrada AUNQUE `clients.market_data` sea `None`. Sin `market_data` la ficha usa un `MarketDataService(finnhub_http=None, finnhub_api_key=None)` efímero con los respaldos FMP de siempre. Con 402 de FMP: `FUND_NO_DATA_MSG` (CA-RT-13 prevalece). `_is_fund` sigue devolviendo `False` si `clients.resolver is None`.
- **D-SB-2 (BL-14).** `SymbolResolver._remember` no sobrescribe un `kind` vigente de origen SEC con uno de otro origen. La SEC sí pisa a Finnhub; mismo origen refresca el TTL. La entrada de `_kinds` pasa a `(expira, kind, nombre, origen)`.
- **D-SB-3 (BL-15).** `_run_fund_card` y la nueva `_run_basic_card` registran con `logger.error("... %s", sanitize_for_log(ticker))` sin `exc_info` ni `logger.exception`.
- **D-SB-4 (BL-8, parte 1).** `fmp_client` gana dos subclases de `FMPError`: `FMPSymbolPremiumError` (402 símbolo premium) y `FMPQuotaError` (429). Su `str(exc)` es IDÉNTICO al de HEAD. 401/403, timeouts, 402 genérico y red siguen siendo `FMPError` base. Ningún sitio que muestre `str(exc)` lo hace con estas dos subclases: se interceptan antes (D-SB-5, D-SB-7, D-SB-9).
- **D-SB-4b (BL-8, parte 2).** `FmpProvider` captura `FMPSymbolPremiumError` (solo esa) en el cash-flow anual y el balance anual (`fmp_provider.py:69,87`) y deja `[]`, como ya hace el income anual. 429/401/timeouts siguen propagando. `FundamentalsService.get` sigue relanzando la MISMA `last_exc`, pero antes le asigna `fallback_codes` (tupla del enum cerrado) por `setattr` best-effort.
- **D-SB-5 (BL-8, parte 3: búsqueda).** En el paso FMP del resolver, `FMPSymbolPremiumError` y `FMPQuotaError` ya no producen `status="error"`:
  - Forma TICKER, sin hit SEC, Finnhub NO concluyente (apagado, sin key, caído o sin resultado válido; NO si respondió vacío válido) → `Resolution("resolved", Candidate(symbol, None, "unknown", "form"), notes=(NOTE_FMP_LIMITADO,))`. `handle_text` salta escenario/ventana y va directo a `_run_basic_card` con motivo `sin_busqueda`.
  - Forma NAME → `status="none"` con `NOTE_FMP_LIMITADO` y `NO_MATCHES_SEARCH_LIMITED_MSG` (sin `parse_mode`).
  - Finnhub vacío válido y FMP con error: se mantiene `NO_MATCHES_US_MSG`.
  - Los demás `FMPError` conservan `status="error"` + `str(exc)` (HEAD).
  - `source="form"` se agrega al conjunto cerrado del log del resolver.
- **D-SB-6 (T9).** `finnhub_client.get_quote`: si el símbolo cumple `^[A-Z]{1,5}-[A-Z]$` y la respuesta es `CODE_NO_DATA` (no stale, no rechazado, no cupo), reintenta UNA vez con punto (`BRK.B`); si acierta, `MarketDataService.fetch` usa la forma con punto para `profile2` y `metric` de esa consulta. 1 petición extra solo en el miss. Auto-verificante: no necesita la captura H-RT-1 (reemplaza a R6/BL-6).
- **D-SB-7** La ficha básica NO sustituye al análisis completo: solo aparece cuando éste no puede entregarse (T1 a T4, 5.1).
- **D-SB-8 (`basic_card.py` puro).** Mismos principios que `fund_card.py` (sin red, `None` != 0, rango 52 sem. solo con ambos extremos y `low <= high`, beta negativa válida, nombre por `summary.sanitize_third_party_name`, ticker por `summary._ticker_visible`). Diferencias: (i) NO se asume USD: la moneda sale de `profile2.currency` (`[A-Z]{3}`); sin dato, "moneda no informada"; (ii) título `*{Nombre} ({TICKER})* · ficha básica`; (iii) aviso según motivo del enum cerrado; (iv) incluye sector/industria y país. En el camino de fallo NO hay peticiones nuevas: se reutiliza el snapshot (D-SB-10).
- **D-SB-9 (`/avanzado`).** Solo se interceptan las dos subclases de D-SB-4 con `ADV_NO_FMP_COVERAGE_MSG`. `NOT_FOUND_MSG` y `NOT_APPLICABLE_MSG` NO cambian (dos tests de HEAD fijan `NOT_APPLICABLE_MSG` en la red de seguridad: `test_advanced_command.py:277`, `test_fdg_f1b4_consumidores.py:400`). Su corrección es BL-S2-3 (decisión cerrada, sección 14).
- **D-SB-10 (enganche sin romper HEAD).** `fetch_and_analyze_parts` NO cambia su retorno (varios tests de HEAD fijan `parts == ["No pude obtener suficientes datos de MELI..."]`). Gana `market_sink: Optional[dict] = None` keyword-only; con `None` el comportamiento es idéntico. Con dict lo puebla con `quote`, `profile` (dicts compuestos), `snapshot` (o `None`), `fallback_codes` y `aborted` (True en el aborto de `query_handler.py:423`). El `explain_context_sink` NO se toca.
- **D-SB-11 (ratios apagados).** `basic_card.BASIC_RATIOS_ENABLED = False` (constante de código, no variable de entorno) y `finnhub_client.RATIO_KEYS` (candidatas, sin garantía). Con `False` el código lee las claves si vienen (fixtures) pero la ficha NO las muestra. Activarlas exige spec patch con la captura H-SB-1. Nunca veredicto "cara/barata".
- **D-SB-12** Cero Gemini, cero `ExplanationContext`, cero teclado `xp:`, cero `ai_rewrite` en todo camino nuevo. Exactamente 1 token del limitador por mensaje.

## 3. Alcance y NO-alcance

**Dentro:** BL-8 (3 partes), BL-12, BL-13, BL-14, BL-15; subclases de `FMPError`; `fallback_codes`; `market_sink`; `basic_card.py`; disparadores T1 a T4; resolución por forma; extras opcionales de `get_profile2`/`get_metric` (`extras=False`); reintento BRK-B; textos fijos de 5.2; `/avanzado` con la interceptación de D-SB-9; README (sin variable nueva en `.env.example`).
**Fuera (BL-S2-*):** ver sección 11.
**No cambia:** análisis completo, escenarios y ventana, `summary.py`, `ai_explain*.py`, `peers.py`, `rules.py`, `valuation.py`, `edgar_xbrl.py`, `sec_edgar_client.py`, `treasury_client.py`.

## 4. Estado actual (archivo:línea)

- `fmp_client.py:86,114` (textos 429 y 402 con "plan gratuito"), `:59-62` `_is_symbol_premium_402`.
- `symbol_resolver.py:352-353` (`FMPError` → `Resolution("error", message=str(exc))`), `:282-291` `_remember`, `:249-269` `kind_of`.
- `query_handler.py:208-214` `_is_fund`, `:217-240` `_run_fund_card` (`logger.exception` l.234), `:387-388`, `:423`, `:1083`, `:1102`, `:1265`.
- `fmp_provider.py:44` income anual ya con `try`; `:69` y `:87` SIN `try`.
- `fundamentals.py:213-214` (`raise last_exc`).
- `finnhub_client.py:510-533` `get_quote`, `:536-581` `get_profile2` (no devuelve `finnhubIndustry` ni `country`), `:584-613` `get_metric` (solo `beta`, `yearHigh`, `yearLow`).
- `market_data.py:372+` `MarketDataService.fetch(blocks=...)`.
- `advanced_command.py:495,530,559` (`NOT_APPLICABLE_MSG`), `:526` (`NOT_FOUND_MSG`), `:575` (`str(exc)`).
- `bot.py:87-99` `configure_logging`. `fund_card.py` reutilizable (`_num`, `_positive`, `_data`, `_source`, `_title`).

### 4.1 Evaluación de Finnhub `/stock/metric` y verificación de campos

Fuente: swagger oficial `https://finnhub.io/static/swagger.json` (leído 2026-11-22). "Capturado" = respuesta real de la API: el repo NO tiene ninguna.

| Campo | Endpoint | En el swagger (sample) | En el repo | Estado |
|---|---|---|---|---|
| `c`, `t` | quote | sí (`c,h,l,o,pc,t`) | usado | documentado, no capturado; "símbolo desconocido devuelve ceros" NO VERIFICADO |
| `name`, `currency`, `marketCapitalization` (millones), `shareOutstanding` (millones) | profile2 | sí | usado | documentado, no capturado |
| `country`, `exchange`, `finnhubIndustry` (taxonomía propia, no GICS), `ipo`, `weburl`, `ticker` | profile2 | sí | NO usado | documentado, no capturado |
| `beta`, `52WeekHigh`, `52WeekLow` | metric | sí | usado | documentado, no capturado |
| `52WeekLowDate`, `10DayAverageTradingVolume`, `52WeekPriceReturnDaily` | metric | sí | NO usado | documentado, no capturado |
| `series.annual.currentRatio`, `.netMargin` (fracción), `.salesPerShare` | metric | sí (por año fiscal, no TTM) | NO usado | documentado, no capturado |
| `peTTM`, `psTTM`, `epsTTM`, `revenuePerShareTTM`, `netProfitMarginTTM`, `roeTTM`, `dividendYieldIndicatedAnnual`, `marketCapitalization` (en `metric`) | metric | NO aparecen (el mapa es objeto libre) | NO usado | **NO VERIFICADO** (nombres de memoria; existencia, semántica y escala sin confirmar) |

Veredicto: para la ficha, precio, 52 sem., beta, capitalización, país e industria (documentados) alcanzan hoy con N/D si falta alguno. Para "mini-valoración relativa" los ratios candidatos permitirían mostrar PER, P/S, margen, ROE y dividendo sueltos, pero ningún nombre está verificado, la escala (% vs fracción) es desconocida, no hay con qué comparar, y un PER ausente en pérdidas no debe leerse como 0. Por eso D-SB-11. Los campos no listados NUNCA se pasan a la ficha: `get_metric(extras=True)` copia solo claves de `RATIO_KEYS` con valores numéricos finitos (no `bool`).

## 5. Diseño

### 5.1 Disparadores de la ficha básica

```mermaid
flowchart TD
  A[_run_analysis] --> F{_is_fund?}
  F -->|si| FC[_run_fund_card, sin cambio]
  F -->|no| P[fetch_and_analyze_parts con market_sink]
  P -->|FMPSymbolPremiumError| T1[T1: ficha motivo sin_estados]
  P -->|FMPQuotaError| T3[T3: ficha motivo temporal]
  P -->|otro FMPError o TreasuryError| L[str exc, como HEAD]
  P -->|retorna partes y sink aborted| T2[T2: ficha si hay datos; si no mensaje legacy]
  P -->|retorna partes sin aborto| OK[exito, sin cambio]
  R[handle_text: Resolution source=form] --> T4[T4: ficha directa, sin esc/vent]
```

- **T1** `FMPSymbolPremiumError` desde `fetch_and_analyze_parts` (sin `market_data`: `get_quote`/`get_profile`; o la cadena de estados): con datos, ficha `sin_estados`; sin datos, `BASIC_NO_DATA_MSG`. Nunca `str(exc)`.
- **T2** aborto (`market_sink["aborted"]`): con datos de mercado, ficha (`sin_estados`, o `temporal` si `fallback_codes` contiene un código de `fundamentals.TRANSIENT_CODES`); sin datos, el mensaje legacy "No pude obtener suficientes datos..." tal cual (no hace falsa promesa y conserva los tests de HEAD). La ficha reemplaza el pase por `ai_rewrite`.
- **T3** `FMPQuotaError`: con datos en el sink, ficha `temporal`; sin datos, `QUOTA_MSG`.
- **T4** `Resolution.source == "form"`: `handle_text` llama `_run_basic_card(reply, clients, ticker, "sin_busqueda")` sin preguntar escenario ni ventana. No hay snapshot previo: se piden `quote`, `profile`, `metrics` (3 llamadas a Finnhub, sin FRED) con los respaldos FMP de siempre y el servicio efímero de D-SB-1 si no hay `market_data`.
- **Sin disparo:** 401/403, timeouts, 402 genérico y `TreasuryError` conservan el `str(exc)` de HEAD.
- Si `market_sink` no tiene `quote` ni `profile`, se usa `BASIC_NO_DATA_MSG`.

### 5.2 Textos fijos (ninguno incluye contenido de red salvo ticker validado y nombre/industria/país saneados; los "no datos" van SIN `parse_mode`)

| Constante | Texto exacto |
|---|---|
| `BASIC_NOTICE_SIN_ESTADOS` | "No pude hacer el análisis completo de {ticker}: con fuentes gratuitas no encontré sus estados financieros (la SEC no los publica en un formato que pueda leer o no los tiene, y el respaldo gratuito no cubre este símbolo). Por eso no calculo Valor Justo, ratios propios ni pilares. Arriba solo van datos de mercado." |
| `BASIC_NOTICE_TEMPORAL` | "No pude completar el análisis de {ticker} ahora mismo porque una fuente de estados financieros no respondió o llegó a su límite de uso. Arriba van los datos de mercado que sí obtuve; probá de nuevo más tarde para el análisis completo." |
| `BASIC_NOTICE_SIN_BUSQUEDA` | "No pude confirmar {ticker} con una búsqueda por nombre (las fuentes de búsqueda no respondieron o no lo cubren), así que te muestro lo que hay con el ticker tal cual lo escribiste. Si no es el símbolo que querías, probá con otro ticker. Sin estados financieros no calculo Valor Justo, ratios propios ni pilares." |
| `BASIC_DISCLAIMER` | "_Datos de mercado informativos de fuentes gratuitas, no asesoramiento financiero ni recomendación de inversión._" |
| `BASIC_NO_DATA_MSG` | "No pude obtener datos de {ticker} con fuentes gratuitas, ni siquiera de precio. No muestro nada estimado; revisá que el ticker sea correcto o probá de nuevo más tarde." |
| `QUOTA_MSG` | "Se agotó el límite diario de una de las fuentes gratuitas de respaldo. Probá de nuevo más tarde." |
| `NO_MATCHES_SEARCH_LIMITED_MSG` | `No pude buscar "{query}" por nombre ahora mismo con las fuentes gratuitas. Probá con el ticker exacto (por ejemplo AAPL).` |
| `ADV_NO_FMP_COVERAGE_MSG` (/avanzado) | "No pude traer los estados financieros de {ticker} con fuentes gratuitas (SEC y respaldo), así que no hago el análisis avanzado. Mandame solo el ticker para ver sus datos de mercado." |

Reglas: ningún texto contiene "plan gratuito de FMP" ni la palabra "FMP" fuera del `(fuente: ...)` por línea. `cache_antiguo` también cuenta como `temporal`. Si algún carácter especial (acentos, "·", "–") se corrompiera al escribir las constantes de código, usar escapes `\uXXXX`.

### 5.3 Estructura de la ficha

```
*{Nombre sanitizado} ({TICKER})* · ficha básica
Precio: {US$|CODIGO} {p:,.2f}   (fuente: Finnhub|FMP)   | "Precio: N/D"
Rango de 52 semanas: ... (fuente: ...)                   | "Rango de 52 semanas: N/D"
Beta: {b:.2f} (fuente: ...)                              | "Beta: N/D"
Capitalización: US$ {x:,.0f} (fuente: ...)               | "Capitalización: N/D"
Industria: {texto saneado} (clasificación de Finnhub|SIC de la SEC)   (solo si existe)
País: {XX}                                               (solo si existe, regex [A-Z]{2})
[ratios, solo con BASIC_RATIOS_ENABLED]

{AVISO por motivo}
{BASIC_DISCLAIMER}
```

- Moneda: `US$` si `profile.currency == "USD"`; otro código de 3 letras si viene; sin dato, "(moneda no informada)" al final de la línea de precio. El rango hereda la etiqueta. Nunca se mezclan monedas ni se convierte.
- Sector: SIC de la SEC (`market_data.compose`, ya verificado en el repo) si hay CIK; si no, `industry` de profile2. Si faltan ambos, sin línea.
- `has_data` = hay al menos precio, rango o beta; si no, `BASIC_NO_DATA_MSG` sin `parse_mode`. La ficha va con `parse_mode="Markdown"`; toda cadena de red pasa por `summary.sanitize_third_party_name`.

### 5.4 Cambios mínimos en módulos existentes

- `fmp_client.py`: dos subclases y su uso en `_get` (mismo `str`).
- `fmp_provider.py`: `try/except fmp_client.FMPSymbolPremiumError` en las líneas 69 y 87.
- `fundamentals.py`: antes de `raise last_exc` (l.213-214), `setattr(last_exc, "fallback_codes", tuple(dict.fromkeys(codes)))` dentro de `try/except (AttributeError, TypeError)`.
- `finnhub_client.py`: `get_metric(..., extras=False)` y `get_profile2(..., extras=False)` (con `True` agregan `ratios` / `country`, `exchange`, `industry`); reintento BRK en `get_quote`. Con los defaults los dicts son idénticos a HEAD.
- `market_data.py`: `fetch(..., extras=False)` y forma con punto (D-SB-6); `compose` ignora las claves nuevas. `query_handler` pasa `extras=True`.
- `symbol_resolver.py`: D-SB-2, D-SB-5 (`NOTE_FMP_LIMITADO`, `Candidate(..., "form")`, log).
- `query_handler.py`: `market_sink`, `_is_fund` sin `market_data`, `_run_basic_card`, T1 a T4, `_no_matches_text` con la nota nueva, D-SB-3.
- `advanced_command.py`: interceptar las subclases (D-SB-9).
- `basic_card.py` (nuevo, puro): `build_basic_card(ticker, name, quote, profile, metrics, reason)`.

## 6. Seguridad (para `security`)

- **CS-SB-1** Texto de red en la ficha solo vía allowlist: `companyName`, `industry` (<= 60, `_clean_text`), `country` (`[A-Z]{2}`), `currency` (`[A-Z]{3}`); lo demás se descarta. Nombre hostil (`*`, `_`, backtick, `[`, `\`, bidi) parsea sin `BadRequest`.
- **CS-SB-2** `get_metric(extras=True)`: solo claves de `RATIO_KEYS`, valores finitos (nunca `bool`, `NaN`, `inf`, cadena), máximo 8; el default devuelve exactamente el dict de HEAD.
- **CS-SB-3** Logs: `logger.error` sin `exc_info`, ticker por `sanitize_for_log`; `caplog` sin key, User-Agent, URL, consulta ni texto de red en `query_handler`, `symbol_resolver`, `finnhub_client`, `basic_card`.
- **CS-SB-4** Reintento BRK: símbolo ya validado por `_valid_symbol` y el regex estricto; token solo en header; mismo presupuesto, tasa y breaker; sin reintento ante `cotizacion_desactualizada`, `limite_de_tasa`, `finnhub_rechazado`, `circuito_abierto`, `presupuesto_agotado`.
- **CS-SB-5** Con `ai_rewrite.rewrite_parts` y `gemini_client` parcheados para lanzar, ninguno de T1 a T4 los llama; sin `ExplanationContext` ni teclado; snapshot de payloads a Gemini (CS-26) intacto.
- **CS-SB-6** `fallback_codes` solo con códigos de `FALLBACK_CODES`; el mensaje de la excepción no cambia; ningún `str(exc)` de las subclases llega al usuario (test en `handle_text`, `_run_analysis` y `/avanzado`).
- **CS-SB-7** Resolución por forma: el símbolo debe pasar `classify_query` (TICKER) y `_TICKER_CALLBACK_RE`; sin hosts ni parámetros nuevos; sin precio, responde `BASIC_NO_DATA_MSG` (no se afirma que el símbolo exista).
- **CS-SB-8** Exactamente 1 token del limitador por mensaje en T1 a T4.
- **CS-SB-9** `BASIC_RATIOS_ENABLED` es constante de código, no se lee del entorno.

## 7. Criterios de aceptación

AUTO = test automático `test_sb_ca<n>_*` / `test_sb_cs<n>_*`.

- [ ] **CA-SB-1 (D-SB-4)** Las subclases son de `FMPError`; `str` idéntico a HEAD; 401/403/timeout/red/402 genérico siguen siendo `FMPError` base. `test_fmp_client.py` pasa sin cambio.
- [ ] **CA-SB-2 (D-SB-4b)** `FmpProvider`: premium en cash anual y balance anual -> `[]` sin excepción; 429/401/timeout siguen propagando.
- [ ] **CA-SB-3** `FundamentalsService.get` con todos fallando relanza la MISMA instancia (`is`) con `fallback_codes` en `FALLBACK_CODES`; sin excepción devuelve `None`; tests de HEAD sin cambio.
- [ ] **CA-SB-4 (BL-14)** Finnhub `fund` no pisa un `company` vigente de la SEC; la SEC pisa a Finnhub; mismo origen refresca TTL; TTL 24 h y LRU 256 intactos.
- [ ] **CA-SB-5 (BL-15)** `_run_fund_card` y `_run_basic_card` usan `logger.error` sin `exc_info`.
- [ ] **CA-SB-6 (BL-13)** Con `LOG_LEVEL=DEBUG` y `configure_logging()`, una petición httpx (MockTransport) no deja registros de `httpx`/`httpcore` por debajo de WARNING y el nivel efectivo de los 3 loggers es >= WARNING.
- [ ] **CA-SB-7** `get_metric(extras=True)` y `get_profile2(extras=True)` agregan solo claves allowlisted; con el default el dict es idéntico a HEAD; sin petición adicional.
- [ ] **CA-SB-8 (D-SB-6)** `BRK-B`: quote con guion `sin_dato` -> un reintento con `BRK.B`; si acierta, profile2 y metric usan `BRK.B`; <= 1 petición extra, solo en el miss, solo para `^[A-Z]{1,5}-[A-Z]$`; sin reintento ante stale/rechazo/cupo/breaker/presupuesto.
- [ ] **CA-SB-9** `build_basic_card` pura: N/D (nunca `$0.00`; `c=0`, `inf`, `NaN`, `bool`, `str` = N/D), rango solo con ambos extremos y `low <= high`, beta negativa válida, capitalización solo finita positiva, moneda según 5.3, avisos por motivo, sin "plan gratuito" ni "FMP" fuera de `(fuente: ...)`.
- [ ] **CA-SB-10** Sin precio, rango ni beta -> `BASIC_NO_DATA_MSG` sin `parse_mode`; con datos -> `parse_mode="Markdown"`; nombre hostil parsea.
- [ ] **CA-SB-11 (T1)** `FMPSymbolPremiumError` sin `market_data` o desde la cadena de estados -> ficha `sin_estados` o `BASIC_NO_DATA_MSG`; el texto 402 no aparece.
- [ ] **CA-SB-12 (T2)** Aborto con datos de mercado -> ficha; sin datos -> mensaje legacy idéntico (tests de HEAD con `_empty_clients()` sin cambio).
- [ ] **CA-SB-13 (T3)** `FMPQuotaError` -> ficha `temporal` o `QUOTA_MSG`; el texto 429 no aparece.
- [ ] **CA-SB-14** 401/403, timeout, 402 genérico y `TreasuryError` -> `str(exc)` como HEAD (test fijado).
- [ ] **CA-SB-15 (cota)** T1 a T3: 0 peticiones adicionales a Finnhub y FMP más allá del análisis que falló; T4: <= 3 a Finnhub y <= 2 a FMP; 1 token del limitador; 0 Gemini/`ai_rewrite`; sin `ExplanationContext` ni teclado.
- [ ] **CA-SB-16 (BL-12)** Fondo conocido por la SEC sin `market_data`: ficha con respaldo FMP; con 402 -> `FUND_NO_DATA_MSG`; nunca "plan gratuito"; en `handle_text`, `tk:` y `_run_analysis`. Los tests de Iter-1 que fijaban CA-RT-15 sin `market_data` se actualizan.
- [ ] **CA-SB-17 (D-SB-5)** TICKER sin hit SEC, Finnhub no concluyente y FMP premium/cupo -> `resolved unknown source="form"` y ficha directa; NAME + premium/cupo -> `NO_MATCHES_SEARCH_LIMITED_MSG`; Finnhub vacío válido + FMP error -> `NO_MATCHES_US_MSG`; otros `FMPError` -> `status="error"` + `str(exc)`.
- [ ] **CA-SB-18** El log del resolver acepta `source=form` con el formato `resolver shape=%s source=%s status=%s n=%d`.
- [ ] **CA-SB-19 (/avanzado)** premium/cupo -> `ADV_NO_FMP_COVERAGE_MSG`; los demás errores, `NOT_FOUND_MSG` y `NOT_APPLICABLE_MSG` como HEAD.
- [ ] **CA-SB-20 (ratios)** Con `BASIC_RATIOS_ENABLED = False` la ficha no muestra ratios aunque vengan; con `True` y fixture sintético muestra PER solo si es finito y > 0 y el resto solo si son finitos; sin veredicto.
- [ ] **CA-SB-21 (regresión)** Suite = 4738 + N pasados, `skipped = 4`, `failed = 0`; collect incluye los ids de Iter-1; `git diff --name-only` sin `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`, `docker-compose*`; `PYTHONHASHSEED` 0 a 9; `-W error` en archivos nuevos; 100 % líneas y ramas en lo nuevo.
- [ ] **CA-SB-22** README documenta la ficha básica y los motivos; `.env.example` sin variable nueva.
- **CA manual:** 21 y 22. **CS AUTO:** CS-SB-1 a CS-SB-9.

## 8. Tests, fixtures y mutaciones

- Archivos nuevos `tests/test_sb_*.py` y `tests/test_traceability_sb.py` (mismo diseño que `test_traceability_rt.py`, regex `^test_sb_(ca|cs)(\d+)(?=_|$)`, fases activas por etapa). Fixtures SINTÉTICOS (nunca una captura real commiteada); `tests/rt_helpers.py` reutilizable; NetworkGuard activo. Delta esperado +120 a +230 nodos (sospechoso < +80 o > +300).
- **Tests de HEAD modificables: 0.** Si uno de HEAD queda en rojo, el implementer se detiene y reporta id y diff mínimo; el architect emite spec patch. **Tests de Iter-1 `test_rt_*` (sin commitear) modificables SOLO si fijan el comportamiento reformulado** (CA-RT-15 sin `market_data`, conjunto de `source` del log, `status="error"` con 402 de búsqueda): lista cerrada por `grep`, cada edición reportada con motivo.
- **Mutaciones (manuales):** M-SB-1 `str(exc)` de la subclase llega al usuario -> CA-SB-11, 13, CS-SB-6. M-SB-2 `_is_fund` exige `market_data` otra vez -> CA-SB-16. M-SB-3 `_remember` sobrescribe un `company` de la SEC -> CA-SB-4. M-SB-4 `$0.00` ante `c=0` -> CA-SB-9. M-SB-5 asumir USD sin `currency` -> CA-SB-9. M-SB-6 reintento BRK ante `cotizacion_desactualizada` -> CA-SB-8. M-SB-7 `get_metric(extras=False)` agrega `ratios` -> CA-SB-7. M-SB-8 `BASIC_RATIOS_ENABLED=True` por defecto -> CA-SB-20, CS-SB-9. M-SB-9 `_run_basic_card` llama a `ai_rewrite` -> CA-SB-15, CS-SB-5. M-SB-10 `logger.exception` en la ficha -> CA-SB-5, CS-SB-3. M-SB-11 resolución por forma con Finnhub vacío válido -> CA-SB-17. M-SB-12 aborto sin datos reemplaza el mensaje legacy -> CA-SB-12.

## 9. Riesgos

- **R-SB-1 (medio)** Nombres y escala de ratios de Finnhub no verificados: mitigado por D-SB-11.
- **R-SB-2 (medio)** Finnhub `/quote` gratis para OTC/extranjeras NO VERIFICADO; si devuelve cero, la ficha es `BASIC_NO_DATA_MSG` (honesto).
- **R-SB-3 (bajo)** La resolución por forma muestra ficha para un símbolo que podría no existir: el aviso lo dice y, sin precio, `BASIC_NO_DATA_MSG`.
- **R-SB-4 (bajo)** `setattr` sobre la excepción relanzada: best-effort, no cambia mensaje ni tipo.
- **R-SB-5 (bajo)** El reintento BRK suma una petición solo en el miss, del presupuesto de 50/min.
- **R-SB-6 (bajo)** Mezclar Iter-1 e Iter-2 sin commit dificulta el rollback: commitear Iter-1 antes (con autorización).
- **R-SB-7 (informativo)** T1 con estados de la SEC pero sin precio sigue mostrando el aborto de HEAD (BL-S2-1).

## 10. Fases (cada una con suite completa verde, collect incluye HEAD, sin commit/push)

| Fase | Alcance | Puerta | nodos aprox. |
|---|---|---|---|
| S1 | `fmp_client` subclases, `fmp_provider` (premium anual), `fundamentals` `fallback_codes`, D-SB-2, D-SB-3, test BL-13 | CA-SB-1 a 6; CS-SB-3, 6 (unidad) | 35 |
| S2 | `finnhub_client` extras y reintento BRK, `market_data` (extras, forma con punto) | CA-SB-7, 8; CS-SB-2, 4 | 35 |
| S3 | `basic_card.py` puro + textos 5.2 | CA-SB-9, 10, 20; CS-SB-1, 9 | 35 |
| S4a | `market_sink`, `_is_fund` sin `market_data`, `_run_basic_card`, T1 a T3 | CA-SB-11 a 16; CS-SB-5, 8 | 35 |
| S4b | resolución por forma, `NO_MATCHES_SEARCH_LIMITED_MSG`, T4, log `form` | CA-SB-17, 18; CS-SB-7 | 25 |
| S5 | `/avanzado` (D-SB-9), README, cierre manual | CA-SB-19, 22; CA manual 21 | 15 |

Secuenciales, sin fase con la anterior en rojo. No hay fase S6 (decisión cerrada, sección 14).

## 11. Backlog (BL-S2-*)

BL-S2-1 ficha con datos de la SEC cuando hay estados pero falta el precio (T1) · BL-S2-2 EDGAR solo-anual con menos de 4 trimestres (T2) · **BL-S2-3 `NOT_APPLICABLE_MSG` engañoso de `/avanzado` en la red de seguridad (l.559) y su reemplazo por `ADV_NO_FMP_COVERAGE_MSG`; exige modificar 2 tests de HEAD (`test_advanced_command.py:277`, `test_fdg_f1b4_consumidores.py:400`) y revisar `test_fdg_f2b_ca28_integracion.py:338`** · BL-S2-4 parser 20-F/IFRS (T3) · BL-S2-5 mini-valoración con pares (`/stock/peers` + ratios) tras H-SB-1 · BL-S2-6 `series.annual.netMargin` y `salesPerShare` (último año fiscal; cuidado con moneda) · BL-S2-7 nombre desde `company_tickers.json` (`title`) o `submissions.name` · BL-S2-8 fuente gratis fuera de EEUU y OTC · BL-1..BL-5, BL-9..BL-11 y BL-16 de Iter-1 siguen abiertos.

## 12. NO VERIFICADO (nada se inventó)

- Que `/stock/metric` gratis devuelva `peTTM`, `psTTM`, `epsTTM`, `revenuePerShareTTM`, `netProfitMarginTTM`, `roeTTM`, `dividendYieldIndicatedAnnual` y `marketCapitalization` (en `metric`), y con qué escala. Ninguna clave de Finnhub está verificada contra la API real en este repo (H-RT-1 y H-SB-1 pendientes).
- Que `/quote` gratis devuelva `c=0` para un símbolo desconocido y que cubra OTC o extranjeras.
- Que profile2 traiga `country`/`finnhubIndustry` para ADRs y qué `currency` informe (aparecen en el swagger).
- Cobertura gratis de FMP para TSM, ASML, SAP, NVO o BABA; que IBIT/GBTC estén en `company_tickers.json`; qué bancos, aseguradoras o REITs rechaza hoy EDGAR (se infiere de `_REQ_*`, no de una captura).
- Si algún test de HEAD fija la propagación de un 402 desde el cash anual o el balance anual de `fmp_provider.py` (si lo hay, el implementer se detiene y reporta).
- Que `submissions.name` y `company_tickers.json.title` existan como se usan (hoy no se usan).
- Que Finnhub use `BRK.B` en vez de `BRK-B` (D-SB-6 lo resuelve sin saberlo).

## 13. Pasos manuales para la usuaria (cuando autorice)

1. Autorizar el commit de Iter-1 (el implementer no commitea).
2. **H-SB-1 (para activar ratios):** con su key en el shell, captura recortada (sin la key) de `/stock/metric?symbol=AAPL&metric=all`, y lo mismo para TSM, CLPT y SMH, más `/stock/profile2` de TSM; lista de claves de `metric` y valores de `peTTM`, `psTTM`, `epsTTM`, `netProfitMarginTTM`, `roeTTM`, `dividendYieldIndicatedAnnual`. Con eso el architect emite spec patch Iter-3 que fija `RATIO_KEYS` y `BASIC_RATIOS_ENABLED`.
3. H-RT-1 e H-RT-2 de Iter-1 siguen pendientes (el VPS corre con `INVESTBOT_FINNHUB_SEARCH=off` hasta entonces; la resolución por forma ayuda justamente en ese caso).
4. Prueba manual tras autorizar el deploy: SMH, TSM, ASML, CLPT, BRK-B, un OTC, un ticker inventado (`ZZZZQQ`), un ETF extranjero; con y sin `FINNHUB_API_KEY`.

---

## Handoff → security / qa / implementer

### Specs producidas
`SDD_sin_parte_gratuita_iter2.md` (esta). Cierra BL-8, BL-12, BL-13, BL-14 y BL-15 de `SDD_resolver_ticker_gratuito.md`; no modifica sus secciones 0 a 21 salvo CA-RT-15, `kind_of`/`_remember`, la fuente `form` del log y el uso de `logger.exception` en la ficha.

### Criterios de aceptación base
CA-SB-1 a CA-SB-22 y CS-SB-1 a CS-SB-9 (secciones 6 y 7), fases S1 a S5 (sección 10), 12 mutaciones (sección 8). `security` revisa la sección 6 (en particular CS-SB-1, 2, 5, 6, 9) y los textos de 5.2; `qa` revisa 7 a 10.

### Decisiones de diseño tomadas (para que el implementer no las reabra)
D-SB-1 `_is_fund` sin `market_data` con servicio efímero; D-SB-2 la SEC no es pisada por Finnhub; D-SB-3 `logger.error` sin `exc_info`; D-SB-4 dos subclases de `FMPError` con `str` idéntico; D-SB-4b `FmpProvider` captura solo el premium en los anuales y `fundamentals` anota `fallback_codes` sin cambiar la excepción; D-SB-5 resolución por forma solo con Finnhub no concluyente y FMP premium/cupo, ficha directa sin escenario/ventana; D-SB-6 reintento BRK-B con punto; D-SB-7 la ficha solo cuando el análisis completo no puede entregarse; D-SB-8 `basic_card.py` puro sin asumir USD; D-SB-9 `/avanzado` solo intercepta las dos subclases; D-SB-10 `market_sink` keyword-only sin cambiar el retorno de `fetch_and_analyze_parts`; D-SB-11 ratios apagados por constante hasta captura; D-SB-12 cero Gemini, 1 token del limitador, sin commit/push/deploy sin autorización.

---

## Sección 14 — Decisiones cerradas por la usuaria

Prevalece sobre las secciones 0 a 13 donde contradiga.

- **Q1 = SÍ.** La ficha básica de respaldo se muestra para todo símbolo que no se pueda analizar a fondo, incluidas empresas con CIK que EDGAR no puede leer y que el respaldo gratuito no cubre (T1 a T4, D-SB-7).
- **Q2 = SÍ, con ratios APAGADOS hasta la captura H-SB-1.** D-SB-11 queda como está: `BASIC_RATIOS_ENABLED = False`, sin veredicto "cara/barata"; activar ratios exige spec patch con la captura real.
- **Q3 = SÍ.** D-SB-5 queda como está: un ticker exacto que ninguna fuente de búsqueda puede confirmar (FMP premium/cupo, Finnhub no concluyente) recibe la ficha directa con aviso de que no se pudo confirmar.
- **Q4 = NO por ahora.** Se elimina la fase S6 del alcance y pasa a backlog como **BL-S2-3**. `/avanzado` solo intercepta las dos subclases (D-SB-9); `NOT_FOUND_MSG` y `NOT_APPLICABLE_MSG` no cambian en esta iteración y ningún test de HEAD se modifica por este motivo.

---

# Sección 15 — Security (Iter-2)  [PREVALECE sobre 0–14 donde contradiga]

Revisión `security` Momento 1 sobre el código real (fmp_client, fmp_provider, fundamentals, finnhub_client, market_data, symbol_resolver, query_handler, advanced_command, fund_card, summary) con prototipos sin red. Veredicto: **lista para QA solo tras aplicar B1..B4** (texto de spec; sin cambio de diseño).

## 15.1 Verificado sin hueco
Subclases de `FMPError` no alteran ningún `except FMPError` existente (solo importa el orden: subclases ANTES de `except (FMPError, TreasuryError)` en `query_handler.py:1265` y `advanced_command.py:575`; M-SB-1). `setattr(fallback_codes)` seguro (excepción fresca por llamada, tupla del enum cerrado). Reintento BRK-B sin SSRF (endpoint fijo, `_valid_symbol`, token en header, mismo `_guarded_get`, ≤1 petición). Servicio efímero sin gate/breaker compartido ni clientes httpx nuevos. `BASIC_RATIOS_ENABLED` constante de código. Saneamiento `_clean_text` + `sanitize_third_party_name(x, 60)`: 144 combinaciones hostiles sin entidades sueltas (modelo de parseo; NO VERIFICADO contra Telegram real).

## 15.2 Enmiendas obligatorias (PREVALECEN)
- **B1 (D-SB-5, CS-SB-6).** Tercera viñeta de D-SB-5: "Forma NAME **o INVALID** → `status="none"` con `NOTE_FMP_LIMITADO` y `NO_MATCHES_SEARCH_LIMITED_MSG` (sin `parse_mode`)." (`_chain` manda INVALID a FMP; sin esto 402/429 mostraría "plan gratuito de FMP".) Nuevo **CA-SB-17b**: INVALID + `FMPSymbolPremiumError`/`FMPQuotaError` → `NO_MATCHES_SEARCH_LIMITED_MSG`, sin `str(exc)`.
- **B2 (D-SB-10, T2, R-SB-7).** `market_sink["aborted"]` pasa a `market_sink["abort_reason"]` ∈ {`"sin_estados"` (falta income, balance o cash), `"sin_mercado"` (solo faltan quote o profile), `None`}. T2: con `abort_reason == "sin_estados"` y datos de mercado → ficha (`sin_estados`, o `temporal` si `fallback_codes` ∩ `TRANSIENT_CODES` ≠ ∅); con `"sin_mercado"` → mensaje legacy tal cual (BL-S2-1, también cubre profile N/D con estados completos). Nuevo **CA-SB-12b**: estados completos + profile N/D → NO aparece `BASIC_NOTICE_SIN_ESTADOS`.
- **B3 (5.2).** `BASIC_NOTICE_SIN_ESTADOS` texto exacto: "No pude hacer el análisis completo de {ticker}: con las fuentes gratuitas que uso no logré obtener estados financieros completos y utilizables para este símbolo (puede ser una empresa reciente, extranjera o de un tipo que mi análisis todavía no lee; no significa que no existan). Por eso no calculo Valor Justo, ratios propios ni pilares. Arriba solo van datos de mercado."
- **B4 (CS-SB-1, D-SB-8).** Agregar a CS-SB-1: "`build_basic_card` lee `snapshot.profile.data` y `snapshot.quote.data` (no el perfil compuesto, que descarta `currency`/`country`/`industry`). Las mismas reglas (`currency` `[A-Z]{3}` ASCII con `fullmatch`; `country` `[A-Z]{2}`; `industry`/`sector` por `_clean_text` + `sanitize_third_party_name(x, 60)`; `companyName` por `sanitize_third_party_name`) se aplican también con `source == "fmp"`. Con `source == "fmp"` la capitalización se muestra solo si `currency == "USD"`; si no, `Capitalización: N/D`." CA-SB-9 incluye un caso FMP no-USD con cap N/D.

## 15.3 Menores (el implementer los aplica sin reabrir diseño)
- **M1** quitar `exchange` de 5.4 (`get_profile2(extras=True)` no lo agrega). **M2** `industry` por `sanitize_third_party_name(x, 60)` (corta antes de escapar); tests de `\` final en nombre e industria.
- **M3** `re.fullmatch(r"[A-Z]{1,5}-[A-Z]", sym)` (no `^…$`); `get_quote` NO agrega claves al dict de la cotización: la forma efectiva (con punto) se comunica por otro canal (atributo de `FinnhubReply`); test `BP-L`→`BP.L`: moneda de profile2 (nunca "US$" por defecto), cap N/D si no es USD.
- **M4** CS-SB-5 acotado a "la ficha y los mensajes nuevos"; la ficha no recibe línea de transparencia ni pasa por `ai_rewrite` (el mensaje legacy de T2 sigue por la rama de HEAD).
- **M5** textos: `QUOTA_MSG` = "Se agotó el límite de uso de una de las fuentes gratuitas de respaldo. Probá de nuevo más tarde." · `ADV_NO_FMP_COVERAGE_MSG` = "No pude traer los estados financieros de {ticker} con las fuentes gratuitas disponibles, así que no hago el análisis avanzado. Podés mandarme solo el ticker para ver los datos de mercado que haya." · `BASIC_NOTICE_SIN_BUSQUEDA`: tras "tal cual lo escribiste." insertar "Verificá que el nombre de arriba sea el de la empresa que buscabas (si no aparece nombre, no pude confirmarlo); si no lo es, probá con otro ticker." (palabras como "gold", "cash", "sony" caen como TICKER).
- **M6** `raise FMPQuotaError(...) from None` y `raise FMPSymbolPremiumError(...) from None`; los `logger.error` de las fichas incluyen `type(exc).__name__`, sin `exc_info`.
- **M7** `market_sink` se crea dentro de `_run_analysis` en cada invocación (nunca a nivel de módulo, ni en `user_data`, ni en `explanation_store`) y se puebla con `quote`/`profile`/`snapshot` ANTES de llamar a `fundamentals_service.get`.

## 15.4 Backlog
BL-sec-1 401/403 de FMP muestran "Revisa la configuración del bot" (HEAD) · BL-sec-2 ticker inexistente cuesta ≤2 llamadas FMP de fallback (acotado por limitador) · BL-sec-3 con SEC caída y cuota FMP agotada un ticker legítimo recibe la ficha en vez del análisis (decisión Q3) · BL-sec-4 URL dentro de un nombre de tercero queda clicable (riesgo residual de proveedor) · BL-sec-5 verificar parseo real de Telegram con nombre hostil en la prueba manual.

## 15.5 Criterios de la validación post-implementación (`security`)
`grep` de `str(exc)`/`.message` en `query_handler`, `advanced_command`, `symbol_resolver` (ningún camino muestra las subclases); `caplog` sin key/UA/URL/consulta/texto de red y sin `exc_info` en fichas; nombres e industrias hostiles (FMP y Finnhub); BRK-B y BP-L; INVALID + 402/429; aborto con estados completos; Gemini/`ai_rewrite` parcheados para lanzar; 1 token por mensaje; `git diff --name-only` sin `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`, `docker-compose*`.

---

# Sección 16 — QA (Iter-2)  [PREVALECE sobre 0–15 donde contradiga]

QA Momento 1 sobre HEAD 0840940 + árbol Iter-1 sin commitear; solo lectura; pruebas en copias (`scratchpad/sb/repo`, `r2`, `m1`).

## 16.0 Evidencia
Suite base: **4738 passed, 4 skipped, 13,7 s; collect 4742**; orden inverso OK. Cobertura base al 100 % (líneas+ramas): `ai_explain_content`, `edgar_provider`, `edgar_xbrl`, `finnhub_client`, **`fmp_client`** (agregar a la lista de no-bajar), `fmp_provider`, `fund_card`, `fundamentals`, `market_data`, `rules`, `sec_edgar_client`, `sic_sector`, `symbol_resolver`, `valuation`; `query_handler` 99 % (l.478), `advanced_command` 97 %, `summary` 99 % → "100 % de lo nuevo" por cobertura de diff. Cambios mínimos en copia: subclases `FMPError` con `str` idéntico, premium anual en `fmp_provider.py:69,87` (solo la subclase), `setattr(fallback_codes)`, `logger.error` en la ficha, reintento BRK en `get_quote`, intercepción en `/avanzado`: **0 tests de HEAD/Iter-1 rotos**; `test_fmp_client.py` 37/37. Mutación "capturar `FMPError` base en `fmp_provider`" rompe `test_fdg_f1b4_consumidores.py::test_fdg_ca17_control_negativo_sin_edgar_con_fmp_en_402_el_analisis_falla_como_siempre` (402 genérico "Payment Required" debe seguir propagando; el premium no está fijado por ningún test) — responde el NO VERIFICADO de 12. `preserve.py` NO existe en la máquina hoy: usar el chequeo de 16.5.

## 16.1 Bloqueantes de texto (reemplazos que PREVALECEN)
- **B1 (D-SB-10).** Agregar `market_sink` a la firma de `fetch_and_analyze_parts` rompe `tests/test_query_handler.py::test_fetch_and_analyze_firma_publica_sin_cambios` (fija la lista de parámetros). Opciones: **(A)** editar ese único test de HEAD; **(D) recomendada, 0 tests de HEAD tocados:** la firma NO cambia; `_run_analysis` pasa como `explain_context_sink` una subclase `class _AnalysisSink(dict)` con atributo `market: dict`; `fetch_and_analyze_parts` puebla `getattr(explain_context_sink, "market", None)` solo si existe (vacía sigue siendo falsy). El texto "keyword-only `market_sink`" desaparece; CA-SB-21 y la sección 8 dicen cuál se eligió. El sink se puebla **incrementalmente** (`quote` antes de pedir `profile`).
- **B2 (D-SB-5).** (i) Constructor real: `Resolution("resolved", (Candidate(symbol, None, "unknown", "form"),), "form", notes=(NOTE_FMP_LIMITADO,))` (candidatos como tupla; `source` posicional; si no, T4 nunca se dispara). (ii) No existe "conjunto cerrado" de `source`: "`Resolution.source` admite el valor `form`; CA-SB-18 fija la línea de log con `source=form`". (iii) La viñeta 'Finnhub vacío válido y FMP con error: se mantiene `NO_MATCHES_US_MSG`' era falsa para HEAD: nuevo texto: "Finnhub vacío válido (`NOTE_FINNHUB_EMPTY`) y FMP **premium o cupo** → `Resolution("none", (), None, None, (NOTE_FINNHUB_EMPTY,))` con `NO_MATCHES_US_MSG`, sin `NOTE_FMP_LIMITADO`; cualquier otro `FMPError` conserva `status="error"` + `str(exc)`". (iv) "Finnhub no concluyente" := `NOTE_FINNHUB_EMPTY not in notes` (búsqueda apagada/sin key = sin notas = no concluyente; caído = `NOTE_FINNHUB_DOWN`, también no concluyente); se elimina "sin resultado válido".
- **B3 (D-SB-8/D-SB-10).** `build_basic_card(ticker, name, snapshot, industry_sic, reason)` recibe un `MarketSnapshot` (bloques `.source/.data`, como `fund_card`); el sink lleva `snapshot` siempre que haya `quote` o `profile`; sin `market_data` (o con el servicio efímero) el handler arma el snapshot con `Block(name, SOURCE_FMP, dict_crudo)`; `industry_sic` sale de `market_data.compose`; `currency/country/industry` salen del bloque `profile` sin componer (con `extras=True` por allowlist; los de FMP pasan por las mismas regex).
- **B4 (T2).** El sink agrega `statements_ok` (income, balance y cash no vacíos). T2 muestra ficha **solo si `statements_ok` es False** (equivale a `abort_reason == "sin_estados"` de 15.2-B2); con estados completos y falta de quote/profile se mantiene el mensaje legacy (BL-S2-1). Mutación nueva M-SB-13.
- **B5 ("sin datos").** Se elimina el último guion de 5.1. "Con datos" = `build_basic_card(...).has_data` (precio, rango o beta; un perfil solo con nombre NO cuenta). Sin datos: T1 → `BASIC_NO_DATA_MSG`; T2 → mensaje legacy (con su línea de transparencia y paso por `ai_rewrite`, como HEAD); T3 → `QUOTA_MSG`; T4 → `BASIC_NO_DATA_MSG`.
- **B6 (`fallback_codes`/T1).** `sink.fallback_codes` = `fundamentals_result.fallback_codes` en el aborto y `getattr(exc, "fallback_codes", ())` en excepción. En T1/T3 el motivo se decide **por tipo de excepción**, nunca por códigos (la rama de excepción siempre trae `no_disponible_temporal`); solo T2 usa códigos. "Temporal" = `fallback_codes ∩ (TRANSIENT_CODES ∪ {"cache_antiguo"})` (`cache_antiguo` NO está en `TRANSIENT_CODES`). Con proveedores reales un 402 premium termina en T2 (T1 "desde la cadena" solo con un `FundamentalsService` inyectado que lance; T1 real = `get_quote`/`get_profile` sin `market_data`); T3 sí es alcanzable. CA-SB-11 redactado así. Sin `market_data`, si `get_quote` lanza premium el sink queda vacío → `BASIC_NO_DATA_MSG`.
- **B7 (tests a editar).** Tests de HEAD modificables: **0** (con B1-D). Tests de **Iter-1** modificables: exactamente 4: (1) `test_rt_ficha_handler.py::test_rt_ca15_sin_resolver_o_sin_market_data_el_flujo_actual_es_identico[sin_market_data]` (D-SB-1: ahora ficha con respaldo FMP en los 3 puntos; `[sin_resolver]` queda igual); (2) `test_rt_handler_flujo.py::test_rt_ca6_exacta_unica_y_fondo`; (3) `test_rt_handler_flujo.py::test_rt_ca6_un_fondo_resuelto_sigue_el_flujo_normal_en_r3b`; (4) `test_rt_resolver.py::test_rt_ca17_resolve_puebla_la_cache_con_fondos_de_finnhub` (D-SB-2, tupla `_kinds` de 4 elementos; **evitable** guardando el origen aparte, preferido; `[2]` nombre se conserva). Cualquier otro en rojo → detenerse y reportar. 0 tests fijan `status="error"` con 402 de búsqueda (usan 500) ni un "conjunto de `source`".
- **B8 (puerta S1).** CA-SB-5 pide `_run_basic_card` (existe desde S4b): S1 cierra CA-SB-5 solo para `_run_fund_card`; la parte `_run_basic_card` pasa a S4b. CS-SB-3 y CS-SB-6 se cierran por partes (S1, S3, S4b, S4c, S5) con prefijos `test_sb_cs3_`/`test_sb_cs6_`.

## 16.2 Menores (reemplazo exacto)
- **CA-SB-8:** reintenta cuando la 1ª consulta daría `sin_dato` (payload no dict o `c` ausente/≤0); NO ante `c>0` con `t` viejo, ni `FinnhubError`, ni `circuito_abierto`/`presupuesto_agotado`. Regex `re.fullmatch(r"[A-Z]{1,5}-[A-Z]", sym, re.ASCII)`. `get_quote` agrega `symbol` al dict de datos **solo** si el reintento acierta (camino normal idéntico a HEAD); `fetch` lo usa para `profile2` y `metric`. (Compatible con 15.2-M3.)
- **CA-SB-15:** T4 ≤3 peticiones a Finnhub (≤4 si dispara el reintento BRK) y ≤2 a FMP **además de** la búsqueda `/search-symbol` que ya falló.
- **CS-SB-1:** `industry` = `_clean_text(x)[:60].rstrip()` luego `sanitize_third_party_name`; `industry`/`country` también por regex/sanitize.
- **Moneda del precio:** con `currency != "USD"` la línea dice `Precio: {p:,.2f} (moneda del perfil: XXX, no confirmada para la cotización)`; test con `currency="TWD"`.
- **Precedencia de notas:** `NOTE_FINNHUB_DOWN` + `NOTE_FMP_LIMITADO` → gana `NOTE_FMP_LIMITADO`.
- **CA-SB-21:** S0 (lo ejecuta el implementer antes de S1): `git diff HEAD > $SCRATCH/iter1.patch` y `git ls-files -o --exclude-standard | xargs shasum > $SCRATCH/iter1.untracked.sha`; los chequeos de CA-SB-21/22 (sin diff nuevo en `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`, `docker-compose*`; `.env.example` sin variable nueva) se hacen contra ese snapshot.
- **CA-SB-6 (mecánica):** `monkeypatch.setenv("LOG_LEVEL","DEBUG")`; resetear los 3 loggers a `NOTSET` y restaurarlos; `caplog.set_level(DEBUG)` en raíz; `configure_logging()`; petición con `httpx.AsyncClient(MockTransport)`; afirmar 0 registros de httpx/httpcore/telegram < WARNING y `getEffectiveLevel() >= WARNING`. Mutación: borrar el bucle de `setLevel`.
- **CA-SB-3:** para 100 % de ramas de `except (AttributeError, TypeError)`: excepción con `__setattr__` que lanza; se relanza la misma instancia sin `fallback_codes`.
- **README (S5):** solo agregar sección; no tocar filas ni fragmentos fijados (`test_rt_docs_y_consistencia.py:82-87,110-111`, `test_fdg_docs.py:65-72`). **No cambiar la firma de `FundamentalsProvider.fetch`.**

## 16.3 Fases finales (puerta común: suite 4738+N passed / 4 skipped; collect ⊇ HEAD; preservación 16.5; NetworkGuard; `-W error` en archivos nuevos; 100 % de lo nuevo por cobertura de diff; módulos de 16.0 sin bajar; PYTHONHASHSEED 0..9 y orden inverso al cierre de cada fase)
| Fase | Alcance | CA/CS | ≈ nodos | Edición de tests |
|---|---|---|---|---|
| S0 | snapshot Iter-1 (CA-SB-21) | — | 0 | — |
| S1 | subclases, `fmp_provider` premium anual, `fundamentals.fallback_codes`, D-SB-2, D-SB-3 (solo `_run_fund_card`), test BL-13 | CA-SB-1,2,3,4,6; 5 (fondo); CS-SB-3, 6 (unidad) | 35 | 0–1 de Iter-1 |
| S2 | `finnhub_client` extras + reintento BRK; `market_data` extras/forma con punto | CA-SB-7,8; CS-SB-2,4 | 35 | 0 |
| S3 | `basic_card.py` puro + textos 5.2 | CA-SB-9,10 (pura),20; CS-SB-1,9 | 35 | 0 |
| S4a | D-SB-1 (`_is_fund` sin `market_data`, servicio efímero, 3 entradas), sink por B1-D | CA-SB-16 | 20 | 3 de Iter-1 |
| S4b | `_run_basic_card`, T1–T3, CA-SB-5 (ficha) | CA-SB-5,10 (handler),11–15; CS-SB-3,5,6,8 | 40 | 0 |
| S4c | resolución por forma, `NO_MATCHES_SEARCH_LIMITED_MSG`, T4, log `form` | CA-SB-12b,17,17b,18; CS-SB-3,7 | 25 | 0 |
| S5 | `/avanzado` (D-SB-9), README, cierre | CA-SB-19; manual 21,22; CS-SB-6 | 15 | 0 |
Colecta final esperada 4862–4972; sospechoso <4822 o >5042; passed = colecta − 4; tolerancia ±40 % por fase. Meta-test `tests/test_traceability_sb.py`: `NAME_RE = ^test_sb_(ca|cs)(\d+)(?=_|$)`, `CA_AUTO = tuple(range(1,21))` (+ 12b/17b como sufijos de 12/17), `CS_AUTO = tuple(range(1,10))`, CA manual (21, 22); mismos 4 controles que el de rt; `IDS_POR_FASE`: S1:(1,2,3,4,5,6 / 3,6) S2:(7,8 / 2,4) S3:(9,10,20 / 1,9) S4a:(16) S4b:(5,10,11,12,13,14,15 / 3,5,6,8) S4c:(17,18 / 3,7) S5:(19 / 6).

## 16.4 Preservación y estabilidad
`git diff --exit-code 0840940 -- tests ':(exclude)tests/test_rt_*.py' ':(exclude)tests/rt_helpers.py' ':(exclude)tests/test_traceability_rt.py' ':(exclude)tests/test_sb_*.py' ':(exclude)tests/test_traceability_sb.py'` debe salir 0; `comm -23 head_ids.txt after.txt` vacío. PYTHONHASHSEED 0..9 sobre la suite completa; orden inverso con un `rev_plugin` en el scratchpad; `-W error` sobre `tests/test_sb_*.py tests/test_traceability_sb.py` x3. Flaky = 0 (sin `sleep` real).

## 16.5 Mutaciones
M-SB-1..12 válidas (objetivos precisados en el informe de QA: M-1 → CA-SB-11/13 + `test_sb_cs6_*` en `handle_text`, `_run_analysis` y `/avanzado`; M-2 → CA-SB-16 ×3; M-3 → CA-SB-4; M-4/5 → CA-SB-9; M-6 → CA-SB-8 con `c>0` y `t` viejo, 1 sola petición; M-7 → CA-SB-7 igualdad exacta; M-8 → CA-SB-20/CS-SB-9 con `monkeypatch.setenv`; M-9 → CA-SB-15/CS-SB-5; M-10 → CA-SB-5 `record.exc_info is None`; M-11 → CA-SB-17; M-12 → CA-SB-12). Nuevas: **M-SB-13** T2 con ficha `sin_estados` cuando `statements_ok=True` → CA-SB-12b · **M-SB-14** `fmp_provider` captura `FMPError` base → CA-SB-2 + test de HEAD `test_fdg_ca17_control_negativo…` · **M-SB-15** `FundamentalsService.get` relanza una excepción nueva → CA-SB-3 (`is`) · **M-SB-16** `_remember` no refresca TTL/evicta mal → CA-SB-4 · **M-SB-17** `extras` acepta bool/NaN/inf, >8 claves o claves fuera de lista → CA-SB-7/CS-SB-2 · **M-SB-18** `country`/`currency` sin regex (`"tw"`, `"TWD "`) → CS-SB-1 · **M-SB-19** BRK: profile2/metric siguen con guion tras reintento exitoso → CA-SB-8 · **M-SB-20** 401/403/402 genérico interceptado como premium → CA-SB-14 · **M-SB-21** `Resolution.source` queda `None` en la rama de forma → CA-SB-17/18 · **M-SB-22** T4 consume 2 tokens → CS-SB-8 · **M-SB-23** ficha muestra PER ≤ 0 con ratios activos → CA-SB-20 · **M-SB-24** ADR no-USD sin aclaración de moneda → CA-SB-9 · **M-SB-25** sin `market_data`, T1 llama a FMP otra vez tras el fallo → CA-SB-15.

## 16.6 Fixtures sintéticos (sin red ni capturas; estilo `fh_routes`/`fresh()` de `test_rt_ficha_handler.py`)
`profile2` normal (`ZZSB`, USD, NL, cap 1000.0), ADR (`TWD`/`TW`), hostil (`*_`[\‮`, industria de 500 caracteres con `\n`/`\x00`, `country` `"tw"`/`"TWN"`, `currency` `"usd"`/`"TWD "`, tipos bool/num), vacío y solo-país; `metric` normal (con `peTTM`…`dividendYieldIndicatedAnnual` y una clave no listada), borde (beta negativa, `peTTM` ≤0/NaN/Infinity vía `content=b'…'`, bool, cadenas, `52WeekLow > 52WeekHigh`, >8 claves); `quote` normal, `c=0`/`t=0`, stale (`t=0`, `t=now-9d`), `c` bool/str, `[]`; BRK: ruta por `params.symbol`, `BRK-B`→`c=0`, `BRK.B`→válido; FMP crudos `/stable/quote` y `/stable/profile` más 402 premium (cuerpo "special endpoint"/símbolo) y 429 **separados** del 402 genérico "Payment Required"; `FundamentalsService` falso que lanza `FMPSymbolPremiumError`/`FMPQuotaError`. Cada test con estados verifica además Markdown sin `BadRequest` y `caplog` sin key/UA/URL/consulta/texto de red.

## 16.7 Prueba manual en el VPS (tras autorizar deploy; combos: (a) key + búsqueda `off` [prod actual], (b) key + búsqueda activa, (c) sin `FINNHUB_API_KEY`; todo "esperado" es hipótesis)
SMH (igual en a/b/c; en c respaldo FMP o `FUND_NO_DATA_MSG`; nunca "plan gratuito"); TSM y ASML (a/b: ficha `· ficha básica` con aviso `sin_estados`, precio/rango/beta/país/industria si hay perfil, cap N/D si la moneda no es USD, sin Valor Justo ni botones; en c: `BASIC_NO_DATA_MSG`; anotar si el perfil informa TWD o USD); CLPT (análisis completo con N/D; si sale ficha = defecto B4); BRK-B (análisis completo; ≤1 petición extra); un OTC (p. ej. NSRGY: a: ficha `sin_busqueda` si Finnhub da precio, si no `BASIC_NO_DATA_MSG`); ZZZZQQ (jamás ficha con datos); un ETF extranjero (IWDA/VWCE: `NO_MATCHES_*` o `BASIC_NO_DATA_MSG`). En todos: 1 mensaje por consulta, sin `xp:`, sin "FMP" fuera de `(fuente: …)`, sin "plan gratuito"; `docker logs` sin key/UA/texto de red. Verificar también con un nombre hostil real (BL-sec-5).

## 16.8 Preguntas para el architect (resolver en la consolidación)
(1) B1: (A) o (D) — recomendado (D). (2) B2/B7: ¿premium/cupo con Finnhub vacío válido = `none` + `NO_MATCHES_US_MSG` (propuesto)?; ¿origen de `_kinds` guardado aparte para no tocar `test_rt_ca17…`? (3) B4: ¿T2 con estados completos y sin precio/perfil queda con el legacy (propuesto) o con un aviso propio? (4) B3: ¿OK `build_basic_card(ticker, name, snapshot, industry_sic, reason)`? (5) moneda de ADR: texto "moneda del perfil … no confirmada" vs suprimir etiqueta. (6) con `FMPQuotaError` en la búsqueda, T4 vuelve a golpear FMP (≤2 llamadas inútiles): ¿aceptar o solo Finnhub? (7) un 402 genérico en `/search-symbol` sigue mostrando `str(exc)` ("FMP respondió con un error (402)…"): ¿ampliar alcance o dejar? (8) ¿S0 (snapshot de Iter-1) en lugar de exigir el commit previo?

**Estado QA:** bloqueantes B1..B8 (todos de texto) y menores arriba; sin cambio de arquitectura.

---

# Sección 17 — Consolidación y SCOPE FREEZE (Iter-2)  [PREVALECE sobre 16, 15 y 0–14]

Cierre del Momento 1 del pipeline BMAD. Consolida 0–14 (architect), 15 (security) y 16 (QA). No hay cambio de arquitectura: solo se fija qué texto está vigente. Desde esta sección no se reabre ninguna decisión.

## 17.1 Respuestas a las 8 preguntas de 16.8

| # | Pregunta | Respuesta |
|---|---|---|
| 1 | B1: ¿(A) o (D)? | **(D).** La firma de `fetch_and_analyze_parts` NO cambia. `_run_analysis` pasa como `explain_context_sink` una instancia de `class _AnalysisSink(dict)` con atributo `market: dict`. La función puebla `getattr(explain_context_sink, "market", None)` solo si existe. El sink vacío sigue siendo falsy, así que `if gemini_config.enabled and explain_context_sink` (`query_handler.py:1295`) queda igual. Tests de HEAD modificables: 0. El texto "keyword-only `market_sink`" de D-SB-10 queda derogado. |
| 2a | Premium/cupo con Finnhub vacío válido | **Sí:** `Resolution("none", (), None, None, (NOTE_FINNHUB_EMPTY,))` con `NO_MATCHES_US_MSG`, sin `NOTE_FMP_LIMITADO`. Vale para cualquier forma (TICKER, NAME, INVALID). |
| 2b | Origen de `_kinds` | **Guardado aparte.** `_kinds` sigue siendo la tupla de 3 elementos de HEAD/Iter-1. Se agrega `self._kind_origin: dict[str, str]` (`"sec"`, `"finnhub"`, ...), mantenido en sincronía en todos los sitios donde `_kinds` se borra, expira o evicta (`del`, `pop`, `popitem`, expiración). `test_rt_ca17_resolve_puebla_la_cache_con_fondos_de_finnhub` NO se edita. |
| 3 | T2 con estados completos y sin precio o perfil | **Mensaje legacy tal cual** (BL-S2-1), sin aviso propio. |
| 4 | Firma de `build_basic_card` | **OK:** `build_basic_card(ticker, name, snapshot, industry_sic, reason)` (contrato en 17.2). |
| 5 | Moneda de ADR | **Texto aclaratorio** "moneda del perfil: XXX, no confirmada para la cotización". No se suprime la etiqueta. |
| 6 | T4 con `FMPQuotaError` en la búsqueda | **Aceptar** las ≤2 llamadas a FMP del respaldo (acotadas por el limitador; un 429 falla rápido). Cualquier `FMPError` dentro de la ficha T4 degrada ese bloque a N/D y nunca muestra `str(exc)`. Sin datos, `BASIC_NO_DATA_MSG`. Queda como BL-sec-2. |
| 7 | 402 genérico de `/search-symbol` | **Fuera de alcance.** Cambiarlo toca `fmp_client` y arriesga el test de HEAD `test_fdg_ca17_control_negativo…`. Conserva `str(exc)` de HEAD, que no dice "plan gratuito". Pasa a **BL-S2-9**. |
| 8 | S0 en lugar de exigir el commit previo | **S0.** El commit de Iter-1 queda como recomendación operativa, no como puerta. |

## 17.2 Texto vigente por tema (resuelve contradicciones)

**Constructor de `Resolution` y "no concluyente" (D-SB-5; vigente 16.1-B2 y B1 de 15.2)**
- Constructor real: `Resolution("resolved", (Candidate(symbol, None, "unknown", "form"),), "form", notes=(NOTE_FMP_LIMITADO,))`. Candidatos como tupla; `source` posicional.
- `Resolution.source` admite el valor `form`. No existe "conjunto cerrado". CA-SB-18 fija la línea de log `resolver shape=%s source=%s status=%s n=%d` con `source=form`.
- "Finnhub no concluyente" := `NOTE_FINNHUB_EMPTY not in notes`. Búsqueda apagada o sin key (sin notas) y caído (`NOTE_FINNHUB_DOWN`) son no concluyentes. "Sin resultado válido" se elimina.
- Árbol cuando FMP lanza `FMPSymbolPremiumError` o `FMPQuotaError`, en este orden:
  1. `NOTE_FINNHUB_EMPTY in notes` → `none` + `NO_MATCHES_US_MSG`, `notes=(NOTE_FINNHUB_EMPTY,)`.
  2. Forma TICKER, sin hit SEC → `resolved unknown form` (T4).
  3. Forma NAME o INVALID → `none` + `NOTE_FMP_LIMITADO` + `NO_MATCHES_SEARCH_LIMITED_MSG`, sin `parse_mode`.
- Precedencia de notas: `NOTE_FINNHUB_DOWN` + `NOTE_FMP_LIMITADO` → gana `NOTE_FMP_LIMITADO`.
- Cualquier otro `FMPError` (402 genérico, 401/403, timeout) conserva `status="error"` + `str(exc)`.
- D-SB-2 (`_remember`): la SEC no es pisada por otro origen; la SEC sí pisa a Finnhub; el mismo origen refresca el TTL.

**Textos fijos finales (5.2 + reemplazos de 15)**
- `BASIC_NOTICE_SIN_ESTADOS`: "No pude hacer el análisis completo de {ticker}: con las fuentes gratuitas que uso no logré obtener estados financieros completos y utilizables para este símbolo (puede ser una empresa reciente, extranjera o de un tipo que mi análisis todavía no lee; no significa que no existan). Por eso no calculo Valor Justo, ratios propios ni pilares. Arriba solo van datos de mercado."
- `BASIC_NOTICE_TEMPORAL`: igual que 5.2.
- `BASIC_NOTICE_SIN_BUSQUEDA`: "No pude confirmar {ticker} con una búsqueda por nombre (las fuentes de búsqueda no respondieron o no lo cubren), así que te muestro lo que hay con el ticker tal cual lo escribiste. Verificá que el nombre de arriba sea el de la empresa que buscabas (si no aparece nombre, no pude confirmarlo); si no lo es, probá con otro ticker. Sin estados financieros no calculo Valor Justo, ratios propios ni pilares."
- `BASIC_DISCLAIMER`, `BASIC_NO_DATA_MSG`, `NO_MATCHES_SEARCH_LIMITED_MSG`: igual que 5.2.
- `QUOTA_MSG`: "Se agotó el límite de uso de una de las fuentes gratuitas de respaldo. Probá de nuevo más tarde."
- `ADV_NO_FMP_COVERAGE_MSG`: "No pude traer los estados financieros de {ticker} con las fuentes gratuitas disponibles, así que no hago el análisis avanzado. Podés mandarme solo el ticker para ver los datos de mercado que haya."
- Los mensajes "no datos" y `NO_MATCHES_*` van sin `parse_mode`; la ficha con datos va con `parse_mode="Markdown"`.
- Ningún texto contiene "plan gratuito" ni "FMP" fuera de `(fuente: ...)`. Si un carácter se corrompe, usar escapes `\uXXXX`.

**Contrato de `build_basic_card` (vigente 16.1-B3 + 15.2-B4 + 16.2)**
- Firma: `build_basic_card(ticker, name, snapshot, industry_sic, reason) -> BasicCard` (dataclass congelada con `text` y `has_data`). `reason` ∈ {`"sin_estados"`, `"temporal"`, `"sin_busqueda"`}.
- `snapshot` es un `MarketSnapshot` con bloques `.source/.data`. Se leen `snapshot.quote.data`, `snapshot.profile.data` y `snapshot.metrics.data`, NO el perfil compuesto. Sin `market_data` o con el servicio efímero, el handler arma el snapshot con `Block(name, SOURCE_FMP, dict_crudo)`.
- `industry_sic` sale de `market_data.compose`. Prioridad: SIC si hay; si no, `industry` del perfil; si faltan ambos, sin línea.
- `has_data` := hay precio, rango válido o beta. Un perfil solo con nombre NO cuenta. Si es `False`, `text = BASIC_NO_DATA_MSG` y el handler envía sin `parse_mode`.
- Allowlist con `source == "finnhub"` y con `"fmp"`: `currency` por `re.fullmatch(r"[A-Z]{3}", x, re.ASCII)`; `country` `[A-Z]{2}`; `industry` = `_clean_text(x)[:60].rstrip()` y luego `sanitize_third_party_name`; `companyName` por `sanitize_third_party_name`; todo lo demás se descarta.
- Moneda: `USD` → prefijo `US$`; otro código → `Precio: {p:,.2f} (moneda del perfil: XXX, no confirmada para la cotización)`, sin prefijo; sin dato → `(moneda no informada)`. El rango hereda la misma etiqueta. Nunca se asume USD, mezcla ni convierte.
- Capitalización: solo si `currency == "USD"` (cualquier fuente), finita y > 0; si no, `Capitalización: N/D`.
- Rango solo con ambos extremos y `low <= high`; beta negativa válida; `None`/`c=0`/`inf`/`NaN`/`bool`/`str` → N/D, nunca `$0.00`.
- Ratios: `BASIC_RATIOS_ENABLED = False` (constante de código, nunca del entorno). Con `True`, PER solo si es finito y > 0, el resto solo si son finitos; sin veredicto.
- Sin línea de transparencia ni `ai_rewrite` (15.3-M4).

**Disparadores T1 a T4 (vigente 5.1 + 16.1-B4/B5/B6)**
- **Sink (B1-D):** `_run_analysis` crea el `_AnalysisSink` en cada invocación (nunca a nivel de módulo, en `user_data` ni en `explanation_store`; M7). `fetch_and_analyze_parts` puebla `market` de forma incremental: `quote` antes de pedir `profile`, y `quote`/`profile`/`snapshot` ANTES de `fundamentals_service.get`. Claves: `quote`, `profile`, `snapshot` (si hay quote o profile), `statements_ok` (income, balance y cash no vacíos), `abort_reason`, `fallback_codes`.
  - `abort_reason`: `"sin_estados"` si `not statements_ok`; `"sin_mercado"` si `statements_ok` y falta quote o profile; `None` sin aborto.
  - `fallback_codes` = `fundamentals_result.fallback_codes` en el aborto y `getattr(exc, "fallback_codes", ())` en excepción.
- **T1:** `FMPSymbolPremiumError` desde `fetch_and_analyze_parts` (en la práctica `get_quote`/`get_profile` sin `market_data`; desde la cadena solo con un `FundamentalsService` inyectado). Motivo `sin_estados`, decidido por TIPO de excepción y no por códigos. Con `has_data` → ficha; si no, o con el sink vacío → `BASIC_NO_DATA_MSG`.
- **T2:** sin excepción, aborto. Solo con `abort_reason == "sin_estados"` y `has_data`: ficha, motivo `temporal` si `fallback_codes ∩ (TRANSIENT_CODES ∪ {"cache_antiguo"}) ≠ ∅`, si no `sin_estados`. Con `"sin_mercado"` (incluye estados completos y profile N/D) o sin datos: mensaje legacy "No pude obtener suficientes datos..." con su transparencia y paso por `ai_rewrite`, como HEAD.
- **T3:** `FMPQuotaError`. Con `has_data` → ficha `temporal`; si no → `QUOTA_MSG`.
- **T4:** `Resolution.source == "form"`. `handle_text` llama `_run_basic_card(..., "sin_busqueda")` sin escenario ni ventana. Se piden quote, profile y metrics con `extras=True`; sin `market_data`, servicio efímero de D-SB-1. Sin datos → `BASIC_NO_DATA_MSG`.
- Orden de `except`: `FMPSymbolPremiumError`/`FMPQuotaError` ANTES de `(FMPError, TreasuryError)` en `query_handler.py:~1265` y `advanced_command.py:~575`. 401/403, timeout, 402 genérico y `TreasuryError` conservan `str(exc)` de HEAD. Los `raise` de las subclases llevan `from None` (M6).

**Reintento BRK (D-SB-6; vigente 16.2 con M3)**
- Condición: la 1.ª consulta daría `sin_dato` (payload no dict, o `c` ausente o ≤ 0). Sin reintento ante `c>0` con `t` viejo, `FinnhubError`, `limite_de_tasa`, `finnhub_rechazado`, `circuito_abierto` ni `presupuesto_agotado`.
- Regex: `re.fullmatch(r"[A-Z]{1,5}-[A-Z]", sym, re.ASCII)` tras `_valid_symbol`. Máximo 1 petición extra, solo en el miss.
- Símbolo: `get_quote` agrega la clave `symbol` (forma con punto) al dict de datos SOLO si el reintento acierta; el camino normal queda idéntico a HEAD. `MarketDataService.fetch` la usa para `profile2` y `metric`.
- Test `BP-L` → `BP.L`: moneda de profile2 y cap N/D si no es USD.

**Cotas por mensaje (CA-SB-15; 16.2)**
- T1 a T3: 0 peticiones adicionales a Finnhub y FMP más allá del análisis que falló.
- T4: ≤3 a Finnhub (≤4 si dispara BRK) y ≤2 a FMP, ADEMÁS de la búsqueda `/search-symbol` que ya falló.
- Exactamente 1 token del limitador por mensaje.
- 0 Gemini, `ai_rewrite`, `ExplanationContext` ni teclado `xp:` en la ficha y los mensajes nuevos (el mensaje legacy de T2 sigue por la rama de HEAD; M4).

**Logs (CS-SB-3)**
- `logger.error("... %s %s", type(exc).__name__, sanitize_for_log(ticker))`, sin `exc_info` ni `logger.exception`, en `_run_fund_card` y `_run_basic_card`.
- `caplog` sin key, User-Agent, URL, consulta ni texto de red.
- El log del resolver admite `source=form`.
- `configure_logging()` deja httpx, httpcore y telegram en nivel efectivo ≥ WARNING (BL-13).

**`/avanzado` (D-SB-9):** solo se interceptan las dos subclases, con `ADV_NO_FMP_COVERAGE_MSG`. `NOT_FOUND_MSG` y `NOT_APPLICABLE_MSG` no cambian.

## 17.3 Lista final de criterios (coherente con el meta-test)

| Tipo | IDs |
|---|---|
| CA AUTO | **CA-SB-1 a 20**, más **12b** y **17b** (sufijos de 12 y 17: `test_sb_ca12b_*`, `test_sb_ca17b_*`; el regex `^test_sb_(ca\|cs)(\d+)(?=_\|$)` los captura como 12 y 17) |
| CS AUTO | **CS-SB-1 a 9** |
| CA manual | **CA-SB-21** (regresión, preservación, hash seed, orden inverso, `-W error`, cobertura de diff, snapshot S0) y **CA-SB-22** (README y `.env.example`) |
| Backlog (sin ID de test) | BL-S2-1 a 9, BL-sec-1 a 5, BL-1..5, BL-9..11 y BL-16 de Iter-1 |

Contenido vigente de los CA modificados:
- **CA-SB-5:** `_run_fund_card` en S1; `_run_basic_card` en S4b.
- **CA-SB-10:** parte pura en S3; parte handler en S4b.
- **CA-SB-11:** por tipo de excepción (B6).
- **CA-SB-12:** `sin_estados` con datos → ficha; sin datos o `sin_mercado` → legacy idéntico.
- **CA-SB-12b:** estados completos más profile N/D → legacy y NO aparece `BASIC_NOTICE_SIN_ESTADOS`.
- **CA-SB-15:** T1 a T3 en S4b, T4 en S4c (prefijo común `test_sb_ca15_`).
- **CA-SB-17:** árbol de 17.2.
- **CA-SB-17b:** INVALID más premium o cupo → `NO_MATCHES_SEARCH_LIMITED_MSG`, sin `str(exc)`.
- **CA-SB-9:** incluye un caso FMP no-USD con cap N/D y un caso `TWD`.
- **CA-SB-8:** incluye `BP-L`.
- **CA-SB-3:** incluye `__setattr__` que lanza para cubrir las ramas.
- **CA-SB-6:** mecánica de 16.2.

Dos ajustes respecto de la tabla 16.3: **12b pasa de S4c a S4b** (es lógica de T2) y **CS-SB-5 y CS-SB-8** se prueban en S4b (T1 a T3) y se re-verifican en S4c (T4).

`IDS_POR_FASE` (CA / CS):
- S1: 1,2,3,4,5,6 / 3,6
- S2: 7,8 / 2,4
- S3: 9,10,20 / 1,9
- S4a: 16
- S4b: 5,10,11,12,12b,13,14,15 / 3,5,6,8
- S4c: 17,17b,18 / 3,7
- S5: 19 / 6

Los controles son los 4 del meta-test de `rt`.

## 17.4 Fases finales

Puerta común a toda fase (sección 16.3 completa): suite 4738+N passed y 4 skipped; collect ⊇ HEAD (`comm -23` vacío); preservación 16.4; NetworkGuard y `-W error` en archivos nuevos; 100 % de lo nuevo por cobertura de diff; módulos al 100 % sin bajar (incluido `fmp_client`); PYTHONHASHSEED 0 a 9 y orden inverso al cierre de cada fase; colecta final esperada 4862–4972 (sospechoso < 4822 o > 5042; tolerancia ±40 % por fase); sin commit, push ni deploy.

| Fase | Alcance | CA / CS | ≈ nodos | Tests de Iter-1 a editar |
|---|---|---|---|---|
| S0 | `git diff HEAD > $SCRATCH/iter1.patch` y `git ls-files -o --exclude-standard \| xargs shasum > $SCRATCH/iter1.untracked.sha`; los chequeos de CA-SB-21 y 22 se hacen contra ese snapshot | — | 0 | — |
| S1 | Subclases de `FMPError` con `from None`; premium anual en `fmp_provider`; `fundamentals.fallback_codes`; D-SB-2 con `_kind_origin`; `logger.error` en `_run_fund_card`; test BL-13 | CA 1,2,3,4,5 (fondo),6; CS 3,6 (unidad) | 35 | **0** |
| S2 | `finnhub_client` extras y reintento BRK; `market_data` extras y forma con punto | CA 7,8; CS 2,4 | 35 | 0 |
| S3 | `basic_card.py` puro y textos 17.2 | CA 9,10 (pura),20; CS 1,9 | 35 | 0 |
| S4a | D-SB-1 (`_is_fund` sin `market_data`, servicio efímero, 3 entradas); `_AnalysisSink` | CA 16 | 20 | **3** (reformulaciones legítimas) |
| S4b | `_run_basic_card`, T1 a T3, interceptación de subclases | CA 5,10 (handler),11,12,12b,13,14,15; CS 3,5,6,8 | 40 | 0 |
| S4c | Resolución por forma, `NO_MATCHES_SEARCH_LIMITED_MSG`, T4, log `form` | CA 17,17b,18,15 (T4); CS 3,5,7,8 | 25 | 0 |
| S5 | `/avanzado` (D-SB-9), README (solo agregar sección; sin tocar fragmentos fijados en `test_rt_docs_y_consistencia.py:82-87,110-111` ni `test_fdg_docs.py:65-72`), cierre manual | CA 19; manual 21,22; CS 6 | 15 | 0 |

**Tests de Iter-1 a editar** (lista cerrada, 3 de los 4 de QA B7; 0 de HEAD):
- **Reformulaciones legítimas (3):** D-SB-1 cambia deliberadamente CA-RT-15 sin `market_data`. Se editan solo las aserciones que fijan el comportamiento viejo, sin cambiar el nodeid.
  1. `test_rt_ficha_handler.py::test_rt_ca15_sin_resolver_o_sin_market_data_el_flujo_actual_es_identico[sin_market_data]` (el caso `[sin_resolver]` no se toca).
  2. `test_rt_handler_flujo.py::test_rt_ca6_exacta_unica_y_fondo`.
  3. `test_rt_handler_flujo.py::test_rt_ca6_un_fondo_resuelto_sigue_el_flujo_normal_en_r3b`.
- **Evitable, ahora evitado (1):** `test_rt_resolver.py::test_rt_ca17_resolve_puebla_la_cache_con_fondos_de_finnhub` NO se edita (origen en `_kind_origin`).
- Cada edición se reporta con motivo. Cualquier otro test en rojo → el implementer se detiene y reporta id y diff mínimo; el architect emite spec patch.

## 17.5 Constantes y textos congelados, backlog y NO VERIFICADO

**Congelado:** `BASIC_RATIOS_ENABLED = False`; `FMPSymbolPremiumError`, `FMPQuotaError`, `NOTE_FMP_LIMITADO`, `Resolution.source = "form"`; los textos de 17.2 (no se alteran palabras sin spec patch); `ADV_NO_FMP_COVERAGE_MSG` solo para las dos subclases.

**Backlog**
- BL-S2-1 ficha con datos de la SEC cuando hay estados pero falta el precio · BL-S2-2 EDGAR solo-anual · BL-S2-3 `NOT_APPLICABLE_MSG` engañoso de `/avanzado` (exige modificar 2 tests de HEAD y revisar `test_fdg_f2b_ca28_integracion.py:338`) · BL-S2-4 parser 20-F/IFRS · BL-S2-5 mini-valoración con pares (tras H-SB-1) · BL-S2-6 `series.annual.netMargin` y `salesPerShare` · BL-S2-7 nombre desde `company_tickers.json` o `submissions` · BL-S2-8 fuente gratuita fuera de EEUU y OTC · **BL-S2-9 (nuevo)** 402 genérico de `/search-symbol` con `str(exc)`.
- BL-sec-1 401/403 muestran "Revisa la configuración del bot" · BL-sec-2 ≤2 llamadas FMP de fallback para un ticker inexistente (incluye las de T4 con 429) · BL-sec-3 SEC caída más cuota FMP agotada da ficha en vez de análisis · BL-sec-4 URL clicable dentro de un nombre de tercero · BL-sec-5 verificar parseo real de Telegram con nombre hostil.
- BL-1..5, BL-9..11 y BL-16 de Iter-1 siguen abiertos.

**NO VERIFICADO restante:** nombres y escala de los ratios de `/stock/metric`; `/quote` con `c=0` para símbolo desconocido y cobertura de OTC o extranjeras; `country` y `currency` de profile2 para ADRs; Finnhub usando `BRK.B` (D-SB-6 lo resuelve igual); cobertura gratuita de FMP para TSM, ASML, SAP, NVO y BABA; IBIT/GBTC en `company_tickers.json`; qué bancos, aseguradoras o REIT rechaza hoy EDGAR; `submissions.name`; parseo de Telegram con nombre hostil; todo "esperado" de la prueba manual del VPS (16.7) es hipótesis.

## 17.6 Pendientes de la usuaria

| Pendiente | Tratamiento |
|---|---|
| Commit de Iter-1 | Recomendado, NO puerta. S0 captura el snapshot. El implementer no commitea. |
| H-SB-1 (captura de `/stock/metric` con AAPL, TSM, CLPT y SMH, más profile2 de TSM) | No bloquea. Ratios apagados. La captura habilita un spec patch Iter-3 que fija `RATIO_KEYS` y `BASIC_RATIOS_ENABLED`. |
| H-RT-1 y H-RT-2 (Iter-1) | No bloquean. El VPS sigue con `INVESTBOT_FINNHUB_SEARCH=off`, caso que la resolución por forma mejora. El reintento BRK es auto-verificante. |
| Autorizar commit, push y deploy | Sin autorización explícita no se hace nada de esto. Tras el deploy, prueba manual de 16.7 en los combos (a) key y búsqueda `off`, (b) key y búsqueda activa, (c) sin key. |

## 17.7 SCOPE FREEZE

**Declaración.** Desde este punto el alcance de Iter-2 queda congelado. Precedencia: **17 > 16 > 15 > 0–14** (la sección 14 de la usuaria sigue vigente como decisión cerrada: Q1 SÍ, Q2 SÍ con ratios apagados, Q3 SÍ, Q4 NO). Todo lo que no esté en 17.2 a 17.4 es backlog.

**Regla 3.** Todo hallazgo nuevo se trata así:
- Test de HEAD en rojo → STOP; el implementer reporta id y diff mínimo; el architect emite spec patch.
- Criterio que falle 3 veces → escalar al architect, que emite spec patch Iter-N+1.
- Si ya está en Iter-3 → STOP y escalar a la usuaria.
- Idea fuera de alcance → backlog, no código.

## Handoff → implementer

### Specs producidas
`SDD_sin_parte_gratuita_iter2.md` completa (0–14, 15 security, 16 QA, 17 consolidación). Continúa `SDD_resolver_ticker_gratuito.md`.

### Criterios de aceptación base
CA-SB-1 a 20 más 12b y 17b (AUTO), CA-SB-21 y 22 (manual), CS-SB-1 a 9 (AUTO), fases S0 a S5 con S4a, S4b y S4c (17.4), mutaciones M-SB-1 a 25 (8 y 16.5), `tests/test_traceability_sb.py` con `IDS_POR_FASE` de 17.3.

### Decisiones de diseño tomadas (no se reabren)
1. **B1-D:** la firma de `fetch_and_analyze_parts` no cambia. `_AnalysisSink(dict)` con atributo `market`, creado por invocación y poblado de forma incremental. 0 tests de HEAD tocados.
2. **Origen de `_kinds`:** en `_kind_origin`, no en una tupla de 4; `test_rt_ca17…` no se edita; el dict se mantiene sincronizado con TTL y LRU.
3. **Subclases de `FMPError`:** `str(exc)` idéntico a HEAD, `from None`, interceptadas antes del `except` genérico en `query_handler` y `advanced_command`. 401/403, timeout, 402 genérico y `TreasuryError` no cambian.
4. **Resolución por forma:** árbol de 17.2; Finnhub vacío válido gana con `NO_MATCHES_US_MSG`; NAME e INVALID van a `NO_MATCHES_SEARCH_LIMITED_MSG`.
5. **T1 a T4:** motivo de T1 y T3 por tipo de excepción; T2 por `abort_reason == "sin_estados"` y `fallback_codes` (incluido `cache_antiguo`); estados completos con falta de quote o profile → legacy. Sin datos: T1 y T4 `BASIC_NO_DATA_MSG`, T2 legacy, T3 `QUOTA_MSG`.
6. **`build_basic_card`:** firma y reglas de 17.2; lee bloques crudos, allowlist para ambos orígenes, cap N/D si la moneda no es USD, nunca asume USD.
7. **BRK:** `fullmatch`, solo ante `sin_dato`, ≤1 petición extra, `symbol` en el dict solo si acierta.
8. **Cero Gemini, `ai_rewrite`, `ExplanationContext` ni teclado** en lo nuevo; 1 token por mensaje.
9. **Ratios apagados** por constante de código hasta la captura H-SB-1.
10. **Tests de Iter-1 editables:** exactamente los 3 de 17.4, solo en S4a. Ninguno de HEAD.
11. **Sin commit, push ni deploy sin autorización.** `ai_rewrite.py`, `gemini_client.py`, `requirements*`, `Dockerfile`, `docker-compose*` y `.env.example` sin diff nuevo contra el snapshot de S0.
