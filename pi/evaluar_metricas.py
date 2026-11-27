#!/usr/bin/env python3
"""Metricas del sistema de deteccion de carga (precision, recall, F1, matriz de confusion,
sensibilidad, errores de medicion y latencia).

El detector es de vision clasica (no se entrena): se CALIBRA con una grabacion de la correa
vacia en marcha y otra detenida, y se EVALUA sobre escenas distintas (otras velocidades,
fondos, cargas y posiciones de rocas). Todavia no hay correa real: los datos vienen del
simulador (simulador.py, correa manual de 80 mm, frames de 1080x1440 a 0.13 mm/px, 10 fps).

    python3 evaluar_metricas.py generar [--dir D] [--procesos N]   # reanudable
    python3 evaluar_metricas.py evaluar [--dir D] [--salida docs/metricas] [--kernel MM]

--kernel cambia kernel_apertura_mm de la calibracion solo para la evaluacion (el detector usa
8 mm por defecto); los mismos frames sirven para comparar 8 y 10 mm.

Clases: normal, detenida, carga_descentrada, roca_en_borde, roca_fuera. La verdad por frame
sale de meta.json (etiquetas_frame y verdad_frame) y se compara con el estado CONFIRMADO del
Clasificador (persistencia de 3 frames; DETENIDA exige 2 s, 20 frames). Un estado confirmado
fuera de las clases (CALIBRANDO, SIN_LINEAS) cuenta como "otro".

Ventana de transicion excluida (metrica "filtrado"): los primeros SALTAR = 8 frames de cada
escenario (llenado de la ventana de velocidad y de la persistencia) y los frames a menos de
TOL = 8 frames (0.8 s) de cada cambio de la verdad. La metrica "estricto" solo excluye los
primeros frames. Si la grabacion parte con la correa detenida, la verdad "detenida" del
simulador es la confirmada (tras 2 s bajo el umbral): en esos 2 s la verdad dice "normal" y
el detector todavia esta en CALIBRANDO, asi que ninguno de los dos esta definido. Por eso en
esas grabaciones se omiten los primeros SALTAR_DETENIDA = 24 frames (20 de persistencia mas 4
de llenado de la ventana de velocidad) en lugar de 8. No se toca el detector.

Velocidad: la verdad de cada frame es el promedio de la velocidad real en los 5 intervalos
que mira el detector (su ventana de velocidad), no la velocidad instantanea; con velocidad
constante son lo mismo y con la manivela evita contar como error la variacion real.

Los frames se generan fuera del repo (por defecto en el directorio temporal del sistema).
"""
import argparse
import csv
import json
import math
import os
import sys
import tempfile
import time
from collections import Counter
from multiprocessing import Pool

import cv2
import numpy as np

import deteccion as D
import simulador as S
import analizar as A

CLASES = ["normal", "detenida", "carga_descentrada", "roca_en_borde", "roca_fuera"]
MAPA = {c.upper(): c for c in CLASES}
SALTAR, TOL, PERSIST, FPS = 8, 8, 3, 10.0
SALTAR_DETENIDA = 24                        # frames omitidos si la grabacion parte detenida (ver docstring)
VENTANA_VEL = 5                             # ventana de velocidad del detector (frames)
GEO = S.GEO                                 # geometria de la correa (80 mm)
MEDIO_ALTO_MM = S.H * S.MM_PX / 2           # media altura de la imagen en mm (93.6)
BASE = os.path.join(tempfile.gettempdir(), "rockU_sint_metricas")
SALIDA = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "metricas"))

# barridos de un solo frame (sin carpeta): tamanos y margenes
TAMANOS_MM = [6, 7, 8, 9, 10, 11, 12, 13, 14, 16, 18, 20, 25]
N_TAM_CORREA, N_TAM_FONDO = 30, 10
MARGENES_MM = [-15, -10, -5, -2, 0, 2, 3, 4, 5, 5.5, 6, 6.5, 7, 8, 10, 12, 15, 20, 25]
N_MARGEN = 16
CARGAS_MM = [0, 4, 6, 8, 9, 10, 11, 12, 14, 16, 18, 20]
VELOCIDADES = [0, 5, 10, 12, 14, 16, 18, 20, 30, 50, 100, 150]
DUR_BVEL, IDX_BVEL = 6, 30                  # 6 s por velocidad; se cuentan desde el frame 30 (DETENIDA exige 2 s)


# ---------------------------------------------------------------------------
# Cargas de rocas (helpers compartidos con evaluar_dificil.py)
# ---------------------------------------------------------------------------
def _vmax(vel):
    """Velocidad maxima (mm/s) de un numero o de un arreglo por frame."""
    return float(np.max(vel)) if not np.isscalar(vel) else float(vel)


def centrada(seed, vel, dur):
    """Carga normal: rocas de 12 a 25 mm repartidas en +-14 mm del centro (la roca mas grande
    queda a mas de 8 mm del borde de la correa de 80 mm)."""
    return S.carga(seed, largo_mm=_vmax(vel) * dur + 700, y0_mm=-300, x_mm=0, x_std=6,
                   x_lim=(-14, 14), d_mm=(12, 25))


def descentrada(seed, vel, dur, lado, off=16.0, std=3.0, lim=3.0, d_mm=(12, 18)):
    """Carga corrida `off` mm hacia `lado` (+1 derecha, -1 izquierda); el umbral es 10 mm."""
    return S.carga(seed, largo_mm=_vmax(vel) * dur + 700, y0_mm=-300, x_mm=off * lado, x_std=std,
                   x_lim=sorted(((off - lim) * lado, (off + lim) * lado)), d_mm=d_mm)


def en_borde(seed, vel, dur, lado, margen=3.0, con_carga=True):
    """Rocas cada ~150 mm con su punto exterior a `margen` mm del borde (umbral de 6 mm; un
    margen negativo es una roca que sobresale con el centro todavia dentro), mas carga centrada."""
    borde = a_margen(seed + 100, vel, dur, margen, lado, d_mm=(14, 20))
    return borde + (centrada(seed, vel, dur) if con_carga else [])


def caida(x=57.0, y=40, d=20):
    """Roca quieta sobre el fondo, fuera de la correa (la imagen llega a +-70 mm)."""
    return [S.RocaSim(x_mm=x, y_mm=y, d_mm=d, fija=True, gris=55, forma=77)]


def x_para_margen(r, margen, lado):
    """Centro en x que deja el punto mas exterior de la roca a `margen` mm del borde."""
    p = r.poligono()
    medio = GEO.medio_mm
    return medio - margen - p[:, 0].max() if lado > 0 else margen - medio - p[:, 0].min()


def a_margen(seed, vel, dur, margen, lado, d_mm=(14, 20), paso=150.0):
    """Rocas cada ~paso mm con su punto exterior exactamente a `margen` mm del borde."""
    rs = S.carga(seed, largo_mm=_vmax(vel) * dur + 700, y0_mm=-300, paso_mm=paso, x_mm=0, x_std=0, d_mm=d_mm)
    for r in rs:
        r.x_mm = float(x_para_margen(r, margen, lado))
        r.fija = abs(r.x_mm) > GEO.medio_mm
    return rs


def manivela(seed, dur, vel=(40.0, 150.0), paradas=()):
    """Velocidad por frame de una correa movida con manivela (simulador.perfil_manivela)."""
    return S.perfil_manivela(dur, FPS, seed=seed, vel_mm_s=vel, paradas=paradas)


# ---------------------------------------------------------------------------
# Escenarios
# ---------------------------------------------------------------------------
def especificaciones():
    """nombre: dict(g=grupo, segs=segmentos de simulador.generar, esc=semilla de Escena,
    seed=semilla de ruido, kw=argumentos extra de generar, x=valor del barrido,
    esc_kw=argumentos extra de Escena)."""
    E = {}

    def add(n, g, segs, esc=1, kw=None, x=None, esc_kw=None):
        E[n] = dict(g=g, segs=segs, esc=esc, seed=100 + len(E), kw=kw or {}, x=x, esc_kw=esc_kw or {})

    add("cal_normal", "cal", [(6, 100)])
    add("cal_detenida", "cal", [(6, 0)])
    # normal (la manivela da 4 a 15 cm/s)
    for k, v in enumerate([40, 100, 150]):
        add(f"normal_vacia_{v}", "normal", [(6, v)], esc=1 + k)
    for k, v in enumerate([40, 100, 130, 150]):
        add(f"normal_carga_{v}", "normal", [(6, v, centrada(10 + k, v, 6))], esc=1 + k % 3)
    add("normal_carga_jitter", "normal", [(6, 100, centrada(14, 100, 6))], esc=2, kw=dict(jitter_t=0.03))
    add("normal_carga_exp5ms", "normal", [(6, 100, centrada(15, 100, 6))], esc=3, kw=dict(exp_s=0.005))
    add("normal_vacia_marcas_regulares", "normal", [(6, 100)], esc=2, esc_kw=dict(marcas="regular"))
    add("normal_vacia_marcas_anchas", "normal", [(6, 100)], esc=3, esc_kw=dict(ancho_marca_mm=12.0))
    # velocidad variable con manivela (40 a 150 mm/s, ondulacion por vuelta, paradas cortas)
    vm = manivela(1, 10)
    add("manivela_vacia", "manivela", [dict(dur=10, vel=vm, rocas=[])], esc=1)
    vm = manivela(2, 10)
    add("manivela_carga", "manivela", [dict(dur=10, vel=vm, rocas=centrada(90, vm, 10))], esc=2)
    vm = manivela(3, 10, vel=(40.0, 70.0))
    add("manivela_lenta_carga", "manivela", [dict(dur=10, vel=vm, rocas=centrada(91, vm, 10))], esc=3)
    vm = manivela(4, 10, vel=(100.0, 150.0))
    add("manivela_rapida_carga", "manivela", [dict(dur=10, vel=vm, rocas=centrada(92, vm, 10))], esc=1)
    vm = manivela(5, 12, paradas=[(3.0, 1.0), (6.0, 1.5), (9.0, 0.8)])
    add("manivela_paradas_cortas", "manivela", [dict(dur=12, vel=vm, rocas=centrada(93, vm, 12))], esc=2)
    vm = manivela(6, 12, paradas=[(4.0, 3.5)])
    add("manivela_parada_larga", "manivela", [dict(dur=12, vel=vm, rocas=centrada(94, vm, 12))], esc=3)
    vm = manivela(7, 10)
    add("manivela_descentrada", "manivela", [dict(dur=10, vel=vm, rocas=descentrada(95, vm, 10, 1))], esc=1)
    vm = manivela(8, 10)
    add("manivela_borde", "manivela", [dict(dur=10, vel=vm, rocas=en_borde(96, vm, 10, -1))], esc=2)
    vm = manivela(9, 10)
    add("manivela_fuera", "manivela", [dict(dur=10, vel=vm, rocas=centrada(97, vm, 10) + caida(57))], esc=3)
    # detenida
    add("detenida_vacia_e2", "detenida", [(6, 0)], esc=2)
    add("detenida_vacia_e3", "detenida", [(6, 0)], esc=3)
    add("detenida_carga_a", "detenida", [(6, 0, centrada(20, 0, 6))], esc=1)
    add("detenida_carga_b", "detenida", [(6, 0, centrada(21, 0, 6))], esc=2)
    # carga descentrada
    for k, (v, lado) in enumerate([(100, 1), (100, -1), (60, 1), (150, -1)]):
        add(f"descentrada_{'der' if lado > 0 else 'izq'}_{v}", "carga_descentrada",
            [(7, v, descentrada(30 + k, v, 7, lado))], esc=1 + k % 3)
    # roca en borde (margen de 3 mm, bajo el umbral de 6 mm) y roca que sobresale con el centro dentro
    for k, (mg, lado) in enumerate([(3, 1), (3, -1), (-3, 1), (-3, -1)]):
        n = ("borde" if mg > 0 else "sobresale") + ("_der" if lado > 0 else "_izq")
        add(f"en_{n}", "roca_en_borde", [(6, 100, en_borde(40 + k, 100, 6, lado, margen=mg))], esc=1 + k % 3)
    # roca fuera (caida sobre el fondo); la ultima con la correa detenida (prioridad)
    add("fuera_der", "roca_fuera", [(6, 100, centrada(50, 100, 6) + caida(57))], esc=1)
    add("fuera_izq", "roca_fuera", [(6, 100, centrada(51, 100, 6) + caida(-60, d=18))], esc=2)
    add("fuera_detenida", "roca_fuera", [(6, 0, centrada(52, 0, 6) + caida(58, y=-60))], esc=3)
    # transiciones (latencia de confirmacion por clase)
    v = 100
    add("trans_a", "transicion", [(3, v), (4, v, centrada(60, v, 4)), (4, 0, centrada(61, 0, 4)),
                                  (7, v, descentrada(62, v, 7, 1)), (4, v, en_borde(63, v, 4, 1)),
                                  (5, v, centrada(64, v, 5)), (4, v, centrada(65, v, 4) + caida(-58)),
                                  (4, v, centrada(66, v, 4))], esc=1)
    v = 130
    add("trans_b", "transicion", [(4, v, centrada(70, v, 4)), (4, v, centrada(71, v, 4) + caida(57)),
                                  (4, v, centrada(72, v, 4)), (7, v, descentrada(73, v, 7, -1)),
                                  (4, v, en_borde(74, v, 4, -1)), (4, 0, centrada(75, 0, 4)),
                                  (4, v, centrada(76, v, 4))], esc=2)
    v = 80
    add("trans_c", "transicion", [(4, v, centrada(80, v, 4)), (4, v, en_borde(81, v, 4, -1, margen=-3)),
                                  (4, v, centrada(82, v, 4)), (4, 0), (4, v, centrada(83, v, 4) + caida(60, d=18)),
                                  (7, v, descentrada(84, v, 7, 1)), (4, v, centrada(85, v, 4))], esc=3)
    # barrido de desplazamiento de carga (ventana de 5 s): rocas con +-2.5 mm alrededor del desplazamiento
    for k, off in enumerate(CARGAS_MM):
        lado = 1 if k % 2 == 0 else -1
        add(f"bcarga_{off}", "barrido_carga",
            [(4, 100, descentrada(200 + k, 100, 4, lado, off=off, std=1.5, lim=2.5, d_mm=(12, 16)))],
            esc=1 + k % 3, x=off)
    # barrido de velocidad con carga centrada liviana
    for k, vv in enumerate(VELOCIDADES):
        add(f"bvel_{vv}", "barrido_vel", [(DUR_BVEL, vv, centrada(300 + k, vv, DUR_BVEL))], esc=1 + k % 3, x=vv)
    return E


def n_frames(spec):
    return sum(int(round((s["dur"] if isinstance(s, dict) else s[0]) * FPS)) for s in spec["segs"])


_ESC = {}


def escena(seed, **kw):
    clave = (seed, tuple(sorted(kw.items())))
    if clave not in _ESC:
        _ESC[clave] = S.Escena(seed=seed, **kw)
    return _ESC[clave]


def _gen(args):
    nombre, spec, base = args
    S.generar(os.path.join(base, nombre), spec["segs"], nombre,
              escena=escena(spec["esc"], **spec.get("esc_kw", {})), seed=spec["seed"], **spec["kw"])
    return nombre


def generar_todo(E, base, procesos, gen=_gen):
    pend = [(n, s, base) for n, s in E.items() if not os.path.exists(os.path.join(base, n, "meta.json"))]
    pend.sort(key=lambda t: -n_frames(t[1]))       # los largos primero
    tot = sum(n_frames(s) for _, s, _ in pend)
    print(f"pendientes: {len(pend)} de {len(E)} escenarios ({tot} frames)", flush=True)
    t0 = time.time()
    with Pool(procesos) as p:
        for n in p.imap_unordered(gen, pend):
            print("ok", n, f"{time.time() - t0:.0f}s", flush=True)


def cmd_generar(a):
    generar_todo(especificaciones(), a.dir, a.procesos)


# ---------------------------------------------------------------------------
# Evaluacion de carpetas
# ---------------------------------------------------------------------------
def _eval(args):
    """Corre Detector y Clasificador sobre una carpeta; devuelve datos livianos por frame."""
    carpeta, cal_d = args
    cal = D.Calibracion(**cal_d)
    ms = A.medir_carpeta(carpeta, FPS, cal)
    clf = D.Clasificador(cal, persist=PERSIST)
    out = []
    for m in ms:
        i = clf.actualizar(m)
        out.append(dict(estado=i["estado"], crudo=i["crudo"], vel=i["vel_mm_s"], carga_lat=m.carga_lat_mm,
                        borde=m.borde_mm, n_rocas=m.n_rocas, n_fuera=m.n_fuera, lineas_ok=m.lineas_ok,
                        lineas_frame=m.lineas_frame, luz_baja=bool(i["luz_baja"]),
                        luz_rel=None if i["luz_rel"] != i["luz_rel"] else float(i["luz_rel"])))
    meta = A.cargar_meta(carpeta)
    return carpeta, out, meta


def evaluar_carpetas(nombres, base, cal, procesos):
    with Pool(procesos) as p:
        res = p.map(_eval, [(os.path.join(base, n), cal.a_dict()) for n in nombres])
    return {os.path.basename(c): (fr, meta) for c, fr, meta in res}


def calibrar(base, kernel=None):
    """Calibracion con cal_normal y cal_detenida de `base`. kernel: kernel_apertura_mm a usar
    en la evaluacion (None: el valor por defecto del detector). La calibracion no lo mide."""
    normal = A.medir_carpeta(os.path.join(base, "cal_normal"), FPS)
    det = A.medir_carpeta(os.path.join(base, "cal_detenida"), FPS)
    cal = D.calibrar(normal, det)
    if kernel is not None:
        cal.kernel_apertura_mm = float(kernel)
    return cal


def pred_de(fr):
    return [MAPA.get(f["estado"], "otro") for f in fr]


def cambios_de(ver):
    return [i for i in range(1, len(ver)) if ver[i] != ver[i - 1]]


def limites_segmento(spec):
    """Indices de frame donde empieza cada segmento (salvo el primero). En el simulador las
    rocas de un segmento aparecen y desaparecen de golpe en ese frame: es un artefacto de la
    simulacion (salto de la escena) que no existe en una correa real."""
    out, k = [], 0
    for sg in spec["segs"][:-1]:
        k += int(round((sg["dur"] if isinstance(sg, dict) else sg[0]) * FPS))
        out.append(k)
    return out


def saltar_de(meta):
    """Frames iniciales que se omiten: SALTAR_DETENIDA si la grabacion parte con la correa
    detenida (la verdad confirmada tarda 2 s y el detector esta en CALIBRANDO), si no SALTAR."""
    vf = meta.get("verdad_frame") or []
    return SALTAR_DETENIDA if vf and abs(vf[0]["vel_mm_s"]) < D.Calibracion.umbral_vel_mm_s else SALTAR


def vel_verdad_ventana(vf, i):
    """Verdad de velocidad del frame i para comparar con el detector: promedio de la velocidad
    real en los VENTANA_VEL intervalos de su ventana (el avance entre los frames j-1 y j es
    vel[j-1] * dt). None si no hay intervalos."""
    a = max(0, i - VENTANA_VEL)
    v = [abs(vf[j]["vel_mm_s"]) for j in range(a, i)]
    return float(np.mean(v)) if v else None


def validos(ver, saltar=SALTAR, tol=TOL, extra=()):
    cam = cambios_de(ver) + list(extra)
    return [i for i in range(saltar, len(ver)) if all(abs(i - c) > tol for c in cam)]


def prf(conf):
    """Precision, recall y F1 por clase; 'otro' predicho cuenta como falso negativo."""
    out = {}
    for c in CLASES:
        tp = conf[c][c]
        fp = sum(conf[o][c] for o in CLASES if o != c)
        fn = sum(conf[c][p] for p in CLASES + ["otro"] if p != c)
        p_ = tp / (tp + fp) if tp + fp else None
        r_ = tp / (tp + fn) if tp + fn else None
        f = 2 * p_ * r_ / (p_ + r_) if p_ is not None and r_ is not None and p_ + r_ else (
            0.0 if p_ is not None or r_ is not None else None)
        out[c] = dict(precision=p_, recall=r_, f1=f, soporte=tp + fn, predichos=tp + fp)
    return out


def resumen_conf(conf):
    m = prf(conf)
    tot = sum(sum(conf[c].values()) for c in CLASES)
    ok = sum(conf[c][c] for c in CLASES)
    f1s = [m[c]["f1"] for c in CLASES if m[c]["f1"] is not None and m[c]["soporte"]]
    return dict(exactitud=ok / tot if tot else None, frames=tot, macro_f1=float(np.mean(f1s)) if f1s else None,
                clases=m, confusion={c: {p: conf[c][p] for p in CLASES + ["otro"]} for c in CLASES})


def stats(x):
    x = np.asarray([v for v in x if v is not None], float)
    if not len(x):
        return dict(n=0, sesgo=None, mae=None, p95_abs=None, max_abs=None)
    return dict(n=int(len(x)), sesgo=float(np.mean(x)), mae=float(np.mean(np.abs(x))),
                p95_abs=float(np.percentile(np.abs(x), 95)), max_abs=float(np.max(np.abs(x))))


def errores_medicion(fr, meta, val, usar_vel=True):
    """Errores frame a frame contra la verdad del simulador, en los frames validos:
    velocidad (%) contra el promedio de la ventana del detector si es > 0, carga_lat (mm) si ambas existen, borde (mm) si el
    detector ve tantas rocas como la verdad y todas estan enteras dentro de la imagen."""
    vf = meta["verdad_frame"]
    ev, ec, eb = [], [], []
    for i in val:
        f, v = fr[i], vf[i]
        vv = vel_verdad_ventana(vf, i) if usar_vel else None
        if vv and f["vel"] is not None:
            ev.append(100 * (f["vel"] - vv) / vv)
        if f["carga_lat"] is not None and v["carga_lat_mm"] is not None:
            ec.append(f["carga_lat"] - v["carga_lat_mm"])
        rv = v["rocas"]
        if rv and f["borde"] is not None and f["n_rocas"] == len(rv) and \
                all(abs(r["y_mm"]) < MEDIO_ALTO_MM - r["d_mm"] for r in rv):
            eb.append(f["borde"] - min(r["margen_mm"] for r in rv))
    return ev, ec, eb


def latencias(fr, ver, lats):
    """Para cada cambio de la verdad hacia la clase k: segundos hasta que el estado confirmado
    es k, buscando hasta el siguiente cambio. 0 si ya estaba confirmado; None si no llega."""
    pred = pred_de(fr)
    cam = cambios_de(ver)
    for j, c in enumerate(cam):
        fin = cam[j + 1] if j + 1 < len(cam) else len(ver)
        k = ver[c]
        hit = next((t for t in range(c, fin) if pred[t] == k), None)
        lats.setdefault(k, []).append(None if hit is None else (hit - c) / FPS)


# ---------------------------------------------------------------------------
# Barridos de un solo frame
# ---------------------------------------------------------------------------
def _frame(esc_seed, rocas, rng, vel=100.0):
    jpg = escena(esc_seed).render(0.0, vel, 0.03, rng, rocas=rocas)
    return cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)


def _tarea_tamano(args):
    d, k, cal_d = args
    rng = np.random.default_rng(10000 * d + k)
    if k < N_TAM_CORREA:
        x, fija = [-20, -10, 0, 10, 20][k % 5], False
    else:
        x, fija = [57, -57, 60, -60][k % 4], True
    r = S.RocaSim(x_mm=x, y_mm=float(rng.uniform(-60, 60)), d_mm=d, fija=fija,
                  gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30)))
    m = D.Detector(D.Calibracion(**cal_d)).procesar(_frame(1 + k % 3, [r], rng), 0.0)
    return d, fija, any(abs(rr.x_mm - x) < max(8.0, d / 2) for rr in m.rocas)


def _tarea_margen(args):
    mg, k, cal_d = args
    rng = np.random.default_rng(20000 + int(round(10 * (mg + 50))) * 10 + k)
    lado = 1 if k % 2 == 0 else -1
    r = S.RocaSim(x_mm=0, y_mm=float(rng.uniform(-60, 60)), d_mm=20.0, gris=float(rng.uniform(40, 80)),
                  forma=int(rng.integers(1 << 30)))
    r.x_mm = float(x_para_margen(r, mg, lado))
    r.fija = abs(r.x_mm) > GEO.medio_mm
    esc = 1 + k % 3
    vis = escena(esc).rocas_visibles([r], 0.0)
    m = D.Detector(D.Calibracion(**cal_d)).procesar(_frame(esc, [r], rng), 0.0)
    cal = D.Calibracion(**cal_d)
    # regla del Clasificador para las dos alarmas instantaneas
    fuera = m.n_fuera > 0
    borde = (not fuera) and m.borde_mm is not None and m.borde_mm < cal.borde_margen_mm
    verdad = "roca_fuera" if vis[0]["fuera"] else ("roca_en_borde" if vis[0]["margen_mm"] < cal.borde_margen_mm
                                                   else "normal")
    return mg, fuera, borde, m.borde_mm, vis[0]["margen_mm"], verdad


def barridos_frame(cal, procesos):
    cd = cal.a_dict()
    with Pool(procesos) as p:
        rt = p.map(_tarea_tamano, [(d, k, cd) for d in TAMANOS_MM for k in range(N_TAM_CORREA + N_TAM_FONDO)])
        rm = p.map(_tarea_margen, [(mg, k, cd) for mg in MARGENES_MM for k in range(N_MARGEN)])
    tam = []
    for d in TAMANOS_MM:
        c = [h for dd, f, h in rt if dd == d and not f]
        fo = [h for dd, f, h in rt if dd == d and f]
        tam.append(dict(x=d, tasa=float(np.mean(c + fo)), tasa_correa=float(np.mean(c)),
                        tasa_fondo=float(np.mean(fo)), n=len(c) + len(fo), n_correa=len(c), n_fondo=len(fo)))
    mar, eb, eb_lin = [], [], []
    for mg in MARGENES_MM:
        f = [t for t in rm if t[0] == mg]
        err = [t[3] - t[4] for t in f if t[3] is not None]
        (eb_lin if toca_linea(mg) else eb).extend(err)
        mar.append(dict(x=mg, roca_fuera=float(np.mean([t[1] for t in f])),
                        roca_en_borde=float(np.mean([t[2] for t in f])),
                        sin_alarma=float(np.mean([not (t[1] or t[2]) for t in f])),
                        verdad=Counter(t[5] for t in f).most_common(1)[0][0], n=len(f),
                        detectada=float(np.mean([t[3] is not None for t in f])),
                        error_borde_mm=float(np.mean(err)) if err else None))
    return tam, mar, eb, eb_lin


def toca_linea(margen):
    """True si el punto exterior de la roca cae sobre la linea de referencia (a 6 a 12 mm del borde)."""
    ini = GEO.borde_a_centro_linea_mm - GEO.ancho_linea_mm / 2
    return ini <= margen < ini + GEO.ancho_linea_mm


HIST_PASOS = list(np.arange(12.0, 2.99, -0.5))       # margen bajando de 12 a 3 mm y luego subiendo
N_HIST = 4


def _tarea_histeresis(args):
    """Una roca de 20 mm quieta que se acerca al borde y se aleja de nuevo (un frame por paso
    de 0.5 mm, mismo Detector y Clasificador). Devuelve el margen real al que se enciende
    ROCA_EN_BORDE al bajar y al que se apaga al subir."""
    k, cal_d = args
    cal = D.Calibracion(**cal_d)
    rng = np.random.default_rng(30000 + k)
    lado = 1 if k % 2 == 0 else -1
    r = S.RocaSim(x_mm=0, y_mm=0.0, d_mm=20.0, gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30)))
    esc = 1 + k % 3
    det, clf = D.Detector(cal), D.Clasificador(cal, persist=1)
    seq = HIST_PASOS + HIST_PASOS[::-1][1:]
    encendido = apagado = None
    on_prev = False
    for j, mg in enumerate(seq):
        r.x_mm = float(x_para_margen(r, mg, lado))
        info = clf.actualizar(det.procesar(_frame(esc, [r], rng, vel=0.0), j / FPS))
        on = info["crudo"] == "ROCA_EN_BORDE"
        bajando = j < len(HIST_PASOS)
        if on and not on_prev and bajando and encendido is None:
            encendido = float(mg)
        if on_prev and not on and not bajando and apagado is None:
            apagado = float(mg)
        on_prev = on
    return encendido, apagado


def barrido_histeresis(cal, procesos):
    with Pool(procesos) as p:
        r = p.map(_tarea_histeresis, [(k, cal.a_dict()) for k in range(N_HIST)])
    enc = [a for a, _ in r if a is not None]
    apa = [b for _, b in r if b is not None]
    return dict(n=N_HIST, paso_mm=0.5, rango_mm=[3.0, 12.0],
                margen_encendido_mm=enc, margen_apagado_mm=apa,
                encendido_medio_mm=float(np.mean(enc)) if enc else None,
                apagado_medio_mm=float(np.mean(apa)) if apa else None,
                umbral_mm=cal.borde_margen_mm, histeresis_mm=cal.borde_histeresis_mm)


def tamano_minimo(tam):
    """Menor diametro desde el cual TODOS los tamanos mayores tienen tasa >= umbral."""
    out = {}
    for clave, u in (("100pct", 1.0), ("95pct", 0.95), ("50pct", 0.5)):
        ok = None
        for d in reversed(tam):
            if d["tasa"] >= u:
                ok = d["x"]
            else:
                break
        out[clave] = ok
    return out


# ---------------------------------------------------------------------------
def cmd_evaluar(a):
    E = especificaciones()
    faltan = [n for n in E if not os.path.exists(os.path.join(a.dir, n, "meta.json"))]
    if faltan:
        sys.exit(f"faltan escenarios ({len(faltan)}); corre 'generar' de nuevo")
    t0 = time.time()
    cal = calibrar(a.dir, a.kernel)
    print("calibracion:", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in cal.a_dict().items()}, flush=True)
    nombres = [n for n, s in E.items() if s["g"] != "cal"]
    R = evaluar_carpetas(nombres, a.dir, cal, a.procesos)
    print(f"carpetas evaluadas en {time.time() - t0:.0f}s", flush=True)
    conf_f = {c: Counter() for c in CLASES}
    conf_s = {c: Counter() for c in CLASES}
    filas, ev, ec, eb_esc, lats = [], [], [], [], {}
    vacia = dict(escenarios=0, frames=0, frames_con_roca=0, escenarios_con_roca=[])
    barr = {"carga_desplazada": [], "velocidad": []}
    for n in nombres:
        s = E[n]
        fr, meta = R[n]
        ver = meta["etiquetas_frame"][:len(fr)]
        pred = pred_de(fr)
        if s["g"] == "barrido_carga":
            idx = range(20, len(fr))              # 2 s: ventana de carga con varias rocas
            cl = [meta["verdad_frame"][i]["carga_lat_mm"] for i in idx if meta["verdad_frame"][i]["carga_lat_mm"] is not None]
            barr["carga_desplazada"].append(dict(x=s["x"], carga_descentrada=float(np.mean([pred[i] == "carga_descentrada" for i in idx])),
                                              carga_lat_verdad_mm=float(np.mean(np.abs(cl))) if cl else None,
                                              n=len(idx)))
            _, e2, _ = errores_medicion(fr, meta, list(idx), usar_vel=False)
            ec += e2
            continue
        if s["g"] == "barrido_vel":
            idx = range(IDX_BVEL, len(fr))
            barr["velocidad"].append(dict(x=s["x"], detenida=float(np.mean([pred[i] == "detenida" for i in idx])),
                                          n=len(idx)))
            continue
        skip = saltar_de(meta)
        val = validos(ver, saltar=skip, extra=limites_segmento(s))
        for i in val:
            conf_f[ver[i]][pred[i]] += 1
        for i in range(skip, len(ver)):
            conf_s[ver[i]][pred[i]] += 1
        err = Counter((ver[i], pred[i]) for i in val if pred[i] != ver[i])
        acc = 1 - sum(err.values()) / len(val) if val else None
        e1, e2, e3 = errores_medicion(fr, meta, val)
        ev += e1
        ec += e2
        eb_esc += e3
        if s["g"] in ("transicion", "manivela"):
            latencias(fr, ver, lats)
        if "vacia" in n:
            fc = sum(f["n_rocas"] > 0 for f in fr)
            vacia["escenarios"] += 1
            vacia["frames"] += len(fr)
            vacia["frames_con_roca"] += fc
            if fc:
                vacia["escenarios_con_roca"].append(n)
        filas.append(dict(escenario=n, grupo=s["g"], frames=len(ver), validos=len(val),
                          exactitud=None if acc is None else round(acc, 4),
                          vel_mediana_mm_s=round(float(np.median([f["vel"] for f in fr if f["vel"] is not None])), 1)
                          if any(f["vel"] is not None for f in fr) else None,
                          rocas_por_frame=round(float(np.mean([f["n_rocas"] for f in fr])), 2),
                          errores={f"{x}->{y}": c for (x, y), c in err.items()}))
    tam, mar, eb_bar, eb_lin = barridos_frame(cal, a.procesos)
    for g in barr:
        barr[g].sort(key=lambda d: d["x"])
    res = dict(
        condiciones=dict(
            fuente="simulador.py (datos sinteticos, sin correa real)",
            resolucion_px=[S.W, S.H], mm_px_simulado=S.MM_PX, ancho_trabajo_px=D.ANCHO_TRABAJO,
            geometria=GEO.a_dict(), kernel_apertura_mm=cal.kernel_apertura_mm,
            rocas_modelo_mm=list(S.D_ROCA_MM),
            fps=FPS, persistencia_frames=PERSIST,
            persistencia_detenida_frames=round(cal.persistencia_detenida_s * cal.fps),
            saltar_frames=SALTAR, saltar_frames_detenida=SALTAR_DETENIDA, tolerancia_cambio_frames=TOL,
            exclusion=(f"primeros {SALTAR} frames de cada escenario ({SALTAR_DETENIDA} si parte con la correa detenida: "
                       f"la verdad confirmada tarda 2 s) y +-{TOL} frames (+-{TOL / FPS:.1f} s) de cada cambio de la "
                       f"verdad o de segmento del simulador (salto de escena)"),
            verdad_velocidad="promedio de la velocidad real en los 5 intervalos de la ventana del detector",
            calibracion_con="cal_normal (correa vacia a 100 mm/s, 6 s) y cal_detenida (vacia, 6 s), escena 1",
            n_escenarios_clase=len(filas), n_frames_generados=sum(n_frames(s) for s in E.values()),
            n_barrido_tamano=f"{len(TAMANOS_MM)} diametros x ({N_TAM_CORREA} sobre la correa + {N_TAM_FONDO} en el fondo) frames sueltos",
            n_barrido_margen=f"{len(MARGENES_MM)} margenes x {N_MARGEN} frames sueltos, roca de 20 mm, mitad a cada lado",
            n_barrido_carga=f"{len(CARGAS_MM)} desplazamientos x 4 s (40 frames, se usan los ultimos 20)",
            n_barrido_velocidad=f"{len(VELOCIDADES)} velocidades x {DUR_BVEL} s ({DUR_BVEL * int(FPS)} frames, se usan desde el frame {IDX_BVEL}: DETENIDA exige 2 s)"),
        calibracion=cal.a_dict())
    res["correa_vacia"] = dict(vacia, nota="frames de los escenarios de correa vacia (con marcas irregulares, regulares y anchas, en marcha, con manivela y detenida) donde el detector ve alguna roca")
    res["filtrado"] = resumen_conf(conf_f)
    res["estricto"] = resumen_conf(conf_s)
    res["error_velocidad_pct"] = stats(ev)
    res["error_carga_lat_mm"] = stats(ec)
    res["error_borde_mm"] = stats(eb_bar)
    res["error_borde_mm"]["fuente"] = "barrido de margen (roca aislada de 20 mm, frames sueltos), sin los margenes de 6 a 12 mm"
    res["error_borde_sobre_linea_mm"] = stats(eb_lin)
    res["error_borde_sobre_linea_mm"]["fuente"] = ("barrido de margen, roca con su punto exterior sobre la linea (margen 6 a 12 mm): "
                                                   "la roca se separa de la linea por nivel de gris; se mide si el margen sigue bien sobre la linea")
    res["error_borde_escenas_mm"] = stats(eb_esc)
    res["error_borde_escenas_mm"]["fuente"] = "escenarios, frames con todas las rocas enteras en la imagen y el mismo conteo que la verdad"
    res["latencia_s"] = {}
    for k in CLASES:
        v = lats.get(k, [])
        ok = [x for x in v if x is not None]
        res["latencia_s"][k] = dict(valores=v, n=len(v), media=float(np.mean(ok)) if ok else None,
                                    mediana=float(np.median(ok)) if ok else None, max=float(max(ok)) if ok else None,
                                    sin_confirmar=sum(x is None for x in v))
    res["barridos"] = dict(tamano_roca=tam, margen_borde=mar, carga_desplazada=barr["carga_desplazada"],
                           velocidad=barr["velocidad"])
    res["tamano_minimo_mm"] = tamano_minimo(tam)
    res["histeresis_borde"] = barrido_histeresis(cal, a.procesos)
    res["escenarios"] = filas
    os.makedirs(a.salida, exist_ok=True)
    with open(os.path.join(a.salida, "metricas.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, ensure_ascii=False)
    with open(os.path.join(a.salida, "escenarios.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)
    figuras(res, a.salida)
    imprimir(res)
    print(f"\ntotal {time.time() - t0:.0f}s")


def imprimir(r):
    for nombre in ("filtrado", "estricto"):
        x = r[nombre]
        print(f"\n== {nombre}: exactitud {100 * x['exactitud']:.2f}%  macro-F1 {x['macro_f1']:.3f}  ({x['frames']} frames)")
        for c in CLASES:
            m = x["clases"][c]
            f = lambda v: "  -  " if v is None else f"{v:.3f}"
            print(f"  {c:18s} P {f(m['precision'])}  R {f(m['recall'])}  F1 {f(m['f1'])}  n={m['soporte']}")
        print("  confusion (fila=verdad):", {c: {p: n for p, n in d.items() if n} for c, d in x["confusion"].items()})
    for k in ("error_velocidad_pct", "error_carga_lat_mm", "error_borde_mm", "error_borde_sobre_linea_mm", "error_borde_escenas_mm"):
        print(k, {a: (round(b, 3) if isinstance(b, float) else b) for a, b in r[k].items() if a != "fuente"})
    print("latencia:", {k: (v["media"], v["max"], v["n"], v["sin_confirmar"]) for k, v in r["latencia_s"].items()})
    print("tamano minimo:", r["tamano_minimo_mm"])
    print("histeresis:", r["histeresis_borde"])
    for g, lst in r["barridos"].items():
        print(g, [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in d.items()} for d in lst])
    print("\nescenarios:")
    for e in r["escenarios"]:
        print(f"  {e['escenario']:22s} {e['grupo']:18s} {100 * e['exactitud']:5.1f}%  {e['errores']}")


def figuras(r, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.ticker
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    AZ, NA, GR = "#2a6fb0", "#d9822b", "#6b6b6b"
    NOTA = "Datos de simulación (simulador.py, correa de 80 mm), sin correa real."
    cols = CLASES + ["otro"]
    # matriz de confusion
    x = r["filtrado"]
    M = np.array([[x["confusion"][c][p] for p in cols] for c in CLASES], float)
    Mn = M / np.maximum(M.sum(1, keepdims=True), 1)
    fig, ax = plt.subplots(figsize=(8.4, 5.6))
    ax.imshow(Mn, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels([c.replace("_", "\n") for c in cols], fontsize=9)
    ax.set_yticks(range(len(CLASES)))
    ax.set_yticklabels([c.replace("_", " ") for c in CLASES])
    ax.set_xlabel("Estado confirmado")
    ax.set_ylabel("Verdad del simulador")
    for i in range(len(CLASES)):
        for j in range(len(cols)):
            ax.text(j, i, f"{int(M[i, j])}\n{100 * Mn[i, j]:.1f}%", ha="center", va="center", fontsize=8,
                    color="white" if Mn[i, j] > 0.5 else "#222")
    ax.set_title(f"Matriz de confusión por frame ({x['frames']} frames)")
    ax.spines[:].set_visible(False)
    fig.text(0.01, 0.01, NOTA, fontsize=8, color=GR)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(os.path.join(out, "matriz_confusion.png"), dpi=200)
    plt.close(fig)
    # P / R / F1 por clase
    fig, ax = plt.subplots(figsize=(9, 4.4))
    w = 0.26
    for k, (met, col) in enumerate([("precision", AZ), ("recall", NA), ("f1", GR)]):
        v = [x["clases"][c][met] or 0 for c in CLASES]
        b = ax.bar(np.arange(len(CLASES)) + (k - 1) * w, v, w - 0.03, label={"precision": "Precisión", "recall": "Recall", "f1": "F1"}[met], color=col)
        for rect, val in zip(b, v):
            ax.text(rect.get_x() + rect.get_width() / 2, val + 0.005, f"{val:.2f}", ha="center", fontsize=8)
    ax.set_xticks(range(len(CLASES)))
    ax.set_xticklabels([c.replace("_", " ") for c in CLASES])
    ax.set_ylim(0, 1.12)
    ax.legend(frameon=False, ncol=3, loc="lower center")
    ax.set_title("Precisión, recall y F1 por clase")
    fig.text(0.01, 0.01, NOTA, fontsize=8, color=GR)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(os.path.join(out, "prf_por_clase.png"), dpi=200)
    plt.close(fig)
    # sensibilidad (4 paneles en una grilla de 2 x 2, con espacio para las etiquetas)
    b = r["barridos"]
    cal = r["calibracion"]
    fig, axs = plt.subplots(2, 2, figsize=(12, 8.6))
    ax = axs[0, 0]
    ax.plot([d["x"] for d in b["tamano_roca"]], [100 * d["tasa"] for d in b["tamano_roca"]], "o-", color=AZ, lw=2)
    ax.axvline(cal["kernel_apertura_mm"], color=GR, ls="--", lw=1)
    ax.set_title("Tamaño de la roca", fontsize=11, loc="left")
    ax.set_xlabel("Diámetro equivalente de la roca (mm)")
    ax.set_ylabel("% de frames con la roca detectada")
    ax = axs[0, 1]
    xs = [d["x"] for d in b["margen_borde"]]
    ax.plot(xs, [100 * d["roca_fuera"] for d in b["margen_borde"]], "o-", color=NA, lw=2, label="ROCA_FUERA")
    ax.plot(xs, [100 * d["roca_en_borde"] for d in b["margen_borde"]], "o-", color=AZ, lw=2, label="ROCA_EN_BORDE")
    ax.axvline(cal["borde_margen_mm"], color=GR, ls="--", lw=1)
    ax.set_title("Margen al borde de la correa", fontsize=11, loc="left")
    ax.set_xlabel("Margen del punto más exterior al borde (mm)")
    ax.set_ylabel("% de frames")
    ax.legend(frameon=False, fontsize=9, loc="center right")
    ax = axs[1, 0]
    ax.plot([d["x"] for d in b["carga_desplazada"]], [100 * d["carga_descentrada"] for d in b["carga_desplazada"]], "o-", color=AZ, lw=2)
    ax.axvline(cal["carga_max_mm"], color=GR, ls="--", lw=1)
    ax.set_title("Desplazamiento de la carga", fontsize=11, loc="left")
    ax.set_xlabel("Desplazamiento de la carga inyectado (mm)")
    ax.set_ylabel("% de frames CARGA_DESCENTRADA")
    ax = axs[1, 1]
    ax.plot([d["x"] for d in b["velocidad"]], [100 * d["detenida"] for d in b["velocidad"]], "o-", color=AZ, lw=2)
    ax.axvline(cal["umbral_vel_mm_s"], color=GR, ls="--", lw=1)
    ax.set_xscale("symlog", linthresh=20)
    tk = [0, 5, 10, 15, 20, 50, 100, 150]
    ax.set_xticks(tk)
    ax.set_xticklabels([str(t) for t in tk])
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.set_xlim(-2, 190)
    ax.set_title("Velocidad de la correa", fontsize=11, loc="left")
    ax.set_xlabel("Velocidad de la correa (mm/s)")
    ax.set_ylabel("% de frames DETENIDA")
    for ax in axs.flat:
        ax.set_ylim(-3, 103)
        ax.grid(alpha=0.25)
    fig.suptitle("Sensibilidad del detector (línea punteada: umbral o kernel)", fontsize=13, x=0.01, ha="left")
    fig.text(0.01, 0.01, NOTA, fontsize=8, color=GR)
    fig.tight_layout(rect=(0, 0.03, 1, 0.96), h_pad=2.5, w_pad=2.5)
    fig.savefig(os.path.join(out, "sensibilidad.png"), dpi=200)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for nombre, f in (("generar", cmd_generar), ("evaluar", cmd_evaluar)):
        p = sub.add_parser(nombre)
        p.add_argument("--dir", default=BASE)
        p.add_argument("--procesos", type=int, default=max(1, min(14, (os.cpu_count() or 2) - 1)))
        p.set_defaults(f=f)
    sub.choices["evaluar"].add_argument("--salida", default=SALIDA)
    sub.choices["evaluar"].add_argument("--kernel", type=float, default=None,
                                        help="kernel_apertura_mm para la evaluacion (por defecto el del detector)")
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
