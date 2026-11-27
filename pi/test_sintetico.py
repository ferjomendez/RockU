#!/usr/bin/env python3
"""Prueba con imagenes sinteticas (SIMULACION, sin correa real): genera escenarios de carga
sobre la correa de 80 mm, calibra y evalua.

    python3 test_sintetico.py [--dir /tmp/sint] [--reusar]

Calibra con la correa vacia (en marcha y detenida) y evalua cada escenario: precision del
estado confirmado frente a la verdad del simulador (sin los primeros frames ni los
cercanos a un cambio de verdad), error de velocidad y chequeos especificos. Escenarios de
luz: luz baja (x0.55 y x0.40: luz_baja y ninguna roca fuera falsa), luz x0.65 (sin
luz_baja, con roca fuera real) y parpadeo de +-22% con bandas (estado correcto).

Pruebas del contrato v2 (correa de 80 mm, umbrales borde 6, histeresis 1.5, carga 10):
  - correa vacia en 200 frames sin ninguna roca falsa, con marcas irregulares, regulares
    (cada 50 mm), anchas (12 mm) y con laterales de MDF claros y oscuros;
  - cargas con marcas regulares y anchas (las marcas no se confunden con rocas);
  - velocidad variable de manivela (4 a 15 cm/s) con paradas cortas (< 2 s): sin DETENIDA
    falsa (persistencia de DETENIDA 2 s), y una parada larga que si da DETENIDA;
  - un calibracion.json antiguo (150 mm) que carga sin romper.
Pruebas aparte: calibracion con la correa saturada (ValueError), error de margen con la
roca sobre la linea de referencia, histeresis de ROCA_EN_BORDE, correa vacia en la
configuracion del telefono y tamano minimo de roca detectable.
"""
import argparse
import dataclasses
import json
import logging
import os
import sys
import tempfile

import cv2
import numpy as np

import deteccion as D
import simulador as S
import analizar as A

MM_PX_TRABAJO = S.MM_PX * S.W / D.ANCHO_TRABAJO  # 0.2925
PRECISION_MIN = 97.0
SALTAR = 12         # frames iniciales ignorados (parte detenida: CALIBRANDO hasta medir)
TOL = 8             # frames ignorados a cada lado de un cambio de verdad
FPS = 10.0
PARPADEO = 1.5      # como evaluar_dificil.py: ganancia por frame +-22.5% y bandas +-15%
ERR_LINEA_P95 = 1.5 # error maximo (p95, mm) del margen con el punto exterior de la roca sobre la linea
ERR_CRUZA_P95 = 2.5 # idem con la roca cruzando la linea: la punta exterior, mas alla de la linea,
                    # la recorta la apertura (no depende de la linea)
ERR_VEL_MANIVELA = 10.0   # error mediano (%) de la velocidad medida frente a la verdad con manivela
FRAMES_VACIA = 200        # frames de cada prueba de correa vacia
GEO = S.GEO
GEO12 = dataclasses.replace(GEO, ancho_marca_mm=12.0)   # correa con marcas de 12 mm (geometria declarada)


def centrada(seed, vel, dur):
    """Carga centrada en la correa de 80 mm: rocas de 12 a 25 mm, centro a +-15 mm."""
    return S.carga(seed, largo_mm=vel * dur + 700, y0_mm=-300, x_mm=0, x_std=6,
                   x_lim=(-15, 15), d_mm=(12, 25))


def descentrada(seed, vel, dur, lado):
    """Carga que lleva el centroide a 13 a 18 mm (sobre el limite de 10 mm), sin tocar el borde."""
    return S.carga(seed, largo_mm=vel * dur + 700, y0_mm=-300, x_mm=15 * lado, x_std=2,
                   x_lim=sorted((13 * lado, 18 * lado)), d_mm=(12, 18))


def en_borde(seed, vel, dur, x):
    """Rocas cada ~150 mm cerca del borde (x positivo o negativo) mas carga centrada."""
    borde = S.carga(seed + 100, largo_mm=vel * dur + 700, y0_mm=-300, paso_mm=150, x_mm=x,
                    x_std=0.5, x_lim=(x - 1, x + 1), d_mm=(16, 20))
    return borde + centrada(seed, vel, dur)


def caida(x=57, y=40, d=20):
    """Roca caida sobre el fondo blanco, fuera de la correa y de los laterales de MDF."""
    return [S.RocaSim(x_mm=x, y_mm=y, d_mm=d, fija=True, gris=55, forma=77)]


def manivela(dur, seed, paradas):
    """Perfil de velocidad de manivela (mm/s por frame) y la carga centrada que lo cubre."""
    vel = S.perfil_manivela(dur, FPS, seed=seed, paradas=paradas)
    return vel, centrada(seed, 1.0, vel.sum() / FPS)      # largo = avance total + 700 mm


def escenas():
    """Escenas (geometria y marcas) usadas por los escenarios."""
    return {"base": S.Escena(seed=1),
            "regular": S.Escena(seed=1, marcas="regular"),
            "ancha": S.Escena(seed=1, geo=GEO12)}


def escenarios():
    v = 100
    v_man, r_man = manivela(30, 31, paradas=[(6.0, 1.0), (13.0, 1.5), (21.0, 0.8)])
    v_larga, r_larga = manivela(24, 32, paradas=[(8.0, 6.0)])
    return {  # nombre: (segmentos, kwargs de generar; "esc" elige la escena)
        "normal_vacia": ([(6, v)], {}),
        "detenida_vacia": ([(6, 0)], {}),
        "normal_carga": ([(6, v, centrada(1, v, 6))], {}),
        "normal_60": ([(6, 60, centrada(2, 60, 6))], {}),
        "normal_150": ([(6, 150, centrada(3, 150, 6))], {}),
        "normal_jitter": ([(6, v, centrada(4, v, 6))], {"jitter_t": 0.03}),
        "normal_exp_corta": ([(6, v, centrada(5, v, 6))], {"exp_s": 0.005}),
        "detenida_carga": ([(6, 0, centrada(6, 0, 6))], {}),
        "descentrada_der": ([(7, v, descentrada(7, v, 7, +1))], {}),
        "descentrada_izq": ([(7, v, descentrada(8, v, 7, -1))], {}),
        "roca_en_borde": ([(6, v, en_borde(9, v, 6, 27))], {}),
        "roca_sobresale": ([(6, v, en_borde(10, v, 6, -34))], {}),
        "roca_fuera": ([(6, v, centrada(11, v, 6) + caida())], {}),
        "sin_lineas_aislado": ([{"dur": 6, "vel": v, "rocas": centrada(12, v, 6),
                                 "sin_lineas": [15, 30, 31, 45]}], {}),
        "deriva_luz": ([{"dur": 8, "vel": v, "rocas": centrada(13, v, 8), "luz": (1.0, 0.88)}], {}),
        "transicion": ([(3, v), (4, v, centrada(14, v, 4)), (4, 0, centrada(15, 0, 4)),
                        (7, v, descentrada(16, v, 7, +1)), (4, v, en_borde(17, v, 4, 27)),
                        (7, v, centrada(18, v, 7)), (4, v, centrada(19, v, 4) + caida(-55)),
                        (4, v, centrada(20, v, 4))], {}),
        # luz: bajo luz_min_rel (0.6) no hay alarmas de roca; la verdad es normal (sin rocas
        # fuera ni en el borde) y ademas el detector no debe ver rocas fuera falsas
        "luz_055": ([{"dur": 5, "vel": v, "rocas": centrada(21, v, 5), "luz": 0.55}], {}),
        "luz_040": ([{"dur": 5, "vel": v, "rocas": centrada(22, v, 5), "luz": 0.40}], {}),
        "luz_065_fuera": ([{"dur": 5, "vel": v, "rocas": centrada(23, v, 5) + caida(),
                            "luz": 0.65}], {}),
        # parpadeo: se aplica al leer los frames (ver medir_parpadeo)
        "parpadeo_normal": ([(6, v, centrada(24, v, 6))], {}),
        "parpadeo_borde": ([(6, v, en_borde(25, v, 6, -27))], {}),
        "parpadeo_fuera": ([(6, v, centrada(26, v, 6) + caida(-57))], {}),
        # marcas regulares (cada 50 mm) y anchas (12 mm): no deben dar rocas falsas
        "marcas_regulares": ([(6, v, centrada(27, v, 6))], {"esc": "regular"}),
        "marcas_anchas": ([(6, v, centrada(28, v, 6))], {"esc": "ancha"}),
        "marcas_regulares_borde": ([(6, v, en_borde(29, v, 6, 27))], {"esc": "regular"}),
        # velocidad variable de manivela (4 a 15 cm/s): paradas cortas (< 2 s) sin DETENIDA
        # falsa; una parada larga (6 s) si da DETENIDA tras la persistencia de 2 s
        "manivela_paradas_cortas": ([{"dur": 30, "vel": v_man, "rocas": r_man}], {}),
        "manivela_parada_larga": ([{"dur": 24, "vel": v_larga, "rocas": r_larga}], {}),
    }


def parpadeo(img, rng, f=PARPADEO):
    """Parpadeo como evaluar_dificil.perturbar: ganancia del frame 1 +- 0.15*f y bandas
    horizontales de +-0.10*f (periodo 200 filas)."""
    h = img.shape[0]
    gain = 1 + rng.uniform(-0.15, 0.15) * f
    bandas = 1 + 0.10 * f * np.sin(2 * np.pi * np.arange(h) / 200 + rng.uniform(0, 6.28))
    out = img.astype(np.float32) * (bandas[:, None, None].astype(np.float32) * gain)
    return np.clip(out, 0, 255).astype(np.uint8)


def medir_parpadeo(carpeta, c, seed=0):
    det = D.Detector(c)
    rng = np.random.default_rng(seed)
    out = []
    for t, p in A.cargar_carpeta(carpeta):
        img = cv2.imread(p)
        if img is not None:
            out.append(det.procesar(parpadeo(img, rng), t))
    return out


def error_vel_manivela(ms, c, vels):
    """Error mediano (%) de la velocidad medida (ventana de 5 frames) frente a la media de
    la verdad en la misma ventana, en los frames con velocidad verdadera sobre 40 mm/s.
    El desplazamiento del frame i es el avance entre i-1 e i (velocidad del frame i-1)."""
    vm = D._vel_ventana(ms, c.mm_por_px, 5)
    errs = []
    for i in range(SALTAR, len(vm)):
        if vm[i] is None:
            continue
        ver = float(np.mean(vels[max(0, i - 5):i]))
        if ver > 40:
            errs.append(100 * abs(vm[i] - ver) / ver)
    return float(np.median(errs)) if errs else float("nan")


def evaluar(nombre, segs, carpeta, c):
    """Devuelve la cantidad de fallos del escenario."""
    fallos = 0
    if nombre.startswith("parpadeo"):
        ms = medir_parpadeo(carpeta, c, seed=sum(map(ord, nombre)))
    else:
        ms = A.medir_carpeta(carpeta, calib=c)
    clf = D.Clasificador(c)
    infos = [clf.actualizar(m) for m in ms]
    with open(os.path.join(carpeta, "meta.json")) as f:
        meta = json.load(f)
    ver = meta["etiquetas_frame"]
    vel_ver = S._segmento(segs[0])["vel"]
    variable = not np.isscalar(vel_ver)
    v = [x for x in D._vel_ventana(ms, c.mm_por_px, 5) if x is not None]
    linea = f"{nombre:24s}"
    if not variable and vel_ver > 0 and nombre != "transicion":
        err = 100 * (np.median(v) - vel_ver) / vel_ver
        linea += f" vel {np.median(v):6.1f}/{vel_ver} ({err:+.1f}%)"
        if abs(err) > 5:
            print(f"FALLO {nombre}: error de velocidad {err:+.1f}% > 5%")
            fallos += 1
    elif variable:
        ev = error_vel_manivela(ms, c, [x["vel_mm_s"] for x in meta["verdad_frame"]])
        linea += f" vel var. err med {ev:4.1f}%"
        if not ev <= ERR_VEL_MANIVELA:
            print(f"FALLO {nombre}: error mediano de velocidad {ev:.1f}% > {ERR_VEL_MANIVELA}%")
            fallos += 1
    else:
        linea += " " * 22
    cam = [i for i in range(1, len(ver)) if ver[i] != ver[i - 1]]
    valid = [i for i in range(SALTAR, len(ver)) if all(abs(i - x) > TOL for x in cam)]
    ok = sum(A.MAPA.get(infos[i]["estado"]) == ver[i] for i in valid)
    pr = 100 * ok / len(valid)
    nr = np.mean([m.n_rocas for m in ms])
    cl = [m.carga_lat_mm for m in ms if m.carga_lat_mm is not None]
    bd = [m.borde_mm for m in ms if m.borde_mm is not None]
    linea += (f" precision {pr:5.1f}% ({ok}/{len(valid)})  rocas/frame {nr:4.1f}"
              f"  carga_lat {np.median(cl):+6.1f}" if cl else
              f" precision {pr:5.1f}% ({ok}/{len(valid)})  rocas/frame {nr:4.1f}  carga_lat   None")
    linea += f"  borde_min {min(bd):+6.1f}" if bd else "  borde_min   None"
    print(linea)
    if pr < PRECISION_MIN:
        err = {}
        for i in valid:
            if A.MAPA.get(infos[i]["estado"]) != ver[i]:
                k = (ver[i], infos[i]["estado"])
                err[k] = err.get(k, 0) + 1
        print(f"FALLO {nombre}: precision {pr:.1f}% < {PRECISION_MIN}%", err)
        fallos += 1
    if any(i["crudo"] == "SIN_LINEAS" for i in infos) or not all(m.lineas_ok for m in ms):
        print(f"FALLO {nombre}: aparecio SIN_LINEAS")
        fallos += 1
    if nombre == "sin_lineas_aislado":
        sin = [i for i, vf in enumerate(meta["verdad_frame"]) if vf["sin_lineas"]]
        heredadas = [i for i in sin if not ms[i].lineas_frame]
        print(f"{'':24s} frames sin lineas {sin}: {len(heredadas)} con lineas heredadas, "
              f"crudos {[infos[i]['crudo'] for i in sin]}")
        if len(heredadas) != len(sin):
            print(f"FALLO {nombre}: se 'midieron' lineas en un frame que no las tiene")
            fallos += 1
    if nombre.startswith("descentrada"):
        signo = 1 if nombre.endswith("der") else -1
        if not cl or np.median(cl) * signo < c.carga_max_mm + 1:
            print(f"FALLO {nombre}: carga_lat con signo o magnitud incorrectos")
            fallos += 1
    if nombre.startswith("luz_") or nombre.startswith("parpadeo"):
        con = [m for m in ms if m.lineas_ok]
        nb = sum(m.luz_baja for m in con)
        lr = [m.luz_rel for m in con if m.luz_rel == m.luz_rel]
        fuera_det = sum(m.n_fuera for m in ms)
        print(f"{'':24s} luz_rel {min(lr):.2f} a {max(lr):.2f}  luz_baja en {nb}/{len(con)} frames  "
              f"rocas fuera vistas {fuera_det}  crudos ROCA_FUERA "
              f"{sum(i['crudo'] == 'ROCA_FUERA' for i in infos)}")
        baja = nombre in ("luz_055", "luz_040")
        if baja and nb != len(con):
            print(f"FALLO {nombre}: luz_baja no se activo en todos los frames")
            fallos += 1
        if not baja and nb:
            print(f"FALLO {nombre}: luz_baja activa con luz suficiente")
            fallos += 1
        if "fuera" not in nombre and (fuera_det or any(i["crudo"] == "ROCA_FUERA" for i in infos)):
            print(f"FALLO {nombre}: rocas fuera falsas")
            fallos += 1
        if baja and any(i["crudo"] not in ("NORMAL", "DETENIDA") for i in infos):
            print(f"FALLO {nombre}: alarma de roca con luz baja")
            fallos += 1
    if nombre == "normal_vacia" and any(m.n_rocas for m in ms):
        print(f"FALLO {nombre}: rocas falsas en la correa vacia "
              f"({sum(m.n_rocas for m in ms)} en {len(ms)} frames)")
        fallos += 1
    if nombre.startswith("marcas_") and (
            any(i["estado"] == "ROCA_FUERA" for i in infos)
            or (nombre != "marcas_regulares_borde" and any(i["estado"] == "ROCA_EN_BORDE" for i in infos))):
        print(f"FALLO {nombre}: una marca se tomo por roca (alarma de roca falsa)")
        fallos += 1
    if nombre == "manivela_paradas_cortas":
        n_det = sum(i["estado"] == "DETENIDA" for i in infos)
        n_crudo = sum(i["crudo"] == "DETENIDA" for i in infos)
        print(f"{'':24s} DETENIDA confirmada en {n_det} frames (crudo en {n_crudo}); "
              f"velocidad verdadera {min(x['vel_mm_s'] for x in meta['verdad_frame']):.0f} a "
              f"{max(x['vel_mm_s'] for x in meta['verdad_frame']):.0f} mm/s")
        if n_det:
            print(f"FALLO {nombre}: DETENIDA falsa con paradas cortas de manivela ({n_det} frames)")
            fallos += 1
    if nombre == "manivela_parada_larga":
        n_det = sum(i["estado"] == "DETENIDA" for i in infos)
        esperados = sum(e == "detenida" for e in ver)
        print(f"{'':24s} DETENIDA confirmada en {n_det} frames (esperados {esperados})")
        if n_det < max(10, 0.5 * esperados):
            print(f"FALLO {nombre}: la parada larga no dio DETENIDA ({n_det} frames)")
            fallos += 1
    return fallos


def con_geometria(c, geo):
    """Copia de la calibracion con otra geometria (por ejemplo marcas de otro ancho)."""
    return dataclasses.replace(c, geometria=geo)


def correa_vacia(nombre, esc, c, frames=FRAMES_VACIA, seed=0):
    """Correa vacia en marcha de 4 a 15 cm/s con avance irregular (todas las fases de las
    marcas) en `frames` frames de 1080x1440: devuelve (rocas falsas, frames con roca falsa)."""
    det = D.Detector(c)
    s, falsas, malos = 0.0, 0, 0
    for n in range(frames):
        v = 100.0 * (1 + 0.45 * np.sin(0.37 * n))          # 55 a 145 mm/s
        jpg = esc.render(s, v, 0.03, np.random.default_rng(seed + n))
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        m = det.procesar(img, n / FPS)
        falsas += m.n_rocas
        malos += m.n_rocas > 0
        s += v / FPS
    print(f"  {nombre:20s} {falsas} rocas falsas en {malos} de {frames} frames")
    return falsas


def vacias_80mm(c):
    """Correa vacia de 80 mm sin ninguna roca falsa en 200 frames: con marcas irregulares,
    regulares y anchas, y con laterales de MDF de gris claro y oscuro."""
    print(f"\nCorrea vacia de {GEO.ancho_correa_mm:.0f} mm (simulacion, {FRAMES_VACIA} frames "
          f"de cada tipo, 0 rocas falsas esperadas):")
    variantes = {
        "marcas_irregulares": dict(),
        "marcas_regulares": dict(marcas="regular"),
        "marcas_anchas_12mm": dict(geo=GEO12),
        "regulares_y_anchas": dict(geo=GEO12, marcas="regular"),
        "mdf_oscuro": dict(gris_mdf=90.0),
        "mdf_claro": dict(gris_mdf=130.0),
        "mdf_claro_regulares": dict(gris_mdf=130.0, marcas="regular"),
    }
    fallos = 0
    for k, (nombre, kw) in enumerate(variantes.items()):
        cc = con_geometria(c, GEO12) if "geo" in kw else c    # marcas de 12 mm: la geometria lo declara
        if correa_vacia(nombre, S.Escena(seed=10 + k, **kw), cc, seed=1000 * k):
            print(f"FALLO: rocas falsas en la correa vacia ({nombre})")
            fallos += 1
    return fallos


def vacia_telefono(c, segundos=20.0, fps=FPS):
    """Correa vacia en marcha con la configuracion del telefono falso de test_servidor.py
    (540x720 a 0.52 mm/px, leido con IMREAD_REDUCED_GRAYSCALE_2 como fuentes.py): exige 0
    rocas en todos los frames (los cruces linea-marca y las marcas cortadas por el borde
    superior o inferior de la imagen no deben salir como rocas)."""
    esc = S.Escena(seed=1, mm_px=0.52, w=540, h=720)
    det = D.Detector()
    s, falsas, frames = 0.0, 0, 0
    for n in range(int(segundos * fps)):
        jpg = esc.render(s, 100.0, 0.03, np.random.default_rng(n))
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_2)
        m = det.procesar(img, n / fps)
        falsas += m.n_rocas
        frames += m.n_rocas > 0
        s += 100.0 / fps * (1 + 0.3 * np.sin(n))      # avance irregular: todas las fases de marcas
    print(f"\nCorrea vacia (config. telefono, {segundos:.0f} s): {falsas} rocas falsas "
          f"en {frames} de {n + 1} frames")
    return falsas


def calibracion_saturada(carpeta):
    """La correa a gris 250 (satura con el gradiente de luz): calibrar() debe rechazarla."""
    esc = S.Escena(seed=1, correa=250)
    S.generar(carpeta, [(2, 100)], "saturada", escena=esc, seed=5)
    try:
        c = D.calibrar(A.medir_carpeta(carpeta))
    except ValueError as e:
        print(f"\nCalibracion con la correa saturada: rechazada ({e})")
        return 0
    print(f"\nFALLO: calibracion con la correa saturada aceptada (brillo {c.brillo_correa:.0f})")
    return 1


class _Captura(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.msgs = []

    def emit(self, rec):
        self.msgs.append(rec.getMessage())


def calibracion_antigua(c, carpeta):
    """Un calibracion.json antiguo (sin version ni geometria, de la correa de 150 mm) debe
    cargar sin romper: conserva lo medido, usa los umbrales nuevos, y avisa en el log que
    hay que recalibrar. Ademas el detector debe poder procesar un frame con el."""
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, "calib_150.json")
    c.guardar(ruta)
    with open(ruta) as f:
        d = json.load(f)
    for k in ("version", "geometria", "persistencia_detenida_s", "razon_correa_fondo"):
        d.pop(k, None)
    d.update(ancho_correa_mm=150.0, mm_por_px=0.585, umbral_vel_mm_s=30.0, borde_margen_mm=10.0,
             borde_histeresis_mm=2.0, carga_max_mm=20.0, kernel_apertura_mm=10.0,
             vel_nominal_mm_s=100.0, brillo_correa=222.0, brillo_fondo=210.0)
    with open(ruta, "w") as f:
        json.dump(d, f)
    cap = _Captura()
    logging.getLogger().addHandler(cap)
    fallos = 0
    try:
        cv = D.Calibracion.cargar(ruta)
    except Exception as e:          # no debe romper
        logging.getLogger().removeHandler(cap)
        print(f"\nFALLO: Calibracion.cargar rompe con un JSON de 150 mm: {type(e).__name__}: {e}")
        return 1
    logging.getLogger().removeHandler(cap)
    nuevo = D.Calibracion()
    ok_geo = getattr(cv, "geometria", None) is not None and cv.geometria.ancho_correa_mm == GEO.ancho_correa_mm
    ok = (cv.ancho_correa_mm == GEO.ancho_correa_mm and ok_geo
          and cv.borde_margen_mm == nuevo.borde_margen_mm and cv.carga_max_mm == nuevo.carga_max_mm
          and cv.borde_histeresis_mm == nuevo.borde_histeresis_mm
          and cv.kernel_apertura_mm == nuevo.kernel_apertura_mm
          and cv.umbral_vel_mm_s == nuevo.umbral_vel_mm_s and cv.mm_por_px != 0.585
          and cv.brillo_correa == 222.0 and cv.brillo_fondo == 210.0)
    print(f"\nCalibracion antigua (150 mm): carga sin romper; ancho {cv.ancho_correa_mm}, "
          f"borde {cv.borde_margen_mm}, carga {cv.carga_max_mm}, umbral_vel {cv.umbral_vel_mm_s}, "
          f"avisos {len(cap.msgs)}")
    if not ok:
        print("FALLO: la calibracion antigua conserva valores de la correa de 150 mm o pierde lo medido")
        fallos += 1
    if not any("recalibr" in m.lower() for m in cap.msgs):
        print("FALLO: la calibracion antigua no emitio el aviso de recalibrar (logging.warning)")
        fallos += 1
    try:
        esc = S.Escena(seed=1)
        jpg = esc.render(0.0, 100, 0.03, np.random.default_rng(0), rocas=centrada(1, 100, 1))
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        D.Detector(cv).procesar(img, 0.0)
    except Exception as e:
        print(f"FALLO: el detector no procesa un frame con la calibracion antigua: {type(e).__name__}: {e}")
        fallos += 1
    return fallos


def _x_para_margen(r, margen, lado, geo=GEO):
    """Centro en x que deja el punto mas exterior de la roca a `margen` mm del borde."""
    p = r.poligono()
    medio = geo.medio_mm
    return medio - margen - p[:, 0].max() if lado > 0 else margen - medio - p[:, 0].min()


def margen_sobre_linea(c, escenas, n=8):
    """Error del margen (borde_mm - verdad) con rocas de 20 mm cuyo punto exterior cae sobre
    la linea de referencia (la roca toca la linea desde adentro: margen de 6 a 12 mm) o que
    cruzan la linea (margen 1 a 5 mm), frente a rocas lejos de la linea (margen 15 a 21 mm).
    Frames sueltos, n por margen, alternando lado y escena."""
    m_ext = int(GEO.borde_a_centro_linea_mm - GEO.ancho_linea_mm / 2)      # 6: borde exterior de la linea
    m_int = m_ext + int(GEO.ancho_linea_mm)                                # 12: borde interior

    def errores(margenes):
        out = []
        for mg in margenes:
            for k in range(n):
                rng = np.random.default_rng(30000 + 100 * mg + k)
                r = S.RocaSim(x_mm=0, y_mm=float(rng.uniform(-60, 60)), d_mm=20.0,
                              gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30)))
                r.x_mm = float(_x_para_margen(r, mg, 1 if k % 2 == 0 else -1))
                esc = escenas[k % len(escenas)]
                ver = esc.rocas_visibles([r], 0.0)[0]["margen_mm"]
                jpg = esc.render(0.0, 100, 0.03, rng, rocas=[r])
                img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                m = D.Detector(c).procesar(img, 0.0)
                out.append(float("inf") if m.borde_mm is None else m.borde_mm - ver)
        return np.abs(np.array(out))
    sobre = errores(range(m_ext, m_int + 1))
    cruza = errores(range(1, m_ext, 2))
    lejos = errores(range(m_int + 3, m_int + 11, 2))
    print("\nError de margen (|borde_mm - verdad|, mm), rocas de 20 mm:")
    for nom, e in ((f"sobre la linea ({m_ext}-{m_int})", sobre), (f"cruzan la linea (1-{m_ext - 1})", cruza),
                   (f"lejos de la linea ({m_int + 3}-{m_int + 9})", lejos)):
        print(f"  {nom:28s} media {np.mean(e):5.2f}  p95 {np.percentile(e, 95):5.2f}  "
              f"max {np.max(e):5.2f}  (n={len(e)})")
    fallos = 0
    for nom, e, lim in (("sobre la linea", sobre, ERR_LINEA_P95), ("cruzando la linea", cruza, ERR_CRUZA_P95)):
        if np.percentile(e, 95) > lim:
            print(f"FALLO: error de margen con la roca {nom}: p95 {np.percentile(e, 95):.2f} > {lim} mm")
            fallos += 1
    return fallos


def histeresis(c):
    """Una roca cuyo margen oscila alrededor de borde_margen_mm (6 mm, entre 5 y 7) no debe
    hacer alternar el estado: se entra con < 6 y se sale solo con > 7.5 (6 + histeresis 1.5).
    Sin histeresis el estado crudo si alternaria."""
    m, h = c.borde_margen_mm, c.borde_histeresis_mm

    def correr(cal, bordes):
        clf = D.Clasificador(cal)
        out = []
        for k, b in enumerate(bordes):
            med = D.Medida(t=k / 10, dt=0.1, dy_px=100 * 0.1 / cal.mm_por_px, resp=0.5,
                           lineas_ok=True, n_rocas=1, borde_mm=b, luz_rel=1.0)
            out.append(clf.actualizar(med))
        return out
    osc = [(m - 1.0) + (h + 0.5) * (0.5 + 0.5 * np.sin(k * 1.3)) for k in range(60)]   # m-1 a m+h-0.5
    bordes = [m - 2.0] * 10 + osc + [m + h + 1.0] * 10
    con = correr(c, bordes)
    est = [i["estado"] for i in con[10:70]]
    cambios = sum(est[k] != est[k - 1] for k in range(1, len(est)))
    sin = correr(dataclasses.replace(c, borde_histeresis_mm=0.0), bordes)
    alterna_sin = sum(sin[k]["crudo"] != sin[k - 1]["crudo"] for k in range(11, 70))
    print(f"\nHisteresis de ROCA_EN_BORDE (margen oscilando de {m - 1:.1f} a {m + h - 0.5:.1f} mm): "
          f"estados {sorted(set(est))}, {cambios} cambios (sin histeresis el crudo alterna "
          f"{alterna_sin} veces); final {con[-1]['estado']}")
    fallos = 0
    if cambios or set(est) != {"ROCA_EN_BORDE"}:
        print("FALLO: el estado alterna con la roca oscilando alrededor del margen")
        fallos += 1
    if con[-1]["estado"] != "NORMAL":
        print("FALLO: ROCA_EN_BORDE no se apaga con el margen sobre margen + histeresis")
        fallos += 1
    return fallos


def tamano_minimo(c, esc):
    """Tasa de deteccion de rocas aisladas segun su diametro equivalente."""
    print("\nTamano minimo de roca (deteccion por frame, 24 rocas por tamano, centro +-8 mm):")
    res = {}
    for d in (6, 8, 10, 12, 14, 16, 20):
        det_ok = n = 0
        for k in range(24):
            rng = np.random.default_rng(1000 * d + k)
            x = [-20, 0, 20, 57][k % 4]                 # tres sobre la correa y una caida
            r = S.RocaSim(x_mm=x, y_mm=0, d_mm=d, fija=(x == 57), gris=float(rng.uniform(40, 80)),
                          forma=int(rng.integers(1 << 30)))
            jpg = esc.render(0.0, 100, 0.03, rng, rocas=[r])
            img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
            det = D.Detector(c)
            m = det.procesar(img, 0.0)
            n += 1
            det_ok += any(abs(rr.x_mm - x) < 8 for rr in m.rocas)
        res[d] = 100 * det_ok / n
        print(f"  {d:3d} mm: {res[d]:5.1f}%")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(tempfile.gettempdir(), "sint"))
    ap.add_argument("--reusar", action="store_true")
    a = ap.parse_args()
    print("SIMULACION: todas las cifras son de imagenes sinteticas, sin correa real.")
    ESC = escenas()
    esc = ESC["base"]
    E = escenarios()
    if not a.reusar:
        for n, (seg, kw) in E.items():
            print("generando", n)
            kw = dict(kw)
            e = ESC[kw.pop("esc", "base")]
            S.generar(os.path.join(a.dir, n), seg, n, escena=e, seed=sum(map(ord, n)), **kw)

    normal = A.medir_carpeta(os.path.join(a.dir, "normal_vacia"))
    c = D.calibrar(normal, A.medir_carpeta(os.path.join(a.dir, "detenida_vacia")))
    c_img = D.calibrar(normal, imagenes=A.cargar_imagenes(os.path.join(a.dir, "normal_vacia")))
    c.guardar(os.path.join(a.dir, "calib.json"))
    print("\nCalibracion:", {k: (round(v, 3) if isinstance(v, (int, float)) else v)
                            for k, v in c.__dict__.items()})
    print(f"mm/px esperado {MM_PX_TRABAJO:.3f}  estimado {c.mm_por_px:.3f}  "
          f"brillo con imagenes {c_img.brillo_correa:.1f} (fondo {c_img.brillo_fondo:.1f})")
    fallos = 0
    if abs(c.mm_por_px - MM_PX_TRABAJO) / MM_PX_TRABAJO > 0.02:
        print("FALLO: escala fuera de +-2%")
        fallos += 1
    if abs(c.brillo_correa - c_img.brillo_correa) > 3 or abs(c.brillo_fondo - c_img.brillo_fondo) > 3:
        print("FALLO: el brillo calibrado con Medidas y con imagenes no coincide")
        fallos += 1
    if c.brillo_correa > D.BRILLO_SATURACION:
        print("FALLO: la correa del simulador esta saturada")
        fallos += 1
    # un JSON de una version anterior (sin brillo_fondo ni los campos de luz) debe cargar
    viejo = os.path.join(a.dir, "calib_vieja.json")
    c.guardar(viejo)
    with open(viejo) as f:
        dv = json.load(f)
    for k in ("brillo_fondo", "borde_histeresis_mm", "luz_min_rel"):
        dv.pop(k, None)
    with open(viejo, "w") as f:
        json.dump(dv, f)
    cv = D.Calibracion.cargar(viejo)
    nuevo = D.Calibracion()
    if (cv.brillo_fondo != c.brillo_correa or cv.borde_histeresis_mm != nuevo.borde_histeresis_mm
            or cv.luz_min_rel != nuevo.luz_min_rel):
        print("FALLO: Calibracion.cargar no tolera un JSON viejo")
        fallos += 1

    print()
    c12 = con_geometria(c, GEO12)
    for n, (seg, kw) in E.items():
        fallos += evaluar(n, seg, os.path.join(a.dir, n), c12 if kw.get("esc") == "ancha" else c)

    fallos += vacias_80mm(c)
    if vacia_telefono(c):
        print("FALLO: rocas falsas en la correa vacia (config. telefono)")
        fallos += 1
    fallos += calibracion_antigua(c, os.path.join(a.dir, "antigua"))
    fallos += calibracion_saturada(os.path.join(a.dir, "saturada"))
    fallos += margen_sobre_linea(c, [esc, S.Escena(seed=2), S.Escena(seed=3)])
    fallos += histeresis(c)
    res = tamano_minimo(c, esc)
    if res[14] < 95:
        print("FALLO: rocas de 14 mm no se detectan de forma confiable")
        fallos += 1
    if res[6] > 10:
        print("FALLO: rocas de 6 mm (bajo el kernel) no deberian detectarse")
        fallos += 1
    print("\nRESULTADO (simulacion):", "OK" if fallos == 0 else f"{fallos} fallos")
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
