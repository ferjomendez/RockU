/* RockU: simulador de la carga sobre la correa.
   Genera las mismas medidas que entregará el detector real (velocidad, centroide lateral
   de la carga, número de rocas y margen al borde) y aplica una máquina de estados con
   confirmación por persistencia. Contrato en docs/api.md; pi/fuentes.py (FuenteSim)
   implementa la misma lógica en el servidor.

   Coordenadas de la escena, en mm:
   x lateral desde el centro de la correa, positivo a la derecha de la imagen.
   y longitudinal, positivo en el sentido de avance (hacia abajo en la imagen).
   La correa mide 80 mm de ancho (LIM.medio = 40): bordes en x = -40 y x = +40. Las medidas
   de la geometría salen de LIM y, con el servidor, del campo `geometria` del snapshot. */
(function (g) {
  "use strict";

  var STATES = {
    CALIBRANDO:        { key: "CALIBRANDO",        label: "Calibrando",        tone: "idle", text: "Midiendo la referencia de la correa vacía y del movimiento." },
    NORMAL:            { key: "NORMAL",            label: "Normal",            tone: "ok",   text: "La correa avanza y la carga va centrada y lejos de los bordes." },
    DETENIDA:          { key: "DETENIDA",          label: "Detenida",          tone: "stop", text: "No hay desplazamiento entre frames." },
    CARGA_DESCENTRADA: { key: "CARGA_DESCENTRADA", label: "Carga descentrada", tone: "warn", text: "El centroide de la carga se alejó del centro de la correa." },
    ROCA_EN_BORDE:     { key: "ROCA_EN_BORDE",     label: "Roca en borde",     tone: "obj",  text: "Una roca entró en la zona de borde de la correa." },
    ROCA_FUERA:        { key: "ROCA_FUERA",        label: "Roca fuera",        tone: "out",  text: "Una roca quedó fuera de la correa." },
    SIN_SENAL:         { key: "SIN_SENAL",         label: "Sin señal",         tone: "off",  text: "No llegan imágenes del teléfono." }
  };
  var ORDER = ["CALIBRANDO", "NORMAL", "DETENIDA", "CARGA_DESCENTRADA", "ROCA_EN_BORDE", "ROCA_FUERA", "SIN_SENAL"];
  var ALERTS = ["ROCA_FUERA", "ROCA_EN_BORDE", "CARGA_DESCENTRADA", "DETENIDA", "SIN_SENAL"];

  var LIM = {
    velNom: 8,         // cm/s, velocidad nominal con la manivela
    velMin: 1.5,       // cm/s, bajo esto la correa está detenida
    cargaMax: 10,      // mm, desvío máximo del centroide de la carga
    bordeMargen: 6,    // mm, ancho de la zona de borde
    medio: 40,         // mm, media correa (80 mm de ancho)
    lineaC: 31,        // mm, centro de cada línea de referencia (a 9 mm del borde: 62 mm entre centros)
    lineaW: 6,         // mm, ancho de cada línea negra
    lateral: 5.5,      // mm, franja oscura del lateral de MDF por fuera de cada borde
    marcaW: 6,         // mm, ancho de cada marca transversal en el sentido de avance
    periodo: 325,      // mm, suma de los pasos entre marcas (divide el lazo de 1300 mm)
    ancho: 140,        // mm de ancho que entran en la imagen (correa, laterales y fondo blanco)
    vista: 180,        // mm de correa visibles a lo largo (campo de la cámara)
    ventana: 50,       // ticks de 0.1 s para promediar el centroide (5 s)
    luzNominal: 0.98,  // brillo relativo de la correa con buena luz
    luzMinRel: 0.6     // bajo esto el detector marca luz_baja
  };
  // persistencia de referencia en ticks de 0.1 s (docs/api.md)
  // manivela: la velocidad no es constante. El objetivo se multiplica por un factor lento y otro
  // rápido (amplitud relativa, periodo en s, fase). Con 8 cm/s el mínimo es de unos 5 cm/s,
  // sobre velMin: no genera DETENIDA. Igual a MANIVELA de pi/fuentes.py.
  var MANIVELA = [[0.28, 6.5, 0], [0.08, 1.4, 0.9]];
  function manivela(secs) {
    var f = 1;
    MANIVELA.forEach(function (c) { f += c[0] * Math.sin(2 * Math.PI * secs / c[1] + c[2]); });
    return f;
  }
  var NEED = { ROCA_FUERA: 3, ROCA_EN_BORDE: 3, CARGA_DESCENTRADA: 10, DETENIDA: 20, SIN_SENAL: 20, NORMAL: 8 };
  var STEP = 0.1;
  var Y_IN = -150, Y_OUT = 150; // las rocas nacen y se retiran fuera de la vista

  function rnd(a, b) { return a + Math.random() * (b - a); }
  function gauss() { return (Math.random() + Math.random() + Math.random() - 1.5) / 1.5; }
  function pick(a) { return a[Math.floor(Math.random() * a.length)]; }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function rng(seed) { var s = Math.floor(Math.abs(seed) * 1000) % 2147483646 + 1; return function () { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; }; }

  /* margen de una roca al borde más cercano: positivo hacia adentro, negativo si sobresale */
  function rockBorde(r) { return LIM.medio - (Math.abs(r.x) + r.w / 2); }
  function rockFuera(r) { return Math.abs(r.x) > LIM.medio; }
  function inView(r) { return Math.abs(r.y) <= LIM.vista / 2; }

  /* textos de evento, iguales a pi/fuentes.py */
  // un decimal, mitad hacia afuera, igual que _t1 de pi/fuentes.py; nunca "-0.0"
  function fmt1(v) { var r = Math.floor(Math.abs(v) * 10 + 0.5) / 10; return (v < 0 && r !== 0 ? -r : r).toFixed(1); }
  function signed1(v) { var t = fmt1(v); return (t.charAt(0) === "-" ? "" : "+") + t; }
  var SIN_MEDIDA = "Sin medida";
  function eventText(tipo, d) {
    var nulo = d.borde === null || d.borde === undefined;
    if (tipo === "DETENIDA") return { detalle: "Velocidad bajo " + fmt1(LIM.velMin) + " cm/s", valor: fmt1(d.vel || 0) + " cm/s" };
    if (tipo === "CARGA_DESCENTRADA") { var c = d.carga_lat || 0; return { detalle: "Carga descentrada " + signed1(c) + " mm (límite " + LIM.cargaMax + " mm)", valor: signed1(c) + " mm" }; }
    if (tipo === "ROCA_EN_BORDE") {
      if (nulo) return { detalle: "Roca en la zona de borde (margen " + LIM.bordeMargen + " mm)", valor: SIN_MEDIDA };
      return { detalle: "Roca a " + fmt1(d.borde) + " mm del borde (margen " + LIM.bordeMargen + " mm)", valor: fmt1(d.borde) + " mm" };
    }
    if (tipo === "ROCA_FUERA") {
      if (nulo) return { detalle: "Roca fuera de la correa", valor: SIN_MEDIDA };
      // siempre hacia afuera, nunca "-0.0"
      return { detalle: "Roca fuera de la correa, " + fmt1(Math.abs(d.borde)) + " mm más allá del borde", valor: fmt1(-Math.abs(d.borde)) + " mm" };
    }
    if (tipo === "SIN_SENAL") return { detalle: "Sin frames del teléfono", valor: "Sin datos" };
    return { detalle: "", valor: "" };
  }

  /* rocas verosímiles para una miniatura o una vista a partir solo de la medida
     (eventos del historial, fuente remota sin imagen) */
  function rocksFor(tipo, d, seed) {
    var r = rng(seed || 1), out = [];
    var n = Math.max(1, Math.min(8, d.n_rocas || 3));
    var c = d.carga_lat === null || d.carga_lat === undefined ? 0 : d.carga_lat;
    var side = c < 0 ? -1 : 1;
    var special = tipo === "ROCA_EN_BORDE" || tipo === "ROCA_FUERA";
    for (var i = 0; i < n - (special ? 1 : 0); i++) {
      var w = 12 + r() * 13;
      var lim = LIM.medio - LIM.bordeMargen - 2 - w / 2;
      out.push({ x: clamp(c + (r() - 0.5) * 26, -lim, lim), y: -75 + (i + 0.5) * 150 / n + (r() - 0.5) * 12, w: w, h: w * (0.75 + r() * 0.3), seed: r() * 1000 });
    }
    if (special && d.borde !== null && d.borde !== undefined) {
      var b = d.borde, wr, xr;
      if (tipo === "ROCA_FUERA") { wr = clamp(-b * 1.6, 8, 20); xr = LIM.medio - b - wr / 2; }
      else { wr = 12 + r() * 10; xr = LIM.medio - b - wr / 2; }
      out.push({ x: side * xr, y: (r() - 0.5) * 60, w: wr, h: wr * (0.8 + r() * 0.2), seed: r() * 1000, rest: tipo === "ROCA_FUERA" });
    }
    return out;
  }

  function Sim(opts) {
    opts = opts || {};
    this.a = { vel: LIM.velNom, carga: 0 };                 // valores reales
    this.tg = { vel: LIM.velNom, carga_lat: 0 };            // objetivos
    this.m = { vel: LIM.velNom, carga_lat: 0, n_rocas: 0, borde: null }; // medidas con ruido
    this.signal = true;
    this.phase = 0;
    this.rocks = [];
    this.nextGap = rnd(28, 55);
    this.luz = LIM.luzNominal;   // brillo relativo real de la correa
    this.luzTg = LIM.luzNominal; // objetivo
    this.luzUntil = 0;
    this.luzRel = LIM.luzNominal; this.luzBaja = false;   // medidas
    this.win = [];          // [suma área*x, suma área] por tick, últimos 5 s
    this.special = null;    // roca pedida por un escenario ("borde" o "fuera")
    this.acc = 0;
    this.ticks = 0;
    this.calib = null;
    this.state = "NORMAL";
    this.since = Date.now();
    this.cand = { state: "NORMAL", n: 0 };
    this.samples = [];
    this.segments = [];
    this.events = [];
    this.evSeq = 0;
    this.openEvent = null;
    this.incidentUntil = 0;
    this.auto = opts.auto !== false;
    this.autoIn = rnd(8, 14);
    this.listeners = { event: [], state: [], eventEnd: [] };
    this.muted = false;
    this.fps = 14.6;
    this.latencia = 72;
    this.cpu = 31;
    this.temp = 53;
    this.seed();
    this.prefill();
  }

  Sim.prototype.on = function (name, fn) { this.listeners[name].push(fn); };
  Sim.prototype.emit = function (name, a, b) {
    var l = this.listeners[name];
    for (var i = 0; i < l.length; i++) l[i](a, b);
  };

  /* ---------- historial inicial (última hora) para que el panel no parta vacío ---------- */
  Sim.prototype.seed = function () {
    var now = Date.now(), self = this;
    var plan = [
      { ago: 3480, dur: 21, tipo: "CARGA_DESCENTRADA", carga_lat: 13.4, n_rocas: 5, borde: 9.6 },
      { ago: 3120, dur: 2,  tipo: "ROCA_EN_BORDE", carga_lat: 3.2, n_rocas: 4, borde: 2.4 },
      { ago: 2760, dur: 71, tipo: "DETENIDA", carga_lat: 1.0, n_rocas: 4, borde: 12.0 },
      { ago: 2250, dur: 8,  tipo: "ROCA_FUERA", carga_lat: -1.8, n_rocas: 4, borde: -8.2 },
      { ago: 1860, dur: 17, tipo: "CARGA_DESCENTRADA", carga_lat: -15.2, n_rocas: 5, borde: 8.4 },
      { ago: 1320, dur: 12, tipo: "SIN_SENAL", carga_lat: null, n_rocas: 0, borde: null },
      { ago: 960,  dur: 48, tipo: "DETENIDA", carga_lat: -0.5, n_rocas: 3, borde: 12.8 },
      { ago: 420,  dur: 2,  tipo: "ROCA_EN_BORDE", carga_lat: -2.1, n_rocas: 5, borde: 3.6 }
    ];
    var t = now - 3600000;
    this.segments.push({ state: "CALIBRANDO", t0: t, t1: t + 30000 });
    t += 30000;
    plan.forEach(function (p) {
      var t0 = now - p.ago * 1000, t1 = t0 + p.dur * 1000;
      if (t0 > t) self.segments.push({ state: "NORMAL", t0: t, t1: t0 });
      self.segments.push({ state: p.tipo, t0: t0, t1: t1 });
      t = t1;
      var d = { vel: p.tipo === "DETENIDA" ? 0.2 : 8.1, carga_lat: p.carga_lat, n_rocas: p.n_rocas, borde: p.borde };
      var sd = Math.random() * 1000;
      d.phase = Math.random() * LIM.periodo;
      d.rocks = p.tipo === "SIN_SENAL" ? [] : rocksFor(p.tipo, d, sd);
      var ev = self.makeEvent(p.tipo, t0, d);
      ev.dur = p.dur;
      self.events.unshift(ev);
    });
    this.segments.push({ state: "NORMAL", t0: t, t1: null });
    this.since = t;
    // últimos 5 minutos de muestras, en régimen normal
    for (var i = 300; i >= 1; i--) {
      this.samples.push({
        t: now - i * 1000, vel: LIM.velNom * manivela(i) + gauss() * 0.14,
        carga_lat: gauss() * 1.6 + Math.sin(i / 23) * 1.3,
        n_rocas: Math.max(1, Math.round(4 + gauss() * 2)),
        borde: 14 + gauss() * 4.5, state: "NORMAL"
      });
    }
  };

  /* correa ya cargada al abrir: avanza la simulación unos segundos sin registrar nada */
  Sim.prototype.prefill = function () {
    var n = Math.round((Y_OUT - Y_IN) / (LIM.velNom * 10 * STEP)) + LIM.ventana;
    for (var i = 0; i < n; i++) this.physics();
    this.measure();
  };

  Sim.prototype.makeEvent = function (tipo, t, d) {
    var tx = eventText(tipo, d);
    return { id: ++this.evSeq, t: t, tipo: tipo, dur: null, detalle: tx.detalle, valor: tx.valor, foto: null, snap: d };
  };

  /* ---------- escenarios ---------- */
  Sim.prototype.restore = function () {
    this.tg.vel = LIM.velNom; this.tg.carga_lat = 0;
    this.signal = true; this.incidentUntil = 0; this.special = null;
    // la roca caída se retira de la vista
    this.rocks = this.rocks.filter(function (r) { return !r.rest && !r.fall; });
  };
  Sim.prototype.setTargets = function (o) {
    if (o.vel !== undefined) this.tg.vel = o.vel;
    if (o.carga_lat !== undefined) this.tg.carga_lat = o.carga_lat;
    this.incidentUntil = 0;
  };
  Sim.prototype.run = function (name) {
    var secs = this.ticks * STEP;
    switch (name) {
      case "normal": this.restore(); this.luzTg = LIM.luzNominal; this.luzUntil = 0; break;
      case "detener": this.tg.vel = 0; this.incidentUntil = secs + rnd(10, 15); break;
      case "descentrada": this.tg.carga_lat = pick([-1, 1]) * rnd(13, 18); this.incidentUntil = secs + rnd(12, 17); break;
      // la próxima roca que entra es la del escenario
      case "borde": case "fuera": this.special = name; this.nextGap = Math.min(this.nextGap, rnd(28, 55)); break;
      case "senal": this.signal = false; this.incidentUntil = secs + rnd(6, 9); break;
      // la luz cae bajo el 60 % del brillo calibrado: sin alarmas de carga mientras dure
      case "luz": this.luzTg = rnd(0.35, 0.5); this.luzUntil = secs + rnd(8, 12); break;
      case "calibrar": this.calibrate(); break;
      default: return false;
    }
    return true;
  };
  Sim.prototype.calibrate = function () {
    this.calib = { left: 60 }; // 6 s
  };

  /* mm de correa hasta la próxima roca; a veces un tramo vacío más largo que la vista */
  function gap() { return Math.random() < 0.06 ? rnd(200, 320) : rnd(28, 55); }

  /* nueva roca en la entrada de la vista */
  Sim.prototype.spawn = function () {
    var w = rnd(12, 25), r = { y: Y_IN, w: w, h: w * rnd(0.75, 1.05), seed: Math.random() * 1000 };
    var side = this.a.carga < -1 ? -1 : this.a.carga > 1 ? 1 : pick([-1, 1]);
    if (this.special === "borde") {
      // queda entre 1 y 4 mm del borde, dentro de la zona de borde
      r.x = side * (LIM.medio - w / 2 - rnd(1, 4));
      this.special = null;
    } else if (this.special === "fuera") {
      // viaja pegada al borde y a media vista cae al fondo, fuera de la correa
      r.w = w = rnd(12, 18); r.h = w * rnd(0.8, 1);
      r.x = side * (LIM.medio - LIM.bordeMargen - 2 - w / 2);
      r.fall = { at: rnd(-30, 0), to: side * (LIM.medio + rnd(1, 4)) };
      this.special = null;
      this.incidentUntil = 0;
    } else {
      var lim = LIM.medio - LIM.bordeMargen - 2 - w / 2;
      r.x = clamp(this.a.carga + gauss() * 20, -lim, lim);
    }
    this.rocks.push(r);
  };

  /* física de un tick: velocidad, avance, rocas y ventana del centroide */
  Sim.prototype.physics = function () {
    var dt = STEP, a = this.a, tg = this.tg;
    var velObj = tg.vel * manivela(this.ticks * STEP); // manivela: velocidad no constante
    var kv = 1 - Math.exp(-dt / (velObj < a.vel ? 0.35 : 0.9));
    var kc = 1 - Math.exp(-dt / 0.9);
    var kl = 1 - Math.exp(-dt / 0.6);
    a.vel += (velObj - a.vel) * kv; if (a.vel < 0.01 && tg.vel === 0) a.vel = 0;
    a.carga += (tg.carga_lat - a.carga) * kc;
    this.luz += (this.luzTg - this.luz) * kl;

    var adv = a.vel * 10 * dt;
    this.phase = (this.phase + adv) % LIM.periodo;

    this.nextGap -= adv;
    if (this.nextGap <= 0 && a.vel > 0.3) { this.spawn(); this.nextGap = gap(); }

    var sa = 0, sax = 0;
    for (var i = this.rocks.length - 1; i >= 0; i--) {
      var r = this.rocks[i];
      if (!r.rest) r.y += adv;
      if (r.fall && r.y >= r.fall.at) {
        // se desliza fuera de la correa en 0.2 s y queda quieta sobre el fondo
        var step = (r.fall.to - r.x) * 0.6;
        r.x += step;
        if (Math.abs(r.fall.to - r.x) < 0.5) { r.x = r.fall.to; r.rest = true; r.fall = null; this.incidentUntil = this.ticks * STEP + rnd(6, 9); }
      }
      if (r.y > Y_OUT) { this.rocks.splice(i, 1); continue; }
      if (inView(r) && !rockFuera(r)) { var ar = r.w * r.h; sa += ar; sax += ar * r.x; }
    }
    this.win.push([sax, sa]);
    if (this.win.length > LIM.ventana) this.win.shift();
  };

  /* medidas con ruido a partir del estado real */
  Sim.prototype.measure = function () {
    var a = this.a, sa = 0, sax = 0, n = 0, bmin = null;
    this.win.forEach(function (w) { sax += w[0]; sa += w[1]; });
    this.rocks.forEach(function (r) {
      if (!inView(r)) return;
      n++;
      var b = rockBorde(r);
      if (bmin === null || b < bmin) bmin = b;
    });
    this.m.vel = Math.max(0, a.vel + gauss() * (a.vel < 0.3 ? 0.03 : 0.14));
    this.m.carga_lat = sa > 0 ? sax / sa + gauss() * 0.3 : null;
    this.m.n_rocas = n;
    this.m.borde = bmin === null ? null : bmin + gauss() * 0.3;
    this.luzRel = Math.max(0, this.luz + gauss() * 0.01);
    this.luzBaja = this.luzRel < LIM.luzMinRel;
  };

  /* estado crudo según la prioridad del contrato; con luz insuficiente no se confía en las
     rocas: no hay estados de carga, solo DETENIDA o NORMAL */
  Sim.prototype.classify = function () {
    var m = this.m;
    if (!this.luzBaja) {
      if (this.rocks.some(function (r) { return inView(r) && rockFuera(r); })) return "ROCA_FUERA";
      if (m.borde !== null && m.borde < LIM.bordeMargen) return "ROCA_EN_BORDE";
      if (m.carga_lat !== null && Math.abs(m.carga_lat) > LIM.cargaMax) return "CARGA_DESCENTRADA";
    }
    if (m.vel < LIM.velMin) return "DETENIDA";
    return "NORMAL";
  };

  /* ---------- un paso de 0.1 s ---------- */
  Sim.prototype.step = function () {
    var now = Date.now();
    this.ticks++;
    var secs = this.ticks * STEP;

    this.physics();

    // incidentes con fin programado
    if (this.incidentUntil && secs >= this.incidentUntil) this.restore();
    if (this.luzUntil && secs >= this.luzUntil) { this.luzTg = LIM.luzNominal; this.luzUntil = 0; }

    if (this.signal) {
      this.measure();
      this.fps = 14.3 + gauss() * 0.5;
      this.latencia = 70 + gauss() * 6 + (this.a.vel === 0 ? -8 : 0);
    } else { this.fps = 0; this.luzRel = null; this.luzBaja = false; } // sin frames no se sabe
    this.cpu = Math.max(18, Math.min(58, this.cpu + gauss() * 1.6 + (31 - this.cpu) * 0.05));
    this.temp = Math.max(48, Math.min(62, this.temp + gauss() * 0.1 + (53 - this.temp) * 0.01));

    // clasificador con persistencia
    var raw;
    if (this.calib) {
      this.calib.left--;
      raw = "CALIBRANDO";
      if (this.calib.left <= 0) { this.calib = null; raw = "NORMAL"; this.cand = { state: "NORMAL", n: NEED.NORMAL }; }
    } else if (!this.signal) raw = "SIN_SENAL";
    else raw = this.classify();

    if (raw === this.state) { this.cand = { state: raw, n: 0 }; }
    else {
      if (this.cand.state === raw) this.cand.n++; else this.cand = { state: raw, n: 1 };
      var need = raw === "CALIBRANDO" ? 1 : (NEED[raw] || 5);
      if (this.cand.n >= need) this.setState(raw, now);
    }

    // muestras a 1 Hz
    if (this.ticks % 10 === 0) {
      var m = this.m;
      this.samples.push({ t: now, vel: m.vel, carga_lat: m.carga_lat, n_rocas: m.n_rocas, borde: m.borde, state: this.state });
      if (this.samples.length > 900) this.samples.shift();
    }

    // director automático
    var busy = this.special || this.luzUntil || this.rocks.some(function (r) { return r.fall || r.rest; });
    if (this.auto && !this.incidentUntil && !busy && this.state === "NORMAL" && !this.calib) {
      this.autoIn -= STEP;
      if (this.autoIn <= 0) {
        this.run(pick(["detener", "descentrada", "borde", "borde", "fuera", "senal"]));
        this.autoIn = rnd(16, 30);
      }
    }
  };

  Sim.prototype.snapRocks = function () {
    return this.rocks.filter(inView).map(function (r) { return { x: r.x, y: r.y, w: r.w, h: r.h, seed: r.seed, rest: !!r.rest }; });
  };

  Sim.prototype.setState = function (next, now) {
    var prev = this.state;
    var seg = this.segments[this.segments.length - 1];
    if (seg && seg.t1 === null) seg.t1 = now;
    this.segments.push({ state: next, t0: now, t1: null });
    // cerrar evento abierto
    if (this.openEvent) {
      this.openEvent.dur = (now - this.openEvent.t) / 1000;
      var e = this.openEvent; this.openEvent = null; this.emit("eventEnd", e);
    }
    this.state = next; this.since = now;
    this.cand = { state: next, n: 0 };
    if (next !== "NORMAL" && next !== "CALIBRANDO") {
      var m = this.m;
      var ev = this.makeEvent(next, now, {
        vel: m.vel, carga_lat: m.carga_lat, n_rocas: m.n_rocas, borde: m.borde,
        phase: this.phase, rocks: this.snapRocks()
      });
      this.events.unshift(ev);
      if (this.events.length > 200) this.events.pop();
      this.openEvent = ev;
      this.emit("event", ev);
    }
    this.emit("state", prev, next);
  };

  /* ---------- avance con paso fijo + interpolación visual ---------- */
  Sim.prototype.update = function (dt) {
    this.acc += Math.min(dt, 1);
    while (this.acc >= STEP) { this.acc -= STEP; this.step(); }
  };

  Sim.prototype.visual = function () {
    var ex = this.a.vel * 10 * this.acc;
    return {
      phase: (this.phase + ex) % LIM.periodo,
      vel: this.m.vel, carga: this.m.carga_lat, borde: this.m.borde, n: this.m.n_rocas,
      rocks: this.rocks.map(function (r) { return { x: r.x, y: r.rest ? r.y : r.y + ex, w: r.w, h: r.h, seed: r.seed, rest: !!r.rest }; }),
      state: this.state, signal: this.signal, luz: this.luz,
      calib: this.calib ? 1 - this.calib.left / 60 : null
    };
  };

  Sim.prototype.calibProgress = function () { return this.calib ? 1 - this.calib.left / 60 : null; };
  Sim.prototype.confirmInfo = function () {
    var c = this.cand;
    if (c.n > 0 && c.state !== this.state && c.state !== "CALIBRANDO") {
      var need = NEED[c.state] || 5;
      return { state: c.state, frac: Math.min(1, c.n / need), text: (c.n * 0.1).toFixed(1).replace(".", ",") + " s de " + (need * 0.1).toFixed(1).replace(".", ",") + " s" };
    }
    return null;
  };

  /* ---------- estadísticas de la última hora ---------- */
  Sim.prototype.stats = function (windowMs) {
    windowMs = windowMs || 3600000;
    var now = Date.now(), from = now - windowMs;
    var by = {}, veces = {};
    ORDER.forEach(function (k) { by[k] = 0; veces[k] = 0; });
    this.segments.forEach(function (s) {
      var a = Math.max(s.t0, from), b = Math.min(s.t1 === null ? now : s.t1, now);
      if (by[s.state] === undefined) return;
      if (b > a) by[s.state] += b - a;
      if (s.t0 >= from) veces[s.state]++;
    });
    var total = 0;
    ORDER.forEach(function (k) { total += by[k]; });
    // la correa avanza en normal y en las alertas de carga
    var avance = by.NORMAL + by.CARGA_DESCENTRADA + by.ROCA_EN_BORDE + by.ROCA_FUERA;
    var util = total - by.CALIBRANDO;
    return {
      by: by, total: total, veces: veces,
      disponibilidad: util > 0 ? avance / util : 1,
      detenciones: veces.DETENIDA,
      alertasCarga: veces.CARGA_DESCENTRADA + veces.ROCA_EN_BORDE + veces.ROCA_FUERA,
      detenidoMs: by.DETENIDA,
      mtbfMs: veces.DETENIDA > 0 ? avance / veces.DETENIDA : null
    };
  };

  g.RockU = g.RockU || {};
  g.RockU.Sim = Sim;
  g.RockU.STATES = STATES;
  g.RockU.ORDER = ORDER;
  g.RockU.ALERTS = ALERTS;
  g.RockU.LIM = LIM;
  g.RockU.NEED = NEED;
  g.RockU.manivela = manivela;
  g.RockU.eventText = eventText;
  g.RockU.rocksFor = rocksFor;
  g.RockU.rockBorde = rockBorde;
  g.RockU.rockFuera = rockFuera;
})(window);
