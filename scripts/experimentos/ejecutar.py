#!/usr/bin/env python3
"""Supervisor de la batería de experimentos.

- Compila el ejecutor C++ aislado.
- Ejecuta un piloto de calibración y fija automáticamente los presupuestos de
  nodos (bajo para equidad y alto limitado por memoria para escalabilidad).
- Lanza la batería completa de forma secuencial y reanudable: cada trabajo
  (escenario x variante x repetición) deja su CSV y, si ya existe con el mismo
  límite de nodos, se omite.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from diseno import COLUMNAS, generar_manifiesto, pilot_ids, escribir_manifiesto

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results" / "experimentos"
RAW = RESULTS / "raw"
RESULTADOS = RAW / "resultados"
ARBITROS = RAW / "arbitros"
MANIFIESTO = RESULTS / "manifiesto.csv"
CALIBRACION = RESULTS / "calibracion.json"
EXE = ROOT / "build" / "experimentos" / "ejecutor"
FUENTE = ROOT / "experiments" / "ejecutor.cpp"
TMP = Path("/tmp/opencode")

VARIANTES = ["tiempo", "equidad-acomulativa"]

# Presupuesto inicial del piloto. El límite bajo se duplica automáticamente si
# aparece censura en equidad; el alto se deriva de la RAM y se corrige con el
# RSS observado en el piloto.
LOW_CAP_INICIAL = 1_500_000
LOW_CAP_MAX = 4_000_000
HIGH_CAP_MAX = 7_000_000
MEM_BYTES_OBJETIVO = 1_500_000_000
RSS_SOFT_KB = 1_800_000
TIMEOUT_SEG = 180

CABECERA_RESULTADO = (
    "scenario_id,suite,variant,repeat,seed,estado,causa,hay_solucion,optima,"
    "n_refs,n_plazas,n_candidatos,n_candidatos_medio,n_candidatos_max,"
    "ms_generacion,ms_construccion,ms_busqueda,ms_total,rss_pico_kb,"
    "nodos_creados,nodos_expandidos,hijos_descartados,extracciones_obsoletas,"
    "estados_distintos,max_abierta,memoria_arena,memoria_abierta,memoria_tabla,"
    "memoria_total,coste_centimos,coste_objetivo_centimos,"
    "retribucion_cubierta_centimos,retribucion_perdida_centimos,"
    "penalizacion_equidad_centimos,coste_tiempo_centimos,plazas_cubiertas,"
    "principales_total,principales_cubiertas,minutos_viaje,minutos_espera,"
    "minutos_partido,minutos_totales,euros_por_hora,arbitros_usados,"
    "arbitros_disponibles,max_nodos_usado,mensaje\n"
)
CABECERA_ARBITROS = (
    "scenario_id,variant,repeat,arbitro_id,es_lejano,distancia_control,"
    "trabaja,n_plazas,retribucion_centimos,euros_por_hora,minutos_viaje,"
    "minutos_espera,minutos_partido,minutos_totales,n_desplazamientos\n"
)


# ---------------------------------------------------------------------------
# Utilidades de ficheros, manifiesto y resultados
# ---------------------------------------------------------------------------

def cargar_manifiesto() -> list[dict]:
    if not MANIFIESTO.exists():
        filas = generar_manifiesto()
        escribir_manifiesto(filas, MANIFIESTO)
        return filas
    with MANIFIESTO.open(encoding="utf-8", newline="") as fh:
        filas = list(csv.DictReader(fh))
    # Si el manifiesto guardado no tiene las columnas actuales, se regenera.
    if not filas or set(filas[0].keys()) != set(COLUMNAS):
        filas = generar_manifiesto()
        escribir_manifiesto(filas, MANIFIESTO)
    return filas


def ruta_resultado(scenario_id: str, variante: str, repeat: int) -> Path:
    return RESULTADOS / variante / f"{scenario_id}__r{repeat}.csv"


def ruta_arbitros(scenario_id: str, variante: str, repeat: int) -> Path:
    return ARBITROS / variante / f"{scenario_id}__r{repeat}.csv"


def leer_resultado(ruta: Path) -> dict | None:
    try:
        with ruta.open(encoding="utf-8", newline="") as fh:
            fila = next(csv.DictReader(fh))
        return fila
    except Exception:
        return None


def hecho(ruta: Path, cap: int) -> bool:
    """¿Existe un resultado válido con el mismo presupuesto de nodos?"""
    fila = leer_resultado(ruta)
    if fila is None:
        return False
    if fila.get("estado") in ("error", "memoria_agotada"):
        return False
    try:
        return int(fila.get("max_nodos_usado", -1)) == int(cap)
    except (TypeError, ValueError):
        return False


def escribir_error(ruta_res: Path, ruta_arb: Path, fila: dict, variante: str,
                   repeat: int, cap: int, mensaje: str) -> None:
    """Escribe una fila de error con el mismo esquema que el ejecutor."""
    ruta_res.parent.mkdir(parents=True, exist_ok=True)
    ruta_arb.parent.mkdir(parents=True, exist_ok=True)
    columnas = CABECERA_RESULTADO.strip().split(",")
    datos = {c: 0 for c in columnas}
    datos.update(
        scenario_id=fila["scenario_id"],
        suite=fila["suite"],
        variant=variante,
        repeat=repeat,
        seed=fila["seed"],
        estado="error",
        causa="error",
        n_refs=fila["n_refs"],
        n_plazas=int(fila["n_matches"]) * 3,
        max_nodos_usado=cap,
        mensaje=mensaje.replace(",", " ").replace("\n", " ")[:300],
    )
    with ruta_res.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columnas)
        w.writeheader()
        w.writerow(datos)
    with ruta_arb.open("w", newline="", encoding="utf-8") as fh:
        fh.write(CABECERA_ARBITROS)


# ---------------------------------------------------------------------------
# Compilación
# ---------------------------------------------------------------------------

def compilar(forzar: bool = True) -> None:
    EXE.parent.mkdir(parents=True, exist_ok=True)
    fuentes_algoritmos = sorted(str(p) for p in (ROOT / "src" / "algorithms").glob("*.cpp"))
    cmd = [
        "g++", "-std=c++20", "-O3", "-DNDEBUG", "-Wall", "-Wextra", "-Wpedantic",
        "-Iinclude", str(FUENTE.relative_to(ROOT)),
        *[str(Path(p).relative_to(ROOT)) for p in fuentes_algoritmos],
        "-o", str(EXE.relative_to(ROOT)),
    ]
    if not forzar and EXE.exists() and EXE.stat().st_mtime >= FUENTE.stat().st_mtime:
        return
    print("Compilando ejecutor:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


# ---------------------------------------------------------------------------
# Presupuestos de nodos
# ---------------------------------------------------------------------------

def stride_arena(n_refs: int) -> int:
    return ((24 + 4 * n_refs + 7) // 8) * 8


def high_cap(n_refs: int, factor: float = 1.0) -> int:
    """Límite alto por ejecución según memoria estimada por nodo.

    La estimación conservadora incluye el doble del bloque por la reserva
    geométrica de la arena, más tabla y lista abierta. El presupuesto se fija
    en 1,5 GB de estructuras; el piloto corrige el factor si el RSS real lo
    justifica.
    """
    bytes_por_nodo = 2 * stride_arena(n_refs) + 80
    return int(min(HIGH_CAP_MAX, factor * MEM_BYTES_OBJETIVO / bytes_por_nodo))


def cap_para(fila: dict, calibracion: dict) -> int:
    if fila["cap_class"] == "low":
        return int(calibracion["low_cap"])
    n = int(fila["n_refs"])
    caps = calibracion.get("high_caps", {})
    if str(n) in caps:
        return int(caps[str(n)])
    return high_cap(n, float(calibracion.get("high_factor", 1.0)))


# ---------------------------------------------------------------------------
# Ejecución de trabajos
# ---------------------------------------------------------------------------

def escribir_spec(fila: dict, variante: str, repeat: int, cap: int, ruta: Path) -> None:
    claves = [
        "scenario_id", "suite", "seed", "n_refs", "n_matches", "geography",
        "temporal", "pay", "constraints", "base_geo", "far_distance", "far_count",
    ]
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", encoding="utf-8") as fh:
        for k in claves:
            fh.write(f"{k}={fila[k]}\n")
        fh.write(f"variant={variante}\n")
        fh.write(f"repeat={repeat}\n")
        fh.write(f"max_nodes={cap}\n")


def ejecutar_trabajo(fila: dict, variante: str, repeat: int, cap: int,
                     spec_tmp: Path) -> str:
    """Ejecuta un trabajo o lo omite si ya está hecho. Devuelve skip/ok/error."""
    r_res = ruta_resultado(fila["scenario_id"], variante, repeat)
    r_arb = ruta_arbitros(fila["scenario_id"], variante, repeat)
    if hecho(r_res, cap) and r_arb.exists():
        return "skip"
    r_res.parent.mkdir(parents=True, exist_ok=True)
    r_arb.parent.mkdir(parents=True, exist_ok=True)
    escribir_spec(fila, variante, repeat, cap, spec_tmp)
    try:
        proc = subprocess.run(
            [str(EXE), "--spec", str(spec_tmp), "--resultado", str(r_res),
             "--arbitros", str(r_arb)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, timeout=TIMEOUT_SEG,
        )
    except subprocess.TimeoutExpired:
        escribir_error(r_res, r_arb, fila, variante, repeat, cap, "timeout supervisor")
        print(f"  TIMEOUT {fila['scenario_id']} {variante} r{repeat}", flush=True)
        return "error"
    if proc.returncode not in (0, 4):
        if not r_res.exists():
            escribir_error(r_res, r_arb, fila, variante, repeat, cap,
                           f"exit {proc.returncode}: {proc.stderr[-200:]}")
        print(f"  FALLO {fila['scenario_id']} {variante} r{repeat}: "
              f"exit={proc.returncode} {proc.stderr[-300:]}", flush=True)
        return "error"
    row = leer_resultado(r_res)
    if row is None:
        escribir_error(r_res, r_arb, fila, variante, repeat, cap, "sin fila de resultado")
        print(f"  FALLO sin resultado {fila['scenario_id']} {variante} r{repeat}", flush=True)
        return "error"
    if row.get("estado") in ("error", "memoria_agotada"):
        print(f"  ESTADO {row['estado']} {fila['scenario_id']} {variante} r{repeat}: "
              f"{row.get('mensaje', '')}", flush=True)
        return "error"
    return "ok"


def correr_trabajos(jobs: list[tuple[dict, str, int, int]], etiqueta: str,
                    detener_en_error: bool = True) -> Counter:
    """Ejecuta una lista de trabajos secuencialmente con progreso legible."""
    total = len(jobs)
    cuenta: Counter = Counter()
    t0 = time.monotonic()
    hechos = 0
    for fila, variante, repeat, cap in jobs:
        estado = ejecutar_trabajo(fila, variante, repeat, cap, TMP / "spec_ejecutor.txt")
        cuenta[estado] += 1
        if estado != "skip":
            hechos += 1
        if estado == "error" and detener_en_error:
            raise RuntimeError(f"trabajo con error: {fila['scenario_id']} {variante} r{repeat}")
        procesados = cuenta["skip"] + cuenta["ok"] + cuenta["error"]
        if hechos == 1 or hechos % 50 == 0 or procesados == total:
            transcurrido = time.monotonic() - t0
            ritmo = hechos / transcurrido if transcurrido > 0 else 0.0
            restantes = total - procesados
            eta = restantes / ritmo if ritmo > 0 else 0.0
            print(
                f"[{etiqueta}] {procesados}/{total} "
                f"(nuevos={hechos}, omitidos={cuenta['skip']}, errores={cuenta['error']}) "
                f"t={transcurrido:.0f}s ETA~{eta:.0f}s",
                flush=True,
            )
    return cuenta


# ---------------------------------------------------------------------------
# Piloto y calibración automática
# ---------------------------------------------------------------------------

def recolectar_piloto(filas_piloto: list[dict], calibracion: dict) -> list[dict]:
    """Lee solo los resultados del piloto que coinciden con el límite vigente."""
    out = []
    for fila in filas_piloto:
        cap = cap_para(fila, calibracion)
        for variante in VARIANTES:
            r = leer_resultado(ruta_resultado(fila["scenario_id"], variante, 0))
            if r is None:
                continue
            try:
                if int(r.get("max_nodos_usado", -1)) != cap:
                    continue
            except (TypeError, ValueError):
                continue
            out.append(r)
    return out


def ejecutar_piloto(filas: list[dict], forzar: bool = False) -> dict:
    if CALIBRACION.exists() and not forzar:
        with CALIBRACION.open(encoding="utf-8") as fh:
            cal = json.load(fh)
        print(f"Calibración ya existente: low_cap={cal['low_cap']}, "
              f"high_factor={cal.get('high_factor', 1.0):.3f}", flush=True)
        return cal

    seleccion = pilot_ids(filas)
    filas_piloto = [f for f in filas if f["scenario_id"] in seleccion]
    print(f"Piloto de calibración: {len(filas_piloto)} escenarios", flush=True)

    cal: dict = {"low_cap": LOW_CAP_INICIAL, "high_factor": 1.0, "high_caps": {}}

    # --- Límite bajo: subir si aparece censura en los escenarios de equidad ---
    for intento in range(3):
        jobs_bajos = []
        for fila in filas_piloto:
            if fila["cap_class"] != "low":
                continue
            cap = cap_para(fila, cal)
            for variante in VARIANTES:
                jobs_bajos.append((fila, variante, 0, cap))
        correr_trabajos(jobs_bajos, f"piloto_bajo_i{intento}")
        recolectados = recolectar_piloto(filas_piloto, cal)
        bajos = [r for r in recolectados
                 if next(f for f in filas_piloto
                         if f["scenario_id"] == r["scenario_id"])["cap_class"] == "low"]
        fatales = [r for r in bajos if r["estado"] in ("error", "memoria_agotada")]
        if fatales:
            raise RuntimeError(
                f"piloto bajo con fallo fatal: {fatales[0]['scenario_id']} "
                f"{fatales[0]['estado']} {fatales[0].get('mensaje', '')}")
        censurados = [r for r in bajos if r["estado"] != "optima"]
        print(f"  piloto bajo cap={cal['low_cap']}: "
              f"optimas={len(bajos)-len(censurados)}/{len(bajos)} "
              f"censuradas={len(censurados)}", flush=True)
        if censurados and cal["low_cap"] < LOW_CAP_MAX:
            cal["low_cap"] = min(LOW_CAP_MAX, cal["low_cap"] * 2)
            print(f"  censura detectada: se sube low_cap a {cal['low_cap']}", flush=True)
            continue
        break

    # --- Límite alto: comprobar RSS real y corregir el factor si hace falta ---
    altos = [f for f in filas_piloto if f["cap_class"] == "high"]
    for intento in range(3):
        cal["high_caps"] = {
            str(n): high_cap(n, float(cal["high_factor"]))
            for n in range(1, 65)
        }
        jobs_altos = []
        for fila in altos:
            cap = cap_para(fila, cal)
            for variante in VARIANTES:
                jobs_altos.append((fila, variante, 0, cap))
        if jobs_altos:
            correr_trabajos(jobs_altos, f"piloto_alto_i{intento}")
            recolectados = recolectar_piloto(filas_piloto, cal)
            err_altos = [r for r in recolectados
                         if next(f for f in filas_piloto
                                 if f["scenario_id"] == r["scenario_id"])["cap_class"] == "high"
                         and r["estado"] in ("error", "memoria_agotada")]
            if err_altos:
                if all(r["estado"] == "memoria_agotada" for r in err_altos):
                    cal["high_factor"] *= 0.7
                    print("  fallo de memoria en piloto alto: se reduce high_factor", flush=True)
                    continue
                raise RuntimeError(
                    f"piloto alto con error: {err_altos[0]['scenario_id']} "
                    f"{err_altos[0].get('mensaje', '')}")
            rss = max((int(float(r.get("rss_pico_kb") or 0))
                       for r in recolectados
                       if next(f for f in filas_piloto
                               if f["scenario_id"] == r["scenario_id"])["cap_class"] == "high"),
                      default=0)
            print(f"  piloto alto: rss_max={rss/1024:.1f} MiB "
                  f"(limite blando={RSS_SOFT_KB/1024:.0f} MiB)", flush=True)
            if rss > RSS_SOFT_KB:
                factor_nuevo = float(cal["high_factor"]) * (1_600_000 / rss)
                cal["high_factor"] = max(0.2, factor_nuevo)
                print(f"  RSS alto: se ajusta high_factor a {cal['high_factor']:.3f}", flush=True)
                continue
        break

    filas_por_id = {f["scenario_id"]: f for f in filas_piloto}
    recolectados = recolectar_piloto(filas_piloto, cal)
    resumen = {
        "n_filas": len(recolectados),
        "estados": dict(Counter(r["estado"] for r in recolectados)),
        "por_suite": {
            suite: dict(Counter(r["estado"] for r in recolectados
                                if filas_por_id[r["scenario_id"]]["suite"] == suite))
            for suite in sorted({f["suite"] for f in filas_piloto})
        },
        "rss_max_kb": max((int(float(r.get("rss_pico_kb") or 0)) for r in recolectados),
                          default=0),
        "ms_busqueda_max": max((float(r.get("ms_busqueda") or 0) for r in recolectados),
                               default=0.0),
    }
    cal["pilot"] = resumen
    cal["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with CALIBRACION.open("w", encoding="utf-8") as fh:
        json.dump(cal, fh, ensure_ascii=False, indent=2)
    print("Calibración guardada:", json.dumps(cal, ensure_ascii=False), flush=True)
    return cal


# ---------------------------------------------------------------------------
# Batería completa y resumen
# ---------------------------------------------------------------------------

def ejecutar_completa(filas: list[dict], cal: dict) -> None:
    jobs = []
    # Se ejecuta variante a variante y repetición a repetición para que el
    # progreso sea fácil de seguir y para que los trabajos pesados queden
    # repartidos a lo largo de la noche.
    for variante in VARIANTES:
        for repeat in (0, 1):
            for fila in filas:
                if repeat >= int(fila["repeats"]):
                    continue
                jobs.append((fila, variante, repeat, cap_para(fila, cal)))
    print(f"Batería completa: {len(jobs)} trabajos "
          f"({len(filas)} escenarios x 2 variantes x repeticiones)", flush=True)
    cuenta = correr_trabajos(jobs, "bateria_completa")
    print("Ejecución terminada:", dict(cuenta), flush=True)


def resumen_ficheros(filas: list[dict], cal: dict) -> None:
    conteo: Counter = Counter()
    por_suite: dict[str, Counter] = {}
    max_rss = 0
    for fila in filas:
        for variante in VARIANTES:
            for repeat in range(int(fila["repeats"])):
                r = leer_resultado(ruta_resultado(fila["scenario_id"], variante, repeat))
                if r is None:
                    conteo["pendiente"] += 1
                    continue
                conteo[r["estado"]] += 1
                por_suite.setdefault(fila["suite"], Counter())[r["estado"]] += 1
                max_rss = max(max_rss, int(float(r.get("rss_pico_kb") or 0)))
    print("Resumen de resultados:", dict(conteo), flush=True)
    for s, c in sorted(por_suite.items()):
        print(f"  {s}: {dict(c)}", flush=True)
    print(f"  RSS máximo observado: {max_rss/1024:.1f} MiB", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=["build", "pilot", "full", "status"])
    ap.add_argument("--forzar-calibracion", action="store_true")
    args = ap.parse_args()

    TMP.mkdir(parents=True, exist_ok=True)
    if args.modo == "build":
        compilar(forzar=True)
        return
    compilar(forzar=False)
    filas = cargar_manifiesto()
    if args.modo == "status":
        if CALIBRACION.exists():
            print(json.dumps(json.loads(CALIBRACION.read_text()), ensure_ascii=False, indent=2))
        resumen_ficheros(filas, {})
        return
    if args.modo == "pilot":
        ejecutar_piloto(filas, forzar=args.forzar_calibracion)
        return
    cal = ejecutar_piloto(filas, forzar=args.forzar_calibracion)
    ejecutar_completa(filas, cal)
    resumen_ficheros(filas, cal)


if __name__ == "__main__":
    main()
