"""Meta-test de trazabilidad de SDD_sin_parte_gratuita_iter2.md (17.3).

Independiente de los otros `test_traceability*.py`: los tests de esta spec se nombran
`test_sb_ca<n>_*` y `test_sb_cs<n>_*`. Mismo diseno que `tests/test_traceability_rt.py`: `FASES_ACTIVAS`
lista las fases ya implementadas y `IDS_POR_FASE` los IDs que cada una cierra (17.3); asi las fases
intermedias no fallan por IDs de fases futuras. Los tests de `12b` y `17b` deben nombrarse `test_sb_ca12_*`/`test_sb_ca17_*`
(el regex de 17.3 no matchea el sufijo `b`). CA-SB-21 y 22 son manuales.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent

NAME_RE = re.compile(r"^test_sb_(ca|cs)(\d+)(?=_|$)")

CA_AUTO = tuple(range(1, 21))
CS_AUTO = tuple(range(1, 10))

# Cada fase: (IDs CA, IDs CS) que su puerta cierra (17.3). Un ID puede aparecer en varias.
IDS_POR_FASE: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    "S1": ((1, 2, 3, 4, 5, 6), (3, 6)),
    "S2": ((7, 8), (2, 4)),
    "S3": ((9, 10, 20), (1, 9)),
    "S4a": ((16,), ()),
    "S4b": ((5, 10, 11, 12, 13, 14, 15), (3, 5, 6, 8)),
    "S4c": ((17, 18), (3, 7)),
    "S5": ((19,), (6,)),
}
FASES_ACTIVAS = ("S1", "S2", "S3", "S4a", "S4b", "S4c", "S5")


def _ids_activos() -> tuple[set[int], set[int]]:
    ca: set[int] = set()
    cs: set[int] = set()
    for fase in FASES_ACTIVAS:
        ca.update(IDS_POR_FASE[fase][0])
        cs.update(IDS_POR_FASE[fase][1])
    return ca, cs


@lru_cache(maxsize=None)
def _ids_encontrados() -> dict[str, dict[int, list[str]]]:
    encontrados: dict[str, dict[int, list[str]]] = {"ca": {}, "cs": {}}
    for archivo in sorted(TESTS_DIR.glob("test_*.py")):
        arbol = ast.parse(archivo.read_text(encoding="utf-8"))
        for nodo in ast.walk(arbol):
            if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
                m = NAME_RE.match(nodo.name)
                if m:
                    encontrados[m.group(1)].setdefault(int(m.group(2)), []).append(
                        f"{archivo.name}::{nodo.name}"
                    )
    return encontrados


def test_traceability_sb_todo_ca_de_las_fases_activas_tiene_al_menos_un_test():
    ca, _ = _ids_activos()
    faltan = sorted(ca - set(_ids_encontrados()["ca"]))
    assert not faltan, f"CA-SB sin test: {faltan}"


def test_traceability_sb_todo_cs_de_las_fases_activas_tiene_al_menos_un_test():
    _, cs = _ids_activos()
    faltan = sorted(cs - set(_ids_encontrados()["cs"]))
    assert not faltan, f"CS-SB sin test: {faltan}"


def test_traceability_sb_no_hay_ids_fuera_de_los_conjuntos_de_la_spec():
    encontrados = _ids_encontrados()
    extras_ca = sorted(set(encontrados["ca"]) - set(CA_AUTO))
    extras_cs = sorted(set(encontrados["cs"]) - set(CS_AUTO))
    assert not extras_ca and not extras_cs, (extras_ca, extras_cs)


def test_traceability_sb_las_fases_cubren_exactamente_los_ids_auto():
    todos_ca = {i for ca, _ in IDS_POR_FASE.values() for i in ca}
    todos_cs = {i for _, cs in IDS_POR_FASE.values() for i in cs}
    assert todos_ca == set(CA_AUTO)
    assert todos_cs == set(CS_AUTO)
    assert set(FASES_ACTIVAS) <= set(IDS_POR_FASE)


def test_traceability_sb_el_regex_no_confunde_ids_con_prefijo_comun():
    assert NAME_RE.match("test_sb_ca1_algo").group(2) == "1"
    assert NAME_RE.match("test_sb_ca10_algo").group(2) == "10"
    # `12b`/`17b`: con el regex de 17.3 el lookahead `(?=_|$)` NO acepta el sufijo `b` (no
    # matchean); esos tests deben llevar ademas el prefijo `test_sb_ca12_`/`test_sb_ca17_`.
    assert NAME_RE.match("test_sb_ca12b_algo") is None
    assert NAME_RE.match("test_sb_ca12_b_algo").group(2) == "12"
    assert NAME_RE.match("test_sb_cs9").group(2) == "9"
    assert NAME_RE.match("test_sb_cax_algo") is None
    assert NAME_RE.match("test_sb_helpers_algo") is None
    assert NAME_RE.match("test_rt_ca1_algo") is None
    assert NAME_RE.match("test_nd_ca1_algo") is None
    assert NAME_RE.match("test_fdg_ca1_algo") is None
    assert NAME_RE.match("test_ca1_algo") is None
