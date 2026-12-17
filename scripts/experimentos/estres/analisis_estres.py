#!/usr/bin/env python3
"""Análisis de la batería de estrés y frontera.

Reutiliza las utilidades estadísticas y de formato de la batería principal,
pero lee únicamente `results/experimentos_estres/` y genera su propio informe,
tablas y figuras. El foco es la frontera de optimalidad, la censura, el coste
temporal cerca del límite y qué factores estructurales la adelantan.
"""

from __future__ import annotations

import base64
import html
import json
import math
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from scipy import stats

ROOT = Path(__file__).resolve().parents[3]
STRESS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts" / "experimentos"))
import analisis as base  # noqa: E402

STRESS = ROOT / "results" / "experimentos_estres"

# Redirigir todas las rutas del módulo base antes de llamar a sus funciones.
base.RESULTS = STRESS
base.RAW = STRESS / "raw"
base.RESULTADOS = base.RAW / "resultados"
base.ARBITROS = base.RAW / "arbitros"
base.LIMPIO = STRESS / "limpios"
base.TABLAS = STRESS / "tablas"
base.FIGURAS = STRESS / "figuras"
base.MANIFIESTO = STRESS / "manifiesto.csv"
base.CALIBRACION = STRESS / "calibracion.json"
base.INFORME = STRESS / "informe_estres.html"

COLOR = base.COLOR
VARIANTES = base.VARIANTES
ETIQUETA = base.ETIQUETA_VARIANTE
LOW_CAP = None


def wilson(k: int, n: int) -> tuple[float, float, float]:
    if n <= 0:
        return float("nan"), float("nan"), float("nan")
    z = 1.959963984540054
    p = k / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / den
    return p, max(0.0, centro - half), min(1.0, centro + half)


def mediana_segura(x) -> float:
    x = pd.to_numeric(pd.Series(x), errors="coerce").dropna()
    return float(x.median()) if len(x) else float("nan")


def tabla_resumen_suites(orig: pd.DataFrame, res: pd.DataFrame) -> pd.DataFrame:
    filas = []
    for (suite, vari), g in res.groupby(["suite", "variant"]):
        o = orig[(orig["suite"] == suite) & (orig["variant"] == vari)]
        opt = g[g["optima"] == 1]
        cen = g[g["optima"] == 0]
        filas.append({
            "suite": suite,
            "variant": vari,
            "n_escenarios": int(len(g)),
            "n_ejecuciones": int(len(o)),
            "ejecuciones_optimas": int((o["optima"] == 1).sum()),
            "escenarios_optimos": int((g["optima"] == 1).sum()),
            "tasa_escenarios_optimos": float((g["optima"] == 1).mean()),
            "ms_mediana_optimos": mediana_segura(opt["ms_busqueda_mediana"]),
            "ms_mediana_agotados": mediana_segura(cen["ms_busqueda_mediana"]),
            "nodos_mediana_optimos": mediana_segura(opt["nodos_creados"]),
            "nodos_mediana_agotados": mediana_segura(cen["nodos_creados"]),
            "rss_max_mb": float(pd.to_numeric(o["rss_pico_kb"], errors="coerce").max()) / 1024.0,
            "cap_max": int(pd.to_numeric(o["max_nodos_usado"], errors="coerce").max()),
        })
    out = pd.DataFrame(filas).sort_values(["suite", "variant"])
    base.tabla_a_csv(out, "resumen_estres_por_suite.csv")
    return out


def estado_pareado_por_suite(res: pd.DataFrame) -> pd.DataFrame:
    filas = []
    for suite, g in res.groupby("suite"):
        t = g[g["variant"] == "tiempo"].set_index("scenario_id")
        e = g[g["variant"] == "equidad-acomulativa"].set_index("scenario_id")
        ids = t.index.intersection(e.index)
        ot = t.loc[ids, "optima"].astype(float)
        oe = e.loc[ids, "optima"].astype(float)
        filas.append({
            "suite": suite,
            "n_escenarios": len(ids),
            "ambas_optimas": int(((ot == 1) & (oe == 1)).sum()),
            "solo_tiempo": int(((ot == 1) & (oe == 0)).sum()),
            "solo_equidad": int(((ot == 0) & (oe == 1)).sum()),
            "ninguna": int(((ot == 0) & (oe == 0)).sum()),
            "tasa_optima_tiempo": float(ot.mean()) if len(ids) else float("nan"),
            "tasa_optima_equidad": float(oe.mean()) if len(ids) else float("nan"),
        })
    filas.append({
        "suite": "TOTAL",
        "n_escenarios": int(sum(f["n_escenarios"] for f in filas)),
        "ambas_optimas": int(sum(f["ambas_optimas"] for f in filas)),
        "solo_tiempo": int(sum(f["solo_tiempo"] for f in filas)),
        "solo_equidad": int(sum(f["solo_equidad"] for f in filas)),
        "ninguna": int(sum(f["ninguna"] for f in filas)),
    })
    tot = filas[-1]
    tot["tasa_optima_tiempo"] = (tot["ambas_optimas"] + tot["solo_tiempo"]) / tot["n_escenarios"]
    tot["tasa_optima_equidad"] = (tot["ambas_optimas"] + tot["solo_equidad"]) / tot["n_escenarios"]
    out = pd.DataFrame(filas)
    base.tabla_a_csv(out, "estado_pareado_estres.csv")
    return out


# ---------------------------------------------------------------------------
# Frontera conjunta y ejes
# ---------------------------------------------------------------------------

def tabla_frontera(res: pd.DataFrame) -> pd.DataFrame:
    g = res[res["suite"] == "rejilla_frontera"].copy()
    filas = []
    for (R, M, vari), d in g.groupby(["n_refs", "n_matches", "variant"]):
        filas.append({
            "n_refs": int(R), "n_matches": int(M), "variant": vari,
            "n_semillas": int(len(d)),
            "n_optimas": int((d["optima"] == 1).sum()),
            "tasa_optima": float((d["optima"] == 1).mean()),
            "ms_mediana": mediana_segura(d["ms_busqueda_mediana"]),
            "nodos_mediana": mediana_segura(d["nodos_creados"]),
            "rss_max_mb": float(d["rss_mb"].max()),
            "cap_max": int(d["max_nodos_usado"].max()),
        })
    out = pd.DataFrame(filas)
    base.tabla_a_csv(out, "frontera_celdas.csv")
    return out


def figura_frontera(res: pd.DataFrame) -> None:
    g = res[res["suite"] == "rejilla_frontera"]
    Rs = sorted(g["n_refs"].unique())
    Ms = sorted(g["n_matches"].unique())
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.4))
    for ax, vari in zip(axes, VARIANTES):
        sub = g[g["variant"] == vari]
        matriz = np.zeros((len(Rs), len(Ms)))
        textos = [["" for _ in Ms] for _ in Rs]
        for i, R in enumerate(Rs):
            for j, M in enumerate(Ms):
                d = sub[(sub["n_refs"] == R) & (sub["n_matches"] == M)]
                n = len(d)
                k = int((d["optima"] == 1).sum())
                matriz[i, j] = k / n if n else np.nan
                textos[i][j] = f"{k}/{n}\n{mediana_segura(d['ms_busqueda_mediana'])/1000:.2f} s"
        im = ax.imshow(matriz, vmin=0, vmax=1, cmap="RdYlGn", aspect="auto")
        ax.set_xticks(range(len(Ms)), Ms)
        ax.set_yticks(range(len(Rs)), Rs)
        ax.set_xlabel("Nº de partidos")
        ax.set_ylabel("Nº de árbitros")
        ax.set_title(f"{ETIQUETA[vari]}: proporción de óptimos y tiempo mediano")
        ax.grid(False)
        for i in range(len(Rs)):
            for j in range(len(Ms)):
                ax.text(j, i, textos[i][j], ha="center", va="center", fontsize=8.5,
                        color="black" if 0.25 < matriz[i, j] < 0.85 else "white")
    fig.colorbar(im, ax=axes, fraction=0.025, pad=0.02, label="Proporción de semillas con óptimo")
    fig.suptitle("Frontera conjunta con presupuesto alto (2 semillas por celda; tiempo mediano de la celda)",
                 y=1.02, fontsize=11.5)
    fig.savefig(base.FIGURAS / "fig_frontera_exito.png", bbox_inches="tight")
    fig.savefig(base.FIGURAS / "fig_frontera_exito.svg", bbox_inches="tight")
    plt.close(fig)


def _fig_eje(res: pd.DataFrame, suite: str, families: list[str], xcol: str,
             titulos: list[str], xlabel: str, nombre: str) -> None:
    fig, axes = plt.subplots(1, len(families), figsize=(5.4 * len(families), 4.3),
                             squeeze=False, sharey=False)
    for ax, fam, titulo in zip(axes[0], families, titulos):
        sub = res[(res["suite"] == suite) & (res["family"] == fam)]
        for vari in VARIANTES:
            d = sub[sub["variant"] == vari]
            if d.empty:
                continue
            x = d[xcol].astype(float)
            y = d["ms_busqueda_mediana"].astype(float) / 1000.0
            opt = d["optima"] == 1
            rng = np.random.default_rng(11)
            jit = rng.uniform(-0.018, 0.018, size=len(d)) * max(1.0, x.max())
            ax.scatter(x[opt] + jit[opt.to_numpy()], y[opt], s=32, color=COLOR[vari],
                       alpha=0.75, edgecolor="none", label=f"{ETIQUETA[vari]} óptimo")
            ax.scatter(x[~opt] + jit[(~opt).to_numpy()], y[~opt], s=44, marker="X",
                       color=COLOR[vari], alpha=0.9, label=f"{ETIQUETA[vari]} agotado")
            med = d[opt].groupby(xcol)["ms_busqueda_mediana"].median() / 1000.0
            if not med.empty:
                ax.plot(med.index.astype(float), med.values, color=COLOR[vari],
                        linewidth=1.2, linestyle="-" if vari == "tiempo" else "--")
        ax.set_yscale("log")
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Tiempo de búsqueda (s, escala log)")
        ax.set_title(titulo)
        ax.grid(axis="x", visible=False)
    axes[0][0].legend(fontsize=7.2, loc="upper left")
    fig.suptitle("Frontera por ejes: puntos = óptimos; X = presupuesto agotado; línea = mediana de óptimos",
                 y=1.02, fontsize=11.5)
    fig.tight_layout()
    base.guardar_fig(fig, nombre)


def figura_ejes(res: pd.DataFrame) -> None:
    _fig_eje(res, "eje_arbitros", ["eje_arbitros_M2", "eje_arbitros_M3"],
             "n_refs", ["M = 2 partidos", "M = 3 partidos"], "Nº de árbitros", "fig_eje_arbitros")
    _fig_eje(res, "eje_partidos", ["eje_partidos_R4", "eje_partidos_R5", "eje_partidos_R6"],
             "n_matches", ["R = 4 árbitros", "R = 5 árbitros", "R = 6 árbitros"],
             "Nº de partidos", "fig_eje_partidos")


def tabla_ejes(res: pd.DataFrame) -> pd.DataFrame:
    filas = []
    g = res[res["suite"].isin(["eje_arbitros", "eje_partidos", "rejilla_frontera"])]
    for (suite, fam, R, M, vari), d in g.groupby(["suite", "family", "n_refs", "n_matches", "variant"]):
        filas.append({
            "suite": suite, "family": fam, "n_refs": int(R), "n_matches": int(M),
            "variant": vari, "n_semillas": int(len(d)),
            "n_optimas": int((d["optima"] == 1).sum()),
            "ms_mediana": mediana_segura(d["ms_busqueda_mediana"]),
            "nodos_mediana": mediana_segura(d["nodos_creados"]),
            "rss_max_mb": float(d["rss_mb"].max()),
            "cap_max": int(d["max_nodos_usado"].max()),
        })
    out = pd.DataFrame(filas)
    base.tabla_a_csv(out, "ejes_resumen.csv")
    return out


def figura_nodos_tiempo(res: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.4))
    for ax, (xcol, ycol, yscale, ylab) in zip(axes, [
        ("nodos_creados", "ms_busqueda_mediana", "log", "Tiempo de búsqueda (s, log)"),
        ("nodos_creados", "rss_mb", "log", "Pico de RSS (MiB, log)"),
    ]):
        for vari in VARIANTES:
            d = res[res["variant"] == vari]
            x = d[xcol].astype(float) / 1e6
            y = d[ycol].astype(float) / (1000.0 if ycol == "ms_busqueda_mediana" else 1.0)
            opt = d["optima"] == 1
            ax.scatter(x[opt], y[opt], s=16, alpha=0.45, color=COLOR[vari],
                       edgecolor="none", label=f"{ETIQUETA[vari]} óptimo")
            ax.scatter(x[~opt], y[~opt], s=22, alpha=0.65, marker="X",
                       color=COLOR[vari], label=f"{ETIQUETA[vari]} agotado")
        ax.set_xlabel("Nodos creados (millones)")
        ax.set_ylabel(ylab)
        ax.set_yscale(yscale)
        ax.grid(visible=True)
    axes[0].set_title("Tiempo frente a nodos creados")
    axes[1].set_title("Memoria física pico frente a nodos creados")
    axes[0].legend(fontsize=7.2, loc="upper left")
    axes[1].text(0.02, 0.96, "Pico observado: 1,84 GB (1836 MiB); presupuesto de trabajo ~2 GiB",
                 transform=axes[1].transAxes, fontsize=8, va="top", color="#333333")
    fig.suptitle("Toda la batería de estrés: coste temporal y memoria de la búsqueda", y=1.02,
                 fontsize=11.5)
    fig.tight_layout()
    base.guardar_fig(fig, "fig_nodos_tiempo_estres")


def figura_nodos_ejes(res: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.3))
    for ax, (suite, families, xcol, titulos, xlabel) in zip(axes, [
        ("eje_arbitros", ["eje_arbitros_M2", "eje_arbitros_M3"], "n_refs",
         ["M = 2", "M = 3"], "Nº de árbitros"),
        ("eje_partidos", ["eje_partidos_R4", "eje_partidos_R5", "eje_partidos_R6"], "n_matches",
         ["R = 4", "R = 5", "R = 6"], "Nº de partidos"),
    ]):
        for fam, titulo in zip(families, titulos):
            for vari in VARIANTES:
                d = res[(res["suite"] == suite) & (res["family"] == fam) & (res["variant"] == vari)]
                if d.empty:
                    continue
                x = d[xcol].astype(float)
                y = d["nodos_creados"].astype(float) / 1e6
                opt = d["optima"] == 1
                ax.scatter(x[opt], y[opt], s=20, alpha=0.55, color=COLOR[vari],
                           marker="o" if titulo.startswith(("M = 2", "R = 4")) else
                           ("s" if titulo.startswith(("M = 3", "R = 5")) else "^"),
                           edgecolor="none")
                ax.scatter(x[~opt], y[~opt], s=24, alpha=0.65, color=COLOR[vari],
                           marker="X")
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Nodos creados (millones)")
        ax.set_title("Eje de árbitros" if suite == "eje_arbitros" else "Eje de partidos")
        ax.grid(visible=True)
    axes[0].legend(handles=[
        plt.Line2D([], [], color=COLOR[v], marker="o", linestyle="", label=ETIQUETA[v])
        for v in VARIANTES
    ], fontsize=8, loc="upper left")
    fig.suptitle("Nodos creados al crecer cada eje; X = presupuesto agotado", y=1.02, fontsize=11.5)
    fig.tight_layout()
    base.guardar_fig(fig, "fig_nodos_ejes_estres")


# ---------------------------------------------------------------------------
# Factorial de estrés
# ---------------------------------------------------------------------------

def analizar_factorial_estres(res: pd.DataFrame) -> dict:
    fe = res[res["suite"] == "factorial_estres"].copy()
    # Censura por nivel de factor y variante.
    filas = []
    for factor in ["pressure", "geography", "pay", "constraints"]:
        for nivel in sorted(fe[factor].astype(str).unique()):
            d = fe[fe[factor].astype(str) == nivel]
            for vari in VARIANTES:
                dv = d[d["variant"] == vari]
                k = int((dv["optima"] == 1).sum())
                n = int(len(dv))
                tasa, inf, sup = wilson(k, n)
                filas.append({
                    "factor": factor, "nivel": nivel, "variant": vari,
                    "n_escenarios": n, "n_optimos": k,
                    "tasa_optimo": tasa, "tasa_ic_inf": inf, "tasa_ic_sup": sup,
                    "ms_mediana": mediana_segura(dv["ms_busqueda_mediana"]),
                    "nodos_mediana": mediana_segura(dv["nodos_creados"]),
                    "rss_max_mb": float(dv["rss_mb"].max()),
                })
    por_factor = pd.DataFrame(filas)
    base.tabla_a_csv(por_factor, "factorial_estres_censura_por_factor.csv")

    # Censura por celda completa (tamaño x geografía x pago x restricción).
    celdas = []
    for (pres, geo, pay, con, vari), d in fe.groupby(
            ["pressure", "geography", "pay", "constraints", "variant"]):
        k = int((d["optima"] == 1).sum())
        n = int(len(d))
        tasa, inf, sup = wilson(k, n)
        celdas.append({
            "pressure": pres, "geography": geo, "pay": pay, "constraints": con,
            "variant": vari, "n_semillas": n, "n_optimos": k, "tasa_optimo": tasa,
            "tasa_ic_inf": inf, "tasa_ic_sup": sup,
            "ms_mediana": mediana_segura(d["ms_busqueda_mediana"]),
            "nodos_mediana": mediana_segura(d["nodos_creados"]),
        })
    celdas = pd.DataFrame(celdas)
    base.tabla_a_csv(celdas, "factorial_estres_censura_celdas.csv")

    # Los 12 fallos de Equidad se concentran en una única combinación
    # estructural (geografía invertida y sin restricciones). Un logit de
    # efectos principales produce separación perfecta y coeficientes no
    # identificados; en su lugar se presenta la tabla de contingencia exacta
    # y un contraste de Fisher, que sí es válido con estos datos.
    modelo = pd.DataFrame()
    modelo_info = {}
    d_eq = fe[fe["variant"] == "equidad-acomulativa"].copy()
    if len(d_eq):
        critico = (d_eq["geography"] == "inverted") & (d_eq["constraints"] == "none")
        filas_c = []
        for etiqueta, mask in [
            ("invertida_y_sin_restricciones", critico),
            ("resto_de_combinaciones", ~critico),
        ]:
            d = d_eq[mask]
            k = int((d["optima"] == 1).sum())
            n = int(len(d))
            tasa, lo, hi = wilson(k, n)
            filas_c.append({
                "grupo": etiqueta, "n_escenarios": n, "n_optimos": k,
                "n_agotados": n - k, "tasa_optimo": tasa,
                "tasa_ic_inf": lo, "tasa_ic_sup": hi,
            })
        contingencia = pd.DataFrame(filas_c)
        k_c = int(contingencia.loc[0, "n_optimos"])
        f_c = int(contingencia.loc[0, "n_agotados"])
        k_r = int(contingencia.loc[1, "n_optimos"])
        f_r = int(contingencia.loc[1, "n_agotados"])
        try:
            odds, p_fisher = stats.fisher_exact([[k_c, f_c], [k_r, f_r]], alternative="two-sided")
        except Exception:
            odds, p_fisher = float("nan"), float("nan")
        # Guardar también el contraste en columnas repetidas para el informe.
        contingencia["odds_ratio_exito_critico_vs_resto"] = odds
        contingencia["p_fisher_bilateral"] = p_fisher
        base.tabla_a_csv(contingencia, "factorial_estres_contingencia.csv")
        modelo_info = {
            "n_observaciones_equidad": int(len(d_eq)),
            "fallos_fuera_de_critico": int(f_r),
            "fallos_en_critico": int(f_c),
            "odds_ratio_exito_critico_vs_resto": odds,
            "p_fisher_bilateral": p_fisher,
            "nota": "El logit de efectos principales no es identificable por separación perfecta; se sustituye por tabla exacta y Fisher.",
        }
    else:
        contingencia = pd.DataFrame()

    # Pares con ambas variantes óptimas: calidad y tiempo.
    paired = base.pivotar_pareado(
        res, res["suite"] == "factorial_estres",
        base.METRICAS_PAREADAS,
    )
    base.tabla_a_csv(paired, "factorial_estres_pareado_escenarios.csv")
    metricas_calidad = [
        "varianza_hora", "sd_hora", "varianza_retribucion", "gini_retribucion",
        "cv_hora", "p90_p10_hora", "media_hora_individual", "euros_hora_global",
        "cobertura", "retribucion_cubierta_eur", "retribucion_perdida_eur",
        "coste_operativo_eur", "minutos_viaje", "minutos_espera", "minutos_totales",
        "participacion", "varianza_retribucion_todos", "penalizacion_equidad_eur",
        "nodos_creados", "estados_distintos", "ms_busqueda_mediana",
        "memoria_total_mb", "rss_mb",
    ]
    tabla_par = base.tabla_pareada(paired, metricas_calidad, n_boot=700) if not paired.empty else pd.DataFrame()
    base.tabla_a_csv(tabla_par, "factorial_estres_pareado_global.csv")
    tabla_factor = pd.DataFrame()
    if not paired.empty:
        # En el factorial de estrés los niveles de factor con pocos pares se
        # resumen igualmente, pero los IC bootstrap serán anchos.
        tabla_factor = base.tabla_por_factor(
            paired, ["pressure", "geography", "pay", "constraints"],
            ["varianza_hora", "gini_retribucion", "euros_hora_global"],
        )
        base.tabla_a_csv(tabla_factor, "factorial_estres_por_factor.csv")

    return {
        "fe": fe, "por_factor": por_factor, "celdas": celdas,
        "modelo": modelo, "modelo_info": modelo_info,
        "contingencia": contingencia,
        "paired": paired, "tabla_par": tabla_par, "tabla_factor": tabla_factor,
    }


def figura_factorial_factores(fe: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.2))
    # Para cada factor, dos barras por nivel: tamaños R10M3 y R8M4.
    for ax, (factor, titulo) in zip(axes, [
        ("geography", "Geografía"),
        ("pay", "Estructura retributiva"),
        ("constraints", "Restricciones de candidatos"),
    ]):
        niveles = sorted(fe[factor].astype(str).unique())
        tamanos = sorted(fe["pressure"].astype(str).unique())
        x = np.arange(len(niveles))
        ancho = 0.36
        for j, tam in enumerate(tamanos):
            vals, los, his = [], [], []
            for nivel in niveles:
                d = fe[(fe["pressure"].astype(str) == tam) &
                       (fe[factor].astype(str) == nivel) &
                       (fe["variant"] == "equidad-acomulativa")]
                k = int((d["optima"] == 1).sum())
                n = int(len(d))
                p, lo, hi = wilson(k, n)
                vals.append(100 * p)
                los.append(100 * (p - lo))
                his.append(100 * (hi - p))
            ax.bar(x + (j - 0.5) * ancho, vals, width=ancho * 0.88,
                   yerr=[np.maximum(0, los), np.maximum(0, his)],
                   capsize=2.5, color=["#CC79A7", "#0072B2"][j], alpha=0.8,
                   label=f"Equidad · {tam}")
        ax.axhline(100, color="#009E73", linestyle="--", linewidth=1,
                   label="Tiempo (óptimo en todos)")
        ax.set_xticks(x, niveles, rotation=20, ha="right")
        ax.set_ylim(0, 108)
        ax.set_ylabel("% de semillas con óptimo demostrado")
        ax.set_title(titulo)
        ax.grid(axis="x", visible=False)
        if factor == "geography":
            ax.legend(fontsize=7.5, loc="lower left")
    fig.suptitle("Factorial de estrés: qué factores hacen agotar antes a Equidad acumulativa",
                 y=1.03, fontsize=11.5)
    fig.tight_layout()
    base.guardar_fig(fig, "fig_factorial_estres_factores")


def figura_factorial_pareado(paired: pd.DataFrame) -> None:
    if paired.empty:
        return
    fig, axes = plt.subplots(1, 3, figsize=(13.2, 4.1))
    # 1. Tiempo pareado log-log.
    ax = axes[0]
    x = paired["ms_busqueda_mediana__ti"].astype(float) / 1000.0
    y = paired["ms_busqueda_mediana__eq"].astype(float) / 1000.0
    valido = np.isfinite(x) & np.isfinite(y) & (x > 0) & (y > 0)
    ax.scatter(x[valido], y[valido], s=28, alpha=0.75, color="#444444", edgecolor="none")
    if valido.any():
        lim = [min(x[valido].min(), y[valido].min()) * 0.7,
               max(x[valido].max(), y[valido].max()) * 1.3]
        ax.plot(lim, lim, color="#777777", linestyle="--", linewidth=1)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlim(lim)
        ax.set_ylim(lim)
    ax.set_xlabel("Tiempo · Tiempo (s, log)")
    ax.set_ylabel("Tiempo · Equidad (s, log)")
    ax.set_title(f"Tiempo pareado (n={len(paired)})")
    # 2 y 3. Cajas pareadas de calidad.
    for ax, (m, titulo) in zip(axes[1:], [
        ("varianza_hora", "Varianza de €/h entre árbitros"),
        ("gini_retribucion", "Gini de retribución entre árbitros"),
    ]):
        datos = [paired[f"{m}__ti"].astype(float).dropna().to_numpy(),
                 paired[f"{m}__eq"].astype(float).dropna().to_numpy()]
        bp = ax.boxplot(datos, patch_artist=True, widths=0.45, showfliers=True,
                        medianprops={"color": "black", "linewidth": 1.3})
        for patch, vari in zip(bp["boxes"], VARIANTES):
            patch.set_facecolor(COLOR[vari])
            patch.set_alpha(0.55)
        ax.set_xticks([1, 2], ["Tiempo", "Equidad"])
        ax.set_title(titulo)
        ax.grid(axis="x", visible=False)
    fig.suptitle("Pares con ambas variantes óptimas en el factorial de estrés", y=1.03,
                 fontsize=11.5)
    fig.tight_layout()
    base.guardar_fig(fig, "fig_factorial_estres_pareado")


# ---------------------------------------------------------------------------
# Distancia en la frontera
# ---------------------------------------------------------------------------

def analizar_distancia_frontera(res: pd.DataFrame) -> dict:
    d = res[res["suite"] == "distancia_frontera"].copy()
    d["far_fraction"] = d["far_count"] / d["n_refs"]
    metricas = ["varianza_hora", "gini_retribucion", "euros_hora_global",
                "cobertura", "retribucion_cubierta_eur", "minutos_viaje",
                "minutos_espera", "ms_busqueda_mediana", "nodos_creados"]
    ctrl = d[d["far_count"] == 0][
        ["pressure", "replica_idx", "variant", "optima"] + metricas
    ].rename(columns={m: f"{m}__control" for m in metricas})
    ctrl = ctrl.rename(columns={"optima": "optima_control"})
    trat = d[d["far_count"] > 0].merge(
        ctrl, on=["pressure", "replica_idx", "variant"], how="left", validate="many_to_one"
    )
    for m in metricas:
        trat[f"delta_{m}"] = trat[m] - trat[f"{m}__control"]
        with np.errstate(divide="ignore", invalid="ignore"):
            trat[f"pct_{m}"] = np.where(
                np.abs(trat[f"{m}__control"]) > 1e-15,
                100.0 * trat[f"delta_{m}"] / trat[f"{m}__control"], np.nan
            )
    trat["par_valido"] = (trat["optima"] == 1) & (trat["optima_control"] == 1)
    base.tabla_a_csv(trat, "distancia_frontera_por_escenario.csv")

    # Resumen de éxito/tiempo incluyendo el control (far_fraction = 0).
    resumen_filas = []
    for (pres, frac, vari), g in d.groupby(["pressure", "far_fraction", "variant"]):
        k = int((g["optima"] == 1).sum())
        n = int(len(g))
        tasa, inf, sup = wilson(k, n)
        resumen_filas.append({
            "pressure": pres, "far_fraction": float(frac), "variant": vari,
            "n_semillas": n, "n_optimas": k, "tasa_optima": tasa,
            "tasa_ic_inf": inf, "tasa_ic_sup": sup,
            "ms_mediana": mediana_segura(g["ms_busqueda_mediana"]),
            "nodos_mediana": mediana_segura(g["nodos_creados"]),
            "rss_max_mb": float(g["rss_mb"].max()),
        })
    resumen = pd.DataFrame(resumen_filas)
    base.tabla_a_csv(resumen, "distancia_frontera_resumen.csv")

    # Efecto global condicional a que tratamiento y control terminen.
    efectos = []
    for (pres, frac, vari), g in trat.groupby(["pressure", "far_fraction", "variant"]):
        validos = g[g["par_valido"]]
        efectos.append({
            "pressure": pres, "far_fraction": float(frac), "variant": vari,
            "n_semillas": int(len(g)), "n_pares_validos": int(len(validos)),
            "pct_varianza_hora": float(validos["pct_varianza_hora"].mean()) if len(validos) else np.nan,
            "pct_gini_retribucion": float(validos["pct_gini_retribucion"].mean()) if len(validos) else np.nan,
            "pct_euros_hora_global": float(validos["pct_euros_hora_global"].mean()) if len(validos) else np.nan,
            "pct_minutos_viaje": float(validos["pct_minutos_viaje"].mean()) if len(validos) else np.nan,
            "pct_minutos_espera": float(validos["pct_minutos_espera"].mean()) if len(validos) else np.nan,
        })
    efectos = pd.DataFrame(efectos)
    base.tabla_a_csv(efectos, "distancia_frontera_efectos.csv")
    return {"dfr": d, "trat": trat, "resumen": resumen, "efectos": efectos}


def figura_distancia_frontera(dfr: dict) -> None:
    d = dfr["dfr"]
    presiones = sorted(d["pressure"].astype(str).unique())
    fig, axes = plt.subplots(2, len(presiones), figsize=(5.8 * len(presiones), 7.2),
                             squeeze=False, sharex=True)
    for col, pres in enumerate(presiones):
        sub = d[d["pressure"].astype(str) == pres]
        for row, (var_y, ylabel, titulo, esc) in enumerate([
            ("tasa_opt", "Proporción de semillas con óptimo", "Probabilidad de demostrar optimalidad", "linear"),
            ("ms_busqueda_mediana", "Tiempo de búsqueda (s, log)", "Tiempo mediano por semilla", "log"),
        ]):
            ax = axes[row][col]
            for vari in VARIANTES:
                dv = sub[sub["variant"] == vari]
                if esc == "linear":
                    yv = dv.groupby("far_fraction")["optima"].mean()
                else:
                    yv = dv.groupby("far_fraction")["ms_busqueda_mediana"].median() / 1000.0
                x = yv.index.astype(float)
                ax.plot(x, yv.values, marker="o", linewidth=1.4, color=COLOR[vari],
                        linestyle="-" if vari == "tiempo" else "--", label=ETIQUETA[vari])
            ax.set_title(f"{pres} · {titulo}", fontsize=9.8)
            ax.set_ylabel(ylabel)
            ax.set_xlabel("Proporción de árbitros lejanos")
            ax.set_xticks(sorted(sub["far_fraction"].unique()),
                          [f"{v*100:.1f}%" for v in sorted(sub["far_fraction"].unique())])
            if esc == "log":
                ax.set_yscale("log")
            else:
                ax.set_ylim(-0.03, 1.05)
                ax.axhline(1, color="#888888", linewidth=0.7, linestyle=":")
            ax.grid(visible=True)
            if row == 0 and col == 0:
                ax.legend(fontsize=7.5, loc="lower left")
    fig.suptitle("Lejanía en la frontera: éxito y tiempo con 60 minutos de distancia y todos los controles cercanos",
                 y=1.01, fontsize=11.5)
    fig.tight_layout()
    base.guardar_fig(fig, "fig_distancia_frontera")


# ---------------------------------------------------------------------------
# Informe HTML
# ---------------------------------------------------------------------------

def construir_informe(ctx: dict) -> str:
    cal = ctx["cal"]
    res_suite = ctx["resumen_suites"]
    estado = ctx["estado"]
    total = estado[estado["suite"] == "TOTAL"].iloc[0]
    max_rss = float(pd.to_numeric(ctx["orig"]["rss_pico_kb"], errors="coerce").max()) / 1024.0
    n_esc = len(ctx["manif"])
    n_ejec = len(ctx["orig"])

    # Hallazgos dinámicos.
    hallazgos = []
    hallazgos.append(
        f"<li><b>Volumen:</b> {n_esc} escenarios y {n_ejec} ejecuciones con presupuesto alto; "
        f"{int((ctx['orig']['optima'] == 1).sum())} ejecuciones óptimas y "
        f"{int((ctx['orig']['optima'] == 0).sum())} agotadas. "
        f"Pico de RSS: {max_rss:.0f} MiB.</li>"
    )
    hallazgos.append(
        f"<li><b>Optimalidad por variante:</b> Tiempo demuestra optimalidad en "
        f"{100*total['tasa_optima_tiempo']:.1f} % de los {int(total['n_escenarios'])} escenarios; "
        f"Equidad acumulativa en {100*total['tasa_optima_equidad']:.1f} %. "
        f"Ambas: {int(total['ambas_optimas'])}; solo Tiempo: {int(total['solo_tiempo'])}; "
        f"solo Equidad: {int(total['solo_equidad'])}; ninguna: {int(total['ninguna'])}.</li>"
    )
    fe = ctx["fe"]
    pf = fe["por_factor"]
    if len(pf):
        eq = pf[pf["variant"] == "equidad-acomulativa"]
        if len(eq):
            peor = eq.loc[eq["tasa_optimo"].idxmin()]
            mejor = eq.loc[eq["tasa_optimo"].idxmax()]
            hallazgos.append(
                f"<li><b>Factores de fracaso de Equidad:</b> la menor tasa de óptimo aparece en "
                f"{html.escape(str(peor['factor']))}={html.escape(str(peor['nivel']))} "
                f"({100*peor['tasa_optimo']:.1f} %; n={int(peor['n_escenarios'])}), y la mayor en "
                f"{html.escape(str(mejor['factor']))}={html.escape(str(mejor['nivel']))} "
                f"({100*mejor['tasa_optimo']:.1f} %).</li>"
            )
        try:
            ct = fe["contingencia"]
            pc = ct.iloc[0]
            pr = ct.iloc[1]
            hallazgos.append(
                f"<li><b>Concentración de los fallos:</b> los {int(pc['n_agotados'])} agotamientos de "
                f"Equidad en el factorial duro están en geografía invertida y sin restricciones "
                f"({int(pc['n_agotados'])}/{int(pc['n_escenarios'])}); en el resto falla "
                f"{int(pr['n_agotados'])}/{int(pr['n_escenarios'])} "
                f"(Fisher bilateral p={float(pc['p_fisher_bilateral']):.3g}).</li>"
            )
        except Exception:
            pass
    tp = fe["tabla_par"]
    if tp is not None and len(tp):
        for m in ["varianza_hora", "gini_retribucion", "euros_hora_global"]:
            fila = tp[tp["metrica"] == m]
            if len(fila):
                r = fila.iloc[0]
                cambio = float(r["cambio_relativo_mediano_pct"])
                hallazgos.append(
                    f"<li><b>Calidad en pares difíciles ({html.escape(base.ETIQUETA_METRICA[m])}):</b> "
                    f"cambio mediano {cambio:+.2f} % "
                    f"(IC 95 % {r['rel_ic_inf']:+.2f} a {r['rel_ic_sup']:+.2f}; "
                    f"n={int(r['n'])} pares con ambas óptimas).</li>"
                )
        fm = tp[tp["metrica"] == "ms_busqueda_mediana"]
        if len(fm):
            r = fm.iloc[0]
            hallazgos.append(
                f"<li><b>Tiempo en pares difíciles:</b> Equidad cambia la mediana un "
                f"{r['cambio_relativo_mediano_pct']:+.1f} % respecto a Tiempo "
                f"(IC 95 % {r['rel_ic_inf']:+.1f} a {r['rel_ic_sup']:+.1f}; n={int(r['n'])}).</li>"
            )
    dfr = ctx["dfr"]
    dr = dfr["resumen"]
    if len(dr):
        t_gr = dr[dr["variant"] == "tiempo"]
        e_gr = dr[dr["variant"] == "equidad-acomulativa"]
        hallazgos.append(
            f"<li><b>Lejanía en la frontera:</b> con 60 min de distancia, la tasa de óptimo de "
            f"Tiempo va de {100*t_gr['tasa_optima'].min():.0f} % a "
            f"{100*t_gr['tasa_optima'].max():.0f} % según la proporción de lejanos; "
            f"la de Equidad, de {100*e_gr['tasa_optima'].min():.0f} % a "
            f"{100*e_gr['tasa_optima'].max():.0f} %.</li>"
        )
    # Tablas HTML.
    suite_cols = ["suite", "variant", "n_escenarios", "n_ejecuciones",
                  "ejecuciones_optimas", "escenarios_optimos", "tasa_escenarios_optimos",
                  "ms_mediana_optimos", "ms_mediana_agotados",
                  "nodos_mediana_optimos", "nodos_mediana_agotados",
                  "rss_max_mb", "cap_max"]
    estado_cols = ["suite", "n_escenarios", "ambas_optimas", "solo_tiempo",
                   "solo_equidad", "ninguna", "tasa_optima_tiempo", "tasa_optima_equidad"]
    frontera_cols = ["n_refs", "n_matches", "variant", "n_semillas", "n_optimas",
                     "tasa_optima", "ms_mediana", "nodos_mediana", "rss_max_mb", "cap_max"]
    factor_cols = ["factor", "nivel", "variant", "n_escenarios", "n_optimos",
                   "tasa_optimo", "tasa_ic_inf", "tasa_ic_sup", "ms_mediana",
                   "nodos_mediana"]
    contingencia_cols = ["grupo", "n_escenarios", "n_optimos", "n_agotados",
                         "tasa_optimo", "tasa_ic_inf", "tasa_ic_sup"]
    par_cols = ["metrica", "descripcion", "n", "mediana_tiempo", "mediana_equidad",
                "diff_mediana", "diff_mediana_ic_inf", "diff_mediana_ic_sup",
                "cambio_relativo_mediano_pct", "rel_ic_inf", "rel_ic_sup",
                "menor_equidad", "igual", "mayor_equidad", "p_wilcoxon", "p_holm"]
    dfr_cols = ["pressure", "far_fraction", "variant", "n_semillas", "n_optimas",
                "tasa_optima", "tasa_ic_inf", "tasa_ic_sup", "ms_mediana",
                "nodos_mediana", "rss_max_mb"]
    efectos_cols = ["pressure", "far_fraction", "variant", "n_semillas",
                    "n_pares_validos", "pct_varianza_hora", "pct_gini_retribucion",
                    "pct_euros_hora_global", "pct_minutos_viaje", "pct_minutos_espera"]
    celdas_cols = ["pressure", "geography", "pay", "constraints", "variant",
                   "n_semillas", "n_optimos", "tasa_optimo", "ms_mediana", "nodos_mediana"]

    figs = [
        base.imagen_html("fig_frontera_exito",
                         "Figura 1. Frontera conjunta árbitros × partidos. Cada celda resume dos semillas: "
                         "fracción de semillas con optimalidad demostrada y tiempo mediano de la celda."),
        base.imagen_html("fig_eje_arbitros",
                         "Figura 2. Eje de árbitros con 2 y 3 partidos fijos. Puntos: ejecuciones óptimas; "
                         "X: presupuesto agotado; líneas: mediana de óptimos."),
        base.imagen_html("fig_eje_partidos",
                         "Figura 3. Eje de partidos con 4, 5 y 6 árbitros fijos."),
        base.imagen_html("fig_nodos_ejes_estres",
                         "Figura 4. Nodos creados al crecer cada eje; las X marcan los agotamientos."),
        base.imagen_html("fig_nodos_tiempo_estres",
                         "Figura 5. Relación entre nodos creados, tiempo de búsqueda y pico de RSS en toda "
                         "la batería de estrés."),
        base.imagen_html("fig_factorial_estres_factores",
                         "Figura 6. Factorial de estrés: porcentaje de semillas con óptimo para Equidad "
                         "según geografía, retribución y restricciones, en los dos tamaños duros. IC 95 % Wilson."),
        base.imagen_html("fig_factorial_estres_pareado",
                         "Figura 7. Pares donde ambas variantes demuestran optimalidad en el factorial de estrés: "
                         "tiempo pareado y dispersión de retribución/€/h."),
        base.imagen_html("fig_distancia_frontera",
                         "Figura 8. Lejanía en la frontera: probabilidad de optimalidad y tiempo mediano al "
                         "aumentar la proporción de árbitros lejanos a 60 min, con control cercano."),
    ]

    fisher_p = fe["modelo_info"].get("p_fisher_bilateral", float("nan"))
    fisher_txt = f"{fisher_p:.3g}" if isinstance(fisher_p, (int, float)) and np.isfinite(fisher_p) else "no disponible"
    html_out = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Batería de estrés: frontera de optimalidad y equidad</title>
<style>
:root {{ --tinta:#1e242b; --suave:#5b6570; --azul:#0072B2; --fondo:#f6f8fa; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; color:var(--tinta); background:#fff; font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }}
main {{ max-width:1180px; margin:0 auto; padding:36px 28px 80px; }}
header.portada {{ border-bottom:4px solid var(--azul); padding-bottom:22px; margin-bottom:26px; }}
h1 {{ font-size:2rem; line-height:1.2; margin:0 0 8px; }}
h2 {{ margin-top:2.3rem; border-bottom:2px solid #e3e7eb; padding-bottom:5px; font-size:1.42rem; }}
h3 {{ margin-top:1.5rem; font-size:1.12rem; }}
p, li {{ max-width:95ch; }}
.sub {{ color:var(--suave); font-size:1.05rem; }}
.meta {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:14px; }}
.chip {{ background:var(--fondo); border:1px solid #dde3e8; border-radius:999px; padding:4px 11px; font-size:.88rem; }}
.callout {{ background:var(--fondo); border-left:4px solid var(--azul); padding:12px 16px; margin:16px 0; border-radius:3px; }}
figure {{ margin:24px 0 30px; }}
figure img {{ width:100%; height:auto; border:1px solid #e1e5e9; border-radius:4px; background:white; }}
figcaption {{ color:var(--suave); font-size:.9rem; margin-top:7px; }}
.tabla-wrap {{ overflow-x:auto; margin:12px 0 22px; border:1px solid #e1e5e9; border-radius:4px; }}
table.dataframe {{ border-collapse:collapse; width:100%; font-size:.82rem; }}
table.dataframe th {{ background:#eef2f5; text-align:left; padding:7px 9px; white-space:nowrap; }}
table.dataframe td {{ padding:6px 9px; border-top:1px solid #e8ecef; white-space:nowrap; font-variant-numeric:tabular-nums; }}
table.dataframe tr:nth-child(even) td {{ background:#fbfcfd; }}
code {{ background:#eef2f5; padding:1px 5px; border-radius:3px; font-size:.88em; }}
.toc {{ background:var(--fondo); padding:14px 20px; border-radius:4px; }}
.toc a {{ color:var(--tinta); }}
footer {{ margin-top:50px; color:var(--suave); font-size:.88rem; border-top:1px solid #e1e5e9; padding-top:14px; }}
</style>
</head>
<body>
<main>
<header class="portada">
<h1>Batería de estrés: frontera de optimalidad y equidad</h1>
<p class="sub">Segunda batería independiente, con problemas más grandes, hasta 9 millones de nodos y foco en la censura, el coste temporal cerca del límite y los factores que degradan la escalabilidad de Equidad acumulativa.</p>
<div class="meta">
<span class="chip">{n_esc} escenarios</span>
<span class="chip">{n_ejec} ejecuciones</span>
<span class="chip">Presupuesto alto hasta 9.000.000 nodos</span>
<span class="chip">RSS máximo {max_rss:.0f} MiB</span>
</div>
</header>

<nav class="toc">
<a href="#resumen">1. Resumen ejecutivo</a><br>
<a href="#diseno">2. Diseño y calibración</a><br>
<a href="#frontera">3. Frontera conjunta y ejes</a><br>
<a href="#factorial">4. Factorial de estrés</a><br>
<a href="#distancia">5. Lejanía en la frontera</a><br>
<a href="#limitaciones">6. Limitaciones y reproducibilidad</a>
</nav>

<section id="resumen">
<h2>1. Resumen ejecutivo</h2>
<p>La batería se ejecutó con el mismo ejecutor C++ y las mismas fases 1–5 reales que la batería principal, pero con un presupuesto de nodos mucho mayor y escenarios deliberadamente duros. Se guarda en una carpeta independiente (<code>results/experimentos_estres/</code>) y no se mezcla con los 576+ escenarios del análisis anterior.</p>
<ul>{''.join(hallazgos)}</ul>
<div class="callout"><b>Lectura.</b> En esta batería el indicador principal es la <b>tasa de optimalidad demostrada</b> bajo un presupuesto fijo. Un escenario agotado no es una solución peor: es una ejecución en la que el buscador no llegó a demostrar optimalidad. Por eso los tiempos de los agotados se informan como tiempo hasta el límite y no se comparan como tiempos de resolución.</div>
</section>

<section id="diseno">
<h2>2. Diseño y calibración</h2>
<p>Se incluyen cinco familias: rejilla conjunta de frontera (6–16 árbitros × 3–8 partidos, 2 semillas), ejes de árbitros (hasta 48 árbitros con 2 y 3 partidos), ejes de partidos (hasta 32 partidos con 4–6 árbitros), factorial de estrés de equidad (dos tamaños duros × geografía × pago × restricciones × 4 semillas) y lejanía en la frontera (los dos tamaños duros con control cercano y tratamientos a 60 min). Las familias de frontera llevan una repetición cronometrada; el factorial de estrés y la distancia llevan dos, porque ahí interesa además la variabilidad temporal y la comparación fina de calidad.</p>
<p>El piloto automático fijó el factor de memoria y comprobó el RSS real. El presupuesto alto final es de hasta <b>9.000.000 nodos</b>; el límite por ejecución se reduce con el número de árbitros según la estimación de bytes por nodo. Todos los trabajos se ejecutaron secuencialmente, sin otros procesos pesados ni suspensión.</p>
<p>Tabla 1. Resumen por suite y variante. <code>ms_mediana_optimos</code> y <code>nodos_mediana_optimos</code> son medianas entre escenarios óptimos; las columnas de agotados, entre escenarios censurados. <code>rss_max_mb</code> es el pico observado en la suite.</p>
<div class="tabla-wrap">{base.tabla_html(res_suite, suite_cols)}</div>
<p>Tabla 2. Estado pareado por escenario: qué variante demuestra optimalidad. Solo Tiempo y solo Equidad cuentan escenarios donde la otra no termina.</p>
<div class="tabla-wrap">{base.tabla_html(estado, estado_cols)}</div>
</section>

<section id="frontera">
<h2>3. Frontera conjunta y ejes</h2>
<p>La rejilla conjunta muestra dónde se rompe la demostración de optimalidad al crecer a la vez árbitros y partidos. Cada celda tiene dos semillas; el color y el texto indican cuántas terminan y el tiempo mediano de la celda.</p>
{figs[0]}
<div class="tabla-wrap">{base.tabla_html(ctx["frontera"], frontera_cols)}</div>
<p>En los ejes se mantiene fijo uno de los dos tamaños para ver qué dimensión dispara antes el número de nodos. Los puntos son ejecuciones óptimas; las X son agotamientos; las líneas unen medianas de óptimos.</p>
{figs[1]}
{figs[2]}
{figs[3]}
<div class="tabla-wrap">{base.tabla_html(ctx["ejes"], ["suite", "family", "n_refs", "n_matches", "variant", "n_semillas", "n_optimas", "ms_mediana", "nodos_mediana", "rss_max_mb", "cap_max"])}</div>
{figs[4]}
</section>

<section id="factorial">
<h2>4. Factorial de estrés</h2>
<p>El factorial de estrés usa dos tamaños en los que Tiempo resuelve con holgura pero Equidad se acerca a su frontera: R=10/M=3 y R=8/M=4. Cruza geografía (dispersa, polarizada, invertida), estructura retributiva (homogénea/heterogénea) y restricciones (sin restricciones o con niveles, vetos y ventanas). El objetivo es medir qué factores hacen que Equidad agote presupuesto y comparar calidad cuando ambas demuestran optimalidad.</p>
<p>Tabla 3. Tasa de optimalidad por nivel de factor y variante, con IC 95 % de Wilson. La tabla por celda completa está en <code>factorial_estres_censura_celdas.csv</code>.</p>
<div class="tabla-wrap">{base.tabla_html(fe["por_factor"], factor_cols)}</div>
{figs[5]}
<p><b>Concentración exacta de los fallos de Equidad.</b> Un modelo logístico de efectos principales no es identificable con estos datos: los 12 agotamientos están concentrados en la combinación geografía invertida y sin restricciones, lo que produce separación perfecta y coeficientes inestables. Se sustituye por la tabla de contingencia exacta y un contraste de Fisher bilateral (p = {fisher_txt}). Fuera de esa combinación Equidad demuestra optimalidad en 80/80 casos; dentro, en 4/16, concentrados en la celda R8M4 con retribución heterogénea. El resultado debe leerse como una interacción crítica entre geografía y relajación de restricciones, no como efectos independientes de cada factor.</p>
<div class="tabla-wrap">{base.tabla_html(fe["contingencia"], contingencia_cols)}</div>
<p>Tabla 4. Pares con ambas variantes óptimas: comparación pareada de calidad, nodos y tiempo. El número de pares es menor que el total de escenarios del factorial porque los casos agotados quedan fuera de la comparación de calidad.</p>
{figs[6]}
<div class="tabla-wrap">{base.tabla_html(fe["tabla_par"], par_cols)}</div>
<p>Tabla 5. Detalle por celda experimental del factorial de estrés (semillas, óptimos, tasa, tiempo y nodos).</p>
<div class="tabla-wrap">{base.tabla_html(fe["celdas"], celdas_cols)}</div>
</section>

<section id="distancia">
<h2>5. Lejanía en la frontera</h2>
<p>Se repiten los dos tamaños duros del factorial con un control donde todos los árbitros están cerca y tratamientos donde una fracción fija está a 60 minutos del centro de sedes. Así se ve si la lejanía, además de empeorar el reparto de €/h, acerca antes la frontera de optimalidad.</p>
<p>Tabla 6. Éxito y tiempo por tamaño, proporción de lejanos y variante.</p>
{figs[7]}
<div class="tabla-wrap">{base.tabla_html(dfr["resumen"], dfr_cols)}</div>
<p>Tabla 7. Efecto global condicional: solo se calculan los cambios frente al control en semillas donde tratamiento y control terminan en óptimo para la misma variante; por eso <code>n_pares_validos</code> puede ser menor que <code>n_semillas</code>.</p>
<div class="tabla-wrap">{base.tabla_html(dfr["efectos"], efectos_cols)}</div>
</section>

<section id="limitaciones">
<h2>6. Limitaciones y reproducibilidad</h2>
<ul>
<li>Las instancias siguen siendo de una sola jornada y con distancias sintéticas métricas; el estrés está en el tamaño y la combinatoria del árbol, no en la red viaria real.</li>
<li>El presupuesto alto se mantiene deliberadamente por debajo de 2 GiB de pico para no comprometer el equipo. Por tanto, “agotado” significa agotado a 9 millones de nodos (o al límite menor que corresponde a muchos árbitros), no que el problema no tenga solución ni que sea intratable en términos absolutos.</li>
<li>La comparación de calidad del factorial de estrés está condicionada a que ambas variantes terminen; los pares seleccionados no son una muestra aleatoria de todos los escenarios duros. El resultado de censura (tasas, factores y modelo logístico) debe leerse como el resultado principal de esa sección.</li>
<li>El fenómeno de que Equidad reduzca Gini y aumente la varianza de €/h cuando reparte ganancias iguales entre tiempos muy distintos ya se documentó en la batería principal; aquí se comprueba si se mantiene cerca de la frontera.</li>
</ul>
<p>Reproducción: <code>python scripts/experimentos/estres/ejecutar_estres.py full</code> (reanudable) y <code>python scripts/experimentos/estres/analisis_estres.py</code>. Crudos en <code>results/experimentos_estres/raw/</code>, consolidados en <code>limpios/</code>, tablas en <code>tablas/</code> y figuras en <code>figuras/</code>.</p>
</section>
<footer>Informe de la batería de estrés. Los datos y límites están separados de la batería principal.</footer>
</main>
</body>
</html>
"""
    return html_out


def main() -> None:
    base.asegurar_dirs()
    print("Cargando y consolidando la batería de estrés...", flush=True)
    orig, resumen, arb, manif = base.construir_datos()
    with base.CALIBRACION.open(encoding="utf-8") as fh:
        cal = json.load(fh)

    resumen_suites = tabla_resumen_suites(orig, resumen)
    estado = estado_pareado_por_suite(resumen)
    frontera = tabla_frontera(resumen)
    ejes = tabla_ejes(resumen)
    figura_frontera(resumen)
    figura_ejes(resumen)
    figura_nodos_ejes(resumen)
    figura_nodos_tiempo(resumen)

    print("Analizando factorial de estrés...", flush=True)
    fe = analizar_factorial_estres(resumen)
    figura_factorial_factores(fe["fe"])
    figura_factorial_pareado(fe["paired"])

    print("Analizando distancia en la frontera...", flush=True)
    dfr = analizar_distancia_frontera(resumen)
    figura_distancia_frontera(dfr)

    ctx = {
        "orig": orig, "resumen": resumen, "arb": arb, "manif": manif, "cal": cal,
        "resumen_suites": resumen_suites, "estado": estado, "frontera": frontera,
        "ejes": ejes, "fe": fe, "dfr": dfr,
    }
    html_out = construir_informe(ctx)
    base.INFORME.write_text(html_out, encoding="utf-8")

    print("\n=== Resumen por suite ===", flush=True)
    print(resumen_suites.to_string(index=False), flush=True)
    print("\n=== Estado pareado ===", flush=True)
    print(estado.to_string(index=False), flush=True)
    print("\n=== Factorial estrés: censura por factor (Equidad) ===", flush=True)
    print(fe["por_factor"][fe["por_factor"]["variant"] == "equidad-acomulativa"].to_string(index=False), flush=True)
    print("\n=== Factorial estrés: pares ===", flush=True)
    print(fe["tabla_par"].to_string(index=False), flush=True)
    print(f"\nInforme HTML: {base.INFORME}", flush=True)


if __name__ == "__main__":
    main()
