/* RockU: fuente de datos remota. Habla con servidor.py (ver docs/api.md) y expone la misma
   interfaz que el simulador del navegador (sim.js), así los dos frontends no cambian.
   R.pickSource() prueba el servidor y, si no responde, cae al simulador local. */
(function (g) {
  "use strict";
  var R = g.RockU, LIM = R.LIM, STEP_MS = 100;

  function Remote(base, snap) {
    this.remote = true;
    this.base = base;
    this.listeners = { event: [], state: [], eventEnd: [] };
    this.rocks = []; this.phase = 0; this.acc = 0;
    this.img = null; this.imgBusy = false; this.imgT = 0;
    this.tg = { vel: 0, carga_lat: 0 };
    this.nextGap = 0;
    this.offline = false;
    this.applySnapshot(snap);
    this.connect();
  }
  Remote.prototype.on = function (n, fn) { this.listeners[n].push(fn); };
  Remote.prototype.emit = function (n, a, b) { var l = this.listeners[n]; for (var i = 0; i < l.length; i++) l[i](a, b); };

  function sample(x) {
    return { t: x.t, vel: x.vel, carga_lat: x.carga_lat === undefined ? null : x.carga_lat, n_rocas: x.n_rocas == null ? 0 : x.n_rocas, borde: x.borde === undefined ? null : x.borde, state: x.estado };
  }

  Remote.prototype.fixEvent = function (e) {
    var sn = e.snap || {};
    var ev = { id: e.id, t: e.t, tipo: e.tipo, dur: e.dur_s === undefined ? e.dur : e.dur_s, detalle: e.detalle || "", valor: e.valor || "", foto: e.foto || null, snap: sn };
    if (sn.phase === undefined) sn.phase = (e.id * 97) % LIM.periodo;
    if (!sn.rocks) sn.rocks = e.tipo === "SIN_SENAL" ? [] : R.rocksFor(e.tipo, sn, e.id * 7.3);
    return ev;
  };

  Remote.prototype.applyTick = function (d) {
    this.state = d.estado; this.since = d.desde;
    var c = d.cand || {};
    this.cand = { state: c.estado || d.estado, n: c.n || 0, need: c.need || 1 };
    var m = d.medida || {};
    var o = this.m || {};
    // carga_lat y borde pueden ser null (sin rocas): se respeta el null
    this.m = {
      vel: m.vel == null ? (o.vel || 0) : m.vel,
      carga_lat: m.carga_lat === undefined ? null : m.carga_lat,
      n_rocas: m.n_rocas == null ? 0 : m.n_rocas,
      borde: m.borde === undefined ? null : m.borde
    };
    this.signal = d.senal; this.fps = d.fps || 0; this.latencia = d.latencia_ms || 0;
    this.cpu = d.cpu || 0; this.temp = d.temp_c || 0;
    this.calibP = d.calibrando ? d.calibrando.progreso : null;
    this.muted = !!d.silenciada;
    // aviso de luz insuficiente (no es un estado); luz_rel null si no se sabe
    this.luzBaja = !!d.luz_baja;
    this.luzRel = d.luz_rel === undefined ? null : d.luz_rel;
    this.tg = { vel: this.m.vel, carga_lat: this.m.carga_lat || 0 };
  };

  Remote.prototype.applySnapshot = function (s) {
    var self = this;
    this.fuente = s.fuente;
    var L = s.limites;
    if (L) {
      if (L.vel_min != null) LIM.velMin = L.vel_min;
      if (L.carga_max != null) LIM.cargaMax = L.carga_max;
      if (L.borde_margen != null) LIM.bordeMargen = L.borde_margen;
    }
    // geometría de la correa (mm): el panel dibuja y mide con estos valores
    var G = s.geometria;
    if (G) {
      if (G.ancho_correa > 0) LIM.medio = G.ancho_correa / 2;
      if (G.dist_lineas > 0) LIM.lineaC = G.dist_lineas / 2;
      if (G.ancho_linea > 0) LIM.lineaW = G.ancho_linea;
      if (G.ancho_lateral != null && G.ancho_lateral >= 0) LIM.lateral = G.ancho_lateral;
    }
    this.applyTick(s);
    this.samples = (s.muestras || []).map(sample);
    this.segments = (s.segmentos || []).map(function (x) { return { state: x.estado, t0: x.t0, t1: x.t1 }; });
    this.events = (s.eventos || []).map(function (e) { return self.fixEvent(e); });
    this.openEvent = null;
    this.events.forEach(function (e) { if (e.dur === null || e.dur === undefined) self.openEvent = e; });
    this.phase = 0;
  };

  Remote.prototype.connect = function () {
    var self = this;
    var es = new EventSource(this.base + "/api/stream");
    this.es = es;
    function J(e) { try { return JSON.parse(e.data); } catch (x) { return null; } }
    es.addEventListener("snapshot", function (e) { var d = J(e); if (d) { var had = self.offline; self.offline = false; self.applySnapshot(d); } });
    es.addEventListener("tick", function (e) { var d = J(e); if (d) { self.offline = false; self.applyTick(d); } });
    es.addEventListener("muestra", function (e) {
      var d = J(e); if (!d) return;
      self.samples.push(sample(d));
      if (self.samples.length > 900) self.samples.shift();
    });
    es.addEventListener("estado", function (e) {
      var d = J(e); if (!d) return;
      var last = self.segments[self.segments.length - 1];
      if (last && last.t1 === null) last.t1 = d.t;
      self.segments.push({ state: d.next, t0: d.t, t1: null });
      self.emit("state", d.prev, d.next);
    });
    es.addEventListener("evento", function (e) {
      var d = J(e); if (!d) return;
      var ev = self.fixEvent(d);
      self.events.unshift(ev); self.openEvent = ev;
      self.emit("event", ev);
    });
    es.addEventListener("evento_fin", function (e) {
      var d = J(e); if (!d) return;
      for (var i = 0; i < self.events.length; i++) if (self.events[i].id === d.id) { self.events[i].dur = d.dur_s; if (self.openEvent === self.events[i]) self.openEvent = null; self.emit("eventEnd", self.events[i]); break; }
    });
    es.onerror = function () { self.offline = true; self.signal = false; };
  };

  Remote.prototype.post = function (body) {
    try {
      fetch(this.base + "/api/cmd", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } catch (e) {}
  };
  Remote.prototype.run = function (name) {
    if (name === "calibrar") this.post({ accion: "calibrar" });
    else this.post({ accion: "escenario", nombre: name });
  };
  Remote.prototype.setTargets = function (o) { var b = { accion: "objetivo" }; for (var k in o) b[k] = o[k]; this.post(b); };
  Remote.prototype.setMuted = function (v) { this.post({ accion: "silenciar", valor: !!v }); };
  Object.defineProperty(Remote.prototype, "auto", {
    get: function () { return this._auto !== false; },
    set: function (v) { this._auto = !!v; this.post({ accion: "auto", valor: !!v }); }
  });

  Remote.prototype.calibProgress = function () { return this.calibP === null || this.calibP === undefined ? null : this.calibP; };
  Remote.prototype.confirmInfo = function () {
    var c = this.cand;
    if (c.n > 0 && c.state !== this.state && c.state !== "CALIBRANDO") return { state: c.state, frac: Math.min(1, c.n / c.need), text: c.n + " de " + c.need + " lecturas" };
    return null;
  };

  /* avance visual: con la fuente sim del servidor se dibuja una escena sintética coherente con la
     medida (rocas alrededor de carga_lat, una roca en el borde o fuera según el estado);
     con la fuente real se pide el frame anotado */
  Remote.prototype.update = function (dt) {
    dt = Math.min(dt, 1);
    var adv = (this.m.vel || 0) * 10 * dt, m = this.m, st = this.state;
    this.phase = (this.phase + adv) % LIM.periodo;
    var c = m.carga_lat == null ? 0 : m.carga_lat, side = c < 0 ? -1 : 1;
    var wantEdge = st === "ROCA_EN_BORDE" && m.borde != null && m.borde >= 0;
    var wantOut = st === "ROCA_FUERA" && m.borde != null && m.borde < 0;
    for (var i = this.rocks.length - 1; i >= 0; i--) {
      var r = this.rocks[i];
      if (r.out && !wantOut) { this.rocks.splice(i, 1); continue; }
      if (r.out) { var w = Math.max(8, Math.min(20, -m.borde * 1.6)); r.w = w; r.h = w * 0.9; r.x = side * (LIM.medio - m.borde - w / 2); continue; }
      r.y += adv;
      if (r.y > 150) this.rocks.splice(i, 1);
    }
    if (this.fuente === "real") { this.pollFrame(); return; }
    if (m.n_rocas > 0 || m.carga_lat != null) {
      this.nextGap -= adv;
      if (this.nextGap <= 0 && adv > 0) {
        var wr = 12 + Math.random() * 13, lim = LIM.medio - LIM.bordeMargen - 2 - wr / 2;
        var x = Math.max(-lim, Math.min(lim, c + (Math.random() - 0.5) * 26));
        this.rocks.push({ x: x, y: -150, w: wr, h: wr * (0.75 + Math.random() * 0.3), seed: Math.random() * 1000 });
        this.nextGap = 28 + Math.random() * 27;
      }
    }
    var has = function (f) { return this.rocks.some(f); }.bind(this);
    if (wantEdge && !has(function (r) { return !r.out && Math.abs(r.y) < 80 && R.rockBorde(r) < LIM.bordeMargen; })) {
      var we = 14;
      this.rocks.push({ x: side * (LIM.medio - m.borde - we / 2), y: -60, w: we, h: 12, seed: Math.random() * 1000 });
    }
    if (wantOut && !has(function (r) { return r.out; })) {
      this.rocks.push({ out: true, rest: true, x: side * (LIM.medio + 5), y: (Math.random() - 0.5) * 60, w: 12, h: 11, seed: Math.random() * 1000 });
    }
  };
  Remote.prototype.pollFrame = function () {
    var now = performance.now(), self = this;
    if (this.imgBusy || now - this.imgT < 180) return;
    this.imgBusy = true; this.imgT = now;
    var im = new Image();
    im.onload = function () { self.img = im; self.imgBusy = false; };
    im.onerror = function () { self.imgBusy = false; };
    im.src = this.base + "/api/frame.jpg?t=" + Date.now();
  };
  Remote.prototype.visual = function () {
    return {
      phase: this.phase, vel: this.m.vel, carga: this.m.carga_lat, borde: this.m.borde, n: this.m.n_rocas,
      rocks: this.rocks, state: this.state, signal: this.signal, luz: this.luzRel, calib: this.calibProgress(), image: this.fuente === "real" ? this.img : null
    };
  };
  Remote.prototype.stats = R.Sim.prototype.stats;

  /* ---------- elección de la fuente ---------- */
  R.pickSource = function (params, cb) {
    function local() { var s = new R.Sim({ auto: params.get("auto") !== "0" }); s.remote = false; cb(s); }
    var base = (params.get("api") || "").replace(/\/$/, "");
    if (params.get("fuente") === "local" || (location.protocol === "file:" && !base)) return local();
    var done = false, ctl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 1500);
    fetch(base + "/api/snapshot", ctl ? { signal: ctl.signal } : undefined)
      .then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); })
      .then(function (snap) { clearTimeout(timer); if (done) return; done = true; cb(new Remote(base, snap)); })
      .catch(function () { clearTimeout(timer); if (done) return; done = true; local(); });
  };
  R.Remote = Remote;
})(window);
