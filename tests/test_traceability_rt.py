"""Meta-test de trazabilidad de SDD_resolver_ticker_gratuito.md (18.3).

Independiente de los otros `test_traceability*.py` (que NO se tocan): los tests de
esta spec se nombran `test_rt_ca<n>_*` y `test_rt_cs<n>_*`. Mismo diseno que
`tests/test_traceability_nd.py`, con fases: `FASES_ACTIVAS` lista las fases ya
implementadas y `IDS_POR_FASE` los IDs que cada una cierra (18.4); asi las fases
intermedias no fallan por IDs de fases futuras.

CA-RT-22/23 y CS-RT-24 (backlog) no son AUTO. CS-RT-12 no aparece en la tabla 18.4:
se asigno a R5 (cierre) -- ver reporte del implementer. Con R5 todas las fases estan
activas: el meta-test exige TODOS los CA_AUTO/CS_AUTO.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent

NAME_RE = re.compile(r"^test_rt_(ca|cs)(\d+)(?=_|$)")

CA_AUTO = tuple(range(1, 22)) + (24,)
CS_AUTO = tuple(range(1, 24)) + (25,)

# Cada fase: (IDs CA, IDs CS) que su puerta cierra (18.4). Un ID puede aparecer en varias.
IDS_POR_FASE: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    "R1": ((1, 4, 18, 19), (1, 11, 13, 16, 19)),
    "R2": ((10, 11), (2, 3, 4, 5, 8, 10, 14, 15)),
    "R3a": ((3, 4, 5, 6, 7, 8, 9, 17), (6, 18, 23)),
    "R3b": ((2, 3, 5, 6, 7, 8, 9, 16, 20), (6, 9, 10, 16, 17, 22, 23)),
    "R4a": ((12, 13, 14), (20, 21)),
    "R4b": ((12, 15), (7, 21, 23)),
    "R5": ((21, 24), (12, 25)),
}
FASES_ACTIVAS = ("R1", "R2", "R3a", "R3b", "R4a", "R4b", "R5")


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


def test_traceability_rt_todo_ca_de_las_fases_activas_tiene_al_menos_un_test():
    ca, _ = _ids_activos()
    faltan = sorted(ca - set(_ids_encontrados()["ca"]))
    assert not faltan, f"CA-RT sin test: {faltan}"


def test_traceability_rt_todo_cs_de_las_fases_activas_tiene_al_menos_un_test():
    _, cs = _ids_activos()
    faltan = sorted(cs - set(_ids_encontrados()["cs"]))
    assert not faltan, f"CS-RT sin test: {faltan}"


def test_traceability_rt_no_hay_ids_fuera_de_los_conjuntos_de_la_spec():
    encontrados = _ids_encontrados()
    extras_ca = sorted(set(encontrados["ca"]) - set(CA_AUTO))
    extras_cs = sorted(set(encontrados["cs"]) - set(CS_AUTO))
    assert not extras_ca and not extras_cs, (extras_ca, extras_cs)


def test_traceability_rt_las_fases_cubren_exactamente_los_ids_auto():
    todos_ca = {i for ca, _ in IDS_POR_FASE.values() for i in ca}
    todos_cs = {i for _, cs in IDS_POR_FASE.values() for i in cs}
    assert todos_ca == set(CA_AUTO)
    assert todos_cs == set(CS_AUTO)
    assert set(FASES_ACTIVAS) <= set(IDS_POR_FASE)


def test_traceability_rt_el_regex_no_confunde_ids_con_prefijo_comun():
    assert NAME_RE.match("test_rt_ca1_algo").group(2) == "1"
    assert NAME_RE.match("test_rt_ca10_algo").group(2) == "10"
    assert NAME_RE.match("test_rt_cs19").group(2) == "19"
    assert NAME_RE.match("test_rt_cax_algo") is None
    assert NAME_RE.match("test_rt_helpers_algo") is None
    assert NAME_RE.match("test_nd_ca1_algo") is None
    assert NAME_RE.match("test_fdg_ca1_algo") is None
    assert NAME_RE.match("test_ca1_algo") is None
