"""S2 de SDD_sin_parte_gratuita_iter2.md: extras en `get_profile2`/`get_metric`
(CA-SB-7, CS-SB-2) y reintento BRK en `get_quote` (CA-SB-8, CS-SB-4).

Fixtures SINTETICOS; `net_guard` autouse activo; sin red real.
Todo texto constante usa escapes `\\uXXXX` donde aplica.
"""

from __future__ import annotations

import httpx
import pytest

from investbot import finnhub_client as fh
from investbot import market_data as md

from .fdg_f2a_helpers import KEY, WALL0, Clock, Recorder, metric, profile, quote
from .test_fdg_f2a_market_data import FRED_KEY, Router, obs

# ---------------------------------------------------------------------------
# Helpers locales
# ---------------------------------------------------------------------------


def make_client(handler) -> tuple[httpx.AsyncClient, Clock]:
    clock = Clock()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fh.install_gate(http, now=clock.now, sleep=clock.sleep, wall=clock.wall)
    return http, clock


async def call_quote(handler, symbol="SYNT"):
    http, _ = make_client(handler)
    try:
        return await fh.get_quote(http, KEY, symbol)
    finally:
        await http.aclose()


async def call_profile2(handler, symbol="SYNT", **kwargs):
    http, _ = make_client(handler)
    try:
        return await fh.get_profile2(http, KEY, symbol, **kwargs)
    finally:
        await http.aclose()


async def call_metric(handler, symbol="SYNT", **kwargs):
    http, _ = make_client(handler)
    try:
        return await fh.get_metric(http, KEY, symbol, **kwargs)
    finally:
        await http.aclose()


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


def _ok_resp(sym_param=None, c=187.5):
    """Respuesta OK de /quote con c>0 y timestamp reciente."""
    t_ok = WALL0 - 60
    return httpx.Response(200, json={"c": c, "t": t_ok})


# ---------------------------------------------------------------------------
# CA-SB-7: extras en get_profile2 y get_metric
# ---------------------------------------------------------------------------


async def test_sb_ca7_profile2_sin_extras_no_lleva_country_ni_industry():
    r = Recorder()
    reply = await call_profile2(r)
    assert reply.data is not None
    assert "country" not in reply.data
    assert "industry" not in reply.data
    assert len(r.requests) == 1


async def test_sb_ca7_profile2_extras_true_agrega_country_e_industry():
    # fdg_f2a_helpers.profile() devuelve country="US" y finnhubIndustry="CANARIO_FH"
    r = Recorder()
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None
    assert reply.data.get("country") == "US"
    assert "industry" in reply.data
    assert reply.data["industry"] != ""
    assert len(r.requests) == 1  # sin peticion adicional


async def test_sb_ca7_profile2_extras_no_hace_peticion_adicional():
    r = Recorder()
    await call_profile2(r, extras=True)
    assert len(r.requests) == 1


async def test_sb_ca7_profile2_country_tres_letras_se_omite():
    # "USA" (3 letras) no pasa re.fullmatch(r"[A-Z]{2}", ...)
    r = Recorder(httpx.Response(200, json=profile(country="USA")))
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None and "country" not in reply.data


async def test_sb_ca7_profile2_country_minusculas_se_omite():
    r = Recorder(httpx.Response(200, json=profile(country="us")))
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None and "country" not in reply.data


async def test_sb_ca7_profile2_country_no_string_se_omite():
    r = Recorder(httpx.Response(200, json=profile(country=42)))
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None and "country" not in reply.data


async def test_sb_ca7_profile2_industry_vacia_se_omite():
    r = Recorder(httpx.Response(200, json=profile(finnhubIndustry="")))
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None and "industry" not in reply.data


async def test_sb_ca7_profile2_industry_solo_espacios_se_omite():
    r = Recorder(httpx.Response(200, json=profile(finnhubIndustry="   ")))
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None and "industry" not in reply.data


async def test_sb_ca7_profile2_industry_no_string_se_omite():
    r = Recorder(httpx.Response(200, json=profile(finnhubIndustry=None)))
    reply = await call_profile2(r, extras=True)
    assert reply.data is not None and "industry" not in reply.data


async def test_sb_ca7_metric_sin_extras_dict_identico_a_head():
    r = Recorder()
    reply = await call_metric(r)
    assert reply.data is not None
    assert set(reply.data.keys()) == {"beta", "yearHigh", "yearLow"}
    assert len(r.requests) == 1


async def test_sb_ca7_metric_extras_true_agrega_claves_de_ratio_keys():
    # fdg_f2a_helpers.metric() incluye peTTM=31.0 en RATIO_KEYS
    r = Recorder()
    reply = await call_metric(r, extras=True)
    assert reply.data is not None
    assert "beta" in reply.data and "yearHigh" in reply.data and "yearLow" in reply.data
    assert "peTTM" in reply.data
    assert reply.data["peTTM"] == 31.0
    assert len(r.requests) == 1  # sin peticion adicional


async def test_sb_ca7_metric_extras_no_agrega_claves_fuera_de_ratio_keys():
    # "priceSales" no esta en RATIO_KEYS
    extra_m = metric()
    extra_m["metric"]["priceSales"] = 10.0
    r = Recorder(httpx.Response(200, json=extra_m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None and "priceSales" not in reply.data


# ---------------------------------------------------------------------------
# CS-SB-2: get_metric(extras=True) allowlist
# ---------------------------------------------------------------------------


async def test_sb_cs2_bool_se_omite_en_extras():
    m = metric()
    m["metric"]["peTTM"] = True  # bool: se debe omitir aunque sea subclase de int
    r = Recorder(httpx.Response(200, json=m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None and "peTTM" not in reply.data


async def test_sb_cs2_false_bool_se_omite_en_extras():
    m = metric()
    m["metric"]["peTTM"] = False
    r = Recorder(httpx.Response(200, json=m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None and "peTTM" not in reply.data


async def test_sb_cs2_cadena_se_omite_en_extras():
    m = metric()
    m["metric"]["peTTM"] = "31.0"
    r = Recorder(httpx.Response(200, json=m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None and "peTTM" not in reply.data


async def test_sb_cs2_none_se_omite_en_extras():
    m = metric()
    m["metric"]["peTTM"] = None
    r = Recorder(httpx.Response(200, json=m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None and "peTTM" not in reply.data


async def test_sb_cs2_maximo_8_claves_extra():
    # Con los 7 de RATIO_KEYS todos validos devuelve todos (7 <= 8)
    m = metric()
    for k in fh.RATIO_KEYS:
        m["metric"][k] = 1.5
    r = Recorder(httpx.Response(200, json=m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None
    extra_keys = [k for k in reply.data if k not in {"beta", "yearHigh", "yearLow"}]
    assert len(extra_keys) <= fh._RATIO_KEYS_MAX


async def test_sb_cs2_default_devuelve_exactamente_beta_yearhigh_yearlow():
    r = Recorder()
    reply = await call_metric(r)
    assert reply.data is not None
    assert set(reply.data.keys()) == {"beta", "yearHigh", "yearLow"}


# ---------------------------------------------------------------------------
# CA-SB-8: reintento BRK
# ---------------------------------------------------------------------------


async def test_sb_ca8_brk_b_primera_c_cero_reintento_exito():
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        sym = request.url.params.get("symbol", "")
        if sym == "BRK-B":
            return httpx.Response(200, json={"c": 0, "t": t_ok})
        return httpx.Response(200, json={"c": 350.0, "t": t_ok})

    reply = await call_quote(handler, "BRK-B")
    assert reply.data is not None
    assert reply.data["price"] == 350.0
    assert reply.data.get("symbol") == "BRK.B"
    assert len(reqs) == 2  # original + reintento


async def test_sb_ca8_brk_b_primera_c_positiva_sin_reintento():
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 350.0, "t": t_ok})

    reply = await call_quote(handler, "BRK-B")
    assert reply.data is not None
    assert reply.data["price"] == 350.0
    assert "symbol" not in reply.data
    assert len(reqs) == 1


async def test_sb_ca8_bp_l_misma_logica_de_reintento():
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        sym = request.url.params.get("symbol", "")
        if sym == "BP-L":
            return httpx.Response(200, json={"c": 0, "t": t_ok})
        return httpx.Response(200, json={"c": 450.0, "t": t_ok})

    reply = await call_quote(handler, "BP-L")
    assert reply.data is not None
    assert reply.data["price"] == 450.0
    assert reply.data.get("symbol") == "BP.L"
    assert len(reqs) == 2


async def test_sb_ca8_simbolo_brk_bb_dos_letras_no_cumple_regex_sin_reintento():
    # "BRK-BB": 2 letras despues del guion -> no cumple [A-Z]{1,5}-[A-Z]
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 0, "t": t_ok})

    reply = await call_quote(handler, "BRK-BB")
    assert reply.code == fh.CODE_NO_DATA
    assert len(reqs) == 1  # sin reintento


async def test_sb_ca8_simbolo_seis_letras_no_cumple_regex_sin_reintento():
    # "ABCDEF-B": 6 letras antes del guion -> no cumple [A-Z]{1,5}-[A-Z]
    # _valid_symbol: "ABCDEF" tiene 6 chars que cumplen [A-Z0-9]{1,6}, "-B" [.-][A-Z0-9]{1,2}
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 0, "t": t_ok})

    reply = await call_quote(handler, "ABCDEF-B")
    assert reply.code == fh.CODE_NO_DATA
    assert len(reqs) == 1  # sin reintento (6 letras > 5)


async def test_sb_ca8_reintento_tambien_falla_retorna_sin_dato_sin_symbol():
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 0, "t": t_ok})

    reply = await call_quote(handler, "BRK-B")
    assert reply.code == fh.CODE_NO_DATA
    assert reply.data is None
    assert len(reqs) == 2  # original + reintento (que tambien falla)


async def test_sb_ca8_sin_reintento_ante_stale_c_positivo_t_viejo():
    # c > 0 pero t viejo: NO se reintenta (el camino normal devuelve STALE_QUOTE)
    t_stale = WALL0 - 10 * 86400  # 10 dias = mas de QUOTE_MAX_AGE_SECONDS (5 dias)
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 350.0, "t": t_stale})

    reply = await call_quote(handler, "BRK-B")
    assert reply.code == fh.CODE_STALE_QUOTE
    assert len(reqs) == 1  # sin reintento ante c>0


async def test_sb_ca8_sin_reintento_ante_circuito_abierto():
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 100.0, "t": t_ok})

    http, clock = make_client(handler)
    gate = fh.gate_for(http)
    gate.open_until = clock.now() + 300.0  # breaker abierto
    try:
        reply = await fh.get_quote(http, KEY, "BRK-B")
    finally:
        await http.aclose()
    assert reply.code == fh.CODE_CIRCUIT_OPEN
    assert len(reqs) == 0  # sin ninguna peticion


async def test_sb_ca8_sin_reintento_ante_presupuesto_agotado():
    t_ok = WALL0 - 60
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 100.0, "t": t_ok})

    http, clock = make_client(handler)
    gate = fh.gate_for(http)
    budget = gate.new_budget(total=0.0)  # presupuesto ya agotado
    try:
        reply = await fh.get_quote(http, KEY, "BRK-B", budget=budget)
    finally:
        await http.aclose()
    assert reply.code == fh.CODE_BUDGET
    assert len(reqs) == 0


async def test_sb_ca8_market_data_fetch_brk_b_llama_profile_y_metric_con_punto():
    """fetch(extras=True) con BRK-B resuelto -> get_profile2 y get_metric con 'BRK.B'."""
    t_ok = WALL0 - 60
    llamadas: list[tuple[str, str]] = []

    def handler(request):
        host = request.url.host
        path = request.url.path
        sym = request.url.params.get("symbol", "")
        llamadas.append((path, sym))
        if host == "api.stlouisfed.org":
            return httpx.Response(200, json=obs(("2026-11-13", "17.49")))
        if path == "/api/v1/quote":
            if sym == "BRK-B":
                return httpx.Response(200, json={"c": 0, "t": t_ok})
            # BRK.B
            return httpx.Response(200, json={"c": 350.0, "t": t_ok})
        if path == "/api/v1/stock/profile2":
            return httpx.Response(200, json=profile())
        if path == "/api/v1/stock/metric":
            return httpx.Response(200, json=metric())
        return httpx.Response(200, json={})

    service = make_service(handler)
    snap = await service.fetch("BRK-B", extras=True)

    assert snap.quote.data is not None
    assert snap.quote.data.get("symbol") == "BRK.B"

    profile_calls = [(p, s) for p, s in llamadas if p == "/api/v1/stock/profile2"]
    metric_calls = [(p, s) for p, s in llamadas if p == "/api/v1/stock/metric"]
    assert profile_calls == [("/api/v1/stock/profile2", "BRK.B")]
    assert metric_calls == [("/api/v1/stock/metric", "BRK.B")]


# ---------------------------------------------------------------------------
# CS-SB-4: seguridad del reintento BRK
# ---------------------------------------------------------------------------


async def test_sb_cs4_token_en_header_no_en_url_en_reintento():
    t_ok = WALL0 - 60
    capturas: list[httpx.Request] = []

    def handler(request):
        capturas.append(request)
        sym = request.url.params.get("symbol", "")
        if sym == "BRK-B":
            return httpx.Response(200, json={"c": 0, "t": t_ok})
        return httpx.Response(200, json={"c": 350.0, "t": t_ok})

    reply = await call_quote(handler, "BRK-B")
    assert reply.data is not None and reply.data.get("symbol") == "BRK.B"
    assert len(capturas) == 2

    for req in capturas:
        url_str = str(req.url)
        assert KEY not in url_str, "token no debe aparecer en la URL"
        assert req.headers.get("x-finnhub-token") == KEY


async def test_sb_cs4_simbolo_invalido_no_llega_al_reintento():
    # Simbolo en minusculas -> _valid_symbol retorna None -> sin peticion
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(200, json={"c": 0, "t": WALL0 - 60})

    reply = await call_quote(handler, "brk-b")
    assert reply.code == fh.CODE_NO_DATA
    assert len(reqs) == 0  # _valid_symbol rechaza antes de cualquier peticion


async def test_sb_cs4_sin_reintento_ante_finnhub_rechazado():
    # 429 -> FinnhubError con CODE_REJECTED -> se propaga, no reintenta
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        return httpx.Response(429)

    with pytest.raises(fh.FinnhubError) as exc_info:
        await call_quote(handler, "BRK-B")
    assert exc_info.value.code == fh.CODE_REJECTED
    assert len(reqs) == 1  # solo 1 peticion, la que disparo el error


async def test_sb_cs4_sin_reintento_ante_limite_de_tasa():
    t_ok = WALL0 - 60

    def handler(request):
        return httpx.Response(200, json={"c": 100.0, "t": t_ok})

    http, clock = make_client(handler)
    gate = fh.gate_for(http)
    # Llenar la ventana de tasa completamente
    for _ in range(gate.rate_per_minute):
        gate._stamps.append(clock.now())
    try:
        reply = await fh.get_quote(http, KEY, "BRK-B")
    finally:
        await http.aclose()
    # Sin tiempo para esperar, el presupuesto expira antes: CODE_RATE o CODE_BUDGET
    assert reply.code in {fh.CODE_RATE, fh.CODE_BUDGET}


# ---------------------------------------------------------------------------
# Cobertura de ramas nuevas (100% lineas y ramas requerido)
# ---------------------------------------------------------------------------


async def test_sb_ca8_reintento_brk_exito_con_timestamp_stale_retorna_cotizacion_desactualizada():
    """Linea 560: reintento exitoso (c>0) pero t demasiado viejo -> STALE_QUOTE."""
    t_stale = WALL0 - 10 * 86400  # 10 dias = mas de QUOTE_MAX_AGE_SECONDS
    reqs: list[httpx.Request] = []

    def handler(request):
        reqs.append(request)
        sym = request.url.params.get("symbol", "")
        if sym == "BRK-B":
            return httpx.Response(200, json={"c": 0, "t": WALL0 - 60})
        # BRK.B: c>0 pero timestamp muy viejo
        return httpx.Response(200, json={"c": 350.0, "t": t_stale})

    reply = await call_quote(handler, "BRK-B")
    assert reply.code == fh.CODE_STALE_QUOTE
    assert len(reqs) == 2  # original + reintento


async def test_sb_cs2_maximo_8_con_ratio_keys_ampliados(monkeypatch):
    """Linea 674: break cuando count >= _RATIO_KEYS_MAX con mas de 8 candidatos."""
    # Extender RATIO_KEYS a 10 candidatos (todos validos) para disparar el break
    keys_extra = fh.RATIO_KEYS + ["extraKey1", "extraKey2", "extraKey3"]
    monkeypatch.setattr(fh, "RATIO_KEYS", keys_extra)
    monkeypatch.setattr(fh, "_RATIO_KEYS_MAX", 5)  # limite bajo para disparar break
    m = metric()
    for k in keys_extra:
        m["metric"][k] = 1.5
    r = Recorder(httpx.Response(200, json=m))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None
    extra_keys = [k for k in reply.data if k not in {"beta", "yearHigh", "yearLow"}]
    assert len(extra_keys) == 5  # exactamente el maximo reducido


async def test_sb_cs2_inf_via_contenido_raw_se_omite():
    """Linea 679: math.isfinite(v) == False para Infinity en payload raw."""
    # Python json.loads acepta Infinity como extension no estandar
    content = (
        b'{"metric":{"beta":1.25,"52WeekHigh":200.0,"52WeekLow":120.0,"peTTM":Infinity},'
        b'"metricType":"all","symbol":"SYNT"}'
    )
    r = Recorder(httpx.Response(200, content=content))
    reply = await call_metric(r, extras=True)
    assert reply.data is not None and "peTTM" not in reply.data
