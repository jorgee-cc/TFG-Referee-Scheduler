#!/usr/bin/env python3
"""Genera `informe-techo.html` con figuras y tablas de la batería de récords.

Lee los resultados dejados por `ejecutar_record.py` en
`results/experimentos_record/` y escribe:
  - tablas CSV en `tablas/`,
  - figuras PNG/SVG en `figuras/`,
  - `informe-techo.html` autocontenido.

Puede ejecutarse después de una sesión parcial: el informe indica claramente
que la búsqueda sigue abierta y muestra los récords provisionales encontrados.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DIR = ROOT / "results" / "experimentos_record"

COLOR = {"tiempo": "#0072B2", "equidad-acomulativa": "#D55E00"}
ETIQUETA = {"tiempo": "Tiempo", "equidad-acomulativa": "Equidad acumulativa", "ambos": "Ambas variantes"}
TRACK_ORDER = [
    "refs_M2", "refs_M1", "matches_R2", "matches_R3",
    "matches_R4", "matches_R5", "matches_R6", "balanced",
]
TRACK_TITULO = {
    "refs_M2": "Máximo de árbitros (M=2)",
    "refs_M1": "Extra: árbitros con M=1",
    "matches_R2": "Extra: partidos/plazas con R=2",
    "matches_R3": "Extra: partidos/plazas con R=3",
    "matches_R4": "Máximo de partidos/plazas con R=4",
    "matches_R5": "Máximo de partidos/plazas con R=5",
    "matches_R6": "Máximo de partidos/plazas con R=6",
    "balanced": "Máximo equilibrado (R≈1,25·M)",
}
TRACKS_PLAZAS = ["matches_R2", "matches_R3", "matches_R4", "matches_R5", "matches_R6"]
RECORD_ES = {"absoluto": "Absoluto", "robusto": "Robusto (3/3)", "conjunto": "Conjunto (ambas)"}
FUENTE_ES = {"nuevo": "nuevo", "bateria_estres": "estrés", "sin_exito": "sin éxito"}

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
})


def log(msg: str) -> None:
    print(msg, flush=True)


def guardar_fig(fig, figuras: Path, nombre: str) -> None:
    figuras.mkdir(parents=True, exist_ok=True)
    fig.savefig(figuras / f"{nombre}.png", bbox_inches="tight")
    fig.savefig(figuras / f"{nombre}.svg", bbox_inches="tight")
    plt.close(fig)


def imagen_html(figuras: Path, nombre: str, pie: str) -> str:
    ruta = figuras / f"{nombre}.png"
    if not ruta.exists():
        return ""
    b64 = base64.b64encode(ruta.read_bytes()).decode("ascii")
    return (f'<figure><img src="data:image/png;base64,{b64}" alt="{html.escape(nombre)}">'
            f'<figcaption>{pie}</figcaption></figure>')


def tabla_html(df: pd.DataFrame, columnas: list[str] | None = None,
               dec: int = 3) -> str:
    if df is None or df.empty:
        return "<p class='vacio'>Sin datos todavía.</p>"
    d = df.copy()
    if columnas is not None:
        d = d[[c for c in columnas if c in d.columns]]
    if d.empty:
        return "<p class='vacio'>Sin datos todavía.</p>"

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
        if isinstance(v, (np.integer,)):
            return int(v)
        if isinstance(v, (np.bool_,)):
            return bool(v)
        return v

    d = d.map(fmt)
    return d.to_html(index=False, border=0, escape=True, classes="dataframe tabla",
                     justify="left")


def a_csv(df: pd.DataFrame, tablas: Path, nombre: str) -> None:
    tablas.mkdir(parents=True, exist_ok=True)
    df.to_csv(tablas / nombre, index=False)


# ---------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------

def cargar(dir_datos: Path) -> dict:
    cal = {}
    if (dir_datos / "calibracion.json").exists():
        cal = json.loads((dir_datos / "calibracion.json").read_text(encoding="utf-8"))
    sesion = {}
    if (dir_datos / "sesion_ultima.json").exists():
        sesion = json.loads((dir_datos / "sesion_ultima.json").read_text(encoding="utf-8"))

    def leer_csv(nombre: str, columnas: list[str]) -> pd.DataFrame:
        ruta = dir_datos / nombre
        if not ruta.exists():
            return pd.DataFrame(columns=columnas)
        return pd.read_csv(ruta)

    hist = leer_csv("historial.csv", [
        "timestamp", "track", "variant", "param", "size_label", "n_refs",
        "n_matches", "n_plazas", "seed", "estado", "optima", "nodos_creados",
        "ms_busqueda_ms", "rss_pico_mb", "rss_supervisor_mb", "cap_nodos", "nota",
    ])
    records = leer_csv("records.csv", [
        "track", "record_type", "variant", "param", "n_refs", "n_matches",
        "n_plazas", "seed_example", "seeds_ok", "seeds_tested", "source",
        "domain_max", "nota",
    ])
    puntos = leer_csv("puntos_partida.csv", [
        "track", "variant", "baseline_param", "n_refs", "n_matches", "n_plazas",
        "domain_max", "domain_note", "fuente",
    ])
    for df, nums in [
        (hist, ["param", "n_refs", "n_matches", "n_plazas", "seed", "optima",
                "nodos_creados", "ms_busqueda_ms", "rss_pico_mb",
                "rss_supervisor_mb", "cap_nodos"]),
        (records, ["param", "n_refs", "n_matches", "n_plazas", "seeds_ok",
                   "seeds_tested", "domain_max"]),
        (puntos, ["baseline_param", "n_refs", "n_matches", "n_plazas", "domain_max"]),
    ]:
        for c in nums:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
    if not hist.empty:
        # La última ejecución de cada (track, variant, param, seed) manda.
        hist = hist.drop_duplicates(
            subset=["track", "variant", "param", "seed"], keep="last"
        ).reset_index(drop=True)
        hist["optima"] = hist["optima"].fillna(0).astype(int)
        hist["ok"] = hist["optima"] == 1
        hist["ms_s"] = hist["ms_busqueda_ms"] / 1000.0
    return {"cal": cal, "sesion": sesion, "hist": hist,
            "records": records, "puntos": puntos}


# ---------------------------------------------------------------------------
# Tablas derivadas
# ---------------------------------------------------------------------------

def construir_tablas(datos: dict, tablas: Path) -> dict:
    cal, records, puntos, hist = datos["cal"], datos["records"], datos["puntos"], datos["hist"]
    # Copia limpia del historial.
    limpios = tablas.parent / "limpios"
    limpios.mkdir(parents=True, exist_ok=True)
    if not hist.empty:
        hist.to_csv(limpios / "historial_limpio.csv", index=False)

    # --- Récords globales (resumen por familia y variante) ---
    globales = []
    for familia, tracks, valor in [
        ("Máximo de árbitros", ["refs_M2"], "n_refs"),
        ("Máximo de plazas", TRACKS_PLAZAS, "n_plazas"),
        ("Máximo equilibrado", ["balanced"], "n_plazas"),
    ]:
        for vari, etiqueta in [("tiempo", "Tiempo"), ("equidad-acomulativa", "Equidad acumulativa")]:
            sub = records[(records["track"].isin(tracks)) &
                          (records["variant"] == vari) &
                          (records["record_type"] == "absoluto")].copy()
            if sub.empty:
                continue
            sub = sub.sort_values([valor, "n_refs"], ascending=[False, False]).iloc[0]
            globales.append({
                "familia": familia, "variante": etiqueta, "track": sub["track"],
                "param": sub["param"], "n_refs": sub["n_refs"],
                "n_matches": sub["n_matches"], "n_plazas": sub["n_plazas"],
                "seed_example": sub["seed_example"], "source": sub["source"],
                "nota": sub["nota"],
            })
        sub = records[(records["track"].isin(tracks)) &
                      (records["variant"] == "ambos") &
                      (records["record_type"] == "conjunto")].copy()
        if not sub.empty:
            sub = sub.sort_values([valor, "n_refs"], ascending=[False, False]).iloc[0]
            globales.append({
                "familia": familia, "variante": "Ambas variantes", "track": sub["track"],
                "param": sub["param"], "n_refs": sub["n_refs"],
                "n_matches": sub["n_matches"], "n_plazas": sub["n_plazas"],
                "seed_example": sub["seed_example"], "source": sub["source"],
                "nota": sub["nota"],
            })
    globales_df = pd.DataFrame(globales)
    a_csv(globales_df, tablas, "records_globales.csv")

    # --- Comparativa con la batería de estrés ---
    comp = []
    for track in TRACK_ORDER:
        for vari in ["tiempo", "equidad-acomulativa", "ambos"]:
            base_rows = puntos[(puntos["track"] == track) & (puntos["variant"] == vari)]
            base = int(base_rows["baseline_param"].iloc[0]) if len(base_rows) else 0
            if vari == "ambos":
                rec = records[(records["track"] == track) &
                              (records["variant"] == "ambos") &
                              (records["record_type"] == "conjunto")]
                valor = int(rec["param"].iloc[0]) if len(rec) and pd.notna(rec["param"].iloc[0]) else 0
                fuente = rec["source"].iloc[0] if len(rec) else "sin_exito"
            else:
                rec = records[(records["track"] == track) &
                              (records["variant"] == vari) &
                              (records["record_type"] == "absoluto")]
                valor = int(rec["param"].iloc[0]) if len(rec) and pd.notna(rec["param"].iloc[0]) else 0
                fuente = rec["source"].iloc[0] if len(rec) else "sin_exito"
            r = int(rec["n_refs"].iloc[0]) if len(rec) else 0
            m = int(rec["n_matches"].iloc[0]) if len(rec) else 0
            comp.append({
                "track": track, "variant": vari,
                "baseline_estres": base, "record_actual": valor,
                "delta": valor - base, "n_refs": r, "n_matches": m,
                "n_plazas": 3 * m, "source": fuente,
                "domain_max": int(base_rows["domain_max"].iloc[0]) if len(base_rows) else 0,
                "nota": rec["nota"].iloc[0] if len(rec) else "",
            })
    comp_df = pd.DataFrame(comp)
    a_csv(comp_df, tablas, "comparativa_estres_techo.csv")

    # --- Tabla legible de records.csv ---
    rec_legible = records.copy()
    if not rec_legible.empty:
        rec_legible["track_titulo"] = rec_legible["track"].map(TRACK_TITULO)
        rec_legible["record_type_es"] = rec_legible["record_type"].map(RECORD_ES)
        rec_legible["variant_es"] = rec_legible["variant"].map(ETIQUETA)
        rec_legible["source_es"] = rec_legible["source"].map(FUENTE_ES).fillna(rec_legible["source"])
    a_csv(rec_legible, tablas, "records_techo.csv")

    # --- Candidatos explorados por track/variant ---
    candidatos = pd.DataFrame()
    if not hist.empty:
        agg = hist.groupby(["track", "variant", "param"], as_index=False).agg(
            n_refs=("n_refs", "first"), n_matches=("n_matches", "first"),
            n_plazas=("n_plazas", "first"), seeds_probadas=("seed", "nunique"),
            optimas=("optima", "sum"),
            ms_mediana=("ms_s", "median"),
            nodos_mediana=("nodos_creados", "median"),
            rss_max_mb=("rss_pico_mb", "max"),
            cap_max=("cap_nodos", "max"),
        )
        agg["track_titulo"] = agg["track"].map(TRACK_TITULO)
        agg["variant_es"] = agg["variant"].map(ETIQUETA)
        agg["robusto"] = (agg["optimas"] == agg["seeds_probadas"]) & (agg["seeds_probadas"] > 0)
        candidatos = agg.sort_values(["track", "variant", "param"])
        a_csv(candidatos, tablas, "candidatos_por_track.csv")

    # --- Calibración ---
    cal_res = []
    for clave in [
        ("mem_total_mb", "RAM total (MiB)"), ("mem_available_mb", "RAM disponible (MiB)"),
        ("memoria_objetivo_mb", "Objetivo de memoria de proceso (MiB)"),
        ("margen_seguridad_mb", "Margen de seguridad para el sistema (MiB)"),
        ("reserva_mb", "Reserva para el sistema (MiB, calibración antigua)"),
        ("process_budget_mb", "Presupuesto de proceso (MiB)"),
        ("target_rss_mb", "RSS modelado esperado (MiB)"),
        ("hard_rss_mb", "Techo duro vigilado (MiB)"),
        ("modo", "Modo de calibración"),
        ("timestamp", "Calibración"),
    ]:
        if clave[0] in cal:
            cal_res.append({"concepto": clave[1], "valor": cal[clave[0]]})
    cal_res_df = pd.DataFrame(cal_res)
    a_csv(cal_res_df, tablas, "calibracion_resumen.csv")
    caps = cal.get("cap_examples", {})
    caps_df = pd.DataFrame([
        {"n_refs": int(k), "limite_nodos": int(v)} for k, v in caps.items()
    ]).sort_values("n_refs")
    a_csv(caps_df, tablas, "calibracion_limites_nodos.csv")

    # --- Sesión ---
    ses_df = pd.DataFrame([{"clave": k, "valor": v} for k, v in datos["sesion"].items()])
    a_csv(ses_df, tablas, "sesion_ultima.csv")

    return {"globales": globales_df, "comparativa": comp_df,
            "records_legible": rec_legible, "candidatos": candidatos,
            "cal_res": cal_res_df, "caps": caps_df, "sesion": ses_df}


# ---------------------------------------------------------------------------
# Figuras
# ---------------------------------------------------------------------------

def figura_records(records: pd.DataFrame, tablas: dict, figuras: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.6, 5.6))
    # Panel izquierdo: récord absoluto de árbitros (track refs_M2).
    ax = axes[0]
    for j, vari in enumerate(["tiempo", "equidad-acomulativa"]):
        sub = records[(records["track"] == "refs_M2") &
                      (records["variant"] == vari) &
                      (records["record_type"] == "absoluto")]
        if sub.empty:
            continue
        val = float(sub["n_refs"].iloc[0]) if pd.notna(sub["n_refs"].iloc[0]) else 0.0
        src = sub["source"].iloc[0]
        bar = ax.bar(j, val, width=0.58, color=COLOR[vari], alpha=0.85)
        ax.text(j, val * 1.02 + 0.5, f"{int(val)} árbitros\n(M=2, 6 plazas)\nfuente: {FUENTE_ES.get(src, src)}",
                ha="center", va="bottom", fontsize=8.5)
    ax.set_xticks([0, 1], ["Tiempo", "Equidad\nacumulativa"])
    ax.set_ylabel("Nº de árbitros resueltos")
    ax.set_title("Récord absoluto de árbitros")
    ax.set_ylim(0, max([120] + [
        float(records[(records["track"] == "refs_M2") & (records["record_type"] == "absoluto")]["n_refs"].max() or 0)
    ]) * 1.28)
    ax.grid(axis="x", visible=False)

    # Panel derecho: récord absoluto de plazas en los tracks de partidos y equilibrado.
    ax = axes[1]
    tracks = [*TRACKS_PLAZAS, "balanced"]
    y = np.arange(len(tracks))
    ancho = 0.36
    for j, vari in enumerate(["tiempo", "equidad-acomulativa"]):
        vals, bruto, etiquetas = [], [], []
        for tid in tracks:
            sub = records[(records["track"] == tid) & (records["variant"] == vari) &
                          (records["record_type"] == "absoluto")]
            if len(sub):
                r = sub.iloc[0]
                v = float(r["n_plazas"]) if pd.notna(r["n_plazas"]) else 0.0
                bruto.append(v)
                vals.append(max(v, 1.0))
                etiquetas.append(f"R{int(r['n_refs'])}·M{int(r['n_matches'])} "
                                 f"({FUENTE_ES.get(r['source'], r['source'])})")
            else:
                bruto.append(0.0)
                vals.append(1.0)
                etiquetas.append("sin datos")
        ax.barh(y + (j - 0.5) * ancho, vals, height=ancho * 0.9,
                color=COLOR[vari], alpha=0.85, label=ETIQUETA[vari])
        for yy, v, vb, txt in zip(y + (j - 0.5) * ancho, vals, bruto, etiquetas):
            ax.text(v * 1.07, yy, f"{txt} · {int(round(vb))} plazas", va="center",
                    fontsize=7.5)
    ax.set_xscale("log")
    ax.set_xlim(1, max(300, 3 * float(records[records["record_type"] == "absoluto"]["n_plazas"].max() or 100)))
    ax.set_yticks(y, [TRACK_TITULO[t].replace("Máximo de ", "") for t in tracks])
    ax.set_xlabel("Nº de plazas (escala log)")
    ax.set_title("Récord absoluto de partidos/plazas")
    ax.legend(fontsize=8, loc="lower right")
    ax.grid(axis="y", visible=False)
    fig.suptitle("Récords absolutos actuales por track y variante (datos: records.csv)",
                 y=1.02, fontsize=11.5)
    fig.tight_layout()
    guardar_fig(fig, figuras, "fig_records_actuales")


def figura_frontera_tracks(hist: pd.DataFrame, records: pd.DataFrame,
                           figuras: Path) -> None:
    fig, axes = plt.subplots(3, 3, figsize=(14.0, 11.4))
    # Rejilla de candidatos agregada (puede incluir parciales si la sesión es parcial).
    agg = pd.DataFrame()
    if not hist.empty:
        agg = hist.groupby(["track", "variant", "param"], as_index=False).agg(
            n_refs=("n_refs", "first"), n_matches=("n_matches", "first"),
            n_plazas=("n_plazas", "first"), semillas=("seed", "nunique"),
            optimas=("optima", "sum"), ms_mediana=("ms_s", "median"),
        )
    for idx, tid in enumerate(TRACK_ORDER):
        ax = axes[idx // 3][idx % 3]
        sub = agg[agg["track"] == tid] if not agg.empty else pd.DataFrame()
        if sub.empty:
            ax.axis("off")
            ax.text(0.5, 0.55, f"{TRACK_TITULO[tid]}\n\nSin candidatos nuevos todavía.\n"
                               "Punto de partida: ver tabla.",
                    ha="center", va="center", transform=ax.transAxes, fontsize=9)
            continue
        for vari in ["tiempo", "equidad-acomulativa"]:
            d = sub[sub["variant"] == vari]
            if d.empty:
                continue
            x = d["param"].astype(float)
            y = d["ms_mediana"].astype(float)
            exitoso = d["optimas"] > 0
            ax.scatter(x[exitoso], y[exitoso], s=30, marker="o", color=COLOR[vari],
                       alpha=0.8, edgecolor="none", label=f"{ETIQUETA[vari]} con óptimo")
            ax.scatter(x[~exitoso], y[~exitoso], s=38, marker="X", color=COLOR[vari],
                       alpha=0.85, label=f"{ETIQUETA[vari]} todo agotado")
            ax.plot(x, y, color=COLOR[vari], alpha=0.25, linewidth=0.8,
                    linestyle="-" if vari == "tiempo" else "--")
        # Líneas verticales de récord absoluto.
        for vari in ["tiempo", "equidad-acomulativa"]:
            rr = records[(records["track"] == tid) & (records["variant"] == vari) &
                         (records["record_type"] == "absoluto")]
            if len(rr) and pd.notna(rr["param"].iloc[0]) and rr["param"].iloc[0] > 0:
                ax.axvline(float(rr["param"].iloc[0]), color=COLOR[vari],
                           linestyle=":", linewidth=1.1, alpha=0.8)
        ax.set_yscale("log")
        ax.set_title(TRACK_TITULO[tid], fontsize=10)
        ax.set_xlabel("Parámetro del track (R en refs; M en el resto)")
        ax.set_ylabel("Tiempo mediano por ejecución (s, log)")
        ax.grid(visible=True)
    axes[2][2].axis("off")
    handles = [
        plt.Line2D([], [], color=COLOR["tiempo"], marker="o", linestyle="",
                   label="Tiempo · al menos una semilla óptima"),
        plt.Line2D([], [], color=COLOR["equidad-acomulativa"], marker="o", linestyle="",
                   label="Equidad · al menos una semilla óptima"),
        plt.Line2D([], [], color="#333333", marker="X", linestyle="",
                   label="Todas las semillas probadas agotadas"),
        plt.Line2D([], [], color="#333333", linestyle=":", label="Récord absoluto actual"),
    ]
    axes[2][2].legend(handles=handles, loc="center left", fontsize=8.8, title="Leyenda")
    axes[2][2].text(0.0, 0.05,
                    "Cada punto es un tamaño candidato probado (normalmente 3 semillas).\n"
                    "En los puntos agotados, el tiempo es tiempo hasta agotar el límite\n"
                    "de nodos, no tiempo de resolución. La búsqueda adaptativa solo\n"
                    "prueba algunos tamaños: no es una rejilla exhaustiva.",
                    transform=axes[2][2].transAxes, fontsize=8.2, color="#444444")
    fig.suptitle("Frontera observada en la búsqueda del techo: tiempos por track y variante",
                 y=1.01, fontsize=12)
    fig.tight_layout()
    guardar_fig(fig, figuras, "fig_frontera_tracks")


def figura_nodos_tiempo(hist: pd.DataFrame, cal: dict, figuras: Path) -> None:
    if hist.empty:
        return
    h = hist[(hist["nodos_creados"] > 0) & (hist["ms_s"] > 0) &
              (hist["rss_pico_mb"] > 0)].copy()
    if h.empty:
        return
    fig, axes = plt.subplots(1, 2, figsize=(12.4, 4.4))
    for vari in ["tiempo", "equidad-acomulativa"]:
        d = h[h["variant"] == vari]
        if d.empty:
            continue
        ok = d["ok"]
        axes[0].scatter(d.loc[ok, "nodos_creados"] / 1e6, d.loc[ok, "ms_s"],
                        s=18, alpha=0.55, color=COLOR[vari], edgecolor="none",
                        label=f"{ETIQUETA[vari]} óptimo")
        axes[0].scatter(d.loc[~ok, "nodos_creados"] / 1e6, d.loc[~ok, "ms_s"],
                        s=24, marker="X", alpha=0.7, color=COLOR[vari],
                        label=f"{ETIQUETA[vari]} agotado")
        axes[1].scatter(d["nodos_creados"] / 1e6, d["rss_pico_mb"],
                        s=18, alpha=0.55, color=COLOR[vari], edgecolor="none",
                        label=ETIQUETA[vari])
    axes[0].set_xscale("log")
    axes[0].set_yscale("log")
    axes[0].set_xlabel("Nodos creados (millones, log)")
    axes[0].set_ylabel("Tiempo de búsqueda (s, log)")
    axes[0].set_title("Tiempo frente a nodos creados")
    axes[0].legend(fontsize=7.5, loc="upper left")
    axes[1].set_xscale("log")
    axes[1].set_xlabel("Nodos creados (millones, log)")
    axes[1].set_ylabel("Pico de RSS (MiB)")
    axes[1].set_title("Memoria física pico frente a nodos")
    target = cal.get("target_rss_mb")
    hard = cal.get("hard_rss_mb")
    try:
        t = float(target)
        hd = float(hard)
        axes[1].axhline(t, color="#009E73", linestyle="--", linewidth=1,
                        label=f"objetivo RSS ({t:.0f} MiB)")
        axes[1].axhline(hd, color="#CC0000", linestyle=":", linewidth=1.2,
                        label=f"techo duro vigilado ({hd:.0f} MiB)")
    except (TypeError, ValueError):
        pass
    axes[1].legend(fontsize=7.8, loc="upper left")
    axes[1].grid(visible=True)
    fig.suptitle("Uso de nodos, tiempo y memoria en los trabajos ejecutados", y=1.02,
                 fontsize=11.5)
    fig.tight_layout()
    guardar_fig(fig, figuras, "fig_nodos_tiempo_rss")


# ---------------------------------------------------------------------------
# Informe HTML
# ---------------------------------------------------------------------------

def construir_informe(datos: dict, tablas: dict, figuras: Path) -> str:
    cal, sesion, hist = datos["cal"], datos["sesion"], datos["hist"]
    globales = tablas["globales"]
    comp = tablas["comparativa"]
    records = datos["records"]

    parcial = sesion.get("parcial_por_tiempo")
    forzado = sesion.get("presupuesto_forzado")
    n_hist = len(hist)
    max_rss = float(pd.to_numeric(hist["rss_pico_mb"], errors="coerce").max()) if not hist.empty and "rss_pico_mb" in hist else 0.0
    if not np.isfinite(max_rss):
        max_rss = 0.0
    estado_txt = "PARCIAL (tiempo agotado)" if parcial else ("COMPLETADA" if sesion else "SIN SESIÓN")
    color_estado = "#B35C00" if parcial else "#007A4D"

    # Tarjetas de récords globales.
    tarjetas = []
    if not globales.empty:
        for fam in ["Máximo de árbitros", "Máximo de plazas", "Máximo equilibrado"]:
            sub = globales[globales["familia"] == fam]
            if sub.empty:
                continue
            filas = []
            for r in sub.itertuples(index=False):
                if r.source == "sin_exito":
                    valor = "sin éxito"
                elif fam == "Máximo de árbitros":
                    valor = f"{int(r.n_refs)} árbitros"
                else:
                    valor = f"{int(r.n_plazas)} plazas ({int(r.n_refs)} árbitros × {int(r.n_matches)} partidos)"
                filas.append(f"<li><b>{html.escape(str(r.variante))}:</b> {valor} "
                             f"<span class='fuente'>[{html.escape(FUENTE_ES.get(r.source, r.source))}; "
                             f"{html.escape(str(r.track))}]</span></li>")
            tarjetas.append(
                f"<div class='tarjeta'><h3>{html.escape(fam)}</h3><ul>{''.join(filas)}</ul></div>"
            )

    # Hallazgos dinámicos.
    hallazgos = []
    hallazgos.append(
        f"<li><b>Presupuesto de esta calibración:</b> proceso "
        f"{float(cal.get('process_budget_mb', 0)):.0f} MiB; objetivo de RSS "
        f"{float(cal.get('target_rss_mb', 0)):.0f} MiB; techo duro vigilado "
        f"{float(cal.get('hard_rss_mb', 0)):.0f} MiB. "
        f"RAM disponible al arrancar: {float(cal.get('mem_available_mb', 0)):.0f} MiB "
        f"de {float(cal.get('mem_total_mb', 0)):.0f} MiB.</li>"
    )
    if forzado:
        hallazgos.append(
            "<li><b>Sesión de validación con presupuesto forzado.</b> Los récords "
            "de esta sesión son reales pero provisionales: al relanzar sin "
            "<code>--presupuesto-mb</code> y con más RAM libre se probarán límites "
            "mayores y se recalcularán los censurados.</li>"
        )
    if parcial is True:
        hallazgos.append(
            "<li><b>Sesión parcial.</b> El presupuesto de tiempo se agotó antes de "
            "terminar todos los tracks. Los récords mostrados son los mejores "
            "encontrados hasta ahora; vuelve a lanzar la misma orden para continuar "
            "(los trabajos ya hechos se reutilizan).</li>"
        )
    elif parcial is False:
        hallazgos.append(
            "<li><b>La última sesión terminó completa.</b> Todos los tracks "
            "alcanzaron su frontera refinada, su estancamiento o su límite de "
            "dominio/calendario con el presupuesto de esa sesión.</li>"
        )
    hallazgos.append(
        f"<li><b>Trabajos:</b> {n_hist} trabajos únicos en el historial; "
        f"{int(sesion.get('n_trabajos_nuevos', 0))} nuevos en la última sesión y "
        f"{int(sesion.get('n_trabajos_reutilizados', 0))} reutilizados. "
        f"Pico de RSS observado en el historial: {max_rss:.1f} MiB.</li>"
    )
    hallazgos.append(
        "<li><b>Límites de calendario:</b> en los tracks de partidos con R=2, 3, 4, 5 y 6 "
        "el generador admite hasta 10 rondas de una jornada (M≤20, 30, 40, 50 y 60; "
        "es decir, 10·R partidos). Si un récord coincide con ese techo, está limitado "
        "por el calendario del generador, no por el presupuesto de nodos; el informe "
        "lo marca en la columna <code>nota</code>.</li>"
    )
    if records is not None and not records.empty:
        pendientes = records[records["source"].astype(str) == "nuevo"]
        if len(pendientes):
            pass

    fig_records = imagen_html(
        figuras, "fig_records_actuales",
        "Figura 1. Récord absoluto actual por track y variante. Izquierda: máximo de árbitros "
        "con M=2. Derecha: máximo de partidos/plazas en los tracks de partidos y en el equilibrado, "
        "con el tamaño R×M y la procedencia del récord."
    )
    fig_frontera = imagen_html(
        figuras, "fig_frontera_tracks",
        "Figura 2. Candidatos explorados por track y variante. Cada punto es un tamaño probado "
        "(normalmente con 3 semillas); los círculos indican que al menos una semilla demostró "
        "optimalidad y las X que todas las probadas agotaron el presupuesto. Líneas verticales "
        "punteadas: récord absoluto actual. El eje Y es logarítmico y, en los agotados, el tiempo "
        "es tiempo hasta agotar nodos, no tiempo de resolución."
    )
    fig_nodos = imagen_html(
        figuras, "fig_nodos_tiempo_rss",
        "Figura 3. Nodos creados frente a tiempo de búsqueda y pico de RSS en todos los trabajos "
        "del historial. Las líneas horizontales de la derecha son el RSS modelado esperado y el "
        "techo duro vigilado, ambos derivados del presupuesto de proceso y del margen de seguridad."
    )

    cols_globales = ["familia", "variante", "track", "param", "n_refs",
                     "n_matches", "n_plazas", "seed_example", "source", "nota"]
    cols_comp = ["track", "variant", "baseline_estres", "record_actual", "delta",
                 "n_refs", "n_matches", "n_plazas", "source", "domain_max", "nota"]
    cols_rec = ["track_titulo", "variant_es", "record_type_es", "param",
                "n_refs", "n_matches", "n_plazas", "seed_example", "seeds_ok",
                "seeds_tested", "source_es", "nota"]
    cols_cand = ["track_titulo", "variant_es", "param", "n_refs", "n_matches",
                 "n_plazas", "seeds_probadas", "optimas", "ms_mediana",
                 "nodos_mediana", "rss_max_mb", "cap_max"]

    cal_res = tablas["cal_res"]
    caps = tablas["caps"]
    ses_df = tablas["sesion"]

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Informe del techo de tamaño · Dijkstra actual</title>
<style>
:root {{ --tinta:#1e242b; --suave:#5b6570; --azul:#0072B2; --naranja:#D55E00; --fondo:#f6f8fa; }}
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
.estado {{ display:inline-block; margin-top:12px; padding:6px 12px; border-radius:4px; color:white; font-weight:600; background:{color_estado}; }}
.tarjetas {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:14px; margin:18px 0; }}
.tarjeta {{ background:var(--fondo); border:1px solid #dde3e8; border-radius:6px; padding:12px 16px; }}
.tarjeta h3 {{ margin:0 0 6px; font-size:1rem; }}
.tarjeta ul {{ margin:0; padding-left:18px; }}
.fuente {{ color:var(--suave); font-size:.86em; }}
.callout {{ background:var(--fondo); border-left:4px solid var(--azul); padding:12px 16px; margin:16px 0; border-radius:3px; }}
.warn {{ border-left-color:#B35C00; background:#fff6ed; }}
figure {{ margin:24px 0 30px; }}
figure img {{ width:100%; height:auto; border:1px solid #e1e5e9; border-radius:4px; background:white; }}
figcaption {{ color:var(--suave); font-size:.9rem; margin-top:7px; }}
.tabla-wrap {{ overflow-x:auto; margin:12px 0 22px; border:1px solid #e1e5e9; border-radius:4px; }}
table.dataframe {{ border-collapse:collapse; width:100%; font-size:.82rem; }}
table.dataframe th {{ background:#eef2f5; text-align:left; padding:7px 9px; white-space:nowrap; }}
table.dataframe td {{ padding:6px 9px; border-top:1px solid #e8ecef; white-space:nowrap; font-variant-numeric:tabular-nums; }}
table.dataframe tr:nth-child(even) td {{ background:#fbfcfd; }}
details {{ margin:14px 0 22px; }}
summary {{ cursor:pointer; font-weight:600; color:var(--azul); }}
code {{ background:#eef2f5; padding:1px 5px; border-radius:3px; font-size:.88em; }}
footer {{ margin-top:50px; color:var(--suave); font-size:.88rem; border-top:1px solid #e1e5e9; padding-top:14px; }}
</style>
</head>
<body>
<main>
<header class="portada">
<h1>Techo de tamaño del Dijkstra actual</h1>
<p class="sub">Búsqueda adaptativa de los mayores problemas con optimalidad demostrada por variante: máximo de árbitros, máximo de partidos/plazas y máximo equilibrado.</p>
<div class="meta">
<span class="chip">Sesión: {html.escape(str(sesion.get('inicio', cal.get('timestamp', '—'))))}</span>
<span class="chip">RAM disponible al arrancar: {float(cal.get('mem_available_mb', 0)):.0f} MiB</span>
<span class="chip">Presupuesto de proceso: {float(cal.get('process_budget_mb', 0)):.0f} MiB</span>
<span class="chip">Objetivo de RSS: {float(cal.get('target_rss_mb', 0)):.0f} MiB</span>
<span class="chip">Trabajos en historial: {n_hist}</span>
</div>
<span class="estado">Sesión {html.escape(estado_txt)}</span>
</header>

<section id="resumen">
<h2>1. Resumen: los récords actuales</h2>
<div class="tarjetas">{''.join(tarjetas) if tarjetas else '<p>Sin récords todavía.</p>'}</div>
<ul>{''.join(hallazgos)}</ul>
<div class="callout {'warn' if parcial else ''}"><b>Cómo leer un récord.</b> <b>Absoluto</b> = mayor tamaño donde al menos una semilla demuestra optimalidad con esa variante. <b>Robusto</b> = las 3 semillas probadas demuestran optimalidad. <b>Conjunto</b> = la misma instancia/semilla demuestra optimalidad con ambas variantes. Un resultado agotado no significa que el problema no tenga solución: significa que el buscador no la demostró dentro del presupuesto de nodos de esta sesión.</div>
</section>

<section id="records">
<h2>2. Tabla de récords y comparación con la batería de estrés</h2>
<p>Tabla 1. Récords globales por familia de problema y variante. La columna <code>nota</code> avisa cuando un récord de partidos coincide con el límite de calendario del generador.</p>
<div class="tabla-wrap">{tabla_html(globales, cols_globales)}</div>
{fig_records}
<p>Tabla 2. Comparativa con los puntos de partida verificados en la batería de estrés. <code>delta</code> positivo indica que la búsqueda del techo ha superado el récord anterior.</p>
<div class="tabla-wrap">{tabla_html(comp, cols_comp)}</div>
<details><summary>Ver todos los récords por track, tipo y variante (absoluto, robusto y conjunto)</summary>
<div class="tabla-wrap">{tabla_html(tablas['records_legible'], cols_rec)}</div>
</details>
</section>

<section id="frontera">
<h2>3. Frontera observada y coste de la búsqueda</h2>
<p>La búsqueda no recorre todos los tamaños: parte de los récords de estrés, prueba tamaños con una escalera exponencial, refina con búsqueda binaria al encontrar un fallo y se detiene cuando dos candidatos consecutivos fallan o se alcanza el límite de dominio/calendario. Las figuras siguientes muestran exactamente qué tamaños se han probado y con qué resultado.</p>
{fig_frontera}
{fig_nodos}
<details><summary>Ver candidatos explorados por track y variante</summary>
<div class="tabla-wrap">{tabla_html(tablas['candidatos'], cols_cand)}</div>
</details>
</section>

<section id="memoria">
<h2>4. Límite de memoria y calibración</h2>
<div class="tabla-wrap">{tabla_html(cal_res, ['concepto', 'valor'])}</div>
<p>Tabla 3. Límite de nodos por número de árbitros derivado del presupuesto de proceso de esta sesión. El modelo estima bytes por nodo como <code>2·bloque_arena(R) + 80</code>, con el bloque redondeado a múltiplo de 8; el presupuesto de proceso apunta a ~4 GiB cuando la RAM libre lo permite, con un margen de seguridad de 256 MiB y el techo duro vigilado en el propio presupuesto.</p>
<div class="tabla-wrap">{tabla_html(caps, ['n_refs', 'limite_nodos'])}</div>
<p>El ejecutor es un proceso aislado por trabajo. El vigilante lee su RSS en <code>/proc</code>; si se acerca al techo duro lo detiene y la sesión se guarda para relanzar con más margen. Los trabajos nuevos y reutilizados de la última sesión están en <code>sesion_ultima.json</code>.</p>
<details><summary>Ver metadatos de la última sesión</summary>
<div class="tabla-wrap">{tabla_html(ses_df, ['clave', 'valor'])}</div>
</details>
</section>

<section id="limites">
<h2>5. Limitaciones y cómo continuar</h2>
<ul>
<li><b>No es una cota matemática universal:</b> los récords son los mayores tamaños encontrados dentro del dominio explorado y con las semillas probadas. Los tamaños no probados por encima del récord podrían ser resolubles con otra instancia favorable; la búsqueda se detiene por refinamiento y estancamiento, no por una demostración de imposibilidad.</li>
<li><b>Límite de calendario en partidos:</b> el generador sintético actual usa una jornada y un máximo de 10 rondas; con R=2, 3, 4, 5 y 6 eso limita M a 20, 30, 40, 50 y 60 (10·R partidos = 30·R plazas). Un récord que iguale ese tope está limitado por el modelo horario, no por el número de nodos. Para superarlo habría que ampliar el generador (más rondas por día o más días).</li>
<li><b>Presupuesto de memoria:</b> el límite de nodos efectivo depende de la RAM disponible al relanzar. Si se libera más RAM (cerrando Chrome/escritorio y ejecutando desde TTY sin OpenCode), los trabajos censurados se vuelven a probar automáticamente con límites mayores y los óptimos ya demostrados se reutilizan.</li>
<li><b>Variantes:</b> los récords son para Tiempo y Equidad acumulativa con el Dijkstra actual sin heurística. Un cambio de algoritmo (A* u otro) puede mover el techo de forma sustancial.</li>
</ul>
<div class="callout"><b>Para continuar la noche desde una consola/TTY, sin OpenCode ni navegador:</b><br>
<code>python3 scripts/experimentos/record/ejecutar_record.py --horas 8</code><br>
Para regenerar este informe cuando termine la batería:<br>
<code>python3 scripts/experimentos/record/analisis_techo.py</code>
</div>
<p>Ficheros de datos: <code>results/experimentos_record/calibracion.json</code>, <code>historial.csv</code>, <code>records.csv</code>, <code>puntos_partida.csv</code>, <code>sesion_ultima.json</code>, <code>raw/</code>. Tablas CSV en <code>tablas/</code> y figuras en <code>figuras/</code>.</p>
</section>
<footer>Informe generado automáticamente a partir de la batería de récords. Los datos y figuras se regeneran con <code>analisis_techo.py</code>.</footer>
</main>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser(description="Genera informe-techo.html con figuras y tablas.")
    ap.add_argument("--resultados-dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--salida", type=Path, default=None)
    args = ap.parse_args()
    dir_datos = args.resultados_dir.resolve()
    salida = args.salida.resolve() if args.salida else (dir_datos / "informe-techo.html")
    tablas_dir = dir_datos / "tablas"
    figuras_dir = dir_datos / "figuras"
    tablas_dir.mkdir(parents=True, exist_ok=True)
    figuras_dir.mkdir(parents=True, exist_ok=True)

    log(f"Leyendo datos de {dir_datos}")
    datos = cargar(dir_datos)
    if datos["records"].empty and datos["puntos"].empty:
        raise SystemExit(
            "No hay records.csv ni puntos_partida.csv. Ejecuta primero "
            "scripts/experimentos/record/ejecutar_record.py."
        )
    tablas = construir_tablas(datos, tablas_dir)
    log("Generando figuras...")
    if not tablas["records_legible"].empty:
        figura_records(datos["records"], tablas, figuras_dir)
    figura_frontera_tracks(datos["hist"], datos["records"], figuras_dir)
    figura_nodos_tiempo(datos["hist"], datos["cal"], figuras_dir)

    html_out = construir_informe(datos, tablas, figuras_dir)
    salida.write_text(html_out, encoding="utf-8")
    log(f"Informe escrito en {salida}")
    log("Tablas en " + str(tablas_dir))
    log("Figuras en " + str(figuras_dir))


if __name__ == "__main__":
    main()
