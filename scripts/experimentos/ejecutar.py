#!/usr/bin/env python3
"""Supervisor de la batería experimental (Tiempo vs Equidad acumulativa).

Este script es el punto de entrada de la batería de `scripts/experimentos/`.
No modifica el buscador ni el CLI: compila el ejecutor C++ aislado
(`experiments/ejecutor.cpp`), genera/lee el manifiesto de escenarios y lanza
los trabajos de forma secuencial y reanudable. El análisis posterior es otro
script (`scripts/experimentos/analisis.py`).

Comandos (el primero es obligatorio; usar `--help` para ver esta ayuda)
-----------------------------------------------------------------------
    python3 scripts/experimentos/ejecutar.py build
        Compila el ejecutor C++ en `build/experimentos/ejecutor` con
        `g++ -std=c++20 -O3 -DNDEBUG -Wall -Wextra -Wpedantic` y termina.
        Siempre recompila (`forzar=True`); no ejecuta escenarios.

    python3 scripts/experimentos/ejecutar.py pilot [--forzar-calibracion]
        Lanza el piloto de calibración y escribe
        `results/experimentos/calibracion.json`. Ajusta automáticamente:
          * `low_cap`: presupuesto de nodos de los escenarios `low`
            (sensibles a la censura de la variante de equidad);
          * `high_caps` / `high_factor`: presupuesto de los escenarios `high`
            (escalabilidad con límite derivado de la memoria) corrigiendo el
            factor con el RSS real observado.
        Si ya existe `calibracion.json` y no se pasa `--forzar-calibracion`,
        reutiliza esa calibración sin repetir el piloto.

    python3 scripts/experimentos/ejecutar.py full [--forzar-calibracion]
        Ejecuta la batería completa. Primero obtiene la calibración (reutiliza
        la guardada o ejecuta el piloto) y después recorre todos los trabajos
        `escenario x variante x repetición`. Es reanudable: cada trabajo deja
        sus CSV en `results/experimentos/raw/` y se omite si ya existe un
        resultado válido con el mismo `max_nodos_usado`. Al final imprime un
        resumen de estados por suite y el RSS máximo.

    python3 scripts/experimentos/ejecutar.py status
        Muestra la calibración guardada (si existe) en JSON y un resumen de
        los CSV ya presentes: pendientes, óptimos, censurados, etc., por
        suite, además del RSS máximo observado. No lanza trabajos nuevos,
        aunque antes comprueba/compila el ejecutor y carga el manifiesto.

Opciones
--------
    --forzar-calibracion
        Solo afecta a `pilot` y `full`: ignora `calibracion.json` y repite el
        piloto desde `LOW_CAP_INICIAL` y `high_factor = 1.0`. Los trabajos del
        piloto ya existentes solo se reutilizan si coinciden en presupuesto.
    -h, --help
        Muestra la ayuda de `argparse` con los comandos y ejemplos.

Flujo interno
-------------
1. `compilar()` compila `experiments/ejecutor.cpp` + `src/algorithms/*.cpp`.
2. `cargar_manifiesto()` lee `results/experimentos/manifiesto.csv`; si no
   existe o cambió el esquema de columnas, lo regenera con `diseno.py`.
3. `ejecutar_piloto()` calibra `low_cap` y `high_caps`/`high_factor` y guarda
   `results/experimentos/calibracion.json`.
4. `ejecutar_completa()` lanza todos los trabajos con `correr_trabajos()`.
5. Cada trabajo invoca al ejecutor C++ como
       build/experimentos/ejecutor --spec <tmp> \
           --resultado <csv_resultado> --arbitros <csv_arbitros>
   donde `--spec` es un fichero temporal `clave=valor` en `/tmp/opencode`
   escrito por `escribir_spec()`. El ejecutor devuelve 0 si terminó bien y 4
   si marcó `error`/`memoria_agotada` en el CSV (el supervisor lee la fila y
   lo clasifica como error); cualquier otro código es un fallo del proceso.

Salidas principales
-------------------
- `results/experimentos/manifiesto.csv`: escenarios generados por `diseno.py`.
- `results/experimentos/calibracion.json`: límites de nodos y resumen del
  piloto (`low_cap`, `high_factor`, `high_caps`, `pilot`, `timestamp`).
- `results/experimentos/raw/resultados/<variante>/<escenario>__r<repeat>.csv`:
  una fila de métricas por trabajo.
- `results/experimentos/raw/arbitros/<variante>/<escenario>__r<repeat>.csv`:
  una fila por árbitro del trabajo.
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

# `diseno.py` (misma carpeta) define el manifiesto de escenarios: columnas
# esperadas, generación determinista y selección de los escenarios del piloto.
from diseno import COLUMNAS, generar_manifiesto, pilot_ids, escribir_manifiesto

# --- Rutas de la batería ---------------------------------------------------
# `ROOT` es la raíz del repositorio: este fichero vive en
# `scripts/experimentos/`, de ahí `parents[2]`.
ROOT = Path(__file__).resolve().parents[2]
# Resultados de esta batería (no versionados). Todo lo que se genera aquí se
# puede borrar para empezar de cero; el supervisor es reanudable.
RESULTS = ROOT / "results" / "experimentos"
RAW = RESULTS / "raw"
# CSV de métricas del trabajo (una fila) y de métricas por árbitro (varias).
RESULTADOS = RAW / "resultados"
ARBITROS = RAW / "arbitros"
# Manifiesto de escenarios y JSON de calibración del piloto.
MANIFIESTO = RESULTS / "manifiesto.csv"
CALIBRACION = RESULTS / "calibracion.json"
# Ejecutor C++ aislado que se compila y su fuente principal.
EXE = ROOT / "build" / "experimentos" / "ejecutor"
FUENTE = ROOT / "experiments" / "ejecutor.cpp"
# Directorio temporal donde se escribe el `--spec` de cada trabajo.
TMP = Path("/tmp/opencode")

# Variantes que compara esta batería. `equidad-media` queda fuera porque
# todavía no está implementada en el buscador.
VARIANTES = ["tiempo", "equidad-acomulativa"]

# --- Presupuestos de nodos -------------------------------------------------
# El manifiesto clasifica cada escenario como `low` (sensible a la censura de
# equidad) o `high` (escalabilidad, con límite derivado de la memoria):
#  * `low_cap` empieza en LOW_CAP_INICIAL y el piloto lo duplica hasta
#    LOW_CAP_MAX mientras detecte escenarios censurados en `low`.
#  * `high` se calcula con `high_cap()` a partir de MEM_BYTES_OBJETIVO y se
#    acota a HIGH_CAP_MAX; el piloto reduce `high_factor` si el RSS supera
#    RSS_SOFT_KB o si aparece `memoria_agotada`.
LOW_CAP_INICIAL = 1_500_000
LOW_CAP_MAX = 4_000_000
HIGH_CAP_MAX = 7_000_000
MEM_BYTES_OBJETIVO = 1_500_000_000
RSS_SOFT_KB = 1_800_000
# Tiempo máximo de un trabajo antes de que el supervisor lo marque como
# timeout y escriba una fila de error (segundos).
TIMEOUT_SEG = 180

# --- Esquemas CSV ----------------------------------------------------------
# Deben coincidir con las cabeceras que escribe `experiments/ejecutor.cpp`;
# `escribir_error()` usa el mismo esquema para dejar constancia de timeouts o
# fallos del proceso. La cabecera de árbitros se escribe aunque no haya filas.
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
    """Devuelve las filas del manifiesto de escenarios.

    Si `manifiesto.csv` no existe, está vacío o sus columnas no coinciden con
    las de `diseno.COLUMNAS`, lo regenera con `generar_manifiesto()` y lo
    escribe en disco. Cada fila es un `dict` con los parámetros del escenario
    y las columnas `repeats`, `cap_class`, etc. que consume el supervisor.
    """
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
    """CSV de métricas principales del trabajo (una fila)."""
    return RESULTADOS / variante / f"{scenario_id}__r{repeat}.csv"


def ruta_arbitros(scenario_id: str, variante: str, repeat: int) -> Path:
    """CSV de métricas por árbitro del trabajo (incluye árbitros inactivos)."""
    return ARBITROS / variante / f"{scenario_id}__r{repeat}.csv"


def leer_resultado(ruta: Path) -> dict | None:
    """Lee la primera fila del CSV de resultado, o `None` si no se puede."""
    try:
        with ruta.open(encoding="utf-8", newline="") as fh:
            fila = next(csv.DictReader(fh))
        return fila
    except Exception:
        return None


def hecho(ruta: Path, cap: int) -> bool:
    """¿Existe un resultado válido con el mismo presupuesto de nodos?

    Un trabajo se considera terminado (y por tanto se omite en una reanudación)
    solo si su CSV existe, se puede leer, no está en estado `error` ni
    `memoria_agotada`, y su `max_nodos_usado` coincide con `cap`. Si cambia el
    presupuesto calibrado, el trabajo se vuelve a lanzar.
    """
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
    """Escribe una fila de error con el mismo esquema que el ejecutor.

    Se usa cuando el proceso C++ no llega a escribir su resultado (timeout,
    código de salida inesperado, CSV ilegible). El CSV de árbitros se deja
    solo con la cabecera para que el análisis posterior vea la pareja de
    ficheros completa y pueda tratar el trabajo como fallido.
    """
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
    """Compila `experiments/ejecutor.cpp` junto con `src/algorithms/*.cpp`.

    La salida es `build/experimentos/ejecutor`. Con `forzar=True` (comando
    `build`) se recompila siempre; con `forzar=False` (`pilot`, `full`,
    `status`) se omite si el ejecutable existe y no es más antiguo que
    `experiments/ejecutor.cpp`. Se usa `g++` con optimizaciones y `-DNDEBUG`
    para que el ejecutor de experimentos se comporte como una build release.
    """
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
    """Bytes que ocupa un nodo de la arena con `n_refs` árbitros.

    Coincide con `calcular_tam_bloque` del C++: cabecera de 24 B más 4 B por
    árbitro, redondeado a múltiplo de 8 B. Se usa para estimar la memoria de
    los escenarios `high`.
    """
    return ((24 + 4 * n_refs + 7) // 8) * 8


def high_cap(n_refs: int, factor: float = 1.0) -> int:
    """Límite alto por ejecución según memoria estimada por nodo.

    La estimación conservadora incluye el doble del bloque por la reserva
    geométrica de la arena, más 80 B por nodo de tabla y lista abierta:
        bytes_por_nodo = 2 * stride_arena(n_refs) + 80
        cap = min(HIGH_CAP_MAX, factor * MEM_BYTES_OBJETIVO / bytes_por_nodo)
    El presupuesto se fija en 1,5 GB de estructuras; el piloto corrige el
    factor si el RSS real lo justifica.
    """
    bytes_por_nodo = 2 * stride_arena(n_refs) + 80
    return int(min(HIGH_CAP_MAX, factor * MEM_BYTES_OBJETIVO / bytes_por_nodo))


def cap_para(fila: dict, calibracion: dict) -> int:
    """Presupuesto de nodos que le toca a un escenario según su clase.

    - `cap_class == "low"`: usa `low_cap` de la calibración (o del piloto en
      curso).
    - `cap_class == "high"`: usa el límite específico de su `n_refs` si ya
      está en `high_caps`; si no, lo estima con `high_cap()` y el
      `high_factor` actual.
    """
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
    """Escribe el fichero temporal `clave=valor` que lee `--spec` del C++.

    Incluye los parámetros del escenario que necesita `experiments/ejecutor.cpp`
    para regenerar la instancia sintética de forma determinista, más la
    variante, la repetición y el presupuesto de nodos (`max_nodes`).
    """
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
    """Ejecuta un trabajo o lo omite si ya está hecho. Devuelve skip/ok/error.

    Pasos:
    1. Calcula las rutas de sus dos CSV (`r_res` y `r_arb`). Si ya existe un
       resultado válido con el mismo `cap` y está el CSV de árbitros, devuelve
       `"skip"` (reanudación).
    2. Escribe el `--spec` temporal e invoca al ejecutor C++ con
       `--spec`, `--resultado` y `--arbitros`, con timeout `TIMEOUT_SEG`.
    3. Interpreta el resultado:
       - timeout → escribe fila de error y devuelve `"error"`;
       - código distinto de 0/4 sin CSV → escribe fila de error y `"error"`;
       - CSV ausente o `estado` en `error`/`memoria_agotada` → `"error"`;
       - en cualquier otro caso → `"ok"`.
       El código 4 del ejecutor significa que terminó pero marcó el error en
       su CSV, por eso se lee la fila antes de clasificarlo.
    """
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
    """Ejecuta una lista de trabajos secuencialmente con progreso legible.

    Cada elemento de `jobs` es `(fila_escenario, variante, repeat, cap)`.
    Devuelve un `Counter` con cuántos trabajos acabaron como `skip`, `ok` y
    `error`. Si `detener_en_error` es `True`, el primer trabajo con error
    aborta la tanda con `RuntimeError` (el CSV de error ya ha quedado escrito).
    El progreso se imprime al primer trabajo nuevo, cada 50 nuevos y al final,
    con tiempo transcurrido y ETA aproximada.
    """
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
    """Lee solo los resultados del piloto que coinciden con el límite vigente.

    Al subir o bajar un presupuesto durante la calibración, los CSV antiguos
    del piloto pueden seguir en disco con otro `max_nodos_usado`. Esta función
    los descarta para que los cálculos de censura y RSS usen exclusivamente
    los resultados del presupuesto actual.
    """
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
    """Ejecuta (o reutiliza) el piloto de calibración y devuelve la calibración.

    Si `calibracion.json` existe y `forzar` es `False`, carga y devuelve el
    JSON tal cual sin lanzar trabajos. En caso contrario selecciona con
    `pilot_ids()` los escenarios del piloto y ajusta dos cosas:

    1. **Límite bajo (`low_cap`)**: ejecuta los escenarios `low` de ambas
       variantes con el presupuesto actual (repetición 0). Si algún resultado
       no es `optima` (censura), duplica `low_cap` hasta `LOW_CAP_MAX` y
       repite, con un máximo de 3 intentos. Un `error` o `memoria_agotada`
       aborta el piloto.
    2. **Límite alto (`high_caps`/`high_factor`)**: calcula los presupuestos
       por número de árbitros (`n_refs` de 1 a 64) con `high_cap()` y ejecuta
       los escenarios `high`. Si hay `memoria_agotada`, reduce el factor
       (`*0.7`) y repite; si otro error aparece, aborta. Si el RSS pico
       supera `RSS_SOFT_KB`, reescala el factor para apuntar a ~1,6 GB de RSS
       (`factor * 1_600_000 / rss`, mínimo 0,2) y repite.

    Al terminar guarda en `results/experimentos/calibracion.json` el
    diccionario `cal` con `low_cap`, `high_factor`, `high_caps`, el resumen
    `pilot` (estados, por suite, RSS máximo y ms de búsqueda máximo) y
    `timestamp`.
    """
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
    # Hasta 3 intentos: en cada uno se ejecutan los escenarios `low` (ambas
    # variantes, repetición 0). Si el resultado no es óptimo en alguno, se
    # duplica `low_cap` (hasta LOW_CAP_MAX) y se vuelve a probar.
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
    # Se precalculan los límites de n_refs = 1..64; los escenarios `high` usan
    # el de su n_refs. Si hay memoria_agotada o RSS excesivo se reescala el
    # factor y se repite (hasta 3 intentos).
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

    # Resumen compacto del piloto para guardarlo junto a los límites.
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
    """Lanza la batería completa con los presupuestos ya calibrados.

    Construye la lista de trabajos en orden variante -> repetición -> escenario
    (solo repeticiones `< fila["repeats"]`), usando `cap_para()` para el
    presupuesto de cada uno, y los ejecuta secuencialmente con
    `correr_trabajos()`. La reanudación la hace `ejecutar_trabajo()` al omitir
    los CSV ya completados con el mismo presupuesto.
    """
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
    """Resume los CSV ya presentes sin lanzar ningún trabajo.

    Recorre todos los trabajos esperados por el manifiesto (variantes x
    repeticiones). Si falta el CSV de un trabajo lo cuenta como `pendiente`;
    si existe, suma su `estado` al total y a su suite. También imprime el
    `rss_pico_kb` máximo observado. El parámetro `cal` se mantiene por la
    firma de las llamadas, pero el recuento se hace solo con los CSV.
    """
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
    """Punto de entrada: parsea el comando y despacha a las funciones anteriores.

    Comandos:
      * `build`  -> `compilar(forzar=True)` y termina.
      * `pilot`  -> `ejecutar_piloto(forzar=args.forzar_calibracion)`.
      * `full`   -> calibración + `ejecutar_completa` + `resumen_ficheros`.
      * `status` -> imprime `calibracion.json` (si existe) + `resumen_ficheros`.
    Antes de `pilot`, `full` y `status` se asegura de que el ejecutor exista
    (`compilar(forzar=False)`) y de que el manifiesto esté cargado/regenerado.
    `--forzar-calibracion` solo tiene efecto en `pilot` y `full`.
    """
    ap = argparse.ArgumentParser(
        prog="ejecutar.py",
        description=(
            "Supervisor de la batería experimental (Tiempo vs Equidad "
            "acumulativa) de scripts/experimentos/. Compila el ejecutor C++, "
            "calibra presupuestos de nodos y lanza los trabajos de forma "
            "secuencial y reanudable."
        ),
        epilog=(
            "Comandos:\n"
            "  build    compila build/experimentos/ejecutor y termina\n"
            "  pilot    obtiene la calibración (reutiliza o ejecuta el piloto)\n"
            "  full     calibración + batería completa reanudable + resumen\n"
            "  status   muestra calibracion.json y el resumen de los CSV\n"
            "\n"
            "Ejemplos:\n"
            "  python3 scripts/experimentos/ejecutar.py build\n"
            "  python3 scripts/experimentos/ejecutar.py pilot --forzar-calibracion\n"
            "  python3 scripts/experimentos/ejecutar.py full\n"
            "  python3 scripts/experimentos/ejecutar.py status\n"
            "\n"
            "Resultados en results/experimentos/ (manifiesto.csv, "
            "calibracion.json, raw/resultados, raw/arbitros).\n"
            "El análisis posterior se lanza con scripts/experimentos/analisis.py."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "modo",
        choices=["build", "pilot", "full", "status"],
        help=(
            "Comando a ejecutar: build (compilar), pilot (calibrar), "
            "full (calibrar + batería completa), status (resumen)"
        ),
    )
    ap.add_argument(
        "--forzar-calibracion",
        action="store_true",
        help=(
            "Con pilot/full: ignora calibracion.json y repite el piloto; "
            "sin esta opción se reutiliza la calibración existente"
        ),
    )
    args = ap.parse_args()

    # `/tmp/opencode` es el directorio temporal de los `--spec` de trabajo.
    TMP.mkdir(parents=True, exist_ok=True)
    if args.modo == "build":
        # `build`: solo compila el ejecutor C++ (forzando recompilación).
        compilar(forzar=True)
        return
    # El resto de modos aseguran que el ejecutor existe y está actualizado
    # respecto a experiments/ejecutor.cpp, y cargan/regeneran el manifiesto.
    compilar(forzar=False)
    filas = cargar_manifiesto()
    if args.modo == "status":
        # `status`: no ejecuta trabajos; imprime la calibración guardada (si
        # existe) y el estado de los CSV ya generados.
        if CALIBRACION.exists():
            print(json.dumps(json.loads(CALIBRACION.read_text()), ensure_ascii=False, indent=2))
        resumen_ficheros(filas, {})
        return
    if args.modo == "pilot":
        # `pilot`: solo calibración (reanudable y reutilizable).
        ejecutar_piloto(filas, forzar=args.forzar_calibracion)
        return
    # `full`: calibración (reutiliza la guardada salvo --forzar-calibracion),
    # batería completa reanudable y resumen final por estados.
    cal = ejecutar_piloto(filas, forzar=args.forzar_calibracion)
    ejecutar_completa(filas, cal)
    resumen_ficheros(filas, cal)


if __name__ == "__main__":
    main()
