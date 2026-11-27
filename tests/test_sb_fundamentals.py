"""S1 de SDD_sin_parte_gratuita_iter2.md: `FundamentalsService.get` anota `fallback_codes` en la
MISMA excepcion que relanza (CA-SB-3) y CS-SB-6 (unidad: el mensaje no cambia). Sin red."""

from __future__ import annotations

import pytest

from investbot import fmp_client
from investbot.fundamentals import FALLBACK_CODES, FundamentalsService, ProviderUnavailable


class Prov:
    """Proveedor falso: `outcome` es una excepcion (se lanza) o un valor (se devuelve)."""

    cacheable = False

    def __init__(self, name, outcome):
        self.name = name
        self.outcome = outcome
        self.calls = 0

    async def fetch(self, ticker, *, quarters, skip_own_metrics=False):
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


async def get(*provs):
    return await FundamentalsService(list(provs)).get("ZZSB", quarters=4)


async def test_sb_ca3_todos_fallan_relanza_la_misma_instancia_con_codigos_del_enum_cerrado():
    quota = fmp_client.FMPQuotaError("cupo sintetico")
    sec = Prov("sec_edgar", ProviderUnavailable("datos_insuficientes"))
    fmp = Prov("fmp", quota)
    with pytest.raises(fmp_client.FMPQuotaError) as info:
        await get(sec, fmp)
    assert info.value is quota
    assert quota.fallback_codes == ("datos_insuficientes", "no_disponible_temporal")
    assert isinstance(quota.fallback_codes, tuple) and set(quota.fallback_codes) <= FALLBACK_CODES
    assert str(quota) == "cupo sintetico" and quota.args == ("cupo sintetico",)


async def test_sb_ca3_los_codigos_se_deduplican_conservando_el_orden():
    last = RuntimeError("b")
    with pytest.raises(RuntimeError) as info:
        await get(Prov("sec_edgar", RuntimeError("a")), Prov("fmp", last))
    assert info.value is last and last.fallback_codes == ("no_disponible_temporal",)


async def test_sb_ca3_sin_excepcion_con_todos_no_disponibles_devuelve_none():
    assert await get(Prov("sec_edgar", ProviderUnavailable("sin_cik"))) is None
    assert await get() is None


@pytest.mark.parametrize("error", [AttributeError, TypeError])
async def test_sb_ca3_si_no_se_puede_anotar_se_relanza_la_misma_instancia_sin_fallback_codes(error):
    class Rigida(Exception):
        def __setattr__(self, name, value):
            raise error("solo lectura")

    exc = Rigida("rigida sintetica")
    with pytest.raises(Rigida) as info:
        await get(Prov("fmp", exc))
    assert info.value is exc
    assert not hasattr(exc, "fallback_codes") and str(exc) == "rigida sintetica"


async def test_sb_ca3_un_resultado_valido_no_anota_ni_lanza():
    from .fdg_f1b3_helpers import make_result

    result = await get(Prov("sec_edgar", ProviderUnavailable("sin_cik")), Prov("fmp", make_result("fmp")))
    assert result.source == "fmp" and result.fallback_codes == ("sin_cik",)


async def test_sb_cs6_la_anotacion_no_cambia_tipo_ni_mensaje_de_las_excepciones_de_fmp():
    originales = [
        fmp_client.FMPSymbolPremiumError("premium sintetico"),
        fmp_client.FMPQuotaError("cupo sintetico"),
        fmp_client.FMPError("base sintetica"),
    ]
    for exc in originales:
        tipo, texto = type(exc), str(exc)
        with pytest.raises(fmp_client.FMPError) as info:
            await get(Prov("fmp", exc))
        assert info.value is exc and type(exc) is tipo and str(exc) == texto
        assert set(exc.fallback_codes) <= FALLBACK_CODES
