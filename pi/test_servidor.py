"""Pruebas del servidor RockU. Ejecutar:  python3 test_servidor.py   (o con pytest)

Usa el cliente de prueba de Flask con el simulador acelerado y una fuente real contra un
telefono falso que sirve frames generados por simulador.py (correa con rocas).
"""
import inspect
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

import servidor
import fuentes
from fuentes import FuenteReal, FuenteSim, textos_evento
from registro import Registro

ESTADOS = {"CALIBRANDO", "NORMAL", "DETENIDA", "CARGA_DESCENTRADA", "ROCA_EN_BORDE", "ROCA_FUERA", "SIN_SENAL"}
CAMPOS_MEDIDA = {"vel", "carga_lat", "n_rocas", "borde"}
CAMPOS_TICK = {"t", "estado", "desde", "cand", "medida", "senal", "fps", "latencia_ms", "cpu", "temp_c",
               "calibrando", "silenciada", "luz_baja", "luz_rel"}
ESTADOS_CARGA = {"ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA"}
LIMITES = {"vel_min": 1.5, "carga_max": 10, "borde_margen": 6}
GEOMETRIA = {"ancho_correa": 80, "dist_lineas": 62, "ancho_linea": 6, "ancho_lateral": 5.5}
T0 = 1792716000000          # instante de referencia para las pruebas del registro


def esperar(cond, limite=10.0, paso=0.05):
    t0 = time.time()
    while time.time() - t0 < limite:
        if cond():
            return True
        time.sleep(paso)
    return False


def leer_sse(resp, n):
    """Lee los primeros n bloques SSE (no comentarios) de una respuesta sin buffer."""
    it = iter(resp.response)
    out, buf = [], b""
    while len(out) < n:
        buf += next(it)
        while b"\n\n" in buf:
            bloque, buf = buf.split(b"\n\n", 1)
            if bloque.startswith(b":"):
                continue
            lineas = bloque.decode().split("\n")
            nombre = lineas[0].split(": ", 1)[1]
            datos = json.loads(lineas[1].split(": ", 1)[1])
            out.append((nombre, datos))
    return out


class TestSim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.tmp, "panel", "css"))
        for n, txt in (("index.html", "<h1>panel</h1>"), ("mini.html", "<h1>mini</h1>"), ("css/x.css", "a{}")):
            with open(os.path.join(cls.tmp, "panel", n), "w") as f:
                f.write(txt)
        cls.reg = Registro(os.path.join(cls.tmp, "t.db"))
        cls.fuente = FuenteSim(cls.reg, os.path.join(cls.tmp, "fotos"), auto=False, escala=5.0, semilla=1)
        cls.fuente.iniciar()
        cls.app = servidor.crear_app(cls.fuente, cls.reg, os.path.join(cls.tmp, "panel"))
        cls.c = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.fuente.detener()
        cls.reg.cerrar()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def estado(self):
        return self.c.get("/api/status").get_json()["estado"]

    def cmd(self, **d):
        r = self.c.post("/api/cmd", json=d)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertTrue(r.get_json()["ok"])

    def ultimo_id(self, tipo):
        evs = self.c.get("/api/events?tipo=%s&limite=1" % tipo).get_json()
        return evs[0]["id"] if evs else 0

    def escenario_da_evento(self, nombre, tipo, limite=12):
        """Lanza un escenario y espera un evento nuevo de `tipo`. Devuelve el evento."""
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12), "no estaba en NORMAL")
        antes = self.ultimo_id(tipo)
        self.cmd(accion="escenario", nombre=nombre)
        self.assertTrue(esperar(lambda: self.ultimo_id(tipo) > antes, limite), "sin evento %s" % tipo)
        ev = self.c.get("/api/events?tipo=%s&limite=1" % tipo).get_json()[0]
        self.assertEqual(set(ev["snap"]), CAMPOS_MEDIDA)
        self.assertIsNone(ev["foto"])                           # en sim no hay fotos
        return ev

    def test_01_snapshot(self):
        s = self.c.get("/api/snapshot").get_json()
        self.assertEqual(set(s), CAMPOS_TICK | {"fuente", "limites", "geometria", "muestras", "segmentos", "eventos"})
        self.assertEqual(s["geometria"], GEOMETRIA)
        self.assertIs(s["luz_baja"], False)
        self.assertAlmostEqual(s["luz_rel"], 0.98, delta=0.05)
        self.assertNotIn("esp_ultimo_ms", s)
        self.assertEqual(s["fuente"], "sim")
        self.assertEqual(s["estado"], "NORMAL")
        self.assertGreaterEqual(len(s["muestras"]), 300)
        self.assertEqual(set(s["muestras"][-1]), CAMPOS_MEDIDA | {"t", "estado"})
        self.assertIsInstance(s["muestras"][-1]["n_rocas"], int)
        self.assertEqual(len(s["eventos"]), 8)
        self.assertEqual(set(s["medida"]), CAMPOS_MEDIDA)
        self.assertEqual(s["limites"], LIMITES)
        self.assertIsNone(s["segmentos"][-1]["t1"])
        for ev in s["eventos"]:
            self.assertEqual(set(ev), {"id", "t", "tipo", "dur_s", "detalle", "valor", "foto", "snap"})
            self.assertIn(ev["tipo"], ESTADOS)
            self.assertEqual(set(ev["snap"]), CAMPOS_MEDIDA)
        tipos = {e["tipo"] for e in s["eventos"]}
        self.assertTrue({"ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA", "DETENIDA", "SIN_SENAL"} <= tipos)
        ts = [e["t"] for e in s["eventos"]]
        self.assertEqual(ts, sorted(ts, reverse=True))
        # textos de la tabla de docs/api.md
        textos = {e["tipo"]: (e["detalle"], e["valor"]) for e in s["eventos"]}
        self.assertEqual(textos["ROCA_FUERA"], ("Roca fuera de la correa, 8.2 mm más allá del borde", "-8.2 mm"))
        self.assertEqual(textos["DETENIDA"], ("Velocidad bajo 1.5 cm/s", "0.2 cm/s"))
        self.assertEqual(textos["SIN_SENAL"], ("Sin frames del teléfono", "Sin datos"))
        self.assertTrue(textos["CARGA_DESCENTRADA"][0].endswith("mm (límite 10 mm)"))
        self.assertTrue(textos["ROCA_EN_BORDE"][0].endswith("mm del borde (margen 6 mm)"))
        for e in s["eventos"]:                                   # sin numeros de la correa de 150 mm
            self.assertNotRegex(e["detalle"], r"\b(150|122|75|61)\b")

    def test_02_stream(self):
        r = self.c.get("/api/stream", buffered=False)
        self.assertTrue(r.mimetype.startswith("text/event-stream"))
        bloques = leer_sse(r, 3)
        r.close()
        self.assertEqual(bloques[0][0], "snapshot")
        self.assertEqual(bloques[0][1]["geometria"], GEOMETRIA)       # el tick no la lleva
        ticks = [b[1] for b in bloques[1:] if b[0] == "tick"]
        self.assertTrue(ticks)
        self.assertEqual(set(ticks[0]), CAMPOS_TICK)
        self.assertEqual(set(ticks[0]["medida"]), CAMPOS_MEDIDA)
        self.assertIsInstance(ticks[0]["luz_baja"], bool)
        self.assertIsInstance(ticks[0]["luz_rel"], float)
        self.assertEqual(set(self.c.get("/api/status").get_json()), CAMPOS_TICK)
        self.assertNotIn("esp_ultimo_ms", ticks[0])
        self.assertEqual(len(self.fuente._subs), 0)         # al cerrar se desuscribe

    def test_03_detener_lleva_a_detenida(self):
        self.cmd(accion="escenario", nombre="detener")
        self.assertTrue(esperar(lambda: self.estado() == "DETENIDA", 12), "no llego a DETENIDA")
        ev = self.c.get("/api/events?tipo=DETENIDA&limite=1").get_json()[0]
        self.assertIsNone(ev["dur_s"])                          # sigue en curso
        self.cmd(accion="escenario", nombre="normal")
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12), "no volvio a NORMAL")
        ev = self.c.get("/api/events?tipo=DETENIDA&limite=1").get_json()[0]
        self.assertIsNotNone(ev["dur_s"])

    def test_04_roca_fuera(self):
        ev = self.escenario_da_evento("fuera", "ROCA_FUERA")
        self.assertTrue(ev["detalle"].startswith("Roca fuera de la correa, "))
        self.assertTrue(ev["valor"].startswith("-") and ev["valor"].endswith(" mm"))
        self.assertLess(ev["snap"]["borde"], 0)
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12), "no volvio a NORMAL")

    def test_05_roca_en_borde(self):
        ev = self.escenario_da_evento("borde", "ROCA_EN_BORDE")
        self.assertTrue(ev["detalle"].startswith("Roca a ") and ev["detalle"].endswith("(margen 6 mm)"))
        self.assertLess(ev["snap"]["borde"], 6)
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12), "no volvio a NORMAL")

    def test_06_carga_descentrada(self):
        ev = self.escenario_da_evento("descentrada", "CARGA_DESCENTRADA", 15)
        self.assertTrue(ev["detalle"].startswith("Carga descentrada ") and "(límite 10 mm)" in ev["detalle"])
        self.assertGreater(abs(ev["snap"]["carga_lat"]), 10)
        self.assertEqual(ev["valor"][0] in "+-", True)
        self.cmd(accion="escenario", nombre="normal")
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 15), "no volvio a NORMAL")

    def test_07_sin_senal(self):
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12))
        self.cmd(accion="escenario", nombre="senal")
        self.assertTrue(esperar(lambda: self.estado() == "SIN_SENAL", 12), "no llego a SIN_SENAL")
        self.assertFalse(self.c.get("/api/status").get_json()["senal"])
        self.cmd(accion="escenario", nombre="normal")
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12))

    def test_08_event_eliminado(self):
        r = self.c.post("/event", json={"distancia_mm": 74, "n": 12})
        self.assertIn(r.status_code, (404, 405))

    def test_09_cmd_invalidos_y_silenciar(self):
        self.assertEqual(self.c.post("/api/cmd", json={"accion": "nada"}).status_code, 400)
        for viejo in ("xx", "izquierda", "derecha", "angulo", "objeto"):
            r = self.c.post("/api/cmd", json={"accion": "escenario", "nombre": viejo})
            self.assertEqual(r.status_code, 400, viejo)
        self.cmd(accion="silenciar", valor=True)
        self.assertTrue(self.c.get("/api/status").get_json()["silenciada"])
        self.cmd(accion="objetivo", vel=8, carga_lat=0)
        self.cmd(accion="auto", valor=False)

    def test_10_calibrar(self):
        self.cmd(accion="calibrar")
        self.assertTrue(esperar(lambda: self.estado() == "CALIBRANDO", 5))
        self.assertIsNotNone(self.c.get("/api/status").get_json()["calibrando"])
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 20))

    def test_11_csv_con_bom(self):
        time.sleep(1.2)                                         # al menos una muestra viva
        r = self.c.get("/export/eventos.csv")
        datos = r.get_data()
        self.assertTrue(datos.startswith(b"\xef\xbb\xbf"))
        self.assertIn("text/csv", r.mimetype)
        for ruta in ("/export/eventos.csv", "/export/muestras.csv"):
            ct = self.c.get(ruta).headers["Content-Type"]
            self.assertEqual(ct, "text/csv; charset=utf-8", ct)            # exactamente un charset
            self.assertEqual(ct.count("charset"), 1, ct)
        lineas = datos.decode("utf-8-sig").strip().split("\r\n")
        self.assertEqual(lineas[0], "id;fecha_hora;t_ms;tipo;duracion_s;medida;detalle;foto")
        self.assertGreaterEqual(len(lineas), 9)
        for ln in lineas[1:]:
            self.assertIn(ln.split(";")[3], ESTADOS)
        r = self.c.get("/export/eventos.csv?sep=,")
        self.assertTrue(r.get_data().decode("utf-8-sig").startswith("id,fecha_hora"))
        r = self.c.get("/export/muestras.csv")
        lineas = r.get_data().decode("utf-8-sig").strip().split("\r\n")
        self.assertEqual(lineas[0], "fecha_hora;t_ms;vel_cm_s;carga_lat_mm;n_rocas;borde_mm;estado")
        self.assertGreater(len(lineas), 1)
        self.assertEqual(len(lineas[-1].split(";")), 7)
        r = self.c.get("/export/muestras.csv?sep=tab")
        self.assertTrue(r.get_data().startswith(b"\xef\xbb\xbffecha_hora\tt_ms\tvel_cm_s\tcarga_lat_mm"))
        ahora = int(time.time() * 1000)
        vacio = self.c.get("/export/eventos.csv?desde=%d" % (ahora + 10 ** 9)).get_data().decode("utf-8-sig").strip().split("\r\n")
        self.assertEqual(len(vacio), 1)

    def test_13_luz(self):
        self.assertTrue(esperar(lambda: self.estado() == "NORMAL", 12))
        self.cmd(accion="escenario", nombre="luz")
        self.assertTrue(esperar(lambda: self.c.get("/api/status").get_json()["luz_baja"], 5), "no bajo la luz")
        s = self.c.get("/api/status").get_json()
        self.assertLessEqual(s["luz_rel"], 0.6)
        self.assertNotIn(s["estado"], ESTADOS_CARGA)
        self.cmd(accion="escenario", nombre="normal")              # normal tambien devuelve la luz
        self.assertTrue(esperar(lambda: not self.c.get("/api/status").get_json()["luz_baja"], 5))

    def test_12_estaticos_y_cors(self):
        self.assertIn(b"panel", self.c.get("/").get_data())
        self.assertIn(b"mini", self.c.get("/mini").get_data())
        self.assertEqual(self.c.get("/css/x.css").status_code, 200)
        self.assertEqual(self.c.get("/api/frame.jpg").status_code, 404)
        self.assertEqual(self.c.get("/foto/999.jpg").status_code, 404)
        self.assertEqual(self.c.get("/api/snapshot").headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(self.c.open("/api/cmd", method="OPTIONS").status_code, 200)


class TestSimRuido(unittest.TestCase):
    def test_borde_null_sin_rocas_y_n_variable(self):
        f = FuenteSim(None, None, auto=False, semilla=3, sembrar=False)
        vistos_n, vistos_borde_null = set(), False
        for _ in range(3000):
            f._paso()
            m = f.medida
            vistos_n.add(m["n_rocas"])
            if m["n_rocas"] == 0:
                self.assertIsNone(m["borde"])
                vistos_borde_null = True
            else:
                self.assertIsNotNone(m["borde"])
            self.assertEqual(f.estado, "NORMAL")             # el ruido solo no dispara incidentes
        self.assertGreaterEqual(len(vistos_n), 3)
        self.assertTrue(vistos_borde_null, "nunca hubo 0 rocas")

    def test_ciclo_automatico(self):
        f = FuenteSim(None, None, auto=True, semilla=5, sembrar=False)
        for _ in range(20000):                                # 2000 s simulados
            f._paso()
        tipos = {e["tipo"] for e in f.eventos}
        self.assertTrue({"ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA", "DETENIDA", "SIN_SENAL"} <= tipos, tipos)

    # ----- escenarios unificados con sim.js (parametros en docs/api.md) -----
    def correr(self, f, ticks, cond=None):
        """Avanza la fuente; devuelve el tick en que se cumple `cond` (o None)."""
        for i in range(ticks):
            f._paso()
            if cond and cond(f):
                return i + 1
        return None

    def test_escenario_borde(self):
        for semilla in range(6):
            f = FuenteSim(None, None, auto=False, semilla=semilla, sembrar=False)
            self.correr(f, 30)
            f.escenario("borde")
            n = self.correr(f, 40, lambda f: f.estado == "ROCA_EN_BORDE")
            self.assertIsNotNone(n, "semilla %d: no llego a ROCA_EN_BORDE" % semilla)
            ev = f.eventos[0]
            self.assertEqual(ev["tipo"], "ROCA_EN_BORDE")
            self.assertTrue(0.4 <= ev["snap"]["borde"] <= 4.6, ev["snap"])      # roca a 1 a 4 mm del borde
            # cruza la vista de 180 mm a 8 cm/s y vuelve a NORMAL
            self.assertIsNotNone(self.correr(f, 60, lambda f: f.estado == "NORMAL"), "semilla %d" % semilla)

    def test_escenario_fuera(self):
        for semilla in range(6):
            f = FuenteSim(None, None, auto=False, semilla=semilla, sembrar=False)
            self.correr(f, 30)
            f.escenario("fuera")
            n = self.correr(f, 40, lambda f: f.estado == "ROCA_FUERA")
            self.assertIsNotNone(n, "semilla %d: no llego a ROCA_FUERA" % semilla)
            ev = f.eventos[0]
            self.assertEqual(ev["tipo"], "ROCA_FUERA")
            roca = [r for r in f.rocas if r["quieta"] or r["caida"]][0]
            self.assertLess(ev["snap"]["borde"], -roca["w"] / 2 + 0.5, ev["snap"])   # al menos media roca afuera
            self.assertTrue(-14.5 <= ev["snap"]["borde"] <= -6.0, ev["snap"])      # centro 1 a 4 mm mas alla del borde
            # la roca queda quieta en el fondo 6 a 9 s y luego se retira
            dur = self.correr(f, 120, lambda f: f.estado != "ROCA_FUERA")
            self.assertIsNotNone(dur)
            self.assertTrue(55 <= dur <= 100, dur)           # 6 a 9 s quieta mas 0.8 s para confirmar NORMAL
            self.assertFalse(any(r["quieta"] for r in f.rocas))

    def test_escenario_descentrada(self):
        for semilla in range(4):
            f = FuenteSim(None, None, auto=False, semilla=semilla, sembrar=False)
            self.correr(f, 30)
            f.escenario("descentrada")
            self.assertTrue(13 <= abs(f.tg["carga_lat"]) <= 18)
            n = self.correr(f, 170, lambda f: f.estado == "CARGA_DESCENTRADA")
            self.assertIsNotNone(n, "semilla %d: no llego a CARGA_DESCENTRADA" % semilla)
            self.assertGreater(abs(f.eventos[0]["snap"]["carga_lat"]), 10)
            self.assertIsNotNone(self.correr(f, 300, lambda f: f.estado == "NORMAL"), "semilla %d" % semilla)

    def test_escenario_luz(self):
        f = FuenteSim(None, None, auto=False, semilla=7, sembrar=False)
        self.correr(f, 30)
        f.escenario("luz")
        self.assertIsNotNone(self.correr(f, 30, lambda f: f.status()["luz_baja"]), "no bajo la luz")
        self.assertLessEqual(f.status()["luz_rel"], 0.6)
        # con poca luz, una roca fuera y la carga descentrada no dan alarma
        f.escenario("fuera")
        f.escenario("descentrada")
        hubo_fuera, ticks_baja = False, 0
        while f.luz_hasta:
            f._paso()
            if f.luz_baja:
                ticks_baja += 1
                self.assertNotIn(f.estado, ESTADOS_CARGA)
                self.assertNotIn(f.cand["estado"], ESTADOS_CARGA)
                hubo_fuera |= any(fuentes.en_vista(r) and fuentes.roca_fuera(r) for r in f.rocas)
        self.assertGreaterEqual(ticks_baja, 60)                    # dura de 8 a 12 s
        self.assertTrue(hubo_fuera, "la roca no alcanzo a caer con poca luz")
        self.assertEqual(f.eventos, [])                            # no se creo ningun estado ni evento
        # vuelve la luz: el aviso se apaga y las alarmas de carga funcionan otra vez
        self.assertIsNotNone(self.correr(f, 30, lambda f: not f.status()["luz_baja"]))
        self.assertIsNotNone(self.correr(f, 200, lambda f: f.estado in ESTADOS_CARGA))

    def test_geometria_del_simulador(self):
        """El simulador mide con la media correa de la geometria (40 mm), no con 75."""
        self.assertEqual(fuentes.MEDIO, 40.0)
        f = FuenteSim(None, None, auto=False, semilla=4, sembrar=False)
        self.assertEqual(f.snapshot()["geometria"], GEOMETRIA)
        self.assertNotIn("geometria", f.status())
        self.assertEqual(f.snapshot()["limites"], LIMITES)
        for _ in range(4000):
            f._paso()
            for r in f.rocas:
                self.assertTrue(12.0 <= r["w"] <= 25.0, r["w"])            # rocas de 12 a 25 mm
                self.assertLessEqual(abs(r["x"]), fuentes.MEDIO - fuentes.MARGEN_NACER + 1e-6)

    def test_manivela_no_baja_de_vel_min(self):
        """Velocidad nominal de 8 cm/s con variacion de manivela, siempre sobre vel_min con holgura
        (DETENIDA exige 20 ticks seguidos bajo el limite) y sin falsas detenciones."""
        f = FuenteSim(None, None, auto=False, semilla=6, sembrar=False)
        vs = []
        for _ in range(6000):                                   # 10 minutos simulados
            f._paso()
            vs.append(f.a["vel"])
            self.assertEqual(f.estado, "NORMAL")
        self.assertGreater(min(vs), 1.5 + 2.0)
        self.assertGreater(max(vs) - min(vs), 2.0)                # varia de verdad
        self.assertAlmostEqual(sum(vs) / len(vs), fuentes.LIM["vel_nom"], delta=0.8)
        self.assertEqual(fuentes.LIM["vel_nom"], 8.0)

    def test_luz_sin_senal_es_null(self):
        f = FuenteSim(None, None, auto=False, semilla=2, sembrar=False)
        f.escenario("senal")
        self.correr(f, 3)
        s = f.status()
        self.assertIsNone(s["luz_rel"])
        self.assertIs(s["luz_baja"], False)


class TestTextos(unittest.TestCase):
    CASOS = [
        ("ROCA_FUERA", {"borde": None}), ("ROCA_FUERA", {"borde": -11.5}), ("ROCA_FUERA", {"borde": -0.04}),
        ("ROCA_FUERA", {"borde": 3.0}), ("ROCA_EN_BORDE", {"borde": None}), ("ROCA_EN_BORDE", {"borde": 4.2}),
        ("ROCA_EN_BORDE", {"borde": -0.04}), ("CARGA_DESCENTRADA", {"carga_lat": 24.3}),
        ("CARGA_DESCENTRADA", {"carga_lat": -27.26}), ("DETENIDA", {"vel": 0.2}), ("SIN_SENAL", {}),
    ]

    def test_textos_null_y_signos(self):
        t = lambda tipo, **snap: textos_evento(tipo, snap, LIMITES)
        self.assertEqual(t("ROCA_FUERA", borde=None), ("Roca fuera de la correa", "Sin medida"))
        self.assertEqual(t("ROCA_EN_BORDE", borde=None), ("Roca en la zona de borde (margen 6 mm)", "Sin medida"))
        self.assertEqual(t("DETENIDA", vel=0.2), ("Velocidad bajo 1.5 cm/s", "0.2 cm/s"))
        self.assertEqual(t("CARGA_DESCENTRADA", carga_lat=12.34), ("Carga descentrada +12.3 mm (límite 10 mm)", "+12.3 mm"))
        self.assertEqual(t("ROCA_FUERA", borde=-12.0), ("Roca fuera de la correa, 12.0 mm más allá del borde", "-12.0 mm"))
        self.assertEqual(t("ROCA_FUERA", borde=3.0)[1], "-3.0 mm")                 # siempre negativo
        self.assertEqual(t("ROCA_FUERA", borde=-0.04)[1], "0.0 mm")                # nunca "-0.0"
        self.assertEqual(t("ROCA_EN_BORDE", borde=-0.04)[1], "0.0 mm")
        self.assertEqual(t("ROCA_EN_BORDE", borde=4.2), ("Roca a 4.2 mm del borde (margen 6 mm)", "4.2 mm"))
        self.assertEqual(t("ROCA_EN_BORDE", borde=2.1)[0], "Roca a 2.1 mm del borde (margen 6 mm)")
        for tipo, snap in self.CASOS:
            self.assertNotIn("-0.0", "".join(textos_evento(tipo, snap, LIMITES)), (tipo, snap))

    def test_textos_iguales_a_sim_js(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node no esta instalado")
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard", "js", "sim.js")
        js = ("var window = {}; global.window = window; require(%s); var R = window.RockU, out = [];"
              "%s.forEach(function (c) { var x = R.eventText(c[0], c[1]); out.push([x.detalle, x.valor]); });"
              "process.stdout.write(JSON.stringify(out));") % (json.dumps(ruta), json.dumps(self.CASOS))
        r = subprocess.run([node, "-e", js], capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        en_js = json.loads(r.stdout.decode("utf-8"))
        en_py = [list(textos_evento(tipo, snap, LIMITES)) for tipo, snap in self.CASOS]
        self.assertEqual(en_js, en_py)


def _correr_node(js):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node no esta instalado")
    r = subprocess.run([node, "-e", js], capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return json.loads(r.stdout.decode("utf-8"))


class TestSimJsIgualAPython(unittest.TestCase):
    """sim.js y FuenteSim deben usar los mismos parametros (docs/api.md)."""

    RUTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard", "js", "sim.js")

    def test_limites_y_geometria(self):
        js = ("var window = {}; global.window = window; require(%s); var L = window.RockU.LIM;"
              "process.stdout.write(JSON.stringify([L.velNom, L.velMin, L.cargaMax, L.bordeMargen, L.medio, L.lineaC,"
              "L.lineaW, L.lateral]));") % json.dumps(self.RUTA)
        v = _correr_node(js)
        self.assertEqual(v, [fuentes.LIM["vel_nom"], fuentes.LIM["vel_min"], fuentes.LIM["carga_max"],
                             fuentes.LIM["borde_margen"], fuentes.MEDIO, GEOMETRIA["dist_lineas"] / 2,
                             GEOMETRIA["ancho_linea"], GEOMETRIA["ancho_lateral"]])

    def test_manivela(self):
        ts = [0, 0.1, 1.3, 2.7, 6.5, 10.0, 123.4]
        js = ("var window = {}; global.window = window; require(%s);"
              "process.stdout.write(JSON.stringify(%s.map(function (t) { return window.RockU.manivela(t); })));"
              ) % (json.dumps(self.RUTA), json.dumps(ts))
        en_js = _correr_node(js)
        for a, b in zip(en_js, [fuentes.factor_manivela(t) for t in ts]):
            self.assertAlmostEqual(a, b, places=9)


class TestGeometriaReal(unittest.TestCase):
    def test_campos_manuales(self):
        for k in ("geometria", "umbral_vel_mm_s", "persistencia_detenida_s"):
            self.assertIn(k, fuentes.CAMPOS_MANUALES)
        self.assertNotIn("ancho_correa_mm", fuentes.CAMPOS_MANUALES)    # ahora es propiedad de la geometria

    def test_geometria_sigue_a_la_calibracion(self):
        try:
            import deteccion
            c = deteccion.Calibracion()
            c.geometria = deteccion.GeometriaCorrea(ancho_correa_mm=100.0)
        except Exception as e:                                  # contrato v2 aun no implementado por el detector
            self.skipTest("deteccion.py sin geometria en Calibracion: %s" % e)
        f = FuenteReal("http://127.0.0.1:9", ruta_calibracion=None)
        f.calib = c
        f._actualizar_limites()
        g = f.snapshot()["geometria"]
        self.assertEqual(g["ancho_correa"], 100)
        self.assertEqual(g["dist_lineas"], 82)
        self.assertEqual(g["ancho_linea"], 6)
        self.assertEqual(g["ancho_lateral"], 5.5)
        self.assertEqual(set(f.snapshot()["limites"]), {"vel_min", "carga_max", "borde_margen"})


class TestRegistro(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_persistencia(self):
        ruta = os.path.join(self.tmp, "r.db")
        r = Registro(ruta)
        self.assertTrue(r.vacia())
        eid = r.guardar_evento({"t": 1000, "tipo": "DETENIDA", "detalle": "x", "valor": "0.0 cm/s", "snap": {"vel": 0}})
        r.cerrar_evento(eid, 5.5)
        for i in range(12):
            r.guardar_muestra({"t": T0 + i * 1000, "vel": 10.0, "carga_lat": 0.1 if i else None,
                               "n_rocas": i % 3, "borde": None if i % 3 == 0 else 30.0, "estado": "NORMAL"})
        r.cerrar()
        r = Registro(ruta)
        self.assertIsNone(r.migrada)
        self.assertFalse(r.vacia())
        self.assertEqual(r.cargar_eventos()[0]["dur_s"], 5.5)
        ms = r.cargar_muestras()
        self.assertEqual(len(ms), 12)
        self.assertEqual(set(ms[0]), {"t", "vel", "carga_lat", "n_rocas", "borde", "estado"})
        self.assertIsNone(ms[0]["borde"])
        lineas = b"".join(r.exportar_muestras()).decode("utf-8-sig").strip().split("\r\n")
        self.assertEqual(lineas[0], "fecha_hora;t_ms;vel_cm_s;carga_lat_mm;n_rocas;borde_mm;estado")
        self.assertTrue(lineas[1].endswith(";%d;10.0;;0;;NORMAL" % T0), lineas[1])
        r.cerrar()

    def test_migracion_base_vieja(self):
        ruta = os.path.join(self.tmp, "vieja.db")
        db = sqlite3.connect(ruta)
        db.executescript("""
            CREATE TABLE muestras (t INTEGER NOT NULL, vel REAL, lat REAL, ang REAL, dist REAL, estado TEXT);
            CREATE INDEX ix_muestras_t ON muestras(t);
            CREATE TABLE eventos (id INTEGER PRIMARY KEY AUTOINCREMENT, t INTEGER NOT NULL, tipo TEXT NOT NULL,
                dur_s REAL, detalle TEXT, valor TEXT, foto TEXT, snap TEXT);
            INSERT INTO muestras VALUES (1000, 10.0, 0.5, 0.1, 120.0, 'NORMAL');
            INSERT INTO muestras VALUES (2000, 10.1, 9.5, 0.2, 120.0, 'DESALINEADA');
            INSERT INTO eventos (t, tipo, dur_s, detalle, valor, foto, snap)
                VALUES (1500, 'DESALINEADA', 3.0, 'Desvío +9.5 mm', '+9.5 mm', NULL, '{"lat": 9.5}');
        """)
        db.commit()
        db.close()
        r = Registro(ruta)
        self.assertEqual(r.migrada, "muestras_v1")
        self.assertEqual(len(r.cargar_eventos()), 1)               # los eventos se conservan
        self.assertEqual(r.cargar_muestras(), [])                  # la tabla nueva parte vacia
        r.guardar_muestra({"t": 3000, "vel": 10.0, "carga_lat": 1.0, "n_rocas": 2, "borde": 25.0, "estado": "NORMAL"})
        r.flush()
        self.assertEqual(len(r.cargar_muestras()), 1)
        r.cerrar()
        db = sqlite3.connect(ruta)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM muestras_v1").fetchone()[0], 2)
        db.close()
        r = Registro(ruta)                                         # reabrir no vuelve a migrar
        self.assertIsNone(r.migrada)
        self.assertEqual(len(r.cargar_muestras()), 1)
        r.cerrar()


# ---------------------------------------------------------------------------
# Telefono falso
# ---------------------------------------------------------------------------
class TelefonoFalso:
    """Sirve /capture con frames de simulador.py. `vel` (mm/s) y `rocas` se cambian en caliente.

    Se adapta a la firma de simulador.Escena.render: solo pasa los argumentos que existan.
    `rocas` es una lista de (x_mm, diametro_mm) de rocas quietas en la imagen.
    """

    def __init__(self):
        import simulador
        self.sim = simulador
        self.esc = simulador.Escena(seed=1)                               # correa de 80 mm, 0.13 mm/px, 1080 x 1440
        self.params = inspect.signature(self.esc.render).parameters
        self.vel = 80.0                                                    # 8 cm/s, velocidad con la manivela
        self.rocas = []
        self.luz = 1.0                                                     # sobre 1.1 satura la correa
        self.s, self.t, self.n = 0.0, time.time(), 0
        self.lock = threading.Lock()
        self.vivo = True
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/capture") and outer.vivo:
                    jpg = outer.frame()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(jpg)))
                    self.end_headers()
                    self.wfile.write(jpg)
                else:
                    self.send_response(404)
                    self.end_headers()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def admite_rocas(self):
        return "rocas" in self.params

    def frame(self):
        with self.lock:
            ahora = time.time()
            self.s += self.vel * (ahora - self.t)
            self.t = ahora
            self.n += 1
            kw = {}
            if "vel_mm_s" in self.params:
                kw["vel_mm_s"] = self.vel
            if "rng" in self.params:
                kw["rng"] = np.random.default_rng(self.n)
            if "rocas" in self.params:
                kw["rocas"] = self.rocas_sim()
            if "luz" in self.params:
                kw["luz"] = self.luz
            return self.esc.render(self.s, **kw)

    def rocas_sim(self):
        """(x_mm, diametro_mm) a RocaSim fijas en la imagen (rocas caidas o quietas)."""
        return [self.sim.RocaSim(x_mm=x, y_mm=0.0, d_mm=d, fija=True, forma=i) for i, (x, d) in enumerate(self.rocas)]

    def cerrar(self):
        self.srv.shutdown()


class TestReal(unittest.TestCase):
    def luz_real(self, f, tel, c, est):
        """Con el detector que ya entrega luz_baja: poca luz enciende el aviso y no hay alarma de carga."""
        st = lambda: c.get("/api/status").get_json()
        if not hasattr(f.calib, "luz_min_rel") or "luz" not in tel.params:
            print("\n  AVISO: deteccion.py aun no entrega luz_baja; se omite la prueba de luz en fuente real")
            return
        self.assertIsInstance(st()["luz_rel"], float)
        self.assertAlmostEqual(st()["luz_rel"], 1.0, delta=0.15)
        tel.luz = 0.4
        try:
            self.assertTrue(esperar(lambda: st()["luz_baja"], 10), "no marco luz_baja: %s" % st())
            self.assertLessEqual(st()["luz_rel"], 0.6)
            self.assertNotIn(est(), ESTADOS_CARGA)
        finally:
            tel.luz = 1.0
        self.assertTrue(esperar(lambda: not st()["luz_baja"], 10), "no se apago luz_baja")
        self.assertTrue(esperar(lambda: est() == "NORMAL", 10), "no volvio a NORMAL: %s" % est())

    def calibracion_saturada(self, f, tel, c, est, ruta):
        """Recalibrar con la correa saturada falla sin romper el servidor: se conserva la calibracion."""
        st = lambda: c.get("/api/status").get_json()
        with open(ruta, "rb") as fh:
            antes = fh.read()
        original = f.det_mod.calibrar
        if not hasattr(f.calib, "luz_min_rel"):
            # deteccion.py aun no rechaza la saturacion: se simula el error del contrato
            def calibrar_saturada(*a, **k):
                raise ValueError("La correa satura (brillo mayor a 240)")
            f.det_mod.calibrar = calibrar_saturada
            print("\n  AVISO: deteccion.calibrar aun no rechaza la saturacion; se simula el ValueError")
        tel.luz = 1.4
        try:
            self.assertEqual(c.post("/api/cmd", json={"accion": "calibrar"}).status_code, 200)
            self.assertTrue(esperar(lambda: st()["calibrando"] is not None, 5))
            self.assertTrue(esperar(lambda: st()["calibrando"] is None, 15), "la calibracion no termino")
        finally:
            tel.luz = 1.0
            f.det_mod.calibrar = original
        self.assertIsNotNone(f.error_calibracion, "la calibracion saturada no fallo")
        self.assertEqual(c.get("/api/snapshot").status_code, 200)
        with open(ruta, "rb") as fh:
            self.assertEqual(fh.read(), antes)                       # no se piso calibracion.json
        self.assertTrue(esperar(lambda: est() == "NORMAL", 10), "no volvio a NORMAL: %s" % est())

    def test_flujo_real(self):
        tmp = tempfile.mkdtemp()
        tel = TelefonoFalso()
        reg = Registro(os.path.join(tmp, "r.db"))
        f = FuenteReal(tel.url, os.path.join(tmp, "calibracion.json"), reg, os.path.join(tmp, "fotos"), calib_s=3.0)
        f.iniciar()
        app = servidor.crear_app(f, reg, tmp)
        c = app.test_client()
        est = lambda: c.get("/api/status").get_json()["estado"]
        try:
            # sin calibracion parte en CALIBRANDO
            self.assertTrue(esperar(lambda: c.get("/api/status").get_json()["fps"] > 3, 15), "no llegan frames")
            self.assertEqual(est(), "CALIBRANDO")
            s = c.get("/api/snapshot").get_json()
            self.assertEqual(s["fuente"], "real")
            self.assertEqual(set(s["medida"]), CAMPOS_MEDIDA)
            self.assertEqual(set(s["limites"]), {"vel_min", "carga_max", "borde_margen"})
            self.assertIs(s["luz_baja"], False)                     # sin calibracion no hay referencia de luz
            self.assertIsNone(s["luz_rel"])
            # calibrar con la correa vacia en marcha
            self.assertEqual(c.post("/api/cmd", json={"accion": "calibrar"}).status_code, 200)
            self.assertTrue(esperar(lambda: os.path.isfile(os.path.join(tmp, "calibracion.json")), 20),
                            "no se calibro: %s" % f.error_calibracion)
            self.assertTrue(esperar(lambda: est() == "NORMAL", 10), "no llego a NORMAL: %s" % est())
            s = c.get("/api/snapshot").get_json()
            self.assertAlmostEqual(s["medida"]["vel"], 8.0, delta=1.5)
            self.assertEqual(s["medida"]["n_rocas"], 0)
            self.assertIsNone(s["medida"]["borde"])
            self.assertGreater(s["limites"]["vel_min"], 0)
            self.assertEqual(set(s), CAMPOS_TICK | {"fuente", "limites", "geometria", "muestras", "segmentos", "eventos"})
            self.assertEqual(s["geometria"], GEOMETRIA)             # de la calibracion
            self.assertIs(s["luz_baja"], False)
            self.luz_real(f, tel, c, est)
            self.calibracion_saturada(f, tel, c, est, os.path.join(tmp, "calibracion.json"))
            # frame anotado
            r = c.get("/api/frame.jpg")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_data().startswith(b"\xff\xd8"))
            # el endpoint del ESP32 ya no existe
            self.assertIn(c.post("/event", json={"distancia_mm": 70}).status_code, (404, 405))
            # roca fuera de la correa: estado, evento y foto de evidencia
            if tel.admite_rocas:
                tel.rocas = [(58.0, 18.0)]                      # centro 18 mm mas alla del borde (40 mm)
                self.assertTrue(esperar(lambda: est() == "ROCA_FUERA", 10), "no detecto la roca fuera: %s" % est())
                ev = c.get("/api/events?tipo=ROCA_FUERA&limite=1").get_json()[0]
                self.assertTrue(ev["detalle"].startswith("Roca fuera de la correa"))
                self.assertTrue(esperar(lambda: c.get("/foto/%d.jpg" % ev["id"]).status_code == 200, 5), "sin foto")
                ev = c.get("/api/events?tipo=ROCA_FUERA&limite=1").get_json()[0]
                self.assertEqual(ev["foto"], "/foto/%d.jpg" % ev["id"])
                self.assertEqual(c.get("/api/frame.jpg").status_code, 200)
                tel.rocas = []
                self.assertTrue(esperar(lambda: est() == "NORMAL", 10), "no volvio a NORMAL: %s" % est())
            else:
                print("\n  AVISO: simulador.Escena.render no admite rocas; se omite la prueba de foto con roca")
            # correa detenida
            tel.vel = 0.0
            self.assertTrue(esperar(lambda: est() == "DETENIDA", 15), "no detecto la detencion: %s" % est())
            tel.vel = 80.0
            self.assertTrue(esperar(lambda: est() == "NORMAL", 15), "no volvio a NORMAL: %s" % est())
            # el telefono deja de responder: SIN_SENAL a los 2 s
            tel.vivo = False
            self.assertTrue(esperar(lambda: est() == "SIN_SENAL", 8), "no paso a SIN_SENAL")
            tel.vivo = True
            self.assertTrue(esperar(lambda: est() == "NORMAL", 15), "no se recupero: %s" % est())
            tipos = {e["tipo"] for e in c.get("/api/events?limite=50").get_json()}
            self.assertTrue({"DETENIDA", "SIN_SENAL"} <= tipos, tipos)
            # CSV de muestras con las columnas nuevas
            lineas = c.get("/export/muestras.csv").get_data().decode("utf-8-sig").strip().split("\r\n")
            self.assertEqual(lineas[0], "fecha_hora;t_ms;vel_cm_s;carga_lat_mm;n_rocas;borde_mm;estado")
        finally:
            f.detener()
            tel.cerrar()
            reg.cerrar()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
