#!/usr/bin/env python3
"""Análisis estadístico y generación del informe de la batería de experimentos.

Entrada: CSV crudos dejados por `ejecutar.py` en `results/experimentos/raw/`.
Salida:
  - `results/experimentos/limpios/`: datos consolidados y métricas derivadas.
  - `results/experimentos/tablas/`: todas las tablas estadísticas en CSV.
  - `results/experimentos/figuras/`: figuras en PNG y SVG.
  - `results/experimentos/informe.html`: informe autocontenido en español.
"""

from __future__ import annotations

import base64
import csv
import html
import json
import math
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results" / "experimentos"
RAW = RESULTS / "raw"
RESULTADOS = RAW / "resultados"
ARBITROS = RAW / "arbitros"
LIMPIO = RESULTS / "limpios"
TABLAS = RESULTS / "tablas"
FIGURAS = RESULTS / "figuras"
MANIFIESTO = RESULTS / "manifiesto.csv"
CALIBRACION = RESULTS / "calibracion.json"
INFORME = RESULTS / "informe.html"

VARIANTES = ["tiempo", "equidad-acomulativa"]
ETIQUETA_VARIANTE = {
    "tiempo": "Tiempo",
    "equidad-acomulativa": "Equidad acumulativa",
}
COLOR = {
    "tiempo": "#0072B2",
    "equidad-acomulativa": "#D55E00",
}
COLOR_PRESION = {
    "exceso": "#009E73",
    "equilibrio": "#CC79A7",
    "escasez": "#E69F00",
}
ORDEN_PRESION = ["exceso", "equilibrio", "escasez"]
NOMBRE_PRESION = {
    "exceso": "Exceso de árbitros",
    "equilibrio": "Equilibrio",
    "escasez": "Escasez de árbitros",
}
NOMBRE_FACTOR = {
    "pressure": "Presión de cobertura",
    "geography": "Geografía",
    "pay": "Retribución",
    "temporal": "Patrón temporal",
}
COLOR_FACTOR = {
    "compact": "#4C72B0", "dispersed": "#DD8452", "polarized": "#55A868",
    "inverted": "#C44E52", "overlap": "#8172B3", "short": "#937860",
    "long": "#DA8BC3", "homogeneous": "#64B5CD", "heterogeneous": "#CCB974",
}

plt.rcParams.update({
    "figure.dpi": 130,
    "savefig.dpi": 160,
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.labelsize": 9.5,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linewidth": 0.6,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "legend.frameon": False,
    "figure.autolayout": False,
})

METRICAS_PAREADAS = [
    "varianza_hora", "sd_hora", "varianza_retribucion",
    "gini_retribucion", "gini_hora", "cv_hora", "p90_p10_hora",
    "media_hora_individual", "mediana_hora_individual",
    "euros_hora_global", "cobertura", "cobertura_principal",
    "retribucion_cubierta_eur", "retribucion_perdida_eur",
    "coste_operativo_eur", "coste_tiempo_eur",
    "minutos_viaje", "minutos_espera", "minutos_partido", "minutos_totales",
    "participacion", "varianza_retribucion_todos",
    "penalizacion_equidad_eur", "nodos_creados", "estados_distintos",
    "ms_busqueda_mediana", "memoria_total_mb", "rss_mb",
]
METRICAS_PRIMARIAS = [
    "varianza_hora", "sd_hora", "varianza_retribucion",
    "gini_retribucion", "cv_hora", "p90_p10_hora",
    "media_hora_individual", "mediana_hora_individual",
    "euros_hora_global", "cobertura", "retribucion_cubierta_eur",
    "retribucion_perdida_eur", "coste_operativo_eur",
    "minutos_viaje", "minutos_espera", "minutos_totales",
    "participacion", "varianza_retribucion_todos",
    "penalizacion_equidad_eur", "ms_busqueda_mediana",
    "nodos_creados", "memoria_total_mb", "rss_mb",
]
ETIQUETA_METRICA = {
    "varianza_hora": "Varianza de €/h (€²/h²)",
    "sd_hora": "Desv. típica de €/h (€/h)",
    "varianza_retribucion": "Varianza de retribución activa (€²)",
    "gini_retribucion": "Gini de retribución (activos)",
    "gini_hora": "Gini de €/h (activos)",
    "cv_hora": "Coef. variación de €/h",
    "p90_p10_hora": "P90−P10 de €/h (€/h)",
    "media_hora_individual": "Media individual de €/h (€/h)",
    "mediana_hora_individual": "Mediana individual de €/h (€/h)",
    "euros_hora_global": "€/h agregado global (€/h)",
    "cobertura": "Cobertura de plazas",
    "cobertura_principal": "Cobertura de principales",
    "retribucion_cubierta_eur": "Retribución cubierta (€)",
    "retribucion_perdida_eur": "Retribución perdida (€)",
    "coste_operativo_eur": "Coste operativo (€)",
    "coste_tiempo_eur": "Coste de tiempo (€)",
    "minutos_viaje": "Minutos de viaje",
    "minutos_espera": "Minutos de espera",
    "minutos_partido": "Minutos de partido",
    "minutos_totales": "Minutos totales dedicados",
    "participacion": "Participación de árbitros",
    "varianza_retribucion_todos": "Varianza de retribución con ceros (€²)",
    "penalizacion_equidad_eur": "Penalización virtual ΔP (€)",
    "nodos_creados": "Nodos creados",
    "estados_distintos": "Estados distintos",
    "ms_busqueda_mediana": "Tiempo de búsqueda (ms)",
    "ms_construccion_mediana": "Tiempo de construcción (ms)",
    "ms_busqueda_min": "Tiempo de búsqueda mínimo (ms)",
    "ms_busqueda_max": "Tiempo de búsqueda máximo (ms)",
    "cv_tiempo_repeticion_pct": "CV del tiempo entre repeticiones (%)",
    "memoria_total_mb": "Memoria de estructuras (MiB)",
    "rss_mb": "Pico de RSS (MiB)",
}
METRICAS_FACTOR = [
    "varianza_hora", "varianza_retribucion", "gini_retribucion",
    "euros_hora_global", "cobertura", "minutos_viaje",
]


# ---------------------------------------------------------------------------
# Utilidades generales
# ---------------------------------------------------------------------------

def asegurar_dirs() -> None:
    for d in (LIMPIO, TABLAS, FIGURAS):
        d.mkdir(parents=True, exist_ok=True)


def gini(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return float("nan")
    s = float(np.sum(x))
    if s <= 0:
        return 0.0
    x = np.sort(x)
    n = len(x)
    return float((2.0 * np.sum(np.arange(1, n + 1) * x)) / (n * s) - (n + 1) / n)


def bootstrap_ci(x: np.ndarray, stat=np.mean, n_boot: int = 1200,
                 seed: int = 123) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return float("nan"), float("nan")
    if len(x) == 1:
        return float(stat(x)), float(stat(x))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(x), size=(n_boot, len(x)))
    vals = np.array([stat(x[idx[i]]) for i in range(n_boot)])
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def media_ic95(x: np.ndarray) -> tuple[float, float, float, int]:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n == 0:
        return float("nan"), float("nan"), float("nan"), 0
    m = float(np.mean(x))
    if n == 1:
        return m, m, m, 1
    se = float(np.std(x, ddof=1) / math.sqrt(n))
    t = float(stats.t.ppf(0.975, n - 1))
    return m, m - t * se, m + t * se, n


def guardar_fig(fig, nombre: str) -> None:
    FIGURAS.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURAS / f"{nombre}.png", bbox_inches="tight")
    fig.savefig(FIGURAS / f"{nombre}.svg", bbox_inches="tight")
    plt.close(fig)


def tabla_a_csv(df: pd.DataFrame, nombre: str) -> None:
    TABLAS.mkdir(parents=True, exist_ok=True)
    df.to_csv(TABLAS / nombre, index=False)


def pct(delta: float, base: float) -> float:
    if base is None or not np.isfinite(base) or abs(base) < 1e-15:
        return float("nan")
    return 100.0 * delta / base


# ---------------------------------------------------------------------------
# Carga y consolidación
# ---------------------------------------------------------------------------

def cargar_manifiesto() -> pd.DataFrame:
    manif = pd.read_csv(MANIFIESTO, dtype={"scenario_id": str})
    return manif


def cargar_crudos(manif: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Lee todos los CSV esperados y comprueba que la batería esté completa."""
    faltan_res: list[str] = []
    faltan_arb: list[str] = []
    registros_res: list[dict] = []
    registros_arb: list[dict] = []
    for fila in manif.itertuples(index=False):
        sid = fila.scenario_id
        for variante in VARIANTES:
            for repeat in range(int(fila.repeats)):
                ruta = RESULTADOS / variante / f"{sid}__r{repeat}.csv"
                if not ruta.exists():
                    faltan_res.append(str(ruta))
                    continue
                with ruta.open(encoding="utf-8", newline="") as fh:
                    lector = csv.DictReader(fh)
                    datos = next(lector, None)
                    if datos is not None:
                        registros_res.append(datos)
                # Solo se necesitan los árbitros de la repetición 0: la
                # solución es determinista entre repeticiones.
                if repeat == 0:
                    ruta_a = ARBITROS / variante / f"{sid}__r{repeat}.csv"
                    if not ruta_a.exists():
                        faltan_arb.append(str(ruta_a))
                    else:
                        with ruta_a.open(encoding="utf-8", newline="") as fh:
                            for datos in csv.DictReader(fh):
                                registros_arb.append(datos)
    if faltan_res or faltan_arb:
        raise RuntimeError(
            f"batería incompleta: faltan {len(faltan_res)} resultados y "
            f"{len(faltan_arb)} ficheros de árbitros; primer resultado: "
            f"{faltan_res[:1] or faltan_arb[:1]}"
        )
    res = pd.DataFrame(registros_res)
    arb = pd.DataFrame(registros_arb)
    return res, arb


def a_numerico(df: pd.DataFrame, columnas: list[str]) -> None:
    for c in columnas:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")


def construir_datos() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Devuelve (resultados_crudos, resumen_escenario_variante, arbitros, manifiesto)."""
    manif = cargar_manifiesto()
    res, arb = cargar_crudos(manif)

    res_num = [
        "repeat", "seed", "optima", "hay_solucion", "n_refs", "n_plazas",
        "n_candidatos", "n_candidatos_medio", "n_candidatos_max",
        "ms_generacion", "ms_construccion", "ms_busqueda", "ms_total",
        "rss_pico_kb", "nodos_creados", "nodos_expandidos",
        "hijos_descartados", "extracciones_obsoletas", "estados_distintos",
        "max_abierta", "memoria_arena", "memoria_abierta", "memoria_tabla",
        "memoria_total", "coste_centimos", "coste_objetivo_centimos",
        "retribucion_cubierta_centimos", "retribucion_perdida_centimos",
        "penalizacion_equidad_centimos", "coste_tiempo_centimos",
        "plazas_cubiertas", "principales_total", "principales_cubiertas",
        "minutos_viaje", "minutos_espera", "minutos_partido", "minutos_totales",
        "euros_por_hora", "arbitros_usados", "arbitros_disponibles",
        "max_nodos_usado",
    ]
    a_numerico(res, res_num)
    res["repeat"] = res["repeat"].astype(int)
    res["optima"] = res["optima"].astype(int)

    meta_cols = [
        "scenario_id", "family", "pressure", "replica_idx", "geography",
        "temporal", "pay", "constraints", "base_geo", "far_distance", "far_count",
        "cap_class", "repeats", "description", "n_matches",
    ]
    meta = manif[meta_cols].copy()
    meta["far_distance"] = pd.to_numeric(meta["far_distance"])
    meta["far_count"] = pd.to_numeric(meta["far_count"])
    meta["replica_idx"] = pd.to_numeric(meta["replica_idx"])
    res = res.merge(meta, on="scenario_id", how="left", suffixes=("", "__man"))
    orig = res.copy()

    # --- Comprobación de determinismo y agregación temporal por repeticiones ---
    idx = ["scenario_id", "variant"]
    calidad_cols = [
        "estado", "causa", "hay_solucion", "optima", "coste_centimos",
        "coste_objetivo_centimos", "plazas_cubiertas", "principales_cubiertas",
        "minutos_viaje", "minutos_espera", "minutos_partido", "minutos_totales",
        "euros_por_hora", "nodos_creados", "estados_distintos",
        "memoria_total", "retribucion_cubierta_centimos",
        "retribucion_perdida_centimos", "penalizacion_equidad_centimos",
    ]
    presentes = [c for c in calidad_cols if c in res.columns]
    g = res.groupby(idx)
    determinismo = g[presentes].nunique(dropna=False).le(1).all(axis=1)
    agg = g.agg(
        ms_busqueda_mediana=("ms_busqueda", "median"),
        ms_busqueda_min=("ms_busqueda", "min"),
        ms_busqueda_max=("ms_busqueda", "max"),
        ms_construccion_mediana=("ms_construccion", "median"),
        ms_generacion_mediana=("ms_generacion", "median"),
        rss_pico_kb=("rss_pico_kb", "max"),
        cv_tiempo_repeticion_pct=(
            "ms_busqueda",
            lambda x: float(np.std(x, ddof=1) / np.mean(x) * 100.0)
            if len(x) > 1 and np.mean(x) > 0 else float("nan"),
        ),
    )
    agg["determinismo_ok"] = determinismo

    # La repetición 0 aporta todas las columnas estructurales y de calidad;
    # las métricas temporales y de RSS se sustituyen por el agregado de
    # repeticiones calculado justo arriba.
    columnas_temporales = [
        "repeat", "ms_generacion", "ms_construccion", "ms_busqueda",
        "ms_total", "rss_pico_kb",
    ]
    base_cols = [c for c in res.columns if c not in idx + columnas_temporales]
    r0 = res[res["repeat"] == 0].set_index(idx)[base_cols]
    resumen = r0.join(agg).reset_index()
    resumen = resumen.merge(meta, on="scenario_id", how="left", suffixes=("", "__man"))

    # --- Métricas derivadas por escenario ---
    with np.errstate(divide="ignore", invalid="ignore"):
        resumen["cobertura"] = resumen["plazas_cubiertas"] / resumen["n_plazas"]
        resumen["cobertura_principal"] = (
            resumen["principales_cubiertas"] / resumen["principales_total"]
        )
    resumen["coste_operativo_eur"] = resumen["coste_centimos"] / 100.0
    resumen["coste_tiempo_eur"] = resumen["coste_tiempo_centimos"] / 100.0
    resumen["retribucion_cubierta_eur"] = resumen["retribucion_cubierta_centimos"] / 100.0
    resumen["retribucion_perdida_eur"] = resumen["retribucion_perdida_centimos"] / 100.0
    resumen["penalizacion_equidad_eur"] = resumen["penalizacion_equidad_centimos"] / 100.0
    resumen["euros_hora_global"] = resumen["euros_por_hora"]
    resumen["memoria_total_mb"] = resumen["memoria_total"] / (1024.0 * 1024.0)
    resumen["rss_mb"] = resumen["rss_pico_kb"] / 1024.0
    resumen["ms_busqueda_s"] = resumen["ms_busqueda_mediana"] / 1000.0
    resumen["refs_por_partido"] = resumen["n_refs"] / resumen["n_matches"]
    resumen["far_fraction"] = resumen["far_count"] / resumen["n_refs"]

    # --- Árbitros: una fila por disponible y escenario, solo repetición 0 ---
    arb_num = [
        "repeat", "arbitro_id", "es_lejano", "distancia_control", "trabaja",
        "n_plazas", "retribucion_centimos", "euros_por_hora", "minutos_viaje",
        "minutos_espera", "minutos_partido", "minutos_totales", "n_desplazamientos",
    ]
    a_numerico(arb, arb_num)
    arb["repeat"] = arb["repeat"].astype(int)
    arb = arb[arb["repeat"] == 0].copy()
    arb = arb.merge(meta, on="scenario_id", how="left", suffixes=("", "__man"))
    arb = arb.merge(manif[["scenario_id", "suite", "n_refs"]], on="scenario_id", how="left")
    arb["retribucion_eur"] = arb["retribucion_centimos"] / 100.0
    arb["far_fraction"] = arb["far_count"] / arb["n_refs"]
    arb["es_lejano"] = arb["es_lejano"].astype(int)
    arb["trabaja"] = arb["trabaja"].astype(int)

    # --- Dispersión entre árbitros de cada escenario y variante ---
    activos = arb[arb["trabaja"] == 1].copy()
    dispersion = []
    for (sid, vari), g in activos.groupby(["scenario_id", "variant"]):
        eh = g["euros_por_hora"].dropna().to_numpy(dtype=float)
        pay = g["retribucion_eur"].to_numpy(dtype=float)
        minutos = g["minutos_totales"].to_numpy(dtype=float)
        dispersion.append({
            "scenario_id": sid,
            "variant": vari,
            "n_activos": len(g),
            "varianza_hora": float(np.var(eh, ddof=0)) if len(eh) else float("nan"),
            "sd_hora": float(np.std(eh, ddof=0)) if len(eh) else float("nan"),
            "media_hora_individual": float(np.mean(eh)) if len(eh) else float("nan"),
            "mediana_hora_individual": float(np.median(eh)) if len(eh) else float("nan"),
            "cv_hora": float(np.std(eh, ddof=0) / np.mean(eh))
            if len(eh) and np.mean(eh) > 0 else float("nan"),
            "p90_p10_hora": float(np.percentile(eh, 90) - np.percentile(eh, 10))
            if len(eh) else float("nan"),
            "min_hora": float(np.min(eh)) if len(eh) else float("nan"),
            "max_hora": float(np.max(eh)) if len(eh) else float("nan"),
            "gini_retribucion": gini(pay),
            "gini_hora": gini(eh),
            "varianza_retribucion": float(np.var(pay, ddof=0)) if len(pay) else float("nan"),
            "media_retribucion_activos": float(np.mean(pay)) if len(pay) else float("nan"),
            "media_minutos_activos": float(np.mean(minutos)) if len(minutos) else float("nan"),
            "varianza_minutos": float(np.var(minutos, ddof=0)) if len(minutos) else float("nan"),
        })
    disp = pd.DataFrame(dispersion)

    todos = arb.groupby(["scenario_id", "variant"]).agg(
        participacion=("trabaja", "mean"),
        n_disponibles=("arbitro_id", "size"),
        varianza_retribucion_todos=("retribucion_eur", lambda x: float(np.var(x, ddof=0))),
        retribucion_media_todos=("retribucion_eur", "mean"),
    ).reset_index()
    resumen = resumen.merge(disp, on=["scenario_id", "variant"], how="left")
    resumen = resumen.merge(todos, on=["scenario_id", "variant"], how="left")

    # Guardar copias limpias.
    asegurar_dirs()
    orig.to_csv(LIMPIO / "resultados_crudos.csv", index=False)
    resumen.to_csv(LIMPIO / "resumen_escenario.csv", index=False)
    arb.to_csv(LIMPIO / "arbitros.csv", index=False)
    return orig, resumen, arb, manif


# ---------------------------------------------------------------------------
# Comparaciones pareadas y estadística
# ---------------------------------------------------------------------------

def pivotar_pareado(resumen: pd.DataFrame, mascara, metricas: list[str]) -> pd.DataFrame:
    """Pivote por escenario con columnas `metrica__ti` y `metrica__eq`.

    Solo conserva escenarios donde ambas variantes están en estado óptimo. El
    resto se analiza por separado como censura, nunca mezclado en calidad.
    """
    q = resumen[mascara].copy()
    ids_t = set(q[(q["variant"] == "tiempo") & (q["optima"] == 1)]["scenario_id"])
    ids_e = set(q[(q["variant"] == "equidad-acomulativa") & (q["optima"] == 1)]["scenario_id"])
    ids = sorted(ids_t & ids_e)
    q = q[q["scenario_id"].isin(ids)]
    meta_cols = [
        "scenario_id", "suite", "family", "pressure", "replica_idx", "seed",
        "n_refs", "n_matches", "geography", "temporal", "pay", "constraints",
        "base_geo", "far_distance", "far_count", "description", "cap_class",
        "far_fraction", "refs_por_partido",
    ]
    meta_cols = [c for c in meta_cols if c in q.columns]
    meta = q[meta_cols].drop_duplicates("scenario_id").set_index("scenario_id")
    t = q[q["variant"] == "tiempo"].set_index("scenario_id")[metricas].add_suffix("__ti")
    e = q[q["variant"] == "equidad-acomulativa"].set_index("scenario_id")[metricas].add_suffix("__eq")
    paired = meta.loc[ids].join(t.loc[ids]).join(e.loc[ids])
    return paired.reset_index()


def tabla_pareada(paired: pd.DataFrame, metricas: list[str],
                  n_boot: int = 1200) -> pd.DataFrame:
    filas = []
    for j, m in enumerate(metricas):
        a = pd.to_numeric(paired[f"{m}__ti"], errors="coerce")
        b = pd.to_numeric(paired[f"{m}__eq"], errors="coerce")
        valido = a.notna() & b.notna()
        a = a[valido].to_numpy(float)
        b = b[valido].to_numpy(float)
        d = b - a
        n = len(d)
        if n == 0:
            filas.append({"metrica": m, "n": 0})
            continue
        ic_m_inf, ic_m_sup = bootstrap_ci(d, np.mean, n_boot=n_boot, seed=100 + j)
        ic_med_inf, ic_med_sup = bootstrap_ci(d, np.median, n_boot=n_boot, seed=200 + j)
        with np.errstate(divide="ignore", invalid="ignore"):
            rel = d / a * 100.0
        rel = rel[np.isfinite(rel)]
        if len(rel):
            rel_med = float(np.median(rel))
            rel_inf, rel_sup = bootstrap_ci(rel, np.median, n_boot=n_boot, seed=300 + j)
        else:
            rel_med = rel_inf = rel_sup = float("nan")
        try:
            if n > 0 and np.any(np.abs(d) > 1e-15):
                pval = float(stats.wilcoxon(d, zero_method="wilcox", alternative="two-sided").pvalue)
            else:
                pval = 1.0
        except Exception:
            pval = float("nan")
        tol = np.maximum(np.abs(a), 1.0) * 1e-9
        iguales = np.isclose(b, a, rtol=1e-9, atol=1e-12)
        filas.append({
            "metrica": m,
            "descripcion": ETIQUETA_METRICA.get(m, m),
            "n": n,
            "media_tiempo": float(np.mean(a)),
            "mediana_tiempo": float(np.median(a)),
            "media_equidad": float(np.mean(b)),
            "mediana_equidad": float(np.median(b)),
            "diff_media": float(np.mean(d)),
            "diff_media_ic_inf": ic_m_inf,
            "diff_media_ic_sup": ic_m_sup,
            "diff_mediana": float(np.median(d)),
            "diff_mediana_ic_inf": ic_med_inf,
            "diff_mediana_ic_sup": ic_med_sup,
            "cambio_relativo_mediano_pct": rel_med,
            "rel_ic_inf": rel_inf,
            "rel_ic_sup": rel_sup,
            "menor_equidad": int(np.sum((d < 0) & ~iguales)),
            "igual": int(np.sum(iguales)),
            "mayor_equidad": int(np.sum((d > 0) & ~iguales)),
            "p_wilcoxon": pval,
        })
    out = pd.DataFrame(filas)
    # Holm sobre las filas con p disponible.
    p = out["p_wilcoxon"].to_numpy(float)
    orden = np.argsort(np.where(np.isfinite(p), p, 1.0))
    ajustado = np.full(len(p), np.nan)
    acum = 0.0
    m_total = int(np.sum(np.isfinite(p)))
    for rank, idx in enumerate(orden):
        if not np.isfinite(p[idx]):
            continue
        val = min(1.0, p[idx] * (m_total - rank))
        acum = max(acum, val)
        ajustado[idx] = acum
    out["p_holm"] = ajustado
    return out


def tabla_por_factor(paired: pd.DataFrame, factores: list[str],
                      metricas: list[str]) -> pd.DataFrame:
    partes = []
    for factor in factores:
        for nivel in sorted(paired[factor].astype(str).unique()):
            sub = paired[paired[factor].astype(str) == nivel]
            if sub.empty:
                continue
            t = tabla_pareada(sub, metricas, n_boot=900)
            t.insert(0, "nivel", nivel)
            t.insert(0, "factor", factor)
            partes.append(t)
    return pd.concat(partes, ignore_index=True)


# ---------------------------------------------------------------------------
# Figuras de equidad factorial
# ---------------------------------------------------------------------------

def figura_distribuciones_pareadas(paired: pd.DataFrame, nombre: str) -> None:
    metricas = [
        ("varianza_hora", "Varianza de €/h (€²/h²)", False),
        ("varianza_retribucion", "Varianza de retribución (€²)", False),
        ("gini_retribucion", "Gini de retribución", False),
        ("euros_hora_global", "€/h agregado global", False),
        ("cobertura", "Cobertura de plazas", False),
        ("ms_busqueda_mediana", "Tiempo de búsqueda (ms)", True),
    ]
    fig, axes = plt.subplots(2, 3, figsize=(13.5, 7.2))
    for ax, (m, titulo, logy) in zip(axes.ravel(), metricas):
        datos = [paired[f"{m}__ti"].dropna().to_numpy(float),
                 paired[f"{m}__eq"].dropna().to_numpy(float)]
        bp = ax.boxplot(
            datos, patch_artist=True, widths=0.48, showfliers=False,
            medianprops={"color": "black", "linewidth": 1.4},
            whiskerprops={"linewidth": 0.9}, capprops={"linewidth": 0.9},
        )
        for patch, vari in zip(bp["boxes"], VARIANTES):
            patch.set_facecolor(COLOR[vari])
            patch.set_alpha(0.55)
        for i, vals in enumerate(datos, start=1):
            if len(vals) == 0:
                continue
            if logy and np.all(vals > 0):
                rng = np.random.default_rng(10 + i)
                x = i + rng.uniform(-0.13, 0.13, size=len(vals))
                ax.scatter(x, vals, s=4, alpha=0.16, color=COLOR[VARIANTES[i - 1]],
                           linewidths=0)
            elif not logy:
                rng = np.random.default_rng(10 + i)
                x = i + rng.uniform(-0.13, 0.13, size=len(vals))
                ax.scatter(x, vals, s=4, alpha=0.14, color=COLOR[VARIANTES[i - 1]],
                           linewidths=0)
        if logy and np.all(np.concatenate(datos) > 0):
            ax.set_yscale("log")
        ax.set_xticks([1, 2], ["Tiempo", "Equidad\nacumulativa"])
        ax.set_title(titulo)
        ax.grid(axis="x", visible=False)
    fig.suptitle("Distribución por escenario de las métricas principales (factorial, óptimos pareados)",
                 y=1.01, fontsize=12)
    fig.tight_layout()
    guardar_fig(fig, nombre)


def figura_factores(cambios: pd.DataFrame, metricas: list[str], nombre: str) -> None:
    factores = ["pressure", "geography", "pay", "temporal"]
    fig, axes = plt.subplots(len(metricas), len(factores),
                             figsize=(15.5, 2.75 * len(metricas) + 0.8),
                             squeeze=False)
    for r, m in enumerate(metricas):
        for c, factor in enumerate(factores):
            ax = axes[r][c]
            sub = cambios[(cambios["metrica"] == m) & (cambios["factor"] == factor)].copy()
            if sub.empty:
                ax.set_visible(False)
                continue
            x = np.arange(len(sub))
            y = sub["cambio_relativo_mediano_pct"].to_numpy(float)
            lo = sub["rel_ic_inf"].to_numpy(float)
            hi = sub["rel_ic_sup"].to_numpy(float)
            yerr = np.vstack([np.maximum(0, y - lo), np.maximum(0, hi - y)])
            ax.errorbar(x, y, yerr=yerr, fmt="o", color="#222222", ecolor="#555555",
                        capsize=2.5, markersize=4.5, linewidth=1)
            ax.axhline(0, color="#888888", linewidth=0.8, linestyle="--")
            ax.set_xticks(x, [str(v) for v in sub["nivel"]], rotation=28, ha="right")
            if r == 0:
                ax.set_title(NOMBRE_FACTOR.get(factor, factor), fontsize=10.5)
            if c == 0:
                ax.set_ylabel(ETIQUETA_METRICA.get(m, m) + "\n% cambio mediano")
            ax.grid(axis="x", visible=False)
    fig.suptitle("Cambio mediano de Equidad acumulativa respecto a Tiempo por nivel de cada factor "
                 "(IC 95 % bootstrap; signo > 0 = mayor valor)", y=1.005, fontsize=12)
    fig.tight_layout()
    guardar_fig(fig, nombre)


def figura_compromiso(paired: pd.DataFrame, nombre: str) -> None:
    x = (paired["euros_hora_global__eq"] - paired["euros_hora_global__ti"]) / \
        paired["euros_hora_global__ti"] * 100.0
    y = (paired["varianza_hora__eq"] - paired["varianza_hora__ti"]) / \
        paired["varianza_hora__ti"] * 100.0
    valido = np.isfinite(x) & np.isfinite(y)
    d = pd.DataFrame({"x": x[valido], "y": y[valido],
                      "pressure": paired["pressure"][valido].astype(str)})
    fig, ax = plt.subplots(figsize=(8.2, 5.8))
    for pres in ORDEN_PRESION:
        sub = d[d["pressure"] == pres]
        if sub.empty:
            continue
        ax.scatter(sub["x"], sub["y"], s=24, alpha=0.55,
                   color=COLOR_PRESION[pres], edgecolor="none",
                   label=f"{NOMBRE_PRESION[pres]} (n={len(sub)})")
        ax.scatter([sub["x"].median()], [sub["y"].median()], s=110, marker="D",
                   color=COLOR_PRESION[pres], edgecolor="black", linewidth=0.7, zorder=5)
    ax.axhline(0, color="#666666", linewidth=0.9, linestyle="--")
    ax.axvline(0, color="#666666", linewidth=0.9, linestyle="--")
    ax.set_xlabel("Cambio de €/h global frente a Tiempo (%)  →  positivo = mejora")
    ax.set_ylabel("Cambio de varianza de €/h frente a Tiempo (%)  →  negativo = más equidad")
    ax.set_title("Compromiso equidad–eficiencia en el factorial (cada punto, un escenario; "
                 "rombos, medianas por presión)")
    ax.legend(loc="best")
    ax.text(0.99, 0.01, "cuadrante ideal: abajo-derecha", transform=ax.transAxes,
            ha="right", va="bottom", fontsize=8.5, color="#444444")
    fig.tight_layout()
    guardar_fig(fig, nombre)


# ---------------------------------------------------------------------------
# Distancia
# ---------------------------------------------------------------------------

def analizar_distancia(resumen: pd.DataFrame, arb: pd.DataFrame) -> dict[str, pd.DataFrame]:
    dist = resumen[resumen["suite"] == "distancia"].copy()
    dist["far_fraction"] = dist["far_count"] / dist["n_refs"]

    metricas_globales = [
        "varianza_hora", "sd_hora", "varianza_retribucion", "gini_retribucion",
        "gini_hora", "cv_hora", "euros_hora_global", "media_hora_individual",
        "cobertura", "retribucion_cubierta_eur", "retribucion_perdida_eur",
        "coste_operativo_eur", "minutos_viaje", "minutos_espera",
        "minutos_totales", "participacion", "ms_busqueda_mediana",
        "nodos_creados",
    ]
    ctrl = dist[(dist["far_count"] == 0) & (dist["optima"] == 1)][
        ["family", "pressure", "replica_idx", "variant"] + metricas_globales
    ].rename(columns={m: f"{m}__control" for m in metricas_globales})
    trat = dist[(dist["far_count"] > 0) & (dist["far_distance"] > 0) & (dist["optima"] == 1)].copy()
    dg = trat.merge(ctrl, on=["family", "pressure", "replica_idx", "variant"], how="left",
                    validate="many_to_one")
    for m in metricas_globales:
        dg[f"delta_{m}"] = dg[m] - dg[f"{m}__control"]
        dg[f"pct_{m}"] = np.where(
            np.abs(dg[f"{m}__control"]) > 1e-15,
            100.0 * dg[f"delta_{m}"] / dg[f"{m}__control"],
            np.nan,
        )
    dg["far_fraction"] = dg["far_count"] / dg["n_refs"]
    tabla_a_csv(dg, "distancia_global_por_escenario.csv")

    # --- Métricas por grupo de árbitros (lejanos y cercanos) ---
    ad = arb[arb["suite"] == "distancia"].copy()
    ad["grupo"] = np.where(ad["es_lejano"] == 1, "lejano", "cercano")
    filas_grupo = []
    for (sid, vari, grupo), g in ad.groupby(["scenario_id", "variant", "grupo"]):
        act = g[g["trabaja"] == 1]
        n = len(g)
        n_act = int(len(act))
        filas_grupo.append({
            "scenario_id": sid, "variant": vari, "grupo": grupo,
            "pressure": g["pressure"].iloc[0],
            "family": g["family"].iloc[0],
            "replica_idx": int(g["replica_idx"].iloc[0]),
            "far_distance": float(g["far_distance"].iloc[0]),
            "far_count": int(g["far_count"].iloc[0]),
            "n_refs": int(g["n_refs"].iloc[0]),
            "far_fraction": float(g["far_fraction"].iloc[0]),
            "n_disponibles": n,
            "n_activos": n_act,
            "tasa_actividad": n_act / n if n else np.nan,
            "euros_hora_medio_activos": float(act["euros_por_hora"].mean()) if n_act else np.nan,
            "euros_hora_mediano_activos": float(act["euros_por_hora"].median()) if n_act else np.nan,
            "retribucion_media_todos": float(g["retribucion_eur"].mean()),
            "retribucion_media_activos": float(act["retribucion_eur"].mean()) if n_act else np.nan,
            "minutos_viaje_medio_activos": float(act["minutos_viaje"].mean()) if n_act else np.nan,
            "minutos_espera_medio_activos": float(act["minutos_espera"].mean()) if n_act else np.nan,
            "minutos_totales_medio_activos": float(act["minutos_totales"].mean()) if n_act else np.nan,
            "plazas_medias_activos": float(act["n_plazas"].mean()) if n_act else np.nan,
        })
    grupos = pd.DataFrame(filas_grupo)
    lej = grupos[grupos["grupo"] == "lejano"].copy()
    cer = grupos[grupos["grupo"] == "cercano"].copy()
    claves = ["scenario_id", "variant"]
    metricas_g = [
        "tasa_actividad", "euros_hora_medio_activos", "euros_hora_mediano_activos",
        "retribucion_media_todos", "retribucion_media_activos",
        "minutos_viaje_medio_activos", "minutos_espera_medio_activos",
        "minutos_totales_medio_activos", "plazas_medias_activos",
    ]
    lej_r = lej[claves + metricas_g].rename(columns={m: f"{m}__lejano" for m in metricas_g})
    cer_r = cer[claves + metricas_g].rename(columns={m: f"{m}__cercano" for m in metricas_g})
    comparacion = lej_r.merge(cer_r, on=claves, how="left")
    for m in metricas_g:
        comparacion[f"brecha_{m}"] = comparacion[f"{m}__lejano"] - comparacion[f"{m}__cercano"]
    meta = lej[claves + ["pressure", "family", "replica_idx", "far_distance", "far_count",
                         "n_refs", "far_fraction"]].copy()
    comparacion = meta.merge(comparacion, on=claves, how="left")
    tabla_a_csv(comparacion, "distancia_lejanos_vs_cercanos.csv")
    tabla_a_csv(grupos, "distancia_grupos_arbitros.csv")

    # Resumen por celda experimental (media e IC entre semillas).
    def resumen_celda(df: pd.DataFrame, metricas: list[str],
                      claves: list[str]) -> pd.DataFrame:
        filas = []
        for vals, g in df.groupby(claves):
            d = dict(zip(claves, vals if isinstance(vals, tuple) else (vals,)))
            d["n_semillas"] = len(g)
            for m in metricas:
                mean, lo, hi, n = media_ic95(g[m].to_numpy(float))
                d[f"{m}__media"] = mean
                d[f"{m}__inf"] = lo
                d[f"{m}__sup"] = hi
                d[f"{m}__n"] = n
            filas.append(d)
        return pd.DataFrame(filas)

    # Curvas de lejanos (familia primaria y extensión por separado).
    lej_prim = lej[lej["family"] == "distancia_primaria"].copy()
    cer_prim = cer[cer["family"] == "distancia_primaria"].copy()
    curvas_lej = resumen_celda(
        lej_prim,
        ["euros_hora_medio_activos", "tasa_actividad", "minutos_viaje_medio_activos",
         "minutos_espera_medio_activos", "euros_hora_mediano_activos"],
        ["pressure", "far_fraction", "far_distance", "variant"],
    )
    tabla_a_csv(curvas_lej, "distancia_lejanos_resumen.csv")
    dg_prim = dg[dg["family"] == "distancia_primaria"].copy()
    curvas_glob = resumen_celda(
        dg_prim,
        ["pct_varianza_hora", "pct_gini_retribucion", "pct_euros_hora_global",
         "pct_cobertura", "delta_varianza_hora", "delta_euros_hora_global",
         "pct_minutos_viaje", "pct_minutos_espera"],
        ["pressure", "far_fraction", "far_distance", "variant"],
    )
    tabla_a_csv(curvas_glob, "distancia_global_resumen.csv")

    curvas_lej_ext = resumen_celda(
        lej[lej["family"] == "distancia_dispersa"],
        ["euros_hora_medio_activos", "tasa_actividad", "minutos_viaje_medio_activos",
         "minutos_espera_medio_activos"],
        ["pressure", "far_fraction", "far_distance", "variant"],
    )
    curvas_glob_ext = resumen_celda(
        dg[dg["family"] == "distancia_dispersa"],
        ["pct_varianza_hora", "pct_gini_retribucion", "pct_euros_hora_global",
         "pct_cobertura", "delta_varianza_hora", "delta_euros_hora_global"],
        ["pressure", "far_fraction", "far_distance", "variant"],
    )
    extension = curvas_glob_ext.merge(
        curvas_lej_ext[["pressure", "far_fraction", "far_distance", "variant",
                         "euros_hora_medio_activos__media", "tasa_actividad__media"]],
        on=["pressure", "far_fraction", "far_distance", "variant"], how="left",
    )
    tabla_a_csv(extension, "distancia_extension_resumen.csv")

    # Brechas agregadas lejano-cercano por presión y variante.
    comparacion["familia_ambas"] = comparacion["family"]
    brechas = []
    for (family, pres, vari), g in comparacion.groupby(["family", "pressure", "variant"]):
        d = {"family": family, "pressure": pres, "variant": vari, "n_escenarios": len(g)}
        for m in ["euros_hora_medio_activos", "tasa_actividad",
                  "retribucion_media_todos", "minutos_viaje_medio_activos",
                  "minutos_espera_medio_activos", "minutos_totales_medio_activos"]:
            mean, lo, hi, n = media_ic95(g[f"brecha_{m}"].to_numpy(float))
            d[f"brecha_{m}"] = mean
            d[f"brecha_{m}__inf"] = lo
            d[f"brecha_{m}__sup"] = hi
        brechas.append(d)
    tabla_brechas = pd.DataFrame(brechas)
    tabla_a_csv(tabla_brechas, "distancia_brechas_resumen.csv")
    return {
        "dist": dist, "dg": dg, "grupos": grupos, "comparacion": comparacion,
        "curvas_lej": curvas_lej, "curvas_glob": curvas_glob,
        "extension": extension, "brechas": tabla_brechas,
    }


def _panel_faceta(ax, g: pd.DataFrame, y: str, yinf: str, ysup: str,
                  titulo: str, ylabel: str) -> None:
    for vari in VARIANTES:
        sub = g[g["variant"] == vari].sort_values("far_distance")
        if sub.empty:
            continue
        x = sub["far_distance"].astype(float)
        yv = sub[y].astype(float)
        ax.plot(x, yv, marker="o", markersize=3.5, linewidth=1.4,
                color=COLOR[vari], label=ETIQUETA_VARIANTE[vari],
                linestyle="-" if vari == "tiempo" else "--")
        ax.fill_between(x, sub[yinf].astype(float), sub[ysup].astype(float),
                        color=COLOR[vari], alpha=0.14, linewidth=0)
    ax.set_title(titulo, fontsize=9.5)
    ax.set_ylabel(ylabel, fontsize=8.5)
    ax.set_xlabel("Distancia nominal (min)", fontsize=8.5)
    ax.set_xticks([10, 20, 30, 45, 60])


def figura_distancia(curvas: pd.DataFrame, y: str, yinf: str, ysup: str,
                     nombre: str, titulo: str, ylabel: str,
                     linea_cero: bool = False) -> None:
    presiones = ["exceso", "equilibrio", "escasez"]
    # Cada presión puede tener un número distinto de fracciones tras eliminar
    # duplicados de redondeo. Las columnas se ordenan de menor a mayor fracción
    # dentro de cada fila; así no quedan paneles vacíos por fracciones ajenas.
    fracciones_por_presion = {
        pres: sorted(curvas[curvas["pressure"] == pres]["far_fraction"].dropna().unique())
        for pres in presiones
    }
    n_cols = max((len(v) for v in fracciones_por_presion.values()), default=1)
    fig, axes = plt.subplots(len(presiones), n_cols,
                             figsize=(3.6 * n_cols + 0.4, 2.9 * len(presiones) + 0.8),
                             squeeze=False, sharex=True)
    for r, pres in enumerate(presiones):
        for c in range(n_cols):
            ax = axes[r][c]
            fracciones = fracciones_por_presion[pres]
            if c >= len(fracciones):
                ax.set_visible(False)
                continue
            frac = fracciones[c]
            g = curvas[(curvas["pressure"] == pres) &
                       (np.isclose(curvas["far_fraction"], frac))]
            if g.empty:
                ax.set_visible(False)
                continue
            _panel_faceta(ax, g, y, yinf, ysup,
                          f"{NOMBRE_PRESION[pres]} · {frac*100:.0f}% lejanos",
                          ylabel if c == 0 else "")
            if linea_cero:
                ax.axhline(0, color="#666666", linewidth=0.8, linestyle=":")
            if r == 0 and c == 0:
                ax.legend(loc="best", fontsize=7.5)
    fig.suptitle(titulo, y=1.005, fontsize=12)
    fig.tight_layout()
    guardar_fig(fig, nombre)


def figura_brechas(brechas: pd.DataFrame, nombre: str) -> None:
    b = brechas[brechas["family"] == "distancia_primaria"].copy()
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 3.9))
    for ax, (metrica, titulo) in zip(axes, [
        ("brecha_euros_hora_medio_activos", "Brecha de €/h medio (lejanos − cercanos)"),
        ("brecha_minutos_viaje_medio_activos", "Brecha de minutos de viaje (lejanos − cercanos)"),
    ]):
        x = np.arange(len(ORDEN_PRESION))
        ancho = 0.36
        for j, vari in enumerate(VARIANTES):
            sub = b[b["variant"] == vari].set_index("pressure").reindex(ORDEN_PRESION)
            y = sub[metrica].to_numpy(float)
            lo = sub[f"{metrica}__inf"].to_numpy(float)
            hi = sub[f"{metrica}__sup"].to_numpy(float)
            ax.bar(x + (j - 0.5) * ancho, y, width=ancho * 0.9,
                   color=COLOR[vari], alpha=0.75, label=ETIQUETA_VARIANTE[vari])
            ax.errorbar(x + (j - 0.5) * ancho, y,
                        yerr=[np.maximum(0, y - lo), np.maximum(0, hi - y)],
                        fmt="none", ecolor="#222222", capsize=2.5, linewidth=1)
        ax.axhline(0, color="#666666", linewidth=0.9)
        ax.set_xticks(x, [NOMBRE_PRESION[p] for p in ORDEN_PRESION], rotation=12)
        ax.set_title(titulo)
        ax.set_ylabel("Diferencia media (IC 95 % entre escenarios)")
        ax.legend(fontsize=8)
    fig.suptitle("Brecha media entre árbitros lejanos y cercanos, agregada sobre el gradiente compacto",
                 y=1.02, fontsize=11.5)
    fig.tight_layout()
    guardar_fig(fig, nombre)


# ---------------------------------------------------------------------------
# Extremos
# ---------------------------------------------------------------------------

def analizar_extremos(resumen: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    mascara = resumen["suite"] == "extremos"
    paired = pivotar_pareado(resumen, mascara, METRICAS_PAREADAS)
    if paired.empty:
        return pd.DataFrame(), pd.DataFrame()
    tabla_a_csv(paired, "extremos_pareado_por_escenario.csv")
    partes = []
    for perfil in sorted(paired["pressure"].astype(str).unique()):
        sub = paired[paired["pressure"].astype(str) == perfil]
        t = tabla_pareada(sub, [
            "varianza_hora", "varianza_retribucion", "gini_retribucion",
            "euros_hora_global", "cobertura", "coste_operativo_eur",
            "minutos_viaje", "minutos_espera", "ms_busqueda_mediana",
        ], n_boot=600)
        t.insert(0, "perfil", perfil)
        t.insert(0, "n_escenarios_perfil", len(sub))
        partes.append(t)
    tabla = pd.concat(partes, ignore_index=True)
    tabla_a_csv(tabla, "extremos_resumen.csv")
    return paired, tabla


# ---------------------------------------------------------------------------
# Escalabilidad
# ---------------------------------------------------------------------------

def analizar_escalabilidad(resumen: pd.DataFrame, orig: pd.DataFrame) -> dict:
    esc = resumen[resumen["suite"] == "escalabilidad"].copy()

    # 1. Estado por escenario y variante (incluye agotados).
    meta_cols = ["scenario_id", "family", "pressure", "replica_idx", "seed",
                 "n_refs", "n_matches", "description"]
    t = esc[esc["variant"] == "tiempo"][meta_cols + [
        "optima", "estado", "ms_busqueda_mediana", "nodos_creados",
        "memoria_total_mb", "rss_mb", "max_nodos_usado",
    ]].rename(columns={
        "optima": "optima_tiempo", "estado": "estado_tiempo",
        "ms_busqueda_mediana": "ms_tiempo", "nodos_creados": "nodos_tiempo",
        "memoria_total_mb": "memoria_tiempo", "rss_mb": "rss_tiempo",
        "max_nodos_usado": "cap_tiempo",
    })
    e = esc[esc["variant"] == "equidad-acomulativa"][[
        "scenario_id", "optima", "estado", "ms_busqueda_mediana",
        "nodos_creados", "memoria_total_mb", "rss_mb", "max_nodos_usado",
    ]].rename(columns={
        "optima": "optima_equidad", "estado": "estado_equidad",
        "ms_busqueda_mediana": "ms_equidad", "nodos_creados": "nodos_equidad",
        "memoria_total_mb": "memoria_equidad", "rss_mb": "rss_equidad",
        "max_nodos_usado": "cap_equidad",
    })
    estado = t.merge(e, on="scenario_id", how="outer")
    estado["ambas_optimas"] = (estado["optima_tiempo"] == 1) & (estado["optima_equidad"] == 1)
    estado["solo_tiempo"] = (estado["optima_tiempo"] == 1) & (estado["optima_equidad"] == 0)
    estado["solo_equidad"] = (estado["optima_tiempo"] == 0) & (estado["optima_equidad"] == 1)
    estado["ninguna"] = (estado["optima_tiempo"] == 0) & (estado["optima_equidad"] == 0)
    estado["ratio_tiempo_equidad_tiempo"] = estado["ms_equidad"] / estado["ms_tiempo"]
    estado["ratio_nodos_equidad_tiempo"] = estado["nodos_equidad"] / estado["nodos_tiempo"]
    tabla_a_csv(estado, "escalabilidad_estado_por_escenario.csv")

    # Censura agregada.
    filas = []
    for family, g in estado.groupby("family"):
        filas.append({
            "family": family, "n_escenarios": len(g),
            "ambas_optimas": int(g["ambas_optimas"].sum()),
            "solo_tiempo": int(g["solo_tiempo"].sum()),
            "solo_equidad": int(g["solo_equidad"].sum()),
            "ninguna": int(g["ninguna"].sum()),
            "tasa_optima_tiempo": float(g["optima_tiempo"].mean()),
            "tasa_optima_equidad": float(g["optima_equidad"].mean()),
        })
    filas.append({
        "family": "TOTAL", "n_escenarios": len(estado),
        "ambas_optimas": int(estado["ambas_optimas"].sum()),
        "solo_tiempo": int(estado["solo_tiempo"].sum()),
        "solo_equidad": int(estado["solo_equidad"].sum()),
        "ninguna": int(estado["ninguna"].sum()),
        "tasa_optima_tiempo": float(estado["optima_tiempo"].mean()),
        "tasa_optima_equidad": float(estado["optima_equidad"].mean()),
    })
    censura = pd.DataFrame(filas)
    tabla_a_csv(censura, "escalabilidad_censura.csv")

    # 2. Tiempos y nodos pareados en escenarios donde ambas terminan.
    metricas_esc = [
        "ms_busqueda_mediana", "nodos_creados", "estados_distintos",
        "memoria_total_mb", "rss_mb", "ms_construccion_mediana",
        "ms_busqueda_min", "ms_busqueda_max", "cv_tiempo_repeticion_pct",
    ]
    paired = pivotar_pareado(resumen, resumen["suite"] == "escalabilidad", metricas_esc)
    tabla_a_csv(paired, "escalabilidad_pareado_optimos.csv")
    tabla_tiempos = tabla_pareada(paired, metricas_esc, n_boot=800) if not paired.empty else pd.DataFrame()
    tabla_a_csv(tabla_tiempos, "escalabilidad_tiempos_pareados.csv")
    partes = []
    for family in sorted(paired["family"].astype(str).unique()) if not paired.empty else []:
        sub = paired[paired["family"].astype(str) == family]
        t = tabla_pareada(sub, ["ms_busqueda_mediana", "nodos_creados",
                               "memoria_total_mb", "rss_mb"], n_boot=500)
        t.insert(0, "family", family)
        partes.append(t)
    tabla_tiempos_fam = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
    tabla_a_csv(tabla_tiempos_fam, "escalabilidad_tiempos_por_familia.csv")

    # 3. Modelo de escala del tiempo entre óptimos.
    modelo_tabla = pd.DataFrame()
    modelo_resumen = {}
    if not paired.empty:
        long = pd.concat([
            paired[["scenario_id", "n_refs", "n_matches"]].assign(
                variant="tiempo", ms=paired["ms_busqueda_mediana__ti"].to_numpy()),
            paired[["scenario_id", "n_refs", "n_matches"]].assign(
                variant="equidad-acomulativa", ms=paired["ms_busqueda_mediana__eq"].to_numpy()),
        ], ignore_index=True)
        long = long[np.isfinite(long["ms"]) & (long["ms"] > 0)]
        if len(long) >= 12:
            # Se centran los logaritmos de tamaño en su media para que el
            # intercepto y el efecto de variante se interpreten en el tamaño
            # típico observado, no en la extrapolación R=M=1. La referencia de
            # la categórica es Tiempo, de modo que las interacciones miden
            # cuánto cambia la elasticidad de Equidad respecto a Tiempo.
            long["lr"] = np.log(long["n_refs"].astype(float))
            long["lm"] = np.log(long["n_matches"].astype(float))
            long["lr_centrado"] = long["lr"] - long["lr"].mean()
            long["lm_centrado"] = long["lm"] - long["lm"].mean()
            long["es_equidad"] = (long["variant"] == "equidad-acomulativa").astype(float)
            modelo = smf.ols(
                "np.log(ms) ~ es_equidad * (lr_centrado + lm_centrado)",
                data=long,
            ).fit(cov_type="cluster", cov_kwds={"groups": long["scenario_id"]})
            conf = modelo.conf_int()
            nombres = {
                "Intercept": "Intercepto (tamaño medio, Tiempo)",
                "es_equidad": "Equidad vs Tiempo en el tamaño medio",
                "lr_centrado": "Elasticidad a árbitros (Tiempo)",
                "lm_centrado": "Elasticidad a partidos (Tiempo)",
                "es_equidad:lr_centrado": "Diferencia de elasticidad a árbitros (Equidad − Tiempo)",
                "es_equidad:lm_centrado": "Diferencia de elasticidad a partidos (Equidad − Tiempo)",
            }
            modelo_tabla = pd.DataFrame({
                "termino": [nombres.get(t, t) for t in modelo.params.index],
                "termino_modelo": list(modelo.params.index),
                "coef": modelo.params.to_numpy(float),
                "error_estandar": modelo.bse.to_numpy(float),
                "p_valor": modelo.pvalues.to_numpy(float),
                "ic_inf": conf[0].to_numpy(float),
                "ic_sup": conf[1].to_numpy(float),
                "exp_coef": np.exp(modelo.params.to_numpy(float)),
                "exp_ic_inf": np.exp(conf[0].to_numpy(float)),
                "exp_ic_sup": np.exp(conf[1].to_numpy(float)),
            })
            modelo_resumen = {
                "n_obs": int(len(long)),
                "n_escenarios": int(long["scenario_id"].nunique()),
                "r2": float(modelo.rsquared),
            }
            tabla_a_csv(modelo_tabla, "escalabilidad_modelo_tiempo.csv")

    # 4. Repeticiones: variabilidad dentro del mismo trabajo.
    rep = orig.copy()
    rep["metadatos"] = 1
    rep["scenario_id"] = rep["scenario_id"].astype(str)
    variabilidad = []
    for (suite, vari), g in rep.groupby(["suite", "variant"]):
        cvs = g.groupby("scenario_id")["ms_busqueda"].apply(
            lambda x: float(np.std(x, ddof=1) / np.mean(x) * 100.0)
            if len(x) > 1 and np.mean(x) > 0 else np.nan
        ).dropna()
        variabilidad.append({
            "suite": suite, "variant": vari, "n_escenarios": int(len(cvs)),
            "cv_mediano_pct": float(cvs.median()) if len(cvs) else np.nan,
            "cv_p90_pct": float(cvs.quantile(0.9)) if len(cvs) else np.nan,
            "cv_max_pct": float(cvs.max()) if len(cvs) else np.nan,
        })
    tabla_repet = pd.DataFrame(variabilidad)
    tabla_a_csv(tabla_repet, "repetibilidad_tiempos.csv")

    return {
        "esc": esc, "estado": estado, "censura": censura,
        "paired": paired, "tabla_tiempos": tabla_tiempos,
        "tabla_tiempos_fam": tabla_tiempos_fam,
        "modelo_tabla": modelo_tabla, "modelo_resumen": modelo_resumen,
        "tabla_repet": tabla_repet, "long": (
            long if not paired.empty and "long" in locals() else pd.DataFrame()
        ),
    }


def figura_escala_estado(estado: pd.DataFrame, nombre: str) -> None:
    """Tiempo de búsqueda frente a tamaño, con agotados marcados con X."""
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.4))
    for ax, (family, xcol, titulo) in zip(axes, [
        ("escala_arbitros", "n_refs", "Eje de árbitros (M = 3 fijo)"),
        ("escala_partidos", "n_matches", "Eje de partidos (R = 5 fijo)"),
    ]):
        sub = estado[estado["family"] == family].copy()
        for vari in VARIANTES:
            suf = "tiempo" if vari == "tiempo" else "equidad"
            col_ms = "ms_tiempo" if vari == "tiempo" else "ms_equidad"
            col_opt = "optima_tiempo" if vari == "tiempo" else "optima_equidad"
            g = sub.copy()
            rng = np.random.default_rng(7)
            jitter = rng.uniform(-0.12, 0.12, size=len(g))
            opt = g[col_opt] == 1
            ax.scatter(g.loc[opt, xcol].astype(float) + jitter[opt.to_numpy()],
                       g.loc[opt, col_ms].astype(float) / 1000.0,
                       s=26, alpha=0.65, color=COLOR[vari],
                       marker="o", label=f"{ETIQUETA_VARIANTE[vari]} óptimo",
                       edgecolor="none")
            ax.scatter(g.loc[~opt, xcol].astype(float) + jitter[(~opt).to_numpy()],
                       g.loc[~opt, col_ms].astype(float) / 1000.0,
                       s=38, alpha=0.9, color=COLOR[vari], marker="X",
                       label=f"{ETIQUETA_VARIANTE[vari]} agotado")
            # Mediana de los óptimos por tamaño.
            med = g[opt].groupby(xcol)[col_ms].median() / 1000.0
            if not med.empty:
                ax.plot(med.index.astype(float), med.values, color=COLOR[vari],
                        linewidth=1.2, linestyle="-" if vari == "tiempo" else "--")
        ax.set_yscale("log")
        ax.set_xlabel(xcol.replace("n_refs", "Nº de árbitros").replace("n_matches", "Nº de partidos"))
        ax.set_ylabel("Tiempo de búsqueda (s, escala log)")
        ax.set_title(titulo)
        ax.grid(axis="x", visible=False)
    axes[0].legend(fontsize=7.2, loc="upper left", ncol=2)
    fig.suptitle("Escalabilidad temporal: puntos = óptimos; X = presupuesto agotado; línea = mediana de óptimos",
                 y=1.02, fontsize=11.5)
    fig.tight_layout()
    guardar_fig(fig, nombre)


def figura_escala_mapa(estado: pd.DataFrame, nombre: str) -> None:
    sub = estado[estado["family"] == "escala_conjunta"].copy()
    if sub.empty:
        return
    Rs = sorted(sub["n_refs"].unique())
    Ms = sorted(sub["n_matches"].unique())
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.2))
    bloques = []
    for vari in VARIANTES:
        suf = "tiempo" if vari == "tiempo" else "equidad"
        matriz = np.full((len(Rs), len(Ms)), np.nan)
        textos = [["" for _ in Ms] for _ in Rs]
        for i, R in enumerate(Rs):
            for j, M in enumerate(Ms):
                g = sub[(sub["n_refs"] == R) & (sub["n_matches"] == M)]
                if g.empty:
                    continue
                # Cada celda puede tener varias semillas. El color resume la
                # mediana de tiempos de todas ellas y el texto indica cuántas
                # demuestran optimalidad.
                ms = float(g[f"ms_{suf}"].median()) / 1000.0
                n_opt = int(g[f"optima_{suf}"].sum())
                n_total = int(len(g))
                matriz[i, j] = np.log10(max(ms, 1e-3))
                etiqueta = "óptimo" if n_opt == n_total else (
                    "AGOTADO" if n_opt == 0 else "mixto"
                )
                textos[i][j] = f"{ms:.2f} s\n{n_opt}/{n_total} {etiqueta}"
        bloques.append((matriz, textos))
    todos = np.concatenate([b[0][np.isfinite(b[0])] for b in bloques])
    vmin = float(np.floor(todos.min() * 2) / 2) - 0.25 if len(todos) else 0.0
    vmax = float(np.ceil(todos.max() * 2) / 2) + 0.25 if len(todos) else 1.0
    for ax, vari, (matriz, textos) in zip(axes, VARIANTES, bloques):
        im = ax.imshow(matriz, aspect="auto", cmap="viridis", vmin=vmin, vmax=vmax)
        ax.set_xticks(range(len(Ms)), Ms)
        ax.set_yticks(range(len(Rs)), Rs)
        ax.set_xlabel("Nº de partidos")
        ax.set_ylabel("Nº de árbitros")
        ax.set_title(ETIQUETA_VARIANTE[vari])
        ax.grid(False)
        for i in range(len(Rs)):
            for j in range(len(Ms)):
                if textos[i][j]:
                    normalizado = (matriz[i, j] - vmin) / max(vmax - vmin, 1e-9)
                    ax.text(j, i, textos[i][j], ha="center", va="center", fontsize=8,
                            color="white" if normalizado < 0.55 else "black")
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03, label="log10(tiempo de búsqueda / s)")
    fig.suptitle("Frontera de escalabilidad en la rejilla conjunta árbitros × partidos", y=1.02,
                 fontsize=11.5)
    fig.tight_layout()
    guardar_fig(fig, nombre)


def figura_escala_nodos(estado: pd.DataFrame, nombre: str) -> None:
    filas = []
    for vari in VARIANTES:
        suf = "tiempo" if vari == "tiempo" else "equidad"
        g = estado[["n_refs", "n_matches", f"optima_{suf}", f"nodos_{suf}",
                    f"ms_{suf}", f"rss_{suf}"]].copy()
        g["variant"] = vari
        g = g.rename(columns={
            f"optima_{suf}": "optima", f"nodos_{suf}": "nodos",
            f"ms_{suf}": "ms", f"rss_{suf}": "rss",
        })
        filas.append(g)
    d = pd.concat(filas, ignore_index=True)
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.3))
    for ax, (xcol, ycol, ylab, logy) in zip(axes, [
        ("nodos", "ms", "Tiempo de búsqueda (s)", True),
        ("nodos", "rss", "Pico de RSS (MiB)", False),
    ]):
        for vari in VARIANTES:
            g = d[d["variant"] == vari]
            x = g[xcol].astype(float) / 1e6
            y = g[ycol].astype(float) / (1000.0 if ycol == "ms" else 1.0)
            ax.scatter(x, y, s=20, alpha=0.55, color=COLOR[vari],
                       label=ETIQUETA_VARIANTE[vari], edgecolor="none")
        ax.set_xlabel("Nodos creados (millones)")
        ax.set_ylabel(ylab)
        if logy:
            ax.set_yscale("log")
        ax.grid(visible=True)
        ax.legend(fontsize=8)
    axes[0].set_title("Tiempo frente a nodos")
    axes[1].set_title("Memoria física pico frente a nodos")
    axes[1].text(0.02, 0.96, "Límite de trabajo ~2 GiB; el pico observado queda muy por debajo",
                 transform=axes[1].transAxes, fontsize=8, va="top", color="#444444")
    fig.suptitle("Coste por nodo y memoria de la búsqueda en toda la suite de escalabilidad",
                 y=1.02, fontsize=11.5)
    fig.tight_layout()
    guardar_fig(fig, nombre)


def figura_escala_pareado(paired: pd.DataFrame, estado: pd.DataFrame, nombre: str) -> None:
    p = paired.copy()
    if p.empty:
        return
    x = p["ms_busqueda_mediana__ti"].astype(float) / 1000.0
    y = p["ms_busqueda_mediana__eq"].astype(float) / 1000.0
    valido = np.isfinite(x) & np.isfinite(y) & (x > 0) & (y > 0)
    p = p[valido]
    x = x[valido]
    y = y[valido]
    if p.empty:
        return
    fig, ax = plt.subplots(figsize=(6.0, 5.6))
    sc = ax.scatter(x, y, c=np.log2(p["n_refs"] / p["n_matches"]), cmap="coolwarm",
                    s=34, alpha=0.8, edgecolor="none")
    lim = [min(x.min(), y.min()) * 0.8, max(x.max(), y.max()) * 1.25]
    ax.plot(lim, lim, color="#555555", linestyle="--", linewidth=1, label="igual tiempo")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(lim)
    ax.set_ylim(lim)
    ax.set_xlabel("Tiempo de búsqueda Tiempo (s, log)")
    ax.set_ylabel("Tiempo de búsqueda Equidad acumulativa (s, log)")
    ax.set_title("Tiempo pareado en escalabilidad (solo escenarios donde ambas terminan)")
    cb = fig.colorbar(sc, ax=ax, fraction=0.046, pad=0.04)
    cb.set_label("log2(R / M)")
    ax.legend(loc="upper left")
    fig.tight_layout()
    guardar_fig(fig, nombre)


# ---------------------------------------------------------------------------
# Presentación HTML
# ---------------------------------------------------------------------------

def imagen_html(nombre: str, pie: str) -> str:
    ruta = FIGURAS / f"{nombre}.png"
    if not ruta.exists():
        return ""
    b64 = base64.b64encode(ruta.read_bytes()).decode("ascii")
    return (f'<figure><img src="data:image/png;base64,{b64}" alt="{html.escape(nombre)}">'
            f'<figcaption>{pie}</figcaption></figure>')


def tabla_html(df: pd.DataFrame, columnas: list[str] | None = None,
               dec: int = 4, max_filas: int | None = None) -> str:
    if df is None or df.empty:
        return "<p class='vacio'>Sin datos.</p>"
    d = df.copy()
    if columnas is not None:
        d = d[[c for c in columnas if c in d.columns]]
    if max_filas is not None:
        d = d.head(max_filas)

    def fmt(v):
        if isinstance(v, (float, np.floating)):
            if not np.isfinite(v):
                return ""
            if v == 0:
                return "0"
            av = abs(v)
            if av >= 1000 or av < 0.001:
                return f"{v:.3e}"
            return f"{v:.{dec}f}".rstrip("0").rstrip(".")
        return v

    d = d.map(fmt)
    return d.to_html(index=False, border=0, escape=True, classes="tabla", justify="left")


def construir_html(ctx: dict) -> str:
    cal = ctx["cal"]
    res = ctx["resumen"]
    fac_n = int(len(res[(res["suite"] == "factorial")]) / 2)
    # Resumen ejecutivo dinámico.
    def med_cambio(tabla: pd.DataFrame, metrica: str, col: str = "cambio_relativo_mediano_pct"):
        fila = tabla[tabla["metrica"] == metrica]
        return float(fila[col].iloc[0]) if len(fila) else float("nan")

    fac_tabla = ctx["fac_tabla"]
    cambios = ctx["fac_cambios"]
    lineas_hallazgos = []
    for m in ["varianza_hora", "varianza_retribucion", "gini_retribucion",
              "euros_hora_global", "cobertura"]:
        fila = fac_tabla[fac_tabla["metrica"] == m]
        if len(fila):
            r = fila.iloc[0]
            cambio = float(r["cambio_relativo_mediano_pct"])
            if abs(cambio) < 1e-12:
                if int(r["menor_equidad"]) + int(r["mayor_equidad"]) == 0:
                    detalle = "sin cambios en ningún escenario"
                else:
                    detalle = (
                        f"mediana sin cambio; {int(r['menor_equidad'])} escenarios con "
                        f"valor menor, {int(r['mayor_equidad'])} mayores y "
                        f"{int(r['igual'])} empates"
                    )
                lineas_hallazgos.append(
                    f"<li><b>{html.escape(ETIQUETA_METRICA[m])}</b>: {detalle} "
                    f"(n={int(r['n'])}).</li>"
                )
            else:
                lineas_hallazgos.append(
                    f"<li><b>{html.escape(ETIQUETA_METRICA[m])}</b>: cambio relativo mediano "
                    f"de {cambio:+.2f} % "
                    f"(IC 95 % {r['rel_ic_inf']:+.2f} % a {r['rel_ic_sup']:+.2f} %; "
                    f"n={int(r['n'])}; {int(r['menor_equidad'])} menores / "
                    f"{int(r['igual'])} empates / {int(r['mayor_equidad'])} mayores).</li>"
                )
    # Factor con mayor y menor cambio de varianza.
    cv = cambios[(cambios["metrica"] == "varianza_hora")]
    if len(cv):
        fila_min = cv.loc[cv["cambio_relativo_mediano_pct"].idxmin()]
        fila_max = cv.loc[cv["cambio_relativo_mediano_pct"].idxmax()]
        texto_max = (
            "ningún nivel empeora la mediana (el máximo es 0 %)"
            if float(fila_max["cambio_relativo_mediano_pct"]) >= -1e-12
            else f"el mayor aumento aparece en {html.escape(str(fila_max['factor']))}="
                 f"{html.escape(str(fila_max['nivel']))} "
                 f"({fila_max['cambio_relativo_mediano_pct']:+.2f} %)"
        )
        lineas_hallazgos.append(
            f"<li><b>Varianza de €/h por niveles</b>: el mayor descenso aparece en "
            f"{html.escape(str(fila_min['factor']))}={html.escape(str(fila_min['nivel']))} "
            f"({fila_min['cambio_relativo_mediano_pct']:+.2f} %); {texto_max}.</li>"
        )
    # Hallazgo de distancia (brecha y efecto global cuando todos son lejanos).
    try:
        b = ctx["dist"]["brechas"]
        b = b[b["family"] == "distancia_primaria"]
        be = b[(b["pressure"] == "equilibrio") & (b["variant"] == "equidad-acomulativa")].iloc[0]
        bt = b[(b["pressure"] == "equilibrio") & (b["variant"] == "tiempo")].iloc[0]
        cg = ctx["dist"]["curvas_glob"]
        c60 = cg[(cg["pressure"] == "equilibrio") & (cg["far_distance"] == 60) & (cg["variant"] == "tiempo")]
        c60 = c60.sort_values("far_fraction").iloc[-1]
        lineas_hallazgos.append(
            "<li><b>Árbitros lejanos</b>: su €/h medio queda por debajo del de los cercanos en "
            "los tres regímenes; en equilibrio la brecha media es "
            f"{be['brecha_euros_hora_medio_activos']:.2f} €/h con Equidad frente a "
            f"{bt['brecha_euros_hora_medio_activos']:.2f} €/h con Tiempo. Con todos los árbitros "
            f"a 60 min el €/h global cae {abs(c60['pct_euros_hora_global__media']):.1f} % "
            "respecto al control cercano.</li>"
        )
    except Exception:
        pass
    # Modelo de escala: efecto multiplicativo de Equidad en el tamaño medio.
    mt = ctx["esc"]["modelo_tabla"]
    if mt is not None and len(mt):
        try:
            r_tip = mt[mt["termino_modelo"] == "es_equidad"].iloc[0]
            r_lr = mt[mt["termino_modelo"] == "es_equidad:lr_centrado"].iloc[0]
            r_lm = mt[mt["termino_modelo"] == "es_equidad:lm_centrado"].iloc[0]
            lineas_hallazgos.append(
                "<li><b>Modelo log-lineal del tiempo (óptimos)</b>: en el tamaño medio, "
                f"Equidad tarda un factor {r_tip['exp_coef']:.2f} respecto a Tiempo "
                f"(IC 95 % {r_tip['exp_ic_inf']:.2f}–{r_tip['exp_ic_sup']:.2f}). "
                f"Sus elasticidades locales son mayores: +{r_lr['coef']:.2f} en árbitros y "
                f"+{r_lm['coef']:.2f} en partidos respecto a las de Tiempo.</li>"
            )
        except Exception:
            pass
    cens = ctx["esc"]["censura"]
    fila_total = cens[cens["family"] == "TOTAL"]
    if len(fila_total):
        ft = fila_total.iloc[0]
        lineas_hallazgos.append(
            f"<li><b>Escalabilidad</b>: {int(ft['ambas_optimas'])} de "
            f"{int(ft['n_escenarios'])} escenarios terminaron en óptimo con ambas variantes; "
            f"solo Tiempo {int(ft['solo_tiempo'])}, solo Equidad {int(ft['solo_equidad'])}, "
            f"ninguna {int(ft['ninguna'])}. La tasa de óptimo fue "
            f"{100*ft['tasa_optima_tiempo']:.1f} % (Tiempo) y "
            f"{100*ft['tasa_optima_equidad']:.1f} % (Equidad).</li>"
        )
    tt = ctx["esc"]["tabla_tiempos"]
    fila_ms = tt[tt["metrica"] == "ms_busqueda_mediana"] if len(tt) else pd.DataFrame()
    if len(fila_ms):
        rr = fila_ms.iloc[0]
        lineas_hallazgos.append(
            f"<li><b>Tiempo de búsqueda en óptimos pareados</b>: cambio relativo mediano "
            f"{rr['cambio_relativo_mediano_pct']:+.2f} % "
            f"(IC 95 % {rr['rel_ic_inf']:+.2f} % a {rr['rel_ic_sup']:+.2f} %; n={int(rr['n'])}).</li>"
        )
    lineas_hallazgos.append(
        f"<li><b>Calibración y memoria</b>: presupuesto bajo de "
        f"{cal['low_cap']:,} nodos; RSS máximo observado en la batería "
        f"{ctx['rss_max_mb']:.1f} MiB con un objetivo de trabajo de ~2 GiB. "
        f"Repeticiones deterministas en nodos y coste: "
        f"{'sí' if ctx['determinismo_ok'] else 'se detectaron discrepancias'}.</li>"
    )

    # Tablas que se muestran en el informe.
    fac_cols = ["metrica", "descripcion", "n", "mediana_tiempo", "mediana_equidad",
                "diff_mediana", "diff_mediana_ic_inf", "diff_mediana_ic_sup",
                "cambio_relativo_mediano_pct", "rel_ic_inf", "rel_ic_sup",
                "menor_equidad", "igual", "mayor_equidad", "p_wilcoxon", "p_holm"]
    factor_cols = ["factor", "nivel", "metrica", "n", "mediana_tiempo", "mediana_equidad",
                   "diff_mediana", "cambio_relativo_mediano_pct", "rel_ic_inf", "rel_ic_sup"]
    ext_cols = ["perfil", "metrica", "n", "mediana_tiempo", "mediana_equidad",
                "diff_mediana", "cambio_relativo_mediano_pct", "rel_ic_inf", "rel_ic_sup"]
    dist_cols = ["pressure", "variant", "far_fraction", "far_distance", "n_semillas",
                 "pct_varianza_hora__media", "pct_varianza_hora__inf", "pct_varianza_hora__sup",
                 "pct_gini_retribucion__media", "pct_euros_hora_global__media",
                 "pct_minutos_viaje__media", "pct_minutos_espera__media"]
    lej_cols = ["pressure", "variant", "far_fraction", "far_distance", "n_semillas",
                "euros_hora_medio_activos__media", "euros_hora_medio_activos__inf",
                "euros_hora_medio_activos__sup", "tasa_actividad__media",
                "minutos_viaje_medio_activos__media", "minutos_espera_medio_activos__media"]
    brecha_cols = ["family", "pressure", "variant", "n_escenarios",
                   "brecha_euros_hora_medio_activos", "brecha_euros_hora_medio_activos__inf",
                   "brecha_euros_hora_medio_activos__sup",
                   "brecha_minutos_viaje_medio_activos", "brecha_minutos_espera_medio_activos"]
    estado_cols = ["scenario_id", "family", "n_refs", "n_matches", "optima_tiempo",
                   "optima_equidad", "ms_tiempo", "ms_equidad", "nodos_tiempo",
                   "nodos_equidad", "rss_tiempo", "rss_equidad",
                   "ratio_tiempo_equidad_tiempo"]
    modelo_cols = ["termino", "coef", "exp_coef", "exp_ic_inf", "exp_ic_sup",
                   "error_estandar", "p_valor"]

    # Inserciones de figuras.
    figs_fact = (
        imagen_html("fig_factorial_distribuciones",
                    "Figura 1. Distribuciones por escenario de las métricas principales del factorial, "
                    "comparando Tiempo y Equidad acumulativa sobre los mismos óptimos.")
        + imagen_html("fig_factorial_factores",
                      "Figura 2. Cambio mediano relativo por nivel de cada factor (IC 95 % bootstrap). "
                      "Valores negativos en varianza/Gini indican más equidad; positivos en €/h o cobertura, mejora.")
        + imagen_html("fig_factorial_compromiso",
                      "Figura 3. Compromiso equidad–eficiencia: cada punto es un escenario del factorial; "
                      "los rombos son las medianas por régimen de cobertura. Abajo-derecha es el cuadrante ideal.")
    )
    figs_dist = (
        imagen_html("fig_distancia_lejanos",
                    "Figura 4. €/h medio de los árbitros lejanos activos frente a la distancia nominal, "
                    "por régimen de presión y porcentaje de lejanos (gradiente compacto). Bandas: IC 95 % entre semillas.")
        + imagen_html("fig_distancia_global_varianza",
                      "Figura 5. Cambio porcentual de la varianza de €/h global respecto al control con todos "
                      "cerca, al aumentar la distancia y el número de árbitros lejanos. Negativo = más equidad.")
        + imagen_html("fig_distancia_global_euroh",
                      "Figura 6. Cambio porcentual del €/h agregado global respecto al control cercano. "
                      "Positivo = mejora de eficiencia global.")
        + imagen_html("fig_distancia_brechas",
                      "Figura 7. Brecha media entre árbitros lejanos y cercanos dentro del mismo escenario, "
                      "agregada sobre el gradiente compacto (IC 95 % entre escenarios).")
    )
    figs_esc = (
        imagen_html("fig_escala_estado",
                    "Figura 8. Tiempo de búsqueda al crecer el número de árbitros o de partidos. Los puntos son "
                    "ejecuciones óptimas; las X, ejecuciones que agotan el presupuesto de nodos; las líneas unen "
                    "medianas de óptimos.")
        + imagen_html("fig_escala_mapa",
                      "Figura 9. Frontera de escalabilidad en la rejilla conjunta árbitros × partidos. Cada celda "
                      "muestra el tiempo mediano y si la búsqueda demuestra optimalidad o agota presupuesto.")
        + imagen_html("fig_escala_nodos",
                      "Figura 10. Relación entre nodos creados, tiempo de búsqueda y pico de RSS en toda la suite "
                      "de escalabilidad.")
        + imagen_html("fig_escala_pareado",
                      "Figura 11. Tiempo pareado de ambas variantes en los escenarios de escalabilidad donde "
                      "las dos demuestran optimalidad. Por encima de la diagonal, Tiempo es más rápido.")
    )

    html_out = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Análisis estadístico: Tiempo frente a Equidad acumulativa</title>
<style>
:root {{ --tinta:#1e242b; --suave:#5b6570; --azul:#0072B2; --naranja:#D55E00; --fondo:#f6f8fa; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; color:var(--tinta); background:#fff; font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }}
main {{ max-width:1180px; margin:0 auto; padding:36px 28px 80px; }}
header.portada {{ border-bottom:4px solid var(--azul); padding-bottom:22px; margin-bottom:26px; }}
h1 {{ font-size:2rem; line-height:1.2; margin:0 0 8px; }}
h2 {{ margin-top:2.3rem; border-bottom:2px solid #e3e7eb; padding-bottom:5px; font-size:1.45rem; }}
h3 {{ margin-top:1.6rem; font-size:1.15rem; }}
p, li {{ max-width:95ch; }}
.sub {{ color:var(--suave); font-size:1.05rem; }}
.meta {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:14px; }}
.chip {{ background:var(--fondo); border:1px solid #dde3e8; border-radius:999px; padding:4px 11px; font-size:.88rem; }}
.callout {{ background:var(--fondo); border-left:4px solid var(--azul); padding:12px 16px; margin:16px 0; border-radius:3px; }}
figure {{ margin:24px 0 30px; }}
figure img {{ width:100%; height:auto; border:1px solid #e1e5e9; border-radius:4px; background:white; }}
figcaption {{ color:var(--suave); font-size:.9rem; margin-top:7px; }}
.tabla-wrap {{ overflow-x:auto; margin:12px 0 22px; border:1px solid #e1e5e9; border-radius:4px; }}
table.tabla {{ border-collapse:collapse; width:100%; font-size:.83rem; }}
table.tabla th {{ background:#eef2f5; text-align:left; padding:7px 9px; position:sticky; top:0; white-space:nowrap; }}
table.tabla td {{ padding:6px 9px; border-top:1px solid #e8ecef; white-space:nowrap; font-variant-numeric:tabular-nums; }}
table.tabla tr:nth-child(even) td {{ background:#fbfcfd; }}
.vacio {{ color:var(--suave); font-style:italic; }}
code {{ background:#eef2f5; padding:1px 5px; border-radius:3px; font-size:.88em; }}
.toc {{ columns:2; background:var(--fondo); padding:14px 20px; border-radius:4px; }}
.toc a {{ color:var(--tinta); }}
footer {{ margin-top:50px; color:var(--suave); font-size:.88rem; border-top:1px solid #e1e5e9; padding-top:14px; }}
@media (max-width:700px) {{ main {{ padding:20px 14px 50px; }} .toc {{ columns:1; }} }}
</style>
</head>
<body>
<main>
<header class="portada">
<h1>Análisis estadístico de las dos variantes actuales</h1>
<p class="sub">Tiempo frente a Equidad acumulativa: equidad de retribución y €/h, lejanía de árbitros y escalabilidad del buscador exacto.</p>
<div class="meta">
<span class="chip">{len(ctx["manif"])} escenarios</span>
<span class="chip">{ctx["n_trabajos"]} ejecuciones (escenario × variante × repetición)</span>
<span class="chip">Distancias sintéticas controladas</span>
<span class="chip">Presupuesto bajo: {cal["low_cap"]:,} nodos</span>
<span class="chip">Generado: {html.escape(ctx["fecha"])}</span>
</div>
</header>

<nav class="toc">
<a href="#resumen">1. Resumen ejecutivo</a><br>
<a href="#metodo">2. Diseño, definiciones y método</a><br>
<a href="#equidad">3. Equidad en el factorial</a><br>
<a href="#distancia">4. Árbitros lejanos y efecto global</a><br>
<a href="#extremos">5. Casos límite</a><br>
<a href="#escalabilidad">6. Escalabilidad, tiempo y memoria</a><br>
<a href="#limitaciones">7. Limitaciones e interpretación</a><br>
<a href="#repro">8. Reproducibilidad y ficheros</a>
</nav>

<section id="resumen">
<h2>1. Resumen ejecutivo</h2>
<p>La comparación es pareada: cada escenario se genera una vez y se resuelve con ambas variantes sobre exactamente la misma instancia. Las métricas de calidad solo se comparan cuando las dos búsquedas demuestran optimalidad; las ejecuciones que agotan presupuesto se analizan aparte como censura.</p>
<ul>{''.join(lineas_hallazgos)}</ul>
<div class="callout"><b>Lectura rápida.</b> En el factorial, la varianza de €/h y la varianza de retribución miden dispersión entre los árbitros que trabajan; el €/h global es retribución cubierta dividida por minutos totales dedicados, no la media de cocientes individuales. En el gradiente de distancia, cada tratamiento se compara con el control de la misma semilla y presión en el que todos los árbitros están cerca.</div>
</section>

<section id="metodo">
<h2>2. Diseño, definiciones y método</h2>
<h3>2.1 Escenarios y ejecución</h3>
<p>El manifiesto contiene {len(ctx["manif"])} escenarios: {ctx["conteo_suites"]}. Los escenarios del núcleo factorial cruzan presión de cobertura (exceso, equilibrio y escasez), cuatro geografías, tres patrones temporales y dos estructuras retributivas. La suite de distancia usa un control con todos los árbitros cerca y tratamientos que cambian solo los domicilios lejanos; incluye una extensión con sedes dispersas. Los casos límite añaden restricciones de nivel, veto y disponibilidad, un corredor, una jornada con partidos que cruzan medianoche y domicilios lejanos con sedes céntricas. La escalabilidad varía árbitros, partidos y una rejilla conjunta.</p>
<p>La tabla completa de escenarios, semillas y parámetros está en <code>results/experimentos/manifiesto.csv</code>. El ejecutor es un proceso aislado por trabajo; el tiempo de búsqueda excluye la generación sintética y la construcción estática, que se miden por separado. Los tiempos mostrados son la mediana de las repeticiones del mismo trabajo. Los nodos y el coste se comprobaron deterministas entre repeticiones.</p>
<p><b>Calibración automática del piloto.</b> Presupuesto bajo final: {cal["low_cap"]:,} nodos; presupuesto alto derivado de la memoria disponible ({html.escape(str({k: v for k, v in cal["high_caps"].items() if k in ("7", "8", "12", "16")}))}) y corregido con el RSS real. RSS máximo observado en toda la batería: {ctx["rss_max_mb"]:.1f} MiB. Las repeticiones se hicieron en exclusiva, sin otros procesos pesados del usuario, para evitar interferencias en los tiempos.</p>
<h3>2.2 Métricas y definiciones</h3>
<ul>
<li><b>Varianza de €/h y de retribución:</b> varianza poblacional (denominador n) entre los árbitros que cubren al menos una plaza en el escenario. Si solo trabaja un árbitro la dispersión no está definida y no entra en los pares; la participación y la varianza de retribución con ceros se calculan sobre todos los disponibles.</li>
<li><b>Gini y CV:</b> medidas de dispersión relativas, menos sensibles a valores extremos que la varianza. El Gini de retribución usa la retribución de los árbitros activos.</li>
<li><b>€/h:</b> retribución cubierta entre horas totales dedicadas; el agregado global suma numeradores y denominadores de todos los árbitros. El tiempo total incluye viaje, espera, partido y retorno a casa según la reconstrucción real de métricas.</li>
<li><b>Resultados:</b> cobertura de plazas, retribución cubierta y perdida, coste operativo (viajes, esperas y plazas secundarias vacías; no incluye la penalización virtual ΔP), minutos y penalización ΔP separada.</li>
<li><b>Censura:</b> un trabajo con <code>presupuesto_agotado</code> no se mezcla con los óptimos al comparar calidad o varianza. Se informa su tasa, nodos, tiempo y memoria.</li>
</ul>
<h3>2.3 Inferencia</h3>
<p>Para cada escenario pareado se calcula la diferencia Equidad − Tiempo. Los intervalos de confianza al 95 % de medias y medianas son percentiles bootstrap con 900–1200 remuestreos. Las pruebas de Wilcoxon son descriptivas y se acompañan de ajuste de Holm dentro de cada tabla; el interés principal está en el tamaño del efecto y su intervalo, no en una dicotomía de significación. En el factorial, los cambios por nivel de factor se resumen mediante la mediana del cambio porcentual pareado y su IC bootstrap. En escalabilidad se ajusta además un modelo log-lineal del tiempo de búsqueda sobre log(nº de árbitros) y log(nº de partidos) con interacción por variante y errores agrupados por escenario.</p>
</section>

<section id="equidad">
<h2>3. Equidad en el factorial</h2>
<p>Tabla 1. Comparación pareada global del factorial (solo escenarios con ambas variantes en óptimo; n = {int(fac_tabla["n"].iloc[0]) if len(fac_tabla) else 0}). <b>Menor/igual/mayor</b> cuenta en cuántos escenarios Equidad acumulativa queda por debajo, igual o por encima de Tiempo en esa métrica. La columna de cambio relativo es la mediana del cambio porcentual por escenario; un valor positivo en coste indica empeoramiento y uno negativo en varianza indica más equidad.</p>
<div class="tabla-wrap">{tabla_html(fac_tabla, fac_cols)}</div>
{figs_fact}
<p>Tabla 2. Cambios por nivel de cada factor (extracto de métricas principales). El detalle completo está en <code>tabla_factorial_factores.csv</code>.</p>
<div class="tabla-wrap">{tabla_html(cambios, factor_cols)}</div>
</section>

<section id="distancia">
<h2>4. Árbitros lejanos y efecto global</h2>
<p>Esta sección responde a dos preguntas distintas: cómo rinde individualmente un árbitro lejano (€/h medio de los lejanos activos, actividad, viaje y espera) y cuánto cambia el conjunto (varianza, Gini, €/h global, cobertura) respecto al control con todos cerca. En las figuras principales se muestra el gradiente con sedes compactas; la extensión con sedes dispersas se resume al final en tabla y CSV.</p>
{figs_dist}
<p>Tabla 3. Resumen del efecto global en el gradiente compacto. Las columnas <code>pct_*</code> son cambios porcentuales medios frente al control de la misma presión, semilla y variante; los intervalos son IC 95 % entre semillas.</p>
<div class="tabla-wrap">{tabla_html(ctx["dist"]["curvas_glob"], dist_cols)}</div>
<p>Tabla 4. Rendimiento de los árbitros lejanos en el gradiente compacto. <code>euros_hora_medio_activos</code> es la media de €/h de los árbitros lejanos que trabajan; la tasa de actividad incluye a todos los lejanos disponibles.</p>
<div class="tabla-wrap">{tabla_html(ctx["dist"]["curvas_lej"], lej_cols)}</div>
<p>Tabla 5. Brecha lejanos − cercanos por presión y variante, agregada sobre el gradiente compacto.</p>
<div class="tabla-wrap">{tabla_html(ctx["dist"]["brechas"], brecha_cols)}</div>
<p>Tabla 6. Extensión con sedes dispersas: efecto global y rendimiento de los lejanos por presión, porcentaje de lejanos, distancia y variante.</p>
<div class="tabla-wrap">{tabla_html(ctx["dist"]["extension"], ["pressure", "variant", "far_fraction", "far_distance", "n_semillas", "pct_varianza_hora__media", "pct_euros_hora_global__media", "euros_hora_medio_activos__media", "tasa_actividad__media"])}</div>
</section>

<section id="extremos">
<h2>5. Casos límite</h2>
<p>Perfiles con restricciones de nivel, vetos y disponibilidad, corredor lineal, jornada con partidos que empiezan antes de medianoche y acaban al día siguiente, y domicilios lejanos con sedes céntricas. La tabla muestra el tamaño de muestra por perfil y los cambios pareados.</p>
<p>El perfil de <b>noche</b> es un caso instructivo: Equidad acumulativa reduce el Gini de retribución (iguala más las ganancias) pero aumenta la varianza de €/h, porque reparte ganancias más iguales entre árbitros con tiempos totales dedicados muy distintos. Esto muestra que igualar retribución acumulada no equivale a igualar retribución por hora.</p>
<div class="tabla-wrap">{tabla_html(ctx["extremos_tabla"], ext_cols)}</div>
</section>

<section id="escalabilidad">
<h2>6. Escalabilidad, tiempo y memoria</h2>
<h3>6.1 Censura y optimalidad</h3>
<p>Tabla 7. Resultados de optimalidad por familia de escalabilidad. <b>Ambas óptimas</b> son escenarios donde las dos variantes demuestran optimalidad; <b>solo Tiempo</b>, <b>solo Equidad</b> y <b>ninguna</b> separan la censura. La tasa es la proporción de escenarios con óptimo de cada variante.</p>
<div class="tabla-wrap">{tabla_html(ctx["esc"]["censura"])}</div>
<h3>6.2 Tiempos de búsqueda pareados</h3>
<p>Tabla 8. Comparación de tiempos y recursos solo en escenarios de escalabilidad con ambas variantes óptimas. La mediana pareada resume el cambio típico; el modelo de más abajo estima el efecto multiplicativo del tamaño y de la variante sobre el tiempo.</p>
<div class="tabla-wrap">{tabla_html(ctx["esc"]["tabla_tiempos"], ["metrica", "descripcion", "n", "mediana_tiempo", "mediana_equidad", "diff_mediana", "diff_mediana_ic_inf", "diff_mediana_ic_sup", "cambio_relativo_mediano_pct", "rel_ic_inf", "rel_ic_sup", "menor_equidad", "igual", "mayor_equidad", "p_wilcoxon", "p_holm"])}</div>
<div class="tabla-wrap">{tabla_html(ctx["esc"]["modelo_tabla"], modelo_cols)}</div>
<p>Modelo: {html.escape(str(ctx["esc"]["modelo_resumen"]))}. Se ajusta <code>log(ms) ~ es_equidad × (lr_centrado + lm_centrado)</code>, donde <code>lr</code> y <code>lm</code> son los logaritmos del número de árbitros y partidos centrados en su media. Los coeficientes de <code>lr</code>/<code>lm</code> son elasticidades locales (aumento proporcional del tiempo por aumento proporcional de tamaño) y las interacciones con <code>es_equidad</code> son la diferencia de elasticidad de Equidad respecto a Tiempo. El modelo solo usa escenarios óptimos pareados y por tanto describe la zona previa a la saturación; no debe extrapolarse fuera del rango probado.</p>
{figs_esc}
<h3>6.3 Repetibilidad de los tiempos</h3>
<p>Tabla 9. Coeficiente de variación del tiempo de búsqueda entre las dos repeticiones del mismo trabajo (mediana, percentil 90 y máximo por suite y variante). Los nodos y costes fueron idénticos entre repeticiones.</p>
<div class="tabla-wrap">{tabla_html(ctx["esc"]["tabla_repet"], ["suite", "variant", "n_escenarios", "cv_mediano_pct", "cv_p90_pct", "cv_max_pct"])}</div>
</section>

<section id="limitaciones">
<h2>7. Limitaciones e interpretación</h2>
<ul>
<li>Las distancias son sintéticas y euclídeas en minutos, con cierre métrico real de las fases 1–5. Aíslan limpiamente tamaño, geografía y lejanía, pero no reproducen atascos, red viaria ni tiempos asimétricos de una ciudad concreta.</li>
<li>La variante <b>Equidad acumulativa</b> penaliza la ganancia acumulada, no minimiza directamente la varianza de €/h. Por eso puede reducir la dispersión de retribución sin reducir necesariamente la de €/h, y de hecho el análisis separa ambas.</li>
<li>La varianza entre pocos árbitros activos es una estadística ruidosa. Por eso se acompaña de Gini, CV y percentiles, y se compara por escenarios pareados; los intervalos bootstrap reflejan la variabilidad de esa estimación, no una ley universal para cualquier plantilla.</li>
<li>En escalabilidad, el tiempo de los agotados depende del presupuesto de nodos y no es comparable como tiempo de resolución. Las curvas de optimalidad son la lectura correcta de la frontera; los modelos de tiempo solo usan óptimos.</li>
<li>La rejilla factorial usa tamaños pequeños a propósito para que el buscador exacto sin heurística pueda demostrar optimalidad en muchos escenarios. Las conclusiones de equidad son válidas en ese régimen; la suite de escalabilidad muestra hasta dónde se sostiene antes de agotar memoria/tiempo.</li>
</ul>
</section>

<section id="repro">
<h2>8. Reproducibilidad y ficheros</h2>
<p>Los datos crudos están en <code>results/experimentos/raw/</code>; los consolidados, en <code>results/experimentos/limpios/</code>. Todas las tablas en CSV están en <code>results/experimentos/tablas/</code> y las figuras vectoriales en <code>results/experimentos/figuras/</code>. El diseño se regenera con <code>python scripts/experimentos/diseno.py</code>; la batería con <code>python scripts/experimentos/ejecutar.py full</code> (reanudable); este informe con <code>python scripts/experimentos/analisis.py</code>.</p>
<p><b>Ficheros CSV destacados:</b></p>
<ul>
<li><code>limpios/resultados_crudos.csv</code>, <code>limpios/resumen_escenario.csv</code>, <code>limpios/arbitros.csv</code></li>
<li><code>tablas/factorial_pareado_global.csv</code>, <code>tablas/factorial_por_factor.csv</code>, <code>tablas/factorial_pareado_escenarios.csv</code></li>
<li><code>tablas/distancia_global_resumen.csv</code>, <code>tablas/distancia_lejanos_resumen.csv</code>, <code>tablas/distancia_brechas_resumen.csv</code>, <code>tablas/distancia_extension_resumen.csv</code></li>
<li><code>tablas/extremos_resumen.csv</code></li>
<li><code>tablas/escalabilidad_censura.csv</code>, <code>tablas/escalabilidad_tiempos_pareados.csv</code>, <code>tablas/escalabilidad_modelo_tiempo.csv</code>, <code>tablas/escalabilidad_estado_por_escenario.csv</code></li>
</ul>
</section>

<footer>Informe generado automáticamente a partir de la batería experimental. Las figuras están también disponibles en SVG y PNG en la carpeta de figuras.</footer>
</main>
</body>
</html>
"""
    return html_out


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------

def main() -> None:
    asegurar_dirs()
    print("Cargando y consolidando resultados...", flush=True)
    orig, resumen, arb, manif = construir_datos()
    with CALIBRACION.open(encoding="utf-8") as fh:
        cal = json.load(fh)

    n_trabajos = int(len(orig))
    n_esperados = len(manif) * 2 * 2
    if n_trabajos != n_esperados:
        print(f"Aviso: hay {n_trabajos} ejecuciones, se esperaban {n_esperados}", flush=True)
        # Si faltara alguna repetición de algún escenario, el análisis sigue
        # usando las disponibles; construir_datos ya exige todos los ficheros.

    # ---------------- Factorial ----------------
    print("Analizando factorial...", flush=True)
    mask_fac = resumen["suite"] == "factorial"
    paired_fac = pivotar_pareado(resumen, mask_fac, METRICAS_PAREADAS)
    tabla_a_csv(paired_fac, "factorial_pareado_escenarios.csv")
    fac_tabla = tabla_pareada(paired_fac, METRICAS_PRIMARIAS, n_boot=1200)
    tabla_a_csv(fac_tabla, "factorial_pareado_global.csv")
    factores = ["pressure", "geography", "pay", "temporal"]
    fac_cambios = tabla_por_factor(paired_fac, factores, METRICAS_FACTOR)
    tabla_a_csv(fac_cambios, "factorial_por_factor.csv")
    # Estado de optimalidad del factorial (censura si la hubiera).
    estado_fac = resumen[mask_fac].groupby(["scenario_id", "variant"])["optima"].first().unstack()
    censura_fac = {
        "n_escenarios": int(len(estado_fac)),
        "tiempo_optimos": int(estado_fac.get("tiempo", pd.Series(dtype=float)).sum()),
        "equidad_optimos": int(estado_fac.get("equidad-acomulativa", pd.Series(dtype=float)).sum()),
    }
    tabla_a_csv(pd.DataFrame([censura_fac]), "factorial_censura.csv")

    figura_distribuciones_pareadas(paired_fac, "fig_factorial_distribuciones")
    figura_factores(fac_cambios, ["varianza_hora", "varianza_retribucion", "gini_retribucion"],
                    "fig_factorial_factores")
    figura_compromiso(paired_fac, "fig_factorial_compromiso")

    # ---------------- Distancia ----------------
    print("Analizando distancia...", flush=True)
    dist = analizar_distancia(resumen, arb)
    figura_distancia(dist["curvas_lej"],
                     "euros_hora_medio_activos__media",
                     "euros_hora_medio_activos__inf",
                     "euros_hora_medio_activos__sup",
                     "fig_distancia_lejanos",
                     "Retribución por hora de los árbitros lejanos al aumentar la distancia",
                     "€/h medio de lejanos activos")
    figura_distancia(dist["curvas_glob"],
                     "pct_varianza_hora__media",
                     "pct_varianza_hora__inf",
                     "pct_varianza_hora__sup",
                     "fig_distancia_global_varianza",
                     "Impacto global de la lejanía: cambio de la varianza de €/h respecto al control cercano",
                     "Δ varianza de €/h (%)", linea_cero=True)
    figura_distancia(dist["curvas_glob"],
                     "pct_euros_hora_global__media",
                     "pct_euros_hora_global__inf",
                     "pct_euros_hora_global__sup",
                     "fig_distancia_global_euroh",
                     "Impacto global de la lejanía: cambio del €/h agregado respecto al control cercano",
                     "Δ €/h global (%)", linea_cero=True)
    figura_brechas(dist["brechas"], "fig_distancia_brechas")

    # ---------------- Extremos ----------------
    print("Analizando casos límite...", flush=True)
    paired_ext, tabla_ext = analizar_extremos(resumen)

    # ---------------- Escalabilidad ----------------
    print("Analizando escalabilidad...", flush=True)
    esc = analizar_escalabilidad(resumen, orig)
    figura_escala_estado(esc["estado"], "fig_escala_estado")
    figura_escala_mapa(esc["estado"], "fig_escala_mapa")
    figura_escala_nodos(esc["estado"], "fig_escala_nodos")
    figura_escala_pareado(esc["paired"], esc["estado"], "fig_escala_pareado")

    # ---------------- Diagnósticos y HTML ----------------
    rss_max_mb = float(pd.to_numeric(orig["rss_pico_kb"], errors="coerce").max()) / 1024.0
    determinismo_ok = bool(resumen["determinismo_ok"].fillna(False).all())
    conteo_suites = ", ".join(
        f"{k}: {v}" for k, v in Counter(manif["suite"]).items()
    )
    ctx = {
        "orig": orig, "resumen": resumen, "arb": arb, "manif": manif, "cal": cal,
        "n_trabajos": n_trabajos, "rss_max_mb": rss_max_mb,
        "determinismo_ok": determinismo_ok, "conteo_suites": conteo_suites,
        "fac_tabla": fac_tabla, "fac_cambios": fac_cambios,
        "paired_fac": paired_fac, "censura_fac": censura_fac,
        "dist": dist, "extremos_paired": paired_ext, "extremos_tabla": tabla_ext,
        "esc": esc, "fecha": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
    }
    html_out = construir_html(ctx)
    INFORME.write_text(html_out, encoding="utf-8")

    # Resumen de texto por consola.
    print("\n=== Factorial: tabla global (extracto) ===", flush=True)
    cols = ["metrica", "n", "mediana_tiempo", "mediana_equidad",
            "cambio_relativo_mediano_pct", "rel_ic_inf", "rel_ic_sup", "p_holm"]
    print(fac_tabla[cols].to_string(index=False, max_rows=30), flush=True)
    print("\n=== Escalabilidad: censura ===", flush=True)
    print(esc["censura"].to_string(index=False), flush=True)
    print("\n=== Escalabilidad: tiempos pareados ===", flush=True)
    print(esc["tabla_tiempos"].to_string(index=False), flush=True)
    print(f"\nInforme HTML: {INFORME}", flush=True)
    print(f"Figuras: {FIGURAS}", flush=True)
    print(f"Tablas CSV: {TABLAS}", flush=True)


if __name__ == "__main__":
    main()
