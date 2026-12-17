#!/usr/bin/env python3
"""Diseño reproducible de la batería de experimentos.

Genera el manifiesto de escenarios (una fila por escenario). Cada escenario se
ejecutará con las dos variantes implementadas y con sus repeticiones de tiempo
indicadas por `repeats`. El manifiesto es la única fuente de verdad: el
supervisor no construye escenarios a mano.
"""

from __future__ import annotations

import csv
from pathlib import Path

# Tamaños del núcleo de equidad. La presión se define por la relación entre
# árbitros disponibles y partidos, no por una única cifra de dificultad.
PRESION = {
    "exceso": {"n_refs": 7, "n_matches": 3},      # muchos árbitros / pocas plazas
    "equilibrio": {"n_refs": 5, "n_matches": 4},  # oferta y demanda similares
    "escasez": {"n_refs": 4, "n_matches": 8},     # pocos árbitros / muchas plazas
}

GEOGRAFIAS = ["compact", "dispersed", "polarized", "inverted"]
TEMPORALES = ["overlap", "short", "long"]
PAGOS = ["homogeneous", "heterogeneous"]

# Perfiles extremos adicionales (restricciones, corredor, noche e invertido).
PERFILES_EXTREMOS = [
    {
        "clave": "restr_exceso",
        "pressure": "exceso_restringido",
        "n_refs": 7,
        "n_matches": 3,
        "geography": "compact",
        "temporal": "overlap",
        "pay": "heterogeneous",
        "constraints": "tight",
    },
    {
        "clave": "restr_equilibrio",
        "pressure": "equilibrio_restringido",
        "n_refs": 5,
        "n_matches": 4,
        "geography": "dispersed",
        "temporal": "short",
        "pay": "heterogeneous",
        "constraints": "tight",
    },
    {
        "clave": "restr_escasez",
        "pressure": "escasez_restringcido",
        "n_refs": 4,
        "n_matches": 8,
        "geography": "polarized",
        "temporal": "long",
        "pay": "homogeneous",
        "constraints": "tight",
    },
    {
        "clave": "corredor",
        "pressure": "corredor",
        "n_refs": 5,
        "n_matches": 5,
        "geography": "corridor",
        "temporal": "short",
        "pay": "heterogeneous",
        "constraints": "none",
    },
    {
        "clave": "noche",
        "pressure": "noche",
        "n_refs": 4,
        "n_matches": 5,
        "geography": "compact",
        "temporal": "overnight",
        "pay": "heterogeneous",
        "constraints": "none",
    },
    {
        "clave": "invertido",
        "pressure": "invertido",
        "n_refs": 4,
        "n_matches": 4,
        "geography": "inverted",
        "temporal": "short",
        "pay": "heterogeneous",
        "constraints": "none",
    },
]

# Dimensiones de la suite de escalabilidad.
ESCALA_REFS = [5, 6, 7, 8, 9, 10, 12, 16]
ESCALA_PARTIDOS = [2, 3, 4, 5, 6, 8, 10, 12]
ESCALA_CONJUNTA_REFS = [6, 8, 10, 12]
ESCALA_CONJUNTA_PARTIDOS = [3, 4, 5, 6]

# Nombres de fichero y columnas estables para el análisis.
COLUMNAS = [
    "scenario_id",
    "suite",
    "family",
    "pressure",
    "replica_idx",
    "seed",
    "n_refs",
    "n_matches",
    "geography",
    "temporal",
    "pay",
    "constraints",
    "base_geo",
    "far_distance",
    "far_count",
    "cap_class",
    "repeats",
    "description",
]


def _fila(**kw):
    base = {c: "" for c in COLUMNAS}
    base.update(kw)
    return base


def _cuentas_lejanos(n_refs: int, extension: bool = False) -> list[int]:
    """Números de árbitros lejanos distintos para un tamaño de plantilla.

    En el diseño principal se incluyen uno, aproximadamente 25 %, 50 % y todos,
    eliminando duplicados cuando el redondeo coincide. En la extensión se usan
    uno, la mitad y todos para no multiplicar demasiado las celdas.
    """
    if extension:
        return sorted({1, (n_refs + 1) // 2, n_refs})
    return sorted({1, round(0.25 * n_refs), round(0.5 * n_refs), n_refs})


def generar_manifiesto() -> list[dict]:
    filas: list[dict] = []

    # 1. Factorial completo de equidad: 3 x 4 x 3 x 2 = 72 celdas x 8 semillas.
    celda = 0
    for p_idx, presion in enumerate(PRESION):
        for geo in GEOGRAFIAS:
            for temp in TEMPORALES:
                for pago in PAGOS:
                    celda += 1
                    for rep in range(8):
                        seed = 100_000 + celda * 97 + rep * 13 + p_idx
                        filas.append(
                            _fila(
                                scenario_id=f"F{celda:03d}_s{rep}",
                                suite="factorial",
                                family=f"factorial_{presion}",
                                pressure=presion,
                                replica_idx=rep,
                                seed=seed,
                                n_refs=PRESION[presion]["n_refs"],
                                n_matches=PRESION[presion]["n_matches"],
                                geography=geo,
                                temporal=temp,
                                pay=pago,
                                constraints="none",
                                base_geo="compact",
                                far_distance=0,
                                far_count=0,
                                cap_class="low",
                                repeats=2,
                                description="nucleo_factorial_equidad",
                            )
                        )

    # 2. Gradiente de distancia. El control (todos cerca) comparte semilla con
    #    todas las celdas de distancia y proporción de la misma presión, de modo
    #    que solo cambian los domicilios lejanos.
    for p_idx, presion in enumerate(PRESION):
        n_refs = PRESION[presion]["n_refs"]
        n_matches = PRESION[presion]["n_matches"]
        counts = _cuentas_lejanos(n_refs, extension=False)
        for rep in range(8):
            seed = 200_000 + p_idx * 10_000 + rep * 997 + 31
            pref = f"D_P{p_idx}_s{rep}"
            filas.append(
                _fila(
                    scenario_id=f"{pref}_control",
                    suite="distancia",
                    family="distancia_primaria",
                    pressure=presion,
                    replica_idx=rep,
                    seed=seed,
                    n_refs=n_refs,
                    n_matches=n_matches,
                    geography="gradient",
                    temporal="overlap",
                    pay="heterogeneous",
                    constraints="none",
                    base_geo="compact",
                    far_distance=0,
                    far_count=0,
                    cap_class="low",
                    repeats=2,
                    description="control_todos_cerca",
                )
            )
            for dist in [10, 20, 30, 45, 60]:
                for fc in counts:
                    filas.append(
                        _fila(
                            scenario_id=f"{pref}_d{dist}_f{fc}",
                            suite="distancia",
                            family="distancia_primaria",
                            pressure=presion,
                            replica_idx=rep,
                            seed=seed,
                            n_refs=n_refs,
                            n_matches=n_matches,
                            geography="gradient",
                            temporal="overlap",
                            pay="heterogeneous",
                            constraints="none",
                            base_geo="compact",
                            far_distance=dist,
                            far_count=fc,
                            cap_class="low",
                            repeats=2,
                            description="gradiente_distancia",
                        )
                    )

    # 2b. Extensión con sedes dispersas (control propio con la misma semilla).
    for p_idx, presion in enumerate(PRESION):
        n_refs = PRESION[presion]["n_refs"]
        n_matches = PRESION[presion]["n_matches"]
        counts = _cuentas_lejanos(n_refs, extension=True)
        for rep in range(4):
            seed = 250_000 + p_idx * 10_000 + rep * 997 + 71
            pref = f"D_X{p_idx}_s{rep}"
            filas.append(
                _fila(
                    scenario_id=f"{pref}_control",
                    suite="distancia",
                    family="distancia_dispersa",
                    pressure=presion,
                    replica_idx=rep,
                    seed=seed,
                    n_refs=n_refs,
                    n_matches=n_matches,
                    geography="gradient",
                    temporal="overlap",
                    pay="heterogeneous",
                    constraints="none",
                    base_geo="dispersed",
                    far_distance=0,
                    far_count=0,
                    cap_class="low",
                    repeats=2,
                    description="control_disperso_todos_cerca",
                )
            )
            for dist in [20, 40, 60]:
                for fc in counts:
                    filas.append(
                        _fila(
                            scenario_id=f"{pref}_d{dist}_f{fc}",
                            suite="distancia",
                            family="distancia_dispersa",
                            pressure=presion,
                            replica_idx=rep,
                            seed=seed,
                            n_refs=n_refs,
                            n_matches=n_matches,
                            geography="gradient",
                            temporal="overlap",
                            pay="heterogeneous",
                            constraints="none",
                            base_geo="dispersed",
                            far_distance=dist,
                            far_count=fc,
                            cap_class="low",
                            repeats=2,
                            description="extension_sedes_dispersas",
                        )
                    )

    # 3. Casos límite adicionales: 6 perfiles x 6 semillas.
    for idx, perfil in enumerate(PERFILES_EXTREMOS, start=1):
        for rep in range(6):
            seed = 700_000 + idx * 311 + rep * 37
            filas.append(
                _fila(
                    scenario_id=f"X{idx}_{perfil['clave']}_s{rep}",
                    suite="extremos",
                    family=f"extremo_{perfil['clave']}",
                    pressure=perfil["pressure"],
                    replica_idx=rep,
                    seed=seed,
                    n_refs=perfil["n_refs"],
                    n_matches=perfil["n_matches"],
                    geography=perfil["geography"],
                    temporal=perfil["temporal"],
                    pay=perfil["pay"],
                    constraints=perfil["constraints"],
                    base_geo="compact",
                    far_distance=0,
                    far_count=0,
                    cap_class="low",
                    repeats=2,
                    description="caso_limite",
                )
            )

    # 4. Escalabilidad: ejes de árbitros, de partidos y rejilla conjunta.
    for n_refs in ESCALA_REFS:
        for rep in range(2):
            seed = 900_000 + n_refs * 100 + rep * 17 + 1
            filas.append(
                _fila(
                    scenario_id=f"S_A_R{n_refs}_s{rep}",
                    suite="escalabilidad",
                    family="escala_arbitros",
                    pressure="escala",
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
                    repeats=2,
                    description="eje_arbitros_M3",
                )
            )
    for n_matches in ESCALA_PARTIDOS:
        for rep in range(2):
            seed = 910_000 + n_matches * 100 + rep * 17 + 3
            filas.append(
                _fila(
                    scenario_id=f"S_B_M{n_matches}_s{rep}",
                    suite="escalabilidad",
                    family="escala_partidos",
                    pressure="escala",
                    replica_idx=rep,
                    seed=seed,
                    n_refs=5,
                    n_matches=n_matches,
                    geography="dispersed",
                    temporal="short",
                    pay="heterogeneous",
                    constraints="none",
                    base_geo="compact",
                    far_distance=0,
                    far_count=0,
                    cap_class="high",
                    repeats=2,
                    description="eje_partidos_R5",
                )
            )
    for n_refs in ESCALA_CONJUNTA_REFS:
        for n_matches in ESCALA_CONJUNTA_PARTIDOS:
            for rep in range(2):
                seed = 920_000 + n_refs * 100 + n_matches * 7 + rep * 997 + 5
                filas.append(
                    _fila(
                        scenario_id=f"S_C_R{n_refs}_M{n_matches}_s{rep}",
                        suite="escalabilidad",
                        family="escala_conjunta",
                        pressure="escala",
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
                        repeats=2,
                        description="rejilla_conjunta",
                    )
                )

    ids = [f["scenario_id"] for f in filas]
    if len(ids) != len(set(ids)):
        raise RuntimeError("hay identificadores de escenario duplicados")
    return filas


def pilot_ids(filas: list[dict]) -> set[str]:
    """Subconjunto de calibración automática.

    Incluye una semilla de todo el factorial, los controles y una muestra del
    gradiente compacto, todos los perfiles extremos y las esquinas grandes de
    escalabilidad. El piloto mide censura, tiempos y RSS antes de fijar los
    límites definitivos; sus resultados se reutilizan en la batería completa.
    """
    seleccion: set[str] = set()
    for f in filas:
        sid = f["scenario_id"]
        replica = int(f.get("replica_idx") or 0)
        distancia = float(f.get("far_distance") or 0)
        if f["suite"] == "factorial" and replica == 0:
            seleccion.add(sid)
        elif f["suite"] == "distancia" and f["family"] == "distancia_primaria":
            if replica == 0 and (
                f["description"] == "control_todos_cerca"
                or distancia in (10.0, 60.0)
            ):
                seleccion.add(sid)
        elif f["suite"] == "extremos" and replica == 0:
            seleccion.add(sid)
    # Cuatro esquinas de la escalabilidad para medir el pico real de memoria.
    objetivos = {("A", 16, 3), ("C", 12, 6), ("C", 8, 5), ("B", 5, 12)}
    for f in filas:
        if f["suite"] != "escalabilidad" or int(f.get("replica_idx") or 0) != 0:
            continue
        sid = f["scenario_id"]
        if sid.startswith("S_A_R16_") and ("A", 16, 3) in objetivos:
            seleccion.add(sid)
            objetivos.discard(("A", 16, 3))
        elif sid.startswith("S_C_R12_M6") and ("C", 12, 6) in objetivos:
            seleccion.add(sid)
            objetivos.discard(("C", 12, 6))
        elif sid.startswith("S_C_R8_M5") and ("C", 8, 5) in objetivos:
            seleccion.add(sid)
            objetivos.discard(("C", 8, 5))
        elif sid.startswith("S_B_M12_") and ("B", 5, 12) in objetivos:
            seleccion.add(sid)
            objetivos.discard(("B", 5, 12))
    return seleccion


def escribir_manifiesto(filas: list[dict], ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNAS)
        writer.writeheader()
        for f in filas:
            writer.writerow(f)


if __name__ == "__main__":
    raiz = Path(__file__).resolve().parents[2]
    filas = generar_manifiesto()
    destino = raiz / "results" / "experimentos" / "manifiesto.csv"
    escribir_manifiesto(filas, destino)
    from collections import Counter

    print(f"Manifiesto: {destino} ({len(filas)} escenarios)")
    print(Counter(f["suite"] for f in filas))
    print(f"Piloto: {len(pilot_ids(filas))} escenarios")
