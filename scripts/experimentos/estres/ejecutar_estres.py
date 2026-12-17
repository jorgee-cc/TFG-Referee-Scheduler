#!/usr/bin/env python3
"""Supervisor de la batería de estrés y frontera.

Reutiliza el supervisor probado de la batería principal cambiando sus rutas y
sus presupuestos: resultados aislados en `results/experimentos_estres/`,
presupuesto alto de hasta 9 millones de nodos y objetivo de memoria de 1,9 GB
estimados. El ejecutor C++ y el formato CSV son exactamente los mismos.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ESTRES_DIR = Path(__file__).resolve().parent
EXPERIMENTOS_PY = ESTRES_DIR.parent

# El módulo base se importa con su directorio primero para que sus imports
# relativos (`from diseno import ...`) apunten al diseño principal.
sys.path.insert(0, str(EXPERIMENTOS_PY))
import ejecutar as base  # noqa: E402

# El diseño de estrés se carga por ruta para no chocar con `diseno` base.
spec = importlib.util.spec_from_file_location("diseno_estres", ESTRES_DIR / "diseno.py")
diseno_estres = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(diseno_estres)

RESULTS_ESTRES = ROOT / "results" / "experimentos_estres"

# Redirigir todas las rutas y funciones que el supervisor base consulta en
# tiempo de ejecución (son variables de módulo, no argumentos capturados).
base.RESULTS = RESULTS_ESTRES
base.RAW = RESULTS_ESTRES / "raw"
base.RESULTADOS = base.RAW / "resultados"
base.ARBITROS = base.RAW / "arbitros"
base.MANIFIESTO = RESULTS_ESTRES / "manifiesto.csv"
base.CALIBRACION = RESULTS_ESTRES / "calibracion.json"

# Presupuesto más exigente que el de la batería principal, calibrado para no
# superar ~1,6 GB de RSS con 5,2 GiB de RAM totales.
base.HIGH_CAP_MAX = 9_000_000
base.MEM_BYTES_OBJETIVO = 1_900_000_000
base.RSS_SOFT_KB = 1_700_000
base.pilot_ids = diseno_estres.pilot_ids


def preparar_manifiesto() -> list[dict]:
    filas = diseno_estres.generar_manifiesto()
    diseno_estres.escribir_manifiesto(filas, base.MANIFIESTO)
    return filas


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=["build", "pilot", "full", "status"])
    ap.add_argument("--forzar-calibracion", action="store_true")
    args = ap.parse_args()

    base.TMP.mkdir(parents=True, exist_ok=True)
    if args.modo == "build":
        base.compilar(forzar=True)
        return
    base.compilar(forzar=False)
    filas = preparar_manifiesto()
    if args.modo == "status":
        if base.CALIBRACION.exists():
            print(base.CALIBRACION.read_text())
        base.resumen_ficheros(filas, {})
        return
    if args.modo == "pilot":
        base.ejecutar_piloto(filas, forzar=args.forzar_calibracion)
        return
    cal = base.ejecutar_piloto(filas, forzar=args.forzar_calibracion)
    base.ejecutar_completa(filas, cal)
    base.resumen_ficheros(filas, cal)


if __name__ == "__main__":
    main()
