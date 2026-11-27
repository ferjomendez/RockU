"""Deteccion de velocidad, detencion y estado de la carga (rocas) a partir de frames.

Las dos lineas negras longitudinales de la correa son solo una regla de referencia: en
cada frame dan el centro de la correa, sus bordes y los mm por pixel. Lo que se vigila
es la CARGA: rocas oscuras sobre la correa blanca (y fuera de ella, sobre fondo claro).

Toda la geometria fisica (ancho de la correa, lineas, marcas, laterales de MDF) vive en
GeometriaCorrea y se guarda en calibracion.json bajo "geometria". Ninguna funcion tiene
medidas de una correa fijas: todas reciben `geo` (None = GEOMETRIA_DEFECTO, la correa
manual de 80 mm).

Uso basico:
    det = Detector(calibracion)                   # calibracion opcional (brillo, umbral, geometria)
    m = det.procesar(frame_bgr, t_segundos)       # Medida
    clf = Clasificador(calibracion)
    info = clf.actualizar(m)                      # dict con estado confirmado

Velocidad y DETENIDA: la correa se mueve a mano con una manivela (4 a 15 cm/s, no
constante, con paradas cortas). Por eso el umbral de DETENIDA es absoluto
(Calibracion.umbral_vel_mm_s, 15 mm/s) y DETENIDA se confirma solo tras
Calibracion.persistencia_detenida_s (2 s) seguidos; las demas alarmas usan `persist` frames.

Tamano minimo de roca detectable: solo sobrevive lo que contiene un disco de
kernel_apertura_mm (8 mm por defecto). El minimo con ese kernel esta por medir
(Agente F); con el kernel de 10 mm del diseno anterior se detectaban siempre las rocas
irregulares de 14 mm de diametro equivalente o mas. Las rocas del modelo son de 12 a 25 mm.
"""
import json
import logging
import math
from collections import deque
from dataclasses import dataclass, asdict, field

import cv2
import numpy as np

ANCHO_TRABAJO = 480
N_BANDAS = 12               # bandas horizontales para buscar las lineas (mas bandas: mas robusto a rocas)
FRACCION_ROI = 0.8          # ancho del ROI de movimiento respecto a la separacion de lineas
RESP_MIN = 0.03             # respuesta minima de phaseCorrelate para aceptar el desplazamiento
VENTANA_CARGA_S = 5.0       # ventana del centroide de la carga (solo CARGA_DESCENTRADA)
SIN_LINEAS_S = 2.0          # segundos seguidos sin lineas antes de declarar lineas_ok = False
BRILLO_PERCENTIL = 85       # percentil alto de cada region (correa / fondo) para su referencia de brillo
BRILLO_SATURACION = 240     # calibrar() rechaza un brillo_correa mayor: la correa esta saturada
N_BANDAS_BRILLO = 1         # bandas horizontales para la referencia de brillo (1: percentil de toda la region)
FONDO_HOLGURA_MM = 3.0      # el fondo de referencia empieza esta distancia mas alla de la franja del
                            # lateral de MDF (borde + ancho_lateral_mm + holgura)
REF_PISO_FONDO = 0.9        # la referencia de la correa para el umbral de roca no baja de esta fraccion del
                            # brillo derivado del fondo (una carga densa oscurece la franja, no el fondo)
MIN_FONDO_LADO = 300        # muestras minimas (submuestreo de 2 filas) para dar por visible el fondo de un lado
CONTRASTE_LINEA_MIN = 0.06  # contraste minimo roca-linea (fraccion de correa-linea) para separarlas


@dataclass
class GeometriaCorrea:
    """Geometria fisica de la correa y de sus marcas, en mm. Es la unica fuente de estos
    numeros: el detector, el simulador, el servidor y el panel la leen de aqui (o de
    calibracion.json, clave "geometria"). Cambiar de correa no exige tocar codigo.

    Valores por defecto: correa manual de MDF y foamy blanco armada en noviembre de 2026.
    Las medidas reales las confirma Fer en la correa.
    """
    ancho_correa_mm: float = 80.0          # ancho util de la correa (foamy blanco)
    ancho_linea_mm: float = 6.0            # ancho de cada linea negra longitudinal
    borde_a_centro_linea_mm: float = 9.0   # del borde de la correa al CENTRO de cada linea
    ancho_marca_mm: float = 6.0            # ancho (en el sentido de avance) de las marcas transversales
    pasos_marcas_mm: tuple = (38.0, 62.0, 47.0, 69.0, 41.0, 68.0)
                                           # separaciones entre centros de marcas consecutivas;
                                           # suman 325 mm, que divide el lazo (1300 = 4 x 325)
    largo_lazo_mm: float = 1300.0          # largo del lazo de la correa
    mm_por_vuelta: float = 46.5            # avance de la correa por vuelta de manivela
    ancho_lateral_mm: float = 5.5          # franja oscura del lateral de MDF vista desde arriba,
                                           # pegada por fuera de cada borde (MDF de 5,5 mm)

    @property
    def dist_lineas_mm(self):
        """Separacion entre centros de las dos lineas: ancho - 2 * borde_a_centro_linea (62 mm)."""
        return self.ancho_correa_mm - 2.0 * self.borde_a_centro_linea_mm

    @property
    def medio_mm(self):
        """Media correa (40 mm): los bordes estan en x = +-medio_mm desde el centro."""
        return self.ancho_correa_mm / 2.0

    @property
    def periodo_marcas_mm(self):
        """Suma de pasos_marcas_mm (325 mm). Debe ser mayor que el campo visual a lo largo."""
        return float(sum(self.pasos_marcas_mm))

    @property
    def banda_linea_mm(self):
        """Medio ancho de la franja que cubre cada linea en la segmentacion (ancho/2 + 1 mm)."""
        return self.ancho_linea_mm / 2.0 + 1.0

    def validar(self):
        """Lista de avisos (texto) si la geometria es inconsistente: lineas que se tocan o
        salen de la correa, periodo de marcas que no divide largo_lazo_mm, pasos fuera de
        30 a 70 mm. Lista vacia si todo esta bien. No lanza excepciones."""
        av = []
        try:
            if self.ancho_correa_mm <= 0 or self.ancho_linea_mm <= 0:
                av.append("ancho_correa_mm y ancho_linea_mm deben ser positivos")
            if self.borde_a_centro_linea_mm - self.ancho_linea_mm / 2.0 < 0:
                av.append("las lineas salen de la correa: borde_a_centro_linea_mm es menor que "
                          "la mitad de ancho_linea_mm")
            if self.dist_lineas_mm <= self.ancho_linea_mm:
                av.append(f"las lineas se tocan o se cruzan: dist_lineas_mm ({self.dist_lineas_mm:.1f}) "
                          f"no supera ancho_linea_mm ({self.ancho_linea_mm:.1f})")
            if self.ancho_marca_mm <= 0:
                av.append("ancho_marca_mm debe ser positivo")
            if self.ancho_lateral_mm < 0:
                av.append("ancho_lateral_mm no puede ser negativo")
            if self.mm_por_vuelta <= 0:
                av.append("mm_por_vuelta debe ser positivo")
            pasos = [float(p) for p in self.pasos_marcas_mm]
            if pasos:
                fuera = [p for p in pasos if not 30.0 <= p <= 70.0]
                if fuera:
                    av.append(f"pasos_marcas_mm fuera de 30 a 70 mm: {fuera}")
                per = sum(pasos)
                if self.largo_lazo_mm <= 0:
                    av.append("largo_lazo_mm debe ser positivo")
                elif per <= 0:
                    av.append("pasos_marcas_mm suma cero")
                else:
                    veces = self.largo_lazo_mm / per
                    if round(veces) < 1 or abs(veces - round(veces)) * per > 0.5:
                        av.append(f"el periodo de marcas ({per:.1f} mm) no divide el largo del lazo "
                                  f"({self.largo_lazo_mm:.1f} mm)")
        except (TypeError, ValueError) as e:
            av.append(f"geometria con valores no numericos: {e}")
        return av

    def a_dict(self):
        """Dict serializable para calibracion.json (pasos_marcas_mm como lista)."""
        d = asdict(self)
        d["pasos_marcas_mm"] = [float(p) for p in self.pasos_marcas_mm]
        return d

    @staticmethod
    def desde_dict(d):
        """GeometriaCorrea desde un dict; ignora claves desconocidas y completa las que
        falten con el valor por defecto."""
        base = asdict(GeometriaCorrea())
        if isinstance(d, dict):
            for k in base:
                if d.get(k) is not None:
                    base[k] = tuple(float(p) for p in d[k]) if k == "pasos_marcas_mm" else float(d[k])
        return GeometriaCorrea(**base)


GEOMETRIA_DEFECTO = GeometriaCorrea()

# Alias de la geometria por defecto, solo para codigo ajeno que aun los importa
# (evaluar_metricas.py usa BORDE_A_LINEA_MM y ANCHO_LINEA_MM; fuentes.py usa DIST_LINEAS_MM
# con getattr). El detector ya no los usa: lee la geometria de la calibracion.
ANCHO_CORREA_MM = GEOMETRIA_DEFECTO.ancho_correa_mm
ANCHO_LINEA_MM = GEOMETRIA_DEFECTO.ancho_linea_mm
DIST_LINEAS_MM = GEOMETRIA_DEFECTO.dist_lineas_mm
BORDE_A_LINEA_MM = GEOMETRIA_DEFECTO.borde_a_centro_linea_mm - GEOMETRIA_DEFECTO.ancho_linea_mm / 2.0
                            # del borde de la correa al borde exterior de cada linea (6 mm)
BANDA_LINEA_MM = GEOMETRIA_DEFECTO.banda_linea_mm
KERNEL_APERTURA_MM = 8.0    # apertura morfologica: borra lineas (6 mm), marcas (6 mm) y puntos (5 mm)


def _geo(geo):
    return GEOMETRIA_DEFECTO if geo is None else geo


def es_marca_o_lateral(blob, xmm_sub, mm_px, geo, alto_img_px):
    """True si un blob (mascara booleana de su recuadro) es una marca de la correa y no
    una roca, segun su forma. `xmm_sub` es la coordenada lateral en mm de cada pixel del
    recuadro, `mm_px` la escala y `alto_img_px` el alto de la imagen de trabajo:
      - marca transversal: su extension lateral cubre al menos el 80% del ancho libre entre
        las lineas (dist_lineas_mm - ancho_linea_mm) y su espesor en el sentido de avance es
        menor a 2 * ancho_marca_mm + 4 mm (16 mm con marcas de 6 mm; el desenfoque suma unos
        2.5 mm al espesor medido; una roca compacta de 12 a 25 mm nunca cubre el 80% del
        ancho libre). Cubre marcas regulares o mas anchas
        que el kernel.
      - lateral de MDF o resto de linea: franja longitudinal que ocupa al menos el 70% del
        alto de la imagen con un ancho menor a max(ancho_lateral_mm, ancho_linea_mm) + 3 mm.
    Una roca (12 a 25 mm, compacta) no cumple ninguna de las dos."""
    geo = _geo(geo)
    if not blob.any():
        return False
    xs = xmm_sub[blob]
    ext = float(xs.max() - xs.min()) + mm_px                  # extension lateral
    filas = int(blob.any(axis=1).sum())
    espesor = filas * mm_px                                   # extension en el sentido de avance
    libre = geo.dist_lineas_mm - geo.ancho_linea_mm
    if ext >= 0.8 * libre and espesor < 2.0 * geo.ancho_marca_mm + 4.0:
        return True
    if filas >= 0.7 * alto_img_px and ext < max(geo.ancho_lateral_mm, geo.ancho_linea_mm) + 3.0:
        return True
    return False


ESTADOS = ["CALIBRANDO", "NORMAL", "DETENIDA", "CARGA_DESCENTRADA",
           "ROCA_EN_BORDE", "ROCA_FUERA", "SIN_SENAL"]
# prioridad cuando coinciden varias condiciones (mayor primero)
PRIORIDAD = ["ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA", "DETENIDA", "NORMAL"]

_UMBRAL_LINEA = 0.55        # fraccion del brillo (p90 del perfil) bajo la cual un pixel es linea
_TOL_ANCHO = (0.6, 1.6)     # ancho de corrida aceptado respecto del esperado para una linea
_TOL_PREVIA = 0.15          # desvio maximo (fraccion de la separacion) respecto de las lineas previas
_SUAVIZADO = 0.5            # peso del frame nuevo en la posicion suavizada de las lineas
_AREA_MIN_DISCO = 1.4       # area minima de un blob respecto del disco de apertura: descarta los
                            # restos de los cruces entre lineas y marcas (~1.1 veces el disco)
_AREA_CRUCE_DISCO = 2.2     # sobre una linea se exige mas area: con imagen borrosa el cruce
                            # linea-marca llega a ~1.5 veces el disco


def preparar(img):
    """Escala de grises reducida a ANCHO_TRABAJO px de ancho."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = gray.shape
    if w != ANCHO_TRABAJO:
        s = ANCHO_TRABAJO / w
        gray = cv2.resize(gray, (ANCHO_TRABAJO, int(round(h * s))), interpolation=cv2.INTER_AREA)
    return gray


# ---------------------------------------------------------------------------
# Lineas de referencia
# ---------------------------------------------------------------------------
def _corridas(perfil, thr):
    """Corridas oscuras (perfil < thr) que no tocan los bordes: [(centro, ancho), ...]."""
    n = len(perfil)
    d = np.diff(np.concatenate([[0], (perfil < thr).astype(np.int8), [0]]))
    out = []
    for s, e in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
        if s == 0 or e == n:
            continue
        x = np.arange(s, e)
        wgt = thr - perfil[s:e]
        out.append((float((wgt * x).sum() / wgt.sum()), float(e - s)))
    return out


def _par_en_banda(perfil, pred=None, geo=None):
    """Elige el par de corridas que mejor parece las dos lineas: ancho cercano a
    ancho_linea_mm en la escala que implica su separacion (dist_lineas_mm) y, si hay
    prediccion (c1, c2) de frames previos, cerca de ella. Devuelve (c1, c2) o None."""
    geo = _geo(geo)
    n = len(perfil)
    brillo = float(np.percentile(perfil, 90))
    if brillo < 40:
        return None
    runs = _corridas(perfil, _UMBRAL_LINEA * brillo)
    mejor, best = None, 1e9
    for i in range(len(runs)):
        c1, w1 = runs[i]
        for j in range(i + 1, len(runs)):
            c2, w2 = runs[j]
            sep = c2 - c1
            if sep < 0.25 * n or sep > 0.98 * n:
                continue
            esp = geo.ancho_linea_mm / geo.dist_lineas_mm * sep
            r1, r2 = w1 / esp, w2 / esp
            if not (_TOL_ANCHO[0] < r1 < _TOL_ANCHO[1] and _TOL_ANCHO[0] < r2 < _TOL_ANCHO[1]):
                continue
            score = abs(math.log(r1)) + abs(math.log(r2))
            if pred is not None:
                dv = (abs(c1 - pred[0]) + abs(c2 - pred[1])) / sep
                if dv > _TOL_PREVIA:
                    continue
                score += 4 * dv
            if score < best:
                mejor, best = (c1, c2), score
    return mejor


def medir_lineas(gray, previa=None, geo=None):
    """Ajusta las dos lineas de referencia en la imagen de trabajo.

    Divide la imagen en N_BANDAS bandas horizontales; en cada una toma el perfil mediano
    por columna y busca corridas oscuras. De todos los pares de corridas elige el que tiene
    ambos anchos cercanos a geo.ancho_linea_mm en la escala que implica su separacion
    (geo.dist_lineas_mm): una roca entre las lineas no cumple esa relacion ancho/separacion.
    `geo` es la GeometriaCorrea (None = GEOMETRIA_DEFECTO).
    Con `previa` (resultado de un frame anterior) solo acepta pares cercanos a ella.
    Luego ajusta x = a*y + b por linea con rechazo de bandas atipicas (minimo 3 bandas).

    Devuelve None si no se encuentran, o un dict con:
        x1, x2:    coeficientes (a, b) de x = a*y + b para cada linea (px)
        centro_px: centro de la correa en la fila media (px)
        sep_px:    separacion entre centros en la fila media (px)
        mm_px:     geo.dist_lineas_mm / sep_px (escala de este frame)
    """
    geo = _geo(geo)
    h, w = gray.shape
    alto = h // N_BANDAS
    ys, c1s, c2s = [], [], []
    for i in range(N_BANDAS):
        y0, y1 = i * alto, (i + 1) * alto
        yc = (y0 + y1 - 1) / 2
        perfil = np.median(gray[y0:y1], axis=0).astype(np.float32)
        perfil = cv2.blur(perfil.reshape(1, -1), (3, 1)).ravel()
        pred = None
        if previa is not None:
            pred = (previa["x1"][0] * yc + previa["x1"][1], previa["x2"][0] * yc + previa["x2"][1])
        r = _par_en_banda(perfil, pred, geo)
        if r:
            ys.append(yc)
            c1s.append(r[0])
            c2s.append(r[1])
    if len(ys) < 3:
        return None
    ys, c1s, c2s = np.array(ys), np.array(c1s), np.array(c2s)
    seps = c2s - c1s
    med = np.median(seps)
    ok = np.abs(seps - med) <= 0.08 * med
    if ok.sum() < 3:
        return None
    ys, c1s, c2s = ys[ok], c1s[ok], c2s[ok]
    tol = max(2.0, 0.03 * med)
    for _ in range(2):
        a1, b1 = np.polyfit(ys, c1s, 1)
        a2, b2 = np.polyfit(ys, c2s, 1)
        res = np.maximum(np.abs(a1 * ys + b1 - c1s), np.abs(a2 * ys + b2 - c2s))
        ok = res <= tol
        if ok.all() or ok.sum() < 3:
            break
        ys, c1s, c2s = ys[ok], c1s[ok], c2s[ok]
    if ok.sum() < 3:
        return None
    ym = (h - 1) / 2
    x1, x2 = a1 * ym + b1, a2 * ym + b2
    sep = float(x2 - x1)
    if sep <= 0:
        return None
    return dict(x1=(float(a1), float(b1)), x2=(float(a2), float(b2)),
                centro_px=float((x1 + x2) / 2), sep_px=sep, mm_px=geo.dist_lineas_mm / sep)


def _lineas_desde(x1, x2, h, geo=None):
    """Dict de lineas a partir de los coeficientes (a, b) de cada linea."""
    geo = _geo(geo)
    ym = (h - 1) / 2
    c1, c2 = x1[0] * ym + x1[1], x2[0] * ym + x2[1]
    return dict(x1=tuple(x1), x2=tuple(x2), centro_px=(c1 + c2) / 2, sep_px=c2 - c1,
                mm_px=geo.dist_lineas_mm / (c2 - c1))


def brillo_franja(gray, lineas, percentil=BRILLO_PERCENTIL, geo=None):
    """Percentil de gris de la franja de correa entre las dos lineas (sin las lineas).
    Las rocas, marcas y puntos son oscuros y no mueven un percentil alto. None si la
    franja es demasiado chica."""
    geo = _geo(geo)
    h, w = gray.shape
    ys = np.arange(0, h, 2)
    (a1, b1), (a2, b2) = lineas["x1"], lineas["x2"]
    m = 0.75 * geo.ancho_linea_mm / lineas["mm_px"]      # medio ancho de linea mas holgura
    cols = np.arange(w)[None, :]
    mask = (cols > (a1 * ys + b1 + m)[:, None]) & (cols < (a2 * ys + b2 - m)[:, None])
    vals = gray[ys][mask]
    if vals.size < 100:
        return None
    return float(np.percentile(vals, percentil))


def x_mm_imagen(shape, lineas, geo=None):
    """Coordenada lateral en mm de cada pixel (h, w), respecto del centro de la correa en su
    fila y con la escala de esa fila (segun la separacion de las lineas)."""
    geo = _geo(geo)
    h, w = shape
    y = np.arange(h, dtype=np.float32)
    (a1, b1), (a2, b2) = lineas["x1"], lineas["x2"]
    l1, l2 = a1 * y + b1, a2 * y + b2
    esc = geo.dist_lineas_mm / np.maximum(l2 - l1, 1.0)
    cols = np.arange(w, dtype=np.float32)[None, :]
    return ((cols - ((l1 + l2) / 2)[:, None]) * esc[:, None]).astype(np.float32)


def _limite_fondo_mm(geo):
    """|x| (mm) desde el cual empieza el fondo de referencia: borde de la correa, mas la
    franja oscura del lateral de MDF, mas FONDO_HOLGURA_MM."""
    return geo.medio_mm + geo.ancho_lateral_mm + FONDO_HOLGURA_MM


def brillo_fondo(gray, lineas, percentil=BRILLO_PERCENTIL, geo=None, xmm=None):
    """Percentil de gris del fondo lateral, fuera de los bordes de la correa y de la franja
    del lateral de MDF (que es oscura): empieza en medio_mm + ancho_lateral_mm +
    FONDO_HOLGURA_MM. None si se ve muy poco fondo."""
    geo = _geo(geo)
    xmm = x_mm_imagen(gray.shape, lineas, geo) if xmm is None else xmm
    vals = gray[::2][np.abs(xmm[::2]) > _limite_fondo_mm(geo)]
    if vals.size < 100:
        return None
    return float(np.percentile(vals, percentil))


def brillo_fondo_lados(gray, lineas, percentil=BRILLO_PERCENTIL, geo=None, xmm=None):
    """Brillo del fondo lateral por lado: (izq, der, ambos), cada uno el percentil de gris de su
    region (mas alla del lateral de MDF, ver _limite_fondo_mm) o None si de ese lado se ven menos
    de MIN_FONDO_LADO muestras. `ambos` es el percentil de los dos lados juntos (el mismo
    estimador que usa calibrar() para brillo_fondo) y solo existe si se ven los dos lados."""
    geo = _geo(geo)
    xmm = x_mm_imagen(gray.shape, lineas, geo) if xmm is None else xmm
    g, x = gray[::2], xmm[::2]
    lim = _limite_fondo_mm(geo)
    vi, vd = g[x < -lim], g[x > lim]
    izq = float(np.percentile(vi, percentil)) if vi.size >= MIN_FONDO_LADO else None
    der = float(np.percentile(vd, percentil)) if vd.size >= MIN_FONDO_LADO else None
    ambos = None
    if izq is not None and der is not None:
        ambos = float(np.percentile(np.concatenate([vi, vd]), percentil))
    return izq, der, ambos


def razon_correa_fondo_de(calib):
    """Razon brillo_correa / brillo_fondo a usar para derivar el brillo de la correa del del
    fondo. Calibracion nueva: razon_correa_fondo. Calibracion antigua sin ella: el cociente
    brillo_correa / brillo_fondo si ambos existen y son distintos (iguales significa que el
    fondo no se midio: calibrar() y cargar() copian brillo_correa). None si no se puede."""
    if calib is None:
        return None
    r = getattr(calib, "razon_correa_fondo", None)
    if r is not None and r > 0:
        return float(r)
    bc, bf = getattr(calib, "brillo_correa", 0.0), getattr(calib, "brillo_fondo", 0.0)
    if bc > 0 and bf > 0 and abs(bc - bf) > 1e-6:
        return float(bc / bf)
    return None


def brillo_correa_equivalente(izq, der, ambos, franja, razon):
    """Brillo de la correa del frame, independiente de la carga: el del fondo lateral por la
    razon correa/fondo de la calibracion. Devuelve (brillo, fuente) con fuente "fondo_ambos",
    "fondo_izq" o "fondo_der" (el lado que se ve; un solo lado puede sesgarse si la luz no es
    pareja de lado a lado) o "franja" (percentil de la franja entre lineas, que una carga densa
    oscurece) si no hay razon o no se ve fondo. (None, None) si no hay nada que medir."""
    if razon is not None:
        if ambos is not None:
            return ambos * razon, "fondo_ambos"
        if izq is not None:
            return izq * razon, "fondo_izq"
        if der is not None:
            return der * razon, "fondo_der"
    if franja is not None:
        return franja, "franja"
    return None, None


def _referencia_filas(gray, region, percentil=BRILLO_PERCENTIL, n=N_BANDAS_BRILLO):
    """Referencia de brillo por fila (h,) de una region: percentil alto de la region en cada
    una de n bandas horizontales, interpolado entre los centros de banda. Asi sigue los
    gradientes de luz y el parpadeo por bandas. Las bandas con poca region usan las
    vecinas; None si ninguna banda tiene datos."""
    h = gray.shape[0]
    alto = max(1, h // n)
    yc, val = [], []
    for i in range(n):
        y0, y1 = i * alto, (h if i == n - 1 else (i + 1) * alto)
        v = gray[y0:y1:2][region[y0:y1:2]]
        if v.size >= 100:
            yc.append((y0 + y1 - 1) / 2)
            val.append(float(np.percentile(v, percentil)))
    if not val:
        return None
    return np.interp(np.arange(h), yc, val).astype(np.float32)


# ---------------------------------------------------------------------------
# Rocas
# ---------------------------------------------------------------------------
@dataclass
class Roca:
    """Una roca segmentada en un frame. Coordenadas laterales en mm respecto del centro
    de la correa en la fila de la roca, positivo a la derecha."""
    x_mm: float          # centro lateral (centroide del blob)
    y_px: float          # fila del centroide en la imagen de trabajo
    area_mm2: float
    margen_mm: float     # distancia del punto mas exterior de la roca al borde mas cercano;
                         # positivo hacia adentro, negativo si sobresale o esta fuera
    fuera: bool          # True si el centro (x_mm) queda mas alla del borde
    x_px: float = float("nan")   # columna del centroide en la imagen de trabajo (para anotar)
    r_px: float = float("nan")   # radio equivalente en px de trabajo (para anotar)


def _reconstruir(marca, mascara):
    """Reconstruccion morfologica (dilatacion geodesica 3x3 hasta estabilizar) de `marca`
    dentro de `mascara`. Ambas uint8 0/1, marca contenida en mascara."""
    ker = np.ones((3, 3), np.uint8)
    act = marca
    while True:
        sig = cv2.dilate(act, ker) & mascara
        if np.array_equal(sig, act):
            return act.astype(bool)
        act = sig


def _nivel_lineas(gray, xmm, geo=None):
    """Gris mediano del nucleo (+-2 mm) de cada linea: (izquierda, derecha); None si no se ve."""
    geo = _geo(geo)
    nucleo = np.abs(np.abs(xmm[::2]) - geo.dist_lineas_mm / 2) <= 2.0
    g = gray[::2]
    out = []
    for lado in (xmm[::2] < 0, xmm[::2] > 0):
        v = g[nucleo & lado]
        out.append(float(np.median(v)) if v.size >= 50 else None)
    return tuple(out)


def _sin_linea(blob, banda, g, nivel_linea, ref):
    """Separa una roca de la linea de referencia a la que se unio (todo en el recuadro del blob).

    Fuera de la franja de la linea (`banda`, +-geo.banda_linea_mm) el blob es roca. Dentro, la
    cinta y la roca son ambas oscuras pero la cinta es mas oscura: un pixel de la franja es
    roca si su gris supera el punto medio entre el nivel de la linea y el de la roca (mediana
    del blob fuera de la franja). La roca final es la reconstruccion morfologica de la parte
    exterior dentro de (parte exterior + pixeles de roca de la franja): solo se recupera lo
    que esta conectado a la roca, sin el resto de la linea. Si la roca no tiene parte fuera
    de la franja, o no se distingue de la cinta (contraste menor a CONTRASTE_LINEA_MIN de
    correa-linea), se deja el blob como esta (conservador: la linea puede inflarlo)."""
    exterior = blob & ~banda
    if nivel_linea is None or ref is None or not exterior.any():
        return blob
    nivel_roca = float(np.median(g[exterior]))
    if nivel_roca - nivel_linea < CONTRASTE_LINEA_MIN * (ref - nivel_linea):
        return blob
    corte = (nivel_linea + nivel_roca) / 2
    cand = exterior | (blob & banda & (g > corte))
    return _reconstruir(exterior.astype(np.uint8), cand.astype(np.uint8))


def _quitar_bandas_marca(mask, xmm_img, mm_px, geo):
    """Borra de la mascara las franjas de marca transversal que se unieron a una roca.

    Una marca de 12 mm sobrevive a la apertura y, si toca una roca, forma con ella un solo
    blob que no cumple el criterio de forma de es_marca_o_lateral: la marca se mediria como
    roca pegada a las lineas (margen ~6 mm). Se buscan las corridas de filas donde la mascara
    cubre al menos el 80% del ancho libre entre las lineas (una roca compacta de 12 a 25 mm
    nunca lo hace) y cuyo espesor es menor a 2 * ancho_marca_mm + 4 mm; esas filas se borran
    entre las lineas y sobre ellas, sin tocar el fondo lateral."""
    libre = geo.dist_lineas_mm - geo.ancho_linea_mm
    media_sep = geo.dist_lineas_mm / 2
    dentro = np.abs(xmm_img) <= libre / 2
    cubre = ((mask > 0) & dentro).sum(axis=1) * mm_px >= 0.8 * libre
    if not cubre.any():
        return mask
    zona = np.abs(xmm_img) <= media_sep + geo.ancho_linea_mm
    max_filas = (2.0 * geo.ancho_marca_mm + 4.0) / mm_px
    h = len(cubre)
    y = 0
    while y < h:
        if not cubre[y]:
            y += 1
            continue
        y1 = y
        while y1 < h and cubre[y1]:
            y1 += 1
        if y1 - y < max_filas:
            sub = mask[y:y1]
            sub[zona[y:y1]] = 0
        y = y1
    return mask


def _marcas_partidas(mask, lab, n, xmm_img, mm_px, geo, alto_img_px):
    """Etiquetas de los blobs que son fragmentos de una misma marca transversal partida.

    Una marca cortada por el borde superior o inferior de la imagen deja una franja casi del
    espesor del kernel: la apertura apenas cabe y puede partirla en dos trozos (cada uno unido
    a una linea) separados por una rendija de uno o dos pixeles, y ninguno cubre por si solo
    el 80% del ancho libre. Se unen los blobs separados por menos de ~1.5 mm en horizontal y
    se aplica es_marca_o_lateral al conjunto. Una roca suelta no se une con otra a esa
    distancia, y un solo blob nunca se descarta aqui (ya lo ve el criterio individual)."""
    ancho = max(3, int(round(1.5 / mm_px)) * 2 + 1)
    union = cv2.dilate((mask > 0).astype(np.uint8), np.ones((1, ancho), np.uint8))
    m, lab_u = cv2.connectedComponents(union, connectivity=8)
    if m <= 2:
        return set()
    descartados = set()
    for g in range(1, m):
        sel = (lab_u == g) & (mask > 0)
        etiquetas = set(np.unique(lab[sel]).tolist()) - {0}
        if len(etiquetas) < 2:
            continue
        ys, xs = np.nonzero(sel)
        sl = (slice(ys.min(), ys.max() + 1), slice(xs.min(), xs.max() + 1))
        if es_marca_o_lateral(sel[sl], xmm_img[sl], mm_px, geo, alto_img_px):
            descartados |= etiquetas
    return descartados


def segmentar_rocas(gray, lineas, umbral_gris, mm_px, kernel_mm=KERNEL_APERTURA_MM, geo=None):
    """Mascara binaria de rocas y lista de Roca.

    Pasos: pixel oscuro si gray < umbral_gris (escalar o imagen de umbrales por pixel, ver
    Detector.umbral_gris); apertura morfologica con un disco de kernel_mm / mm_px px para
    borrar lineas (6 mm), marcas transversales (6 mm) y puntos (5 mm), con borde de imagen
    vacio; componentes conectados, descartando los de area menor a 1.4 veces el disco y, si
    estan centrados sobre una linea, menor a 2.2 veces (restos del cruce entre una linea y
    una marca transversal). Luego se descartan por forma (es_marca_o_lateral) las marcas
    transversales que sobrevivieron a la apertura (regulares o mas anchas que el kernel) y
    la franja oscura del lateral de MDF; una roca compacta de 12 a 25 mm no se descarta.
    Un blob que toca la franja de una linea se separa de ella con _sin_linea (la linea no
    infla la roca y la roca no pierde lo que tiene sobre la linea).
    Cada roca se mide contra el centro y los bordes dados por `lineas` en su propia fila
    (borde = centro +- geo.medio_mm, escala de la fila segun la separacion de las lineas).
    Funciona en toda la imagen, incluido el fondo lateral claro, para ver rocas caidas.
    `geo` es la GeometriaCorrea (None = GEOMETRIA_DEFECTO).

    Tamano minimo: solo sobrevive lo que contiene un disco de kernel_mm (8 mm por defecto).
    El minimo detectable con ese kernel esta por medir (Agente F). Con el kernel de 10 mm del
    diseno anterior, rocas irregulares de 14 mm de diametro equivalente o mas se detectaban
    siempre, 12 mm a veces, 10 mm o menos casi nunca.

    Devuelve (mascara_uint8 0/255, [Roca, ...]).
    """
    geo = _geo(geo)
    h, w = gray.shape
    osc = (gray < umbral_gris).astype(np.uint8) * 255
    k = max(3, int(round(kernel_mm / mm_px)))
    if k % 2 == 0:
        k += 1
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    # borde constante 0: fuera de la imagen no hay roca (con el borde por defecto de OpenCV una
    # marca transversal cortada por el borde superior o inferior sobrevive a la apertura)
    mask = cv2.morphologyEx(osc, cv2.MORPH_OPEN, ker, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    xmm_img = x_mm_imagen(gray.shape, lineas, geo)
    mask = _quitar_bandas_marca(mask, xmm_img, mm_px, geo)
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    medio = geo.medio_mm
    media_sep = geo.dist_lineas_mm / 2
    rocas = []
    disco = math.pi * k * k / 4
    area_min = _AREA_MIN_DISCO * disco
    if n > 1:
        banda_img = np.abs(np.abs(xmm_img) - media_sep) <= geo.banda_linea_mm
        niveles = None
        ref = None
        descartados = _marcas_partidas(mask, lab, n, xmm_img, mm_px, geo, h)
    for i in range(1, n):
        x0, y0, bw, bh, area = st[i]
        if area < area_min or i in descartados:
            continue
        sl = (slice(y0, y0 + bh), slice(x0, x0 + bw))
        blob = lab[sl] == i
        xmm_sub = xmm_img[sl]
        # marca transversal o lateral de MDF: se descarta por su forma
        if es_marca_o_lateral(blob, xmm_sub, mm_px, geo, h):
            mask[sl][blob] = 0
            continue
        x_mm = float(xmm_sub[blob].mean())
        # resto del cruce linea-marca: blob chico centrado sobre una linea
        if area < _AREA_CRUCE_DISCO * disco and \
                abs(abs(x_mm) - media_sep) < geo.ancho_linea_mm / 2 + 3.0:
            continue
        banda = banda_img[sl]
        if (blob & banda).any():
            if niveles is None:
                niveles = _nivel_lineas(gray, xmm_img, geo)
                ref = brillo_franja(gray, lineas, geo=geo)
            lado = 0 if xmm_sub[blob & banda].mean() < 0 else 1
            pix = _sin_linea(blob, banda, gray[sl].astype(np.float32), niveles[lado], ref)
            if pix is not blob:
                sub = mask[sl]
                sub[blob] = 0
                sub[pix] = 255
                blob = pix
        yy, xx = np.nonzero(blob)
        xmm = xmm_sub[yy, xx]
        yy = yy + y0
        xx = xx + x0
        esc = geo.dist_lineas_mm / np.maximum((lineas["x2"][0] - lineas["x1"][0]) * yy
                                              + lineas["x2"][1] - lineas["x1"][1], 1.0)   # mm/px de cada fila
        rocas.append(Roca(x_mm=float(xmm.mean()), y_px=float(yy.mean()),
                          area_mm2=float((esc ** 2).sum()),
                          margen_mm=float(medio - np.abs(xmm).max()),
                          fuera=abs(float(xmm.mean())) > medio,
                          x_px=float(xx.mean()), r_px=float(math.sqrt(len(yy) / math.pi))))
    return mask, rocas


# ---------------------------------------------------------------------------
# Detector por frame
# ---------------------------------------------------------------------------
@dataclass
class Medida:
    # movimiento (igual que antes)
    t: float = 0.0
    dt: float = float("nan")
    dx_px: float = float("nan")
    dy_px: float = float("nan")
    resp: float = float("nan")
    # carga
    n_rocas: int = 0                 # rocas visibles en este frame (dentro o fuera de la correa)
    carga_lat_mm: float = None       # centroide ponderado por area en la ventana de 5 s,
                                     # positivo a la derecha; None si no hubo rocas sobre la correa
    borde_mm: float = None           # min(Roca.margen_mm) de este frame; negativo si alguna sobresale
                                     # o esta fuera; None si no hay rocas
    lineas_ok: bool = False
    luz_baja: bool = False           # brillo de la correa del frame bajo luz_min_rel del calibrado:
                                     # el Clasificador no emite alarmas de roca
    luz_rel: float = float("nan")    # brillo de la correa del frame / brillo_correa calibrado;
                                     # 1.0 sin calibracion, nan si no se pudo medir
    luz_fuente: str = None           # de donde sale el brillo de luz_rel: "fondo_ambos", "fondo_izq",
                                     # "fondo_der" (fondo lateral por la razon correa/fondo, no
                                     # depende de la carga) o "franja" (entre lineas, respaldo);
                                     # None si no hay calibracion o no se pudo medir
    # auxiliares (no van a la API; sirven al clasificador, la anotacion y la evaluacion)
    n_fuera: int = 0                 # rocas con el centro fuera de la correa
    mm_px: float = float("nan")      # escala de este frame, segun las lineas
    centro_px: float = float("nan")  # centro de la correa en la fila media
    rocas: list = field(default_factory=list)   # [Roca] del frame
    brillo: float = None             # percentil BRILLO_PERCENTIL de la franja entre lineas (sin corregir)
    brillo_fondo: float = None       # percentil BRILLO_PERCENTIL del fondo lateral (sin corregir)
    brillo_luz: float = None         # brillo de la correa usado para luz_rel (derivado del fondo o franja)
    lineas: dict = None              # lineas usadas en este frame (x1, x2, centro_px, sep_px, mm_px)
    lineas_frame: bool = False       # True si las lineas se midieron en este frame (no heredadas)


class Detector:
    """Mide movimiento (phaseCorrelate entre las lineas) y carga en cada frame.

    `calib` aporta brillo_correa, brillo_fondo, umbral_oscuro, luz_min_rel,
    kernel_apertura_mm y geometria (GeometriaCorrea; sin calibracion, GEOMETRIA_DEFECTO). Las referencias de brillo (correa y fondo) se
    toman de cada frame (ver umbral_gris); la calibracion solo las reemplaza si no se ve la
    region, y da luz_rel / luz_baja. Mantiene la ventana de VENTANA_CARGA_S segundos de
    rocas sobre la correa para calcular carga_lat_mm.
    """

    def __init__(self, calib=None, ventana_s=VENTANA_CARGA_S):
        self.calib = calib
        self.geo = getattr(calib, "geometria", None) or GEOMETRIA_DEFECTO
        self.ventana_s = ventana_s
        self.prev = None
        self.prev_t = None
        self._win = {}
        self._carga = deque()        # (t, x_mm, area_mm2) de rocas sobre la correa
        self._lin = None             # ultima posicion valida de las lineas, suavizada
        self._t_lin = None           # tiempo del ultimo frame con lineas medidas
        self.brillo_frame = None     # percentil de la franja entre lineas del ultimo frame
        self.brillo_fondo_frame = None   # percentil del fondo lateral del ultimo frame
        self.brillo_luz_frame = None     # brillo de la correa usado para la luz (ver luz_fuente)
        self.luz_fuente_frame = None
        self.mascara = None          # mascara de rocas del ultimo frame (para anotar)

    def _hann(self, shape):
        if shape not in self._win:
            self._win[shape] = cv2.createHanningWindow((shape[1], shape[0]), cv2.CV_32F)
        return self._win[shape]

    def umbral_gris(self, gray, lineas):
        """Imagen (h, w) float32 con el nivel de gris bajo el cual cada pixel es roca:
        umbral_oscuro * referencia de brillo de su region.

        Dos regiones con referencias separadas: la correa (|x| <= medio_mm) usa la franja
        entre las lineas y el fondo lateral usa lo que queda mas alla de los bordes, de la
        franja oscura del lateral de MDF (ancho_lateral_mm) y de FONDO_HOLGURA_MM. La referencia
        de la correa es la de la franja entre lineas, con un piso de REF_PISO_FONDO (0.9) veces el
        brillo derivado del fondo lateral por la razon correa/fondo de la calibracion (ver
        brillo_correa_equivalente): una carga densa no puede bajarla de ahi. Sin fondo visible ni
        razon, solo la franja. Cada referencia es el percentil BRILLO_PERCENTIL de
        su region en el propio frame (_referencia_filas con N_BANDAS_BRILLO = 1: toda la
        region), sin limite respecto de la calibracion: asi sigue la luz baja, el parpadeo y
        la deriva. Las rocas,
        marcas y puntos son oscuros y no mueven un percentil alto. Si no se ve la franja se usa
        brillo_correa; si no se ve fondo, brillo_fondo escalado por la luz de la correa."""
        c = self.calib
        u = c.umbral_oscuro if c is not None else Calibracion.umbral_oscuro
        geo = self.geo
        medio = geo.medio_mm
        xmm = x_mm_imagen(gray.shape, lineas, geo)
        ax = np.abs(xmm)
        b = brillo_franja(gray, lineas, geo=geo)
        bf = brillo_fondo(gray, lineas, geo=geo, xmm=xmm)
        izq, der, ambos = brillo_fondo_lados(gray, lineas, geo=geo, xmm=xmm)
        bl, fuente = brillo_correa_equivalente(izq, der, ambos, b, razon_correa_fondo_de(c))
        self.brillo_frame, self.brillo_fondo_frame = b, bf
        self.brillo_luz_frame, self.luz_fuente_frame = bl, fuente
        base_c = c.brillo_correa if c is not None else Calibracion.brillo_correa
        base_f = c.brillo_fondo if c is not None else Calibracion.brillo_fondo
        m_lin = 0.75 * geo.ancho_linea_mm
        ref_c = _referencia_filas(gray, ax < geo.dist_lineas_mm / 2 - m_lin)
        if fuente is not None and fuente.startswith("fondo"):
            # la correa se mide tambien por el fondo: una carga densa no puede bajar la referencia
            # de la correa de REF_PISO_FONDO * el brillo derivado del fondo. Con la correa vacia o
            # con poca carga la franja manda, como siempre (sin cambio de umbral).
            piso = np.float32(REF_PISO_FONDO * bl)
            ref_c = np.full(gray.shape[0], piso, np.float32) if ref_c is None else np.maximum(ref_c, piso)
        if ref_c is None:
            ref_c = np.full(gray.shape[0], b if b is not None else base_c, np.float32)
        ref_f = _referencia_filas(gray, ax > _limite_fondo_mm(geo))
        if ref_f is None:
            if c is not None:
                luz = b / base_c if b is not None else 1.0
                ref_f = np.full(gray.shape[0], base_f * luz, np.float32)
            else:
                ref_f = ref_c
        return u * np.where(ax <= medio, ref_c[:, None], ref_f[:, None]).astype(np.float32)

    def _lineas(self, gray, t):
        """Lineas a usar en este frame y si se midieron en el. Si faltan, la ultima posicion
        valida suavizada, mientras no pasen SIN_LINEAS_S segundos."""
        h = gray.shape[0]
        reciente = self._lin is not None and self._t_lin is not None and t - self._t_lin <= SIN_LINEAS_S
        lin = medir_lineas(gray, self._lin if reciente else None, self.geo)
        if lin is not None:
            if reciente:
                f = _SUAVIZADO
                x1 = [f * n + (1 - f) * o for n, o in zip(lin["x1"], self._lin["x1"])]
                x2 = [f * n + (1 - f) * o for n, o in zip(lin["x2"], self._lin["x2"])]
                self._lin = _lineas_desde(x1, x2, h, self.geo)
            else:
                self._lin = lin
            self._t_lin = t
            return lin, True
        if reciente:
            return self._lin, False
        return None, False

    def procesar(self, img, t):
        """Devuelve la Medida del frame: movimiento igual que antes (ROI entre las lineas),
        mas segmentacion de rocas y actualizacion de la ventana de carga.

        Si en un frame no se encuentran las lineas, usa la ultima posicion valida suavizada
        (lineas_ok sigue True). Solo tras SIN_LINEAS_S segundos seguidos sin lineas se marca
        lineas_ok = False, y entonces no se miden rocas.
        La ventana de VENTANA_CARGA_S solo alimenta carga_lat_mm (CARGA_DESCENTRADA);
        borde_mm y n_fuera son valores instantaneos del frame.
        luz_rel = brillo de la correa del frame / brillo_correa calibrado (1.0 sin calibracion).
        El brillo de la correa se deriva del fondo lateral (fondo * razon_correa_fondo) para que
        una carga densa no lo oscurezca; luz_fuente dice de donde salio ("fondo_ambos",
        "fondo_izq", "fondo_der" o "franja" si no hay fondo visible ni razon).
        luz_baja si luz_rel < luz_min_rel. Las rocas se siguen midiendo con luz baja, pero el
        Clasificador no emite alarmas de roca."""
        gray = preparar(img)
        h, w = gray.shape
        c = self.calib
        m = Medida(t=float(t), luz_rel=1.0 if c is None else float("nan"))
        lin, medida_aqui = self._lineas(gray, t)
        self.mascara = None
        if lin is not None:
            m.lineas_ok, m.lineas, m.lineas_frame = True, lin, medida_aqui
            m.mm_px, m.centro_px = lin["mm_px"], lin["centro_px"]
            half = FRACCION_ROI * lin["sep_px"] / 2
            x0, x1 = int(round(lin["centro_px"] - half)), int(round(lin["centro_px"] + half))
            # carga
            thr = self.umbral_gris(gray, lin)
            m.brillo, m.brillo_fondo = self.brillo_frame, self.brillo_fondo_frame
            if c is not None and self.brillo_luz_frame is not None and c.brillo_correa > 0:
                m.brillo_luz, m.luz_fuente = self.brillo_luz_frame, self.luz_fuente_frame
                m.luz_rel = float(m.brillo_luz / c.brillo_correa)
                m.luz_baja = m.luz_rel < c.luz_min_rel
            self.mascara, rocas = segmentar_rocas(
                gray, lin, thr, lin["mm_px"],
                c.kernel_apertura_mm if c is not None else KERNEL_APERTURA_MM,
                self.geo)
            m.rocas = rocas
            m.n_rocas = len(rocas)
            m.n_fuera = sum(1 for r in rocas if r.fuera)
            if rocas:
                m.borde_mm = min(r.margen_mm for r in rocas)
            for r in rocas:
                if not r.fuera:
                    self._carga.append((float(t), r.x_mm, r.area_mm2))
        else:
            x0, x1 = w // 4, 3 * w // 4
        while self._carga and self._carga[0][0] < t - self.ventana_s:
            self._carga.popleft()
        if self._carga:
            sa = sum(a for _, _, a in self._carga)
            m.carga_lat_mm = sum(x * a for _, x, a in self._carga) / sa
        # movimiento
        x0, x1 = max(0, x0), min(w, x1)
        if self.prev is not None and self.prev.shape == gray.shape and x1 - x0 > 16:
            a = self.prev[:, x0:x1].astype(np.float32)
            b = gray[:, x0:x1].astype(np.float32)
            a -= a.mean()
            b -= b.mean()
            (dx, dy), resp = cv2.phaseCorrelate(a, b, self._hann(a.shape))
            m.dx_px, m.dy_px, m.resp = float(dx), float(dy), float(resp)
            m.dt = float(t - self.prev_t)
        self.prev, self.prev_t = gray, t
        return m


# ---------------------------------------------------------------------------
# Calibracion
# ---------------------------------------------------------------------------
@dataclass
class Calibracion:
    """Calibracion y parametros configurables a mano (en calibracion.json).

    version: 2 desde la correa manual de 80 mm (1 = archivo antiguo, sin geometria).
    geometria: GeometriaCorrea, guardada anidada en el JSON. ancho_correa_mm es una
    propiedad de solo lectura (= geometria.ancho_correa_mm), ya no un campo.
    Umbrales de la correa de 80 mm: borde_margen_mm 6, borde_histeresis_mm 1.5,
    carga_max_mm 10, kernel_apertura_mm 8. DETENIDA: umbral_vel_mm_s es absoluto (15 mm/s,
    1.5 cm/s, ya no 0.3 * nominal) y persistencia_detenida_s (2 s) es el tiempo seguido bajo
    el umbral que se exige para confirmarla (manivela: la mano frena sin que la correa pare).
    razon_correa_fondo = brillo_correa / brillo_fondo, medida en calibrar() con la correa vacia.
    Con ella el detector deriva el brillo de la correa del fondo lateral (luz independiente de
    la carga). None: calibracion antigua o sin fondo visible (se usa el cociente de los dos
    brillos si son distintos, o la franja entre lineas).
    """
    version: int = 2
    geometria: GeometriaCorrea = field(default_factory=GeometriaCorrea)
    mm_por_px: float = 0.29          # escala de respaldo (cada frame usa la de las lineas)
    umbral_vel_mm_s: float = 15.0    # absoluto; calibrar() lo sube si el ruido de la correa detenida lo exige
    persistencia_detenida_s: float = 2.0
    vel_nominal_mm_s: float = 0.0
    fps: float = 10.0
    brillo_correa: float = 235.0     # percentil BRILLO_PERCENTIL de gris de la correa vacia entre lineas
    umbral_oscuro: float = 0.55      # fraccion de la referencia de brillo bajo la cual un pixel es roca
    borde_margen_mm: float = 6.0
    carga_max_mm: float = 10.0
    kernel_apertura_mm: float = KERNEL_APERTURA_MM   # define el tamano minimo de roca detectable
    brillo_fondo: float = 235.0      # percentil BRILLO_PERCENTIL de gris del fondo lateral (fuera de la correa)
    borde_histeresis_mm: float = 1.5 # ROCA_EN_BORDE se apaga solo con borde_mm > borde_margen_mm + esto
    luz_min_rel: float = 0.6         # bajo esta fraccion de brillo_correa el frame tiene luz_baja
    razon_correa_fondo: float = None

    def __post_init__(self):
        # acepta la geometria como dict (Calibracion(**json.load(...)))
        if not isinstance(self.geometria, GeometriaCorrea):
            self.geometria = GeometriaCorrea.desde_dict(self.geometria)

    @property
    def ancho_correa_mm(self):
        """Ancho de la correa en mm (solo lectura: se cambia en geometria)."""
        return self.geometria.ancho_correa_mm

    def a_dict(self):
        """Dict serializable a JSON (geometria anidada). Usar esto, no __dict__."""
        d = asdict(self)
        d["geometria"] = self.geometria.a_dict()
        return d

    def guardar(self, ruta):
        """Escribe calibracion.json (version 2, con la geometria anidada)."""
        d = self.a_dict()
        d["version"] = 2
        with open(ruta, "w") as f:
            json.dump(d, f, indent=2)

    # lo medido en la correa de 150 mm que no sirve en la de 80 mm
    _DESCARTADOS_V1 = ("ancho_correa_mm", "mm_por_px", "umbral_vel_mm_s", "borde_margen_mm",
                       "borde_histeresis_mm", "carga_max_mm", "kernel_apertura_mm")

    @staticmethod
    def cargar(ruta):
        """Carga el JSON ignorando claves desconocidas (lateral_ref_mm, etc.). Los campos que
        falten toman su valor inicial; un JSON sin brillo_fondo usa brillo_correa.

        Archivo antiguo (sin "version" ni "geometria"): no falla. Conserva lo medido
        (brillo_correa, brillo_fondo, fps, vel_nominal_mm_s, umbral_oscuro, luz_min_rel),
        descarta lo que dependia de la correa de 150 mm (ancho_correa_mm, mm_por_px,
        umbral_vel_mm_s, borde_margen_mm, borde_histeresis_mm, carga_max_mm,
        kernel_apertura_mm), usa los valores nuevos y avisa con logging.warning y print que
        campos descarto y que hay que recalibrar."""
        with open(ruta) as f:
            d = json.load(f)
        campos = Calibracion.__dataclass_fields__
        antiguo = "geometria" not in d and d.get("version", 1) < 2
        descartados = []
        if antiguo:
            descartados = [k for k in Calibracion._DESCARTADOS_V1 if k in d]
            d = {k: v for k, v in d.items() if k not in Calibracion._DESCARTADOS_V1}
        d = {k: v for k, v in d.items() if k in campos and v is not None}
        if "brillo_fondo" not in d and "brillo_correa" in d:
            d["brillo_fondo"] = d["brillo_correa"]
        if "geometria" in d:
            d["geometria"] = GeometriaCorrea.desde_dict(d["geometria"])
        d["version"] = 2
        c = Calibracion(**d)
        if antiguo:
            msg = (f"{ruta}: calibracion antigua (correa de 150 mm, sin geometria). Descarto "
                   f"{', '.join(descartados) if descartados else 'ningun campo'} y uso los valores "
                   f"de la correa de 80 mm. Recalibre con la correa nueva.")
            logging.warning(msg)
            print("AVISO: " + msg)
        for av in c.geometria.validar():
            logging.warning("geometria: %s", av)
        return c


def _vel_ventana(medidas, mm_px, ventana):
    """Velocidad (mm/s) por ventana deslizante: suma|dy| / suma dt, robusta al jitter de tiempos."""
    q = deque(maxlen=ventana)
    out = []
    for m in medidas:
        if m.resp == m.resp and m.resp >= RESP_MIN and m.dt > 0:
            q.append((abs(m.dy_px), m.dt))
        out.append(sum(a for a, _ in q) * mm_px / sum(b for _, b in q)
                   if len(q) >= 2 else None)
    return out


def calibrar(normal, detenida=None, ventana=5, imagenes=None, geometria=None):
    """Calibracion a partir de Medidas de una grabacion normal (correa vacia en marcha) y,
    opcional, una detenida.

    geometria: GeometriaCorrea de la correa (None = GEOMETRIA_DEFECTO); se guarda en la
    calibracion. Las Medidas de `normal` deben haberse tomado con esa misma geometria.
    mm_por_px (mediana de Medida.mm_px), vel_nominal_mm_s y fps como antes.
    umbral_vel_mm_s = max(Calibracion().umbral_vel_mm_s (15 mm/s), 3 * ruido de la grabacion
    detenida); ya no depende de la velocidad nominal. Avisa si queda sobre 0.5 * nominal.
    brillo_correa: mediana por frame del percentil BRILLO_PERCENTIL de gris entre las lineas
    (el mismo que usa Detector para luz_rel). brillo_fondo: igual con el fondo lateral, fuera
    de los bordes de la correa y de la franja del lateral de MDF (si no se ve fondo,
    brillo_correa). Se miden sobre `imagenes` (frames de la grabacion normal, sin rocas) si
    se entregan; si no, con Medida.brillo y Medida.brillo_fondo de `normal`.
    razon_correa_fondo = brillo_correa / brillo_fondo (None si no se ve fondo: el detector
    mide entonces la luz con la franja entre lineas).
    Lanza ValueError si brillo_correa supera BRILLO_SATURACION: con la correa saturada no
    se puede seguir la luz ni separar rocas claras; hay que bajar la exposicion o la luz.
    borde_margen_mm, borde_histeresis_mm, carga_max_mm, umbral_oscuro, luz_min_rel,
    kernel_apertura_mm y persistencia_detenida_s toman sus valores iniciales (configurables a
    mano en el JSON).
    """
    geo = GeometriaCorrea.desde_dict(_geo(geometria).a_dict())    # copia: la calibracion no comparte el objeto
    ok = [m for m in normal if m.lineas_ok and m.mm_px == m.mm_px]
    if len(ok) < 5:
        raise ValueError("Muy pocos frames con lineas detectadas en la grabacion normal")
    mm_px = float(np.median([m.mm_px for m in ok]))
    val = [m for m in normal if m.resp == m.resp and m.resp >= RESP_MIN and m.dt > 0]
    if len(val) < 5:
        raise ValueError("Sin medidas de movimiento validas en la grabacion normal")
    nominal = sum(abs(m.dy_px) for m in val) * mm_px / sum(m.dt for m in val)
    umbral = Calibracion.umbral_vel_mm_s
    if detenida:
        vs = [v for v in _vel_ventana(detenida, mm_px, ventana) if v is not None]
        if vs:
            umbral = max(umbral, 3.0 * max(vs))
    dts = [m.dt for m in normal if m.dt == m.dt and m.dt > 0]
    brillos, fondos = [], []
    if imagenes is not None:
        for img in imagenes:
            g = preparar(img)
            lin = medir_lineas(g, geo=geo)
            if not lin:
                continue
            b, bf = brillo_franja(g, lin, geo=geo), brillo_fondo(g, lin, geo=geo)
            if b is not None:
                brillos.append(b)
            if bf is not None:
                fondos.append(bf)
    else:
        brillos = [m.brillo for m in ok if m.brillo is not None]
        fondos = [m.brillo_fondo for m in ok if getattr(m, "brillo_fondo", None) is not None]
    c = Calibracion(
        geometria=geo,
        mm_por_px=mm_px,
        umbral_vel_mm_s=float(umbral),
        vel_nominal_mm_s=float(nominal),
        fps=float(1.0 / np.median(dts)) if dts else 10.0)
    if brillos:
        c.brillo_correa = float(np.median(brillos))
    else:
        print("AVISO: no pude medir el brillo de la correa; uso el valor por defecto")
    if c.brillo_correa > BRILLO_SATURACION:
        raise ValueError(f"La correa esta saturada: brillo {c.brillo_correa:.0f} sobre "
                         f"{BRILLO_SATURACION} (de 255). Baje la exposicion o la luz y vuelva a calibrar")
    if fondos:
        c.brillo_fondo = float(np.median(fondos))
    else:
        c.brillo_fondo = c.brillo_correa
        print("AVISO: no se ve fondo lateral; brillo_fondo toma el brillo de la correa")
    if fondos and c.brillo_fondo > 0:
        c.razon_correa_fondo = float(c.brillo_correa / c.brillo_fondo)
    if c.brillo_fondo > BRILLO_SATURACION:
        print(f"AVISO: el fondo lateral esta saturado (brillo {c.brillo_fondo:.0f})")
    if umbral > 0.5 * nominal:
        print(f"AVISO: el umbral de detencion ({umbral:.1f} mm/s) es alto respecto a la "
              f"velocidad nominal ({nominal:.1f} mm/s)")
    for av in geo.validar():
        print(f"AVISO: geometria: {av}")
    return c


# ---------------------------------------------------------------------------
# Clasificador
# ---------------------------------------------------------------------------
class Clasificador:
    """Estado crudo por frame + confirmacion por persistencia.

    Estado crudo: SIN_LINEAS si no hay lineas; si no, el de mayor prioridad entre
      ROCA_FUERA        m.n_fuera > 0
      ROCA_EN_BORDE     con histeresis: se activa con borde_mm < c.borde_margen_mm y se apaga
                        solo con borde_mm > c.borde_margen_mm + c.borde_histeresis_mm (o sin rocas)
      CARGA_DESCENTRADA m.carga_lat_mm is not None and abs(m.carga_lat_mm) > c.carga_max_mm
      DETENIDA          vel < c.umbral_vel_mm_s (absoluto)
      NORMAL
    Con m.luz_baja (luz insuficiente) no hay alarmas de roca: el crudo solo puede ser
    DETENIDA o NORMAL, y la histeresis de borde se reinicia.
    Un estado se confirma tras `persist` frames crudos seguidos iguales, salvo DETENIDA, que
    exige `persist_detenida` (None: round(c.persistencia_detenida_s * c.fps), minimo
    persist). Salir de DETENIDA usa `persist` como cualquier otro estado.
    """

    def __init__(self, calib, persist=3, ventana=5, persist_detenida=None):
        self.c = calib
        self.persist = persist
        if persist_detenida is None:
            persist_detenida = round(getattr(calib, "persistencia_detenida_s", 2.0)
                                     * getattr(calib, "fps", 10.0))
        self.persist_detenida = max(persist, int(persist_detenida))
        self.q = deque(maxlen=ventana)
        self.estado = "CALIBRANDO"
        self._cand, self._n = None, 0
        self._en_borde = False       # estado de la histeresis de ROCA_EN_BORDE

    def persistencia(self, estado):
        """Frames crudos seguidos que se exigen para confirmar `estado`."""
        return self.persist_detenida if estado == "DETENIDA" else self.persist

    def _borde(self, m):
        """Actualiza y devuelve la condicion de ROCA_EN_BORDE con histeresis."""
        c = self.c
        b = m.borde_mm
        if b is None:
            self._en_borde = False
        elif self._en_borde:
            self._en_borde = b <= c.borde_margen_mm + getattr(c, "borde_histeresis_mm", 0.0)
        else:
            self._en_borde = b < c.borde_margen_mm
        return self._en_borde

    def crudo(self, m, vel):
        c = self.c
        if not m.lineas_ok:
            self._en_borde = False
            return "SIN_LINEAS"
        if getattr(m, "luz_baja", False):
            self._en_borde = False
        else:
            en_borde = self._borde(m)
            if m.n_fuera > 0:
                return "ROCA_FUERA"
            if en_borde:
                return "ROCA_EN_BORDE"
            if m.carga_lat_mm is not None and abs(m.carga_lat_mm) > c.carga_max_mm:
                return "CARGA_DESCENTRADA"
        if vel is not None and vel < c.umbral_vel_mm_s:
            return "DETENIDA"
        return "NORMAL"

    def actualizar(self, m):
        """Devuelve dict(t, crudo, estado, vel_mm_s, carga_lat_mm, n_rocas, borde_mm, n_fuera,
        luz_baja, luz_rel, luz_fuente)."""
        c = self.c
        if m.resp == m.resp and m.resp >= RESP_MIN and m.dt > 0:
            self.q.append((abs(m.dy_px), m.dt))
        vel = (sum(a for a, _ in self.q) * c.mm_por_px / sum(b for _, b in self.q)
               if len(self.q) >= 2 else None)
        crudo = self.crudo(m, vel)
        need = self.persistencia(crudo)
        if self.estado == "CALIBRANDO" and crudo == self._cand and self._n + 1 >= need:
            self.estado, self._cand, self._n = crudo, None, 0
        elif crudo == self.estado:
            self._cand, self._n = None, 0
        elif crudo == self._cand:
            self._n += 1
            if self._n >= need:
                self.estado, self._cand, self._n = crudo, None, 0
        else:
            self._cand, self._n = crudo, 1
        return dict(t=m.t, crudo=crudo, estado=self.estado, vel_mm_s=vel,
                    carga_lat_mm=m.carga_lat_mm, n_rocas=m.n_rocas, borde_mm=m.borde_mm,
                    n_fuera=m.n_fuera, luz_baja=bool(getattr(m, "luz_baja", False)),
                    luz_rel=getattr(m, "luz_rel", float("nan")),
                    luz_fuente=getattr(m, "luz_fuente", None))
