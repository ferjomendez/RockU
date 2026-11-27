#!/usr/bin/env python3
"""Graficos 16:9 para presentacion, a partir de docs/metricas*/ (JSON generados por los evaluadores).

    python3 evaluar_metricas.py evaluar && python3 evaluar_dificil.py evaluar
    python3 graficos_ppt.py     ->  docs/graficos_ppt/*.png (13 graficos)

Borra de docs/graficos_ppt/ los PNG que ya no se generan.
"""
import glob
import json
import os
from collections import Counter

import matplotlib
import matplotlib.ticker
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.normpath(os.path.join(AQUI, "..", "docs"))
OUT = os.path.join(DOCS, "graficos_ppt")
os.makedirs(OUT, exist_ok=True)
with open(os.path.join(DOCS, "metricas", "metricas.json"), encoding="utf-8") as f:
    B = json.load(f)
with open(os.path.join(DOCS, "metricas_dificil", "metricas_dificil.json"), encoding="utf-8") as f:
    Dj = json.load(f)

C_LIMPIO, C_MOD, C_EXT, GRIS, TXT = "#a9c4e0", "#2a6fb0", "#d9822b", "#8a8a8a", "#222222"
CLASES = ["normal", "detenida", "carga_descentrada", "roca_en_borde", "roca_fuera"]
CL_ES = {"normal": "Normal", "detenida": "Detenida", "carga_descentrada": "Carga\ndescentrada",
         "roca_en_borde": "Roca en\nborde", "roca_fuera": "Roca\nfuera", "otro": "Otro (sin líneas\no sin aviso de luz)"}
CL_1 = {k: v.replace("\n", " ") for k, v in CL_ES.items()}
plt.rcParams.update({"font.size": 17, "axes.spines.top": False, "axes.spines.right": False,
                     "text.color": TXT, "axes.labelcolor": TXT, "xtick.color": TXT, "ytick.color": TXT,
                     "axes.titlesize": 24, "axes.titleweight": "bold", "axes.titlelocation": "left"})
NOTA = "Datos de simulación (simulador.py, correa de 80 mm), todavía sin correa real. Calibración con correa vacía simulada."
GENERADOS = []


def nueva(titulo, sub=None, size=(13.33, 7.5)):
    fig, ax = plt.subplots(figsize=size)
    fig.text(0.01, 0.955, titulo, fontsize=26, fontweight="bold", va="center")
    if sub:
        fig.text(0.01, 0.895, sub, fontsize=16, color=GRIS, va="center")
    return fig, ax


def guardar(fig, nombre, nota=NOTA, rect=(0, 0.025, 1, 0.86)):
    import textwrap
    ancho = int(fig.get_figwidth() * 10.5)
    nota = textwrap.fill(nota, ancho)
    lineas = len(nota.splitlines())
    fig.text(0.01, 0.01, nota, fontsize=11, color=GRIS, va="bottom")
    rect = (rect[0], rect[1] + 0.025 * (lineas - 1), rect[2], rect[3])
    fig.tight_layout(rect=rect)
    fig.savefig(os.path.join(OUT, nombre), dpi=150, facecolor="white")
    plt.close(fig)
    GENERADOS.append(nombre)
    print("ok", nombre)


def etiquetas(ax, barras, fmt="{:.1f}%", dy=1.0):
    for b in barras:
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + dy, fmt.format(b.get_height()),
                ha="center", va="bottom", fontsize=16, fontweight="bold")


def val(x):
    return 0.0 if x is None else x


NIV = [("Limpio", B["filtrado"], C_LIMPIO), ("Adversarial", Dj["adversarial"], C_MOD), ("Frontera", Dj["frontera"], C_EXT)]
cal = B["calibracion"]
w = 0.26

# 01 resumen
fig, ax = nueva("Exactitud del detector según dificultad",
                "Porcentaje de frames con el estado confirmado igual a la verdad del simulador")
b = ax.bar([n for n, _, _ in NIV], [100 * x["exactitud"] for _, x, _ in NIV], color=[c for _, _, c in NIV], width=0.55)
etiquetas(ax, b)
for r, (_, x, _) in zip(b, NIV):
    ax.text(r.get_x() + r.get_width() / 2, 4, f"{x['frames']} frames", ha="center", fontsize=14, color="white")
ax.set_ylim(0, 112)
ax.set_ylabel("Exactitud (%)")
guardar(fig, "01_resumen_exactitud.png")

# 02 F1 por clase y nivel
fig, ax = nueva("F1 por clase y nivel de dificultad", "1.0 = clasificación perfecta. Sin barra: clase sin frames en ese nivel")
for j, (n, x, col) in enumerate(NIV):
    v = [x["clases"][c]["f1"] if x["clases"][c]["soporte"] else None for c in CLASES]
    bb = ax.bar(np.arange(len(CLASES)) + (j - 1) * w, [val(q) for q in v], w - 0.03, color=col, label=n)
    for r, q in zip(bb, v):
        if q is not None:
            ax.text(r.get_x() + r.get_width() / 2, q + 0.01, f"{q:.2f}", ha="center", fontsize=12, fontweight="bold")
ax.set_xticks(range(len(CLASES)))
ax.set_xticklabels([CL_ES[c] for c in CLASES], fontsize=15)
ax.set_ylim(0, 1.18)
ax.set_ylabel("F1")
ax.legend(frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, 1.02))
guardar(fig, "02_f1_por_clase.png")

# 03 precision/recall/F1 limpio
x = B["filtrado"]
fig, ax = nueva("Precisión, recall y F1 en escenas limpias", f"{x['frames']} frames evaluados, {len(B['escenarios'])} escenarios")
for j, (met, col) in enumerate([("precision", C_MOD), ("recall", C_EXT), ("f1", GRIS)]):
    v = [val(x["clases"][c][met]) for c in CLASES]
    bb = ax.bar(np.arange(len(CLASES)) + (j - 1) * w, v, w - 0.03, color=col,
                label={"precision": "Precisión", "recall": "Recall", "f1": "F1"}[met])
    for r, q in zip(bb, v):
        ax.text(r.get_x() + r.get_width() / 2, q + 0.01, f"{q:.2f}", ha="center", fontsize=12, fontweight="bold")
ax.set_xticks(range(len(CLASES)))
ax.set_xticklabels([CL_ES[c] for c in CLASES], fontsize=15)
ax.set_ylim(0, 1.18)
ax.legend(frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, 1.02))
guardar(fig, "03_precision_recall_limpio.png")

# 04 matriz de confusion limpio
cols = CLASES + ["otro"]
Mx = np.array([[x["confusion"][c][p] for p in cols] for c in CLASES], float)
Mn = Mx / np.maximum(Mx.sum(1, keepdims=True), 1)
fig, ax = nueva("Matriz de confusión, escenas limpias", "Fila: estado real. Columna: estado confirmado por el sistema", size=(13.33, 7.5))
ax.imshow(Mn, cmap="Blues", vmin=0, vmax=1, aspect="auto")
ax.set_xticks(range(len(cols)))
ax.set_xticklabels([CL_ES[c] for c in cols], fontsize=13)
ax.set_yticks(range(len(CLASES)))
ax.set_yticklabels([CL_1[c] for c in CLASES], fontsize=14)
ax.spines[:].set_visible(False)
for i in range(len(CLASES)):
    for j in range(len(cols)):
        ax.text(j, i, f"{int(Mx[i, j])}\n{100 * Mn[i, j]:.1f}%", ha="center", va="center", fontsize=14,
                color="white" if Mn[i, j] > 0.5 else TXT)
ax.set_xticks(np.arange(-.5, len(cols)), minor=True)
ax.set_yticks(np.arange(-.5, len(CLASES)), minor=True)
ax.grid(which="minor", color="white", lw=3)
ax.tick_params(which="minor", length=0)
guardar(fig, "04_matriz_confusion_limpio.png")

# 05 exactitud por degradacion
DEG_ES = {"ruido_20": "Ruido σ 20", "ruido_35": "Ruido σ 35", "parpadeo": "Parpadeo de luz",
          "desenfoque_3": "Desenfoque σ 3 px", "desenfoque_6": "Desenfoque σ 6 px", "brillo_alto": "Brillo alto (x1.30)",
          "brillo_bajo": "Brillo bajo x0.55 *", "brillo_muy_bajo": "Brillo muy bajo x0.40 *", "deriva_luz": "Deriva de luz lenta (-30%)"}
dg = Dj["exactitud_por_degradacion"]
orden = sorted(dg, key=lambda k: dg[k]["media"])
fig, ax = nueva("Exactitud con imágenes degradadas",
                f"Promedio de 5 escenas por degradación (normal, descentrada, borde, fuera, detenida). Línea: limpio {100 * B['filtrado']['exactitud']:.1f}%")
vals = [100 * dg[k]["media"] for k in orden]
bb = ax.barh([DEG_ES.get(k, k) for k in orden], vals, color=[C_EXT if v < 80 else C_MOD for v in vals])
for r, v, k in zip(bb, vals, orden):
    ax.text(v + 1, r.get_y() + r.get_height() / 2, f"{v:.0f}%  (mín {100 * dg[k]['minimo']:.0f}%)", va="center", fontsize=14, fontweight="bold")
ax.axvline(100 * B["filtrado"]["exactitud"], color=GRIS, ls="--", lw=2)
ax.set_xlim(0, 125)
ax.set_xlabel("Exactitud (%)")
guardar(fig, "05_exactitud_degradaciones.png", NOTA + " *: acierto = estado de movimiento correcto Y aviso de luz baja.")

# 06 modos de falla (set dificil completo)
cnt = Counter()
for e in Dj["escenarios"]:
    for kx, vx in e["errores"].items():
        a_, p_ = kx.split("->")
        cnt[(a_, p_)] += vx
items = sorted(cnt.items(), key=lambda t: t[1])[-10:]
lab = [f"{CL_1[a_]} → {CL_1[p_].lower()}" for (a_, p_), _ in items]
fig, ax = nueva("Cómo falla el detector (set difícil)", "Frames mal clasificados por tipo de error (verdad → estado confirmado), 10 más frecuentes")
bb = ax.barh(lab, [v for _, v in items], color=[C_EXT if p_ in ("otro", "roca_fuera", "roca_en_borde") else C_MOD for (_, p_), _ in items])
for r in bb:
    ax.text(r.get_width() + 1, r.get_y() + r.get_height() / 2, f"{int(r.get_width())}", va="center", fontsize=16, fontweight="bold")
ax.tick_params(axis="y", labelsize=14)
ax.set_xlabel("Frames")
ax.set_xlim(0, max([v for _, v in items] + [1]) * 1.15)
guardar(fig, "06_modos_de_falla.png", NOTA + " Naranjo: alarma falsa de roca o pérdida de las líneas.")

# 07 sensibilidad tamano
br = B["barridos"]
d = br["tamano_roca"]
fig, ax = nueva("Tamaño mínimo de roca detectable",
                f"% de frames con la roca detectada ({d[0]['n_correa']} sobre la correa + {d[0]['n_fondo']} en el fondo por diámetro)")
ax.plot([e["x"] for e in d], [100 * e["tasa_correa"] for e in d], "o-", color=C_MOD, lw=3.5, ms=11, label="Sobre la correa")
ax.plot([e["x"] for e in d], [100 * e["tasa_fondo"] for e in d], "s--", color=C_EXT, lw=2.5, ms=9, label="Caída en el fondo")
ax.axvline(cal["kernel_apertura_mm"], color=GRIS, ls="--", lw=2)
ax.text(cal["kernel_apertura_mm"] - 0.2, 60, f"Apertura {cal['kernel_apertura_mm']:.0f} mm".replace(" ", chr(10), 1), color=GRIS, fontsize=16, fontweight="bold", ha="right")
ax.set_xlabel("Diámetro equivalente de la roca (mm)")
ax.set_ylabel("% de frames")
ax.set_ylim(-4, 106)
ax.legend(frameon=False, loc="lower right")
guardar(fig, "07_sensibilidad_tamano_roca.png")

# 08 sensibilidad margen
d = br["margen_borde"]
fig, ax = nueva("Detección de roca en el borde y fuera de la correa",
                f"Roca de 20 mm a distinta distancia del borde, {d[0]['n']} frames por punto")
xs = [e["x"] for e in d]
ax.axvspan(min(xs) - 1, cal["borde_margen_mm"], color=C_LIMPIO, alpha=0.25, lw=0)
ax.plot(xs, [100 * e["roca_fuera"] for e in d], "s-", color=C_EXT, lw=3, ms=10, label="ROCA_FUERA")
ax.plot(xs, [100 * e["roca_en_borde"] for e in d], "o-", color=C_MOD, lw=3.5, ms=11, label="ROCA_EN_BORDE")
ax.axvline(cal["borde_margen_mm"], color=GRIS, ls="--", lw=2)
ax.text(cal["borde_margen_mm"], 30, f"  Umbral {cal['borde_margen_mm']:.0f} mm", color=GRIS, fontsize=16, fontweight="bold")
ax.axvline(0, color=TXT, lw=1)
ax.text(0, 103, " borde", fontsize=13, color=TXT)
ax.set_xlabel("Margen del punto más exterior de la roca al borde (mm, negativo: sobresale)")
ax.set_ylabel("% de frames")
ax.set_ylim(-4, 110)
ax.set_xlim(min(xs) - 1, max(xs) + 1)
ax.legend(frameon=False, loc="upper right")
guardar(fig, "08_sensibilidad_margen_borde.png", NOTA + " Zona sombreada: la verdad es roca en borde o fuera.")

# 09 sensibilidad desplazamiento de carga
d = br["carga_desplazada"]
fig, ax = nueva("Detección de carga descentrada",
                f"Carga corrida hacia un lado, ventana de 5 s, {d[0]['n']} frames por punto")
ax.plot([e["x"] for e in d], [100 * e["carga_descentrada"] for e in d], "o-", color=C_MOD, lw=3.5, ms=11)
ax.axvline(cal["carga_max_mm"], color=C_EXT, ls="--", lw=2.5)
ax.text(cal["carga_max_mm"], 52, f"  Umbral {cal['carga_max_mm']:.0f} mm", color=C_EXT, fontsize=17, fontweight="bold")
ax.set_xlabel("Desplazamiento de la carga inyectado (mm)")
ax.set_ylabel("% de frames CARGA_DESCENTRADA")
ax.set_ylim(-4, 106)
guardar(fig, "09_sensibilidad_carga_descentrada.png")

# 10 sensibilidad velocidad
d = br["velocidad"]
fig, ax = nueva("Detección de correa detenida", f"Porcentaje de frames clasificados DETENIDA, {d[0]['n']} frames por velocidad")
ax.plot([e["x"] for e in d], [100 * e["detenida"] for e in d], "o-", color=C_MOD, lw=3.5, ms=11)
ax.axvline(cal["umbral_vel_mm_s"], color=C_EXT, ls="--", lw=2.5)
ax.text(cal["umbral_vel_mm_s"], 52, f"  Umbral {cal['umbral_vel_mm_s']:.1f} mm/s", color=C_EXT, fontsize=17, fontweight="bold")
ax.set_xscale("symlog", linthresh=5)
ax.set_xticks([0, 2, 5, 10, 20, 50, 100])
ax.set_xticklabels(["0", "2", "5", "10", "20", "50", "100"])
ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
ax.set_xlim(-0.6, 130)
ax.set_xlabel("Velocidad de la correa (mm/s, escala logarítmica sobre 5)")
ax.set_ylabel("% de frames")
ax.set_ylim(-4, 106)
guardar(fig, "10_sensibilidad_velocidad.png")

# 11 errores de medicion
fig, axs = plt.subplots(1, 3, figsize=(13.33, 7.0))
fig.text(0.01, 0.955, "Error de medición: limpio vs degradado", fontsize=26, fontweight="bold", va="center")
for ax, (clv, titu, unid, fm) in zip(axs, [("error_velocidad_pct", "Velocidad", "%", "{:.1f}"),
                                           ("error_carga_lat_mm", "Centro de la carga", "mm", "{:.1f}"),
                                           ("error_borde_escenas_mm", "Margen al borde", "mm", "{:.1f}")]):
    v1, v2 = B[clv], Dj[clv]
    xs = np.arange(2)
    for j, (src, col, n) in enumerate([(v1, C_LIMPIO, "Limpio"), (v2, C_EXT, "Adversarial")]):
        bb = ax.bar(xs + (j - .5) * 0.38, [val(src["mae"]), val(src["p95_abs"])], 0.35, color=col, label=n)
        for r in bb:
            ax.text(r.get_x() + r.get_width() / 2, r.get_height(), fm.format(r.get_height()), ha="center", va="bottom",
                    fontsize=13, fontweight="bold")
    ax.set_xticks(xs)
    ax.set_xticklabels(["Medio", "Percentil 95"], fontsize=14)
    ax.set_title(f"{titu} ({unid})", fontsize=18, loc="center")
    ax.set_ylim(0, max(val(v2["p95_abs"]), val(v1["p95_abs"]), 1e-3) * 1.2)
axs[0].legend(frameon=False, fontsize=14, loc="upper left")
guardar(fig, "11_errores_medicion.png", NOTA + " Error absoluto frame a frame contra la verdad del simulador.",
        rect=(0, 0.03, 1, 0.92))

# 12 latencia
lat = B["latencia_s"]
cl = [c for c in CLASES if lat[c]["n"]]
fig, ax = nueva("Tiempo de confirmación de un cambio de estado",
                f"Segundos desde el cambio real hasta que el sistema lo confirma (persistencia de {B['condiciones']['persistencia_frames']} frames, 10 fps)")
med = [val(lat[c]["media"]) for c in cl]
bb = ax.bar(range(len(cl)), med, 0.55, color=C_MOD, label="Media")
ax.scatter(range(len(cl)), [val(lat[c]["max"]) for c in cl], color=C_EXT, s=140, zorder=3, label="Máximo")
for r, c in zip(bb, cl):
    t = f"{r.get_height():.2f} s"
    if lat[c]["sin_confirmar"]:
        t += f"\n{lat[c]['sin_confirmar']} sin confirmar"
    ax.text(r.get_x() + r.get_width() / 2, max(r.get_height(), val(lat[c]["max"])) + 0.03, t, ha="center", fontsize=14, fontweight="bold")
ax.set_xticks(range(len(cl)))
ax.set_xticklabels([f"{CL_ES[c]}\n(n={lat[c]['n']})" for c in cl], fontsize=14)
ax.set_ylabel("Segundos")
ax.set_ylim(0, max([val(lat[c]["max"]) for c in cl] + [0.5]) * 1.3)
ax.legend(frameon=False, ncol=2, loc="upper left")
guardar(fig, "12_latencia_confirmacion.png", NOTA + " Medido en 3 secuencias con transiciones.")

# 13 casos frontera
FR_ES = {"margen_4_5_der": "Margen 4.5 mm (borde)", "margen_5_5_izq": "Margen 5.5 mm (borde)",
         "margen_6_5_der": "Margen 6.5 mm (normal)", "margen_7_5_izq": "Margen 7.5 mm (normal)",
         "carga_8_5_der": "Carga a 8.5 mm (normal)", "carga_9_5_izq": "Carga a 9.5 mm (normal)",
         "carga_10_5_der": "Carga a 10.5 mm (descentrada)", "carga_11_5_izq": "Carga a 11.5 mm (descentrada)",
         "chica_borde_12mm": "Roca 12 mm en el borde", "chica_borde_13mm": "Roca 13 mm en el borde",
         "chica_borde_14mm": "Roca 14 mm en el borde", "chica_fuera_12mm": "Roca 12 mm caída fuera",
         "chica_fuera_14mm": "Roca 14 mm caída fuera", "pegadas_centro": "Rocas pegadas al centro",
         "pegadas_borde": "Rocas pegadas en el borde", "cruza_linea_centro": "Roca sobre una línea",
         "cruza_linea_interior": "Roca tocando una línea", "sin_lineas_aislados": "Frames sueltos sin líneas",
         "sin_lineas_rafaga_1s": "1 s sin líneas", "sin_lineas_3s": "3 s sin líneas", "luz_065_fuera": "Luz a 0.65 con roca fuera"}
fr = [e for e in Dj["escenarios"] if e["nivel"] == "frontera"]
fig, ax = nueva("Casos frontera", "Exactitud por escenario cerca de los umbrales y con la regla parcialmente perdida")
nom = [FR_ES.get(e["escenario"], e["escenario"]) for e in fr][::-1]
vals = [100 * e["exactitud"] for e in fr][::-1]
bb = ax.barh(nom, vals, color=[C_EXT if v < 80 else (C_MOD if v < 95 else C_LIMPIO) for v in vals])
for r, v in zip(bb, vals):
    ax.text(v + 1, r.get_y() + r.get_height() / 2, f"{v:.0f}%", va="center", fontsize=12, fontweight="bold")
ax.tick_params(axis="y", labelsize=12)
ax.set_xlim(0, 112)
ax.set_xlabel("Exactitud (%)")
guardar(fig, "13_casos_frontera.png", NOTA + " Celeste 95% o más, azul 80 a 95%, naranjo menos de 80%.")

# limpieza de PNG obsoletos
assert len(GENERADOS) == 13, GENERADOS
for p in glob.glob(os.path.join(OUT, "*.png")):
    if os.path.basename(p) not in GENERADOS:
        os.remove(p)
        print("borrado", os.path.basename(p))
