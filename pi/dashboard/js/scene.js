/* RockU: dibujo de la correa vista desde arriba (cámara cenital).
   Mismo dibujo para la vista en vivo y para las miniaturas de evidencia.
   La correa corre de arriba hacia abajo de la imagen; x lateral en mm desde el centro
   (positivo a la derecha), y longitudinal en mm (positivo en el sentido de avance).
   Escala: entran LIM.vista mm de correa a lo alto y al menos LIM.ancho mm a lo ancho (la
   correa de 80 mm, sus laterales de MDF y fondo blanco mate a los dos lados). */
(function (g) {
  "use strict";
  var R = g.RockU, LIM = R.LIM;
  var GAPS = [38, 62, 47, 69, 41, 68];             // separación entre marcas (mm), periodo 325 = LIM.periodo
  var BARS = [], acc = 0;
  GAPS.forEach(function (gp) { BARS.push(acc); acc += gp; });

  var BLUE_HI = "#4C9AF7", WARN = "#F5B031", OUT = "#E8366F", INK = "#0E1A25";

  function rng(seed) { var s = Math.floor(Math.abs(seed) * 1000) % 2147483646 + 7; return function () { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; }; }

  /* roca facetada e irregular: anillo exterior, anillo interior y centro */
  function rockPath(seed, w, h) {
    var r = rng(seed), out = [], inn = [], n = 9;
    for (var i = 0; i < n; i++) {
      var an = (i / n) * Math.PI * 2 + r() * 0.35;
      var k = 0.72 + r() * 0.28;
      out.push([Math.cos(an) * w / 2 * k, Math.sin(an) * h / 2 * k]);
      var an2 = ((i + 0.5) / n) * Math.PI * 2 + r() * 0.3;
      var k2 = 0.3 + r() * 0.22;
      inn.push([Math.cos(an2) * w / 2 * k2, Math.sin(an2) * h / 2 * k2]);
    }
    return { out: out, inn: inn, c: [(r() - 0.5) * w * 0.1, (r() - 0.5) * h * 0.1], r: r };
  }

  function facet(ctx, pts, L) {
    var gg = Math.round(26 + L * 58);
    ctx.fillStyle = "rgb(" + gg + "," + (gg + 4) + "," + (gg + 10) + ")";
    ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
    for (var i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.closePath(); ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,.05)"; ctx.lineWidth = 1; ctx.stroke();
  }

  function drawRock(ctx, X, Y, s, rock) {
    var p = rockPath(rock.seed, rock.w * s, rock.h * s), n = p.out.length, half = rock.w * s * 0.5;
    ctx.save();
    ctx.translate(X(rock.x), Y(rock.y));
    ctx.fillStyle = "rgba(14,26,37,.28)";
    ctx.beginPath(); ctx.ellipse(1.5 * s, 2.5 * s, rock.w * s * 0.48, rock.h * s * 0.46, 0, 0, 7); ctx.fill();
    function lum(pt, jit) { var v = (-pt[0] * 0.6 - pt[1] * 0.8) / half; return Math.max(0, Math.min(1, 0.45 + v * 0.45 + jit)); }
    for (var i = 0; i < n; i++) {
      var o1 = p.out[i], o2 = p.out[(i + 1) % n], i0 = p.inn[i], ip = p.inn[(i + n - 1) % n];
      var j1 = (p.r() - 0.5) * 0.28, j2 = (p.r() - 0.5) * 0.28, j3 = (p.r() - 0.5) * 0.2;
      facet(ctx, [o1, o2, i0], lum([(o1[0] + o2[0] + i0[0]) / 3, (o1[1] + o2[1] + i0[1]) / 3], j1));
      facet(ctx, [o1, i0, ip], lum([(o1[0] + i0[0] + ip[0]) / 3, (o1[1] + i0[1] + ip[1]) / 3], j2));
      facet(ctx, [ip, i0, p.c], lum([(ip[0] + i0[0]) / 2, (ip[1] + i0[1]) / 2], j3 + 0.06));
    }
    ctx.restore();
  }

  function corners(ctx, x, y, w, h, len, lw, color) {
    ctx.strokeStyle = color; ctx.lineWidth = lw; ctx.lineCap = "round"; ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(x, y + len); ctx.lineTo(x, y); ctx.lineTo(x + len, y);
    ctx.moveTo(x + w - len, y); ctx.lineTo(x + w, y); ctx.lineTo(x + w, y + len);
    ctx.moveTo(x + w, y + h - len); ctx.lineTo(x + w, y + h); ctx.lineTo(x + w - len, y + h);
    ctx.moveTo(x + len, y + h); ctx.lineTo(x, y + h); ctx.lineTo(x, y + h - len);
    ctx.stroke();
  }

  function label(ctx, txt, x, y, bg, fg, align) {
    ctx.font = "650 11.5px Archivo, system-ui, sans-serif"; ctx.textBaseline = "middle";
    var w = ctx.measureText(txt).width + 14, h = 20, x0 = align === "right" ? x - w : align === "left" ? x : x - w / 2;
    ctx.fillStyle = bg; roundRect(ctx, x0, y - h / 2, w, h, 6); ctx.fill();
    ctx.fillStyle = fg; ctx.textAlign = "left"; ctx.fillText(txt, x0 + 7, y + 0.5);
  }

  function fmt(v) { var r = Math.round(v * 10) / 10; return (r < 0 ? "-" : "+") + Math.abs(r).toFixed(1).replace(".", ","); }

  /* st: {phase, vel, carga, borde, n, rocks[], state, signal, calib, luz}
     o:  {ui:boolean, t:ms, overlayOnly:boolean} */
  function drawScene(ctx, W, H, st, o) {
    o = o || {};
    var ui = o.ui !== false, ov = !!o.overlayOnly;
    var M = LIM.medio, Z = LIM.bordeMargen;
    var s = Math.min(H / LIM.vista, W / LIM.ancho);
    var cx = W / 2, cy = H / 2;
    function X(x) { return cx + x * s; }
    function Y(y) { return cy + y * s; }
    var T = o.t || 0, rocks = st.rocks || [];
    var bl = X(-M), br = X(M);

    if (!ov) {
      // fondo fuera de la correa: blanco mate (cartulina), sin rayas
      ctx.fillStyle = "#F4F4F1"; ctx.fillRect(0, 0, W, H);

      // laterales de MDF: franja delgada oscura pegada por fuera de cada borde
      var lat = LIM.lateral * s;
      if (lat > 0) {
        ctx.fillStyle = "#3B2F26";
        ctx.fillRect(bl - lat, 0, lat, H); ctx.fillRect(br, 0, lat, H);
        ctx.fillStyle = "rgba(255,255,255,.10)";
        ctx.fillRect(bl - lat, 0, Math.max(1, 0.5 * s), H); ctx.fillRect(br + lat - Math.max(1, 0.5 * s), 0, Math.max(1, 0.5 * s), H);
      }

      // sombra suave bajo los laterales y cuerpo de la correa (foamy blanco)
      ctx.fillStyle = "rgba(14,26,37,.10)";
      ctx.fillRect(bl - lat - 1.5 * s, 0, 1.5 * s, H); ctx.fillRect(br + lat, 0, 1.5 * s, H);
      ctx.fillStyle = "#FFFFFF"; ctx.fillRect(bl, 0, br - bl, H);
      ctx.fillStyle = "rgba(14,26,37,.12)";
      ctx.fillRect(bl, 0, Math.max(1, 0.5 * s), H); ctx.fillRect(br - Math.max(1, 0.5 * s), 0, Math.max(1, 0.5 * s), H);

      // zona de borde: franja de borde_margen mm hacia adentro desde cada borde
      [[bl, X(-M + Z)], [X(M - Z), br]].forEach(function (z) {
        ctx.save();
        ctx.fillStyle = "rgba(0,114,239,.09)"; ctx.fillRect(z[0], 0, z[1] - z[0], H);
        ctx.beginPath(); ctx.rect(z[0], 0, z[1] - z[0], H); ctx.clip();
        ctx.strokeStyle = "rgba(0,114,239,.16)"; ctx.lineWidth = 1;
        for (var k = -W; k < H + W; k += 7) { ctx.beginPath(); ctx.moveTo(z[0], k); ctx.lineTo(z[1], k - (z[1] - z[0])); ctx.stroke(); }
        ctx.restore();
      });

      // líneas de referencia: LIM.lineaW mm de ancho, centradas en ±LIM.lineaC
      ctx.fillStyle = INK;
      var lw = LIM.lineaW * s;
      ctx.fillRect(X(-LIM.lineaC) - lw / 2, 0, lw, H);
      ctx.fillRect(X(LIM.lineaC) - lw / 2, 0, lw, H);

      // marcas transversales: cinta negra que cruza el ancho entre las líneas, avanzan con la correa
      ctx.fillStyle = "rgba(14,26,37,.92)";
      var P = LIM.periodo, mh = LIM.marcaW * s;
      for (var n = -1; n <= 1; n++) {
        for (var i = 0; i < BARS.length; i++) {
          var ym = ((BARS[i] + st.phase) % P) - P / 2 + P * n;
          var py = Y(ym);
          if (py < -10 || py > H + 10) continue;
          ctx.fillRect(X(-LIM.lineaC), py - mh / 2, 2 * LIM.lineaC * s, mh);
        }
      }

      // rocas
      rocks.forEach(function (r) { drawRock(ctx, X, Y, s, r); });

      // visor sobre rocas en la zona de borde o fuera de la correa
      rocks.forEach(function (r) {
        if (Math.abs(r.y) > LIM.vista / 2 + 10) return;
        var fuera = R.rockFuera(r), enBorde = !fuera && R.rockBorde(r) < Z;
        if (!fuera && !enBorde) return;
        var pad = 6 * s, bw = r.w * s + pad * 2, bh = r.h * s + pad * 2;
        var pulse = ui ? 0.75 + 0.25 * Math.sin(T / 260) : 1;
        ctx.globalAlpha = pulse;
        corners(ctx, X(r.x) - bw / 2, Y(r.y) - bh / 2, bw, bh, Math.max(4, 7 * s), Math.max(1.6, 2.2 * s * (ui ? 0.8 : 1)), fuera ? OUT : BLUE_HI);
        ctx.globalAlpha = 1;
      });
    }

    // centro de la correa y centroide de la carga
    if (!ov && st.signal !== false) {
      ctx.save();
      ctx.setLineDash([5, 5]); ctx.lineWidth = 1.2; ctx.strokeStyle = "rgba(14,26,37,.45)";
      ctx.beginPath(); ctx.moveTo(cx + .5, 0); ctx.lineTo(cx + .5, H); ctx.stroke();
      if (st.carga !== null && st.carga !== undefined) {
        var bad = Math.abs(st.carga) > LIM.cargaMax, ccol = bad ? "#B87400" : "#0072EF";
        var xc = X(st.carga);
        ctx.setLineDash([]); ctx.lineWidth = ui ? 2 : 1.4; ctx.strokeStyle = ccol;
        ctx.beginPath(); ctx.moveTo(xc, 0); ctx.lineTo(xc, H); ctx.stroke();
        var dy = ui ? 44 : H / 2, dr = ui ? 7 : 4;
        ctx.fillStyle = ccol;
        ctx.beginPath(); ctx.moveTo(xc, dy - dr); ctx.lineTo(xc + dr, dy); ctx.lineTo(xc, dy + dr); ctx.lineTo(xc - dr, dy); ctx.closePath(); ctx.fill();
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.stroke();
        if (ui) {
          var right = st.carga >= 0;
          label(ctx, "Carga " + fmt(st.carga) + " mm", xc + (right ? 12 : -12), dy, bad ? WARN : "#0072EF", bad ? INK : "#fff", right ? "left" : "right");
        }
      }
      if (ui) label(ctx, "Centro", cx, H - 52, "rgba(14,26,37,.78)", "#E8EEF6", "center");
      ctx.restore();
    }

    if (!ui) {
      if (st.state === "DETENIDA") { ctx.fillStyle = "rgba(214,52,42,.16)"; ctx.fillRect(0, 0, W, H); }
      return;
    }

    if (!ov) {
      // regla en mm a lo ancho de la correa, con el límite de la carga
      var ry = H - 24;
      ctx.strokeStyle = "rgba(14,26,37,.55)"; ctx.fillStyle = "rgba(14,26,37,.75)"; ctx.lineWidth = 1;
      ctx.font = "550 10.5px Archivo, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
      ctx.beginPath(); ctx.moveTo(bl, ry); ctx.lineTo(br, ry);
      var mx = Math.floor(M / 5) * 5;
      for (var mm = -mx; mm <= mx; mm += 5) { var long = mm % 20 === 0; ctx.moveTo(X(mm), ry); ctx.lineTo(X(mm), ry - (long ? 8 : 4)); }
      ctx.stroke();
      [-2, -1, 0, 1, 2].forEach(function (k) { var v = k * 20; if (Math.abs(v) <= M) ctx.fillText(String(v), X(v), ry + 13); });
      ctx.strokeStyle = "#B87400"; ctx.lineWidth = 2;
      [-LIM.cargaMax, LIM.cargaMax].forEach(function (v) { ctx.beginPath(); ctx.moveTo(X(v), ry - 9); ctx.lineTo(X(v), ry + 3); ctx.stroke(); });
      // rótulos de la zona de borde y del fondo
      if (W > 420) {
        ctx.fillStyle = "rgba(0,87,184,.85)"; ctx.font = "600 10.5px Archivo, system-ui, sans-serif";
        ctx.save(); ctx.translate(X(M - Z / 2), H / 2); ctx.rotate(Math.PI / 2); ctx.fillText("Zona de borde " + Z + " mm", 0, 3.5); ctx.restore();
        ctx.save(); ctx.translate(X(-M + Z / 2), H / 2); ctx.rotate(-Math.PI / 2); ctx.fillText("Zona de borde " + Z + " mm", 0, 3.5); ctx.restore();
      }
    }

    // poca luz: la escena sintética se oscurece en proporción (la imagen real ya viene oscura)
    if (!ov && st.luz !== null && st.luz !== undefined && st.luz < 0.9) {
      ctx.fillStyle = "rgba(5,10,16," + Math.min(0.7, (1 - st.luz) * 0.9).toFixed(3) + ")"; ctx.fillRect(0, 0, W, H);
    }

    // esquinas de visor del campo de cámara
    corners(ctx, 12, 12, W - 24, H - 24, 18, 1.6, "rgba(14,26,37,.30)");

    // velo según estado
    if (st.state === "DETENIDA") {
      ctx.fillStyle = "rgba(214,52,42,.10)"; ctx.fillRect(0, 0, W, H);
    }
    if (st.state === "CALIBRANDO" && st.calib !== null && st.calib !== undefined) {
      var px = 12 + (W - 24) * st.calib;
      var lg = ctx.createLinearGradient(px - 60, 0, px, 0);
      lg.addColorStop(0, "rgba(0,114,239,0)"); lg.addColorStop(1, "rgba(0,114,239,.30)");
      ctx.fillStyle = lg; ctx.fillRect(px - 60, 12, 60, H - 24);
      ctx.fillStyle = "#0072EF"; ctx.fillRect(px - 1, 12, 2, H - 24);
    }
    if (st.signal === false) {
      ctx.fillStyle = "rgba(10,19,28,.90)"; ctx.fillRect(0, 0, W, H);
      ctx.strokeStyle = "rgba(147,163,184,.10)"; ctx.lineWidth = 6;
      for (var k2 = -H; k2 < W; k2 += 22) { ctx.beginPath(); ctx.moveTo(k2, H); ctx.lineTo(k2 + H, 0); ctx.stroke(); }
      ctx.fillStyle = "#E8EEF6"; ctx.font = "700 20px Archivo, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("Sin imagen del teléfono", W / 2, H / 2 - 8);
      ctx.fillStyle = "#93A3B8"; ctx.font = "500 13px Archivo, system-ui, sans-serif";
      ctx.fillText("Reintentando conexión con CorreaCam", W / 2, H / 2 + 16);
    }
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  function drawCover(ctx, img, W, H) {
    var iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
    if (!iw || !ih) return;
    var k = Math.max(W / iw, H / ih), w = iw * k, h = ih * k;
    ctx.drawImage(img, (W - w) / 2, (H - h) / 2, w, h);
  }

  g.RockU.drawScene = drawScene;
  g.RockU.drawCover = drawCover;
})(window);
