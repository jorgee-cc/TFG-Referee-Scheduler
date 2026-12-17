#!/usr/bin/env python3
"""Diseño de la batería de estrés y frontera.

Es una batería independiente de la primera: usa tamaños mucho mayores, un
presupuesto de hasta 9 millones de nodos y se concentra en la zona donde el
buscador exacto empieza a agotar recursos. Ningún escenario de aquí se mezcla
con el manifiesto principal.
"""

from __future__ import annotations

import csv
from pathlib import Path

COLUMNAS = [
    "scenario_id", "suite", "family", "pressure", "replica_idx", "seed",
    "n_refs", "n_matches", "geography", "temporal", "pay", "constraints",
    "base_geo", "far_distance", "far_count", "cap_class", "repeats",
    "description",
]

# Tamaños y rejillas de la frontera. Se eligieron tras observar que la
# frontera de optimalidad de la primera batería estaba en torno a R*M ~ 40-60
# y que la variante de equidad adelanta su saturación varios pasos.
FRONTERA_REFS = [6, 8, 10, 12, 16]
FRONTERA_PARTIDOS = [3, 4, 5, 6, 8]
EJE_REFS_M2 = [16, 20, 24, 28, 32, 40, 48]
EJE_REFS_M3 = [20, 24, 28, 32]
EJE_PARTIDOS_R4 = [8, 12, 16, 20, 24, 32]
EJE_PARTIDOS_R5 = [10, 12, 16, 20, 24, 32]
EJE_PARTIDOS_R6 = [10, 12, 16, 20, 24, 32]

TAMANOS_FACTORIAL = [
    ("R10M3", 10, 3),
    ("R8M4", 8, 4),
]
GEOGRAFIAS_ESTRES = ["dispersed", "polarized", "inverted"]
PAGOS_ESTRES = ["homogeneous", "heterogeneous"]
RESTRICCIONES_ESTRES = ["none", "tight"]


def _fila(**kw):
    base = {c: "" for c in COLUMNAS}
    base.update(kw)
    return base


def generar_manifiesto() -> list[dict]:
    filas: list[dict] = []

    # 1. Rejilla conjunta fina alrededor de la frontera (2 semillas).
    for n_refs in FRONTERA_REFS:
        for n_matches in FRONTERA_PARTIDOS:
            for rep in range(2):
                seed = 1_000_000 + n_refs * 1000 + n_matches * 10 + rep * 97 + 7
                filas.append(_fila(
                    scenario_id=f"HF_R{n_refs}_M{n_matches}_s{rep}",
                    suite="rejilla_frontera",
                    family="frontera_conjunta",
                    pressure="frontera",
                    replica_idx=rep,
                    seed=seed,
                    n_refs=n_refs,
                    n_matches=n_matches,
                    geography="dispersed",
                    temporal="short",
                    pay="heterogeneous",
                    constraints="none",
                    base_geo="compact",
                    far_distance=0,
                    far_count=0,
                    cap_class="high",
                    repeats=1,
                    description="frontera_conjunta_R_M",
                ))

    # 2. Eje de árbitros con dos y tres partidos (2 semillas).
    for n_refs in EJE_REFS_M2:
        for rep in range(2):
            seed = 1_100_000 + n_refs * 100 + rep * 53 + 11
            filas.append(_fila(
                scenario_id=f"HA_R{n_refs}_M2_s{rep}",
                suite="eje_arbitros",
                family="eje_arbitros_M2",
                pressure="frontera",
                replica_idx=rep,
                seed=seed,
                n_refs=n_refs,
                n_matches=2,
                geography="dispersed",
                temporal="short",
                pay="heterogeneous",
                constraints="none",
                base_geo="compact",
                far_distance=0,
                far_count=0,
                cap_class="high",
                repeats=1,
                description="eje_arbitros_M2",
            ))
    for n_refs in EJE_REFS_M3:
        for rep in range(2):
            seed = 1_150_000 + n_refs * 100 + rep * 53 + 13
            filas.append(_fila(
                scenario_id=f"HA_R{n_refs}_M3_s{rep}",
                suite="eje_arbitros",
                family="eje_arbitros_M3",
                pressure="frontera",
                replica_idx=rep,
                seed=seed,
                n_refs=n_refs,
                n_matches=3,
                geography="dispersed",
                temporal="short",
                pay="heterogeneous",
                constraints="none",
                base_geo="compact",
                far_distance=0,
                far_count=0,
                cap_class="high",
                repeats=1,
                description="eje_arbitros_M3",
            ))

    # 3. Eje de partidos con 4, 5 y 6 árbitros (2 semillas).
    for n_refs, lista_m, base_seed in [
        (4, EJE_PARTIDOS_R4, 1_200_000),
        (5, EJE_PARTIDOS_R5, 1_250_000),
        (6, EJE_PARTIDOS_R6, 1_300_000),
    ]:
        for n_matches in lista_m:
            for rep in range(2):
                seed = base_seed + n_matches * 100 + rep * 53 + 17
                filas.append(_fila(
                    scenario_id=f"HM_R{n_refs}_M{n_matches}_s{rep}",
                    suite="eje_partidos",
                    family=f"eje_partidos_R{n_refs}",
                    pressure="frontera",
                    replica_idx=rep,
                    seed=seed,
                    n_refs=n_refs,
                    n_matches=n_matches,
                    geography="dispersed",
                    temporal="short",
                    pay="heterogeneous",
                    constraints="none",
                    base_geo="compact",
                    far_distance=0,
                    far_count=0,
                    cap_class="high",
                    repeats=1,
                    description="eje_partidos_M",
                ))

    # 4. Factorial de estrés de equidad. Los dos tamaños son duros para
    #    Equidad acumulativa (millones de nodos) pero Tiempo aún los resuelve
    #    con holgura, de modo que se puede comparar calidad cuando ambas
    #    terminan y medir qué factores provocan la censura de Equidad.
    celda = 0
    for size_idx, (size_code, n_refs, n_matches) in enumerate(TAMANOS_FACTORIAL):
        for geo in GEOGRAFIAS_ESTRES:
            for pago in PAGOS_ESTRES:
                for restriccion in RESTRICCIONES_ESTRES:
                    celda += 1
                    for rep in range(4):
                        seed = 3_000_000 + celda * 137 + rep * 19 + size_idx
                        filas.append(_fila(
                            scenario_id=f"FE_{size_code}_{geo[:4]}_{pago[:4]}_{restriccion[:4]}_s{rep}",
                            suite="factorial_estres",
                            family=f"factor_estres_{size_code}",
                            pressure=size_code,
                            replica_idx=rep,
                            seed=seed,
                            n_refs=n_refs,
                            n_matches=n_matches,
                            geography=geo,
                            temporal="short",
                            pay=pago,
                            constraints=restriccion,
                            base_geo="compact",
                            far_distance=0,
                            far_count=0,
                            cap_class="high",
                            repeats=2,
                            description="factorial_estres_equidad",
                        ))

    # 5. Distancia en la frontera: solo a 60 min, con una parte o todos los
    #    árbitros lejanos, sobre los dos tamaños duros del factorial.
    for size_idx, (size_code, n_refs, n_matches) in enumerate(TAMANOS_FACTORIAL):
        cuentas = sorted({1, (n_refs + 1) // 2, n_refs})
        for rep in range(2):
            seed = 4_000_000 + size_idx * 1000 + rep * 97 + 13
            pref = f"DF_{size_code}_s{rep}"
            filas.append(_fila(
                scenario_id=f"{pref}_control",
                suite="distancia_frontera",
                family=f"distancia_frontera_{size_code}",
                pressure=size_code,
                replica_idx=rep,
                seed=seed,
                n_refs=n_refs,
                n_matches=n_matches,
                geography="gradient",
                temporal="short",
                pay="heterogeneous",
                constraints="none",
                base_geo="compact",
                far_distance=0,
                far_count=0,
                cap_class="high",
                repeats=2,
                description="control_frontera_todos_cerca",
            ))
            for fc in cuentas:
                filas.append(_fila(
                    scenario_id=f"{pref}_d60_f{fc}",
                    suite="distancia_frontera",
                    family=f"distancia_frontera_{size_code}",
                    pressure=size_code,
                    replica_idx=rep,
                    seed=seed,
                    n_refs=n_refs,
                    n_matches=n_matches,
                    geography="gradient",
                    temporal="short",
                    pay="heterogeneous",
                    constraints="none",
                    base_geo="compact",
                    far_distance=60,
                    far_count=fc,
                    cap_class="high",
                    repeats=2,
                    description="lejania_frontera_d60",
                ))

    ids = [f["scenario_id"] for f in filas]
    if len(ids) != len(set(ids)):
        raise RuntimeError("identificadores de escenario duplicados en estrés")
    return filas


def pilot_ids(filas: list[dict]) -> set[str]:
    """Muestra pequeña para calibrar RSS con el presupuesto de 9M nodos."""
    sel: set[str] = set()
    for f in filas:
        sid = f["scenario_id"]
        rep = int(f.get("replica_idx") or 0)
        if f["suite"] == "factorial_estres" and rep == 0:
            # Dos tamaños x dos restricciones, siempre geografía dispersa y
            # pago heterogéneo: cubre los picos de nodos y de RSS.
            if f["geography"] == "dispersed" and f["pay"] == "heterogeneous":
                sel.add(sid)
        if sid in {"HA_R40_M2_s0", "HA_R48_M2_s0", "HF_R16_M8_s0", "HM_R4_M32_s0"}:
            sel.add(sid)
        if f["suite"] == "distancia_frontera" and rep == 0 and f["description"] == "lejania_frontera_d60":
            sel.add(sid)
    return sel


def escribir_manifiesto(filas: list[dict], ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNAS)
        w.writeheader()
        for f in filas:
            w.writerow(f)


if __name__ == "__main__":
    from collections import Counter

    raiz = Path(__file__).resolve().parents[3]
    filas = generar_manifiesto()
    destino = raiz / "results" / "experimentos_estres" / "manifiesto.csv"
    escribir_manifiesto(filas, destino)
    print(f"Manifiesto de estrés: {destino} ({len(filas)} escenarios)")
    print(Counter(f["suite"] for f in filas))
    print("Piloto:", len(pilot_ids(filas)))
