#!/usr/bin/env python3
"""Analisis offline de carpetas grabadas con grabar.py.

    python3 analizar.py medir    CARPETA [-o medidas.csv] [-c calibracion.json]
    python3 analizar.py calibrar CARPETA_NORMAL [--detenida CARPETA] [-g calibracion.json] -o calibracion.json
    python3 analizar.py evaluar  CARPETA -c calibracion.json [-o estados.csv]

Etiquetas de carpeta (grabar.py): normal, detenida, carga_descentrada, roca_en_borde,
roca_fuera (con sufijos opcionales, p. ej. carga_descentrada_izq). Las carpetas del
simulador traen la verdad por frame en meta.json.

La geometria de la correa (ancho, lineas, laterales) sale de la calibracion (-c en medir y
evaluar; -g en calibrar, que si no se da usa la correa de 80 mm por defecto): no hay medidas
de una correa fijas en este script.
"""
import argparse
import csv
import glob
import json
import os
import sys
from collections import Counter

import cv2
import numpy as np

import deteccion as D


def cargar_carpeta(carpeta, fps=10.0):
    ruta = os.path.join(carpeta, "indice.csv")
    if os.path.exists(ruta):
        with open(ruta) as f:
            return [(float(r["t_s"]), os.path.join(carpeta, r["archivo"])) for r in csv.DictReader(f)]
    arch = sorted(glob.glob(os.path.join(carpeta, "*.jpg")))
    return [(i / fps, p) for i, p in enumerate(arch)]


def cargar_meta(carpeta):
    try:
        with open(os.path.join(carpeta, "meta.json")) as f:
            return json.load(f)
    except OSError:
        return {}


ETIQUETAS = ("normal", "detenida", "carga_descentrada", "roca_en_borde", "roca_fuera")
MAPA = {e.upper(): e for e in ETIQUETAS}   # estado del Clasificador -> etiqueta


def medir_carpeta(carpeta, fps=10.0, calib=None):
    """Medidas de todos los frames de la carpeta. `calib` corrige el brillo con el calibrado."""
    det = D.Detector(calib)
    out = []
    for t, p in cargar_carpeta(carpeta, fps):
        img = cv2.imread(p)
        if img is None:
            continue
        out.append(det.procesar(img, t))
    return out


def cargar_imagenes(carpeta, fps=10.0):
    return [img for img in (cv2.imread(p) for _, p in cargar_carpeta(carpeta, fps)) if img is not None]


def verdad_de(meta, carpeta, n):
    if "etiquetas_frame" in meta:
        return meta["etiquetas_frame"][:n]
    et = meta.get("etiqueta") or os.path.basename(carpeta.rstrip("/\\"))
    for e in sorted(ETIQUETAS, key=len, reverse=True):
        if et.startswith(e):
            return [e] * n
    return None


def resumen_medidas(ms, mm_px):
    v = D._vel_ventana(ms, mm_px, 5)
    v = [x for x in v if x is not None]
    ok = [m for m in ms if m.lineas_ok]
    print(f"frames: {len(ms)}  con lineas: {len(ok)}  "
          f"(medidas en el frame: {sum(1 for m in ok if m.lineas_frame)})")
    if ok:
        print(f"escala: mm/px {np.median([m.mm_px for m in ok]):.3f}  "
              f"centro {np.median([m.centro_px for m in ok]):.1f} px")
        br = [m.brillo for m in ok if m.brillo is not None]
        if br:
            print(f"brillo correa (p{D.BRILLO_PERCENTIL}): mediana {np.median(br):.1f}")
        nr = [m.n_rocas for m in ok]
        print(f"rocas por frame: media {np.mean(nr):.1f}  max {max(nr)}  "
              f"frames con roca fuera: {sum(1 for m in ok if m.n_fuera)}")
        cl = [m.carga_lat_mm for m in ok if m.carga_lat_mm is not None]
        if cl:
            print(f"carga_lat mm: mediana {np.median(cl):+.1f}  min {min(cl):+.1f}  max {max(cl):+.1f}")
        bd = [m.borde_mm for m in ok if m.borde_mm is not None]
        if bd:
            print(f"borde mm: minimo {min(bd):+.1f}  mediana {np.median(bd):+.1f}")
    if v:
        print(f"velocidad mm/s: mediana {np.median(v):.1f}  min {min(v):.1f}  max {max(v):.1f}")
    resp = [m.resp for m in ms if m.resp == m.resp]
    if resp:
        print(f"respuesta phaseCorrelate: mediana {np.median(resp):.2f}  min {min(resp):.2f}")


def escribir_csv(ruta, filas, campos):
    with open(ruta, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(filas)


def _geometria_de(ruta):
    """GeometriaCorrea del calibracion.json dado (o la por defecto si no se da)."""
    return D.Calibracion.cargar(ruta).geometria if ruta else D.GEOMETRIA_DEFECTO


def cmd_medir(a):
    c = D.Calibracion.cargar(a.c) if a.c else None
    ms = medir_carpeta(a.carpeta, a.fps, c)
    mm = a.mm_px if a.mm_px else (c.mm_por_px if c else D.Calibracion().mm_por_px)
    resumen_medidas(ms, mm)
    if a.o:
        campos = [k for k in D.Medida().__dict__ if k not in ("rocas", "lineas")]
        escribir_csv(a.o, [{k: getattr(m, k) for k in campos} for m in ms], campos)


def cmd_calibrar(a):
    geo = _geometria_de(a.g)
    base = D.Calibracion(geometria=geo)        # el detector mide con la geometria de la correa
    normal = medir_carpeta(a.carpeta, a.fps, base)
    det = medir_carpeta(a.detenida, a.fps, base) if a.detenida else None
    c = D.calibrar(normal, det, imagenes=cargar_imagenes(a.carpeta, a.fps), geometria=geo)
    c.guardar(a.o)
    print(json.dumps(c.a_dict(), indent=2))
    print(f"Guardado en {a.o}")


def cmd_evaluar(a):
    c = D.Calibracion.cargar(a.c)
    ms = medir_carpeta(a.carpeta, a.fps, c)
    clf = D.Clasificador(c, persist=a.persist)
    infos = [clf.actualizar(m) for m in ms]
    resumen_medidas(ms, c.mm_por_px)
    cont = Counter(i["estado"] for i in infos)
    print("estados confirmados:", dict(cont))
    meta = cargar_meta(a.carpeta)
    ver = verdad_de(meta, a.carpeta, len(infos))
    if ver:
        mapa = MAPA
        # se ignoran los primeros frames y los cercanos a un cambio de verdad
        cambios = [i for i in range(1, len(ver)) if ver[i] != ver[i - 1]]
        tol = a.tolerancia
        valid = [i for i in range(a.saltar, len(ver))
                 if all(abs(i - c_) > tol for c_ in cambios)]
        aciertos = sum(1 for i in valid if mapa.get(infos[i]["estado"]) == ver[i])
        print(f"precision (sin {a.saltar} iniciales y +-{tol} frames de cambios): "
              f"{aciertos}/{len(valid)} = {100 * aciertos / max(1, len(valid)):.1f}%")
        fallos = Counter((ver[i], infos[i]["estado"]) for i in valid
                         if mapa.get(infos[i]["estado"]) != ver[i])
        if fallos:
            print("errores (verdad, estado):", dict(fallos))
    if a.o:
        escribir_csv(a.o, infos, list(infos[0].keys()))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument("--fps", type=float, default=10.0, help="si la carpeta no tiene indice.csv")
    p = sub.add_parser("medir", parents=[comun])
    p.add_argument("carpeta")
    p.add_argument("-o")
    p.add_argument("-c", help="calibracion.json (geometria y escala); sin el, la correa de 80 mm por defecto")
    p.add_argument("--mm-px", type=float, default=None, help="escala para la velocidad (por defecto la de la calibracion)")
    p.set_defaults(f=cmd_medir)
    p = sub.add_parser("calibrar", parents=[comun])
    p.add_argument("carpeta")
    p.add_argument("--detenida")
    p.add_argument("-o", default="calibracion.json")
    p.add_argument("-g", help="calibracion.json de cuya geometria partir (por defecto la correa de 80 mm)")
    p.set_defaults(f=cmd_calibrar)
    p = sub.add_parser("evaluar", parents=[comun])
    p.add_argument("carpeta")
    p.add_argument("-c", required=True)
    p.add_argument("-o")
    p.add_argument("--persist", type=int, default=3)
    p.add_argument("--saltar", type=int, default=8)
    p.add_argument("--tolerancia", type=int, default=8)
    p.set_defaults(f=cmd_evaluar)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
