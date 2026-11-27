/* RockU: lógica del panel web. Usa el simulador (sim.js) y dibuja la escena (scene.js). */
(function () {
  "use strict";
  var R = window.RockU, ST = R.STATES, ORDER = R.ORDER, LIM = R.LIM;
  var root = document.documentElement;
  function $(id) { return document.getElementById(id); }
  function pad(n) { return n < 10 ? "0" + n : "" + n; }
  function f(v, d) { var t = v.toFixed(d); if (/^-0[.,]?0*$/.test(t)) t = t.slice(1); return t.replace(".", ","); }
  function sf(v, d) { var r = Math.round(Math.abs(v) * Math.pow(10, d)) / Math.pow(10, d); return (v < 0 && r !== 0 ? "-" : "+") + f(r, d); }
  function mmss(sec) { sec = Math.max(0, Math.round(sec)); var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60; return (h ? h + ":" + pad(m) : pad(m)) + ":" + pad(s); }
  function hms(t) { var d = new Date(t); return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds()); }
  function hm(t) { var d = new Date(t); return pad(d.getHours()) + ":" + pad(d.getMinutes()); }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function esc(t) { return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
  var CMAX = 20, BMIN = -15, BMAX = 40; // escalas de carga lateral y margen al borde (mm)
  function setText(el, v) { if (el.textContent !== v) el.textContent = v; }
  function ago(t) {
    var s = Math.round((Date.now() - t) / 1000);
    if (s < 45) return "hace instantes";
    var m = Math.round(s / 60);
    if (m < 60) return "hace " + m + " min";
    return "hace " + Math.floor(m / 60) + " h " + pad(m % 60) + " min";
  }

  R.pickSource(new URLSearchParams(location.search), function (sim) {

  /* ---------- tema ---------- */
  var colors = {};
  function readColors() {
    var cs = getComputedStyle(root);
    ["--fg", "--fg-2", "--fg-3", "--chart-grid", "--chart-line", "--chart-fill", "--stop", "--warn", "--obj", "--out", "--off", "--accent", "--panel", "--ok", "--idle"].forEach(function (k) { colors[k] = cs.getPropertyValue(k).trim(); });
  }
  function isDark() {
    var a = root.getAttribute("data-theme");
    return a ? a === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  }
  function syncThemeIcon() { $("btnTheme").querySelector("use").setAttribute("href", isDark() ? "#i-sun" : "#i-moon"); }
  try { var saved = localStorage.getItem("rockuTheme"); if (saved) root.setAttribute("data-theme", saved); } catch (e) {}
  $("btnTheme").addEventListener("click", function () {
    var next = isDark() ? "light" : "dark";
    root.setAttribute("data-theme", next);
    try { localStorage.setItem("rockuTheme", next); } catch (e) {}
    readColors(); syncThemeIcon(); drawChart();
  });
  try { window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () { readColors(); syncThemeIcon(); drawChart(); }); } catch (e) {}
  readColors(); syncThemeIcon();
  try { new MutationObserver(function () { readColors(); syncThemeIcon(); drawChart(); }).observe(root, { attributes: true, attributeFilter: ["data-theme"] }); } catch (e) {}

  /* ---------- simulador ---------- */
  R.sim = sim;
  // zonas de las escalas según los límites vigentes (en modo real salen de calibracion.json)
  (function () {
    var zc = clamp((CMAX - LIM.cargaMax) / (2 * CMAX) * 100, 0, 50) + "%";
    document.querySelectorAll("#sCarga .zone.bad").forEach(function (z) { z.style.width = zc; });
    var ze = document.querySelector("#sBorde .zone.edge");
    if (ze) ze.style.width = clamp(LIM.bordeMargen / (BMAX - BMIN) * 100, 0, 75) + "%";
    var zv = document.querySelector("#sVel .zone");
    if (zv) { var v0 = clamp(LIM.velMin / 15 * 100, 0, 100); zv.style.left = v0 + "%"; zv.style.width = (100 - v0) + "%"; }
  })();
  $("swAuto").checked = sim.auto;
  if (sim.remote) {
    var live = sim.fuente === "real";
    document.querySelector(".mode").lastChild.textContent = live ? "En vivo" : "Simulador";
    document.querySelector(".mode").title = live ? "Datos de la correa real" : "Datos generados por el simulador de la Pi";
    if (live) { $("btnSim").hidden = true; document.querySelector(".foot").textContent = "RockU, Taller de Innovación UAI."; }
  }

  /* ---------- escena principal ---------- */
  var cam = document.querySelector(".cam"), scene = $("scene"), sctx = scene.getContext("2d"), sW = 0, sH = 0;
  function sizeScene() {
    var r = cam.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    sW = Math.max(200, r.width); sH = Math.max(160, r.height);
    scene.width = Math.round(sW * dpr); scene.height = Math.round(sH * dpr);
    sctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  new ResizeObserver(sizeScene).observe(cam); sizeScene();

  var last = performance.now();
  function frame(now) {
    var dt = (now - last) / 1000; last = now;
    sim.update(dt);
    var v = sim.visual();
    if (v.image) { R.drawCover(sctx, v.image, sW, sH); R.drawScene(sctx, sW, sH, v, { ui: true, overlayOnly: true, t: now }); }
    else R.drawScene(sctx, sW, sH, v, { ui: true, t: now });
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  /* ---------- máquina de estados (lista) ---------- */
  var machine = $("machine"), mEls = {};
  ORDER.forEach(function (k) {
    var li = document.createElement("li");
    li.setAttribute("data-tone", ST[k].tone);
    li.innerHTML = "<i></i><span>" + ST[k].label + "</span><small></small>";
    machine.appendChild(li); mEls[k] = li;
  });

  /* ---------- toasts ---------- */
  var TCOL = { ok: "#2FC47A", stop: "#FF6256", warn: "#F5B031", obj: "#4C9AF7", out: "#FF5C8A", off: "#93A3B8", idle: "#93A3B8" };
  function toast(msg, tone) {
    var box = $("toasts");
    while (box.children.length >= 3) box.removeChild(box.firstChild);
    var t = document.createElement("div"); t.className = "toast";
    t.style.setProperty("--tc", TCOL[tone || "obj"]);
    t.innerHTML = "<i></i><span></span>"; t.lastChild.textContent = msg;
    box.appendChild(t);
    setTimeout(function () { t.classList.add("out"); setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 320); }, 4200);
  }

  sim.on("event", function (ev) {
    var m = ev.snap, msg;
    if (ev.tipo === "DETENIDA") msg = "La correa se detuvo";
    else if (ev.tipo === "CARGA_DESCENTRADA") msg = "Carga descentrada, " + (m.carga_lat == null ? "sin dato" : sf(m.carga_lat, 1) + " mm");
    else if (ev.tipo === "ROCA_EN_BORDE") msg = m.borde == null ? "Roca en la zona de borde" : "Roca en el borde, a " + f(m.borde, 1) + " mm";
    else if (ev.tipo === "ROCA_FUERA") msg = "Roca fuera de la correa";
    else msg = "Se perdió la señal del teléfono";
    toast(msg, ST[ev.tipo].tone);
    renderEvents(ev.id);
  });
  sim.on("eventEnd", function () { renderEvents(); });
  sim.on("state", function (prev, next) {
    if (next === "NORMAL" && prev === "CALIBRANDO") toast("Calibración lista", "ok");
    else if (next === "NORMAL") toast("Volvió a la normalidad", "ok");
    else if (next === "CALIBRANDO") toast("Calibrando, la correa debe estar en condición normal", "idle");
    if (next === "NORMAL") { muted = false; }
  });

  /* ---------- indicadores ---------- */
  var muted = false, luzAntes = false;
  function kpi(id, tone, chip, text) {
    $(id).setAttribute("data-tone", tone);
    setText($(id + "Chip"), text);
  }
  function updateUI() {
    var now = Date.now(), s = sim.state, def = ST[s], m = sim.m, sig = sim.signal;

    // reloj
    setText($("clock"), hms(now));

    // estado
    $("state").setAttribute("data-tone", def.tone);
    $("camState").setAttribute("data-tone", def.tone);
    setText($("stName"), def.label); setText($("camStateTxt"), def.label);
    var txt = def.text;
    if (s === "NORMAL") txt = "Avanza a " + f(m.vel, 1) + " cm/s con la carga centrada y lejos de los bordes.";
    else if (s === "DETENIDA") txt = "Sin desplazamiento entre frames. Velocidad medida: " + f(m.vel, 1) + " cm/s.";
    else if (s === "CARGA_DESCENTRADA" && m.carga_lat != null) txt = "Centroide de la carga a " + sf(m.carga_lat, 1) + " mm del centro. El límite es " + LIM.cargaMax + " mm.";
    else if (s === "ROCA_EN_BORDE" && m.borde != null) txt = "Una roca está a " + f(m.borde, 1) + " mm del borde. La zona de borde mide " + LIM.bordeMargen + " mm.";
    else if (s === "ROCA_FUERA" && m.borde != null) txt = "Una roca quedó " + f(Math.abs(m.borde), 1) + " mm más allá del borde de la correa.";
    setText($("stText"), txt);
    setText($("stSince"), mmss((now - sim.since) / 1000));

    // confirmación
    var conf = $("confirm"), cp = sim.calibProgress(), ci = sim.confirmInfo();
    if (s === "CALIBRANDO" && cp !== null) {
      conf.setAttribute("data-tone", "idle");
      setText($("confirmTxt"), "Calibrando referencia"); setText($("confirmN"), Math.round(cp * 100) + "%");
      $("confirmFill").style.width = (cp * 100) + "%";
    } else if (ci) {
      conf.setAttribute("data-tone", ST[ci.state].tone);
      setText($("confirmTxt"), "Confirmando " + ST[ci.state].label.toLowerCase());
      setText($("confirmN"), ci.text);
      $("confirmFill").style.width = (ci.frac * 100) + "%";
    } else {
      conf.setAttribute("data-tone", def.tone);
      setText($("confirmTxt"), "Estado confirmado"); setText($("confirmN"), "");
      $("confirmFill").style.width = "100%";
    }

    // lista de estados
    ORDER.forEach(function (k) { mEls[k].classList.toggle("on", k === s); });

    // velocidad
    var vT = !sig ? "off" : m.vel < LIM.velMin ? "stop" : "ok";
    $("kVel").setAttribute("data-tone", vT);
    setText($("kVelChip"), !sig ? "Sin datos" : vT === "stop" ? "Detenida" : "En rango");
    setText($("vVel"), f(m.vel, 1)); $("mVel").style.left = clamp(m.vel / 15 * 100, 0, 100) + "%";
    // carga lateral (centroide, ventana de 5 s)
    var cl = m.carga_lat, cT = !sig ? "off" : cl == null ? "idle" : Math.abs(cl) > LIM.cargaMax ? "warn" : "ok";
    $("kCarga").setAttribute("data-tone", cT);
    setText($("kCargaChip"), !sig ? "Sin datos" : cl == null ? "Sin carga" : cT === "warn" ? "Descentrada" : "Centrada");
    setText($("vCarga"), cl == null ? "--" : sf(cl, 1));
    $("mCarga").style.left = (cl == null ? 50 : clamp((cl + CMAX) / (2 * CMAX) * 100, 0, 100)) + "%";
    // rocas en la vista
    var nT = !sig ? "off" : m.n_rocas === 0 ? "idle" : "ok";
    $("kRocas").setAttribute("data-tone", nT);
    setText($("kRocasChip"), !sig ? "Sin datos" : m.n_rocas === 0 ? "Correa vacía" : "Con carga");
    setText($("vRocas"), String(m.n_rocas));
    $("mRocas").style.left = clamp(m.n_rocas / 12 * 100, 0, 100) + "%";
    // margen al borde
    var bd = m.borde, bT = !sig ? "off" : bd == null ? "idle" : bd < 0 ? "out" : bd < LIM.bordeMargen ? "obj" : "ok";
    $("kBorde").setAttribute("data-tone", bT);
    setText($("kBordeChip"), !sig ? "Sin datos" : bd == null ? "Sin rocas" : bT === "out" ? "Roca fuera" : bT === "obj" ? "En zona de borde" : "Lejos del borde");
    setText($("vBorde"), bd == null ? "--" : f(bd, 1));
    $("mBorde").style.left = (bd == null ? 100 : clamp((bd - BMIN) / (BMAX - BMIN) * 100, 0, 100)) + "%";

    // aviso de luz insuficiente: franja e insignia, no es un estado
    var luz = sig && !!sim.luzBaja;
    $("luzBand").hidden = !luz; $("camLuz").hidden = !luz;
    if (luz) setText($("luzTxt"), (sim.luzRel != null ? "La correa se ve con " + Math.round(sim.luzRel * 100) + "% del brillo calibrado. " : "") + "Las alarmas de roca quedan en pausa hasta que vuelva la luz.");
    if (luz && !luzAntes) toast("Luz insuficiente, alarmas de roca en pausa", "warn");
    luzAntes = luz;

    // cámara
    setText($("camFps"), sig ? f(sim.fps, 1) + " fps" : "sin señal");
    setText($("camLat"), sig ? Math.round(sim.latencia) + " ms de latencia" : "");

    // alarma
    var active = R.ALERTS.indexOf(s) >= 0;
    var al = $("alarm");
    al.hidden = !active;
    al.classList.toggle("muted", muted);
    setText($("alarmText"), muted ? "Alarma silenciada" : "Alarma activa");
    var mb = $("btnMute"); mb.setAttribute("aria-pressed", muted ? "true" : "false");
    mb.disabled = false;

    // conexiones
    var hp = $("hPhone"); hp.setAttribute("data-tone", sig ? "ok" : "stop");
    setText($("hPhoneChip"), sig ? "En línea" : "Sin conexión");
    setText($("hPhoneTxt"), sig ? "192.168.1.84, " + f(sim.fps, 1) + " fps, 1080x1440" : "192.168.1.84, no responde");
    setText($("hCpu"), "CPU " + Math.round(sim.cpu) + "%"); setText($("hTemp"), Math.round(sim.temp) + " °C");
    $("hPi").setAttribute("data-tone", sim.temp > 60 ? "warn" : "ok");
    setText($("hPiChip"), sim.temp > 60 ? "Caliente" : "En línea");

    // sliders siguen al objetivo
    syncSliders();
  }
  setInterval(updateUI, 200);
  updateUI();

  /* ---------- gráfico ---------- */
  var chart = $("chart"), cctx = chart.getContext("2d"), cW = 0, cH = 0, hoverT = null;
  var LANES = [
    { key: "vel", title: "Velocidad", unit: "cm/s", min: 0, max: 15, ticks: [0, 5, 10, 15], limits: function () { return [LIM.velMin]; }, d: 1 },
    { key: "carga_lat", title: "Carga lateral", unit: "mm", min: -CMAX, max: CMAX, ticks: [-CMAX, 0, CMAX], limits: function () { return [LIM.cargaMax, -LIM.cargaMax]; }, d: 1, signed: true, base: 0 },
    { key: "n_rocas", title: "Rocas en la vista", unit: "", min: 0, max: 12, ticks: [0, 6, 12], limits: function () { return []; }, d: 0, step: true },
    { key: "borde", title: "Margen al borde", unit: "mm", min: BMIN, max: BMAX, ticks: [BMIN, 0, 20, BMAX], limits: function () { return [LIM.bordeMargen]; }, d: 1, base: 0 }
  ];
  var WIN = 300000, PR = 40, PT = 4, AX = 24, GAP = 14;
  function sizeChart() {
    var r = chart.parentNode.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    var cs = getComputedStyle(chart.parentNode);
    cW = Math.max(240, r.width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight));
    cH = Math.max(300, r.height - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom));
    chart.width = Math.round(cW * dpr); chart.height = Math.round(cH * dpr);
    chart.style.width = cW + "px"; chart.style.height = cH + "px";
    cctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawChart();
  }
  new ResizeObserver(sizeChart).observe(chart.parentNode);

  function toneColor(t) { return { stop: colors["--stop"], warn: colors["--warn"], obj: colors["--obj"], out: colors["--out"], off: colors["--off"], idle: colors["--idle"], ok: colors["--ok"] }[t]; }
  function hexA(col, a) {
    var cvs = hexA.c || (hexA.c = document.createElement("canvas").getContext("2d"));
    cvs.fillStyle = "#000"; cvs.fillStyle = col; var v = cvs.fillStyle;
    if (v.charAt(0) === "#") { var n = parseInt(v.slice(1), 16); return "rgba(" + (n >> 16) + "," + (n >> 8 & 255) + "," + (n & 255) + "," + a + ")"; }
    return v;
  }

  function drawChart() {
    if (!cW) return;
    var ctx = cctx, now = Date.now(), t0 = now - WIN, pw = cW - PR;
    var laneH = (cH - AX - PT - GAP * (LANES.length - 1)) / LANES.length;
    ctx.clearRect(0, 0, cW, cH);
    function X(t) { return (t - t0) / WIN * pw; }

    // bandas de estado fuera de lo normal
    sim.segments.forEach(function (sg) {
      if (sg.state === "NORMAL" || sg.state === "CALIBRANDO") return;
      var a = Math.max(sg.t0, t0), b = Math.min(sg.t1 === null ? now : sg.t1, now);
      if (b <= a) return;
      ctx.fillStyle = hexA(toneColor(ST[sg.state].tone), 0.13);
      ctx.fillRect(X(a), PT, Math.max(2, X(b) - X(a)), cH - AX - PT);
    });

    var samples = sim.samples, i0 = samples.length;
    while (i0 > 0 && samples[i0 - 1].t >= t0 - 2000) i0--;

    LANES.forEach(function (L, li) {
      var top = PT + li * (laneH + GAP), bot = top + laneH, inner = laneH - 26, y0 = top + 26;
      function Y(v) { return y0 + inner - (clamp(v, L.min, L.max) - L.min) / (L.max - L.min) * inner; }
      // rejilla y eje
      ctx.font = "500 11px Archivo, system-ui, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
      L.ticks.forEach(function (tv) {
        var y = Y(tv);
        ctx.strokeStyle = colors["--chart-grid"]; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(0, y + .5); ctx.lineTo(pw, y + .5); ctx.stroke();
        ctx.fillStyle = colors["--fg-3"]; ctx.fillText(String(tv), pw + 8, y);
      });
      // límites
      ctx.save(); ctx.setLineDash([5, 4]); ctx.lineWidth = 1.4;
      L.limits().forEach(function (lv) { ctx.strokeStyle = colors["--stop"]; ctx.beginPath(); ctx.moveTo(0, Y(lv) + .5); ctx.lineTo(pw, Y(lv) + .5); ctx.stroke(); });
      if (L.base !== undefined) { ctx.strokeStyle = colors["--accent"]; ctx.globalAlpha = .7; ctx.beginPath(); ctx.moveTo(0, Y(L.base) + .5); ctx.lineTo(pw, Y(L.base) + .5); ctx.stroke(); }
      ctx.restore();

      // título y valor actual
      var cur = samples.length ? samples[samples.length - 1][L.key] : null;
      ctx.textBaseline = "alphabetic"; ctx.textAlign = "left";
      ctx.font = "650 12.5px Archivo, system-ui, sans-serif"; ctx.fillStyle = colors["--fg-2"]; ctx.fillText(L.title, 0, top + 14);
      var tw = ctx.measureText(L.title).width;
      ctx.font = "750 14px Archivo, system-ui, sans-serif"; ctx.fillStyle = colors["--fg"];
      var vs = cur == null ? "sin dato" : (L.signed ? sf(cur, L.d) : f(cur, L.d)) + (L.unit ? " " + L.unit : "");
      ctx.fillText(vs, tw + 12, top + 14);

      // línea por tramos (un null corta la línea) y área bajo cada tramo
      var runs = [], run = null;
      for (var i = i0; i < samples.length; i++) {
        var v = samples[i][L.key];
        if (v == null) { run = null; continue; }
        if (!run) { run = []; runs.push(run); }
        run.push([X(samples[i].t), Y(v)]);
      }
      ctx.lineJoin = "round";
      runs.forEach(function (rn) {
        ctx.beginPath();
        for (var q = 0; q < rn.length; q++) {
          if (q === 0) ctx.moveTo(rn[q][0], rn[q][1]);
          else if (L.step) { ctx.lineTo(rn[q][0], rn[q - 1][1]); ctx.lineTo(rn[q][0], rn[q][1]); }
          else ctx.lineTo(rn[q][0], rn[q][1]);
        }
        ctx.strokeStyle = colors["--chart-line"]; ctx.lineWidth = 2; ctx.stroke();
        ctx.lineTo(rn[rn.length - 1][0], y0 + inner); ctx.lineTo(rn[0][0], y0 + inner); ctx.closePath();
        ctx.fillStyle = hexA(colors["--chart-line"], 0.07); ctx.fill();
      });
      var lastRun = runs.length ? runs[runs.length - 1] : null;
      if (lastRun && cur != null) {
        var lp = lastRun[lastRun.length - 1];
        ctx.fillStyle = colors["--panel"]; ctx.beginPath(); ctx.arc(lp[0], lp[1], 5, 0, 7); ctx.fill();
        ctx.fillStyle = colors["--chart-line"]; ctx.beginPath(); ctx.arc(lp[0], lp[1], 3.2, 0, 7); ctx.fill();
      }
    });

    // eje de tiempo
    ctx.font = "500 11px Archivo, system-ui, sans-serif"; ctx.fillStyle = colors["--fg-3"]; ctx.textBaseline = "alphabetic";
    for (var k = 0; k <= 5; k++) {
      var tt = t0 + k * 60000, xx = X(tt);
      ctx.textAlign = k === 0 ? "left" : k === 5 ? "right" : "center";
      ctx.fillText(k === 5 ? "ahora" : hm(tt), xx, cH - 6);
    }

    // cursor
    if (hoverT !== null && samples.length) {
      var best = null, bd = 1e12;
      for (var j = samples.length - 1; j >= i0; j--) { var dd = Math.abs(samples[j].t - hoverT); if (dd < bd) { bd = dd; best = samples[j]; } }
      if (best) {
        var hx = X(best.t);
        ctx.strokeStyle = colors["--fg-3"]; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(hx + .5, PT); ctx.lineTo(hx + .5, cH - AX); ctx.stroke(); ctx.setLineDash([]);
        LANES.forEach(function (L, li) {
          if (best[L.key] == null) return;
          var top = PT + li * (laneH + GAP), inner = laneH - 26, y0 = top + 26;
          var y = y0 + inner - (clamp(best[L.key], L.min, L.max) - L.min) / (L.max - L.min) * inner;
          ctx.fillStyle = colors["--panel"]; ctx.beginPath(); ctx.arc(hx, y, 5, 0, 7); ctx.fill();
          ctx.fillStyle = colors["--fg"]; ctx.beginPath(); ctx.arc(hx, y, 3.2, 0, 7); ctx.fill();
        });
        showTip(best, hx);
      }
    } else $("tip").hidden = true;
  }

  function showTip(s, hx) {
    var tip = $("tip"); tip.hidden = false;
    tip.innerHTML = "<div><b>" + hms(s.t) + "</b><small>" + ST[s.state].label + "</small></div>" +
      "<div><span>Velocidad</span><b>" + f(s.vel, 1) + " cm/s</b></div>" +
      "<div><span>Carga</span><b>" + (s.carga_lat == null ? "sin dato" : sf(s.carga_lat, 1) + " mm") + "</b></div>" +
      "<div><span>Rocas</span><b>" + s.n_rocas + "</b></div>" +
      "<div><span>Borde</span><b>" + (s.borde == null ? "sin dato" : f(s.borde, 1) + " mm") + "</b></div>";
    var left = hx + 14 + 14; if (left + 170 > cW) left = hx - 14 - 170 + 14;
    tip.style.left = Math.max(6, left) + "px"; tip.style.top = "30px";
  }
  chart.addEventListener("pointermove", function (e) {
    var r = chart.getBoundingClientRect(), x = e.clientX - r.left;
    if (x > cW - PR) { hoverT = null; } else hoverT = Date.now() - WIN + x / (cW - PR) * WIN;
    drawChart();
  });
  chart.addEventListener("pointerleave", function () { hoverT = null; drawChart(); });
  setInterval(drawChart, 1000);

  /* ---------- disponibilidad, línea de tiempo ---------- */
  function updateStats() {
    var S = sim.stats(3600000), now = Date.now(), from = now - 3600000;
    setText($("avPct"), f(S.disponibilidad * 100, 1));
    setText($("avDet"), String(S.detenciones));
    setText($("avStop"), mmss(S.detenidoMs / 1000));
    setText($("avMtbf"), S.mtbfMs === null ? "sin detenciones" : mmss(S.mtbfMs / 1000));
    setText($("avCarga"), String(S.alertasCarga));

    // contadores por estado en la lista
    R.ALERTS.forEach(function (k) { var c = S.veces[k]; setText(mEls[k].querySelector("small"), c + (c === 1 ? " vez" : " veces")); });

    // porcentajes
    var sh = "";
    ORDER.forEach(function (k) {
      if (S.by[k] <= 0) return;
      sh += '<span data-tone="' + ST[k].tone + '"><i></i>' + ST[k].label + " <b>" + f(S.by[k] / S.total * 100, 1) + "%</b></span>";
    });
    if ($("shares").innerHTML !== sh) $("shares").innerHTML = sh;

    // barra
    var h = "";
    sim.segments.forEach(function (sg) {
      var a = Math.max(sg.t0, from), b = Math.min(sg.t1 === null ? now : sg.t1, now);
      if (b <= a) return;
      var l = (a - from) / 3600000 * 100, w = (b - a) / 3600000 * 100;
      var dur = Math.round((b - a) / 1000);
      h += '<i class="seg" data-tone="' + ST[sg.state].tone + '" style="left:' + l.toFixed(3) + "%;width:" + w.toFixed(3) + '%" title="' + ST[sg.state].label + ", " + hm(sg.t0) + ", " + mmss(dur) + '"></i>';
    });
    h += '<i class="now"></i>';
    $("tlBar").innerHTML = h;
    var ax = "";
    for (var k = 0; k <= 6; k++) ax += '<span style="left:' + (k / 6 * 100) + '%">' + (k === 6 ? "ahora" : hm(from + k * 600000)) + "</span>";
    if ($("tlAxis").innerHTML !== ax) $("tlAxis").innerHTML = ax;

    // eventos: tiempos relativos y duración en curso
    document.querySelectorAll("#evBody .rel").forEach(function (el) { setText(el, ago(+el.getAttribute("data-t"))); });
    document.querySelectorAll("#evBody .open").forEach(function (el) { setText(el, "En curso, " + mmss((Date.now() - +el.getAttribute("data-t")) / 1000)); });
  }
  setInterval(updateStats, 1000);

  /* ---------- eventos ---------- */
  var filter = "ALL";
  function renderEvents(freshId) {
    var tb = $("evBody"), html = "", n = 0;
    var counts = { ALL: 0 };
    R.ALERTS.forEach(function (k) { counts[k] = 0; });
    sim.events.forEach(function (ev) { counts.ALL++; if (counts[ev.tipo] !== undefined) counts[ev.tipo]++; });
    document.querySelectorAll("#filters .f").forEach(function (b) { setText(b.querySelector("b"), String(counts[b.getAttribute("data-f")] || 0)); });

    sim.events.forEach(function (ev) {
      if (filter !== "ALL" && ev.tipo !== filter) return;
      if (n++ >= 40) return;
      var open = ev === sim.openEvent;
      html += '<tr data-id="' + ev.id + '"' + (ev.id === freshId ? ' class="fresh"' : "") + ">" +
        '<td><canvas class="thumb" width="192" height="112" data-id="' + ev.id + '" aria-label="Imagen del evento"></canvas></td>' +
        '<td class="when"><b>' + hms(ev.t) + '</b><small class="rel" data-t="' + ev.t + '">' + ago(ev.t) + "</small></td>" +
        '<td><span class="pill" data-tone="' + ST[ev.tipo].tone + '"><i></i>' + ST[ev.tipo].label + "</span></td>" +
        '<td class="detail">' + esc(ev.detalle) + "</td>" +
        '<td class="r mono">' + esc(ev.valor.replace(/\./g, ",")) + "</td>" +
        '<td class="r">' + (open ? '<span class="live open" data-t="' + ev.t + '">En curso</span>' : mmss(ev.dur)) + "</td></tr>";
    });
    if (!html) html = '<tr><td colspan="6"><div class="empty">No hay eventos de este tipo en la última hora.</div></td></tr>';
    tb.innerHTML = html;
    var byId = {}; sim.events.forEach(function (e) { byId[e.id] = e; });
    tb.querySelectorAll("canvas.thumb").forEach(function (cv) {
      var ev = byId[cv.getAttribute("data-id")], c = cv.getContext("2d"), sn = ev.snap;
      if (ev.foto) {
        var im = new Image(); im.onload = function () { R.drawCover(c, im, 192, 112); }; im.src = sim.base + ev.foto; return;
      }
      if (ev.tipo === "SIN_SENAL") {
        c.fillStyle = "#0A131C"; c.fillRect(0, 0, 192, 112);
        c.strokeStyle = "rgba(147,163,184,.18)"; c.lineWidth = 5;
        for (var k = -112; k < 192; k += 16) { c.beginPath(); c.moveTo(k, 112); c.lineTo(k + 112, 0); c.stroke(); }
        return;
      }
      R.drawScene(c, 192, 112, { phase: sn.phase || 0, vel: sn.vel, carga: sn.carga_lat, borde: sn.borde, n: sn.n_rocas, rocks: sn.rocks || [], state: ev.tipo, signal: true, calib: null }, { ui: false });
    });
    updateStats();
  }
  $("filters").addEventListener("click", function (e) {
    var b = e.target.closest("button.f"); if (!b) return;
    filter = b.getAttribute("data-f");
    document.querySelectorAll("#filters .f").forEach(function (x) { x.classList.toggle("on", x === b); });
    renderEvents();
  });
  renderEvents();

  /* ---------- acciones ---------- */
  $("btnCal").addEventListener("click", function () { sim.run("calibrar"); });
  $("btnMute").addEventListener("click", function () { muted = !muted; if (sim.setMuted) sim.setMuted(muted); updateUI(); toast(muted ? "Alarma silenciada hasta que la correa vuelva a la normalidad" : "Alarma activada", "idle"); });
  $("btnCsv").addEventListener("click", function () {
    var rows = [["fecha_hora", "evento", "duracion_s", "medida", "detalle"]];
    sim.events.slice().reverse().forEach(function (ev) {
      rows.push([new Date(ev.t).toISOString(), ST[ev.tipo].label, ev.dur === null ? "" : ev.dur.toFixed(0), ev.valor, ev.detalle]);
    });
    var csv = "﻿" + rows.map(function (r) { return r.map(function (c) { return '"' + String(c).replace(/"/g, '""') + '"'; }).join(";"); }).join("\r\n");
    try {
      var url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
      var a = document.createElement("a"); a.href = url; a.download = "eventos.csv"; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
    } catch (e) {}
    toast("CSV de eventos listo, " + (rows.length - 1) + " filas", "ok");
  });

  /* ---------- panel del simulador ---------- */
  var drawer = $("drawer"), scrim = $("scrim");
  function openDrawer() {
    drawer.hidden = false; scrim.hidden = false;
    requestAnimationFrame(function () { drawer.classList.add("open"); });
    $("btnSim").setAttribute("aria-expanded", "true"); $("drClose").focus();
  }
  function closeDrawer() {
    drawer.classList.remove("open"); $("btnSim").setAttribute("aria-expanded", "false");
    setTimeout(function () { if (!drawer.classList.contains("open")) { drawer.hidden = true; scrim.hidden = true; } }, 260);
    $("btnSim").focus();
  }
  $("btnSim").addEventListener("click", function () { drawer.classList.contains("open") ? closeDrawer() : openDrawer(); });
  $("drClose").addEventListener("click", closeDrawer);
  scrim.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && drawer.classList.contains("open")) closeDrawer(); });
  $("swAuto").addEventListener("change", function (e) { sim.auto = e.target.checked; });
  document.querySelectorAll(".scn button").forEach(function (b) {
    b.addEventListener("click", function () { sim.run(b.getAttribute("data-s")); });
  });
  function bindSlider(id, key, d, unit) {
    var el = $(id);
    el.addEventListener("input", function () {
      var o = {}; o[key] = parseFloat(el.value); sim.setTargets(o);
      sim.auto = false; $("swAuto").checked = false;
      setText($(id + "V"), f(parseFloat(el.value), d) + unit);
    });
  }
  bindSlider("slVel", "vel", 1, " cm/s"); bindSlider("slCarga", "carga_lat", 1, " mm");
  setText($("simHint"), "Límites del clasificador: detenida bajo " + f(LIM.velMin, 1) + " cm/s, carga descentrada a más de " + LIM.cargaMax + " mm del centro, zona de borde de " + LIM.bordeMargen + " mm. Cada estado se confirma si se mantiene unas décimas o unos segundos.");
  function syncSliders() {
    if (!drawer || drawer.hidden) return;
    [["slVel", sim.tg.vel, 1, " cm/s"], ["slCarga", sim.tg.carga_lat, 1, " mm"]].forEach(function (a) {
      var el = $(a[0]); if (document.activeElement === el) return;
      el.value = a[1]; setText($(a[0] + "V"), f(a[1], a[2]) + a[3]);
    });
  }
});
})();
