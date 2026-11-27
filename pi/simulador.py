"""Simulador de correa a escala con carga de rocas: genera carpetas de frames con el mismo
formato que grabar.py. Todo lo que produce es de SIMULACION (meta.json lo marca).

Geometria: toda la geometria sale de deteccion.GeometriaCorrea (parametro `geo` de Escena,
por defecto GEOMETRIA_DEFECTO): correa blanca de 80 mm centrada en la imagen (no se desplaza
ni gira), dos lineas negras longitudinales de 6 mm con el centro a 9 mm de cada borde,
marcas transversales de cinta (ancho_marca_mm, pasos_marcas_mm, periodo 325 mm) que cruzan
el ancho entre las lineas, laterales de MDF de 5,5 mm como franja oscura delgada (gris tipo
MDF marron, 90 a 130) pegada por fuera de cada borde y fondo blanco mate (cartulina) mas
alla. Correa gris 205 (con el gradiente de luz de +-15% a lo largo de la imagen queda entre
~175 y ~235, sin saturar). Camara mirando hacia abajo, 0.13 mm/px, 1080x1440 (vista de unos
140 mm de ancho y 187 mm a lo largo, menos que el periodo de marcas).

Las marcas pueden ser irregulares (las de la geometria), regulares (cada 50 mm) o mas
anchas (por ejemplo 12 mm) para probar la clasificacion marca/roca por forma.

Rocas: poligonos irregulares oscuros (gris 40 a 80, mas claros que la cinta de referencia,
gris 18), de 12 a 25 mm. Las rocas de la correa avanzan con ella; las rocas `fija=True`
quedan quietas en la imagen (caidas sobre el fondo). Coordenadas: x_mm lateral desde el eje
de la correa (positivo a la derecha de la imagen); y_mm longitudinal. Para rocas de la
correa, y_mm es la posicion sobre la correa y la roca aparece en la fila Y = y_mm - s
(s = avance de la correa, Y = 0 es el centro de la imagen, positivo hacia abajo). Para
rocas fijas, y_mm es directamente Y.

Velocidad: constante (numero) o variable (arreglo por frame, ver perfil_manivela). Los
umbrales de la verdad (borde, carga, detencion) se leen de deteccion.Calibracion() por
defecto.
"""
import csv
import json
import math
import os
from dataclasses import dataclass

import cv2
import numpy as np

import deteccion as D

GEO = D.GEOMETRIA_DEFECTO
MM_PX = 0.13
W, H = 1080, 1440
ANCHO_CORREA_MM = GEO.ancho_correa_mm   # alias de la geometria por defecto (no es un numero fijo)
PASO_REGULAR_MM = 50.0      # separacion de las marcas en el modo "regular"
VENTANA_CARGA_S = 5.0       # igual que deteccion.VENTANA_CARGA_S (verdad de CARGA_DESCENTRADA)
D_ROCA_MM = (12.0, 25.0)    # diametros de roca del modelo
RES1D = 0.1


@dataclass
class RocaSim:
    """Roca del simulador. d_mm es el diametro equivalente (mismo area que un circulo)."""
    x_mm: float
    y_mm: float = 0.0
    d_mm: float = 18.0
    fija: bool = False      # True: quieta en la imagen (caida sobre el fondo)
    gris: float = 60.0      # 40 a 80
    forma: int = 0          # semilla de la forma irregular
    irregular: float = 0.25

    def poligono(self):
        """Vertices (N, 2) en mm relativos al centro, escalados a area pi*(d/2)^2."""
        rng = np.random.default_rng(self.forma)
        th = np.linspace(0, 2 * np.pi, 32, endpoint=False)
        r = np.ones_like(th)
        for k in (2, 3, 4, 5):
            r += self.irregular / k * rng.normal() * np.cos(k * th + rng.uniform(0, 2 * np.pi))
        r = np.clip(r, 0.5, None)
        p = np.stack([r * np.cos(th), r * np.sin(th)], 1)
        x, y = p[:, 0], p[:, 1]
        area = 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))
        return p * (self.d_mm / 2) * math.sqrt(math.pi / area)


def _roca(r):
    return r if isinstance(r, RocaSim) else RocaSim(**r)


def carga(seed=0, largo_mm=1000.0, paso_mm=60.0, x_mm=0.0, x_std=6.0, d_mm=D_ROCA_MM,
          y0_mm=-250.0, x_lim=None):
    """Rocas sobre la correa repartidas cada ~paso_mm a lo largo de largo_mm desde y0_mm,
    con posicion lateral normal(x_mm, x_std) recortada a x_lim=(min, max) y diametro
    uniforme en d_mm (12 a 25 mm por defecto)."""
    rng = np.random.default_rng(seed)
    out, y = [], y0_mm
    while y < y0_mm + largo_mm:
        x = rng.normal(x_mm, x_std)
        if x_lim:
            x = float(np.clip(x, *x_lim))
        out.append(RocaSim(x_mm=float(x), y_mm=float(y), d_mm=float(rng.uniform(*d_mm)),
                           gris=float(rng.uniform(40, 80)), forma=int(rng.integers(1 << 30))))
        y += paso_mm * rng.uniform(0.7, 1.3)
    return out


GRIS_CORREA = 205.0          # gris de la correa antes del gradiente de luz
GRADIENTE = 0.15             # gradiente de luz a lo largo de la imagen (+-15%)
GRIS_MDF = (90.0, 130.0)     # rango del gris de los laterales de MDF (marron visto en gris)


def _pos_marcas(marcas, geo):
    """(posiciones de las marcas dentro del periodo, periodo) en mm.
    marcas: "irregular" (pasos_marcas_mm de la geometria), "regular" (cada PASO_REGULAR_MM),
    None (sin marcas), un numero (paso regular en mm) o una secuencia de pasos."""
    if marcas is None:
        return np.zeros(0), geo.periodo_marcas_mm
    if isinstance(marcas, str):
        if marcas == "irregular":
            pasos = list(geo.pasos_marcas_mm)
        elif marcas == "regular":
            pasos = [PASO_REGULAR_MM]
        else:
            raise ValueError(f"marcas desconocidas: {marcas}")
    elif isinstance(marcas, (int, float)):
        pasos = [float(marcas)]
    else:
        pasos = [float(p) for p in marcas]
    per = float(sum(pasos))
    pos = np.concatenate([[0.0], np.cumsum(pasos[:-1])]).astype(float)
    return pos, per


class Escena:
    def __init__(self, seed=0, mm_px=MM_PX, w=W, h=H, fondo=None, correa=GRIS_CORREA, geo=None,
                 marcas="irregular", ancho_marca_mm=None, laterales=True, gris_mdf=None):
        """`geo`: GeometriaCorrea (por defecto GEOMETRIA_DEFECTO). `fondo`: gris medio del
        fondo blanco mate (por defecto 200 a 215 segun la semilla). `correa`: gris de la
        correa antes del gradiente (GRIS_CORREA; con 250 o mas la correa satura y calibrar()
        la rechaza). `marcas`: "irregular" (las de la geometria), "regular" (cada 50 mm), un
        paso en mm, una secuencia de pasos o None. `ancho_marca_mm`: ancho de las marcas
        (por defecto el de la geometria; por ejemplo 12 para marcas anchas). `laterales`:
        dibuja los laterales de MDF (ancho_lateral_mm por fuera de cada borde); `gris_mdf`:
        gris medio del MDF (por defecto 90 a 130 segun la semilla)."""
        rng = np.random.default_rng(seed)
        self.geo = geo or GEO
        g = self.geo
        self.mm_px, self.w, self.h = mm_px, w, h
        self.correa = float(correa)
        self.ancho_marca_mm = float(g.ancho_marca_mm if ancho_marca_mm is None else ancho_marca_mm)
        xs = (np.arange(w) - (w - 1) / 2) * mm_px
        ys = (np.arange(h) - (h - 1) / 2) * mm_px
        X, Y = np.meshgrid(xs.astype(np.float32), ys.astype(np.float32))
        self.X, self.Y = X, Y
        # fondo blanco mate (cartulina) con textura estatica leve y manchas muy tenues
        f = float(fondo if fondo is not None else rng.uniform(200, 215))
        peq = rng.normal(0, 1, (36, 48)).astype(np.float32)
        bg = cv2.resize(peq, (w, h), interpolation=cv2.INTER_CUBIC) * 2.5 + f
        bg += rng.normal(0, 1.5, (h, w)).astype(np.float32)
        for _ in range(4):
            x0, y0 = int(rng.uniform(0, w * 0.9)), int(rng.uniform(0, h * 0.9))
            bg[y0:y0 + int(rng.uniform(60, 180)), x0:x0 + int(rng.uniform(60, 180))] -= rng.uniform(2, 5)
        # laterales de MDF: franja oscura delgada pegada por fuera de cada borde, estaticos
        # (no avanzan con la correa), con veta leve a lo largo
        au = np.abs(X)
        self.mdf = (au > g.medio_mm) & (au <= g.medio_mm + g.ancho_lateral_mm) if laterales \
            else np.zeros(X.shape, bool)
        gm = float(gris_mdf if gris_mdf is not None else rng.uniform(*GRIS_MDF))
        veta = cv2.resize(rng.normal(0, 1, (24, 6)).astype(np.float32), (w, h),
                          interpolation=cv2.INTER_CUBIC) * 5.0
        mdf = gm + veta + rng.normal(0, 3, (h, w)).astype(np.float32)
        bg[self.mdf] = mdf[self.mdf]
        self.bg = np.clip(bg, 0, 255).astype(np.float32)
        self.belt = au <= g.medio_mm
        self.lineas = np.abs(au - g.dist_lineas_mm / 2) <= g.ancho_linea_mm / 2
        # perfil 1D de las marcas transversales a lo largo del periodo
        self.pos_marcas, self.periodo = _pos_marcas(marcas, g)
        n = max(1, int(self.periodo / RES1D))
        t = np.arange(n) * RES1D
        if len(self.pos_marcas):
            d = np.abs(t[:, None] - self.pos_marcas[None, :])
            d = np.minimum(d, self.periodo - d)
            self.barras1d = (d < self.ancho_marca_mm / 2).any(axis=1)
        else:
            self.barras1d = np.zeros(n, bool)
        self.n1d = n
        # las marcas cruzan el ancho entre las lineas (hasta el centro de cada linea)
        self.ancho_marca_x = g.dist_lineas_mm / 2
        self.grad = (1 + GRADIENTE * (self.Y / (h * mm_px / 2))).astype(np.float32)
        self._poly = {}

    def _pintar_rocas(self, img, rocas, s, rng):
        """Pinta rocas sobre img (float32). Las de la correa en Y = y_mm - s."""
        mp, w, h = self.mm_px, self.w, self.h
        for r in rocas:
            Y = r.y_mm if r.fija else r.y_mm - s
            if abs(Y) > h * mp / 2 + r.d_mm:
                continue
            key = (r.forma, r.d_mm, r.irregular)
            if key not in self._poly:
                self._poly[key] = r.poligono()
            p = self._poly[key]
            px = (p[:, 0] + r.x_mm) / mp + (w - 1) / 2
            py = (p[:, 1] + Y) / mp + (h - 1) / 2
            pts = np.round(np.stack([px, py], 1) * 16).astype(np.int32)
            x0, y0 = max(0, int(px.min()) - 2), max(0, int(py.min()) - 2)
            x1, y1 = min(w, int(px.max()) + 3), min(h, int(py.max()) + 3)
            if x1 <= x0 or y1 <= y0:
                continue
            m = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv2.fillPoly(m, [pts - np.array([x0 * 16, y0 * 16])], 1, cv2.LINE_8, 4)
            sub = img[y0:y1, x0:x1]
            tex = r.gris + rng.normal(0, 6, sub.shape).astype(np.float32)
            sub[m > 0] = tex[m > 0]

    def render(self, s, vel_mm_s=0.0, exp_s=0.03, rng=None, calidad=85, rocas=None,
               luz=1.0, lineas=True):
        """JPEG (bytes) del frame con la correa avanzada `s` mm.

        rocas: lista de RocaSim (o dicts con sus campos). luz: factor global de brillo
        (deriva de luz). lineas=False dibuja la correa sin las dos lineas (frame sin regla)."""
        rng = rng or np.random.default_rng(0)
        rocas = [_roca(r) for r in (rocas or [])]
        v = self.Y + s
        img = self.bg.copy()
        img[self.belt] = self.correa
        vm = np.mod(v, self.periodo)
        idx = (vm * (1 / RES1D)).astype(np.int32) % self.n1d
        dark = (np.abs(self.X) <= self.ancho_marca_x) & self.barras1d[idx]
        if lineas:
            dark |= self.lineas
        img[dark & self.belt] = 18
        self._pintar_rocas(img, [r for r in rocas if not r.fija], s, rng)
        L = int(round(vel_mm_s * exp_s / self.mm_px))
        if L >= 2:   # desenfoque de movimiento: correa y su carga (el fondo es casi liso)
            img = cv2.filter2D(img, -1, np.ones((L, 1), np.float32) / L)
        self._pintar_rocas(img, [r for r in rocas if r.fija], s, rng)
        img = cv2.GaussianBlur(img, (0, 0), 1.2)
        img = img * (self.grad * luz) + rng.normal(0, 3, img.shape).astype(np.float32)
        img = np.clip(img, 0, 255).astype(np.uint8)
        bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, calidad])
        return buf.tobytes()

    def rocas_visibles(self, rocas, s):
        """Verdad geometrica de las rocas cuyo centro cae dentro de la imagen."""
        out = []
        medio = self.geo.medio_mm
        for r in map(_roca, rocas or []):
            Y = r.y_mm if r.fija else r.y_mm - s
            if abs(Y) > self.h * self.mm_px / 2:
                continue
            p = r.poligono()
            margen = medio - float(np.abs(p[:, 0] + r.x_mm).max())
            out.append(dict(x_mm=round(r.x_mm, 2), y_mm=round(float(Y), 2), d_mm=round(r.d_mm, 2),
                            area_mm2=round(math.pi * r.d_mm ** 2 / 4, 1),
                            margen_mm=round(margen, 2), fuera=abs(r.x_mm) > medio, fija=r.fija))
        return out


def umbrales_verdad():
    """(borde_margen_mm, carga_max_mm, umbral_vel_mm_s, persistencia_detenida_s) de la
    Calibracion por defecto del detector. Los campos nuevos del contrato v2 que la
    Calibracion todavia no tenga toman el valor del contrato (15 mm/s y 2 s)."""
    c = D.Calibracion()
    return (c.borde_margen_mm, c.carga_max_mm, getattr(c, "umbral_vel_mm_s", 15.0),
            getattr(c, "persistencia_detenida_s", 2.0))


def estado_verdad(vel, rocas_vis, carga_lat, detenida=None):
    """Estado esperado (en minusculas) con la misma prioridad que el Clasificador y los
    umbrales de la Calibracion por defecto. detenida: True/False si ya se decidio (la
    persistencia de DETENIDA la aplica generar); None usa vel < umbral_vel_mm_s."""
    borde, cmax, umbral, _ = umbrales_verdad()
    if any(r["fuera"] for r in rocas_vis):
        return "roca_fuera"
    if any(r["margen_mm"] < borde for r in rocas_vis):
        return "roca_en_borde"
    if carga_lat is not None and abs(carga_lat) > cmax:
        return "carga_descentrada"
    if (abs(vel) < umbral) if detenida is None else detenida:
        return "detenida"
    return "normal"


def perfil_manivela(dur_s, fps=10.0, seed=0, vel_mm_s=(40.0, 150.0), paradas=(),
                    ondulacion=0.10, geo=None):
    """Velocidad (mm/s por frame) de una correa movida a mano con manivela: arreglo de
    round(dur_s * fps) valores.

    La velocidad deambula entre vel_mm_s (4 a 15 cm/s, de 1 a 3 vueltas/s a 46.5 mm por
    vuelta) con tramos de 0.8 a 1.6 s, y se le suma la ondulacion de cada vuelta (+-10%,
    a la frecuencia de la manivela). `paradas`: lista de (t_inicio_s, dur_s) donde la
    correa se frena a 0 (rampas de 0.25 s), por ejemplo las paradas cortas de menos de 2 s
    al cambiar de mano."""
    geo = geo or GEO
    n = int(round(dur_s * fps))
    t = np.arange(n) / fps
    rng = np.random.default_rng(seed)
    kt, kv = [0.0], [rng.uniform(*vel_mm_s)]
    while kt[-1] < dur_s + 2.0:
        kt.append(kt[-1] + rng.uniform(0.8, 1.6))
        kv.append(rng.uniform(*vel_mm_s))
    v = np.interp(t, kt, kv)
    k = max(1, int(round(0.4 * fps)))
    if n > k:       # suaviza la poligonal (la mano no cambia de velocidad en escalon)
        pad = np.pad(v, (k // 2, k - 1 - k // 2), mode="edge")
        v = np.convolve(pad, np.ones(k) / k, mode="valid")
    fase = 2 * np.pi * np.cumsum(v / geo.mm_por_vuelta) / fps
    v = v * (1 + ondulacion * np.sin(fase))
    for t0, d in paradas:
        dist = np.maximum(np.maximum(t0 - t, t - (t0 + d)), 0.0)
        x = np.clip(dist / 0.25, 0.0, 1.0)
        v = v * (x * x * (3 - 2 * x))
    return np.clip(v, 0.0, None)


def _segmento(sg):
    """Normaliza un segmento: tupla (dur_s, vel_mm_s[, rocas]) o dict con dur, vel y
    opcionales rocas, luz (float o (inicio, fin)), sin_lineas (indices de frame del segmento).
    vel es un numero (constante) o un arreglo con un valor por frame (perfil_manivela)."""
    if isinstance(sg, dict):
        d = dict(sg)
    else:
        d = dict(dur=sg[0], vel=sg[1], rocas=sg[2] if len(sg) > 2 else [])
    d.setdefault("rocas", [])
    d.setdefault("luz", 1.0)
    d.setdefault("sin_lineas", [])
    d["rocas"] = [_roca(r) for r in d["rocas"]]
    return d


def _vels_segmento(sg, n):
    """Velocidad (mm/s) de cada uno de los n frames del segmento normalizado."""
    v = sg["vel"]
    if np.isscalar(v):
        return np.full(n, float(v))
    v = np.asarray(v, float)
    if len(v) < n:
        v = np.concatenate([v, np.full(n - len(v), v[-1] if len(v) else 0.0)])
    return v[:n]


def _detenida_confirmada(vels, fps, umbral, persist_s):
    """Por frame: True si la velocidad lleva al menos persist_s seguida bajo el umbral
    (el estado DETENIDA ya confirmado, no la parada corta que se filtra por persistencia)."""
    out = np.zeros(len(vels), bool)
    racha = 0
    for i, v in enumerate(vels):
        racha = racha + 1 if abs(v) < umbral else 0
        out[i] = racha / fps >= persist_s
    return out


def generar(carpeta, segmentos, etiqueta, fps=10.0, exp_s=0.03, seed=0, jitter_t=0.0,
            escena=None, calidad=85):
    """Genera una carpeta como las de grabar.py (f_000000.jpg..., indice.csv, meta.json).

    segmentos: lista de (dur_s, vel_mm_s[, rocas]) o dicts {dur, vel, rocas, luz, sin_lineas}.
    vel puede ser un numero o un arreglo por frame (perfil_manivela).
    Las rocas de cada segmento son solo de ese segmento; para las de la correa, y_mm es
    relativo al avance al inicio del segmento (y_mm = 0 aparece en el centro de la imagen
    al empezar el segmento).

    meta.json: {"etiqueta", "simulado": true, "etiquetas_frame": [estado esperado en
    minusculas por frame], "verdad_frame": [{"estado", "vel_mm_s", "carga_lat_mm",
    "sin_lineas", "rocas": [{x_mm, y_mm, d_mm, area_mm2, margen_mm, fuera, fija}]}]}.
    carga_lat_mm de la verdad usa la misma ventana de 5 s ponderada por area que el detector.
    La verdad "detenida" es la ya confirmada: empieza cuando la velocidad lleva
    persistencia_detenida_s (2 s) seguida bajo el umbral, de modo que una parada corta no
    cuenta como detenida.
    Devuelve la lista de etiquetas por frame.
    """
    os.makedirs(carpeta, exist_ok=True)
    escena = escena or Escena(seed=1)
    rng = np.random.default_rng(seed)
    filas, etiquetas, verdad = [], [], []
    ventana = []                     # (t, x_mm, area) de rocas visibles sobre la correa
    s, k = 0.0, 0
    dt = 1.0 / fps
    segs = [_segmento(sg) for sg in segmentos]
    nseg = [int(round(sg["dur"] * fps)) for sg in segs]
    vels = [_vels_segmento(sg, n) for sg, n in zip(segs, nseg)]
    _, _, umbral, persist = umbrales_verdad()
    det_conf = _detenida_confirmada(np.concatenate(vels), fps, umbral, persist)
    for sg, n, vs in zip(segs, nseg, vels):
        s0 = s
        luz = sg["luz"]
        for i in range(n):
            lz = luz[0] + (luz[1] - luz[0]) * i / max(1, n - 1) if isinstance(luz, (tuple, list)) else luz
            con_lineas = i not in sg["sin_lineas"]
            vel = float(vs[i])
            jpg = escena.render(s - s0, vel, exp_s, rng, calidad=calidad, rocas=sg["rocas"],
                                luz=lz, lineas=con_lineas)
            nombre = f"f_{k:06d}.jpg"
            with open(os.path.join(carpeta, nombre), "wb") as f:
                f.write(jpg)
            t = k * dt + (rng.uniform(-jitter_t, jitter_t) if jitter_t else 0.0)
            filas.append((k, round(t, 4), nombre, len(jpg)))
            vis = escena.rocas_visibles(sg["rocas"], s - s0)
            for r in vis:
                if not r["fuera"]:
                    ventana.append((k * dt, r["x_mm"], r["area_mm2"]))
            ventana = [x for x in ventana if x[0] >= k * dt - VENTANA_CARGA_S]
            sa = sum(a for _, _, a in ventana)
            cl = sum(x * a for _, x, a in ventana) / sa if sa else None
            et = estado_verdad(vel, vis, cl, detenida=bool(det_conf[k]))
            etiquetas.append(et)
            verdad.append(dict(estado=et, vel_mm_s=round(vel, 2),
                               carga_lat_mm=None if cl is None else round(cl, 2),
                               sin_lineas=not con_lineas, rocas=vis))
            s += vel * dt
            k += 1
    with open(os.path.join(carpeta, "indice.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["n", "t_s", "archivo", "bytes"])
        w.writerows(filas)
    with open(os.path.join(carpeta, "meta.json"), "w") as f:
        json.dump({"etiqueta": etiqueta, "simulado": True, "etiquetas_frame": etiquetas,
                   "verdad_frame": verdad}, f)
    return etiquetas
