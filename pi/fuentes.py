"""Fuentes de datos del servidor RockU.

Clase base `Fuente` con la interfaz comun (snapshot, stream por suscripcion, comandos,
historial) y dos implementaciones:

- `FuenteSim`: port a Python de pi/dashboard/js/sim.js. Misma fisica de rocas, maquina de
  estados con persistencia, escenarios, ruido, historial de 1 hora y ciclo automatico.
- `FuenteReal`: telefono (CorreaCam), `Detector` y `Clasificador` de deteccion.py. Al
  confirmarse un incidente de carga se guarda una foto de evidencia pedida al telefono.

Se vigila el estado de la CARGA (rocas oscuras sobre la correa blanca) y la velocidad.
Contrato de la API: docs/api.md. Unidades: vel en cm/s, carga_lat y borde en mm, n_rocas
entero, tiempos en milisegundos desde epoch.
"""
import hashlib
import inspect
import json
import logging
import math
import os
import queue
import random
import threading
import time
from collections import deque

log = logging.getLogger("rockU")

ESTADOS = ["CALIBRANDO", "NORMAL", "DETENIDA", "CARGA_DESCENTRADA", "ROCA_EN_BORDE", "ROCA_FUERA", "SIN_SENAL"]
# Limites por defecto de la correa manual de 80 mm (docs/api.md, "Contrato v2"). En fuente real salen
# de calibracion.json. vel_nom es solo del simulador (manivela, 8 cm/s).
LIM = {"vel_nom": 8.0, "vel_min": 1.5, "carga_max": 10.0, "borde_margen": 6.0}
CAMPOS_MEDIDA = ("vel", "carga_lat", "n_rocas", "borde")
TIPOS_CON_FOTO = ("ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA")
MAX_EVENTOS = 200
MAX_MUESTRAS = 900
VENTANA_SEG_MS = 3600 * 1000


class _GeoRespaldo:
    """Geometria por defecto (docs/api.md) para cuando deteccion.py no se puede importar
    (la fuente sim no exige OpenCV). Con deteccion.py disponible se usa GEOMETRIA_DEFECTO."""
    ancho_correa_mm = 80.0
    ancho_linea_mm = 6.0
    borde_a_centro_linea_mm = 9.0
    ancho_marca_mm = 6.0
    pasos_marcas_mm = (38.0, 62.0, 47.0, 69.0, 41.0, 68.0)
    ancho_lateral_mm = 5.5
    dist_lineas_mm = 62.0
    medio_mm = 40.0
    periodo_marcas_mm = 325.0


def geometria_defecto():
    try:
        import deteccion
        return deteccion.GEOMETRIA_DEFECTO
    except Exception:
        return _GeoRespaldo()


def geometria_de(calib):
    """Geometria de una calibracion; la por defecto si el objeto no la trae."""
    g = getattr(calib, "geometria", None) if calib is not None else None
    return g if g is not None else geometria_defecto()


def _con_geo(fn, *args, geo=None):
    """Llama a una funcion de deteccion.py pasando la geometria solo si su firma la admite."""
    try:
        if "geo" in inspect.signature(fn).parameters:
            return fn(*args, geo=geo)
    except (TypeError, ValueError):
        pass
    return fn(*args)


def geometria_api(geo):
    """Campo `geometria` del snapshot, en mm (docs/api.md)."""
    return {"ancho_correa": _r(geo.ancho_correa_mm, 2), "dist_lineas": _r(geo.dist_lineas_mm, 2),
            "ancho_linea": _r(geo.ancho_linea_mm, 2), "ancho_lateral": _r(geo.ancho_lateral_mm, 2)}


def ahora_ms():
    return int(time.time() * 1000)


def _r(v, d=1):
    if v is None or v != v:                                      # None o nan: sin dato (null en JSON)
        return None
    return round(float(v), d) + 0.0                              # + 0.0 evita "-0.0"


def _medida_api(m):
    """Medida redondeada para la API: n_rocas entero, el resto con un decimal."""
    return {"vel": _r(m.get("vel")), "carga_lat": _r(m.get("carga_lat")),
            "n_rocas": None if m.get("n_rocas") is None else int(m["n_rocas"]), "borde": _r(m.get("borde"))}


# ---------------------------------------------------------------------------
# Lectura de CPU y temperatura (Raspberry Pi). Si no hay /proc o /sys devuelve None.
# ---------------------------------------------------------------------------
class _Sistema:
    def __init__(self):
        self._ant = None

    def cpu(self):
        try:
            with open("/proc/stat") as f:
                p = [int(x) for x in f.readline().split()[1:]]
        except (OSError, ValueError):
            return None
        total, ocioso = sum(p), p[3] + (p[4] if len(p) > 4 else 0)
        ant, self._ant = self._ant, (total, ocioso)
        if not ant or total == ant[0]:
            return None
        return round(100.0 * (1 - (ocioso - ant[1]) / (total - ant[0])), 1)

    @staticmethod
    def temp():
        for ruta in ("/sys/class/thermal/thermal_zone0/temp",):
            try:
                with open(ruta) as f:
                    return round(int(f.read().strip()) / 1000.0, 1)
            except (OSError, ValueError):
                pass
        return None


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------
class Fuente:
    nombre = "base"

    def __init__(self, registro=None, dir_fotos=None):
        self.registro = registro
        self.dir_fotos = dir_fotos
        if dir_fotos:
            os.makedirs(dir_fotos, exist_ok=True)
        self.lock = threading.RLock()
        self._parar = threading.Event()
        self._hilos = []
        self._subs = []
        self._subs_lock = threading.Lock()
        self._sys = _Sistema()

        self.estado = "NORMAL"
        self.desde = ahora_ms()
        self.cand = {"estado": "NORMAL", "n": 0, "need": 1}
        self.medida = {"vel": LIM["vel_nom"], "carga_lat": None, "n_rocas": 0, "borde": None}
        self.senal = True
        self.fps = 0.0
        self.latencia_ms = None
        self.cpu = None
        self.temp_c = None
        self.calibrando = None           # None o {"progreso": 0..1}
        self.silenciada = False
        self.luz_baja = False            # brillo de la correa bajo luz_min_rel del calibrado
        self.luz_rel = None              # brillo de la correa / brillo calibrado; None si no se sabe
        self.limites = {"vel_min": LIM["vel_min"], "carga_max": LIM["carga_max"], "borde_margen": LIM["borde_margen"]}
        self.geometria = geometria_api(geometria_defecto())
        self.muestras = deque(maxlen=MAX_MUESTRAS)
        self.segmentos = []
        self.eventos = []                # mas reciente primero
        self._evento_abierto = None
        self._seq = 0

    # ----- ciclo de vida -----
    def iniciar(self):
        self._lanzar(self._hilo_pub, "pub")

    def detener(self):
        self._parar.set()
        for h in self._hilos:
            h.join(timeout=3)
        if self.registro:
            self.registro.flush()

    def _lanzar(self, fn, nombre):
        h = threading.Thread(target=fn, name="rockU-" + nombre, daemon=True)
        h.start()
        self._hilos.append(h)

    # ----- publicacion (SSE) -----
    def suscribir(self):
        q = queue.Queue(maxsize=500)
        with self._subs_lock:
            self._subs.append(q)
        return q

    def desuscribir(self, q):
        with self._subs_lock:
            if q in self._subs:
                self._subs.remove(q)

    def _pub(self, nombre, datos):
        with self._subs_lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait((nombre, datos))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((nombre, datos))
                except (queue.Empty, queue.Full):
                    pass

    # ----- vistas -----
    def status(self):
        with self.lock:
            return {
                "t": ahora_ms(), "estado": self.estado, "desde": self.desde, "cand": dict(self.cand),
                "medida": _medida_api(self.medida),
                "senal": self.senal, "fps": _r(self.fps), "latencia_ms": _r(self.latencia_ms, 0),
                "cpu": self.cpu, "temp_c": self.temp_c,
                "calibrando": dict(self.calibrando) if self.calibrando else None,
                "silenciada": self.silenciada,
                "luz_baja": bool(self.luz_baja), "luz_rel": _r(self.luz_rel, 2),
            }

    def snapshot(self):
        with self.lock:
            s = self.status()
            s["fuente"] = self.nombre
            s["limites"] = dict(self.limites)
            s["geometria"] = dict(self.geometria)
            s["muestras"] = [dict(m) for m in self.muestras]
            corte = ahora_ms() - VENTANA_SEG_MS
            s["segmentos"] = [dict(g) for g in self.segmentos if g["t1"] is None or g["t1"] >= corte]
            s["eventos"] = [dict(e) for e in self.eventos[:MAX_EVENTOS]]
            return s

    def lista_eventos(self, tipo=None, desde=None, limite=100):
        limite = max(1, min(int(limite), MAX_EVENTOS))
        if self.registro:
            return self.registro.cargar_eventos(limite, tipo, desde)
        with self.lock:
            out = [dict(e) for e in self.eventos
                   if (not tipo or e["tipo"] == tipo) and (desde is None or e["t"] >= desde)]
        return out[:limite]

    # ----- estado, segmentos y eventos -----
    def _aplicar_estado(self, nuevo, t=None):
        """Cambia el estado confirmado: cierra segmento y evento, abre los nuevos y avisa."""
        with self.lock:
            if nuevo == self.estado:
                return
            t = t or ahora_ms()
            prev = self.estado
            if self.segmentos and self.segmentos[-1]["t1"] is None:
                self.segmentos[-1]["t1"] = t
            self.segmentos.append({"estado": nuevo, "t0": t, "t1": None})
            if self._evento_abierto:
                ev = self._evento_abierto
                self._evento_abierto = None
                ev["dur_s"] = round((t - ev["t"]) / 1000.0, 1)
                if self.registro:
                    self.registro.cerrar_evento(ev["id"], ev["dur_s"])
                self._pub("evento_fin", {"id": ev["id"], "dur_s": ev["dur_s"]})
            self.estado, self.desde = nuevo, t
            self.cand = {"estado": nuevo, "n": 0, "need": 1}
            if nuevo == "NORMAL":
                self.silenciada = False
            self._pub("estado", {"t": t, "prev": prev, "next": nuevo})
            if nuevo not in ("NORMAL", "CALIBRANDO"):
                ev = self._crear_evento(nuevo, t)
                self._evento_abierto = ev
                self._pub("evento", dict(ev))

    def _crear_evento(self, tipo, t, snap=None, dur_s=None):
        snap = snap or _medida_api(self.medida)
        detalle, valor = textos_evento(tipo, snap, self.limites)
        ev = {"id": 0, "t": t, "tipo": tipo, "dur_s": dur_s, "detalle": detalle, "valor": valor,
              "foto": None, "snap": snap}
        if self.registro:
            ev["id"] = self.registro.guardar_evento(ev)
        else:
            self._seq += 1
            ev["id"] = self._seq
        self.eventos.insert(0, ev)
        del self.eventos[MAX_EVENTOS:]
        return ev

    def _asignar_foto(self, eid, jpg):
        """Guarda la foto de evidencia y la enlaza al evento."""
        if not self.dir_fotos or not jpg:
            return None
        ruta = os.path.join(self.dir_fotos, "%d.jpg" % eid)
        with open(ruta, "wb") as f:
            f.write(jpg)
        url = "/foto/%d.jpg" % eid
        with self.lock:
            for e in self.eventos:
                if e["id"] == eid:
                    e["foto"] = url
        if self.registro:
            self.registro.actualizar_foto(eid, url)
        return url

    def ruta_foto(self, eid):
        if not self.dir_fotos:
            return None
        ruta = os.path.join(self.dir_fotos, "%d.jpg" % int(eid))
        return ruta if os.path.isfile(ruta) else None

    # ----- historial persistido -----
    def _restaurar(self):
        """Carga muestras y eventos desde el registro. Devuelve True si habia datos."""
        reg = self.registro
        if not reg or reg.vacia():
            return False
        ahora = ahora_ms()
        self.muestras.extend(reg.cargar_muestras(MAX_MUESTRAS))
        self.eventos = reg.cargar_eventos(MAX_EVENTOS)
        t_ult = reg.ultima_muestra_t() or ahora
        # eventos que quedaron abiertos al apagar: se cierran en la ultima muestra
        for e in self.eventos:
            if e["dur_s"] is None:
                e["dur_s"] = round(max(0, t_ult - e["t"]) / 1000.0, 1)
                reg.cerrar_evento(e["id"], e["dur_s"])
        self._seq = max([e["id"] for e in self.eventos] + [0])
        # segmentos de la ultima hora: tramos de eventos con huecos en NORMAL
        corte = ahora - VENTANA_SEG_MS
        recientes = sorted((e for e in self.eventos if e["t"] + (e["dur_s"] or 0) * 1000 >= corte), key=lambda e: e["t"])
        t = max(corte, self.muestras[0]["t"]) if self.muestras else ahora
        for e in recientes:
            t0, t1 = max(e["t"], corte), e["t"] + int((e["dur_s"] or 0) * 1000)
            if t0 > t:
                self.segmentos.append({"estado": "NORMAL", "t0": t, "t1": t0})
            if t1 > max(t, t0):
                self.segmentos.append({"estado": e["tipo"], "t0": t0, "t1": t1})
                t = t1
        return True

    # ----- publicador: tick 5 Hz, muestra 1 Hz -----
    def _hilo_pub(self):
        n = 0
        prox = time.monotonic()
        while not self._parar.is_set():
            prox += 0.2
            n += 1
            try:
                if n % 5 == 0 and self.nombre == "real":
                    c = self._sys.cpu()
                    if c is not None:
                        self.cpu = c
                    self.temp_c = self._sys.temp()
                self._pub("tick", self.status())
                if n % 5 == 0:
                    m = self._tomar_muestra()
                    self._pub("muestra", m)
            except Exception:                      # el publicador nunca debe morir
                log.exception("error en el publicador")
            esp = prox - time.monotonic()
            if esp > 0:
                self._parar.wait(esp)
            else:
                prox = time.monotonic()

    def _tomar_muestra(self):
        with self.lock:
            s = {"t": ahora_ms()}
            s.update(_medida_api(self.medida))
            s["estado"] = self.estado
            self.muestras.append(s)
        if self.registro:
            self.registro.guardar_muestra(s)
        return s

    # ----- interfaz que implementan las fuentes -----
    def cmd(self, d):
        """Ejecuta un comando de /api/cmd. Devuelve (ok, mensaje)."""
        acc = d.get("accion")
        if acc == "silenciar":
            with self.lock:
                self.silenciada = bool(d.get("valor", not self.silenciada))
            return True, ""
        if acc == "calibrar":
            return self._calibrar()
        return self._cmd_fuente(acc, d)

    def _calibrar(self):
        return False, "no disponible"

    def _cmd_fuente(self, acc, d):
        return False, "accion desconocida o no disponible en esta fuente: %s" % acc

    def frame_jpg(self):
        return None


def _g(v):
    """Numero sin ceros sobrantes: 20.0 -> '20', 12.5 -> '12.5'."""
    return "%g" % round(float(v), 1)


SIN_MEDIDA = "Sin medida"


def _t1(v):
    """Un decimal con redondeo de mitad hacia afuera, igual que fmt1 de sim.js; nunca '-0.0'."""
    r = math.floor(abs(float(v)) * 10 + 0.5) / 10
    return "%.1f" % (-r if v < 0 and r != 0 else r)


def _s1(v):
    t = _t1(v)
    return t if t.startswith("-") else "+" + t


def textos_evento(tipo, snap, limites):
    """Detalle y medida del evento, con los mismos textos que sim.js (tabla de docs/api.md)."""
    if tipo == "DETENIDA":
        return ("Velocidad bajo %s cm/s" % _t1(limites.get("vel_min", LIM["vel_min"])),
                "%s cm/s" % _t1(snap.get("vel") or 0.0))
    if tipo == "CARGA_DESCENTRADA":
        c = _s1(snap.get("carga_lat") or 0.0)
        return ("Carga descentrada %s mm (límite %s mm)" % (c, _g(limites.get("carga_max", LIM["carga_max"]))),
                "%s mm" % c)
    if tipo == "ROCA_EN_BORDE":
        b = snap.get("borde")
        margen = _g(limites.get("borde_margen", LIM["borde_margen"]))
        if b is None:
            return "Roca en la zona de borde (margen %s mm)" % margen, SIN_MEDIDA
        b = _t1(b)
        return "Roca a %s mm del borde (margen %s mm)" % (b, margen), "%s mm" % b
    if tipo == "ROCA_FUERA":
        b = snap.get("borde")
        if b is None:
            return "Roca fuera de la correa", SIN_MEDIDA
        a = _t1(abs(b))                                     # siempre hacia afuera, nunca "-0.0"
        return "Roca fuera de la correa, %s mm más allá del borde" % a, "%s mm" % _t1(-abs(b))
    if tipo == "SIN_SENAL":
        return "Sin frames del teléfono", "Sin datos"
    return "", ""


# ---------------------------------------------------------------------------
# Simulador
# ---------------------------------------------------------------------------
# Misma mecanica fisica que pi/dashboard/js/sim.js (parametros en docs/api.md):
# las rocas nacen antes de la vista, avanzan con la correa y salen por el otro lado.
# Coordenadas en mm: x lateral desde el centro de la correa (bordes en +-MEDIO, 40 mm), y en el
# sentido de avance. La vista de la camara cubre 180 mm de correa (|y| <= 90).
# persistencia en ticks de 0.1 s (docs/api.md)
NEED = {"ROCA_FUERA": 3, "ROCA_EN_BORDE": 3, "CARGA_DESCENTRADA": 10, "DETENIDA": 20, "SIN_SENAL": 20, "NORMAL": 8}
PASO = 0.1
ESCENARIOS = ("normal", "detener", "descentrada", "borde", "fuera", "senal", "luz", "calibrar")
GEO = geometria_defecto()
MEDIO = float(GEO.medio_mm)   # media correa (80 mm de ancho: bordes en +-40)
VISTA = 180.0                 # mm de correa visibles a lo largo
VENTANA = 50                  # ticks de la ventana del centroide de la carga (5 s)
Y_IN, Y_OUT = -150.0, 150.0   # las rocas nacen y se retiran fuera de la vista
LUZ_NOMINAL = 0.98            # brillo relativo de la correa con buena luz
LUZ_MIN_REL = 0.6             # bajo esto el detector marca luz_baja
MARGEN_NACER = LIM["borde_margen"] + 2.0   # las rocas normales nacen al menos a este margen del borde
DISP_CARGA = 20.0             # dispersion lateral de las rocas alrededor de la carga (mm)
# Manivela: la velocidad no es constante. El objetivo se multiplica por un factor lento (cada
# vuelta mas fuerte o mas floja) y otro rapido (cada media vuelta). Con 8 cm/s nominales el
# minimo es de unos 5 cm/s, siempre sobre vel_min: no genera DETENIDA.
MANIVELA = ((0.28, 6.5, 0.0), (0.08, 1.4, 0.9))      # (amplitud relativa, periodo s, fase rad)


def factor_manivela(secs):
    return 1.0 + sum(a * math.sin(2.0 * math.pi * secs / per + fase) for a, per, fase in MANIVELA)
ESTADOS_CARGA = ("ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA")


def _gauss(rng):
    return (rng.random() + rng.random() + rng.random() - 1.5) / 1.5


def roca_borde(r):
    """Margen de una roca al borde mas cercano: positivo hacia adentro, negativo si sobresale."""
    return MEDIO - (abs(r["x"]) + r["w"] / 2.0)


def roca_fuera(r):
    return abs(r["x"]) > MEDIO


def en_vista(r):
    return abs(r["y"]) <= VISTA / 2.0


class FuenteSim(Fuente):
    nombre = "sim"

    def __init__(self, registro=None, dir_fotos=None, auto=True, escala=1.0, semilla=None, sembrar=True):
        super().__init__(registro, dir_fotos)
        self.rng = random.Random(semilla)
        self.auto = auto
        self.escala = float(escala)         # >1 acelera el tiempo simulado (pruebas)
        self.a = {"vel": LIM["vel_nom"], "carga_lat": 0.0, "luz": LUZ_NOMINAL}   # valores reales
        self.tg = {"vel": LIM["vel_nom"], "carga_lat": 0.0}                     # objetivos
        self.luz_obj = LUZ_NOMINAL
        self.luz_hasta = 0.0
        self.ticks = 0
        self.senal_sim = True
        self.calib = None                   # ticks que faltan de calibracion
        self.rocas = []                     # dicts x, y, w, h, caida, quieta
        self.ventana = deque(maxlen=VENTANA)   # (suma area*x, suma area) por tick
        self.prox_hueco = self.rng.uniform(28, 55)
        self.especial = None                # roca pedida por un escenario: "borde" o "fuera"
        self.incidente_hasta = 0.0
        self.auto_en = self.rng.uniform(8, 14)
        self._cand_estado, self._cand_n = "NORMAL", 0
        self.fps, self.latencia_ms = 14.6, 70
        self.cpu, self.temp_c = 31.0, 53.0
        self.luz_rel, self.luz_baja = LUZ_NOMINAL, False
        self.medida = {"vel": LIM["vel_nom"], "carga_lat": 0.0, "n_rocas": 0, "borde": None}
        self._precargar()
        restaurado = self._restaurar() if registro else False
        if not restaurado and sembrar:
            self._sembrar()
        if not self.segmentos:
            self.segmentos.append({"estado": "NORMAL", "t0": self.desde, "t1": None})
        else:
            if self.segmentos[-1]["t1"] is not None:
                self.segmentos.append({"estado": "NORMAL", "t0": self.segmentos[-1]["t1"], "t1": None})
        self.desde = self.segmentos[-1]["t0"]

    # ----- historial inicial: una hora con algunos incidentes -----
    def _sembrar(self):
        ahora = ahora_ms()
        plan = [
            (3480, 21, "CARGA_DESCENTRADA", {"carga_lat": 13.4, "n_rocas": 5, "borde": 9.6}),
            (3120, 2, "ROCA_EN_BORDE", {"carga_lat": 3.2, "n_rocas": 4, "borde": 2.4}),
            (2760, 71, "DETENIDA", {"carga_lat": 1.0, "n_rocas": 4, "borde": 12.0}),
            (2250, 8, "ROCA_FUERA", {"carga_lat": -1.8, "n_rocas": 4, "borde": -8.2}),
            (1860, 17, "CARGA_DESCENTRADA", {"carga_lat": -15.2, "n_rocas": 5, "borde": 8.4}),
            (1320, 12, "SIN_SENAL", {"carga_lat": None, "n_rocas": 0, "borde": None}),
            (960, 48, "DETENIDA", {"carga_lat": -0.5, "n_rocas": 3, "borde": 12.8}),
            (420, 2, "ROCA_EN_BORDE", {"carga_lat": -2.1, "n_rocas": 5, "borde": 3.6}),
        ]
        t = ahora - 3600000
        self.segmentos.append({"estado": "CALIBRANDO", "t0": t, "t1": t + 30000})
        t += 30000
        for ago, dur, tipo, d in plan:
            t0, t1 = ahora - ago * 1000, ahora - ago * 1000 + dur * 1000
            if t0 > t:
                self.segmentos.append({"estado": "NORMAL", "t0": t, "t1": t0})
            self.segmentos.append({"estado": tipo, "t0": t0, "t1": t1})
            t = t1
            snap = {"vel": 0.2 if tipo == "DETENIDA" else 8.1}
            snap.update(d)
            ev = self._crear_evento(tipo, t0, snap=snap, dur_s=float(dur))
            if self.registro:
                self.registro.cerrar_evento(ev["id"], float(dur))
        self.segmentos.append({"estado": "NORMAL", "t0": t, "t1": None})
        rng = self.rng
        for i in range(300, 0, -1):         # ultimos 5 minutos en regimen normal, como sim.js
            self.muestras.append({
                "t": ahora - i * 1000, "vel": _r(LIM["vel_nom"] * factor_manivela(i) + _gauss(rng) * 0.14),
                "carga_lat": _r(_gauss(rng) * 1.6 + math.sin(i / 23.0) * 1.3),
                "n_rocas": max(1, int(round(4 + _gauss(rng) * 2))),
                "borde": _r(14 + _gauss(rng) * 4.5), "estado": "NORMAL"})

    def _precargar(self):
        """Correa ya cargada al partir: avanza la fisica sin registrar nada."""
        n = int(round((Y_OUT - Y_IN) / (LIM["vel_nom"] * 10 * PASO))) + VENTANA
        for _ in range(n):
            self._fisica()
        self._medir()

    # ----- ciclo -----
    def iniciar(self):
        super().iniciar()
        self._lanzar(self._hilo_sim, "sim")

    def _hilo_sim(self):
        prox = time.monotonic()
        paso = PASO / self.escala
        while not self._parar.is_set():
            prox += paso
            try:
                self._paso()
            except Exception:
                log.exception("error en el simulador")
            esp = prox - time.monotonic()
            if esp > 0:
                self._parar.wait(esp)
            else:
                prox = time.monotonic()

    # ----- escenarios y comandos -----
    def _restaurar_objetivos(self):
        self.tg.update(vel=LIM["vel_nom"], carga_lat=0.0)
        self.senal_sim = True
        self.incidente_hasta = 0.0
        self.especial = None
        self.rocas = [r for r in self.rocas if not r["quieta"] and not r["caida"]]   # se retira la roca caida

    def _hueco(self):
        """mm de correa hasta la proxima roca; a veces un tramo vacio mas largo que la vista."""
        rng = self.rng
        return rng.uniform(200, 320) if rng.random() < 0.06 else rng.uniform(28, 55)

    def escenario(self, nombre):
        secs = self.ticks * PASO
        rng = self.rng
        with self.lock:
            if nombre == "normal":
                self._restaurar_objetivos()
                self.luz_obj, self.luz_hasta = LUZ_NOMINAL, 0.0
            elif nombre == "detener":
                self.tg["vel"] = 0.0
                self.incidente_hasta = secs + rng.uniform(10, 15)
            elif nombre == "descentrada":
                self.tg["carga_lat"] = rng.choice([-1, 1]) * rng.uniform(13, 18)
                self.incidente_hasta = secs + rng.uniform(12, 17)
            elif nombre in ("borde", "fuera"):      # la proxima roca que entra es la del escenario
                self.especial = nombre
                self.prox_hueco = min(self.prox_hueco, rng.uniform(28, 55))
            elif nombre == "senal":
                self.senal_sim = False
                self.incidente_hasta = secs + rng.uniform(6, 9)
            elif nombre == "luz":                   # la luz cae bajo el 60 % del brillo calibrado
                self.luz_obj = rng.uniform(0.35, 0.5)
                self.luz_hasta = secs + rng.uniform(8, 12)
            elif nombre == "calibrar":
                self._calibrar()
            else:
                return False
        return True

    def _calibrar(self):
        with self.lock:
            self.calib = 60
        return True, ""

    def _cmd_fuente(self, acc, d):
        if acc == "escenario":
            ok = self.escenario(d.get("nombre"))
            return ok, "" if ok else "escenario desconocido: %s" % d.get("nombre")
        if acc == "objetivo":
            try:
                with self.lock:
                    for k in ("vel", "carga_lat"):
                        if d.get(k) is not None:
                            self.tg[k] = float(d[k])
                    self.incidente_hasta = 0.0
            except (TypeError, ValueError):
                return False, "valor no numérico"
            return True, ""
        if acc == "auto":
            self.auto = bool(d.get("valor", True))
            return True, ""
        return False, "accion desconocida: %s" % acc

    # ----- fisica de un tick: velocidad, avance, rocas y ventana del centroide -----
    def _nueva_roca(self):
        rng, a = self.rng, self.a
        w = rng.uniform(12, 25)
        r = {"y": Y_IN, "w": w, "h": w * rng.uniform(0.75, 1.05), "caida": None, "quieta": False}
        lado = -1 if a["carga_lat"] < -1 else 1 if a["carga_lat"] > 1 else rng.choice([-1, 1])
        if self.especial == "borde":
            # queda entre 1 y 4 mm del borde, dentro de la zona de borde
            r["x"] = lado * (MEDIO - w / 2 - rng.uniform(1, 4))
            self.especial = None
        elif self.especial == "fuera":
            # viaja pegada a la zona de borde y a media vista cae al fondo, fuera de la correa
            w = r["w"] = rng.uniform(12, 18)
            r["h"] = w * rng.uniform(0.8, 1.0)
            r["x"] = lado * (MEDIO - MARGEN_NACER - w / 2)
            r["caida"] = {"en": rng.uniform(-30, 0), "a": lado * (MEDIO + rng.uniform(1, 4))}
            self.especial = None
            self.incidente_hasta = 0.0
        else:
            lim = MEDIO - MARGEN_NACER - w / 2
            r["x"] = max(-lim, min(lim, a["carga_lat"] + _gauss(rng) * DISP_CARGA))
        self.rocas.append(r)

    def _fisica(self):
        a, tg, rng = self.a, self.tg, self.rng
        vel_obj = tg["vel"] * factor_manivela(self.ticks * PASO)     # manivela: velocidad no constante
        kv = 1 - math.exp(-PASO / (0.35 if vel_obj < a["vel"] else 0.9))
        kc = 1 - math.exp(-PASO / 0.9)
        kl = 1 - math.exp(-PASO / 0.6)
        a["vel"] += (vel_obj - a["vel"]) * kv
        if a["vel"] < 0.01 and tg["vel"] == 0:
            a["vel"] = 0.0
        a["carga_lat"] += (tg["carga_lat"] - a["carga_lat"]) * kc
        a["luz"] += (self.luz_obj - a["luz"]) * kl
        adv = a["vel"] * 10 * PASO
        self.prox_hueco -= adv
        if self.prox_hueco <= 0 and a["vel"] > 0.3:
            self._nueva_roca()
            self.prox_hueco = self._hueco()
        sa = sax = 0.0
        quedan = []
        for r in self.rocas:
            if not r["quieta"]:
                r["y"] += adv
            c = r["caida"]
            if c and r["y"] >= c["en"]:
                # se desliza fuera de la correa en unas decimas y queda quieta sobre el fondo
                r["x"] += (c["a"] - r["x"]) * 0.6
                if abs(c["a"] - r["x"]) < 0.5:
                    r["x"], r["quieta"], r["caida"] = c["a"], True, None
                    self.incidente_hasta = self.ticks * PASO + rng.uniform(6, 9)
            if r["y"] > Y_OUT:
                continue
            quedan.append(r)
            if en_vista(r) and not roca_fuera(r):
                ar = r["w"] * r["h"]
                sa += ar
                sax += ar * r["x"]
        self.rocas = quedan
        self.ventana.append((sax, sa))

    def _medir(self):
        """Medidas con ruido a partir del estado real."""
        a, rng, m = self.a, self.rng, self.medida
        sax = sum(v[0] for v in self.ventana)
        sa = sum(v[1] for v in self.ventana)
        vista = [r for r in self.rocas if en_vista(r)]
        bmin = min((roca_borde(r) for r in vista), default=None)
        m["vel"] = max(0.0, a["vel"] + _gauss(rng) * (0.03 if a["vel"] < 0.3 else 0.14))
        m["carga_lat"] = sax / sa + _gauss(rng) * 0.3 if sa > 0 else None
        m["n_rocas"] = len(vista)
        m["borde"] = None if bmin is None else bmin + _gauss(rng) * 0.3
        self.luz_rel = max(0.0, a["luz"] + _gauss(rng) * 0.01)
        self.luz_baja = self.luz_rel < LUZ_MIN_REL

    # ----- un paso de 0.1 s -----
    def _paso(self):
        with self.lock:
            rng = self.rng
            ahora = ahora_ms()
            self.ticks += 1
            secs = self.ticks * PASO
            self._fisica()
            if self.incidente_hasta and secs >= self.incidente_hasta:     # incidentes con fin programado
                self._restaurar_objetivos()
            if self.luz_hasta and secs >= self.luz_hasta:
                self.luz_obj, self.luz_hasta = LUZ_NOMINAL, 0.0
            if self.senal_sim:
                self._medir()
                self.fps = 14.3 + _gauss(rng) * 0.5
                self.latencia_ms = 70 + _gauss(rng) * 6 + (-8 if self.a["vel"] == 0 else 0)
            else:
                self.fps = 0.0
                self.luz_rel, self.luz_baja = None, False       # sin frames no se sabe
            self.senal = self.senal_sim
            self.cpu = round(max(18.0, min(58.0, self.cpu + _gauss(rng) * 1.6 + (31 - self.cpu) * 0.05)), 1)
            self.temp_c = round(max(48.0, min(62.0, self.temp_c + _gauss(rng) * 0.1 + (53 - self.temp_c) * 0.01)), 1)
            self._evaluar_estado(ahora)
            self._auto_director()

    def _crudo(self):
        """Estado crudo del tick, con la prioridad de docs/api.md. Con luz insuficiente no se
        confian las rocas: no hay estados de carga, solo DETENIDA o NORMAL."""
        m = self.medida
        if not self.senal:
            return "SIN_SENAL"
        if not self.luz_baja:
            if any(en_vista(r) and roca_fuera(r) for r in self.rocas):
                return "ROCA_FUERA"
            if m["borde"] is not None and m["borde"] < LIM["borde_margen"]:
                return "ROCA_EN_BORDE"
            if m["carga_lat"] is not None and abs(m["carga_lat"]) > LIM["carga_max"]:
                return "CARGA_DESCENTRADA"
        if m["vel"] < LIM["vel_min"]:
            return "DETENIDA"
        return "NORMAL"

    def _evaluar_estado(self, ahora):
        if self.calib is not None:
            self.calib -= 1
            self.calibrando = {"progreso": round(1 - max(0, self.calib) / 60.0, 3)}
            raw = "CALIBRANDO"
            if self.calib <= 0:
                self.calib, self.calibrando, raw = None, None, "NORMAL"
                self._cand_estado, self._cand_n = "NORMAL", NEED["NORMAL"]
        else:
            self.calibrando = None
            raw = self._crudo()
        if raw == self.estado:
            self._cand_estado, self._cand_n = raw, 0
            self.cand = {"estado": raw, "n": 0, "need": 1}
            return
        if self._cand_estado == raw:
            self._cand_n += 1
        else:
            self._cand_estado, self._cand_n = raw, 1
        need = 1 if raw == "CALIBRANDO" else NEED.get(raw, 5)
        self.cand = {"estado": raw, "n": min(self._cand_n, need), "need": need}
        if self._cand_n >= need:
            self._aplicar_estado(raw, ahora)

    def _ocupado(self):
        return bool(self.especial or self.luz_hasta or any(r["caida"] or r["quieta"] for r in self.rocas))

    def _auto_director(self):
        if (not self.auto or self.incidente_hasta or self._ocupado() or self.estado != "NORMAL"
                or self.calib is not None):
            return
        self.auto_en -= PASO
        if self.auto_en <= 0:
            self.escenario(self.rng.choice(["detener", "descentrada", "borde", "borde", "fuera", "senal"]))
            self.auto_en = self.rng.uniform(16, 30)


# ---------------------------------------------------------------------------
# Fuente real: telefono + Detector + Clasificador
# ---------------------------------------------------------------------------
# colores BGR por estado para el frame anotado
COLORES_ESTADO = {"NORMAL": (74, 138, 11), "DETENIDA": (42, 52, 214), "CARGA_DESCENTRADA": (0, 161, 242),
                  "ROCA_EN_BORDE": (0, 110, 245), "ROCA_FUERA": (60, 20, 200), "SIN_SENAL": (128, 106, 91),
                  "CALIBRANDO": (128, 106, 91)}
# campos de la calibracion que se ajustan a mano en el JSON y se conservan al recalibrar
# (el ancho de la correa ya no es un campo: es propiedad de la geometria, que tambien se conserva)
CAMPOS_MANUALES = ("umbral_oscuro", "borde_margen_mm", "carga_max_mm", "kernel_apertura_mm",
                   "borde_histeresis_mm", "luz_min_rel", "geometria", "umbral_vel_mm_s", "persistencia_detenida_s")


class FuenteReal(Fuente):
    nombre = "real"

    SEG_SIN_SENAL = 2.0       # sin frame valido durante este tiempo: SIN_SENAL

    def __init__(self, telefono, ruta_calibracion="calibracion.json", registro=None, dir_fotos=None,
                 fps_objetivo=10.0, calib_s=6.0, sesion=None):
        super().__init__(registro, dir_fotos)
        import cv2                                           # importados aqui para que la fuente sim no los exija
        import numpy as np
        import requests
        import deteccion
        self.cv2, self.np, self.requests, self.det_mod = cv2, np, requests, deteccion
        self.base = telefono.rstrip("/")
        if self.base.endswith("/capture"):
            self.base = self.base[:-len("/capture")]
        self.ses = sesion or requests.Session()
        self.ruta_calib = ruta_calibracion
        self.fps_obj = fps_objetivo
        self.calib_s = calib_s
        self.sin_calibrar = True
        self.calib = deteccion.Calibracion()
        if ruta_calibracion and os.path.isfile(ruta_calibracion):
            try:
                self.calib = deteccion.Calibracion.cargar(ruta_calibracion)
                self.sin_calibrar = False
            except Exception:
                log.exception("no pude leer %s, parto en CALIBRANDO", ruta_calibracion)
        self.det = deteccion.Detector(self.calib)
        self.clf = deteccion.Clasificador(self.calib)
        self._ult_clf = "NORMAL"
        self._actualizar_limites()

        self.estado = "CALIBRANDO"
        self.medida = {"vel": 0.0, "carga_lat": None, "n_rocas": 0, "borde": None}
        self._ultimo_ok = time.monotonic()                   # gracia de arranque para el teléfono
        self._hash = None
        self._fps_ema = 0.0
        self._t_frame = None
        self._n_frames = 0
        self._ult_img = None
        self._ult_m = None
        self._ult_info = None
        self._ult_jpg = None
        self._cache_anot = (None, None)
        self._calib_buf = None
        self._calib_imgs = None
        self._calib_t0 = 0.0
        self.error_calibracion = None
        self.senal = True
        self._restaurar() if registro else None
        if self.segmentos and self.segmentos[-1]["t1"] is not None:
            self.segmentos.append({"estado": "CALIBRANDO", "t0": self.segmentos[-1]["t1"], "t1": None})
        elif not self.segmentos:
            self.segmentos.append({"estado": "CALIBRANDO", "t0": self.desde, "t1": None})
        self.desde = self.segmentos[-1]["t0"]

    def _actualizar_limites(self):
        c = self.calib
        self.limites = {"vel_min": round(c.umbral_vel_mm_s / 10.0, 2), "carga_max": round(c.carga_max_mm, 1),
                        "borde_margen": round(c.borde_margen_mm, 1)}
        self.geometria = geometria_api(geometria_de(c))

    def iniciar(self):
        super().iniciar()
        self._lanzar(self._hilo_captura, "captura")
        self._lanzar(self._hilo_eval, "eval")

    # ----- captura y deteccion -----
    def _hilo_captura(self):
        paso = 1.0 / self.fps_obj
        prox = time.monotonic()
        while not self._parar.is_set():
            ahora = time.monotonic()
            if ahora < prox:
                self._parar.wait(min(prox - ahora, 0.02))
                continue
            prox += paso
            if prox < ahora - paso:
                prox = ahora
            try:
                self._una_captura()
            except Exception:
                log.exception("error procesando un frame")
                self._parar.wait(0.2)

    def _pedir_jpg(self, timeout=1.5):
        """Pide /capture al telefono. Devuelve (bytes o None, ms de latencia)."""
        t0 = time.monotonic()
        try:
            r = self.ses.get(self.base + "/capture", timeout=timeout)
            if r.status_code == 200 and r.content[:2] == b"\xff\xd8":
                return r.content, (time.monotonic() - t0) * 1000.0
        except self.requests.RequestException:
            pass
        return None, None

    def _una_captura(self):
        jpg, lat = self._pedir_jpg()
        if jpg is None:
            self._parar.wait(0.15)
            return
        h = hashlib.md5(jpg).hexdigest()
        if h == self._hash:                      # mismo frame que el anterior: no sirve para medir movimiento
            return
        self._hash = h
        img = self.cv2.imdecode(self.np.frombuffer(jpg, self.np.uint8), self.cv2.IMREAD_REDUCED_GRAYSCALE_2)
        if img is None:
            return
        t = time.monotonic()
        with self.lock:
            hubo_corte = t - self._ultimo_ok > self.SEG_SIN_SENAL
            if hubo_corte:                       # tras un corte, el frame previo ya no sirve para correlacionar
                self.det.prev = None
                self.clf.q.clear()
            det, clf = self.det, self.clf
        m = det.procesar(img, t)
        info = clf.actualizar(m)
        with self.lock:
            self._ultimo_ok = t
            self.latencia_ms = lat
            if self._t_frame:
                inst = 1.0 / max(1e-3, t - self._t_frame)
                self._fps_ema = inst if not self._fps_ema else 0.8 * self._fps_ema + 0.2 * inst
            self._t_frame, self.fps = t, self._fps_ema
            self._n_frames += 1
            self._ult_img, self._ult_m, self._ult_info, self._ult_jpg = img, m, info, jpg
            if self._calib_buf is not None:
                self._calib_buf.append(m)
                if len(self._calib_buf) % 2 == 1:          # la mitad de los frames basta para el brillo
                    self._calib_imgs.append(self.det_mod.preparar(img))
            # aviso de luz: del Clasificador (o de la Medida si el dict no lo trae). Sin
            # calibracion no hay brillo de referencia: no se sabe (null) y no hay aviso.
            if self.sin_calibrar:
                self.luz_baja, self.luz_rel = False, None
            else:
                self.luz_baja = bool(info.get("luz_baja", getattr(m, "luz_baja", False)))
                self.luz_rel = info.get("luz_rel", getattr(m, "luz_rel", None))
            mm = self.medida
            if info.get("vel_mm_s") is not None:
                mm["vel"] = info["vel_mm_s"] / 10.0
            if m.lineas_ok:                      # sin lineas no hay regla: se conserva la ultima medida de carga
                mm["carga_lat"] = info.get("carga_lat_mm")
                mm["n_rocas"] = info.get("n_rocas", 0)
                mm["borde"] = info.get("borde_mm")

    # ----- evaluacion del estado a 10 Hz -----
    def _hilo_eval(self):
        prox = time.monotonic()
        while not self._parar.is_set():
            prox += 0.1
            try:
                self._evaluar()
            except Exception:
                log.exception("error evaluando el estado")
            esp = prox - time.monotonic()
            if esp > 0:
                self._parar.wait(esp)
            else:
                prox = time.monotonic()

    def _estado_clf(self):
        e = self.clf.estado
        if e == "SIN_LINEAS":                    # hay frames pero sin lineas: se conserva el ultimo estado confirmado
            return self._ult_clf if not self.sin_calibrar else "CALIBRANDO"
        if e != "CALIBRANDO":
            self._ult_clf = e
        return e

    def _persist(self, estado):
        if hasattr(self.clf, "persistencia"):    # DETENIDA tiene persistencia propia
            return int(self.clf.persistencia(estado))
        p = self.clf.persist
        if isinstance(p, dict):
            return int(p.get(estado, 3))
        return int(p)

    def _evaluar(self):
        ahora = time.monotonic()
        foto = None
        with self.lock:
            self.senal = (ahora - self._ultimo_ok) < self.SEG_SIN_SENAL
            if not self.senal:                   # sin frames no se sabe cuanta luz hay
                self.luz_baja, self.luz_rel = False, None
            self._avanzar_calibracion(ahora)
            if not self.senal:
                nuevo = "SIN_SENAL"
            elif self._calib_buf is not None or self.sin_calibrar:
                nuevo = "CALIBRANDO"
            else:
                nuevo = self._estado_clf()
            # candidato en curso del clasificador, para la barra de confirmacion
            cand = getattr(self.clf, "_cand", None)
            if cand and cand not in ("SIN_LINEAS", self.estado) and not self.sin_calibrar:
                need = self._persist(cand)
                self.cand = {"estado": cand, "n": min(int(self.clf._n), need), "need": need}
            else:
                self.cand = {"estado": nuevo, "n": 0, "need": 1}
            previo = self._evento_abierto
            self._aplicar_estado(nuevo)
            ev = self._evento_abierto
            if ev is not None and ev is not previo and ev["tipo"] in TIPOS_CON_FOTO:
                foto = ev["id"]
        if foto is not None:
            threading.Thread(target=self._foto_evento, args=(foto,), daemon=True).start()

    # ----- calibracion -----
    def _calibrar(self):
        """Mide `calib_s` segundos con la correa vacia en marcha y recalcula la calibracion.

        Usa calibrar() de deteccion.py con las Medida acumuladas del detector en marcha y los
        frames de trabajo (para el brillo de la correa). No incluye una grabacion de correa
        detenida (se podria pasar como `detenida=`): ese es el punto de extension.
        """
        with self.lock:
            if self._calib_buf is not None:
                return False, "ya hay una calibración en curso"
            if not self.senal:
                return False, "sin imagen del teléfono"
            self._calib_buf, self._calib_imgs = [], []
            self._calib_t0 = time.monotonic()
            self.error_calibracion = None
            self.calibrando = {"progreso": 0.0}
        return True, ""

    def _avanzar_calibracion(self, ahora):
        if self._calib_buf is None:
            self.calibrando = None
            return
        prog = (ahora - self._calib_t0) / self.calib_s
        if prog < 1.0:
            self.calibrando = {"progreso": round(prog, 3)}
            return
        buf, imgs = self._calib_buf, self._calib_imgs
        self._calib_buf, self._calib_imgs, self.calibrando = None, None, None
        try:
            c = self.det_mod.calibrar(buf, imagenes=imgs)
        except Exception as e:                   # pocas lineas, correa quieta, correa saturada, etc.
            # se conserva la calibracion anterior (o se sigue en CALIBRANDO si no habia)
            self.error_calibracion = str(e)
            log.warning("calibración fallida: %s", e)
            return
        if not self.sin_calibrar:                # se conservan los ajustes hechos a mano en el JSON
            for k in CAMPOS_MANUALES:
                if hasattr(self.calib, k) and hasattr(c, k):
                    setattr(c, k, getattr(self.calib, k))
        self.calib, self.sin_calibrar = c, False
        self.det = self.det_mod.Detector(c)
        self.clf = self.det_mod.Clasificador(c)
        self._ult_clf = "NORMAL"
        self._actualizar_limites()
        if self.ruta_calib:
            try:
                c.guardar(self.ruta_calib)
            except OSError:
                log.exception("no pude guardar %s", self.ruta_calib)
        log.info("calibración lista: %s", self.limites)

    # ----- foto de evidencia -----
    def _foto_evento(self, eid):
        jpg, _ = self._pedir_jpg(timeout=1.5)     # captura inmediata
        if jpg is None:
            jpg = self._ult_jpg                   # respaldo: el ultimo frame recibido
        try:
            self._asignar_foto(eid, jpg)
        except OSError:
            log.exception("no pude guardar la foto del evento %s", eid)

    # ----- frame anotado -----
    def frame_jpg(self):
        with self.lock:
            n, img, m = self._n_frames, self._ult_img, self._ult_m
            estado = self.estado
            mm = dict(self.medida)
            calib, det = self.calib, self.det
            if self._cache_anot[0] == (n, estado):
                return self._cache_anot[1]
        if img is None:
            return None
        cv2, D = self.cv2, self.det_mod
        g = D.preparar(img)
        vis = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
        h, w = g.shape
        col = COLORES_ESTADO.get(estado, (128, 128, 128))
        mm_px = getattr(m, "mm_px", float("nan")) if m is not None else float("nan")
        if m is not None and m.lineas_ok and mm_px == mm_px and mm_px > 0:
            try:
                self._anotar_carga(vis, g, m, mm_px, calib, det)
            except Exception:
                log.exception("no pude anotar el frame")
        rotulo = estado.replace("_", " ")          # putText no dibuja acentos: los estados no los llevan
        cv2.rectangle(vis, (0, 0), (w, 30), col, -1)
        carga = "--" if mm["carga_lat"] is None else "%+.1f mm" % mm["carga_lat"]
        borde = "--" if mm["borde"] is None else "%.1f mm" % mm["borde"]
        txt = "%s  vel %.1f cm/s  carga %s  rocas %d  borde %s" % (
            rotulo, mm["vel"] or 0.0, carga, int(mm["n_rocas"] or 0), borde)
        cv2.putText(vis, txt, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 70])
        jpg = buf.tobytes() if ok else None
        with self.lock:
            self._cache_anot = ((n, estado), jpg)
        return jpg

    def _anotar_carga(self, vis, g, m, mm_px, calib, det):
        """Dibuja lineas de referencia, bordes, zona de borde, rocas y centroide de la carga."""
        cv2, np, D = self.cv2, self.np, self.det_mod
        h, w = g.shape
        margen = calib.borde_margen_mm
        geo = geometria_de(calib)
        medio = geo.medio_mm
        try:
            lineas = _con_geo(D.medir_lineas, g, geo=geo)
        except Exception:
            lineas = None
        if lineas:
            (a1, b1), (a2, b2) = lineas["x1"], lineas["x2"]
            centro = lambda y: ((a1 + a2) * y + b1 + b2) / 2.0
        else:
            c0 = m.centro_px
            centro = lambda y: c0
        px = lambda y, x_mm: int(round(centro(y) + x_mm / mm_px))
        media_sep = geo.dist_lineas_mm / 2.0
        # zona de borde (franja semitransparente) y bordes de la correa
        capa = vis.copy()
        for sg in (-1, 1):
            pts = np.array([[px(0, sg * medio), 0], [px(0, sg * (medio - margen)), 0],
                            [px(h - 1, sg * (medio - margen)), h - 1], [px(h - 1, sg * medio), h - 1]], np.int32)
            cv2.fillPoly(capa, [pts], (0, 140, 255))
        cv2.addWeighted(capa, 0.25, vis, 0.75, 0, vis)
        for sg in (-1, 1):
            cv2.line(vis, (px(0, sg * medio), 0), (px(h - 1, sg * medio), h - 1), (0, 0, 255), 2)
            cv2.line(vis, (px(0, sg * media_sep), 0), (px(h - 1, sg * media_sep), h - 1), (0, 200, 255), 1)
        cv2.line(vis, (px(0, 0), 0), (px(h - 1, 0), h - 1), (200, 200, 200), 1)
        # contornos de las rocas (repitiendo la segmentacion) y centros
        if lineas:
            try:
                umbral = det.umbral_gris(g, lineas)
                kern = getattr(calib, "kernel_apertura_mm", getattr(D, "KERNEL_APERTURA_MM", 8.0))
                mask, _ = _con_geo(D.segmentar_rocas, g, lineas, umbral, mm_px, kern, geo=geo)
                cont, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                # solo los contornos que contienen el centro de una roca del detector (la mascara
                # cruda puede traer cruces de lineas y barras que el detector descarta)
                centros = [(float(px(r.y_px, r.x_mm)), float(r.y_px)) for r in (m.rocas or [])]
                cont = [k for k in cont if any(cv2.pointPolygonTest(k, c, False) >= 0 for c in centros)]
                cv2.drawContours(vis, cont, -1, (255, 0, 255), 2)
            except Exception:
                pass
        for r in (m.rocas or []):
            y = int(round(r.y_px))
            x = px(r.y_px, r.x_mm)
            rad = max(3, int(round(((r.area_mm2 / 3.1416) ** 0.5) / mm_px)))
            c = (60, 20, 200) if r.fuera else ((0, 110, 245) if r.margen_mm < margen else (255, 0, 255))
            cv2.circle(vis, (x, y), rad, c, 1)
            cv2.drawMarker(vis, (x, y), c, cv2.MARKER_CROSS, 8, 2)
        # centroide de la carga (ventana de 5 s)
        if m.carga_lat_mm is not None:
            x = px(h / 2.0, m.carga_lat_mm)
            cv2.line(vis, (x, 34), (x, h - 1), (255, 200, 0), 1)
            cv2.drawMarker(vis, (x, int(h / 2)), (255, 200, 0), cv2.MARKER_DIAMOND, 14, 2)
