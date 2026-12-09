// Kirinuki trailer: every element is a pure function of the time t (seconds), so the
// renderer can ask for any frame in any order.  Stage is 1920x1080 CSS px (rendered at 2x).
"use strict";

const ASSETS = "../output/trailer/";
const BEAT = 0.5;
const SONG_LEN = 76;
const $ = (id) => document.getElementById(id);
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const seg = (t, a, b) => clamp((t - a) / (b - a));
const lerp = (a, b, x) => a + (b - a) * x;
const eo3 = (x) => 1 - Math.pow(1 - x, 3);
const eio = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
const eback = (x) => { const c1 = 1.9, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); };
const pulse = (t, at, decay) => (t >= at ? Math.exp(-(t - at) / decay) : 0);
const lastBeat = (t, from) => from + Math.floor((t - from) / BEAT) * BEAT;

let R, FR, MONT, LOGO;
const pending = [];

function show(el, on) { el.style.display = on ? "block" : "none"; }
function box(el, x, y, w, h) {
  el.style.left = x + "px"; el.style.top = y + "px"; el.style.width = w + "px"; el.style.height = h + "px";
}
function setSrc(img, src) {
  if (img.getAttribute("src") !== src) { img.setAttribute("src", src); pending.push(img.decode().catch(() => {})); }
}
function frame(img, name, clipTime) {
  const f = FR[name];
  const i = clamp(Math.round((clipTime - f.start) * 60) + 1, 1, f.count);
  setSrc(img, `${ASSETS}frames/${name}/${String(i).padStart(5, "0")}.jpg`);
}
function corners(el, x, y, w, h, arm, bw, color = "#7fe3ff") {
  box(el, x, y, w, h);
  const s = [["left", "top"], ["right", "top"], ["right", "bottom"], ["left", "bottom"]];
  [...el.children].forEach((c, i) => {
    const [hx, vy] = s[i];
    c.style.left = c.style.right = c.style.top = c.style.bottom = "auto";
    c.style[hx] = -bw / 2 + "px"; c.style[vy] = -bw / 2 + "px";
    c.style.width = arm + "px"; c.style.height = arm + "px";
    c.style.borderWidth = "0"; c.style.borderColor = color;
    c.style["border" + hx[0].toUpperCase() + hx.slice(1) + "Width"] = bw + "px";
    c.style["border" + vy[0].toUpperCase() + vy.slice(1) + "Width"] = bw + "px";
    c.style.borderRadius = "0";
    c.style["border" + vy[0].toUpperCase() + vy.slice(1) + hx[0].toUpperCase() + hx.slice(1) + "Radius"] = bw + "px";
  });
}
function cornersAround(el, x, y, w, h, pad, arm, bw, scale = 1) {
  const cx = x + w / 2, cy = y + h / 2, W = (w + 2 * pad) * scale, H = (h + 2 * pad) * scale;
  corners(el, cx - W / 2, cy - H / 2, W, H, arm, bw);
}

// ------------------------------------------------------------------ background
function background(t) {
  const beatAmp = t >= 14 && t < 70 ? (t >= 30 && t < 40 ? 0.35 : t >= 52 && t < 58 ? 0.26 : 0.18) : 0;
  const bp = t >= 8 ? pulse(t, lastBeat(t, 0), 0.22) * beatAmp : 0;
  const intro = seg(t, 0, 3);
  const a = $("glowA"), b = $("glowB");
  a.style.transform = `translate(${-250 + 260 * Math.sin(t * 0.19)}px, ${-380 + 140 * Math.cos(t * 0.23)}px)`;
  b.style.transform = `translate(${1050 + 220 * Math.cos(t * 0.15)}px, ${180 + 160 * Math.sin(t * 0.21)}px)`;
  a.style.opacity = (0.35 + 0.35 * intro + bp).toFixed(3);
  b.style.opacity = (0.3 + 0.4 * intro + bp).toFixed(3);
  $("grid").style.transform = `translateY(${(t * 24) % 96}px)`;
  $("grid").style.opacity = (0.12 + 0.12 * intro).toFixed(3);
}

// ------------------------------------------------------------------ logo lockup (S1, S10)
let LOCK;
function buildLogo() {
  const svg = $("logoSvg");
  const ns = "http://www.w3.org/2000/svg";
  const [x0, y0, x1, y1] = LOGO.frame_box;
  svg.innerHTML = `<defs><linearGradient id="lg" gradientUnits="userSpaceOnUse" x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}">
    <stop offset="0" stop-color="${LOGO.grad[0]}"/><stop offset="1" stop-color="${LOGO.grad[1]}"/></linearGradient></defs>`;
  const mk = (d, w) => {
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", d); p.setAttribute("pathLength", "1"); p.setAttribute("fill", "none");
    p.setAttribute("stroke", "url(#lg)"); p.setAttribute("stroke-width", w);
    p.setAttribute("stroke-linecap", "round"); p.setAttribute("stroke-linejoin", "round");
    p.setAttribute("stroke-dasharray", "1 1");
    svg.appendChild(p); return p;
  };
  LOGO.framePaths = LOGO.frame.map((d) => mk(d, LOGO.frame_w));
  LOGO.glyphPaths = LOGO.glyph.map((d) => mk(d, LOGO.glyph_w));
  // lockup geometry: logo left, wordmark right, centred as a group
  const lh = 400, lw = lh * 128 / 212;
  $("sLogo").style.display = "block";
  const ww = $("word").getBoundingClientRect().width;
  $("sLogo").style.display = "none";
  const gap = 56, total = lw + gap + ww, left = 960 - total / 2;
  LOCK = { lh, lw, ww, logoCx: left + lw / 2, wordX: left + lw + gap };
}
function drawStroke(p, x) { p.style.strokeDashoffset = (1 - x).toFixed(4); p.style.opacity = x > 0.001 ? 1 : 0; }

function logoScene(t) {
  const intro = t < 8.1, outro = t >= 49.95;
  show($("sLogo"), intro || outro);
  if (!(intro || outro)) return;
  let drawF = (i) => 1, drawG = (i) => 1, m, wordIn, jpIn, tagIn, smallIn, groupScale = 1, groupOp = 1, blur = 0;
  if (intro) {
    drawF = (i) => eo3(seg(t, 0.35 + i * 0.14, 1.25 + i * 0.14));
    drawG = (i) => eio(seg(t, 1.55 + i * 0.4, 2.05 + i * 0.4));
    m = eio(seg(t, 4.0, 5.0));
    wordIn = eo3(seg(t, 4.45, 5.35)); jpIn = seg(t, 5.1, 5.8); tagIn = eo3(seg(t, 5.9, 6.6)); smallIn = 0;
    const out = seg(t, 7.55, 8.05);
    groupScale = 1 + 0.12 * eio(out); groupOp = 1 - out; blur = 14 * out;
  } else {
    m = 1;
    const pop = seg(t, 50, 50.5);
    groupScale = lerp(0.72, 1, eback(pop)); groupOp = seg(t, 49.95, 50.08);
    wordIn = eo3(seg(t, 50.15, 50.8)); jpIn = seg(t, 50.6, 51.2); tagIn = eo3(seg(t, 51.0, 51.6)); smallIn = eo3(seg(t, 51.8, 52.4));
  }
  LOGO.framePaths.forEach((p, i) => drawStroke(p, drawF(i)));
  LOGO.glyphPaths.forEach((p, i) => drawStroke(p, drawG(i)));

  // logo: big and centred, then shrinks into the lockup
  const bigH = 600, h = lerp(bigH, LOCK.lh, m), w = h * 128 / 212;
  const cx = lerp(960, LOCK.logoCx, m), cy = lerp(540, 470, m);
  const s = $("sLogo");
  s.style.transform = `scale(${groupScale})`; s.style.transformOrigin = "960px 520px";
  s.style.opacity = groupOp.toFixed(3); s.style.filter = blur ? `blur(${blur}px)` : "none";
  box($("logo"), cx - w / 2, cy - h / 2, w, h);
  const g = $("logoGlow");
  g.style.left = cx - 450 + "px"; g.style.top = cy - 450 + "px";
  g.style.opacity = (intro ? seg(t, 1.0, 3.2) : 1) * (0.85 + 0.15 * Math.sin(t * 2));

  const word = $("word");
  word.style.left = LOCK.wordX + "px"; word.style.top = 470 - 112 + "px";
  word.style.clipPath = `inset(-20% ${(1 - wordIn) * 100}% -20% 0)`;
  word.style.transform = `translateX(${(1 - wordIn) * -30}px)`;
  const jp = $("wordJp");
  jp.style.left = LOCK.wordX + 8 + "px"; jp.style.top = 470 + 88 + "px"; jp.style.opacity = jpIn;
  const tag = $("tagline");
  tag.style.left = "0"; tag.style.width = "1920px"; tag.style.textAlign = "center";
  tag.style.top = 760 + "px"; tag.style.opacity = tagIn; tag.style.transform = `translateY(${(1 - tagIn) * 30}px)`;
  const sm = $("small");
  sm.textContent = "FREE  ·  MAC & WINDOWS";
  sm.style.left = "0"; sm.style.width = "1920px"; sm.style.textAlign = "center"; sm.style.top = "860px";
  sm.style.opacity = smallIn; sm.style.color = "#8fd8ff";
}

// ------------------------------------------------------------------ S2: your clip -> your Short
function rawScene(t) {
  const on = t >= 7.9 && t < 14.05;
  show($("sRaw"), on);
  if (!on) return;
  const ph = $("rawPhone");
  const H = 880, W = H * 9 / 16, cx = 1350, cy = 540;
  const inn = eback(seg(t, 8.0, 8.45)), out = eio(seg(t, 13.55, 14.0));
  const sc = lerp(0.85, 1, inn) * (1 + 0.02 * pulse(t, 11, 0.15) + 0.015 * pulse(t, 12, 0.15));
  box(ph, cx - W / 2, cy - H / 2, W, H);
  ph.style.transform = `translateX(${-420 * out}px) translateY(${6 * Math.sin(t * 1.3)}px) scale(${sc})`;
  ph.style.opacity = (seg(t, 7.9, 8.1) * (1 - out)).toFixed(3);
  const enh = t >= 11.0;
  frame($("rawImg"), "raw3", t - 3.5);
  frame($("enhImg"), "enh3", t - 3.5);
  $("enhImg").style.opacity = enh ? 1 : 0;
  $("rawChip").textContent = enh ? "KIRINUKI" : "RAW CLIP";
  $("rawChip").style.borderColor = enh ? "#7fe3ff" : "rgba(200,210,230,.5)";
  $("rawChip").style.color = enh ? "#7fe3ff" : "#cfd8e8";

  const cIn = eo3(seg(t, 11.0, 11.4));
  const c = $("rawCorners");
  c.style.opacity = (cIn * (1 - out)).toFixed(3);
  cornersAround(c, cx - W / 2 - 420 * out, cy - H / 2, W, H, 34, 110, 12, lerp(1.25, 1, cIn) * (1 + 0.03 * pulse(t, 12, 0.15)));

  const ta = eo3(seg(t, 8.15, 8.6)) * (1 - seg(t, 10.8, 11.0));
  const tb = eo3(seg(t, 11.0, 11.4)) * (1 - out);
  const sa = eo3(seg(t, 8.4, 8.9)) * (1 - seg(t, 10.8, 11.0));
  const sb = eo3(seg(t, 11.25, 11.7)) * (1 - out);
  [["rawHeadA", ta], ["rawHeadB", tb], ["rawSubA", sa], ["rawSubB", sb]].forEach(([id, v]) => {
    $(id).style.opacity = v.toFixed(3); $(id).style.transform = `translateY(${(1 - v) * 40}px) translateX(${-300 * out}px)`;
  });
}

// ------------------------------------------------------------------ S3-S6: the app
const VW = 1520, VH = 855;
let CAMKEYS, HLKEYS, CAPS;
function rectLerp(a, b, x) { return a.map((v, i) => lerp(v, b[i], x)); }
function keyed(keys, t) {
  if (t <= keys[0][0]) return keys[0][1];
  for (let i = 0; i < keys.length - 1; i++) {
    const [ta, ra] = keys[i], [tb, rb] = keys[i + 1];
    if (t < tb) return rectLerp(ra, rb, eio(seg(t, ta, tb)));
  }
  return keys[keys.length - 1][1];
}
function pad(r, p) { return [r[0] - p, r[1] - p, r[2] + 2 * p, r[3] + 2 * p]; }

function setupApp() {
  const B = R.blue, D = R["render-done"];
  const A = [0, 0, 3960, 2228];
  const clips = pad(B.clips, 70), song = pad(B.song, 70);
  const edit = [B.video[0] - 60, B.video[1] - 100, (B.timeline[0] + B.timeline[2]) - B.video[0] + 140, B.video[3] + 200];
  const wave = pad(B.wavecanvas, 160);
  const plan = [B.planbar[0] - 80, B.planbar[1] - 150, B.planbar[2] + 160, (B.render[1] + B.render[3]) - B.planbar[1] + 300];
  const res = pad(D.result_video, 140), inside = pad(D.result_video, -110);
  CAMKEYS = [[14.0, A], [14.9, A], [15.6, clips], [16.5, clips], [17.1, song], [17.9, song], [18.6, edit], [21.8, edit],
    [22.5, wave], [25.7, wave], [26.4, plan], [28.6, plan], [29.4, res], [30.05, inside]];
  HLKEYS = [[14.9, B.clips], [16.5, B.clips], [16.95, B.song], [17.9, B.song], [18.45, B.video], [21.9, B.video],
    [22.4, B.wavecanvas], [25.9, B.wavecanvas], [26.3, B.planbar], [27.95, B.planbar], [28.2, B.render], [28.55, B.render],
    [28.9, D.result_video]];
  CAPS = [[14.3, 17.9, "01", "Drop in clips + a song"], [18.2, 21.95, "02", "Finds every goal"],
    [22.2, 25.95, "03", "Finds the drop"], [26.2, 29.5, "04", "Cuts it on the beat"]];
  setSrc($("shotA"), ASSETS + "ui/blue.png");
  setSrc($("shotB"), ASSETS + "ui/render-done.png");
}

function appScene(t) {
  const on = t >= 13.95 && t < 30.1;
  show($("sApp"), on);
  if (!on) return;
  const B = R.blue, D = R["render-done"];
  const win = $("win");
  box(win, 200, 72, VW, VH + 40);
  const e = eo3(seg(t, 14.0, 15.1));
  const zoomOut = eio(seg(t, 29.7, 30.08));
  win.style.transform = `perspective(2200px) rotateX(${lerp(28, 0, e)}deg) translateY(${lerp(420, 0, e)}px) scale(${lerp(0.82, 1, e) * (1 + 0.5 * zoomOut)})`;
  win.style.opacity = (seg(t, 13.95, 14.35) * (1 - seg(t, 29.95, 30.1))).toFixed(3);

  const r = keyed(CAMKEYS, t);
  const s = Math.min(VW / r[2], VH / r[3]);
  const tx = VW / 2 - (r[0] + r[2] / 2) * s, ty = VH / 2 - (r[1] + r[3] / 2) * s;
  $("cam").style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
  $("shotB").style.opacity = seg(t, 28.45, 28.8).toFixed(3);
  const px = 1 / s;    // one screen pixel, in screenshot pixels

  // the goal: the real clip plays in the player, the playhead runs, GOAL pops on the beat
  const vOn = t >= 17.8 && t < 22.4;
  [$("ovVideo"), $("ovVideoFlash"), $("ovHead"), $("ovGoal")].forEach((el) => show(el, vOn));
  if (vOn) {
    const ct = t - 13.0;
    box($("ovVideo"), ...B.video); frame($("ovVideo"), "clip1", ct);
    box($("ovVideoFlash"), ...B.video); $("ovVideoFlash").style.opacity = (0.75 * pulse(t, 21.0, 0.12)).toFixed(3);
    const tl = B.timeline;
    box($("ovHead"), tl[0] + tl[2] * clamp(ct / 10) - 3 * px, tl[1], 6 * px, tl[3]);
    const g = $("ovGoal"), gp = seg(t, 21.0, 21.3);
    g.style.fontSize = 30 * px + "px"; g.style.padding = `${6 * px}px ${16 * px}px`; g.style.borderRadius = 10 * px + "px";
    g.style.left = B.video[0] + B.video[2] / 2 + "px"; g.style.top = B.video[1] + B.video[3] * 0.42 + "px";
    g.style.transform = `translate(-50%, -50%) scale(${t >= 21 ? eback(gp) : 0})`;
    g.style.opacity = t >= 21 ? 1 - seg(t, 21.9, 22.2) : 0;
  }

  // the drop: playhead sweeps the waveform, the drop region pulses on the beat
  const wOn = t >= 22.0 && t < 26.4;
  show($("ovWaveHead"), wOn); show($("ovDrop"), wOn);
  if (wOn) {
    const wc = B.wavecanvas, songT = 30 + (t - 25) * 3, xAt = (st) => wc[0] + wc[2] * st / SONG_LEN;
    box($("ovWaveHead"), xAt(songT) - 3 * px, wc[1], 6 * px, wc[3]);
    box($("ovDrop"), xAt(30), wc[1], wc[2] * 10 / SONG_LEN, wc[3]);
    const beatAmp = t >= 25 ? 0.9 * pulse(t, lastBeat(t, 25), 0.16) : 0.25 * pulse(t, lastBeat(t, 22), 0.16);
    $("ovDrop").style.opacity = beatAmp.toFixed(3);
  }

  // the plan: each clip's slot lights up on its beat, then Render is pressed
  const pOn = t >= 26.0 && t < 29.0;
  show($("ovSeg"), pOn && t < 29); show($("ovRipple"), t >= 28.2 && t < 29); show($("ovPress"), t >= 28.2 && t < 28.6);
  if (pOn) {
    const k = Math.floor((t - 26) / BEAT);
    if (k >= 0 && k < MONT.slots.length) {
      const sl = MONT.slots[k], pb = B.planbar;
      box($("ovSeg"), pb[0] + pb[2] * sl.start / MONT.total, pb[1], pb[2] * sl.length / MONT.total, pb[3]);
      $("ovSeg").style.opacity = (0.9 * pulse(t, 26 + k * BEAT, 0.2)).toFixed(3);
    } else $("ovSeg").style.opacity = 0;
    const rb = B.render, rc = [rb[0] + rb[2] / 2, rb[1] + rb[3] / 2];
    box($("ovPress"), ...rb); $("ovPress").style.opacity = (1 - seg(t, 28.25, 28.55)).toFixed(3);
    const rr = 40 + 700 * eo3(seg(t, 28.25, 28.95));
    box($("ovRipple"), rc[0] - rr, rc[1] - rr, 2 * rr, 2 * rr);
    $("ovRipple").style.borderWidth = 8 * px + "px";
    $("ovRipple").style.opacity = (1 - seg(t, 28.25, 28.95)).toFixed(3);
  }
  const resOn = t >= 28.45;
  show($("ovResult"), resOn);
  if (resOn) { box($("ovResult"), ...D.result_video); frame($("ovResult"), "montage", t - 28.491);
    $("ovResult").style.opacity = seg(t, 28.45, 28.8).toFixed(3); }

  // the highlight corners follow the feature being talked about
  const h = keyed(HLKEYS, t), hc = $("ovCorners");
  hc.style.opacity = (seg(t, 14.9, 15.3) * (1 - seg(t, 29.3, 29.6))).toFixed(3);
  const hp = 22 * px;
  corners(hc, h[0] - hp, h[1] - hp, h[2] + 2 * hp, h[3] + 2 * hp, Math.min(54 * px, (h[3] + 2 * hp) / 2.4), 7 * px);

  // caption
  const cap = $("cap");
  let shown = false;
  for (const [a, b, n, text] of CAPS) {
    if (t >= a - 0.05 && t < b + 0.05) {
      const i = eo3(seg(t, a, a + 0.4)), o = seg(t, b - 0.3, b);
      $("capN").textContent = n; $("capT").textContent = text;
      cap.style.left = "140px"; cap.style.top = "838px";
      cap.style.opacity = (i * (1 - o)).toFixed(3);
      cap.style.transform = `translateX(${-50 * (1 - i)}px)`;
      shown = true;
    }
  }
  show(cap, shown);
}

// ------------------------------------------------------------------ S7: the drop
const WORDS = [[30, "EVERY", 0, false], [32, "GOAL", 1, true], [34, "ON", 0, false], [36, "THE", 1, false], [38, "BEAT.", 0, true]];
function dropScene(t) {
  const on = t >= 29.95 && t < 40.08;
  show($("sDrop"), on);
  if (!on) return;
  const mt = t - 28.491;
  frame($("dropImg"), "montage", mt);
  setSrc($("dropBg"), $("dropImg").getAttribute("src"));
  const H = 880, W = 495;
  const enter = eo3(seg(t, 29.95, 30.3));
  const bt = pulse(t, lastBeat(t, 30), 0.1);
  const goal = WORDS.reduce((acc, [g]) => (t >= g ? g : acc), 30);
  const sc = lerp(1.7, 1, enter) * (1 + 0.028 * bt + 0.03 * pulse(t, goal, 0.16));
  const out = eio(seg(t, 39.75, 40.08));
  const ph = $("dropPhone");
  box(ph, 960 - W / 2, 540 - H / 2, W, H);
  ph.style.transform = `translateX(${390 * out}px) scale(${sc})`;
  ph.style.opacity = (1 - out).toFixed(3);
  $("dropBg").style.opacity = (seg(t, 29.95, 30.2) * (1 - out)).toFixed(3);
  const c = $("dropCorners");
  c.style.opacity = (enter * (1 - out)).toFixed(3);
  cornersAround(c, 960 - W / 2 + 390 * out, 540 - H / 2, W, H, 34, 120, 12, sc * (1 + 0.05 * pulse(t, goal, 0.2)));

  ["kin0", "kin1"].forEach((id) => { $(id).style.opacity = 0; });
  for (const [g, word, side, hot] of WORDS) {
    if (t < g || t >= g + 2.0) continue;
    const el = $(side === 0 ? "kin0" : "kin1");
    el.textContent = word; el.className = "kin" + (hot ? " grad" : "");
    const i = seg(t, g, g + 0.24), o = seg(t, g + 1.72, g + 1.97);
    const w = el.offsetWidth;
    const s = lerp(1.45, 1, eback(i)) * (1 - 0.15 * o);
    el.style.top = 540 - 100 + "px";
    el.style.left = (side === 0 ? 640 - w : 1280) + "px";
    el.style.transformOrigin = side === 0 ? "100% 50%" : "0% 50%";
    el.style.transform = `scale(${s}) translateY(${-6 * bt}px)`;
    el.style.opacity = (seg(t, g, g + 0.08) * (1 - o)).toFixed(3);
  }
}

// ------------------------------------------------------------------ S8: text + captions (40-44.3)
// where the text sits in text1.mp4, as fractions of the 1080x1920 frame
const TXT_RECTS = { title: [0.2, 0.155, 0.6, 0.105], goal: [0.25, 0.33, 0.5, 0.058],
  caption: [0.23, 0.672, 0.54, 0.055], mark: [0.055, 0.083, 0.18, 0.034] };
function textScene(t) {
  const on = t >= 39.95 && t < 44.4;
  show($("sText"), on);
  if (!on) return;
  const H = 960, W = 540, cx = 1350, top = 60;
  const inn = eo3(seg(t, 40.0, 40.4)), out = eio(seg(t, 43.95, 44.35));
  const ph = $("txPhone");
  box(ph, cx - W / 2, top, W, H);
  const bt = pulse(t, lastBeat(t, 40), 0.12);
  ph.style.transform = `translateY(${(1 - inn) * 80 + 500 * out}px) scale(${lerp(0.9, 1, inn) * (1 + 0.012 * bt)})`;
  ph.style.opacity = (seg(t, 40.0, 40.2) * (1 - out)).toFixed(3);
  frame($("txImg"), "text1", t - 39.2);

  const ki = eo3(seg(t, 40.1, 40.5)), hi = eo3(seg(t, 40.25, 40.75));
  $("txKick").style.opacity = ki * (1 - out); $("txKick").style.transform = `translateY(${(1 - ki) * 30}px)`;
  $("txHead").style.opacity = hi * (1 - out); $("txHead").style.transform = `translateY(${(1 - hi) * 40}px)`;
  $("txText").style.transform = `translateX(${-200 * out}px)`;
  const at = [40.5, 41.4, 42.2, 42.9];
  at.forEach((a, k) => {
    const b = $("t" + k), i = eo3(seg(t, a, a + 0.4));
    b.style.left = "176px"; b.style.top = 610 + k * 74 + "px";
    b.style.opacity = (i * (1 - out)).toFixed(3);
    b.style.transform = `translateX(${(1 - i) * -40 - 200 * out}px)`;
    b.style.color = t >= a && (k === 3 || t < at[k + 1]) ? "#9be9ff" : "#e6f2ff";
  });
  // corners jump to each piece of text as it is named
  const toPx = (r) => [cx - W / 2 + r[0] * W, top + r[1] * H, r[2] * W, r[3] * H];
  const keys = [[40.5, TXT_RECTS.title], [41.3, TXT_RECTS.title], [41.5, TXT_RECTS.goal], [42.1, TXT_RECTS.goal],
    [42.3, TXT_RECTS.caption], [42.85, TXT_RECTS.caption], [43.05, TXT_RECTS.mark]].map(([k, r]) => [k, toPx(r)]);
  const h = keyed(keys, t), c = $("txCorners");
  c.style.opacity = (seg(t, 40.45, 40.65) * (1 - seg(t, 43.8, 44.0))).toFixed(3);
  corners(c, h[0] - 12, h[1] - 10 + (1 - inn) * 80, h[2] + 24, h[3] + 20, Math.min(30, (h[3] + 20) / 2.2), 6);
}

// ------------------------------------------------------------------ S9: looks (44.3-52)
const LOOK_SRC = ["look-rocket-league", "look-valorant", "look-fortnite", "look-cinematic", "look-vhs", "look-custom"];
function looksScene(t) {
  const on = t >= 44.25 && t < 52.05;
  show($("sLooks"), on);
  if (!on) return;
  const W = 250, H = 444, gap = 38, x0 = 960 - (6 * W + 5 * gap) / 2, top = 330;
  const out = eio(seg(t, 51.6, 52.0));
  const bt = pulse(t, lastBeat(t, 44.5), 0.12);
  const xs = [];
  for (let k = 0; k < 6; k++) {
    const at = 44.3 + k * 0.12, i = eback(seg(t, at, at + 0.45));
    const x = x0 + k * (W + gap); xs.push(x);
    const ph = $("lp" + k), sel = k === 5 ? eo3(seg(t, 47.65, 48.0)) : 0;
    box(ph, x, top, W, H);
    ph.style.borderRadius = "30px";
    ph.style.transform = `translateY(${(1 - i) * 560 + 600 * out}px) scale(${(1 + 0.05 * sel) * (1 + 0.015 * bt)})`;
    ph.style.opacity = (seg(t, at, at + 0.12) * (1 - out)).toFixed(3);
    frame(ph.firstElementChild, LOOK_SRC[k], t - 45.5);
    const n = $("ln" + k);
    n.style.left = x - 40 + "px"; n.style.width = W + 80 + "px"; n.style.top = top + H + 30 + "px";
    n.style.opacity = (seg(t, at + 0.3, at + 0.55) * (1 - out)).toFixed(3);
    n.style.transform = `translateY(${600 * out}px) scale(${1 + 0.12 * sel})`;
  }
  const hi = eo3(seg(t, 46.3, 46.75)), oi = eo3(seg(t, 47.1, 47.55));
  $("lkHead").style.opacity = hi * (1 - out); $("lkHead").style.transform = `translateY(${(1 - hi) * 40 - 120 * out}px)`;
  $("lkOr").style.opacity = oi;
  // the selection hops along the looks on the beat and lands on your own
  const hop = clamp(Math.floor((t - 46.4) / 0.25), 0, 5), prev = Math.max(0, hop - 1);
  const m = eio(seg(t, 46.4 + hop * 0.25, 46.4 + hop * 0.25 + 0.16));
  const sx = lerp(xs[prev], xs[hop], hop === 0 ? 1 : m);
  const sc = 1 + 0.05 * (hop === 5 ? m : 0);
  const c = $("lkCorners");
  c.style.opacity = (seg(t, 46.35, 46.5) * (1 - out)).toFixed(3);
  cornersAround(c, sx, top + 600 * out, W, H, 18, 54, 8, sc * (1 + 0.04 * pulse(t, 48.5, 0.2)));
}

// ------------------------------------------------------------------ S10: preview, platforms, queue (52-58)
let PV_CAM, PV_HL, PV_CAPS;
function setupPreview() {
  const P = R.preview;
  const pv = pad(P.preview_box, 70);
  const row = [P.make[0] - 40, P.platform[1] - 190, P.make[2] + 80, P.platform[3] + 420];
  const queue = pad(P.queue, 110);
  PV_CAM = [[51.9, pad(pv, 300)], [52.5, pv], [53.6, pv], [54.3, row], [56.6, row], [57.2, queue], [58.1, queue]];
  PV_HL = [[52.4, P.preview_video], [53.6, P.preview_video], [54.25, P.plat_shorts], [54.75, P.plat_shorts],
    [55.0, P.plat_tiktok], [55.6, P.plat_tiktok], [55.85, P.plat_reels], [56.6, P.plat_reels], [57.15, P.queue]];
  PV_CAPS = [[52.35, 53.6, "05", "Quick preview, with safe zones"], [54.2, 56.6, "06", "Text clears each app's buttons"],
    [57.0, 57.85, "07", "Queue up the next one"]];
  setSrc($("shotP"), ASSETS + "ui/preview.png");
}
function previewScene(t) {
  const on = t >= 51.9 && t < 58.1;
  show($("sPrev"), on);
  if (!on) return;
  const win = $("win2");
  box(win, 200, 72, VW, VH + 40);
  const e = eo3(seg(t, 51.95, 52.8)), zoomOut = eio(seg(t, 57.7, 58.08));
  win.style.transform = `perspective(2200px) rotateX(${lerp(-24, 0, e)}deg) translateY(${lerp(-380, 0, e)}px) scale(${lerp(0.84, 1, e) * (1 + 0.5 * zoomOut)})`;
  win.style.opacity = (seg(t, 51.9, 52.25) * (1 - seg(t, 57.85, 58.08))).toFixed(3);
  const r = keyed(PV_CAM, t), s = Math.min(VW / r[2], VH / r[3]);
  const pg = R.preview.page, keep = (c, half, size) => (size > 2 * half ? clamp(c, half, size - half) : size / 2);
  const ccx = keep(r[0] + r[2] / 2, VW / (2 * s), pg[2]), ccy = keep(r[1] + r[3] / 2, VH / (2 * s), pg[3]);
  $("cam2").style.transform = `translate(${VW / 2 - ccx * s}px, ${VH / 2 - ccy * s}px) scale(${s})`;
  const px = 1 / s, h = keyed(PV_HL, t), hc = $("pvCorners"), hp = 18 * px;
  hc.style.opacity = (seg(t, 52.4, 52.7) * (1 - seg(t, 57.6, 57.85))).toFixed(3);
  corners(hc, h[0] - hp, h[1] - hp, h[2] + 2 * hp, h[3] + 2 * hp, Math.min(54 * px, (h[3] + 2 * hp) / 2.4), 7 * px);
  const cap = $("cap2");
  let shown = false;
  for (const [a, b, n, text] of PV_CAPS) {
    if (t >= a - 0.05 && t < b + 0.05) {
      const i = eo3(seg(t, a, a + 0.4)), o = seg(t, b - 0.3, b);
      $("capN2").textContent = n; $("capT2").textContent = text;
      cap.style.left = "140px"; cap.style.top = "838px";
      cap.style.opacity = (i * (1 - o)).toFixed(3);
      cap.style.transform = `translateX(${-50 * (1 - i)}px)`;
      shown = true;
    }
  }
  show(cap, shown);
}

// ------------------------------------------------------------------ S11: enhance (written for 40-46, shown at 58-64)
function enhScene(t) { enhAt(t - 18); }
function enhAt(t) {
  const on = t >= 39.95 && t < 46.1;
  show($("sEnh"), on);
  if (!on) return;
  const H = 960, W = 540, cx = 1350;
  const inn = eo3(seg(t, 39.95, 40.35)), out = eio(seg(t, 45.65, 46.05));
  const ph = $("enhPhone");
  box(ph, cx - W / 2, 60, W, H);
  ph.style.transform = `translateX(${-390 * (1 - inn) - 300 * out}px) scale(${lerp(0.94, 1, inn)})`;
  ph.style.opacity = (seg(t, 39.95, 40.15) * (1 - out)).toFixed(3);
  const ct = t - 40 + 4.4;
  frame($("beforeImg"), "raw3", ct); frame($("afterImg"), "enh3", ct);
  const d = 100 * (eio(seg(t, 40.6, 42.3)) - 0.5 * eio(seg(t, 42.6, 43.6)));
  $("afterImg").style.clipPath = `inset(0 ${100 - d}% 0 0)`;
  $("divider").style.left = d + "%";
  $("divider").style.opacity = d > 0.5 && d < 99.5 ? 1 : 0;
  $("lblAfter").style.left = "22px"; $("lblAfter").style.right = "auto";
  $("lblBefore").style.right = "22px"; $("lblBefore").style.left = "auto";
  $("lblAfter").style.opacity = seg(d, 8, 30); $("lblBefore").style.opacity = 1 - seg(d, 70, 92);

  const tx = $("enhText");
  const ki = eo3(seg(t, 40.15, 40.6)), hi = eo3(seg(t, 40.3, 40.8));
  $("enhKick").style.opacity = ki * (1 - out); $("enhKick").style.transform = `translateY(${(1 - ki) * 30}px)`;
  $("enhHead").style.opacity = hi * (1 - out); $("enhHead").style.transform = `translateY(${(1 - hi) * 40}px)`;
  tx.style.transform = `translateX(${-200 * out}px)`;
  [0, 1, 2, 3].forEach((k) => {
    const b = $("b" + k), i = eo3(seg(t, 41.2 + k * 0.5, 41.6 + k * 0.5));
    b.style.left = "176px"; b.style.top = 610 + k * 74 + "px";
    b.style.opacity = (i * (1 - out)).toFixed(3);
    b.style.transform = `translateX(${(1 - i) * -40 - 200 * out}px)`;
  });
}

// ------------------------------------------------------------------ S12: themes, Mac + Windows, updates
function themeScene(t) {
  const on = t >= 63.95 && t < 70.05;
  show($("sThemes"), on);
  if (!on) return;
  const out = eio(seg(t, 69.6, 70.0));
  const cards = [["tc0", "dark", 500, 18, 64.0], ["tc1", "light", 1420, -18, 64.5], ["tc2", "blue", 960, 0, 65.0]];
  const W = 760, H = 475;
  for (const [id, theme, cx, rot, at] of cards) {
    const el = $(id), i = eback(seg(t, at, at + 0.5));
    box(el, cx - W / 2, 640 - H / 2 + 60, W, H);
    el.style.backgroundImage = `url(${ASSETS}ui/${theme}.png)`;
    el.style.zIndex = theme === "blue" ? 3 : 1;
    const sc = (theme === "blue" ? 1.12 : 0.96) * (1 + 0.02 * pulse(t, lastBeat(t, 64), 0.12));
    el.style.transform = `perspective(2000px) translateY(${(1 - i) * 620 + 200 * out}px) rotateY(${rot}deg) scale(${sc})`;
    el.style.opacity = (seg(t, at, at + 0.15) * (1 - out)).toFixed(3);
  }
  const hi = eo3(seg(t, 64.2, 64.7)), si = eo3(seg(t, 65.4, 65.9));
  $("thHead").style.opacity = hi * (1 - out); $("thHead").style.transform = `translateY(${(1 - hi) * 40}px)`;
  $("thSub").style.opacity = si * (1 - out); $("thSub").style.transform = `translateY(${(1 - si) * 30}px)`;
  // "And it updates itself": the app's own update button pops in
  const u = R.blue.update, k = 0.82, pill = $("thPill"), pi = seg(t, 66.1, 66.55);
  box(pill, 960 - u[2] * k / 2, 292, u[2] * k, u[3] * k);
  pill.style.backgroundImage = `url(${ASSETS}ui/blue.png)`;
  pill.style.backgroundSize = `${R.blue.page[2] * k}px auto`;
  pill.style.backgroundPosition = `${-u[0] * k}px ${-u[1] * k}px`;
  pill.style.opacity = (seg(t, 66.1, 66.2) * (1 - out)).toFixed(3);
  pill.style.transform = `scale(${(t >= 66.1 ? eback(pi) : 0) * (1 + 0.05 * pulse(t, lastBeat(t, 66.5), 0.14))})`;
}

// ------------------------------------------------------------------ frame
function renderAt(t) {
  pending.length = 0;
  background(t);
  // the logo scene was written for a 56 s cut: its outro (50-56) now plays at 70-76
  logoScene(t < 8.2 ? t : t >= 69 ? t - 20 : 30);
  rawScene(t); appScene(t); dropScene(t); textScene(t); looksScene(t); previewScene(t); enhScene(t); themeScene(t);
  const flash = 0.55 * pulse(t, 11.0, 0.18) + 0.3 * pulse(t, 12.0, 0.15) + 0.85 * pulse(t, 30.0, 0.2)
    + [32, 34, 36, 38].reduce((a, g) => a + 0.45 * pulse(t, g, 0.13), 0) + 0.3 * pulse(t, 40.0, 0.15)
    + 0.25 * pulse(t, 44.3, 0.15) + 0.3 * pulse(t, 48.5, 0.14) + 0.4 * pulse(t, 52.0, 0.2) + 0.3 * pulse(t, 58.0, 0.15)
    + 0.2 * pulse(t, 64.0, 0.15) + 0.9 * pulse(t, 70.0, 0.3) + 0.25 * pulse(t, 14.0, 0.2);
  $("flash").style.opacity = clamp(flash).toFixed(3);
  $("fade").style.opacity = (seg(t, 0, 0.0001) < 1 ? 1 - seg(t, 0, 0.6) : 0) + eio(seg(t, 74.6, 76.0));
  return Promise.all(pending.splice(0));
}

async function init() {
  const get = (p) => fetch(ASSETS + p).then((r) => r.json());
  [R, FR, MONT, LOGO] = await Promise.all([get("ui/rects.json"), get("frames/index.json"), get("montage.json"), get("logo.json")]);
  await document.fonts.ready;
  buildLogo();
  setupApp();
  setupPreview();
  await Promise.all(pending.splice(0));
  for (const th of ["dark", "light", "blue"]) { const im = new Image(); im.src = `${ASSETS}ui/${th}.png`; await im.decode(); }
  window.renderAt = renderAt;
  window.TRAILER_READY = true;
  const q = new URLSearchParams(location.search);
  if (q.has("t")) await renderAt(parseFloat(q.get("t")));
}
init();
