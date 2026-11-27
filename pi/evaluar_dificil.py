#!/usr/bin/env python3
"""Evaluacion dificil: mismas metricas que evaluar_metricas.py con imagenes degradadas
(adversariales) y con casos en la frontera de los umbrales.

Calibra con las grabaciones LIMPIAS de evaluar_metricas.py (cal_normal y cal_detenida) y no
toca ningun umbral del detector: lo que falla aqui se reporta como falla.

Adversariales (cada degradacion sobre 5 escenas base: normal con carga, carga descentrada,
roca en borde, roca fuera y detenida con carga):
    ruido_20, ruido_35      ruido gaussiano de sigma 20 y 35 niveles de gris
    parpadeo                ganancia aleatoria +-22% por frame y bandas horizontales de +-15%
    desenfoque_3, _6        desenfoque gaussiano de sigma 3 y 6 px (sobre 1080x1440)
    brillo_alto             ganancia fija x1.30 (satura la correa)
    brillo_bajo, _muy_bajo  ganancia fija x0.55 y x0.40 (bajo luz_min_rel = 0.6 del calibrado)
    deriva_luz              luz del simulador bajando de 1.0 a 0.70 en 10 s
Frontera (correa de 80 mm: umbral de borde 6 mm, de carga 10 mm): margen de 4.5, 5.5, 6.5 y
7.5 mm; carga de 8.5, 9.5, 10.5 y 11.5 mm; rocas de 12 a 14 mm en la zona de borde y en el
fondo; rocas pegadas; rocas que cruzan una linea; frames sin lineas; luz a 0.65 del calibrado
con una roca fuera real.

Todas las cargas de roca de este archivo (centrada, descentrada, en_borde, caida) estan
escaladas a la correa de 80 mm: rocas de 12 a 25 mm, dentro de +-16 mm del centro en la carga
normal, 16 mm de desplazamiento en la descentrada, margen de 3 mm en la de borde y una roca
caida a 57 mm del eje (la imagen llega a +-70 mm).

Criterio de acierto con luz baja (escenarios con ganancia nominal bajo luz_min_rel, es decir
brillo_bajo y brillo_muy_bajo): con luz insuficiente el Clasificador no emite alarmas de roca
por diseno, asi que el estado esperado es la clase de movimiento (detenida si la velocidad
real es menor que 1 mm/s, si no normal) Y el frame debe traer luz_baja = True. Hay acierto
solo si se cumplen ambas; un estado de movimiento correcto sin el aviso cuenta como "otro".
Las alarmas reales de esas escenas (roca fuera, en borde, carga descentrada) se cuentan aparte
como suprimidas. Con parpadeo y deriva (luz media sobre 0.6) se usa la verdad normal de la
escena. En el caso frontera luz_065_fuera hay acierto solo con ROCA_FUERA y luz_baja = False.

    python3 evaluar_metricas.py generar          # una vez: crea cal_* limpias
    python3 evaluar_dificil.py generar [--dir D] [--cal DIR_METRICAS]   # reanudable
    python3 evaluar_dificil.py evaluar [--dir D] [--cal DIR_METRICAS]
    python3 evaluar_dificil.py luz [--dir D] [--sin_fondo]   # pruebas de luz independiente de la carga

Luz independiente de la carga (Agente E): el brillo de la correa se deriva del fondo lateral
(razon correa/fondo de la calibracion), no de la franja entre lineas, que una carga densa
oscurece. El comando `luz` prueba rocas tapando 30, 50 y 70% de la franja (sin aviso falso y
con las alarmas de roca activas) y la luz baja real (x0.55 y x0.40). Con --sin_fondo fuerza el
metodo antiguo de la franja, para comparar. Todo es de simulacion.
"""
import argparse
import csv
import json
import os
import sys
import tempfile
import time
from collections import Counter, defaultdict
from multiprocessing import Pool

import cv2
import numpy as np

import deteccion as D
import simulador as S
import analizar as A
import evaluar_metricas as M

CLASES, FPS, SALTAR, TOL = M.CLASES, M.FPS, M.SALTAR, M.TOL
BASE = os.path.join(tempfile.gettempdir(), "rockU_sint_dificil")
SALIDA = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "metricas_dificil"))

DEGRADACIONES = {
    "ruido_20": dict(sigma=20),
    "ruido_35": dict(sigma=35),
    "parpadeo": dict(flicker=1.5),
    "desenfoque_3": dict(blur=3.0),
    "desenfoque_6": dict(blur=6.0),
    "brillo_alto": dict(gain=1.30),
    "brillo_bajo": dict(gain=0.55),
    "brillo_muy_bajo": dict(gain=0.40),
    "deriva_luz": dict(luz=(1.0, 0.70)),     # la aplica el simulador, no perturbar()
}
BASES = ["normal", "descentrada", "borde", "fuera", "detenida"]
LUZ_MIN_REL = D.Calibracion.luz_min_rel   # 0.6
GEO = D.GEOMETRIA_DEFECTO                 # correa de 80 mm
X_FONDO = 57.0                            # centro (mm) de una roca caida sobre el fondo blanco
MARGEN_BORDE = 3.0                        # margen (mm) de las rocas de la zona de borde (umbral 6 mm)
MARGEN_PEGADAS = 3.0


def centrada(seed, vel, dur):
    """Carga normal: rocas de 12 a 22 mm repartidas en +-16 mm del centro (queda a mas de 10 mm
    del borde de la correa de 80 mm)."""
    return S.carga(seed, largo_mm=vel * dur + 700, y0_mm=-300, x_mm=0, x_std=7,
                   x_lim=(-16, 16), d_mm=(12, 22))


def descentrada(seed, vel, dur, lado, off=16.0, std=2.0, lim=3.0, d_mm=(12, 18)):
    """Carga corrida `off` mm hacia `lado` (+1 derecha, -1 izquierda); el umbral es 10 mm."""
    return S.carga(seed, largo_mm=vel * dur + 700, y0_mm=-300, x_mm=off * lado, x_std=std,
                   x_lim=sorted(((off - lim) * lado, (off + lim) * lado)), d_mm=d_mm)


def a_margen(seed, vel, dur, margen, lado, d_mm=(14, 20), paso=150.0):
    """Rocas cada ~paso mm con su punto exterior a `margen` mm del borde."""
    return M.a_margen(seed, vel, dur, margen, lado, d_mm=d_mm, paso=paso)


def en_borde(seed, vel, dur, lado, margen=MARGEN_BORDE, con_carga=True):
    """Rocas cada ~150 mm con su punto exterior a `margen` mm del borde, mas carga centrada."""
    return a_margen(seed + 100, vel, dur, margen, lado) + (centrada(seed, vel, dur) if con_carga else [])


def caida(x=X_FONDO, y=40, d=16):
    """Roca quieta sobre el fondo, fuera de la correa."""
    return M.caida(x, y, d)


def segs_base(base, seed, dur, luz=1.0):
    v = 0 if base == "detenida" else 100
    lado = 1 if seed % 2 == 0 else -1
    if base == "normal" or base == "detenida":
        r = centrada(seed, v, dur)
    elif base == "descentrada":
        r = descentrada(seed, v, dur + 1, lado)
        dur += 1
    elif base == "borde":
        r = en_borde(seed, v, dur, lado)
    else:
        r = centrada(seed, v, dur) + caida(X_FONDO * lado)
    return [dict(dur=dur, vel=v, rocas=r, luz=luz)]


def simetricas(seed, vel, dur, x, d_mm, paso=120.0):
    """Pares de rocas en +x y -x a la misma altura (carga centrada en promedio)."""
    rs = S.carga(seed, largo_mm=vel * dur + 700, y0_mm=-300, paso_mm=paso, x_mm=x, x_std=0, d_mm=d_mm)
    out = []
    for r in rs:
        out.append(r)
        out.append(S.RocaSim(x_mm=-r.x_mm, y_mm=r.y_mm, d_mm=r.d_mm, gris=r.gris, forma=r.forma + 1))
    return out


def pegadas_centro(seed, vel, dur):
    """Grupos de tres rocas de 16 mm que se tocan (centros a 13 mm)."""
    rng = np.random.default_rng(seed)
    out, y = [], -300.0
    while y < vel * dur + 400:
        x0 = rng.uniform(-8, 8)
        for dx in (-13, 0, 13):
            out.append(S.RocaSim(x_mm=float(x0 + dx), y_mm=float(y + rng.uniform(-3, 3)), d_mm=16.0,
                                 gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30))))
        y += 90
    return out


def pegadas_borde(seed, vel, dur):
    """Pares de rocas de 16 mm que se tocan: la exterior con margen de 3 mm."""
    rng = np.random.default_rng(seed)
    out, y, k = [], -300.0, 0
    while y < vel * dur + 400:
        lado = 1 if k % 2 == 0 else -1
        a = S.RocaSim(x_mm=0, y_mm=float(y), d_mm=16.0, gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30)))
        a.x_mm = float(M.x_para_margen(a, MARGEN_PEGADAS, lado))
        b = S.RocaSim(x_mm=a.x_mm - 13 * lado, y_mm=float(y + 2), d_mm=16.0, gris=float(rng.uniform(40, 80)),
                      forma=int(rng.integers(1 << 30)))
        out += [a, b]
        y += 150
        k += 1
    return out


def _agregar(E, n, nivel, g, segs, pert=None, esc=1, kw=None, deg=None, base=None, luz_baja=False,
             sin_aviso=False, **extra):
    E[n] = dict(nivel=nivel, g=g, segs=segs, pert=pert or {}, esc=esc, seed=1000 + len(E),
                kw=kw or {}, deg=deg, base=base, luz_baja=luz_baja, sin_aviso=sin_aviso, **extra)


def especificaciones():
    E = {}

    def add(n, nivel, g, segs, pert=None, **kw):
        _agregar(E, n, nivel, g, segs, pert, **kw)

    # ---- adversariales ----
    k = 0
    for deg, p in DEGRADACIONES.items():
        for base in BASES:
            k += 1
            dur = 10 if deg == "deriva_luz" else 6
            segs = segs_base(base, 500 + k, dur, luz=p.get("luz", 1.0))
            pert = {a: b for a, b in p.items() if a != "luz"}
            add(f"{deg}__{base}", "adversarial", deg, segs, pert, esc=1 + k % 3, deg=deg, base=base,
                luz_baja=p.get("gain", 1.0) < LUZ_MIN_REL)
    # ---- frontera ----
    v = 100
    for k, (mg, lado) in enumerate([(4.5, 1), (5.5, -1), (6.5, 1), (7.5, -1)]):
        add(f"margen_{str(mg).replace('.', '_')}_{'der' if lado > 0 else 'izq'}", "frontera", "margen_6mm",
            [(6, v, a_margen(600 + k, v, 6, mg, lado) + centrada(610 + k, v, 6))], esc=1 + k % 3)
    for k, (c, lado) in enumerate([(8.5, 1), (9.5, -1), (10.5, 1), (11.5, -1)]):
        add(f"carga_{str(c).replace('.', '_')}_{'der' if lado > 0 else 'izq'}", "frontera", "carga_10mm",
            [(7, v, descentrada(620 + k, v, 7, lado, off=c, std=1.5, lim=2.5, d_mm=(12, 16)))], esc=1 + k % 3)
    for k, d in enumerate([12, 13, 14]):
        add(f"chica_borde_{d}mm", "frontera", "roca_12_14mm",
            [(6, v, a_margen(630 + k, v, 6, 3.0, 1 if k % 2 == 0 else -1, d_mm=(d, d), paso=100))], esc=1 + k % 3)
    for k, d in enumerate([12, 14]):
        add(f"chica_fuera_{d}mm", "frontera", "roca_12_14mm",
            [(6, v, centrada(640 + k, v, 6) + caida(X_FONDO if k == 0 else -X_FONDO, d=d))], esc=2 + k)
    add("pegadas_centro", "frontera", "rocas_pegadas", [(6, v, pegadas_centro(650, v, 6))], esc=1)
    add("pegadas_borde", "frontera", "rocas_pegadas", [(6, v, pegadas_borde(651, v, 6))], esc=2)
    # rocas centradas sobre cada linea (x = dist_lineas_mm / 2 = 31 mm) y rocas en su borde interior
    add("cruza_linea_centro", "frontera", "cruza_linea",
        [(6, v, simetricas(660, v, 6, GEO.dist_lineas_mm / 2, (12, 14)))], esc=3)
    add("cruza_linea_interior", "frontera", "cruza_linea",
        [(6, v, simetricas(661, v, 6, GEO.dist_lineas_mm / 2 - 8, (12, 12)))], esc=1)
    add("sin_lineas_aislados", "frontera", "sin_lineas",
        [dict(dur=6, vel=v, rocas=centrada(670, v, 6), sin_lineas=list(range(5, 60, 6)))], esc=2)
    add("sin_lineas_rafaga_1s", "frontera", "sin_lineas",
        [dict(dur=6, vel=v, rocas=centrada(671, v, 6), sin_lineas=list(range(20, 30)))], esc=3)
    add("sin_lineas_3s", "frontera", "sin_lineas",
        [dict(dur=6, vel=v, rocas=centrada(672, v, 6), sin_lineas=list(range(15, 45)))], esc=1)
    add("luz_065_fuera", "frontera", "luz_065",
        [dict(dur=6, vel=v, rocas=centrada(680, v, 6) + caida(X_FONDO), luz=0.65)], esc=2, sin_aviso=True)
    return E


def cifras_luz_baja(fr, escena_ver, pred_raw, val):
    """Conteos por frame de las dos cifras de la luz baja real, contra la verdad de la ESCENA
    (la que incluye las alarmas de roca):
      con_aviso: acierto si el frame trae el aviso luz_baja O el estado confirmado coincide
                 con la verdad (el aviso cuenta como correcto);
      con_roca:  acierto solo si el estado confirmado coincide con la verdad de la escena
                 (hay que detectar la roca; el aviso no suma).
    Se cuentan aparte los frames cuya verdad es una alarma de roca ('_alarma')."""
    alarmas = ("roca_fuera", "roca_en_borde", "carga_descentrada")
    c = Counter()
    for i in val:
        ok = pred_raw[i] == escena_ver[i]
        aviso = bool(fr[i]["luz_baja"])
        c["n"] += 1
        c["con_aviso"] += aviso or ok
        c["con_roca"] += ok
        if escena_ver[i] in alarmas:
            c["n_alarma"] += 1
            c["con_aviso_alarma"] += aviso or ok
            c["con_roca_alarma"] += ok
    return c


def resumen_cifras_luz(c):
    """Cifras de cifras_luz_baja como fracciones (None si no hay frames)."""
    f = lambda a, b: (c[a] / c[b]) if c[b] else None
    return dict(frames=c["n"], con_aviso_correcto=f("con_aviso", "n"), exigiendo_roca=f("con_roca", "n"),
                frames_alarma=c["n_alarma"], con_aviso_correcto_solo_alarmas=f("con_aviso_alarma", "n_alarma"),
                exigiendo_roca_solo_alarmas=f("con_roca_alarma", "n_alarma"))


def verdad_efectiva(s, fr, meta):
    """(verdad, prediccion) por frame segun el criterio del docstring del modulo."""
    ver = meta["etiquetas_frame"][:len(fr)]
    pred = M.pred_de(fr)
    if s.get("luz_baja"):
        ver = ["detenida" if abs(vf["vel_mm_s"]) < 1.0 else "normal" for vf in meta["verdad_frame"][:len(fr)]]
        pred = [p if (f["luz_baja"] or p != v) else "otro" for p, f, v in zip(pred, fr, ver)]
    elif s.get("sin_aviso"):
        pred = [("otro" if f["luz_baja"] else p) for p, f in zip(pred, fr)]
    return ver, pred


def perturbar(img, k, n, p, rng):
    """Degradacion de un frame (imagen BGR uint8): contraste, desenfoque, ganancia fija,
    parpadeo (ganancia aleatoria y bandas) y ruido gaussiano, en ese orden."""
    h, w = img.shape[:2]
    f = img.astype(np.float32)
    if p.get("contraste", 1) != 1:
        f = 128 + (f - 128) * p["contraste"]
    if p.get("blur"):
        f = cv2.GaussianBlur(f, (0, 0), p["blur"])
    gain = p.get("gain", 1.0)
    if p.get("flicker"):
        gain *= 1 + rng.uniform(-0.15, 0.15) * p["flicker"]
        bandas = 1 + 0.10 * p["flicker"] * np.sin(2 * np.pi * np.arange(h) / 200 + rng.uniform(0, 6.28))
        f = f * bandas[:, None, None].astype(np.float32)
    f = f * gain
    if p.get("sigma"):
        f = f + rng.normal(0, p["sigma"], f.shape[:2]).astype(np.float32)[..., None]
    return np.clip(f, 0, 255).astype(np.uint8)


def _gen(args):
    nombre, s, base = args
    ruta = os.path.join(base, nombre)
    p = s["pert"]
    S.generar(ruta, s["segs"], nombre, escena=M.escena(s["esc"]), seed=s["seed"],
              calidad=95 if p else 85, **s["kw"])
    if p:
        prng = np.random.default_rng(s["seed"] + 7)
        with open(os.path.join(ruta, "indice.csv")) as f:
            arch = [r["archivo"] for r in csv.DictReader(f)]
        for k, a_ in enumerate(arch):
            ruta_f = os.path.join(ruta, a_)
            img = perturbar(cv2.imread(ruta_f), k, len(arch), p, prng)
            cv2.imwrite(ruta_f, img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    with open(os.path.join(ruta, "meta.json")) as f:
        meta = json.load(f)
    meta["pert"] = p
    with open(os.path.join(ruta, "meta.json"), "w") as f:
        json.dump(meta, f)
    return nombre


def cmd_generar(a):
    M.generar_todo(especificaciones(), a.dir, a.procesos, gen=_gen)


def cmd_evaluar(a):
    E = especificaciones()
    falt = [n for n in E if not os.path.exists(os.path.join(a.dir, n, "meta.json"))]
    if falt:
        sys.exit(f"faltan {len(falt)} escenarios; corre generar")
    if not os.path.exists(os.path.join(a.cal, "cal_normal", "meta.json")):
        sys.exit("faltan cal_normal / cal_detenida: corre 'evaluar_metricas.py generar' con --dir igual a --cal")
    t0 = time.time()
    cal = M.calibrar(a.cal, a.kernel)
    R = M.evaluar_carpetas(list(E), a.dir, cal, a.procesos)
    conf = {k_: {c: Counter() for c in CLASES} for k_ in ("todo", "adversarial", "frontera")}
    filas, ev, ec, eb = [], [], [], []
    luz = dict(roca_fuera_falsos=Counter(), frames_luz_baja_esperada=0, frames_con_aviso=0, alarmas_reales=0,
               alarmas_suprimidas=0, suprimidas_por_clase=Counter(), frames_luz_normal=0, avisos_falsos=0,
               avisos_falsos_por_escenario={}, cifra=Counter())
    por_deg, por_base, por_grupo = defaultdict(list), defaultdict(list), defaultdict(list)
    for n, s in E.items():
        fr, meta = R[n]
        ver, pred = verdad_efectiva(s, fr, meta)
        escena_ver = meta["etiquetas_frame"][:len(fr)]
        pred_raw = M.pred_de(fr)
        val = M.validos(escena_ver, saltar=M.saltar_de(meta))
        n_luz_baja = sum(fr[i]["luz_baja"] for i in val)
        alarmas = ("roca_fuera", "roca_en_borde", "carga_descentrada")
        # ROCA_FUERA confirmado sin roca fuera en la escena
        fuera_falsos = sum(pred_raw[i] == "roca_fuera" and escena_ver[i] != "roca_fuera" for i in val)
        luz["roca_fuera_falsos"][s["nivel"]] += fuera_falsos
        if s.get("luz_baja"):
            luz["frames_luz_baja_esperada"] += len(val)
            luz["frames_con_aviso"] += n_luz_baja
            sup = [i for i in val if escena_ver[i] in alarmas]
            luz["alarmas_reales"] += len(sup)
            luz["alarmas_suprimidas"] += sum(pred_raw[i] not in alarmas for i in sup)
            luz["suprimidas_por_clase"].update(escena_ver[i] for i in sup if pred_raw[i] not in alarmas)
            luz["cifra"].update(cifras_luz_baja(fr, escena_ver, pred_raw, val))
        else:
            luz["frames_luz_normal"] += len(val)
            luz["avisos_falsos"] += n_luz_baja
            if n_luz_baja:
                luz["avisos_falsos_por_escenario"][n] = n_luz_baja
        for i in val:
            conf["todo"][ver[i]][pred[i]] += 1
            conf[s["nivel"]][ver[i]][pred[i]] += 1
        err = Counter((ver[i], pred[i]) for i in val if pred[i] != ver[i])
        acc = 1 - sum(err.values()) / len(val)
        if s["nivel"] == "adversarial":
            e1, e2, e3 = M.errores_medicion(fr, meta, val)
            ev += e1
            ec += e2
            eb += e3
            por_deg[s["deg"]].append(acc)
            por_base[s["base"]].append(acc)
        por_grupo[s["g"]].append(acc)
        ver_c = Counter(ver[i] for i in val)
        filas.append(dict(escenario=n, nivel=s["nivel"], grupo=s["g"], validos=len(val), exactitud=round(acc, 4),
                          verdad=ver_c.most_common(1)[0][0] if ver_c else None,
                          frames_sin_lineas=sum(not fr[i]["lineas_ok"] for i in range(len(fr))),
                          frames_luz_baja=n_luz_baja, roca_fuera_falsos=fuera_falsos,
                          luz_rel_mediana=round(float(np.median([fr[i]["luz_rel"] for i in val if fr[i]["luz_rel"] is not None])), 3),
                          errores={f"{x}->{y}": c for (x, y), c in err.items()}))
    res = dict(condiciones=dict(
        fuente="simulador.py (datos sinteticos, sin correa real) con degradaciones aplicadas despues del render",
        calibracion_con="cal_normal y cal_detenida LIMPIAS de evaluar_metricas.py (sin recalibrar)",
        degradaciones={k: v for k, v in DEGRADACIONES.items()}, bases=BASES,
        exclusion=(f"primeros {SALTAR} frames ({M.SALTAR_DETENIDA} si parte con la correa detenida: la verdad "
                   f"confirmada tarda 2 s) y +-{TOL} frames de cada cambio de la verdad"),
        kernel_apertura_mm=cal.kernel_apertura_mm, geometria=cal.geometria.a_dict(), mm_px_simulado=S.MM_PX,
        criterio_luz_baja=("escenarios con ganancia nominal bajo luz_min_rel (brillo_bajo x0.55 y brillo_muy_bajo x0.40): "
                           "estado esperado = clase de movimiento (detenida si vel < 1 mm/s, si no normal) Y luz_baja = True; "
                           "estado correcto sin aviso cuenta como 'otro'. Parpadeo y deriva usan la verdad de la escena. "
                           "luz_065_fuera: acierto solo con ROCA_FUERA y luz_baja = False"),
        luz_min_rel=cal.luz_min_rel,
        n_adversariales=sum(s["nivel"] == "adversarial" for s in E.values()),
        n_frontera=sum(s["nivel"] == "frontera" for s in E.values()),
        n_frames_generados=sum(M.n_frames(s) for s in E.values()),
        persistencia_frames=M.PERSIST, fps=FPS), calibracion=cal.a_dict())
    for k_, cf in conf.items():
        res[k_] = M.resumen_conf(cf)
    agr = lambda d: {g: dict(media=float(np.mean(v)), minimo=float(np.min(v)), n=len(v)) for g, v in d.items()}
    res["exactitud_por_degradacion"] = agr(por_deg)
    res["exactitud_por_base"] = agr(por_base)
    res["exactitud_por_grupo"] = agr(por_grupo)
    res["error_velocidad_pct"] = M.stats(ev)
    res["error_carga_lat_mm"] = M.stats(ec)
    res["error_borde_escenas_mm"] = M.stats(eb)
    fe = luz["frames_luz_baja_esperada"]
    res["luz"] = dict(
        roca_fuera_falsos=dict(luz["roca_fuera_falsos"]),
        tasa_aviso_luz_baja=luz["frames_con_aviso"] / fe if fe else None,
        frames_luz_baja_esperada=fe, frames_con_aviso=luz["frames_con_aviso"],
        alarmas_reales_en_luz_baja=luz["alarmas_reales"], alarmas_suprimidas=luz["alarmas_suprimidas"],
        suprimidas_por_clase=dict(luz["suprimidas_por_clase"]),
        nota_suprimidas="por diseno: con luz_baja el Clasificador no emite alarmas de roca",
        avisos_luz_baja_falsos=luz["avisos_falsos"], frames_luz_normal=luz["frames_luz_normal"],
        avisos_falsos_por_escenario=luz["avisos_falsos_por_escenario"],
        acierto_luz_baja=resumen_cifras_luz(luz["cifra"]))
    res["fallas"] = [f for f in sorted(filas, key=lambda r: r["exactitud"]) if f["exactitud"] < 0.95]
    res["escenarios"] = filas
    os.makedirs(a.salida, exist_ok=True)
    with open(os.path.join(a.salida, "metricas_dificil.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, ensure_ascii=False)
    with open(os.path.join(a.salida, "escenarios_dificil.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)
    figuras(res, a.salida)
    for nombre in ("todo", "adversarial", "frontera"):
        x = res[nombre]
        print(f"\n== {nombre}: exactitud {100 * x['exactitud']:.2f}%  macro-F1 {x['macro_f1']:.3f}  ({x['frames']} frames)")
        for c in CLASES:
            q = x["clases"][c]
            f = lambda v: "  -  " if v is None else f"{v:.3f}"
            print(f"  {c:18s} P {f(q['precision'])} R {f(q['recall'])} F1 {f(q['f1'])} n={q['soporte']}")
        print("  confusion:", {c: {p: m for p, m in d.items() if m} for c, d in x["confusion"].items()})
    print("\npor degradacion:", {g: round(v["media"], 3) for g, v in res["exactitud_por_degradacion"].items()})
    print("por base:", {g: round(v["media"], 3) for g, v in res["exactitud_por_base"].items()})
    print("por grupo:", {g: round(v["media"], 3) for g, v in res["exactitud_por_grupo"].items()})
    print("luz:", res["luz"])
    for k in ("error_velocidad_pct", "error_carga_lat_mm", "error_borde_escenas_mm"):
        print(k, {a_: (round(b, 3) if isinstance(b, float) else b) for a_, b in res[k].items()})
    print("\nescenarios:")
    for r in filas:
        print(f"  {r['escenario']:26s} {r['verdad'] or '':18s} {100 * r['exactitud']:5.1f}%  luz {r['luz_rel_mediana']} "
              f"aviso={r['frames_luz_baja']} fuera_falsos={r['roca_fuera_falsos']} sin_lineas={r['frames_sin_lineas']} {r['errores']}")
    print(f"\ntotal {time.time() - t0:.0f}s")


# ---------------------------------------------------------------------------
# Luz independiente de la carga: carga densa y luz baja real
# ---------------------------------------------------------------------------
def campo_denso(seed, cobertura, largo_mm=1300.0, y0_mm=-300.0, x_max=33.5, d_mm=(12.0, 22.0)):
    """Rocas de 12 a 22 mm repartidas al azar (pueden solaparse) sobre la correa hasta tapar
    `cobertura` (0 a 1) de la franja entre las lineas (|x| < dist_lineas/2 - 0.75 * ancho_linea,
    la misma que mide brillo_franja), a lo largo de largo_mm. Todas quedan con su punto
    exterior a |x| <= x_max (margen de 6.5 mm al borde de la correa de 80 mm), asi que no son
    alarma de borde. Devuelve (rocas, cobertura_lograda)."""
    rng = np.random.default_rng(seed)
    xf = GEO.dist_lineas_mm / 2 - 0.75 * GEO.ancho_linea_mm
    res = 0.5                                              # mm por celda del mapa de cobertura
    nx, ny = int(2 * 40 / res), int(largo_mm / res)
    mapa = np.zeros((ny, nx), np.uint8)
    cx = (np.arange(nx) + 0.5) * res - 40
    franja = np.abs(cx) < xf
    rocas, cob = [], 0.0
    while cob < cobertura:
        d = float(rng.uniform(*d_mm))
        r = S.RocaSim(x_mm=0.0, d_mm=d, gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30)))
        p = r.poligono()
        ext = float(np.abs(p[:, 0]).max())
        r.x_mm = float(rng.uniform(-(x_max - ext), x_max - ext))
        r.y_mm = float(y0_mm + rng.uniform(0, largo_mm))
        pts = np.round(np.stack([(p[:, 0] + r.x_mm + 40) / res, (p[:, 1] + r.y_mm - y0_mm) / res], 1) * 16).astype(np.int32)
        cv2.fillPoly(mapa, [pts], 1, cv2.LINE_8, 4)
        rocas.append(r)
        cob = float(mapa[:, franja].mean())
    return rocas, cob


COBERTURAS = (0.30, 0.50, 0.70)


def especificaciones_luz():
    """Escenarios de las pruebas de luz (mas la calibracion limpia propia).
    carga_densa: rocas tapando 30, 50 y 70% de la franja con luz normal, solas, con una roca
    caida en el fondo (debe dar ROCA_FUERA) y con rocas en la zona de borde (ROCA_EN_BORDE):
    ningun aviso de luz baja y las alarmas activas. luz_baja_real: las escenas base con ganancia
    0.55 y 0.40 del brillo nominal (las mismas del set dificil). luz_065: 0.65 con roca fuera."""
    E = {}
    v = 100
    _agregar(E, "cal_normal", "cal", "cal", [(6, v)])
    _agregar(E, "cal_detenida", "cal", "cal", [(6, 0)])
    for k, c in enumerate(COBERTURAS):
        rocas, cob = campo_denso(700 + k, c)
        tag = f"densa{int(round(100 * c))}"
        lado = 1 if k % 2 == 0 else -1
        _agregar(E, f"{tag}_normal", "luz", "carga_densa", [(6, v, rocas)], esc=1 + k % 3, cobertura=cob)
        _agregar(E, f"{tag}_fuera", "luz", "carga_densa", [(6, v, rocas + caida(X_FONDO * lado))],
                 esc=1 + k % 3, cobertura=cob)
        _agregar(E, f"{tag}_borde", "luz", "carga_densa",
                 [(6, v, rocas + a_margen(710 + k, v, 6, MARGEN_BORDE, -lado))], esc=1 + k % 3, cobertura=cob)
    # estres (informativo, fuera de lo pedido): 90 y 97% de la franja tapada
    for k, c in enumerate((0.90, 0.97)):
        rocas, cob = campo_denso(720 + k, c)
        tag = f"densa{int(round(100 * c))}"
        _agregar(E, f"{tag}_normal", "luz", "carga_densa_estres", [(6, v, rocas)], esc=1 + k, cobertura=cob)
        _agregar(E, f"{tag}_fuera", "luz", "carga_densa_estres", [(6, v, rocas + caida(X_FONDO))], esc=1 + k,
                 cobertura=cob)
    full = especificaciones()
    for n, sp in full.items():
        if sp["deg"] in ("brillo_bajo", "brillo_muy_bajo"):
            E[n] = dict(sp, nivel="luz", g="luz_baja_real")
    E["luz_065_fuera"] = dict(full["luz_065_fuera"], nivel="luz", g="luz_065")
    return E


def _eval_luz(args):
    """Como evaluar_metricas._eval pero guarda tambien luz_fuente por frame."""
    carpeta, cal_d = args
    cal = D.Calibracion(**cal_d)
    det, clf = D.Detector(cal), D.Clasificador(cal, persist=M.PERSIST)
    out = []
    for t, ruta in A.cargar_carpeta(carpeta, FPS):
        img = cv2.imread(ruta)
        if img is None:
            continue
        m = det.procesar(img, t)
        i = clf.actualizar(m)
        out.append(dict(estado=i["estado"], luz_baja=bool(i["luz_baja"]), luz_fuente=i["luz_fuente"],
                        luz_rel=None if i["luz_rel"] != i["luz_rel"] else float(i["luz_rel"]),
                        lineas_ok=m.lineas_ok, n_rocas=m.n_rocas))
    return os.path.basename(carpeta), out, A.cargar_meta(carpeta)


def cmd_luz(a):
    """Pruebas de luz: carga densa sin aviso falso y con alarmas; luz baja real con aviso.
    Todo es de simulacion. --sin_fondo fuerza el metodo antiguo (brillo de la franja)."""
    E = especificaciones_luz()
    M.generar_todo(E, a.dir, a.procesos, gen=_gen)
    cal = M.calibrar(a.dir, a.kernel)
    if a.sin_fondo:
        cal.razon_correa_fondo = None
        cal.brillo_fondo = cal.brillo_correa
    print("calibracion: brillo_correa %.1f brillo_fondo %.1f razon %s" % (
        cal.brillo_correa, cal.brillo_fondo, cal.razon_correa_fondo), flush=True)
    nombres = [n for n, sp in E.items() if sp["g"] != "cal"]
    with Pool(a.procesos) as p:
        R = {n: (fr, meta) for n, fr, meta in p.map(_eval_luz, [(os.path.join(a.dir, n), cal.a_dict()) for n in nombres])}
    alarmas = ("roca_fuera", "roca_en_borde", "carga_descentrada")
    out, agr = {}, {"luz_baja_real": Counter(), "luz_065": Counter()}
    for n in nombres:
        sp = E[n]
        fr, meta = R[n]
        ver = meta["etiquetas_frame"][:len(fr)]
        pred = M.pred_de(fr)
        val = M.validos(ver, saltar=M.saltar_de(meta))
        aviso = sum(fr[i]["luz_baja"] for i in val)
        ok = sum(pred[i] == ver[i] for i in val)
        fuentes = Counter(fr[i]["luz_fuente"] for i in val)
        lr = [fr[i]["luz_rel"] for i in val if fr[i]["luz_rel"] is not None]
        fila = dict(grupo=sp["g"], validos=len(val), verdad=Counter(ver[i] for i in val).most_common(1)[0][0],
                    cobertura=sp.get("cobertura"), frames_con_aviso=aviso, acierto_estado=ok / len(val),
                    luz_rel_mediana=float(np.median(lr)) if lr else None, luz_fuente=dict(fuentes))
        if sp["g"] == "luz_baja_real":
            fila.update(resumen_cifras_luz(cifras_luz_baja(fr, ver, pred, val)))
            agr[sp["g"]].update(cifras_luz_baja(fr, ver, pred, val))
        out[n] = fila
        extra = ""
        if sp["g"] == "luz_baja_real":
            extra = f"  con_aviso {100 * fila['con_aviso_correcto']:.1f}%  exigiendo_roca {100 * fila['exigiendo_roca']:.1f}%"
        print(f"  {n:34s} {sp['g']:14s} verdad {fila['verdad']:18s} cob {sp.get('cobertura') or 0:.2f} "
              f"aviso {aviso:3d}/{len(val)} estado_ok {100 * ok / len(val):5.1f}% luz_rel {fila['luz_rel_mediana']:.2f} "
              f"{dict(fuentes)}{extra}", flush=True)
    resumen = {}
    for nivel in ("brillo_bajo", "brillo_muy_bajo"):
        c = Counter()
        for n in nombres:
            if n.startswith(nivel + "__"):
                fr, meta = R[n]
                ver = meta["etiquetas_frame"][:len(fr)]
                c.update(cifras_luz_baja(fr, ver, M.pred_de(fr), M.validos(ver, saltar=M.saltar_de(meta))))
        resumen[nivel] = resumen_cifras_luz(c)
    resumen["ambos"] = resumen_cifras_luz(agr["luz_baja_real"])
    dens = [n for n in nombres if E[n]["g"] == "carga_densa"]
    resumen["carga_densa_avisos_falsos"] = sum(out[n]["frames_con_aviso"] for n in dens)
    resumen["carga_densa_frames"] = sum(out[n]["validos"] for n in dens)
    resumen["carga_densa_acierto_estado"] = float(np.mean([out[n]["acierto_estado"] for n in dens]))
    print("\nresumen:", json.dumps(resumen, indent=1))
    ruta = os.path.join(a.dir, "pruebas_luz" + ("_sin_fondo" if a.sin_fondo else "") + ".json")
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(dict(fuente="simulacion (simulador.py)", metodo="franja" if a.sin_fondo else "fondo lateral",
                       calibracion=cal.a_dict(), escenarios=out, resumen=resumen), f, indent=1, ensure_ascii=False)
    print("guardado", ruta)
    if a.salida:
        os.makedirs(a.salida, exist_ok=True)
        with open(os.path.join(a.salida, os.path.basename(ruta)), "w", encoding="utf-8") as f:
            json.dump(dict(fuente="simulacion (simulador.py)", metodo="franja" if a.sin_fondo else "fondo lateral",
                           kernel_apertura_mm=cal.kernel_apertura_mm, calibracion=cal.a_dict(), escenarios=out,
                           resumen=resumen), f, indent=1, ensure_ascii=False)
        print("guardado tambien en", a.salida)


def figuras(r, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    GR = "#6b6b6b"
    NOTA = "Datos de simulación (simulador.py) con degradaciones artificiales, sin correa real."
    cols = CLASES + ["otro"]
    x = r["todo"]
    Mx = np.array([[x["confusion"][c][p] for p in cols] for c in CLASES], float)
    Mn = Mx / np.maximum(Mx.sum(1, keepdims=True), 1)
    fig, ax = plt.subplots(figsize=(8.4, 5.6))
    ax.imshow(Mn, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels([c.replace("_", "\n") for c in cols], fontsize=9)
    ax.set_yticks(range(len(CLASES)))
    ax.set_yticklabels([c.replace("_", " ") for c in CLASES])
    ax.set_xlabel("Estado confirmado")
    ax.set_ylabel("Verdad del simulador")
    ax.spines[:].set_visible(False)
    for i in range(len(CLASES)):
        for j in range(len(cols)):
            ax.text(j, i, f"{int(Mx[i, j])}\n{100 * Mn[i, j]:.1f}%", ha="center", va="center", fontsize=8,
                    color="white" if Mn[i, j] > .5 else "#222")
    ax.set_title(f"Matriz de confusión, set difícil ({x['frames']} frames)")
    fig.text(0.01, 0.01, NOTA, fontsize=8, color=GR)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(os.path.join(out, "matriz_confusion_dificil.png"), dpi=200)
    plt.close(fig)
    fs = sorted(r["escenarios"], key=lambda q: q["exactitud"])
    fig, ax = plt.subplots(figsize=(8, 13))
    col = {"adversarial": "#2a6fb0", "frontera": "#d9822b"}
    ax.barh([q["escenario"] for q in fs], [100 * q["exactitud"] for q in fs], color=[col[q["nivel"]] for q in fs])
    ax.set_xlim(0, 100)
    ax.set_xlabel("Exactitud por frame (%)")
    ax.tick_params(axis="y", labelsize=7)
    ax.legend(handles=[Patch(color=c, label=g) for g, c in col.items()], frameon=False, loc="upper center",
              bbox_to_anchor=(0.45, -0.04), ncol=2, fontsize=9)
    ax.invert_yaxis()
    ax.set_title("Exactitud por escenario (peores arriba)")
    fig.text(0.01, 0.005, NOTA, fontsize=8, color=GR)
    fig.tight_layout(rect=(0, 0.015, 1, 1))
    fig.savefig(os.path.join(out, "exactitud_por_escenario.png"), dpi=200)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for nombre, f in (("generar", cmd_generar), ("evaluar", cmd_evaluar), ("luz", cmd_luz)):
        p = sub.add_parser(nombre)
        p.add_argument("--dir", default=BASE if nombre != "luz" else BASE + "_luz")
        p.add_argument("--cal", default=M.BASE, help="carpeta de evaluar_metricas.py con cal_normal y cal_detenida")
        p.add_argument("--procesos", type=int, default=max(1, min(14, (os.cpu_count() or 2) - 1)))
        p.set_defaults(f=f)
    sub.choices["evaluar"].add_argument("--salida", default=SALIDA)
    sub.choices["luz"].add_argument("--salida", default=None, help="carpeta donde copiar pruebas_luz.json (docs/metricas_dificil)")
    for nm in ("evaluar", "luz"):
        sub.choices[nm].add_argument("--kernel", type=float, default=None,
                                     help="kernel_apertura_mm para la evaluacion (por defecto el del detector)")
    sub.choices["luz"].add_argument("--sin_fondo", action="store_true",
                                    help="fuerza el metodo antiguo: brillo de la correa por la franja entre lineas")
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
