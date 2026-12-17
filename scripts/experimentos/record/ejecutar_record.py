#!/usr/bin/env python3
"""Batería autónoma para buscar el techo de tamaño de Dijkstra.

Pensada para ejecutarse SIN OpenCode abierto y con el mínimo de aplicaciones
posible. Solo usa la biblioteca estándar de Python y el ejecutor C++
(`experiments/ejecutor.cpp`). No depende de numpy, pandas, matplotlib ni del
entorno virtual de análisis.

Qué hace
--------
1. Lee la RAM disponible real (`MemAvailable`) y apunta a un presupuesto de
   proceso de 4 GiB (4096 MiB) cuando la RAM libre lo permite, dejando solo
   un margen de seguridad pequeño (256 MiB por defecto). Cuanta más RAM libre
   haya, mayor será el límite de nodos (no hay un 9M fijo).
2. Deriva el máximo de nodos por número de árbitros a partir de un modelo de
   bytes por nodo ya contrastado con la batería de estrés y deja un margen para
   el sistema. Un vigilante lee el RSS del proceso trabajador y lo mata si se
   acerca al techo duro; esos trabajos quedan censurados por memoria, no como
   fallo del algoritmo.
3. Busca de forma adaptativa los récords de:
   - máximo de árbitros con M=2 partidos,
   - máximo de partidos/plazas para R=2, 3, 4, 5 y 6,
   - máximo equilibrado con R y M creciendo juntos (R ~ 1,25·M),
   - casos límite extra: máximo de árbitros con un solo partido (M=1).
   Para cada track obtiene el récord absoluto (al menos una semilla óptima),
   el robusto (las 3 semillas óptimas) y el conjunto (misma semilla óptima con
   ambas variantes).
4. Guarda cada trabajo en `historial.csv`; al relanzar la misma orden reanuda
   sin repetir lo ya demostrado. Si el presupuesto de memoria ha subido, los
   trabajos censurados se vuelven a probar con el límite nuevo.
5. Respeta un presupuesto de tiempo (`--horas`, 8 h por defecto) y escribe
   `records.csv`, `puntos_partida.csv` y `calibracion.json` aunque termine el
   tiempo.

Uso recomendado (desde una consola/TTY, sin OpenCode ni navegador abiertos):

    python3 scripts/experimentos/record/ejecutar_record.py --horas 8

La salida por defecto es `results/experimentos_record/`. Para generar las
figuras y el informe HTML a partir de los resultados:

    python3 scripts/experimentos/record/analisis_techo.py
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[3]
EXE = ROOT / "build" / "experimentos" / "ejecutor"
FUENTE = ROOT / "experiments" / "ejecutor.cpp"
VARIANTES = ["tiempo", "equidad-acomulativa"]
SEMILLAS_POR_CANDIDATO = 3

# Modelo de memoria por nodo. En la batería de estrés, con target_bytes de
# 1,9 GB, el peor RSS observado fue 1.925 GB (8,48M nodos, 12 árbitros):
# aproximadamente 1,013 veces target_bytes. Para aprovechar un presupuesto de
# proceso de ~4 GiB se fija target_bytes = presupuesto / 1,04; el pico esperado
# queda en ~0,974 del presupuesto y el vigilante duro mata al trabajador justo
# al llegar al presupuesto (4 GiB), dejando el margen de seguridad al sistema.
FACTOR_MODELO_RSS = 1.013
FACTOR_SEGURIDAD_MODELO = 1.04
MEMORIA_OBJETIVO_MB_DEFECTO = 4096.0
MARGEN_SEGURIDAD_MB_DEFECTO = 256.0


# ---------------------------------------------------------------------------
# Definición de tracks y puntos de partida verificados en la batería de estrés
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Track:
    id: str
    titulo: str
    modo: str                 # "refs", "matches", "balanced"
    fixed: int                # M fijo en refs; R fijo en matches; ignorado en balanced
    domain_max: int
    step0: int
    max_step: int
    baseline_t: int
    baseline_e: int
    baseline_both: int
    domain_note: str
    n_refs_fixed: int = 0

    def caso(self, param: int) -> tuple[int, int]:
        if self.modo == "refs":
            return param, self.fixed
        if self.modo == "matches":
            return self.n_refs_fixed, param
        # balanced: R = redondeo de 1,25 * M, con M como parámetro
        return (5 * param + 2) // 4, param

    def etiqueta(self, param: int) -> str:
        r, m = self.caso(param)
        return f"R{r}_M{m}"


TRACKS = [
    Track(
        id="refs_M2",
        titulo="Máximo de árbitros (M = 2 partidos)",
        modo="refs", fixed=2, domain_max=600,
        step0=8, max_step=64,
        baseline_t=48, baseline_e=48, baseline_both=48,
        domain_note="límite de capacidad del estado (600 árbitros)",
    ),
    Track(
        id="refs_M1",
        titulo="Extra: máximo de árbitros con M = 1 partido",
        modo="refs", fixed=1, domain_max=600,
        step0=8, max_step=64,
        baseline_t=0, baseline_e=0, baseline_both=0,
        domain_note="límite de capacidad del estado (600 árbitros)",
    ),
    Track(
        id="matches_R2",
        titulo="Extra: máximo de partidos/plazas con R = 2",
        modo="matches", fixed=0, n_refs_fixed=2, domain_max=20,
        step0=4, max_step=8,
        baseline_t=0, baseline_e=0, baseline_both=0,
        domain_note="límite de calendario de una jornada (10 rondas)",
    ),
    Track(
        id="matches_R3",
        titulo="Extra: máximo de partidos/plazas con R = 3",
        modo="matches", fixed=0, n_refs_fixed=3, domain_max=30,
        step0=4, max_step=8,
        baseline_t=0, baseline_e=0, baseline_both=0,
        domain_note="límite de calendario de una jornada (10 rondas)",
    ),
    Track(
        id="matches_R4",
        titulo="Máximo de partidos/plazas con R = 4",
        modo="matches", fixed=0, n_refs_fixed=4, domain_max=40,
        step0=4, max_step=8,
        baseline_t=32, baseline_e=16, baseline_both=16,
        domain_note="límite de calendario de una jornada (10 rondas)",
    ),
    Track(
        id="matches_R5",
        titulo="Máximo de partidos/plazas con R = 5",
        modo="matches", fixed=0, n_refs_fixed=5, domain_max=50,
        step0=4, max_step=8,
        baseline_t=32, baseline_e=12, baseline_both=12,
        domain_note="límite de calendario de una jornada (10 rondas)",
    ),
    Track(
        id="matches_R6",
        titulo="Máximo de partidos/plazas con R = 6",
        modo="matches", fixed=0, n_refs_fixed=6, domain_max=60,
        step0=4, max_step=8,
        baseline_t=32, baseline_e=0, baseline_both=0,
        domain_note="límite de calendario de una jornada (10 rondas)",
    ),
    Track(
        id="balanced",
        titulo="Máximo equilibrado (R ≈ 1,25·M)",
        modo="balanced", fixed=0, domain_max=400,
        step0=2, max_step=16,
        baseline_t=6, baseline_e=5, baseline_both=5,
        domain_note="límite de ubicaciones (R + M ≤ 1024) y del estado (R ≤ 600)",
    ),
]
TRACK_POR_ID = {t.id: t for t in TRACKS}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def log(msg: str) -> None:
    print(msg, flush=True)


def ahora_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fnv1a(texto: str) -> int:
    h = 1469598103934665603
    for c in texto.encode("utf-8"):
        h ^= c
        h = (h * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def seeds_de(track: Track, param: int) -> list[int]:
    base = 8_000_000 + fnv1a(f"{track.id}|{param}") % 1_000_000_000
    return [base + i * 10007 for i in range(SEMILLAS_POR_CANDIDATO)]


def leer_meminfo() -> tuple[float, float]:
    datos = {}
    with open("/proc/meminfo", encoding="utf-8") as fh:
        for linea in fh:
            if ":" in linea:
                k, v = linea.split(":", 1)
                datos[k.strip()] = float(v.strip().split()[0]) / 1024.0
    return datos.get("MemTotal", 0.0), datos.get("MemAvailable", 0.0)


def stride_arena(n_refs: int) -> int:
    return ((24 + 4 * n_refs + 7) // 8) * 8


def bytes_estimados_por_nodo(n_refs: int) -> int:
    # Mismo modelo que la calibración de estrés: doble bloque (reserva
    # geométrica de la arena) + 80 B de tabla/lista abierta por nodo.
    return 2 * stride_arena(n_refs) + 80


def cap_para(n_refs: int, cal: dict) -> int:
    bytes_nodo = bytes_estimados_por_nodo(n_refs)
    return max(100, int(cal["target_bytes"] // bytes_nodo))


def construir_calibracion(args) -> dict:
    """Calcula la calibración sin lanzar trabajos (también sirve para --solo-calibracion)."""
    total_mb, available_mb = leer_meminfo()
    margen = float(args.margen_seguridad_mb)
    objetivo_max = float(args.memoria_objetivo_mb)
    if args.presupuesto_mb is not None:
        process_budget_mb = float(args.presupuesto_mb)
        modo = "forzado_por_usuario"
        limitado_por_ram = False
    else:
        disponible_util = max(0.0, available_mb - margen)
        process_budget_mb = min(objetivo_max, disponible_util)
        modo = "automatico"
        limitado_por_ram = disponible_util < objetivo_max
    if process_budget_mb < 600:
        raise SystemExit(
            f"Presupuesto de proceso demasiado bajo ({process_budget_mb:.0f} MiB). "
            "Cierra Chrome/aplicaciones pesadas o ejecuta desde una TTY "
            "sin OpenCode abierto, o reduce --margen-seguridad-mb."
        )
    process_budget_bytes = process_budget_mb * 1024 * 1024
    target_bytes = int(process_budget_bytes / FACTOR_SEGURIDAD_MODELO)
    target_rss_mb = process_budget_mb * FACTOR_MODELO_RSS / FACTOR_SEGURIDAD_MODELO
    hard_rss_mb = process_budget_mb
    cal = {
        "timestamp": ahora_iso(),
        "modo": modo,
        "mem_total_mb": round(total_mb, 1),
        "mem_available_mb": round(available_mb, 1),
        "memoria_objetivo_mb": objetivo_max,
        "margen_seguridad_mb": margen,
        "process_budget_mb": round(process_budget_mb, 1),
        "target_rss_mb": round(target_rss_mb, 1),
        "hard_rss_mb": round(hard_rss_mb, 1),
        "target_bytes": target_bytes,
        "factor_modelo_rss": FACTOR_MODELO_RSS,
        "factor_seguridad_modelo": FACTOR_SEGURIDAD_MODELO,
        "limitado_por_ram_disponible": bool(limitado_por_ram),
        "formula_estimacion_bytes_nodo": "2 * stride_arena(R) + 80, stride = round_up_8(24 + 4R)",
        "cap_examples": {
            str(n): cap_para(n, {"target_bytes": target_bytes})
            for n in [4, 6, 10, 12, 16, 24, 32, 48, 64, 96, 128, 256, 600]
        },
        "nota": (
            "target_bytes = presupuesto_proceso / 1,04. El peor caso medido en "
            "estrés fue RSS ≈ 1,013 × target_bytes, por lo que el pico esperado "
            "es ~0,974 del presupuesto de proceso. El vigilante duro mata al "
            "trabajador al alcanzar el presupuesto de proceso, que ya excluye "
            "el margen de seguridad reservado al sistema."
        ),
    }
    return cal


def compilar_si_hace_falta(forzar: bool = False) -> None:
    EXE.parent.mkdir(parents=True, exist_ok=True)
    if not forzar and EXE.exists() and EXE.stat().st_mtime >= FUENTE.stat().st_mtime:
        return
    fuentes = sorted(str(p) for p in (ROOT / "src" / "algorithms").glob("*.cpp"))
    cmd = [
        "g++", "-std=c++20", "-O3", "-DNDEBUG", "-Wall", "-Wextra", "-Wpedantic",
        "-Iinclude", str(FUENTE.relative_to(ROOT)),
        *[str(Path(p).relative_to(ROOT)) for p in fuentes],
        "-o", str(EXE.relative_to(ROOT)),
    ]
    log("Compilando ejecutor: " + " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)


# ---------------------------------------------------------------------------
# Calibración de memoria
# ---------------------------------------------------------------------------

def calibrar(args, out_dir: Path) -> dict:
    cal = construir_calibracion(args)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "calibracion.json").open("w", encoding="utf-8") as fh:
        json.dump(cal, fh, ensure_ascii=False, indent=2)

    log("=" * 78)
    log("Presupuesto de memoria de esta ejecución")
    log(f"  RAM total: {cal['mem_total_mb']:.0f} MiB | disponible ahora: "
        f"{cal['mem_available_mb']:.0f} MiB")
    log(f"  presupuesto de proceso: {cal['process_budget_mb']:.0f} MiB "
        f"(objetivo {cal['memoria_objetivo_mb']:.0f} MiB, margen de seguridad "
        f"{cal['margen_seguridad_mb']:.0f} MiB, modo {cal['modo']})")
    log(f"  RSS modelado esperado: {cal['target_rss_mb']:.0f} MiB | "
        f"techo duro vigilado: {cal['hard_rss_mb']:.0f} MiB")
    log("  límites de nodos por nº de árbitros: " + ", ".join(
        f"{n}->{cap:,}" for n, cap in cal["cap_examples"].items()
        if int(n) in (4, 10, 12, 16, 32, 48, 64, 128, 600)
    ))
    if cal["modo"] == "automatico" and cal.get("limitado_por_ram_disponible"):
        log(f"  AVISO: la RAM libre ({cal['mem_available_mb']:.0f} MiB) no permite "
            f"llegar al objetivo de {cal['memoria_objetivo_mb']:.0f} MiB.")
        log("  El presupuesto se ha limitado a lo disponible menos el margen de")
        log("  seguridad. Cierra Chrome/aplicaciones pesadas o ejecuta desde TTY.")
    log("=" * 78)
    return cal


# ---------------------------------------------------------------------------
# Ejecución de un trabajo y vigilante de RSS
# ---------------------------------------------------------------------------

CABECERA_HISTORIAL = [
    "timestamp", "track", "variant", "param", "size_label", "n_refs",
    "n_matches", "n_plazas", "seed", "estado", "optima", "nodos_creados",
    "ms_busqueda_ms", "rss_pico_mb", "rss_supervisor_mb", "cap_nodos",
    "nota",
]


def leer_rss_kb(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
            for linea in fh:
                if linea.startswith("VmRSS:"):
                    return int(linea.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def escribir_spec(ruta: Path, track: Track, param: int, variant: str,
                  seed: int, cap: int) -> None:
    r, m = track.caso(param)
    campos = {
        "scenario_id": f"REC_{track.id}_{track.etiqueta(param)}_{variant}_s{seed}",
        "suite": "record",
        "variant": variant,
        "seed": seed,
        "repeat": 0,
        "n_refs": r,
        "n_matches": m,
        "geography": "dispersed",
        "temporal": "short",
        "pay": "heterogeneous",
        "constraints": "none",
        "base_geo": "compact",
        "far_distance": 0,
        "far_count": 0,
        "max_nodes": cap,
    }
    with ruta.open("w", encoding="utf-8") as fh:
        for k, v in campos.items():
            fh.write(f"{k}={v}\n")


def ejecutar_worker(spec: Path, res: Path, arb: Path, cap: int, cal: dict,
                    timeout_s: float) -> dict:
    """Lanza el ejecutor con vigilante de RSS. Devuelve un resultado normalizado."""
    hard_kb = int(cal["hard_rss_mb"] * 1024)
    res.parent.mkdir(parents=True, exist_ok=True)
    arb.parent.mkdir(parents=True, exist_ok=True)
    if res.exists():
        try:
            res.unlink()
        except OSError:
            pass
    t0 = time.monotonic()
    proc = subprocess.Popen(
        [str(EXE), "--spec", str(spec), "--resultado", str(res), "--arbitros", str(arb)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    rss_max_kb = 0
    motivo = ""
    while proc.poll() is None:
        rss = leer_rss_kb(proc.pid)
        rss_max_kb = max(rss_max_kb, rss)
        if rss > hard_kb:
            motivo = "memoria_supervisor"
            try:
                proc.terminate()
            except OSError:
                pass
            time.sleep(0.25)
            if proc.poll() is None:
                proc.kill()
            break
        if time.monotonic() - t0 > timeout_s:
            motivo = "timeout_supervisor"
            try:
                proc.kill()
            except OSError:
                pass
            break
        time.sleep(0.02)
    try:
        _, err = proc.communicate(timeout=5)
    except Exception:
        err = ""
    ms = (time.monotonic() - t0) * 1000.0
    rss_sup_mb = rss_max_kb / 1024.0
    if motivo:
        return {
            "estado": motivo, "optima": 0, "nodos_creados": 0,
            "ms_busqueda_ms": ms, "rss_pico_mb": rss_sup_mb,
            "rss_supervisor_mb": rss_sup_mb, "cap_nodos": cap,
            "nota": (err or "").replace("\n", " ")[-180:],
        }
    if res.exists():
        try:
            with res.open(encoding="utf-8", newline="") as fh:
                row = next(csv.DictReader(fh))
            return {
                "estado": row.get("estado", "error"),
                "optima": int(float(row.get("optima") or 0)),
                "nodos_creados": int(float(row.get("nodos_creados") or 0)),
                "ms_busqueda_ms": float(row.get("ms_busqueda") or 0.0),
                "rss_pico_mb": float(row.get("rss_pico_kb") or 0.0) / 1024.0,
                "rss_supervisor_mb": rss_sup_mb,
                "cap_nodos": int(float(row.get("max_nodos_usado") or cap)),
                "nota": row.get("mensaje", "")[:180],
            }
        except Exception as exc:
            return {
                "estado": "error_lectura", "optima": 0, "nodos_creados": 0,
                "ms_busqueda_ms": ms, "rss_pico_mb": rss_sup_mb,
                "rss_supervisor_mb": rss_sup_mb, "cap_nodos": cap,
                "nota": str(exc)[:180],
            }
    return {
        "estado": "error_sin_resultado", "optima": 0, "nodos_creados": 0,
        "ms_busqueda_ms": ms, "rss_pico_mb": rss_sup_mb,
        "rss_supervisor_mb": rss_sup_mb, "cap_nodos": cap,
        "nota": (err or f"exit {proc.returncode}")[-180:].replace("\n", " "),
    }


# ---------------------------------------------------------------------------
# Historial, caché y reloj
# ---------------------------------------------------------------------------

class TiempoAgotado(Exception):
    pass


class Contexto:
    def __init__(self, args, out_dir: Path, cal: dict, historial: dict):
        self.args = args
        self.out_dir = out_dir
        self.cal = cal
        self.historial = historial          # clave (track,variant,param,seed) -> fila
        self.inicio = time.monotonic()
        self.limite_s = float(args.horas) * 3600.0
        self.work = out_dir / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self.raw_dir = out_dir / "raw" / "resultados"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.max_rss_seen_mb = 0.0
        self.n_ejecutados = 0
        self.n_omitidos = 0

    def restante(self) -> float:
        return max(0.0, self.limite_s - (time.monotonic() - self.inicio))

    def comprobar_tiempo(self) -> None:
        if time.monotonic() - self.inicio >= self.limite_s:
            raise TiempoAgotado()

    def clave(self, track: Track, param: int, variant: str, seed: int):
        return (track.id, variant, int(param), int(seed))

    def obtener_o_ejecutar(self, track: Track, param: int, variant: str,
                           seed: int) -> dict:
        comprobar = self.comprobar_tiempo
        comprobar()
        n_refs, n_matches = track.caso(param)
        cap = cap_para(n_refs, self.cal)
        clave = self.clave(track, param, variant, seed)
        previa = self.historial.get(clave)
        if previa is not None:
            if int(previa.get("optima") or 0) == 1:
                self.n_omitidos += 1
                return previa
            try:
                cap_prev = int(previa.get("cap_nodos") or 0)
            except (TypeError, ValueError):
                cap_prev = 0
            estados_no_cacheables = {
                "error", "error_lectura", "error_sin_resultado",
                "memoria_supervisor", "timeout_supervisor",
            }
            if cap_prev >= cap and previa.get("estado") not in estados_no_cacheables:
                self.n_omitidos += 1
                return previa

        cap = cap_para(n_refs, self.cal)
        spec = self.work / "spec_actual.txt"
        res = self.raw_dir / f"{track.id}__{variant}__p{param}__s{seed}.csv"
        arb = self.work / "arbitros_actual.csv"
        escribir_spec(spec, track, param, variant, seed, cap)
        salida = ejecutar_worker(spec, res, arb, cap, self.cal, float(self.args.timeout_s))
        fila = {
            "timestamp": ahora_iso(),
            "track": track.id,
            "variant": variant,
            "param": int(param),
            "size_label": track.etiqueta(param),
            "n_refs": int(n_refs),
            "n_matches": int(n_matches),
            "n_plazas": int(3 * n_matches),
            "seed": int(seed),
            "estado": salida["estado"],
            "optima": int(salida["optima"]),
            "nodos_creados": int(salida["nodos_creados"]),
            "ms_busqueda_ms": round(float(salida["ms_busqueda_ms"]), 3),
            "rss_pico_mb": round(float(salida["rss_pico_mb"]), 2),
            "rss_supervisor_mb": round(float(salida["rss_supervisor_mb"]), 2),
            "cap_nodos": int(salida["cap_nodos"]),
            "nota": salida.get("nota", ""),
        }
        self.historial[clave] = fila
        self.n_ejecutados += 1
        self.max_rss_seen_mb = max(self.max_rss_seen_mb, fila["rss_pico_mb"],
                                     fila["rss_supervisor_mb"])
        self.append_historial(fila)
        etiqueta_corta = "Tiem" if variant == "tiempo" else "Equi"
        log(f"[{track.id:11s} {etiqueta_corta:4s}] {track.etiqueta(param):>9s} "
            f"seed={seed} -> {fila['estado']:20s} "
            f"nodos={fila['nodos_creados']:>9d}/{fila['cap_nodos']:<9d} "
            f"t={fila['ms_busqueda_ms']/1000:6.2f}s "
            f"rss={fila['rss_pico_mb']:7.1f}MiB "
            f"(quedan {self.restante()/60:5.1f} min de presupuesto)")
        if fila["estado"] in ("memoria_supervisor", "timeout_supervisor"):
            raise RuntimeError(
                f"el vigilante detuvo un trabajo ({fila['estado']}) en "
                f"{track.id} {variant} {track.etiqueta(param)} seed={seed}. "
                "Se guarda el progreso; reduce el presupuesto de memoria o "
                "--margen-seguridad-mb y relanza. Si fue memoria, el modelo de "
                "bytes por nodo necesita más margen."
            )
        return fila

    def append_historial(self, fila: dict) -> None:
        ruta = self.out_dir / "historial.csv"
        existe = ruta.exists()
        with ruta.open("a", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=CABECERA_HISTORIAL)
            if not existe:
                w.writeheader()
            w.writerow(fila)


def cargar_historial(ruta: Path) -> dict:
    datos: dict = {}
    if not ruta.exists():
        return datos
    try:
        with ruta.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    clave = (row["track"], row["variant"], int(row["param"]),
                             int(row["seed"]))
                except (KeyError, ValueError):
                    continue
                datos[clave] = row  # la última ejecución manda
    except Exception as exc:
        log(f"Aviso leyendo historial existente: {exc}")
    return datos


# ---------------------------------------------------------------------------
# Evaluación y búsqueda adaptativa
# ---------------------------------------------------------------------------

def evaluar_param(ctx: Contexto, track: Track, param: int, variant: str) -> dict:
    """Ejecuta/recupera las 3 semillas del candidato para una variante."""
    seeds = seeds_de(track, param)
    filas = []
    for seed in seeds:
        fila = ctx.obtener_o_ejecutar(track, param, variant, seed)
        if fila.get("estado") in ("error", "error_lectura", "error_sin_resultado"):
            # Un error de infraestructura no debe contar como censura científica.
            raise RuntimeError(f"error de ejecucion en {track.id} {variant} "
                               f"param={param} seed={seed}: {fila.get('nota')}")
        filas.append(fila)
    n_opt = sum(1 for f in filas if int(f.get("optima") or 0) == 1)
    return {"param": param, "n_opt": n_opt, "n_total": len(filas),
            "robusto": n_opt == len(filas), "rows": filas,
            "seeds": seeds}


def evaluar_ambos(ctx: Contexto, track: Track, param: int) -> dict:
    """Ejecuta ambos variantes sobre las mismas semillas y cuenta pares óptimos."""
    t = evaluar_param(ctx, track, param, "tiempo")
    e = evaluar_param(ctx, track, param, "equidad-acomulativa")
    seeds = seeds_de(track, param)
    n_both = 0
    for seed in seeds:
        ft = ctx.historial.get(ctx.clave(track, param, "tiempo", seed), {})
        fe = ctx.historial.get(ctx.clave(track, param, "equidad-acomulativa", seed), {})
        if int(ft.get("optima") or 0) == 1 and int(fe.get("optima") or 0) == 1:
            n_both += 1
    return {"param": param, "n_both": n_both, "n_opt_t": t["n_opt"],
            "n_opt_e": e["n_opt"], "n_total": len(seeds)}


def buscar_variante(ctx: Contexto, track: Track, variant: str,
                    base: Optional[int] = None) -> dict:
    """Escalera exponencial + refinamiento binario hasta agotar tiempo/dominio.

    Devuelve el mayor parámetro con al menos una semilla óptima dentro de lo
    probado. El refinamiento se detiene si dos candidatos consecutivos fallan
    (estancamiento) o cuando el intervalo queda en un solo entero.
    """
    if base is None:
        base = track.baseline_t if variant == "tiempo" else track.baseline_e
    lo = int(base)
    hi: Optional[int] = None
    step = track.step0
    motivo = "sin_exito"
    tested_upper: Optional[int] = None

    # Fase 1: escalera exponencial desde el punto de partida conocido.
    while True:
        cand = lo + step
        if cand > track.domain_max:
            if lo < track.domain_max:
                cand = track.domain_max
                if tested_upper == cand:
                    hi = cand
                    motivo = "dominio"
                    break
            else:
                hi = lo
                motivo = "dominio"
                break
        res = evaluar_param(ctx, track, cand, variant)
        tested_upper = cand
        if res["n_opt"] > 0:
            lo = cand
            motivo = "exito_en_dominio" if cand == track.domain_max else "en_progreso"
            if lo >= track.domain_max:
                hi = lo
                motivo = "limite_de_calendario" if track.modo == "matches" else "limite_de_dominio"
                break
            step = min(track.max_step, max(1, step * 2))
            continue
        hi = cand
        motivo = "fallo_en_sonda"
        break

    # Fase 2: refinamiento binario si la sonda cayó por debajo del techo.
    fallos_consecutivos = 0
    if hi is not None and hi > lo:
        while hi - lo > 1:
            if fallos_consecutivos >= 2:
                motivo = "estancamiento_dos_fallos_consecutivos"
                break
            mid = (lo + hi) // 2
            res = evaluar_param(ctx, track, mid, variant)
            if res["n_opt"] > 0:
                lo = mid
                fallos_consecutivos = 0
                motivo = "refinado"
            else:
                hi = mid
                fallos_consecutivos += 1
                motivo = "refinado_con_fallos"
        if hi - lo == 1 and fallos_consecutivos < 2:
            motivo = "frontera_refinada"
    return {"lo": int(lo), "hi": int(hi), "motivo": motivo,
            "limite_alcanzado": bool(lo >= track.domain_max)}


def buscar_ambos(ctx: Contexto, track: Track, upper_t: int, upper_e: int) -> dict:
    """Busca el mayor tamaño con al menos una semilla óptima en ambas variantes."""
    base = int(track.baseline_both)
    upper = min(int(upper_t), int(upper_e), track.domain_max)
    if upper <= base:
        return {"lo": base, "hi": upper, "motivo": "cota_individual"}
    # Si el límite superior ya es un éxito conjunto, no hay que refinar.
    if base == 0:
        lo = 0
    else:
        lo = base
    hi: Optional[int] = None
    step = track.step0

    while True:
        cand = lo + step
        if cand > upper:
            if lo < upper:
                cand = upper
            else:
                hi = lo
                break
        res = evaluar_ambos(ctx, track, cand)
        if res["n_both"] > 0:
            lo = cand
            if lo >= upper:
                hi = lo
                break
            step = min(track.max_step, max(1, step * 2))
            continue
        hi = cand
        break

    fallos = 0
    if hi is not None and hi > lo and lo < upper:
        while hi - lo > 1:
            if fallos >= 2:
                break
            mid = (lo + hi) // 2
            res = evaluar_ambos(ctx, track, mid)
            if res["n_both"] > 0:
                lo = mid
                fallos = 0
            else:
                hi = mid
                fallos += 1
    # Si el intervalo llegó a upper con éxito en la sonda, hi==lo==upper.
    # Si no se probó upper y lo<upper, el máximo demostrado sigue siendo lo.
    return {"lo": int(lo), "hi": int(hi), "motivo": "conjunto"}


# ---------------------------------------------------------------------------
# Puntos de partida y records.csv
# ---------------------------------------------------------------------------

CABECERA_PUNTOS = [
    "track", "variant", "baseline_param", "n_refs", "n_matches", "n_plazas",
    "domain_max", "domain_note", "fuente",
]
CABECERA_RECORDS = [
    "track", "record_type", "variant", "param", "n_refs", "n_matches",
    "n_plazas", "seed_example", "seeds_ok", "seeds_tested", "source",
    "domain_max", "nota",
]


def escribir_puntos_partida(out_dir: Path) -> None:
    with (out_dir / "puntos_partida.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CABECERA_PUNTOS)
        w.writeheader()
        for track in TRACKS:
            for variant, base in [
                ("tiempo", track.baseline_t),
                ("equidad-acomulativa", track.baseline_e),
                ("ambos", track.baseline_both),
            ]:
                r, m = track.caso(base) if base > 0 else (0, 0)
                # Para el punto de partida de ambos se usa el caso del track.
                if variant == "ambos" and base > 0:
                    r, m = track.caso(base)
                w.writerow({
                    "track": track.id, "variant": variant,
                    "baseline_param": base,
                    "n_refs": r, "n_matches": m, "n_plazas": 3 * m,
                    "domain_max": track.domain_max,
                    "domain_note": track.domain_note,
                    "fuente": "bateria_estres" if base > 0 else "sin_exito_previo",
                })


def escribir_records(ctx: Contexto) -> list[dict]:
    out: list[dict] = []
    hist = ctx.historial

    def filas_completas(track: Track, param: int, variant: str) -> list[dict] | None:
        seeds = seeds_de(track, param)
        filas = []
        for s in seeds:
            row = hist.get((track.id, variant, param, s))
            if row is None:
                return None
            filas.append(row)
        return filas

    def añadir(track, rtype, variant, param, seed_example, ok, total, source, nota):
        r, m = track.caso(param) if param > 0 else (0, 0)
        out.append({
            "track": track.id, "record_type": rtype, "variant": variant,
            "param": int(param), "n_refs": int(r), "n_matches": int(m),
            "n_plazas": int(3 * m), "seed_example": seed_example,
            "seeds_ok": ok, "seeds_tested": total, "source": source,
            "domain_max": track.domain_max, "nota": nota,
        })

    for track in TRACKS:
        # --- Récords individuales por variante ---
        for variant in VARIANTES:
            base = track.baseline_t if variant == "tiempo" else track.baseline_e
            params = sorted({k[2] for k in hist if k[0] == track.id and k[1] == variant})
            exitos: list[tuple[int, list[dict]]] = []
            robustos: list[tuple[int, list[dict]]] = []
            for p in params:
                fs = filas_completas(track, p, variant)
                if fs is None:
                    continue
                ok = [f for f in fs if int(f.get("optima") or 0) == 1]
                if ok:
                    exitos.append((p, fs))
                    if len(ok) == len(fs):
                        robustos.append((p, fs))
            nuevo_abs = max((p for p, _ in exitos), default=None)
            if nuevo_abs is not None and nuevo_abs > base:
                fs = dict(exitos)[nuevo_abs]
                seed_ok = next(f["seed"] for f in fs if int(f.get("optima") or 0) == 1)
                ok = sum(1 for f in fs if int(f.get("optima") or 0) == 1)
                note = ("límite de calendario del generador" if track.modo == "matches"
                        and nuevo_abs >= track.domain_max else
                        "límite de dominio" if nuevo_abs >= track.domain_max else "frontera refinada")
                añadir(track, "absoluto", variant, nuevo_abs, seed_ok, ok, len(fs), "nuevo", note)
            elif base > 0:
                añadir(track, "absoluto", variant, base, "", "", "", "bateria_estres",
                       "punto de partida verificado en estrés (2 semillas)")
            else:
                añadir(track, "absoluto", variant, 0, "", 0, 0, "sin_exito", "sin éxito probado")
            if robustos:
                p, fs = max(robustos, key=lambda x: x[0])
                añadir(track, "robusto", variant, p, fs[0]["seed"], len(fs), len(fs),
                       "nuevo", "3/3 semillas óptimas")
            # --- Récord conjunto (misma semilla óptima con ambas variantes) ---
            ambos: list[tuple[int, int]] = []
            for p in sorted({k[2] for k in hist if k[0] == track.id}):
                fs_t = filas_completas(track, p, "tiempo")
                fs_e = filas_completas(track, p, "equidad-acomulativa")
                if fs_t is None or fs_e is None:
                    continue
                seeds = seeds_de(track, p)
                n_both = sum(
                    1 for s in seeds
                    if int(hist[(track.id, "tiempo", p, s)].get("optima") or 0) == 1
                    and int(hist[(track.id, "equidad-acomulativa", p, s)].get("optima") or 0) == 1
                )
                if n_both > 0:
                    ambos.append((p, n_both))
            nuevo_both = max((p for p, _ in ambos), default=None)
            base_both = track.baseline_both
            if nuevo_both is not None and nuevo_both > base_both:
                seed_ex = ""
                p = nuevo_both
                for s in seeds_de(track, p):
                    ft = hist[(track.id, "tiempo", p, s)]
                    fe = hist[(track.id, "equidad-acomulativa", p, s)]
                    if int(ft.get("optima") or 0) == 1 and int(fe.get("optima") or 0) == 1:
                        seed_ex = s
                        break
                ok = dict(ambos)[nuevo_both]
                añadir(track, "conjunto", "ambos", nuevo_both, seed_ex, ok, 3, "nuevo",
                       "misma semilla óptima con ambas variantes")
            elif base_both > 0:
                añadir(track, "conjunto", "ambos", base_both, "", "", "", "bateria_estres",
                       "punto de partida verificado en estrés")
            else:
                añadir(track, "conjunto", "ambos", 0, "", 0, 0, "sin_exito", "sin éxito probado")

    with (ctx.out_dir / "records.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CABECERA_RECORDS)
        w.writeheader()
        for row in out:
            w.writerow(row)
    return out


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="Búsqueda autónoma del techo de tamaño de Dijkstra (sin OpenCode)."
    )
    ap.add_argument("--horas", type=float, default=8.0,
                    help="presupuesto de pared para esta ejecución (por defecto 8 h)")
    ap.add_argument("--memoria-objetivo-mb", type=float,
                    default=MEMORIA_OBJETIVO_MB_DEFECTO,
                    help="presupuesto de proceso objetivo en MiB (por defecto 4096)")
    ap.add_argument("--margen-seguridad-mb", type=float,
                    default=MARGEN_SEGURIDAD_MB_DEFECTO,
                    help="RAM mínima que se deja libre al sistema (por defecto 256 MiB)")
    ap.add_argument("--presupuesto-mb", type=float, default=None,
                    help="forzar presupuesto de proceso; útil solo para pruebas")
    ap.add_argument("--solo-calibracion", action="store_true",
                    help="calcula y muestra la calibración sin lanzar trabajos")
    ap.add_argument("--timeout-s", type=float, default=600.0,
                    help="timeout de infraestructura por trabajo (por defecto 600 s)")
    ap.add_argument("--salida", type=Path, default=None,
                    help="directorio de salida (por defecto results/experimentos_record)")
    args = ap.parse_args()

    out_dir = (args.salida or (ROOT / "results" / "experimentos_record")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "raw" / "resultados").mkdir(parents=True, exist_ok=True)
    (out_dir / "work").mkdir(parents=True, exist_ok=True)

    if args.solo_calibracion:
        cal = construir_calibracion(args)
        log("Calibración en seco (sin lanzar trabajos):")
        log(json.dumps(cal, ensure_ascii=False, indent=2))
        return 0

    compilar_si_hace_falta()
    cal = calibrar(args, out_dir)
    escribir_puntos_partida(out_dir)
    historial = cargar_historial(out_dir / "historial.csv")
    log(f"Historial previo: {len(historial)} trabajos registrados; "
        f"se reutilizarán los óptimos y los censurados con límite suficiente.")
    ctx = Contexto(args, out_dir, cal, historial)

    inicio_iso = ahora_iso()
    log(f"Inicio de búsqueda: {inicio_iso} | presupuesto {args.horas:.2f} h")

    parcial_por_tiempo = False
    try:
        for track in TRACKS:
            log("-" * 78)
            log(f"TRACK {track.id}: {track.titulo} "
                f"(dominio hasta {track.domain_max}; {track.domain_note})")
            res_t = buscar_variante(ctx, track, "tiempo", track.baseline_t)
            log(f"  [Tiempo] récord actual: param={res_t['lo']} "
                f"({track.etiqueta(res_t['lo'])}) motivo={res_t['motivo']}")
            res_e = buscar_variante(ctx, track, "equidad-acomulativa", track.baseline_e)
            log(f"  [Equidad] récord actual: param={res_e['lo']} "
                f"({track.etiqueta(res_e['lo'])}) motivo={res_e['motivo']}")
            res_b = buscar_ambos(ctx, track, res_t["lo"], res_e["lo"])
            log(f"  [Ambas] récord actual: param={res_b['lo']} "
                f"({track.etiqueta(res_b['lo']) if res_b['lo'] > 0 else 'sin récord'})")
    except TiempoAgotado:
        parcial_por_tiempo = True
        log("=" * 78)
        log("TIEMPO AGOTADO: se guarda el progreso y los récords parciales.")
        log("Vuelve a lanzar la misma orden para continuar donde se quedó.")
        log("=" * 78)
    except RuntimeError as exc:
        log(f"ERROR DE EJECUCIÓN: {exc}")
        log("Se guardará el progreso ya completado; revisa el historial.")
        parcial_por_tiempo = True

    registros = escribir_records(ctx)
    resumen_sesion = {
        "inicio": inicio_iso,
        "fin": ahora_iso(),
        "horas_solicitadas": float(args.horas),
        "parcial_por_tiempo": bool(parcial_por_tiempo),
        "presupuesto_forzado": args.presupuesto_mb is not None,
        "n_trabajos_nuevos": int(ctx.n_ejecutados),
        "n_trabajos_reutilizados": int(ctx.n_omitidos),
        "n_trabajos_historial": int(len(ctx.historial)),
        "rss_max_visto_mb": round(float(ctx.max_rss_seen_mb), 1),
        "mem_total_mb": cal["mem_total_mb"],
        "mem_disponible_mb": cal["mem_available_mb"],
        "presupuesto_proceso_mb": cal["process_budget_mb"],
        "objetivo_memoria_mb": cal["memoria_objetivo_mb"],
        "margen_seguridad_mb": cal["margen_seguridad_mb"],
        "objetivo_rss_mb": cal["target_rss_mb"],
        "techo_duro_rss_mb": cal["hard_rss_mb"],
        "limitado_por_ram_disponible": cal.get("limitado_por_ram_disponible", False),
    }
    with (out_dir / "sesion_ultima.json").open("w", encoding="utf-8") as fh:
        json.dump(resumen_sesion, fh, ensure_ascii=False, indent=2)
    log("-" * 78)
    log("Récords actuales (resumen):")
    for row in registros:
        if row["record_type"] == "absoluto":
            log(f"  {row['track']:11s} {row['variant']:22s} "
                f"param={row['param']:>4} R={row['n_refs']:>3} M={row['n_matches']:>3} "
                f"plazas={row['n_plazas']:>3} fuente={row['source']}")
    log("-" * 78)
    log(f"Trabajos nuevos en esta sesión: {ctx.n_ejecutados}; "
        f"reutilizados: {ctx.n_omitidos}; "
        f"RSS máximo visto: {ctx.max_rss_seen_mb:.1f} MiB; "
        f"sesión {'PARCIAL (tiempo agotado)' if parcial_por_tiempo else 'completada'}")
    log(f"Salida: {out_dir}")
    log(f"Fin: {ahora_iso()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("\nInterrumpido por el usuario. El historial ya está guardado; "
            "puedes relanzar la misma orden para continuar.")
        sys.exit(130)
