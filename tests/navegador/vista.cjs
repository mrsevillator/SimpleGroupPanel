// Prueba del contrato «11. La historia de un jugador, de un vistazo» (V1 a V20; V19 va en historia_peso.cjs).
// Datos: tests/navegador/vista-datos.cjs (tres días y tres runs de Ana, con sitios a distancias redondas).
"use strict";
const { bench, deferred, ANA, BERTO, CARLA, copy } = require("./banco.cjs");
const V = require("./vista-datos.cjs");
const { at, NOW, WORLD, EVA, XSS, WOLVES, NAMELESS, A, B, C, B2, D, E, F, G, KILLED, EVENTS, TRACK, DAYS, RUNS, DAY, RUN, place, move, away, respond } = V;

const MAP_KEY = "GET /api/servers/nexo-1/map";
const ROUTE = "/api/servers/nexo-1/players/" + ANA + "/history";
const ROUTE_B = "/api/servers/nexo-1/players/" + BERTO + "/history";
const HKEY = "GET " + ROUTE;
const HKEY_B = "GET " + ROUTE_B;
const TZ = "Europe/Madrid";
const PLAYER = ".marker.player";
const MENU_HISTORY = '#player-menu [data-player-action="history"]';

const panelMap = ({ recorded }) => {
  const m = copy(recorded);
  m.players = [
    { ...m.players[0], steam64: ANA, name: "Ana", x: 5200, z: 6400 },
    { uid: "u-beto", steam64: BERTO, name: "Beto", x: 8800, z: 5200, event: "disconnected", age_seconds: 100, online: null, group_id: null },
  ];
  return m;
};

// ---- utilidades ---------------------------------------------------------------------------------
const norm = (s) => String(s == null ? "" : s).replace(/\s+/g, " ").trim();
const pad2 = (n) => String(n).padStart(2, "0");
async function tick(p, ms = 80) { await p.page.clock.runFor(ms); await p.page.waitForTimeout(12); }
const text = (p, sel) => p.page.locator(sel).first().innerText();
const qs = (call) => new URLSearchParams(call.search);
const routeCalls = (p, route = ROUTE) => p.calls.filter((c) => c.method === "GET" && c.path === route);
async function waitRoute(p, from, test, route = ROUTE, ms = 8000) {
  let found = null;
  const ok = await p.until(async () => { found = routeCalls(p, route).slice(from).find((c) => test(qs(c), c)) || null; return !!found; }, ms);
  return ok ? found : null;
}
// La maqueta pinta en la zona del navegador (Europe/Madrid, UTC+1 en diciembre): la hora local de un epoch es la del epoch + 1 h.
const mad = (sec) => new Date((sec + 3600) * 1000);
function hasDate(txt, sec) {
  const d = mad(sec), day = d.getUTCDate(), month = d.getUTCMonth() + 1;
  const names = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  const full = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
  const dmy = new RegExp(`\\b0?${day}[/.-]0?${month}\\b`);
  const mname = new RegExp(`\\b0?${day}\\s*(?:de\\s+)?(?:${names[month - 1]}|${full[month - 1]})`, "i");
  return dmy.test(txt) || mname.test(txt);
}
const hasTime = (txt, h, m) => txt.includes(pad2(h) + ":" + pad2(m)) || txt.includes(h + ":" + pad2(m));
const hasTimeAt = (txt, sec) => { const d = mad(sec); return hasTime(txt, d.getUTCHours(), d.getUTCMinutes()); };
function hasDur(txt, sec) {
  const m = Math.round(Math.max(0, sec) / 60);
  const alts = [];
  if (m < 60) alts.push(m + " min");
  else { const h = Math.floor(m / 60), mm = m % 60; alts.push(h + " h" + (mm ? " " + mm + " min" : "")); }
  const re = new RegExp(alts.map((a) => a.replace(/ /g, "\\s+")).join("|"));
  return re.test(txt);
}
function hasDist(txt, m) {
  if (m < 1000) return new RegExp("\\b" + Math.round(m) + "\\s*m\\b").test(txt);
  const km1 = (Math.round(m / 100) / 10).toString().replace(".", "[.,]");
  const plain = String(Math.round(m)).replace(/\B(?=(\d{3})+(?!\d))/g, "[.\\s]?");
  return new RegExp("\\b" + km1 + "\\s*km\\b").test(txt) || new RegExp("\\b" + plain + "\\s*m\\b").test(txt);
}
const accessName = async (loc) => norm(await loc.evaluate((el) => el.getAttribute("aria-label") || el.innerText)).toLowerCase();
const sumPlayable = (b) => (b.steps || []).filter((s) => s.kind !== "away").reduce((a, s) => a + Math.max(0, s.until - s.since), 0);
function timeAtOffset(b, off) {
  const steps = (b.steps || []).filter((s) => s.kind !== "away");
  let acc = 0;
  for (const s of steps) {
    const d = Math.max(0, s.until - s.since);
    if (off <= acc + d + 1e-9) return s.since + Math.max(0, Math.min(d, off - acc));
    acc += d;
  }
  return steps.length ? steps[steps.length - 1].until : b.since;
}
function offsetAtTime(b, t) {
  let acc = 0;
  for (const s of (b.steps || []).filter((x) => x.kind !== "away")) {
    const d = Math.max(0, s.until - s.since);
    if (t <= s.until + 1e-9) return acc + Math.max(0, Math.min(d, t - s.since));
    acc += d;
  }
  return acc;
}

async function openVista(open, { responder, overrides, map, width, height, touch, init, perms } = {}) {
  const r = responder || respond(overrides || {});
  const p = await open({ width, height, touch, clock: true, init, perms, answers: { [MAP_KEY]: map || panelMap, [HKEY]: r, [HKEY_B]: r } });
  await p.tab("map");
  await p.page.waitForSelector(PLAYER, { state: "attached" });
  await tick(p, 120);
  return p;
}
async function enter(p, name = "Ana", touch = false) {
  const marker = p.page.locator(`.marker.player[aria-label^="${name} "]`);
  if (touch) await marker.tap(); else await marker.click();
  const hist = p.page.locator(MENU_HISTORY);
  if (touch) await hist.tap(); else await hist.click();
  await p.page.waitForSelector("#map-history:not([hidden])");
  await tick(p, 120);
}
async function ready(p) {
  // Espera a que no haya ninguna petición de historia en vuelo y a que el panel lleve un momento estable pintado
  // (con TARDE=400 la respuesta tarda y lo anterior sigue a la vista mientras llega).
  let stable = 0;
  await p.until(async () => {
    if (routeCalls(p).some((c) => !c.done)) { stable = 0; return false; }
    const ok = await p.page.evaluate(() => {
      const steps = document.querySelectorAll("#history-steps > li[data-step]").length;
      const st = document.querySelector("#history-status");
      const msg = st && !st.hidden ? st.textContent.trim() : "";
      return steps > 0 || (!!msg && !/^cargando/i.test(msg));
    });
    if (!ok) { stable = 0; return false; }
    stable++;
    return stable >= 8;
  }, 20000);
  await tick(p, 150);
}
// El evento elegido en la lista: qué dice y si se ve entero, sin nada encima.
const chosenRow = (p) => p.page.evaluate(() => {
  const row = document.querySelector('#history-events .history-event[aria-current="true"]');
  if (!row) return { text: "", seen: false };
  const r = row.getBoundingClientRect(), over = (y) => row.contains(document.elementFromPoint(r.left + r.width / 2, y));
  return { text: row.innerText.replace(/\s+/g, " ").trim(), seen: over(r.top + 4) && over(r.bottom - 4), top: Math.round(r.top), bottom: Math.round(r.bottom) };
});
const inSight = (p, selector) => p.page.evaluate((selector) => {
  const node = document.querySelector(selector), r = node.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return !!r.width && node.contains(hit);
}, selector);
const setBar = (p, value) => p.page.locator("#history-time").evaluate((r, v) => { r.value = String(v); for (const type of ["input", "change"]) r.dispatchEvent(new Event(type, { bubbles: true })); }, value);
const stepBtn = (p, i) => p.page.locator(`#history-steps li[data-step="${i}"] > button.history-step`);
const stepText = async (p, i) => norm(await p.page.locator(`#history-steps li[data-step="${i}"] > button.history-step`).innerText());
async function stopCenters(p) {
  return p.page.evaluate(() => {
    const stage = document.querySelector("#map-stage").getBoundingClientRect();
    const out = {};
    for (const b of document.querySelectorAll("#history-stops .history-stop")) {
      const r = b.getBoundingClientRect();
      out[b.dataset.step] = { x: r.left + r.width / 2 - stage.left, y: r.top + r.height / 2 - stage.top, w: r.width, h: r.height, cx: r.left + r.width / 2, cy: r.top + r.height / 2 };
    }
    return out;
  });
}
function affineFrom(c) {
  const a0 = c["0"], d = c["8"], f = c["12"];
  if (!a0 || !d || !f) return null;
  const sx = (d.x - a0.x) / 6000, sy = (f.y - a0.y) / 6000;
  const ox = a0.x - 3000 * sx, oy = a0.y - 3000 * sy;
  const fn = (x, z) => ({ x: ox + x * sx, y: oy + z * sy, s: sx });
  return fn;
}
async function sampleCanvas(p, selector, x, y, r = 4) {
  return p.page.evaluate(({ selector, x, y, r }) => {
    const c = document.querySelector(selector);
    if (!c || c.hidden) return false;
    const sx = c.width / c.clientWidth, sy = c.height / c.clientHeight;
    const px = Math.round(x * sx), py = Math.round(y * sy), rr = Math.round(r * Math.max(sx, sy));
    const x0 = Math.max(0, px - rr), y0 = Math.max(0, py - rr);
    const x1 = Math.min(c.width, px + rr + 1), y1 = Math.min(c.height, py + rr + 1);
    if (x1 <= x0 || y1 <= y0) return false;
    const data = c.getContext("2d").getImageData(x0, y0, x1 - x0, y1 - y0).data;
    for (let i = 3; i < data.length; i += 4) if (data[i] > 24) return true;
    return false;
  }, { selector, x, y, r });
}
async function markCount(p) {
  return p.page.evaluate(() => Array.from(document.querySelectorAll(".history-mark")).reduce((a, b) => a + Number(b.dataset.cluster || 1), 0));
}
async function linkCount(p, step, re) {
  return p.page.evaluate(({ step, src, flags }) => {
    const rx = new RegExp(src, flags);
    const li = document.querySelector('#history-steps li[data-step="' + step + '"]');
    if (!li) return 0;
    return Array.from(li.querySelectorAll("a[href], button")).filter((n) => !n.classList.contains("history-step") && !n.classList.contains("history-event") && rx.test(n.textContent)).length;
  }, { step, src: re.source, flags: re.flags });
}
async function setRange(p, value, release = true) {
  await p.page.locator("#history-time").evaluate((r, { value, release }) => {
    r.value = String(value);
    r.dispatchEvent(new Event("input", { bubbles: true }));
    if (release) r.dispatchEvent(new Event("change", { bubbles: true }));
  }, { value, release });
  await tick(p, 120);
}
// Un punto del mapa sin botones ni rótulos encima, para arrastrarlo con el ratón.
async function freeSpot(p, middle = false) {
  return p.page.evaluate((middle) => {
    const stage = document.querySelector("#map-stage"), s = stage.getBoundingClientRect();
    for (const fy of middle ? [.5, .4, .6, .3, .7] : [.85, .7, .5, .3, .15]) for (const fx of middle ? [.5, .4, .6, .3, .7] : [.08, .92, .25, .75, .5]) {
      const x = s.left + s.width * fx, y = s.top + s.height * fy, hit = document.elementFromPoint(x, y);
      if (hit && stage.contains(hit) && !hit.closest("button, a, p, #history-key")) return { x, y };
    }
    return { x: s.left + 5, y: s.top + 5 };
  }, middle);
}
// Recorre una ruta dibujada, en píxeles del mapa: lo ancha que se ve en cada punto y cuánto hay pintado lejos de ella.
async function routeProfile(p, line) {
  return p.page.evaluate((line) => {
    const c = document.querySelector("#history-route"), k = c.width / c.clientWidth, { data } = c.getContext("2d").getImageData(0, 0, c.width, c.height);
    const opaque = (x, y) => { x = Math.round(x * k); y = Math.round(y * k); return x >= 0 && y >= 0 && x < c.width && y < c.height && data[(y * c.width + x) * 4 + 3] > 96; };
    const samples = [];
    let done = 0, s = 0;
    for (let i = 1; i < line.length; i++) {
      const [ax, ay] = line[i - 1], [bx, by] = line[i], d = Math.hypot(bx - ax, by - ay), ux = (bx - ax) / d, uy = (by - ay) / d;
      for (; s <= done + d; s++) {
        const x = ax + ux * (s - done), y = ay + uy * (s - done);
        let t = 0;
        for (let o = -12; o <= 12; o += .5) if (opaque(x - uy * o, y + ux * o)) t += .5;
        samples.push({ s, t, x, y });
      }
      done += d;
    }
    const stray = [];
    for (let i = 3, n = 0; i < data.length; i += 4, n++) {
      if (data[i] <= 96) continue;
      const x = (n % c.width) / k, y = Math.floor(n / c.width) / k;
      if (!samples.some((q) => (q.x - x) ** 2 + (q.y - y) ** 2 <= 100)) stray.push([Math.round(x), Math.round(y)]);
    }
    return { lenCss: done, samples, stray };
  }, line);
}
async function zoomLevel(p) {
  const t = norm(await text(p, "#zoom-level"));
  const m = t.match(/(\d+)\s*%/);
  return m ? Number(m[1]) : NaN;
}
async function thicknessProfile(p, selector, ax, ay, bx, by) {
  return p.page.evaluate(({ selector, ax, ay, bx, by }) => {
    const c = document.querySelector(selector);
    if (!c || c.hidden) return null;
    const sx = c.width / c.clientWidth, sy = c.height / c.clientHeight;
    const img = c.getContext("2d").getImageData(0, 0, c.width, c.height);
    const W = c.width, Hc = c.height, data = img.data;
    const opaque = (x, y) => { const xi = Math.round(x), yi = Math.round(y); if (xi < 0 || yi < 0 || xi >= W || yi >= Hc) return false; return data[(yi * W + xi) * 4 + 3] > 96; };
    const X1 = ax * sx, Y1 = ay * sy, X2 = bx * sx, Y2 = by * sy;
    const dx = X2 - X1, dy = Y2 - Y1, len = Math.hypot(dx, dy);
    if (len < 10) return null;
    const ux = dx / len, uy = dy / len, px = -uy, py = ux;
    const out = [];
    for (let s = 6; s <= len - 6; s += 1) {
      const x = X1 + ux * s, y = Y1 + uy * s;
      let n = 0;
      for (let t = -10; t <= 10; t += 0.5) if (opaque(x + px * t * sx, y + py * t * sy)) n++;
      out.push({ s, t: n * 0.5 });
    }
    return { lenCss: len / sx, samples: out };
  }, { selector, ax, ay, bx, by });
}
function analyzeArrows(profile) {
  if (!profile || !profile.samples.length) return null;
  const arr = profile.samples;
  const ts = arr.map((o) => o.t).sort((a, b) => a - b);
  const med = ts[Math.floor(ts.length / 2)];
  const thr = Math.max(med * 1.7, med + 2.2);
  const runs = [];
  let run = null;
  for (const o of arr) {
    if (o.t > thr) {
      if (!run) { run = { from: o.s, to: o.s, sum: 0, wsum: 0, t0: o.t, t1: o.t }; runs.push(run); }
      run.to = o.s; run.sum += o.t; run.wsum += o.t * o.s; run.t1 = o.t;
    } else run = null;
  }
  const arrows = runs.filter((r) => r.to - r.from >= 1.5).map((r) => {
    const centroid = r.wsum / r.sum, mid = (r.from + r.to) / 2;
    return { from: r.from, to: r.to, t0: r.t0, t1: r.t1, centroid, mid, back: centroid < mid };
  });
  return { med, thr, lenCss: profile.lenCss, arrows };
}
async function contrastAt(p, x, y) {
  return p.page.evaluate(({ x, y }) => {
    const terrain = document.querySelector("#terrain"), route = document.querySelector("#history-route");
    const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
    const ratio = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
    const read = (canvas) => { const sx = canvas.width / canvas.clientWidth, sy = canvas.height / canvas.clientHeight; return { ctx: canvas.getContext("2d"), px: Math.round(x * sx), py: Math.round(y * sy), sx, sy, w: canvas.width, h: canvas.height }; };
    const tr = read(terrain);
    const tp = tr.ctx.getImageData(Math.max(0, Math.min(tr.w - 1, tr.px)), Math.max(0, Math.min(tr.h - 1, tr.py)), 1, 1).data;
    const terrainColor = [tp[0], tp[1], tp[2]];
    const ro = read(route);
    const rr = Math.round(6 * Math.max(ro.sx, ro.sy));
    const x0 = Math.max(0, ro.px - rr), y0 = Math.max(0, ro.py - rr);
    const x1 = Math.min(ro.w, ro.px + rr + 1), y1 = Math.min(ro.h, ro.py + rr + 1);
    if (x1 <= x0 || y1 <= y0) return { terrain: terrainColor, best: 0, bestColor: null, painted: false };
    const data = ro.ctx.getImageData(x0, y0, x1 - x0, y1 - y0).data;
    let best = 0, bestColor = null, painted = false;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3] < 200) continue;
      painted = true;
      const r = ratio([data[i], data[i + 1], data[i + 2]], terrainColor);
      if (r > best) { best = r; bestColor = [data[i], data[i + 1], data[i + 2]]; }
    }
    return { terrain: terrainColor, best: Math.round(best * 100) / 100, bestColor, painted };
  }, { x, y });
}

// ---- datos a medida ------------------------------------------------------------------------------
// Un paso con 105 eventos con posición repartidos por el mapa (marcas separadas, dos páginas).
function gridBody() {
  const t0 = at(21, 18);
  const track = [[t0, 1500, 3000], [t0 + 900, 14100, 3000], [t0 + 1800, 14100, 6200], [t0 + 2700, 1500, 6200], [t0 + 3600, 1500, 3000]];
  const evs = [];
  for (let i = 0; i < 105; i++) {
    const col = i % 21, row = Math.floor(i / 21);
    evs.push({ t: t0 + 10 + i * 30, kind: "take", category: "item", role: "self", important: true, text: "Evento " + (i + 1), pos: [1900 + col * 590, 3100 + row * 750] });
  }
  const steps = V.tell([place(t0, t0 + 3600, ["connected"], [2200, 3000])], evs);
  return { ...DAY[1](), since: t0, until: t0 + 3600, events: evs, track, cuts: [0], guesses: [], steps };
}
// Dos paradas a 400 m; al abrir caben en un grupo y al acercar se separan.
function spreadBody() {
  const t0 = at(21, 18);
  const track = [[t0, 500, 500], [t0 + 900, 14800, 500], [t0 + 1800, 14800, 14800]];
  const steps = [place(t0, t0 + 600, ["stop"], [7000, 7000]), move(400), place(t0 + 1200, t0 + 1800, ["stop"], [7400, 7000])];
  const evs = [];
  const told = V.tell(steps, evs);
  return { ...DAY[1](), since: t0, until: t0 + 1800, events: evs, track, cuts: [0], guesses: [], steps: told };
}
// Una ruta recta de 300 tramos.
function straightBody() {
  const t0 = at(21, 18);
  const track = Array.from({ length: 301 }, (_, i) => [t0 + i * 10, Math.round(1000 + i * (13000 / 300)), 3000]);
  const evs = [
    { t: t0, kind: "connected", category: "connection", role: "self", important: true, text: "se conectó", pos: [1000, 3000] },
    { t: t0 + 3000, kind: "inside", category: "connection", role: "self", important: false, text: "sigue dentro", pos: [14000, 3000] },
  ];
  const steps = V.tell([place(t0, t0, ["connected"], [1000, 3000]), move(13000), place(t0 + 3000, t0 + 3000, ["now"], [14000, 3000])], evs);
  return { ...DAY[1](), since: t0, until: t0 + 3000, events: evs, track, cuts: [0], guesses: [], steps };
}
// Una parada con 70 eventos en el mismo sitio y uno más sin posición.
function crowdBody() {
  const t0 = at(21, 18);
  const evs = Array.from({ length: 70 }, (_, i) => ({ t: t0 + 60 + i * 30, kind: "take", category: "item", role: "self", important: false, text: "cogió Lata " + (i + 1), pos: [6000, 6000] }));
  evs.push({ t: t0 + 3000, kind: "left", category: "group", role: "self", important: true, text: "salió del grupo", pos: null, group: { id: WOLVES.id, name: WOLVES.name } });
  const steps = V.tell([place(t0, t0 + 3600, ["connected", "stop"], [6000, 6000]), move(4000), place(t0 + 4200, t0 + 4800, ["now"], [10000, 6000])], evs);
  return { ...DAY[1](), since: t0, until: t0 + 4800, events: evs, track: [[t0, 6000, 6000], [t0 + 3600, 6000, 6000], [t0 + 4200, 10000, 6000], [t0 + 4800, 10000, 6000]], cuts: [0], guesses: [2], steps };
}
// Caminos y ratos fuera con algo dentro y sin nada.
function betweenBody() {
  const t0 = at(21, 18), e = (t, kind, category, text, pos) => ({ t: t0 + t, kind, category, role: "self", important: false, text, pos });
  const evs = [e(0, "connected", "connection", "se conectó", [3000, 3000]), e(310, "hit", "hit", "recibió un golpe", [3100, 3000]), e(5000, "left", "group", "salió del grupo", null)];
  const steps = V.tell([place(t0, t0 + 300, ["connected", "stop"], [3000, 3000]), move(200), place(t0 + 320, t0 + 900, ["stop"], [3200, 3000]), move(5800, 0, 2),
    place(t0 + 1500, t0 + 2100, ["stop", "disconnected"], [9000, 3000]), away("offline"), place(t0 + 9000, t0 + 9600, ["connected", "stop", "disconnected"], [9000, 3000])], evs);
  const track = [[0, 3000], [300, 3000], [310, 3100], [320, 3200], [900, 3200], [1500, 9000], [2100, 9000], [9000, 9000], [9600, 9000]].map(([t, x]) => [t0 + t, x, 3000]);
  return { ...DAY[1](), since: t0, until: t0 + 9600, events: evs, track, cuts: [0, 5], guesses: [], steps };
}
// Una baja y una muerte a 300 m una de otra.
function duelBody() {
  const b = stopsBody([[3000, 3000], [3300, 3000], [9000, 3000]]), [first, , second] = b.steps, e = { category: "death", important: true };
  const evs = [{ ...e, t: first.since + 60, kind: "killed", role: "killer", text: 'mató al jugador "Eva" con AKM a 80 m', pos: first.pos, other: { steam64: EVA, name: "Eva" } },
    { ...e, t: second.until, kind: "killed", role: "self", text: KILLED, pos: second.pos, other: { steam64: BERTO, name: "Berto" } }];
  Object.assign(first, { tags: ["stop", "kill"], kills: 1, events: 1, counts: { death: 1 } });
  Object.assign(second, { tags: ["stop", "death"], events: 1, counts: { death: 1 } });
  return { ...b, events: evs };
}
// Paradas de 10 minutos, una detrás de otra, en estos sitios. La ruta cruza el mapa entero, para que se vea de lejos.
function stopsBody(spots) {
  const t0 = at(21, 12);
  const track = [[t0, 500, 500], [t0 + 900, 14800, 500], [t0 + 1800, 14800, 14800]];
  const steps = V.tell(spots.flatMap((pos, i) => [...(i ? [move(40)] : []), place(t0 + i * 700, t0 + i * 700 + 600, ["stop"], pos)]), []);
  return { ...DAY[1](), since: t0, until: t0 + spots.length * 700, events: [], track, cuts: [0], guesses: [], steps };
}
// Una ruta por estos puntos, uno cada 10 segundos, con una parada en cada uno de `stops` (de entrada, los extremos).
function windingBody(points, stops = [0, points.length - 1], guessed = false) {
  const t0 = at(21, 18), when = (i) => t0 + i * 10, last = points.length - 1;
  const evs = [
    { t: t0, kind: "connected", category: "connection", role: "self", important: true, text: "se conectó", pos: points[0] },
    { t: when(last), kind: "inside", category: "connection", role: "self", important: false, text: "sigue dentro", pos: points[last] },
  ];
  const steps = V.tell(stops.flatMap((i, k) => [...(k ? [move(1000)] : []), place(when(i), when(i), [i === last ? "now" : i ? "stop" : "connected"], points[i])]), evs);
  return { ...DAY[1](), since: t0, until: when(last), events: evs, track: points.map(([x, z], i) => [when(i), x, z]), cuts: [0], guesses: guessed ? points.slice(1).map((_, i) => i + 1) : [], steps };
}
const ARC = Array.from({ length: 61 }, (_, i) => [Math.round(7500 - 6000 * Math.cos(Math.PI * i / 60)), Math.round(3000 + 6000 * Math.sin(Math.PI * i / 60))]);
const zigzag = (n) => Array.from({ length: n + 1 }, (_, i) => [1000 + Math.round(i * 13000 / n), 6000 + (i % 2) * Math.round(6000 / n)]);
const BEADS = Array.from({ length: 61 }, (_, i) => [1000 + Math.round(i * 13000 / 60), 6000]);
// El día 21 con un corte en medio del camino de B a C (sin suposición).
function gapBody() {
  const b = DAY[1]();
  const idx = b.track.findIndex((p) => p[0] === at(21, 19));
  return { ...b, cuts: [...b.cuts, idx], guesses: [] };
}
// El día 21 con solo 30 de los 120 objetos del paso B2 (el paso dice 120).
function truncatedDay() {
  const b = DAY[1]();
  const kept = b.events.filter((e) => { const m = /^cogió Caja (\d+)$/.exec(e.text); return !m || Number(m[1]) <= 30; });
  return { ...b, events: kept, truncated: true };
}
function stepWindowBody(limit) {
  const b = DAY[1]();
  const b2 = b.steps[6];
  const takes = EVENTS.filter((e) => /^cogió Caja \d+$/.test(e.text)).map((e) => V.copy ? copy(e) : e);
  const slice = limit ? takes.slice(0, limit) : takes;
  return { ...DAY[1](), since: b2.since, until: b2.until, events: copy(slice), truncated: !!limit };
}

// ---- la prueba -----------------------------------------------------------------------------------
bench("LA HISTORIA, DE UN VISTAZO (V1 a V20)", async ({ open, part }) => {

  await part("V1", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      const first = routeCalls(p)[0];
      check(!!first, "debería haberse pedido la historia al abrir");
      if (first) {
        const q = qs(first);
        check(q.get("last") === "day", "la primera petición debería ser last=day; se vio: " + first.search);
        check(q.get("tz") === TZ, "toda petición lleva tz con la zona del navegador (" + TZ + "); se vio: " + first.search);
        check(!q.has("since") && !q.has("until"), "last=day va sin since ni until; se vio: " + first.search);
      }
      check((await p.page.locator("#history-tabs").getAttribute("role")) === "tablist", "#history-tabs debería ser role=tablist");
      const daysTab = p.page.locator("#history-tab-days"), runsTab = p.page.locator("#history-tab-runs");
      check((await daysTab.getAttribute("role")) === "tab" && (await runsTab.getAttribute("role")) === "tab", "las dos pestañas deberían ser role=tab");
      check(/d[ií]as/i.test(norm(await daysTab.innerText())), "la primera pestaña dice «Días»; se vio: " + (await daysTab.innerText()));
      check(/runs/i.test(norm(await runsTab.innerText())), "la segunda pestaña dice «Runs»; se vio: " + (await runsTab.innerText()));
      check((await daysTab.getAttribute("aria-selected")) === "true", "al abrir la historia sale «Días» elegida");
      let cur = norm(await text(p, "#history-current"));
      check(/hoy/i.test(cur), "el último día que jugó (22) dice «Hoy»; se vio: " + cur);

      let n = routeCalls(p).length;
      await runsTab.click();
      let c = await waitRoute(p, n, (q) => q.get("last") === "run");
      check(!!c, "al pasar a «Runs» se pide last=run");
      if (c) check(qs(c).get("tz") === TZ && !qs(c).has("since") && !qs(c).has("until"), "last=run lleva tz y ni since ni until; se vio: " + c.search);
      await ready(p);
      check((await runsTab.getAttribute("aria-selected")) === "true", "«Runs» queda elegida");

      await daysTab.click();
      await tick(p, 120);
      cur = norm(await text(p, "#history-current"));
      check(/hoy/i.test(cur), "al volver a «Días» se sigue viendo el día 22; se vio: " + cur);

      n = routeCalls(p).length;
      await p.page.locator("#history-older").click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[1].since));
      check(!!c, "ir al día 21 pide su tramo (since=" + DAYS[1].since + ")");
      if (c) check(qs(c).get("until") === String(DAYS[1].until), "el día 21 se pide con su until exacto; se vio: " + c.search);
      await ready(p);
      cur = norm(await text(p, "#history-current"));
      check(/ayer/i.test(cur), "el día 21 dice «Ayer»; se vio: " + cur);

      await runsTab.click();
      await ready(p);
      await daysTab.click();
      await tick(p, 150);
      cur = norm(await text(p, "#history-current"));
      check(/ayer/i.test(cur), "«Días» recuerda el día 21 al volver de «Runs»; se vio: " + cur);

      n = routeCalls(p).length;
      await p.page.locator("#history-exit").click();
      await tick(p, 80);
      await enter(p);
      await ready(p);
      c = await waitRoute(p, n, (q) => q.get("last") === "day");
      check(!!c, "al salir y volver a entrar se pide otra vez el último día (last=day)");
      cur = norm(await text(p, "#history-current"));
      check(/hoy/i.test(cur), "al volver a entrar sale otra vez el último día («Hoy»); se vio: " + cur);

      await p.page.locator("#history-tab-days").focus();
      n = routeCalls(p).length;
      await p.page.keyboard.press("ArrowRight");
      await tick(p, 120);
      check((await runsTab.getAttribute("aria-selected")) === "true", "ArrowRight en las pestañas cambia a «Runs»");
      c = await waitRoute(p, n, (q) => q.get("last") === "run");
      check(!!c, "ArrowRight a «Runs» pide last=run");
      await ready(p);
      await p.page.keyboard.press("ArrowLeft");
      await tick(p, 120);
      check((await daysTab.getAttribute("aria-selected")) === "true", "ArrowLeft en las pestañas vuelve a «Días»");
    } finally { await p.close(); }
  });

  await part("V2", async (check) => {
    const gate = { d1: null, r2: null };
    const p = await openVista(open, { overrides: {
      day1: () => (gate.d1 ? gate.d1.promise : DAY[1]()),
      run2: () => (gate.r2 ? gate.r2.promise : RUN[2]()),
    } });
    try {
      await enter(p);
      await ready(p);
      let cur;
      const older = p.page.locator("#history-older"), newer = p.page.locator("#history-newer");
      check(await newer.isDisabled(), "en el último día «Día siguiente» está disabled");
      check(!(await older.isDisabled()), "en el último día «Día anterior» está disponible");
      check(/d[ií]a anterior/i.test(await accessName(older)), "en «Días» el botón de atrás se llama «Día anterior»; se oyó: " + (await accessName(older)));
      check(/d[ií]a siguiente/i.test(await accessName(newer)), "en «Días» el botón de delante se llama «Día siguiente»; se oyó: " + (await accessName(newer)));

      let n = routeCalls(p).length;
      await older.click();
      let c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[1].since));
      check(!!c, "«Día anterior» pide el día 21");
      if (c) check(qs(c).get("until") === String(DAYS[1].until) && qs(c).get("tz") === TZ, "el día 21 se pide con su since y su until exactos y tz; se vio: " + c.search);
      await ready(p);

      n = routeCalls(p).length;
      await older.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[2].since));
      check(!!c, "«Día anterior» otra vez pide el día 19");
      if (c) check(qs(c).get("until") === String(DAYS[2].until), "el día 19 se pide con su since y su until exactos; se vio: " + c.search);
      await ready(p);
      check(await older.isDisabled(), "en el día más viejo «Día anterior» está disabled");
      check(!(await newer.isDisabled()), "en el día más viejo «Día siguiente» está disponible");

      n = routeCalls(p).length;
      await newer.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[1].since));
      check(!!c && qs(c).get("until") === String(DAYS[1].until), "«Día siguiente» vuelve al 21 con su tramo cerrado; se vio: " + (c && c.search));
      await ready(p);
      n = routeCalls(p).length;
      await newer.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[0].since));
      check(!!c, "«Día siguiente» vuelve al día 22");
      if (c) check(!qs(c).has("until"), "la fila abierta se pide solo con since (sin until); se vio: " + c.search);
      await ready(p);
      check(await newer.isDisabled(), "en el último día «Día siguiente» vuelve a estar disabled");

      const details = p.page.locator("details#history-spans");
      const summaryText = norm(await details.locator("summary").innerText());
      check(summaryText.includes("3"), "el summary de #history-spans dice cuántos días hay (3); se vio: " + summaryText);
      await details.locator("summary").click();
      await tick(p, 80);
      const spans = details.locator("button[data-span]");
      check(await spans.count() === 3, "la lista de #history-spans trae los tres días; se vieron: " + (await spans.count()));
      const st = (await spans.allInnerTexts()).map(norm);
      check(hasDate(st[0], DAYS[0].start) && hasDate(st[1], DAYS[1].start) && hasDate(st[2], DAYS[2].start), "la lista va de lo más nuevo a lo más viejo (22, 21, 19); se vio: " + JSON.stringify(st.map((s) => s.slice(0, 12))));
      check(hasTimeAt(st[1], DAYS[1].start) && hasTimeAt(st[1], DAYS[1].end), "la fila del 21 dice de 19:00 a 21:30; se vio: " + st[1]);
      check(hasDur(st[1], 9000), "la fila del 21 dice el tiempo jugado (2 h 30 min); se vio: " + st[1]);
      check(hasDist(st[1], 13480), "la fila del 21 dice la distancia (13,5 km); se vio: " + st[1]);
      check(/1\s*baja/i.test(st[1]) && /1\s*muerte/i.test(st[1]), "la fila del 21 dice bajas (1) y muertes (1); se vio: " + st[1]);
      check((await spans.nth(0).getAttribute("aria-current")) === "true", "la fila que se ve (22) lleva aria-current");
      check((await spans.nth(1).getAttribute("aria-current")) === null, "las demás filas no llevan aria-current");

      n = routeCalls(p).length;
      await spans.nth(2).click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[2].since));
      check(!!c && qs(c).get("until") === String(DAYS[2].until), "elegir el 19 en la lista pide su since y su until exactos; se vio: " + (c && c.search));
      await ready(p);
      check((await details.evaluate((d) => d.open)) === false, "al elegir uno la lista se cierra");
      cur = norm(await text(p, "#history-current"));
      check(hasDate(cur, DAYS[2].start) && !/ayer|hoy/i.test(cur), "se ve el día 19; se vio: " + cur);
      await details.locator("summary").click();
      await tick(p, 80);
      check((await spans.nth(2).getAttribute("aria-current")) === "true", "el día que se ve (19) lleva aria-current en la lista");

      // dos elegidos seguidos con la primera respuesta retrasada
      gate.d1 = deferred();
      n = routeCalls(p).length;
      await spans.nth(1).click();
      const firstCall = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[1].since));
      check(!!firstCall, "la primera elección (día 21) pide su tramo");
      await details.locator("summary").click();
      await tick(p, 80);
      n = routeCalls(p).length;
      await spans.nth(2).click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(DAYS[2].since));
      check(!!c, "la segunda elección (día 19) pide su tramo");
      await p.until(async () => hasDate(norm(await text(p, "#history-current")), DAYS[2].start));
      gate.d1.resolve(DAY[1]());
      gate.d1 = null;
      await tick(p, 300);
      cur = norm(await text(p, "#history-current"));
      check(hasDate(cur, DAYS[2].start) && !/ayer/i.test(cur), "con dos elegidos seguidos y la primera respuesta retrasada manda el segundo (se ve el 19); se vio: " + cur);

      // «Runs»: lo mismo
      const runsTab = p.page.locator("#history-tab-runs");
      n = routeCalls(p).length;
      await runsTab.click();
      c = await waitRoute(p, n, (q) => q.get("last") === "run");
      check(!!c, "pasar a «Runs» pide last=run");
      await ready(p);
      check(/run siguiente/i.test(await accessName(newer)), "en «Runs» el botón de después se llama «Run siguiente»; se oyó: " + (await accessName(newer)));
      check(/run anterior/i.test(await accessName(older)), "en «Runs» el botón de antes se llama «Run anterior»; se oyó: " + (await accessName(older)));
      check(await newer.isDisabled(), "en la última run «Run siguiente» está disabled");
      n = routeCalls(p).length;
      await older.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[1].since));
      check(!!c, "«Run anterior» pide la run 2");
      if (c) check(qs(c).get("until") === String(RUNS[1].until) && qs(c).get("tz") === TZ, "la run 2 se pide con su since y su until exactos y tz; se vio: " + c.search);
      await ready(p);
      n = routeCalls(p).length;
      await older.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[2].since));
      check(!!c && qs(c).get("until") === String(RUNS[2].until), "la run 3 se pide con su since y su until exactos; se vio: " + (c && c.search));
      await ready(p);
      check(await older.isDisabled(), "en la run más vieja «Run anterior» está disabled");
      n = routeCalls(p).length;
      await newer.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[1].since));
      check(!!c && qs(c).get("until") === String(RUNS[1].until), "«Run siguiente» vuelve a la run 2 con su hasta; se vio: " + (c && c.search));
      await ready(p);
      n = routeCalls(p).length;
      await newer.click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[0].since));
      check(!!c, "«Run siguiente» vuelve a la run 1 (la abierta)");
      if (c) check(!qs(c).has("until"), "la run abierta se pide solo con since; se vio: " + c.search);
      await ready(p);
      check(await newer.isDisabled(), "en la última run «Run siguiente» vuelve a estar disabled");

      const rsum = norm(await details.locator("summary").innerText());
      check(rsum.includes("3"), "el summary de #history-spans dice cuántas runs hay (3); se vio: " + rsum);
      await details.locator("summary").click();
      await tick(p, 80);
      check(await details.locator("button[data-span]").count() === 3, "en «Runs» la lista trae las tres runs");
      const rs = (await details.locator("button[data-span]").allInnerTexts()).map(norm);
      check(hasDate(rs[1], RUNS[1].start), "la fila de la run 2 lleva su fecha; se vio: " + rs[1]);
      check((await details.locator('[data-span="0"]').getAttribute("aria-current")) === "true", "la run que se ve (la 1) lleva aria-current");
      n = routeCalls(p).length;
      await details.locator('[data-span="1"]').click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[1].since));
      check(!!c && qs(c).get("until") === String(RUNS[1].until), "elegir la run 2 en la lista pide su since y su until exactos; se vio: " + (c && c.search));
      await ready(p);
      check((await details.evaluate((d) => d.open)) === false, "al elegir la run la lista se cierra");
      cur = norm(await text(p, "#history-current"));
      check(cur.includes("AKM a 45.2 m"), "se ve la run 2 (la de la muerte); se vio: " + cur);

      gate.r2 = deferred();
      await details.locator("summary").click();
      await tick(p, 80);
      n = routeCalls(p).length;
      await details.locator('[data-span="2"]').click();
      const rc = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[2].since));
      check(!!rc, "elegir la run 3 pide su tramo (retrasado)");
      await details.locator("summary").click();
      await tick(p, 80);
      n = routeCalls(p).length;
      await details.locator('[data-span="0"]').click();
      c = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[0].since));
      check(!!c, "elegir la run 1 abierta pide solo su since");
      await p.until(async () => /en curso/i.test(norm(await text(p, "#history-current"))));
      gate.r2.resolve(RUN[2]());
      gate.r2 = null;
      await tick(p, 300);
      cur = norm(await text(p, "#history-current"));
      check(/en curso/i.test(cur) && !/empezó antes/i.test(cur), "en «Runs», con dos elegidas seguidas y la primera retrasada manda la segunda; se vio: " + cur);
    } finally { await p.close(); }
  });

  await part("V3", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      let t = norm(await text(p, "#history-current"));
      check(/hoy/i.test(t), "el día 22 dice «Hoy»; se vio: " + t);
      check(hasTimeAt(t, DAYS[0].start) && hasTimeAt(t, DAYS[0].end), "el día 22 dice de 09:00 a 11:00; se vio: " + t);
      check(hasDur(t, 7200), "el día 22 dice el tiempo jugado (2 h); se vio: " + t);
      check(hasDist(t, 3000), "el día 22 dice la distancia (3 km); se vio: " + t);
      check(/0\s*bajas/i.test(t) && /0\s*muertes/i.test(t), "el día 22 dice sus bajas y muertes (0 y 0); se vio: " + t);

      await p.page.locator("#history-older").click();
      await ready(p);
      t = norm(await text(p, "#history-current"));
      check(/ayer/i.test(t), "el día 21 dice «Ayer»; se vio: " + t);
      check(hasTimeAt(t, DAYS[1].start) && hasTimeAt(t, DAYS[1].end), "el día 21 dice de 19:00 a 21:30; se vio: " + t);
      check(hasDur(t, 9000), "el día 21 dice el tiempo jugado (2 h 30 min); se vio: " + t);
      check(hasDist(t, 13480), "el día 21 dice la distancia (13,5 km); se vio: " + t);
      check(/1\s*baja/i.test(t) && /1\s*muerte/i.test(t), "el día 21 dice sus bajas y muertes (1 y 1); se vio: " + t);

      await p.page.locator("#history-older").click();
      await ready(p);
      t = norm(await text(p, "#history-current"));
      check(!/hoy/i.test(t) && !/ayer/i.test(t), "el día 19 no dice ni «Hoy» ni «Ayer»; se vio: " + t);
      check(hasDate(t, DAYS[2].start), "el día 19 lleva su fecha; se vio: " + t);

      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      t = norm(await text(p, "#history-current"));
      check(/en curso/i.test(t), "la run abierta dice «En curso»; se vio: " + t);
      check(hasDate(t, RUNS[0].start) && hasTimeAt(t, RUNS[0].start), "la run abierta dice cuándo nació (21/12/2026 21:12); se vio: " + t);

      await p.page.locator("#history-older").click();
      await ready(p);
      t = norm(await text(p, "#history-current"));
      check(t.includes(KILLED), "la run 2 dice la causa de la muerte (" + KILLED + "); se vio: " + t);
      check(!/en curso/i.test(t), "la run cerrada no dice «En curso»");

      await p.page.locator("#history-older").click();
      await ready(p);
      t = norm(await text(p, "#history-current"));
      check(/no consta/i.test(t), "la run sin muerte dice que no consta cómo murió; se vio: " + t);
      check(/empezó antes/i.test(t), "la run con born:false dice que empezó antes de lo que hay guardado; se vio: " + t);
      check(hasDate(t, RUNS[2].start) && hasTimeAt(t, RUNS[2].start) && hasTimeAt(t, RUNS[2].end), "la run 3 dice su fecha y sus horas (19/12/2026, 11:00 a 11:30); se vio: " + t);
    } finally { await p.close(); }
  });

  await part("V4", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      let count = await p.page.locator("#history-steps li[data-step]").count();
      check(count === 3, "el día 22 tiene 3 pasos; se vieron: " + count);
      let t = await stepText(p, 2);
      check(hasTimeAt(t, at(22, 8, 30)) && hasTimeAt(t, NOW), "el último sitio del 22 dice de 09:30 a 11:00; se vio: " + t);
      check(hasDur(t, 5400), "y cuánto estuvo (1 h 30 min); se vio: " + t);
      check(/en su base, un grupo sin nombre/i.test(t), "el sitio de su propia base sin nombre se lee «En su base, un grupo sin nombre»; se vio: " + t);

      await p.page.locator("#history-older").click();
      await ready(p);
      const total = await p.page.locator("#history-steps li[data-step]").count();
      check(total === 13, "el día 21 tiene 13 pasos; se vieron: " + total);
      const order = await p.page.evaluate(() => Array.from(document.querySelectorAll("#history-steps > li[data-step]")).map((n) => n.dataset.step).join(","));
      check(order === "0,1,2,3,4,5,6,7,8,9,10,11,12", "un li[data-step] por paso y en orden; se vio: " + order);
      check(await p.page.locator("#history-steps > li.history-date").count() === 0, "en un día suelto no hay separador de fecha (li.history-date)");

      t = await stepText(p, 0);
      check(hasTimeAt(t, at(21, 18)), "el sitio 1 (A) lleva su hora (19:00); se vio: " + t);
      check(/entra/i.test(t) && /personaje nuevo/i.test(t), "las etiquetas del sitio 1: «Entra» y «Personaje nuevo»; se vio: " + t);
      check(!/\d+\s*min/.test(t), "un sitio de menos de un minuto no lleva duración; se vio: " + t);
      check(!/baja|golpe|objeto|muerte/i.test(t), "las conexiones no cuentan como «qué hizo»; se vio: " + t);

      t = await stepText(p, 2);
      check(/(^|\s)2(\s|$)/.test(t), "el sitio de la base es la parada 2 (su número); se vio: " + t);
      check(hasTimeAt(t, at(21, 18, 10)) && hasTimeAt(t, at(21, 18, 40)), "la parada 2 dice de 19:10 a 19:40; se vio: " + t);
      check(hasDur(t, 1800), "la parada 2 dice cuánto estuvo (30 min); se vio: " + t);
      check(/en la base de los lobos/i.test(t), "la parada 2 dice dónde («En la base de Los Lobos»); se vio: " + t);
      check(/1\s*golpe/i.test(t) && /4\s*objetos/i.test(t), "la parada 2 dice qué hizo: «1 golpe · 4 objetos»; se vio: " + t);

      t = await stepText(p, 4);
      check(hasTimeAt(t, at(21, 19)), "la parada 3 (C) lleva su hora (20:00); se vio: " + t);
      check(/1\s*baja/i.test(t), "C dice qué hizo: «1 baja»; se vio: " + t);
      check(!/objeto|golpe|muerte/i.test(t), "C no dice lo que no hubo; se vio: " + t);
      check(t.includes('mató al jugador "Eva" con AKM a 80 m'), "con una sola baja dice también cómo fue; se vio: " + t);

      t = await stepText(p, 6);
      check(hasTimeAt(t, at(21, 19, 15)) && hasTimeAt(t, at(21, 20)), "la parada 4 (B2) dice de 20:15 a 21:00; se vio: " + t);
      check(hasDur(t, 2700), "la parada 4 dice cuánto estuvo (45 min); se vio: " + t);
      check(/120\s*objetos/i.test(t), "la parada 4 dice «120 objetos»; se vio: " + t);
      check(/vuelve a la 2/i.test(t), "un sitio que ya había salido dice a qué número vuelve («Vuelve a la 2»); se vio: " + t);
      check(/en la base de los lobos/i.test(t), "la parada 4 dice dónde; se vio: " + t);
      check(!/baja|golpe|muerte|conexi/i.test(t), "la parada 4 no cuenta conexiones ni lo que no hubo; se vio: " + t);

      t = await stepText(p, 8);
      check(/muere/i.test(t), "la parada 5 (D) lleva la etiqueta «Muere»; se vio: " + t);
      check(t.includes(KILLED) && !/causa desconocida/i.test(t), "y cómo murió, con el evento que da la causa; se vio: " + t);
      check(!/\d\s*muertes?\b/i.test(t) && !/\bbaja/i.test(t), "su muerte no se repite entre lo que hizo, ni dice bajas (no mató allí); se vio: " + t);

      t = await stepText(p, 12);
      check(hasTimeAt(t, at(21, 20, 22)) && hasTimeAt(t, at(21, 20, 30)), "la parada 7 (F) dice de 21:22 a 21:30; se vio: " + t);
      check(hasDur(t, 480), "la parada 7 dice cuánto estuvo (8 min); se vio: " + t);
      check(/sale/i.test(t), "la parada 7 lleva la etiqueta «Sale»; se vio: " + t);

      t = await stepText(p, 9);
      check(/muerto/i.test(t) && hasDur(t, 239), "el rato fuera tras morir dice «Muerto 4 min»; se vio: " + t);

      t = await stepText(p, 1);
      check(hasDist(t, 3000), "el camino A→B dice su distancia (3 km); se vio: " + t);
      check(hasDur(t, DAY[1]().steps[1].until - DAY[1]().steps[1].since), "el camino A→B dice su tiempo (9 min); se vio: " + t);
      check(!/estimado/i.test(t), "un camino con datos no dice «estimado»; se vio: " + t);

      t = await stepText(p, 3);
      check(hasDist(t, 3000) && hasDur(t, DAY[1]().steps[3].until - DAY[1]().steps[3].since), "el camino B→C dice 3 km y 20 min; se vio: " + t);
      check(/estimado/i.test(t) && !/en parte/i.test(t), "el camino todo supuesto dice «estimado»; se vio: " + t);

      t = await stepText(p, 7);
      check(/en parte estimado/i.test(t), "el camino en parte supuesto dice «en parte estimado»; se vio: " + t);
      t = await stepText(p, 10);
      check(hasTimeAt(t, at(21, 20, 12)) && /personaje nuevo/i.test(t), "la parada 6 (E) lleva su hora y su etiqueta; se vio: " + t);
      check(!/vuelve a la/i.test(t), "un sitio nuevo no dice «Vuelve a…»; se vio: " + t);
      t = await stepText(p, 11);
      check(hasDist(t, 1500), "el camino de 1.500 m dice «1,5 km»; se vio: " + t);

      // la fecha entre el 21 y el 22 en la run abierta
      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      const dates = await p.page.evaluate(() => {
        const kids = Array.from(document.querySelectorAll("#history-steps > *"));
        const i3 = kids.findIndex((n) => n.dataset.step === "3");
        const i4 = kids.findIndex((n) => n.dataset.step === "4");
        const between = kids.slice(i3 + 1, i4).filter((n) => n.classList.contains("history-date")).map((n) => n.textContent);
        return { i3, i4, between };
      });
      check(dates.i3 >= 0 && dates.i4 > dates.i3, "en la run abierta están los pasos del 21 y los del 22 seguidos");
      check(dates.between.some((d) => hasDate(norm(d), at(22, 8))), "entre los pasos del 21 y los del 22 hay un li.history-date con la fecha del 22; se vio: " + JSON.stringify(dates.between));

      // un salto
      const j1 = DAY[0]();
      j1.steps[1].jumps = 1;
      const p2 = await openVista(open, { overrides: { day0: () => j1 } });
      try {
        await enter(p2);
        await ready(p2);
        const s1 = await stepText(p2, 1);
        check(/1\s*salto/i.test(s1) && !/saltos/i.test(s1), "un camino con un salto dice «1 salto»; se vio: " + s1);
      } finally { await p2.close(); }
      const j2 = DAY[0]();
      j2.steps[1].jumps = 2;
      const p3 = await openVista(open, { overrides: { day0: () => j2 } });
      try {
        await enter(p3);
        await ready(p3);
        const s2 = await stepText(p3, 1);
        check(/2\s*saltos/i.test(s2), "un camino con dos saltos dice «2 saltos»; se vio: " + s2);
      } finally { await p3.close(); }
    } finally { await p.close(); }
  });

  await part("V5", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const hasEvents = async () => (await p.page.locator("#history-events").count()) > 0 && (await p.page.locator("#history-events").first().isVisible());
      check(!(await hasEvents()), "de entrada ningún paso está abierto (no hay #history-events a la vista)");

      await stepBtn(p, 6).click();
      await tick(p, 120);
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true", "pulsar un paso lo abre (aria-expanded=true)");
      check(await hasEvents(), "al abrir un paso aparece #history-events");
      const li6 = norm(await text(p, '#history-steps li[data-step="6"]'));
      check(/1 a 100 de 120/.test(li6), "con 120 eventos, la primera página dice «1 a 100 de 120»; se vio: " + li6.slice(0, 60));
      check(await p.page.locator("#history-events .history-event").count() === 100, "la primera página trae 100 eventos; se vieron: " + (await p.page.locator("#history-events .history-event").count()));
      const next = p.page.locator('#history-steps li[data-step="6"] button[data-page]').filter({ hasText: /siguientes/i });
      check(await next.count() === 1, "hay un botón para pasar a los eventos siguientes");
      await next.first().click();
      await tick(p, 120);
      check(await p.page.locator("#history-events .history-event").count() === 20, "la segunda página trae los 20 restantes; se vieron: " + (await p.page.locator("#history-events .history-event").count()));
      const li6b = norm(await text(p, '#history-steps li[data-step="6"]'));
      check(/101 a 120 de 120/.test(li6b), "la segunda página dice «101 a 120 de 120»; se vio: " + li6b.slice(0, 60));
      const firstRow = norm(await p.page.locator("#history-events .history-event").first().innerText());
      check(/cogió Caja 101/.test(firstRow), "la segunda página empieza por «cogió Caja 101»; se vio: " + firstRow);

      await stepBtn(p, 2).click();
      await tick(p, 120);
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "false", "abrir otro paso cierra el que estaba abierto");
      check((await stepBtn(p, 2).getAttribute("aria-expanded")) === "true", "el nuevo queda abierto");
      await stepBtn(p, 2).click();
      await tick(p, 120);
      check((await stepBtn(p, 2).getAttribute("aria-expanded")) === "false", "pulsar otra vez el abierto lo cierra");
      check(!(await hasEvents()), "al cerrar el paso no quedan eventos a la vista");

      // cada evento: hora, texto, icono y enlaces; el nombre con <img onerror> no se ejecuta
      await stepBtn(p, 2).click();
      await tick(p, 150);
      const rows = p.page.locator("#history-events .history-event");
      check(await rows.count() === 5, "el sitio B trae sus 5 eventos; se vieron: " + (await rows.count()));
      check((await rows.first().getAttribute("data-event")) !== null, "cada evento es un button.history-event[data-event]");
      const r0 = norm(await rows.nth(0).innerText());
      check(hasTimeAt(r0, at(21, 18, 12)) && /cogió Tablas/.test(r0), "cada fila lleva su hora y su texto (19:12 cogió Tablas); se vio: " + r0);
      check(!/\d{1,2}\/\d{1,2}\/\d{4}/.test(r0), "la fila no repite la fecha: el día ya está arriba; se vio: " + r0);
      const icons = await p.page.evaluate(() => Array.from(document.querySelectorAll("#history-events .history-event")).filter((b) => b.querySelector("svg, img, [data-icon], [class*=icon]")).length);
      check(icons === 5, "cada evento lleva su icono; se vieron: " + icons);
      check(await p.page.evaluate(() => window.__xss === undefined), "el nombre con <img onerror> no se ejecuta");
      const li2 = norm(await text(p, '#history-steps li[data-step="2"]'));
      check(li2.includes(XSS), "el nombre raro se lee tal cual (escapado); se vio: " + li2.slice(0, 120));
      check(await p.page.locator("#history-events img, #history-steps img").count() === 0, "el nombre raro no crea ninguna imagen");

      await stepBtn(p, 4).click();
      await tick(p, 150);
      check(await linkCount(p, 4, /eva/i) > 0, "en la muerte hay un enlace al jugador (Eva)");
      await stepBtn(p, 11).click();
      await tick(p, 150);
      const li11 = norm(await text(p, '#history-steps li[data-step="11"]'));
      check(await linkCount(p, 11, /los lobos/i) > 0, "hay un enlace al grupo (Los Lobos); se vio: " + li11);
      check(/sin posición/i.test(li11), "un evento sin posición lo dice («Sin posición»); se vio: " + li11);

      // un paso sin eventos (el camino A→B del día 21)
      await stepBtn(p, 1).click();
      await tick(p, 150);
      const liM = norm(await text(p, '#history-steps li[data-step="1"]'));
      check(await p.page.locator("#history-events .history-event").count() === 0, "un paso sin eventos no trae filas");
      check(/no hay eventos/i.test(liM), "un paso sin eventos lo dice; se vio: " + liM.slice(0, 120));
    } finally { await p.close(); }
  });

  await part("V6 · coordenadas", async (check) => {
    for (const phone of [false, true]) {
      const p = await openVista(open, phone ? { width: 390, height: 844, touch: true } : {});
      try {
        await enter(p, "Ana", phone);
        await ready(p);
        const press = async (l) => { await l.scrollIntoViewIfNeeded(); await l[phone ? "tap" : "click"](); await tick(p, 150); };
        await press(p.page.locator("#history-older"));
        await ready(p);
        await press(stepBtn(p, 4));
        const rows = p.page.locator("#history-events .history-event"), seen = [];
        for (let i = 0; i < await rows.count(); i++) {
          await press(rows.nth(i));
          seen.push(await p.page.evaluate(() => {
            const walker = document.createTreeWalker(document.querySelector("#history-selection"), NodeFilter.SHOW_TEXT);
            while (walker.nextNode()) {
              const { data } = walker.currentNode, m = /X\s[\d.,]+\s·\sZ\s[\d.,]+/.exec(data);
              if (!m) continue;
              const range = document.createRange();
              range.setStart(walker.currentNode, m.index);
              range.setEnd(walker.currentNode, m.index + m[0].length);
              return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size;
            }
            return 0;
          }));
        }
        check(seen.some(Boolean) && seen.every((n) => n < 2), "las coordenadas del evento elegido no se parten en dos líneas" + (phone ? " en el móvil" : "") + "; líneas de cada uno: " + JSON.stringify(seen));
      } finally { await p.close(); }
    }
  });

  await part("V6", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      check(await p.page.locator(".history-mark").count() === 0, "sin ningún paso abierto no hay marcas");
      check(await p.page.locator("#history-stops .history-stop").count() > 0, "sin paso abierto sí están las paradas numeradas");

      const stopFor = (i) => p.page.locator(`#history-stops .history-stop[data-step="${i}"]`);
      await stepBtn(p, 4).click();
      await tick(p, 150);
      check((await stepBtn(p, 4).getAttribute("aria-current")) === "true", "el paso elegido en la lista lleva aria-current");
      check((await stepBtn(p, 4).getAttribute("aria-expanded")) === "true", "y queda abierto");
      check(await stopFor(4).count() === 1, "su sitio está en el mapa como parada");
      check((await stopFor(4).getAttribute("aria-current")) === "true", "la parada del paso elegido lleva aria-current");
      const c4 = (await stopCenters(p))["4"];
      check(c4 && await sampleCanvas(p, "#history-active", c4.x, c4.y, 20), "el tramo del sitio elegido se resalta en #history-active");

      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      await stopFor(12).click();
      await tick(p, 150);
      check((await stepBtn(p, 12).getAttribute("aria-expanded")) === "true", "pulsar su número en el mapa abre su paso");
      check((await stepBtn(p, 12).getAttribute("aria-current")) === "true", "pulsar el número del mapa deja aria-current en la lista");
      check((await stopFor(12).getAttribute("aria-current")) === "true", "y en el número pulsado");
      check((await stepBtn(p, 4).getAttribute("aria-expanded")) === "false", "el paso que estaba abierto se cierra");
      check((await stopFor(4).getAttribute("aria-current")) === null, "y su parada deja de ser la actual");

      check(await p.page.locator(".history-mark").count() === 1, "el paso de F tiene una marca (su evento con posición); se vieron: " + (await p.page.locator(".history-mark").count()));

      await stepBtn(p, 6).click();
      await tick(p, 150);
      const sum = await markCount(p);
      check(sum === 120, "las marcas cuentan los 120 eventos con posición de B2 (también los de la otra página); se contaron: " + sum);
      check(await p.page.locator("#history-events .history-event").count() === 100, "en la lista solo caben 100 en la página visible");
      await stepBtn(p, 6).click();
      await tick(p, 120);
      check(await p.page.locator(".history-mark").count() === 0, "al cerrar el paso no queda ninguna marca");

      // el tramo de un camino se resalta en #history-active
      await stepBtn(p, 1).click();
      await tick(p, 150);
      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      const aff = affineFrom(await stopCenters(p));
      check(!!aff, "las paradas sueltas permiten situar un punto del mapa");
      if (aff) {
        const mid = aff(4500, 3000);
        check(await sampleCanvas(p, "#history-active", mid.x, mid.y, 5), "el tramo del camino abierto (A→B) se resalta en #history-active");
      }
    } finally { await p.close(); }

    // elegir una marca marca su fila y pasa de página si hace falta
    const p2 = await openVista(open, { overrides: { day1: () => gridBody() } });
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      await stepBtn(p2, 0).click();
      await tick(p2, 150);
      check(await p2.page.locator("#history-events .history-event").count() === 100, "el paso de prueba enseña 100 eventos en la primera página");
      check(await markCount(p2) === 105, "y sus 105 marcas están en el mapa (también las de la página 2); se contaron: " + (await markCount(p2)));
      const mark101 = p2.page.locator('.history-mark[aria-label*="Evento 101"]');
      check(await mark101.count() === 1, "la marca del evento 101 está en el mapa");
      await mark101.first().click();
      await tick(p2, 150);
      const markedRow = p2.page.locator('#history-events .history-event[aria-current="true"]');
      check(await markedRow.count() === 1, "pulsar una marca elige su evento en la lista");
      const mrText = norm(await markedRow.first().innerText());
      check(/Evento 101/.test(mrText), "la fila marcada es la del evento 101; se vio: " + mrText);
      const li0 = norm(await text(p2, '#history-steps li[data-step="0"]'));
      check(/101 a 105 de 105/.test(li0), "la lista pasa a la página del evento elegido («101 a 105 de 105»); se vio: " + li0.slice(0, 60));
      check((await mark101.first().getAttribute("aria-current")) === "true", "la marca queda marcada (aria-current)");
    } finally { await p2.close(); }
  });

  await part("V7 · línea", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      let aff = affineFrom(await stopCenters(p));
      check(!!aff, "las paradas sueltas permiten situar puntos del mapa");
      if (!aff) return;
      // de A a B: línea continua, sin huecos
      let hits = 0;
      for (const f of [0.2, 0.35, 0.5, 0.65, 0.8]) {
        const pt = aff(3000 + 3000 * f, 3000);
        if (await sampleCanvas(p, "#history-route", pt.x, pt.y, 4)) hits++;
      }
      check(hits === 5, "de A a B hay línea continua, sin huecos (5 de 5 puntos); se vio: " + hits);
      // el tramo supuesto: la línea es discontinua (trozos y huecos). Se mira el último kilómetro hasta D
      // (de (8000, 3000) a D), porque la vuelta de C a B2 pisa exactamente el tramo supuesto de B a C.
      let on = 0, off = 0;
      for (let i = 1; i < 34; i++) {
        const f = 0.08 + (i / 34) * 0.84;
        const pt = aff(8000 + 1000 * f, 3000);
        if (await sampleCanvas(p, "#history-route", pt.x, pt.y, 1)) on++; else off++;
      }
      check(on >= 6 && off >= 4, "en un tramo supuesto la línea es discontinua (trozos y huecos): " + on + " puntos pintados y " + off + " huecos");
      // entre D y E: nada
      const cut = async (label, least) => {
        const { w, h } = await p.page.locator("#map-stage").boundingBox().then((b) => ({ w: b.width, h: b.height }));
        let bad = 0, samples = 0;
        for (let i = 0; i <= 30; i++) {
          const f = 0.05 + (i / 30) * 0.9;
          if (f > 0.35 && f < 0.45) continue; // cruza la línea C→B2
          const pt = aff(9000 - 7500 * f, 3000 + 6000 * f);
          if (pt.x < 4 || pt.y < 4 || pt.x > w - 4 || pt.y > h - 4) continue;
          samples++;
          if (await sampleCanvas(p, "#history-route", pt.x, pt.y, 2)) bad++;
        }
        check(samples >= least && bad === 0, "entre D y E (un corte) no hay línea" + label + ": " + bad + " de " + samples + " puntos pintados");
      };
      await cut("", 27);
      await p.page.evaluate(() => document.getElementById("zoom-in").click());
      await tick(p, 150);
      const spot = await freeSpot(p, true);
      await p.page.mouse.move(spot.x, spot.y);
      await p.page.mouse.down();
      await p.page.mouse.move(spot.x + 40, spot.y + 25, { steps: 4 });
      await p.page.mouse.up();
      await tick(p, 200);
      aff = affineFrom(await stopCenters(p));
      await cut(" tras acercar y mover el mapa", 10);
    } finally { await p.close(); }
  });

  await part("V7 · flechas", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      let aff = affineFrom(await stopCenters(p));
      check(!!aff, "las paradas sueltas permiten situar puntos del mapa");
      if (!aff) return;
      const checkArrows = async (label) => {
        const a = aff(3000, 3000), b = aff(6000, 3000);
        const prof = await thicknessProfile(p, "#history-route", a.x, a.y, b.x, b.y);
        const an = analyzeArrows(prof);
        if (!an) { check(false, label + ": no se pudo medir el ancho de la línea"); return; }
        const need = Math.max(1, Math.floor(an.lenCss / 160));
        check(an.arrows.length >= need, label + ": el tramo recto A→B mide " + Math.round(an.lenCss) + " px y lleva al menos una punta de flecha, y una cada 160 px si es largo (" + need + "); se vieron: " + an.arrows.length + " (ancho base " + an.med + ")");
        check(an.arrows.every((r) => r.back), label + ": la parte ancha de cada flecha mira hacia atrás (apunta hacia donde iba); se vio: " + JSON.stringify(an.arrows.map((r) => ({ c: Math.round(r.centroid * 10) / 10, m: Math.round(r.mid * 10) / 10 }))));
      };
      await checkArrows("a 100 %");
      // llevar el tramo A→B al centro y acercar, que es alrededor del centro: así sigue a la vista
      const stage = await p.page.evaluate(() => { const r = document.querySelector("#map-stage").getBoundingClientRect(); return { w: r.width, h: r.height }; });
      const middle = aff(4500, 3000), spot = await freeSpot(p, true);
      await p.page.mouse.move(spot.x, spot.y);
      await p.page.mouse.down();
      await p.page.mouse.move(spot.x + stage.w / 2 - middle.x, spot.y + stage.h / 2 - middle.y, { steps: 5 });
      await p.page.mouse.up();
      await tick(p, 120);
      await p.page.locator("#zoom-in").click();
      await p.page.locator("#zoom-in").click();
      await tick(p, 150);
      aff = affineFrom(await stopCenters(p));
      check([aff(3000, 3000), aff(6000, 3000)].every((q) => q.x > 0 && q.y > 0 && q.x < stage.w && q.y < stage.h), "tras acercar, el tramo A→B sigue entero a la vista");
      await checkArrows("con más zoom (" + (await zoomLevel(p)) + " %)");
    } finally { await p.close(); }

    const p2 = await openVista(open, { overrides: { day1: () => straightBody() } });
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      const c = await stopCenters(p2);
      const a = c["0"], b = c["2"];
      check(!!a && !!b, "la ruta de 300 tramos tiene sus dos paradas");
      if (a && b) {
        const prof = await thicknessProfile(p2, "#history-route", a.x, a.y, b.x, b.y);
        const an = analyzeArrows(prof);
        const need = Math.max(1, Math.floor((an ? an.lenCss : 0) / 160));
        check(!!an && an.arrows.length >= need, "una ruta de 300 tramos también lleva flechas a lo largo de todo su tramo recto (" + Math.round(an ? an.lenCss : 0) + " px, hacían falta " + need + "); se vieron: " + (an ? an.arrows.length : 0));
        check(!!an && an.arrows.every((r) => r.back), "y todas apuntan hacia donde iba");
      }
    } finally { await p2.close(); }
  });

  for (const [name, points, stops, guessed, phone] of [
    ["una curva suave", ARC], ["una curva suave supuesta", ARC, undefined, true], ["tramos cortos en zigzag", zigzag(26)], ["tramos cortos en zigzag, en el móvil", zigzag(12), undefined, false, true],
    ["siete paradas en fila", BEADS, [0, 10, 20, 30, 40, 50, 60]],
  ]) await part("V7 · " + name, async (check) => {
    const p = await openVista(open, { overrides: { day1: () => windingBody(points, stops, guessed) }, ...(phone ? { width: 390, height: 844, touch: true } : {}) });
    try {
      await enter(p, "Ana", !!phone);
      await ready(p);
      await p.page.locator("#history-older")[phone ? "tap" : "click"]();
      await ready(p);
      const c = Object.values(await stopCenters(p)), first = c[0], last = c.at(-1), from = points[0], to = points.at(-1);
      check(c.length === (stops || [0, 1]).length, "salen sus paradas; se vieron: " + c.length);
      const scale = (last.x - first.x) / (to[0] - from[0]);
      const { lenCss, samples, stray } = await routeProfile(p, points.map(([x, z]) => [first.x + (x - from[0]) * scale, first.y - (z - from[1]) * scale]));
      check(stray.length === 0, "todo lo pintado está sobre la ruta, también las flechas; a más de 10 px: " + stray.length + " píxeles, por ejemplo en " + JSON.stringify(stray[0]));
      const { arrows, med } = analyzeArrows({ lenCss, samples });
      check(arrows.every((r) => r.back), "todas las flechas apuntan hacia donde iba");
      // La ruta a la vista: lo que no tapa ninguna parada.
      const covered = (q) => c.some((s) => Math.abs(q.x - s.x) <= s.w / 2 && Math.abs(q.y - s.y) <= s.h / 2);
      const seen = [];
      for (const q of samples) { if (covered(q)) seen.push([]); else (seen.at(-1) || seen[seen.push([]) - 1]).push(q); }
      const spots = arrows.map((r) => samples[Math.round(r.mid)]);
      check(spots.every((q) => !covered(q)), "ninguna flecha queda debajo de una parada");
      for (const piece of seen.filter((s) => s.length >= 60)) {
        const inside = arrows.map((r) => r.mid).filter((m) => m >= piece[0].s && m <= piece.at(-1).s), marks = [piece[0].s, ...inside, piece.at(-1).s];
        const gap = Math.max(...marks.slice(1).map((m, i) => m - marks[i]));
        check(inside.length >= 1 && gap <= 165, "en " + piece.length + " px de ruta a la vista hay una flecha cada 160 px como mucho; se vieron " + inside.length + " y un trecho de " + Math.round(gap) + " px sin ninguna (ancho base " + med + ")");
      }
    } finally { await p.close(); }
  });

  // ---- la segunda vuelta ------------------------------------------------------------------------
  await part("V2 · lista y fallos", async (check) => {
    let fail = true;
    const p = await openVista(open, { overrides: { run0: () => fail ? { status: 500, body: {} } : RUN[0]() } });
    try {
      await enter(p);
      await ready(p);
      const summary = p.page.locator("#history-spans summary"), isOpen = () => p.page.locator("#history-spans").evaluate((d) => d.open);
      await summary.click();
      await tick(p);
      check(await isOpen(), "la lista de días se abre");
      await p.page.keyboard.press("Escape");
      await tick(p);
      check(await p.page.locator("#map-history").isVisible() && !(await isOpen()), "Escape con la lista abierta solo cierra la lista");
      check(await p.page.evaluate(() => document.activeElement?.matches("#history-spans summary")), "y el foco vuelve a su botón");
      if (await p.page.locator("#map-history").isHidden()) return;
      await p.page.locator("#history-tab-runs").click();
      await p.until(async () => await p.page.locator("#history-retry").count() > 0);
      check(await p.page.locator("#history-older").isDisabled() && await p.page.locator("#history-newer").isDisabled(), "si la run no ha cargado, no hay anterior ni siguiente");
      fail = false;
      await p.page.locator("#history-retry").click();
      await ready(p);
      check(await p.page.locator("#history-older").isEnabled(), "al cargar, sí hay anterior");
      await p.page.keyboard.press("Escape");
      await tick(p);
      check(await p.page.locator("#map-history").isHidden(), "Escape sin la lista abierta sale de la historia");
    } finally { await p.close(); }
  });

  await part("V3 · run abierta", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      const now = norm(await text(p, "#history-current"));
      check(/^desde\b/i.test(now) && hasDate(now, RUNS[0].start) && hasTimeAt(now, RUNS[0].start), "una run abierta dice desde cuándo («Desde 21 dic · 21:12»); se vio: " + now);
      await p.page.locator("#history-older").click();
      await ready(p);
      const old = norm(await text(p, "#history-current"));
      check(!/desde/i.test(old), "y una cerrada, de cuándo a cuándo; se vio: " + old);
    } finally { await p.close(); }
  });

  await part("V4 · con y sin eventos", async (check) => {
    const p = await openVista(open, { overrides: { day1: () => betweenBody() } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const steps = [];
      for (let i = 0; i < 7; i++) steps.push(await stepText(p, i));
      check(/\b1 golpe\b/.test(steps[1]), "un camino en el que le dieron lo dice («1 golpe»); se vio: " + steps[1]);
      check(/menos de 1 min/.test(steps[1]) && !/\b0 min/.test(steps[1]), "20 segundos son «menos de 1 min»; se vio: " + steps[1]);
      check(/2 saltos de posición/.test(steps[3]), "con saltos, «2 saltos de posición»; se vio: " + steps[3]);
      check(/^Fuera\b/.test(steps[5]) && /1 cambio de grupo/.test(steps[5]), "un rato fuera en el que salió del grupo lo dice («1 cambio de grupo»); se vio: " + steps[5]);
      const chevron = (i) => stepBtn(p, i).evaluate((b) => [...b.querySelectorAll("svg")].some((s) => { const c = getComputedStyle(s); return s.innerHTML.includes("m6 9 6 6 6-6") && s.getClientRects().length > 0 && c.visibility !== "hidden" && c.opacity !== "0"; }));
      check(await chevron(0) && await chevron(1) && await chevron(5), "los pasos con eventos llevan la punta de desplegar");
      check(!(await chevron(3)), "un paso sin eventos no la lleva");
      await stepBtn(p, 3).click();
      await tick(p, 150);
      check(await stepBtn(p, 3).getAttribute("aria-current") === "true", "aunque se puede elegir igual");
    } finally { await p.close(); }
  });

  await part("V5 · medianoche", async (check) => {
    const t = at(21, 22, 30), evs = [600, 3000].map((s, i) => ({ t: t + s, kind: "take", category: "item", role: "self", important: false, text: "cogió Lata " + (i + 1), pos: G }));
    const night = () => ({ ...RUN[0](), events: evs, track: [[t, ...G], [t + 3600, ...G]], cuts: [0], guesses: [], steps: V.tell([place(t, t + 3600, ["spawn", "stop", "now"], G)], evs) });
    const p = await openVista(open, { overrides: { run0: night } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      await stepBtn(p, 0).click();
      await tick(p, 150);
      const rows = (await p.page.locator("#history-events .history-event").allInnerTexts()).map(norm);
      check(rows.length === 2 && hasDate(rows[1], t + 3000) && hasTimeAt(rows[1], t + 3000), "si el paso pasa de un día a otro, el evento de después de medianoche lleva su fecha; se vio: " + JSON.stringify(rows));
    } finally { await p.close(); }
  });

  await part("V6 · a la vista", async (check) => {
    const b = DAY[1](), stop = b.steps[6];
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      await stepBtn(p, 6).click();
      await tick(p, 150);
      await p.page.locator("#history-minute").click();
      await tick(p, 150);
      await setBar(p, offsetAtTime(b, stop.since + 1500));
      await p.painted();
      await tick(p, 200);
      let row = await chosenRow(p);
      check(/cogió Caja \d+/.test(row.text) && row.seen, "al soltar la barra, el evento marcado queda a la vista en la lista; se vio: " + JSON.stringify(row));
      const chosen = norm(await text(p, "#history-selection"));
      check(/\b\d{2}:\d{2}:\d{2}\b/.test(chosen), "el evento elegido lleva su hora; se vio: " + chosen);
      for (let i = 0; i < 9; i++) await p.page.locator("#history-next").click();
      await p.painted();
      await tick(p, 200);
      row = await chosenRow(p);
      check(/cogió Caja \d+/.test(row.text) && row.seen, "y al pasar de evento en evento con →; se vio: " + JSON.stringify(row));
    } finally { await p.close(); }
  });

  await part("V6 · a la vista en el móvil", async (check) => {
    const p = await openVista(open, { width: 390, height: 844, touch: true });
    try {
      await enter(p, "Ana", true);
      await ready(p);
      await p.page.locator("#history-older").tap();
      await ready(p);
      await stepBtn(p, 6).tap();
      await tick(p, 200);
      for (const n of [15, 40]) {
        const target = p.page.locator("#history-events .history-event").nth(n - 1);
        await target.evaluate((b) => b.scrollIntoView({ block: "center" }));
        await tick(p, 100);
        await target.tap();
        await p.painted();
        await tick(p, 300);
        const row = await chosenRow(p);
        check(row.text.includes("cogió Caja " + n) && row.seen, "al tocar el evento " + n + " sigue a la vista, sin saltar al principio del paso; se vio: " + JSON.stringify(row));
        check(await inSight(p, "#history-selection"), "y su detalle, con «Copiar», se ve a la vez");
      }
    } finally { await p.close(); }
  });

  await part("V6 · muchos en un sitio", async (check) => {
    const p = await openVista(open, { overrides: { day1: () => crowdBody() } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      await stepBtn(p, 0).click();
      await tick(p, 200);
      await p.page.locator("#history-events .history-event").filter({ hasText: "salió del grupo" }).click();
      await tick(p, 150);
      for (const id of ["#zoom-out", "#zoom-out", "#zoom-in"]) {
        await p.page.locator(id).click();
        await tick(p, 200);
      }
      const off = await p.page.evaluate(() => {
        const mid = (n) => { const r = n.getBoundingClientRect(); return r.left + r.width / 2; };
        return mid(document.querySelector(".history-mark")) - mid(document.querySelector('#history-stops .history-stop[data-step="0"]'));
      });
      check(Math.abs(off) <= 3, "con 70 eventos en un sitio y uno elegido sin posición, la marca sigue en su sitio al cambiar el zoom; se ha ido " + Math.round(off) + " px");
    } finally { await p.close(); }
  });

  await part("V8 · en su sitio", async (check) => {
    const p = await openVista(open, { overrides: { day1: () => stopsBody([[3000, 3000], [3500, 3000], [9000, 3000], [12000, 9000]]) } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const px = async (x) => { const c = await stopCenters(p); return c["4"].x + (x - 9000) * (c["6"].x - c["4"].x) / 3000; };
      let c = await stopCenters(p);
      check(c["0"] && !c["2"] && Math.abs(c["0"].x - await px(3250)) <= 4, "un grupo va en el centro de sus paradas; está a " + Math.round(c["0"].x - await px(3250)) + " px");
      await stepBtn(p, 2).click();
      await tick(p, 150);
      await p.page.locator("#fit-map").click();
      await tick(p, 200);
      c = await stopCenters(p);
      check(c["2"] && Math.abs(c["2"].x - await px(3500)) <= 3, "con una de ellas elegida, va encima de esa; está a " + (c["2"] ? Math.round(c["2"].x - await px(3500)) : "?") + " px");
    } finally { await p.close(); }

    const p2 = await openVista(open, { overrides: { day1: () => duelBody() } });
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      const names = await p2.page.locator("#history-stops .history-stop[data-cluster]").evaluate((b) => [...b.querySelectorAll("[aria-label]")].filter((n) => n.getBoundingClientRect().width).map((n) => n.getAttribute("aria-label")));
      check(names.some((n) => /baja/i.test(n)) && names.some((n) => /muerte/i.test(n)), "un grupo con una baja y una muerte lleva los dos iconos; se vio: " + JSON.stringify(names));
    } finally { await p2.close(); }
  });

  await part("V10 · cuántos", async (check) => {
    const cut = () => { const b = DAY[1](); return { ...b, events: b.events.filter((e) => e.kind !== "hit"), truncated: true }; };
    const p = await openVista(open, { overrides: { day1: cut, other: () => { const b = cut(), s = b.steps[2]; return { ...b, since: s.since, until: s.until, events: b.events.filter((e) => e.t >= s.since && e.t <= s.until) }; } } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      check(/\beventos\b/i.test(norm(await text(p, "#history-filters"))), "junto al filtro se lee qué filtra («Eventos»); se vio: " + norm(await text(p, "#history-filters")));
      await p.page.locator("#history-filter").selectOption("combat");
      await tick(p, 150);
      const box = norm(await text(p, "#history-filters"));
      check(/\b4 de 13 pasos\b/.test(box), "con «Combate» dice cuántos pasos tienen algo («4 de 13 pasos»); se vio: " + box);
      const dim = (i) => p.page.locator(`#history-steps li[data-step="${i}"]`).evaluate((li) => li.hasAttribute("data-empty"));
      check(!(await dim(2)) && await dim(0), "en un tramo recortado manda el resumen del paso: donde consta un golpe no se apaga, aunque no haya llegado");
      await stepBtn(p, 2).click();
      await ready(p);
      const li = norm(await text(p, '#history-steps li[data-step="2"]'));
      check(/se ven 4 de 5/i.test(li) && /entre los que se ven/i.test(li) && !/en este intervalo/i.test(li), "y si faltan eventos no dice que no haya ninguno, sino que no lo hay entre los que se ven; se vio: " + li);
    } finally { await p.close(); }
  });

  await part("V13 · fuera", async (check) => {
    const p = await openVista(open, { overrides: { day1: () => betweenBody() } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-minute").click();
      await tick(p, 150);
      const paint = await p.page.locator("#history-cursor").evaluate((n) => getComputedStyle(n).backgroundColor);
      check(/transparent|, 0\)/.test(paint), "sobre una parada, el cursor deja ver su número también sin ningún paso elegido; su fondo: " + paint);
      await p.page.locator("#history-older").click();
      await ready(p);
      if (await p.page.locator("#history-clock").isHidden()) await p.page.locator("#history-minute").click();
      await stepBtn(p, 5).click();
      await tick(p, 200);
      check(await p.page.locator("#history-cursor").evaluate((n) => n.classList.contains("is-gap")), "mientras estaba fuera, el cursor lo dice aunque volviera al mismo sitio (is-gap)");
      const where = norm(await text(p, "#history-position"));
      check(/última conocida hace/i.test(where), "y la posición es la última conocida; se vio: " + where);
    } finally { await p.close(); }
  });

  await part("V14 · se cierra", async (check) => {
    // La run que se está viendo acaba entre una petición y otra, y empieza la siguiente.
    const born = NOW + 600, later = NOW + 1200, until = born - .001;
    const closed = { ...RUNS[0], open: false, until, end: NOW + 300, deaths: 1, death: { t: NOW + 300, text: KILLED, other: { steam64: BERTO, name: "Berto" } } };
    const runs = [{ ...RUNS[0], since: born, start: born, until: later, played: 600, meters: 0, sessions: 1, events: 0 }, closed, RUNS[1], RUNS[2]];
    let over = false;
    const ended = (whole) => {
      const b = RUN[0](), steps = copy(b.steps);
      Object.assign(steps.at(-1), { until: NOW + 300, tags: ["stop", "death"] });
      if (whole) steps.push({ kind: "away", why: "dead", since: NOW + 300.001, until, events: 0, counts: {} },
        { kind: "place", since: born, until: later, tags: ["spawn", "now"], pos: [9000, 9000], base: null, kills: 0, events: 0, counts: {}, n: 5, place: 9 });
      return { ...b, until: whole ? later : until, steps, runs };
    };
    const p = await openVista(open, { overrides: {
      run0: () => over ? ended(true) : RUN[0](),
      other: (ctx) => Math.abs(Number(ctx.url.searchParams.get("until")) - until) < .001 ? ended(false) : { status: 400, body: {} },
    } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      over = true;
      await p.page.evaluate(() => document.getElementById("refresh").click());
      await p.until(async () => /asesinado/.test(await text(p, "#history-current")));
      await ready(p);
      const now = norm(await text(p, "#history-current"));
      check(/asesinado/.test(now) && !/^desde/i.test(now), "si la run ha acabado entretanto, arriba sale su final; se vio: " + now);
      const count = await p.page.locator("#history-steps li[data-step]").count();
      check(count === 7, "y solo se ven sus pasos (7), no los de la run siguiente; se vieron: " + count);
      check(await p.page.locator("#history-newer").isEnabled(), "a la nueva se llega con «Run siguiente»");
    } finally { await p.close(); }
  });

  await part("V14 · recortado", async (check) => {
    const p = await openVista(open, { overrides: { day1: () => truncatedDay(), other: () => stepWindowBody(0) } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      await stepBtn(p, 6).click();
      await p.until(async () => await p.page.locator("#history-events .history-event").count() === 100);
      await p.page.locator('#history-steps li[data-step="6"] button[data-page]').filter({ hasText: /siguientes/i }).first().click();
      await tick(p, 150);
      await p.page.locator("#history-events .history-event").filter({ hasText: "cogió Caja 110" }).click();
      await tick(p, 150);
      const n = routeCalls(p).length;
      await p.page.evaluate(() => document.getElementById("refresh").click());
      await p.until(async () => routeCalls(p).length >= n + 2);
      await ready(p);
      const row = await chosenRow(p), li = norm(await text(p, '#history-steps li[data-step="6"]'));
      check(/cogió Caja 110/.test(row.text), "al actualizar con un paso recortado abierto sigue elegido el mismo evento; se vio: " + (row.text || "ninguno"));
      check(/101 a 120 de 120/.test(li), "y en la misma página; se vio: " + li.slice(0, 80));
      const fresh = routeCalls(p).map((c) => new URLSearchParams(c.search).get("fresh"));
      check(fresh.every((value, i) => value === (i === n ? "1" : null)), "«Actualizar» pide la historia calculada de nuevo (fresh=1), y nada más lo pide; se vio: " + JSON.stringify(fresh));
    } finally { await p.close(); }
  });

  await part("V14 · reintentar", async (check) => {
    let answer = null;
    const p = await openVista(open, { overrides: { day0: () => answer ? answer() : DAY[0]() } });
    try {
      await enter(p);
      await ready(p);
      answer = () => ({ status: 500, body: {} });
      await p.page.evaluate(() => document.getElementById("refresh").click());
      await p.until(async () => await p.page.locator("#history-retry").count() > 0);
      const hold = deferred();
      answer = () => hold.promise;
      await p.page.locator("#history-retry").click();
      await tick(p, 150);
      const status = norm(await text(p, "#history-status"));
      check(/actualizando/i.test(status), "mientras reintenta lo dice («Actualizando historia…»); se vio: " + status);
      check(await p.page.locator("#history-steps li[data-step]").count() === 3, "y sigue lo de antes");
      hold.resolve({ status: 500, body: {} });
      await p.until(async () => await p.page.locator("#history-retry").count() > 0);
      check(/no se pudo actualizar/i.test(norm(await text(p, "#history-status"))), "si vuelve a fallar, lo dice otra vez y se puede volver a intentar");
    } finally { await p.close(); }
  });

  for (const [width, height] of [[390, 844], [360, 640]]) await part(`V16 · de quién es · ${width}`, async (check) => {
    const p = await openVista(open, { width, height, touch: true });
    try {
      await enter(p, "Ana", true);
      await ready(p);
      await p.page.locator("#history-older").tap();
      await ready(p);
      await stepBtn(p, 8).tap();
      await tick(p, 300);
      const seen = await p.page.evaluate(() => {
        const shown = (n) => { const r = n.getBoundingClientRect(), hit = r.width && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!hit && (n.contains(hit) || hit.contains(n)); };
        const walker = document.createTreeWalker(document.querySelector("#tab-map"), NodeFilter.SHOW_TEXT), words = [];
        while (walker.nextNode()) { const n = walker.currentNode; if (n.data.trim() && !n.parentElement.closest("#history-steps, #map-stage button") && shown(n.parentElement)) words.push(n.data.trim()); }
        return { exit: shown(document.querySelector("#history-exit")), key: shown(document.querySelector("#history-key")), words: words.join(" ") };
      });
      check(/\bAna\b/.test(seen.words) && hasDate(seen.words, at(21, 18)), "al bajar por los pasos se sigue viendo de quién es y qué día («Ana», «21 dic»); a la vista: " + seen.words.slice(0, 160));
      check(!seen.key, "la leyenda no se queda fija al bajar");
      check(seen.exit, "«Salir» sigue a la vista");
      if (!seen.exit) return;
      await p.page.locator("#history-exit").tap();
      await tick(p, 150);
      check(await p.page.locator("#map-history").isHidden(), "y funciona desde ahí");
    } finally { await p.close(); }
  });

  await part("V18 · leyenda", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      const key = norm(await text(p, "#history-key"));
      for (const word of [/primera/i, /última/i, /\bbaja\b/i, /\bmuerte\b/i]) check(word.test(key), "la leyenda explica también la primera y la última parada, la baja y la muerte; falta " + word + " en: " + key);
    } finally { await p.close(); }
  });

  await part("V7 · contraste", async (check) => {
    const withImage = ({ recorded }) => { const m = panelMap({ recorded }); m.has_image = true; return m; };
    // la imagen del terreno se prepara antes de abrir el mapa: oscura a la izquierda y clara a la derecha
    const p = await open({ clock: true, answers: { [MAP_KEY]: withImage, [HKEY]: respond(), [HKEY_B]: respond() } });
    try {
      const png = await p.page.evaluate(() => {
        const c = document.createElement("canvas"), ctx = c.getContext("2d");
        c.width = c.height = 256;
        ctx.fillStyle = "#192613"; ctx.fillRect(0, 0, 256, 256);
        ctx.fillStyle = "#ebe4bc"; ctx.fillRect(Math.round(256 * .3), 0, 256, 256);
        return c.toDataURL().split(",")[1];
      });
      await p.page.route("**/map/image", (r) => r.fulfill({ contentType: "image/png", body: Buffer.from(png, "base64") }));
      await p.tab("map");
      await p.page.waitForSelector(PLAYER, { state: "attached" });
      await tick(p, 120);
      await p.until(async () => {
        const light = await p.page.evaluate(() => {
          const t = document.querySelector("#terrain"), c = t.getContext("2d");
          if (!t.width) return false;
          const px = c.getImageData(t.width - 5, Math.floor(t.height / 2), 1, 1).data;
          return px[0] > 225 && px[1] > 220 && px[2] > 170;
        });
        return light;
      });
      await tick(p, 120);
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const aff = affineFrom(await stopCenters(p));
      check(!!aff, "las paradas sueltas permiten situar puntos del mapa");
      if (!aff) return;
      const dark = aff(4500, 3000), light = aff(6000, 4500); // sobre el terreno oscuro y sobre el claro
      for (const theme of ["dark", "light"]) {
        await p.page.locator(`.theme-switch input[value="${theme}"]`).evaluate((n) => n.click());
        await tick(p, 150);
        const d = await contrastAt(p, dark.x, dark.y), l = await contrastAt(p, light.x, light.y);
        check(d.painted && d.best >= 3, "tema " + theme + ": la ruta se lee sobre el terreno oscuro (contraste ≥ 3:1); se vio " + d.best + " " + JSON.stringify(d.bestColor) + " sobre " + JSON.stringify(d.terrain));
        check(l.painted && l.best >= 3, "tema " + theme + ": la ruta se lee sobre el terreno claro (contraste ≥ 3:1); se vio " + l.best + " " + JSON.stringify(l.bestColor) + " sobre " + JSON.stringify(l.terrain));
      }
    } finally { await p.close(); }
  });

  await part("V8", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      // día 22: tamaños de parada según el tiempo (F, 5 min; G, 1 h 30 min)
      const c22 = await stopCenters(p);
      const fv = c22["0"], gv = c22["2"];
      check(!!fv && !!gv, "el día 22 tiene sus dos paradas");
      if (fv && gv) {
        check(fv.w >= 25.5 && fv.w <= 44.5 && gv.w >= 25.5 && gv.w <= 44.5, "las paradas miden entre 26 y 44 px; se midieron: " + fv.w + " y " + gv.w);
        check(gv.w >= fv.w + 6, "más grande cuanto más tiempo estuvo (1 h 30 min frente a 5 min); se midieron: " + gv.w + " y " + fv.w);
      }

      await p.page.locator("#history-older").click();
      await ready(p);
      // día 21: B y B2 se pisan → un grupo con sus números
      const stops = await p.page.evaluate(() => Array.from(document.querySelectorAll("#history-stops .history-stop")).map((b) => {
        const r = b.getBoundingClientRect();
        return { step: b.dataset.step, cluster: b.dataset.cluster ? Number(b.dataset.cluster) : 0, text: b.textContent.trim(), w: r.width, h: r.height, label: b.getAttribute("aria-label") || "" };
      }));
      const totalStops = stops.reduce((a, s) => a + (s.cluster || 1), 0);
      check(totalStops === 7, "cada sitio con posición del día 21 está en una parada y solo una (7); se contaron: " + totalStops);
      const nums = [];
      for (const s of stops) for (const m of s.text.match(/\d+/g) || []) nums.push(Number(m));
      nums.sort((a, b) => a - b);
      check(JSON.stringify(nums) === JSON.stringify([1, 2, 3, 4, 5, 6, 7]), "las paradas llevan sus números (1 a 7); se vieron: " + JSON.stringify(nums));
      const cl = stops.find((s) => s.cluster);
      check(!!cl && cl.cluster === 2, "los que se pisan salen juntos en uno con data-cluster=2; se vio: " + JSON.stringify(cl && { c: cl.cluster, t: cl.text }));
      check(!!cl && /\b2\b/.test(cl.text) && /\b4\b/.test(cl.text), "el grupo dice los números de sus paradas («2 · 4»); se vio: " + (cl && cl.text));
      check(stops.every((s) => s.cluster || (s.w >= 25.5 && s.w <= 44.5)), "en el día 21 todas las paradas miden entre 26 y 44 px; se vieron: " + JSON.stringify(stops.map((s) => Math.round(s.w))));

      // cada pulsación pasa al siguiente
      const clLoc = p.page.locator("#history-stops .history-stop[data-cluster]");
      await clLoc.dispatchEvent("click");
      await tick(p, 150);
      check((await stepBtn(p, 2).getAttribute("aria-expanded")) === "true", "la primera pulsación del grupo elige la primera parada (paso 2)");
      check((await clLoc.getAttribute("aria-current")) === "true", "y el grupo queda marcado");
      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      await p.page.locator("#history-stops .history-stop[data-cluster]").dispatchEvent("click");
      await tick(p, 150);
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true" && (await stepBtn(p, 2).getAttribute("aria-expanded")) === "false", "la segunda pulsación pasa al siguiente (paso 6)");
      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      await p.page.locator("#history-stops .history-stop[data-cluster]").dispatchEvent("click");
      await tick(p, 150);
      check((await stepBtn(p, 2).getAttribute("aria-expanded")) === "true", "y la tercera vuelve al primero (paso 2)");

      // la muerte y la baja se distinguen por algo más que el color
      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      const icons = await p.page.evaluate(() => {
        const out = {};
        for (const b of document.querySelectorAll("#history-stops .history-stop")) {
          const ic = Array.from(b.querySelectorAll("svg, img, [data-icon], [role=img]")).find((n) => (n.getAttribute("aria-label") || n.getAttribute("title") || "").trim().length > 0 || n.tagName === "IMG" || n.tagName === "svg");
          out[b.dataset.step] = ic ? (ic.getAttribute("aria-label") || ic.getAttribute("title") || ic.tagName) : null;
          if (b.classList.contains("is-first")) out.first = b.getAttribute("aria-label");
          if (b.classList.contains("is-last")) out.last = b.getAttribute("aria-label");
        }
        return out;
      });
      check(!!icons["4"], "donde mató (C, paso 4) la parada lleva además un icono con nombre, no solo color; se vio: " + JSON.stringify(icons["4"]));
      check(!!icons["8"], "donde murió (D, paso 8) la parada lleva además un icono con nombre, no solo color; se vio: " + JSON.stringify(icons["8"]));
      check(!icons["10"], "una parada normal (E, paso 10) no lleva ese icono");
      const firstLabel = icons.first || "";
      const lastLabel = icons.last || "";
      const aLab = stops.find((s) => s.step === "0"), fLab = stops.find((s) => s.step === "12");
      check(/primera/i.test(aLab ? aLab.label : "") || /primera/i.test(firstLabel), "la primera parada se distingue");
      check(/última/i.test(fLab ? fLab.label : "") || /última/i.test(lastLabel), "la última parada se distingue");
    } finally { await p.close(); }

    const p2 = await openVista(open, { overrides: { day1: () => spreadBody() } });
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      const before = await p2.page.evaluate(() => Array.from(document.querySelectorAll("#history-stops .history-stop")).map((b) => ({ step: b.dataset.step, cluster: b.dataset.cluster || "", text: b.textContent.trim() })));
      check(before.length === 1 && before[0].cluster === "2", "dos paradas a 400 m salen juntas en un grupo al abrir; se vio: " + JSON.stringify(before));
      for (let i = 0; i < 5; i++) await p2.page.locator("#zoom-in").click();
      await tick(p2, 150);
      const after = await p2.page.evaluate(() => Array.from(document.querySelectorAll("#history-stops .history-stop")).map((b) => ({ step: b.dataset.step, cluster: b.dataset.cluster || "", text: b.textContent.trim() })));
      check(after.length === 2 && after.every((s) => !s.cluster), "al acercar las paradas a más de unos metros se separan en dos; se vio: " + JSON.stringify(after) + " (zoom " + (await zoomLevel(p2)) + " %)");
    } finally { await p2.close(); }
  });

  await part("V8 · juntas", async (check) => {
    const near = (n, x, z) => Array.from({ length: n }, (_, i) => [x + i * 30, z]);
    // 1 a 4 juntas; 5 sola; 6, 7 y 9 juntas, con la 8 en otro sitio; y 10, 12, 14 y 16 juntas, ninguna seguida de otra.
    const spots = [...near(4, 3000, 3000), [9000, 3000], ...near(2, 3000, 9000), [9000, 9000], [3060, 9000], [6000, 12500], [12500, 3000], [6030, 12500], [12500, 6000], [6060, 12500], [12500, 9000], [6090, 12500]];
    const p = await openVista(open, { overrides: { day1: () => stopsBody(spots) } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const read = () => p.page.evaluate(() => [...document.querySelectorAll("#history-stops .history-stop")].map((b) => ({ step: Number(b.dataset.step), n: Number(b.dataset.cluster || 1), text: b.textContent.trim(), w: Math.round(b.getBoundingClientRect().width) })));
      const all = await read(), of = (n) => all.find((s) => s.step === (n - 1) * 2) || {};
      check(all.reduce((a, s) => a + s.n, 0) === spots.length, "cada sitio está en una parada y solo una");
      check(of(1).text === "1–4" && of(1).n === 4, "los números seguidos salen como intervalo («1–4»); se vio: " + JSON.stringify(of(1)));
      check(of(1).w <= 60, "y así ocupan poco (60 px o menos); se midieron: " + of(1).w);
      check(of(6).text === "6–7 · 9" && of(6).n === 3, "con uno suelto, «6–7 · 9»; se vio: " + JSON.stringify(of(6)));
      check(of(10).text === "10 · 12 · +2" && of(10).n === 4, "a partir de tres trozos, los dos primeros y cuántos faltan; se vio: " + JSON.stringify(of(10)));
      const group = p.page.locator("#history-stops .history-stop[data-cluster]").first();
      for (const n of [1, 2, 3]) {
        await group.dispatchEvent("click");
        await tick(p, 150);
        const now = (await read()).find((s) => s.step === (n - 1) * 2);
        check(!!now && now.text === n + " · +3", "al elegir una de ellas se lee su número y cuántas más hay («" + n + " · +3»); se vio: " + JSON.stringify(now));
      }
    } finally { await p.close(); }
  });

  await part("V9", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const insideStage = async (only) => p.page.evaluate((only) => {
        const st = document.querySelector("#map-stage").getBoundingClientRect();
        const bad = [];
        for (const b of document.querySelectorAll("#history-stops .history-stop")) {
          if (only && only.indexOf(b.dataset.step) < 0) continue;
          const r = b.getBoundingClientRect();
          if (r.left < st.left - 1.5 || r.top < st.top - 1.5 || r.right > st.right + 1.5 || r.bottom > st.bottom + 1.5) bad.push({ step: b.dataset.step, l: Math.round(r.left - st.left), t: Math.round(r.top - st.top), r: Math.round(r.right - st.right), b: Math.round(r.bottom - st.bottom) });
        }
        return bad;
      }, only || null);
      let bad = await insideStage();
      check(bad.length === 0, "al abrir el día caben todas las paradas en el mapa; fuera: " + JSON.stringify(bad));
      const c0 = await stopCenters(p);
      const aff = affineFrom(c0);
      check(!!aff, "las paradas sueltas permiten situar puntos del mapa");
      if (aff) {
        const st = await p.page.evaluate(() => { const r = document.querySelector("#map-stage").getBoundingClientRect(); return { w: r.width, h: r.height }; });
        const body21 = DAY[1]();
        let out = 0;
        for (const pt of body21.track) { const q = aff(pt[1], pt[2]); if (q.x < -1.5 || q.y < -1.5 || q.x > st.w + 1.5 || q.y > st.h + 1.5) out++; }
        check(out === 0, "al abrir el día cabe la ruta entera en el mapa; puntos fuera: " + out + " de " + body21.track.length);
      }
      check((await zoomLevel(p)) <= 800, "el encuadre no pasa de 8 aumentos (" + (await zoomLevel(p)) + " %)");

      // elegir un paso: caben su sitio, sus eventos y su tramo, sin pasar de 8 aumentos
      await stepBtn(p, 12).click();
      await tick(p, 150);
      bad = await insideStage(["12"]);
      check(bad.length === 0, "al elegir el paso de F cabe su parada; fuera: " + JSON.stringify(bad));
      const marksIn = await p.page.evaluate(() => {
        const st = document.querySelector("#map-stage").getBoundingClientRect();
        return Array.from(document.querySelectorAll(".history-mark")).map((b) => { const r = b.getBoundingClientRect(); return r.left >= st.left - 1.5 && r.top >= st.top - 1.5 && r.right <= st.right + 1.5 && r.bottom <= st.bottom + 1.5; });
      });
      check(marksIn.length > 0 && marksIn.every(Boolean), "y caben sus eventos (marcas) en el mapa; se vieron: " + JSON.stringify(marksIn));
      check((await zoomLevel(p)) <= 800, "al elegir un paso no se pasa de 8 aumentos (" + (await zoomLevel(p)) + " %)");

      // elegir un evento: el mapa lo centra, a 4 aumentos o más
      const row = p.page.locator("#history-events .history-event").first();
      await row.click();
      await tick(p, 150);
      const centerDiff = await p.page.evaluate(() => {
        const st = document.querySelector("#map-stage").getBoundingClientRect();
        const mk = document.querySelector(".history-mark[aria-current=\"true\"]") || document.querySelector(".history-mark");
        if (!mk) return null;
        const r = mk.getBoundingClientRect();
        return { dx: Math.round((r.left + r.width / 2 - (st.left + st.width / 2)) * 10) / 10, dy: Math.round((r.top + r.height / 2 - (st.top + st.height / 2)) * 10) / 10 };
      });
      check(!!centerDiff && Math.abs(centerDiff.dx) <= 2 && Math.abs(centerDiff.dy) <= 2, "al elegir un evento el mapa lo centra; se desvía: " + JSON.stringify(centerDiff));
      check((await zoomLevel(p)) >= 400, "al elegir un evento el zoom es de 4 aumentos o más (" + (await zoomLevel(p)) + " %)");

      // mover el mapa a mano y actualizar (abrir la barra) no lo recoloca
      const cBefore = (await stopCenters(p))["12"];
      const { x: px, y: py } = await freeSpot(p);
      await p.page.mouse.move(px, py);
      await p.page.mouse.down();
      await p.page.mouse.move(px + 60, py + 40, { steps: 5 });
      await p.page.mouse.up();
      await tick(p, 120);
      const cMid = (await stopCenters(p))["12"];
      check(!!cBefore && !!cMid && Math.abs((cMid.cx - cBefore.cx) - 60) <= 3 && Math.abs((cMid.cy - cBefore.cy) - 40) <= 3, "arrastrar mueve el mapa a mano; se movió: " + JSON.stringify(cMid && cBefore ? { dx: Math.round((cMid.cx - cBefore.cx) * 10) / 10, dy: Math.round((cMid.cy - cBefore.cy) * 10) / 10 } : null));
      await p.page.locator("#history-minute").click();
      await tick(p, 150);
      const cMid2 = (await stopCenters(p))["12"];
      const zMid = await zoomLevel(p);
      check(!!cMid2 && Math.abs(cMid2.cx - cMid.cx) <= 0.6 && Math.abs(cMid2.cy - cMid.cy) <= 0.6, "si se ha movido el mapa a mano, se queda donde está (abrir la barra no lo recoloca)");
      const cFit = (await stopCenters(p))["12"];
      check(Math.abs(cFit.cx - cMid2.cx) <= 0.6, "las paradas siguen donde el mapa movido las dejó");
      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      bad = await insideStage();
      check(bad.length === 0, "#fit-map vuelve a encuadrar la ruta y todas las paradas; fuera: " + JSON.stringify(bad));
      const cAfter = await stopCenters(p);
      check(!!cAfter["0"] && !!cAfter["12"] && Math.abs(cAfter["12"].cx - c0["12"].cx) <= 2 && Math.abs(cAfter["0"].cx - c0["0"].cx) <= 2, "#fit-map deja la ruta como al abrir");
      check(zMid >= 400, "el zoom no cambió al abrir la barra más allá de lo elegido (" + zMid + " %)");

      // desde lejos, un evento acerca a 4 aumentos; si ya se veía más de cerca, no se aleja
      await stepBtn(p, 2).click();
      await tick(p, 150);
      await p.page.locator("#fit-map").click();
      await tick(p, 150);
      const others = p.page.locator("#history-events .history-event");
      await others.nth(0).click();
      await tick(p, 150);
      check((await zoomLevel(p)) === 400, "desde la ruta entera, elegir un evento acerca a 4 aumentos (" + (await zoomLevel(p)) + " %)");
      for (let i = 0; i < 2; i++) await p.page.locator("#zoom-in").click();
      await tick(p, 150);
      const closer = await zoomLevel(p);
      await others.nth(2).click();
      await tick(p, 150);
      check(closer > 400 && (await zoomLevel(p)) === closer, "si ya se veía más de cerca (" + closer + " %), elegir otro evento no cambia el zoom (" + (await zoomLevel(p)) + " %)");
    } finally { await p.close(); }
  });

  await part("V10", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const filter = p.page.locator("#history-filter");
      const initVal = await filter.inputValue();
      const initLabel = norm(await filter.evaluate((s) => s.selectedOptions[0] ? s.selectedOptions[0].textContent : ""));
      check(initVal === "all" && /todos/i.test(initLabel), "el filtro está de entrada en «Todos»; se vio: " + initVal + " «" + initLabel + "»");
      const opts = await filter.evaluate((s) => Array.from(s.options).map((o) => ({ v: o.value, t: o.textContent.trim() })));
      const find = (v) => opts.find((o) => o.v === v);
      check(!!find("important") && /importantes/i.test(find("important").t), "el filtro ofrece «Importantes»; se vio: " + JSON.stringify(opts));
      check(!!find("combat") && /combate/i.test(find("combat").t), "el filtro ofrece «Combate»; se vio: " + JSON.stringify(opts));
      check(!!find("all") && /todos/i.test(find("all").t), "el filtro ofrece «Todos»; se vio: " + JSON.stringify(opts));

      await filter.selectOption("combat");
      await tick(p, 150);
      const total = await p.page.locator("#history-steps li[data-step]").count();
      check(total === 13, "con «Combate» los pasos siguen saliendo todos (13); se vieron: " + total);
      const info = await p.page.evaluate(() => Array.from(document.querySelectorAll("#history-steps li[data-step]")).map((li) => ({ step: Number(li.dataset.step), empty: li.hasAttribute("data-empty") })));
      const empty = info.filter((s) => s.empty).map((s) => s.step);
      check(JSON.stringify(empty) === JSON.stringify([0, 1, 3, 5, 6, 9, 10, 11, 12]), "con «Combate» se apagan los pasos sin combate (data-empty): 0,1,3,5,6,9,10,11,12; se vieron: " + JSON.stringify(empty));
      await stepBtn(p, 0).click();
      await tick(p, 150);
      const li0 = norm(await text(p, '#history-steps li[data-step="0"]'));
      check(/no hay eventos/i.test(li0), "un paso apagado dice, al abrirlo, que no hay eventos con ese filtro; se vio: " + li0);

      // «Combate» deja dos golpes en su camino (el camino antes de morir: paso 7)
      await stepBtn(p, 7).click();
      await tick(p, 150);
      const rows7 = (await p.page.locator("#history-events .history-event").allInnerTexts()).map(norm);
      check(rows7.length === 2, "con «Combate» el camino del paso 7 deja sus dos golpes; se vieron: " + JSON.stringify(rows7));
      check(rows7.every((r) => /disparo|inconsciente|golpe/i.test(r)), "y son golpes/ inconsciencia; se vio: " + JSON.stringify(rows7));
      check(await markCount(p) === 2, "las marcas del paso abierto coinciden con la lista (2); se contaron: " + (await markCount(p)));
      const marksMatch = await p.page.evaluate(() => {
        const rows = Array.from(document.querySelectorAll("#history-events .history-event")).map((r) => r.innerText);
        return Array.from(document.querySelectorAll(".history-mark")).map((m) => {
          const lab = m.getAttribute("aria-label") || "";
          const tail = lab.includes("·") ? lab.split("·").slice(1).join("·").trim().replace(/\s*·\s*\d+ eventos.*$/, "") : lab;
          return rows.some((t) => t.includes(tail));
        });
      });
      check(marksMatch.length > 0 && marksMatch.every(Boolean), "las marcas coinciden con la lista (la etiqueta de cada marca es su evento); se vio: " + JSON.stringify(marksMatch));

      await stepBtn(p, 2).click();
      await tick(p, 150);
      const rows1 = (await p.page.locator("#history-events .history-event").allInnerTexts()).map(norm);
      check(rows1.length === 1 && /golpe/i.test(rows1[0]) && !/cogió/i.test(rows1[0]), "con «Combate» el sitio B deja solo su golpe; se vio: " + JSON.stringify(rows1));
      check(await markCount(p) === 1, "y una sola marca; se contaron: " + (await markCount(p)));

      await filter.selectOption("all");
      await tick(p, 150);
      const emptyAll = await p.page.locator("#history-steps li[data-empty]").count();
      check(emptyAll === 0, "de vuelta a «Todos» no queda ningún paso apagado; se vieron: " + emptyAll);
      await stepBtn(p, 7).click();
      await tick(p, 150);
      const rows7all = (await p.page.locator("#history-events .history-event").allInnerTexts()).map(norm);
      check(rows7all.length === 2, "con «Todos» el paso 7 sigue teniendo sus dos eventos");
      await p.page.evaluate(() => { document.getElementById("history-minute").click(); document.querySelector(".history-event").click(); });
      await tick(p, 150);
      const hours = await p.page.evaluate(() => {
        const walker = document.createTreeWalker(document.querySelector(".map-layout"), NodeFilter.SHOW_TEXT), all = [], loose = [];
        for (let node; (node = walker.nextNode());) if (/\d:\d\d/.test(node.data) && node.parentElement.checkVisibility()) {
          all.push(node.data);
          if (!node.parentElement.closest('time[datetime][title*="UTC"]')) loose.push(node.data.trim());
        }
        return { all: all.length, loose, event: document.querySelector(".history-event time")?.dateTime, moment: document.querySelector("#history-moment time")?.dateTime };
      });
      check(hours.all >= 15 && !hours.loose.length, "toda hora va en un <time> que dice también la UTC; se vieron " + hours.all + " y sueltas: " + JSON.stringify(hours.loose));
      const hit = new Date(DAY[1]().events.find((e) => e.text === "recibió un disparo").t * 1000).toISOString();
      check([hours.event, hours.moment].every((iso) => new Date(iso).toISOString() === hit), "la hora del evento y la de la barra son las suyas (" + hit + "); se vio: " + hours.event + " y " + hours.moment);

      await filter.selectOption("important");
      await tick(p, 150);
      const emptyImportant = await p.page.$$eval("#history-steps li[data-empty]", (all) => all.map((li) => li.dataset.step).join());
      check(emptyImportant === "1,2,3,5,6,9,10", "con «Importantes» se apagan los pasos sin nada importante: 1,2,3,5,6,9,10; se vieron: " + emptyImportant);
      const rowsImportant = (await p.page.locator("#history-events .history-event").allInnerTexts()).map(norm);
      check(rowsImportant.length === 1 && /inconsciente/i.test(rowsImportant[0]) && (await markCount(p)) === 1, "y el paso 7 deja solo cuando cayó inconsciente, en la lista y en el mapa; se vieron: " + JSON.stringify(rowsImportant) + " y " + (await markCount(p)) + " marcas");
    } finally { await p.close(); }
  });

  await part("V11", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      check(await p.page.locator("#history-clock").isHidden(), "la barra no sale de entrada (#history-clock oculto)");
      const minute = p.page.locator("#history-minute");
      check((await minute.getAttribute("aria-expanded")) === "false", "#history-minute anuncia aria-expanded=false de entrada");
      await minute.click();
      await tick(p, 120);
      check((await minute.getAttribute("aria-expanded")) === "true", "#history-minute pasa a aria-expanded=true");
      check(await p.page.locator("#history-clock").isVisible(), "y enseña #history-clock");
      const geo = await p.page.evaluate(() => { const s = document.querySelector("#map-stage").getBoundingClientRect(), c = document.querySelector("#history-clock").getBoundingClientRect(); return { stageBottom: s.bottom, clockTop: c.top }; });
      check(geo.clockTop >= geo.stageBottom - 1.5, "la barra sale debajo del mapa; se vio: " + JSON.stringify(geo));
      const day22 = DAY[0]();
      const maxVal = await p.page.locator("#history-time").evaluate((r) => r.max === "" ? NaN : Number(r.max));
      const minAttr = await p.page.locator("#history-time").getAttribute("min");
      const expectMax = sumPlayable(day22);
      check(Math.abs(maxVal - expectMax) < 0.05, "la barra va de 0 a la suma de los pasos que no son away (" + expectMax.toFixed(3) + "); se vio: " + maxVal);
      check(Number(minAttr) === 0, "el mínimo de la barra es 0; se vio: " + minAttr);
      const inked = await p.page.locator("#history-ticks").evaluate((c) => {
        const { data } = c.getContext("2d").getImageData(0, 0, c.width, c.height), columns = new Set();
        for (let i = 3; i < data.length; i += 4) if (data[i] > 60) columns.add((i >> 2) % c.width);
        return { width: c.width, columns: [...columns] };
      });
      const ticks = day22.events.filter((e) => e.important).map((e) => offsetAtTime(day22, e.t) / expectMax * inked.width);
      check(ticks.length > 0 && ticks.every((x) => inked.columns.some((c) => Math.abs(c - x) <= 4)) && inked.columns.length < inked.width / 2, "la barra lleva una marca donde pasó cada evento importante (" + ticks.map(Math.round) + "); columnas pintadas: " + inked.columns.length + " de " + inked.width);
      await setRange(p, expectMax / 2);
      let moment = norm(await text(p, "#history-moment"));
      const halfT = timeAtOffset(day22, expectMax / 2);
      check(hasTimeAt(moment, halfT), "a la mitad de la barra, la hora que toca (" + pad2(mad(halfT).getUTCHours()) + ":" + pad2(mad(halfT).getUTCMinutes()) + "); se vio: " + moment);

      // la run con una noche en medio
      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      const run0 = RUN[0]();
      const rmax = await p.page.locator("#history-time").evaluate((r) => Number(r.max));
      const expectR = sumPlayable(run0);
      check(Math.abs(rmax - expectR) < 0.05, "en la run abierta la barra mide solo el tiempo jugado, sin la noche fuera (" + expectR.toFixed(3) + "); se vio: " + rmax);
      await setRange(p, expectR / 2);
      moment = norm(await text(p, "#history-moment"));
      const halfR = timeAtOffset(run0, expectR / 2);
      check(hasTimeAt(moment, halfR) && (!hasTimeAt(moment, at(22, 8)) || halfR < at(22, 8)), "a la mitad de la run con una noche en medio, la hora que toca (" + pad2(mad(halfR).getUTCHours()) + ":" + pad2(mad(halfR).getUTCMinutes()) + "), sin contar la noche: se vio: " + moment);
    } finally { await p.close(); }

    // reproducir: a la mitad a los 30 s y al final al minuto; se para y vuelve a empezar
    const p2 = await openVista(open);
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-minute").click();
      await tick(p2, 120);
      const play = p2.page.locator("#history-play");
      const max = sumPlayable(DAY[0]());
      check(/reproducir/i.test(norm(await play.innerText())), "el botón de reproducir dice «Reproducir»; se vio: " + (await play.innerText()));
      await play.click();
      await tick(p2, 60);
      check(/pausar/i.test(norm(await play.innerText())), "al reproducir el botón dice «Pausar»; se vio: " + (await play.innerText()));
      await p2.advance(30000, 1000);
      await tick(p2, 60);
      let val = await p2.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(Math.abs(val - max / 2) <= max * 0.04, "reproducir llega a la mitad a los 30 s; se vio: " + val.toFixed(1) + " de " + max.toFixed(1));
      await p2.advance(30000, 1000);
      await tick(p2, 60);
      val = await p2.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(val >= max * 0.97, "y al final al minuto; se vio: " + val.toFixed(1) + " de " + max.toFixed(1));
      check(/reproducir/i.test(norm(await play.innerText())), "se para al final (el botón vuelve a «Reproducir»); se vio: " + (await play.innerText()));
      await p2.advance(5000, 1000);
      val = await p2.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(val <= max + 0.01 && val >= max * 0.97, "al final ya no pasa de la raya; se vio: " + val.toFixed(1));
      await play.click();
      await tick(p2, 60);
      await p2.advance(3000, 1000);
      val = await p2.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(val > 0 && val < max * 0.25, "al final, darle otra vez vuelve a empezar; se vio: " + val.toFixed(1));
      check(/pausar/i.test(norm(await play.innerText())), "y sigue reproduciendo; se vio: " + (await play.innerText()));
      await setRange(p2, max * 0.5, false);
      check(/reproducir/i.test(norm(await play.innerText())), "se para al mover la barra; se vio: " + (await play.innerText()));
      await play.click();
      await tick(p2, 60);
      await p2.advance(2000, 1000);
      await stepBtn(p2, 0).click();
      await tick(p2, 120);
      check(/reproducir/i.test(norm(await play.innerText())), "se para al elegir un paso; se vio: " + (await play.innerText()));

      // anterior y siguiente cruzan de un paso a otro
      await p2.page.locator("#history-tab-days").click();
      await tick(p2, 100);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      const prev = p2.page.locator("#history-prev"), next = p2.page.locator("#history-next");
      check(/anterior/i.test(await accessName(prev)), "el botón de antes se llama «Evento anterior»; se oyó: " + (await accessName(prev)));
      check(/siguiente/i.test(await accessName(next)), "el de después se llama «Evento siguiente»; se oyó: " + (await accessName(next)));
      check(await prev.isDisabled(), "recién abierto, «Evento anterior» está disabled");
      check(!(await next.isDisabled()), "recién abierto, «Evento siguiente» está disponible");
      await next.click();
      await tick(p2, 150);
      let cur = norm(await p2.page.locator('#history-events .history-event[aria-current="true"]').innerText());
      check(/se conectó/.test(cur) && (await stepBtn(p2, 0).getAttribute("aria-expanded")) === "true", "«Evento siguiente» elige el primero (se conectó, paso 0); se vio: " + cur);
      await p2.page.locator("#fit-map").click();
      await tick(p2, 100);
      await next.click();
      await tick(p2, 150);
      cur = norm(await p2.page.locator('#history-events .history-event[aria-current="true"]').innerText());
      check(/apareció con un personaje nuevo/.test(cur), "el siguiente es el segundo de la lista; se vio: " + cur);
      await next.click();
      await tick(p2, 150);
      cur = norm(await p2.page.locator('#history-events .history-event[aria-current="true"]').innerText());
      check(/cogió Tablas/.test(cur), "el siguiente cruza al paso 2 (el sitio B); se vio: " + cur);
      check((await stepBtn(p2, 2).getAttribute("aria-expanded")) === "true" && (await stepBtn(p2, 0).getAttribute("aria-expanded")) === "false", "«Evento siguiente» abre el paso del evento y cierra el anterior (paso 2)");
      await prev.click();
      await tick(p2, 150);
      cur = norm(await p2.page.locator('#history-events .history-event[aria-current="true"]').innerText());
      check(/apareció con un personaje nuevo/.test(cur), "«Evento anterior» vuelve al de antes; se vio: " + cur);
      check((await stepBtn(p2, 0).getAttribute("aria-expanded")) === "true", "y abre su paso (paso 0)");
      await prev.click();
      await tick(p2, 150);
      check(await prev.isDisabled(), "en el primer evento «Evento anterior» queda disabled");

      // con la barra entre dos eventos, cada botón va al suyo
      const chosen = async () => (await chosenRow(p2)).text;
      const go = async (button) => { await setRange(p2, offsetAtTime(DAY[1](), at(21, 18, 22)), false); await button.click(); await tick(p2, 150); return chosen(); };
      cur = await go(next);
      check(/recibió un golpe/.test(cur), "a las 19:22, «Evento siguiente» elige el de las 19:25; se vio: " + cur);
      cur = await go(prev);
      check(/cogió Cuerda/.test(cur), "y «Evento anterior», el de las 19:20; se vio: " + cur);
      // con un filtro se salta los demás, aunque el que toca sea de otro paso
      await p2.page.locator("#history-filter").selectOption("combat");
      await tick(p2, 150);
      await go(next);
      await next.click();
      await tick(p2, 150);
      cur = await chosen();
      check(/mató al jugador/.test(cur), "con «Combate», después del golpe va la baja, sin pasar por lo que cogió; se vio: " + cur);
      await p2.page.locator("#history-filter").selectOption("all");
      await tick(p2, 150);
      await setRange(p2, sumPlayable(DAY[1]()));
      check((await next.isDisabled()) && !(await prev.isDisabled()), "al final del día no hay evento siguiente, y sí anterior");
      // con el teclado, de 30 en 30 segundos
      const bar = p2.page.locator("#history-time"), value = () => bar.evaluate((r) => r.valueAsNumber);
      await setRange(p2, 600);
      await bar.press("ArrowRight");
      await tick(p2, 100);
      const later = await value();
      for (let i = 0; i < 2; i++) await bar.press("ArrowLeft");
      await tick(p2, 100);
      check(later === 630 && (await value()) === 570, "una flecha del teclado son 30 s: de 600, a la derecha " + later + " y dos a la izquierda " + (await value()));
    } finally { await p2.close(); }
  });

  await part("V12", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-minute").click();
      await tick(p, 120);
      await stepBtn(p, 0).click();
      await tick(p, 150);
      check(await markCount(p) === 1, "de entrada el paso 0 (sitio F) abierto tiene su marca");
      const day22 = DAY[0]();
      const off = offsetAtTime(day22, at(22, 9, 10));
      await setRange(p, off, false);
      check((await stepBtn(p, 0).getAttribute("aria-expanded")) === "false", "al mover la barra se cierra el paso que estaba abierto");
      check(await markCount(p) === 0, "y se van sus marcas");
      check((await stepBtn(p, 2).getAttribute("aria-current")) === "true", "el paso en el que cae la hora (08:30–11:00, paso 2) queda con aria-current");
      const inView = await stepBtn(p, 2).evaluate((el) => { const r = el.getBoundingClientRect(); return r.top >= -1 && r.bottom <= window.innerHeight + 1 && r.width > 0; });
      check(inView, "y está a la vista en la lista");

      await setRange(p, off, true);
      check((await stepBtn(p, 2).getAttribute("aria-expanded")) === "true", "al soltar la barra se abre el paso en el que cae la hora (paso 2)");
      const muroRow = p.page.locator('#history-events .history-event[aria-current="true"]');
      const muroText = norm(await muroRow.innerText());
      check(/construyó un muro/.test(muroText), "con su último evento hasta esa hora marcado («construyó un muro», 09:00); se vio: " + muroText);
      check(await markCount(p) === 2, "sus marcas están en el mapa (2); se contaron: " + (await markCount(p)));
      const curMark = await p.page.evaluate(() => { const m = document.querySelector(".history-mark[aria-current=\"true\"]"); return m ? { c: m.dataset.cluster || "", label: m.getAttribute("aria-label") } : null; });
      check(!!curMark, "el evento elegido queda marcado en el mapa; se vio: " + JSON.stringify(curMark));

      // al revés: elegir un paso o un evento lleva la barra a su hora
      await stepBtn(p, 0).click();
      await tick(p, 150);
      let val = await p.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      const exp0 = offsetAtTime(day22, day22.steps[0].since);
      check(Math.abs(val - exp0) < 0.02, "elegir un paso lleva la barra a su hora (" + exp0.toFixed(3) + "); se vio: " + val);
      let moment = norm(await text(p, "#history-moment"));
      check(hasTime(moment, 9, 0), "y el momento dice 09:00; se vio: " + moment);

      await stepBtn(p, 2).click();
      await tick(p, 150);
      await p.page.locator("#history-events .history-event").filter({ hasText: /construyó un muro/ }).first().click();
      await tick(p, 150);
      val = await p.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      const expMuro = offsetAtTime(day22, at(22, 9, 0));
      check(Math.abs(val - expMuro) < 0.02, "elegir un evento lleva la barra a su hora (" + expMuro.toFixed(3) + "); se vio: " + val);
      moment = norm(await text(p, "#history-moment"));
      check(hasTime(moment, 10, 0), "y el momento dice 10:00; se vio: " + moment);
    } finally { await p.close(); }
  });

  await part("V13", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      await p.page.locator("#history-minute").click();
      await tick(p, 120);
      const b21 = DAY[1]();
      const aff = affineFrom(await stopCenters(p));
      check(!!aff, "las paradas sueltas permiten situar puntos del mapa");

      // entre dos puntos: la posición intermedia
      await setRange(p, offsetAtTime(b21, at(21, 18, 5)));
      let moment = norm(await text(p, "#history-moment"));
      let posText = norm(await text(p, "#history-position"));
      check(hasTime(moment, 19, 5), "el momento dice 19:05; se vio: " + moment);
      check(/X\s*4500\s*·\s*Z\s*3000/i.test(posText), "entre dos puntos, la posición es la intermedia (X 4500 · Z 3000); se vio: " + posText);
      let cursor = await p.page.evaluate(() => { const c = document.querySelector("#history-cursor"); if (!c || c.hidden) return null; const r = c.getBoundingClientRect(), s = document.querySelector("#map-stage").getBoundingClientRect(); return { x: r.left + r.width / 2 - s.left, y: r.top + r.height / 2 - s.top, w: r.width, gap: c.classList.contains("is-gap"), guess: c.classList.contains("is-guess"), text: document.querySelector("#history-time").getAttribute("aria-valuetext") || "" }; });
      check(!!cursor && cursor.w > 0, "con la barra a la vista, #history-cursor marca dónde estaba");
      if (cursor && aff) {
        const q = aff(4500, 3000);
        check(Math.hypot(cursor.x - q.x, cursor.y - q.y) <= 3, "el cursor cae en ese punto del mapa; se desvía: " + Math.round(Math.hypot(cursor.x - q.x, cursor.y - q.y) * 10) / 10 + " px");
      }
      check(!!cursor && hasTime(cursor.text, 19, 5) && /4500/.test(cursor.text) && /3000/.test(cursor.text), "el aria-valuetext de la barra dice la hora y dónde estaba; se vio: " + (cursor && cursor.text));

      // en un tramo supuesto: «estimado» e is-guess
      await setRange(p, offsetAtTime(b21, at(21, 18, 50)));
      posText = norm(await text(p, "#history-position"));
      cursor = await p.page.evaluate(() => { const c = document.querySelector("#history-cursor"); return { hidden: c.hidden, gap: c.classList.contains("is-gap"), guess: c.classList.contains("is-guess") }; });
      check(/estimado/i.test(posText), "dónde se supone, lo dice («estimado»); se vio: " + posText);
      check(/X\s*6000\s*·\s*Z\s*4500/i.test(posText), "y da la posición intermedia (X 6000 · Z 4500); se vio: " + posText);
      check(cursor.guess && !cursor.hidden, "el cursor lleva is-guess");

      // muerto: sigue donde murió, no donde reaparece
      await stepBtn(p, 9).click();
      await tick(p, 150);
      posText = norm(await text(p, "#history-position"));
      check(/última conocida/i.test(posText) && /X\s*9000\s*·\s*Z\s*3000/i.test(posText), "muerto, sigue donde murió (X 9000 · Z 3000) hasta que reaparece; se vio: " + posText);

      // sin la barra a la vista no hay cursor
      await p.page.locator("#history-minute").click();
      await tick(p, 120);
      check(await p.page.locator("#history-clock").isHidden(), "al cerrar «Minuto a minuto» se oculta #history-clock");
      const hiddenCursor = await p.page.evaluate(() => { const c = document.querySelector("#history-cursor"); if (!c || c.hidden) return true; const r = c.getBoundingClientRect(); return r.width === 0 || getComputedStyle(c).display === "none"; });
      check(hiddenCursor, "sin #history-clock a la vista no hay cursor");
    } finally { await p.close(); }

    // en un corte: la última conocida, is-gap y «Última conocida hace …»
    const p2 = await openVista(open, { overrides: { day1: () => gapBody() } });
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      await p2.page.locator("#history-minute").click();
      await tick(p2, 120);
      const b21 = DAY[1]();
      await setRange(p2, offsetAtTime(b21, at(21, 18, 55)));
      const posText = norm(await text(p2, "#history-position"));
      check(/última conocida hace 15 min/i.test(posText), "en un corte se queda en la última conocida («Última conocida hace 15 min»); se vio: " + posText);
      check(/X\s*6000\s*·\s*Z\s*3000/i.test(posText), "y da sus coordenadas (X 6000 · Z 3000); se vio: " + posText);
      const state = await p2.page.evaluate(() => { const c = document.querySelector("#history-cursor"); return { hidden: c.hidden, gap: c.classList.contains("is-gap"), w: c.getBoundingClientRect().width, text: document.querySelector("#history-time").getAttribute("aria-valuetext") || "" }; });
      check(state.gap && !state.hidden && state.w > 0, "el cursor lleva is-gap y se ve");
      check(hasTimeAt(state.text, at(21, 18, 55)) && /última conocida/i.test(state.text), "su aria-valuetext dice la hora y que es la última conocida; se vio: " + state.text);
    } finally { await p2.close(); }
  });

  await part("V14", async (check) => {
    let mode = "normal", hold = null;
    const extended = () => {
      const b = RUN[0]();
      const steps = copy(b.steps);
      const last = steps[steps.length - 1];
      last.until = NOW + 600;
      steps.push({ kind: "place", since: NOW + 600.001, until: NOW + 900, tags: ["now"], pos: [3000, 12500], base: null, kills: 0, events: 0, counts: {}, n: 14, place: 3 });
      return { ...b, until: NOW + 900, steps };
    };
    const answer = () => {
      if (hold) return hold.promise;
      if (mode === "ext") return extended();
      if (mode === "fail") return { status: 500, body: {} };
      if (mode === "gone") { const base = RUN[0](); return { ...base, runs: [RUNS[1], RUNS[2]] }; }
      return RUN[0]();
    };
    const p = await openVista(open, { overrides: { run0: answer } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-tab-runs").click();
      await ready(p);
      await stepBtn(p, 6).click();
      await tick(p, 150);
      await p.page.locator("#history-events .history-event").filter({ hasText: /construyó un muro/ }).first().click();
      await tick(p, 150);
      await p.page.locator("#history-minute").click();
      await tick(p, 150);
      const val0 = await p.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      const zoom0 = norm(await text(p, "#zoom-level"));
      const stops0 = await stopCenters(p);
      await p.page.locator('#history-events .history-event[aria-current="true"]').focus();
      const focused0 = await p.page.evaluate(() => document.activeElement.classList.contains("history-event"));
      check(focused0, "el evento elegido tiene el foco antes de actualizar");

      // actualizar con un paso nuevo al final y el último más largo; la respuesta se retiene un momento
      mode = "ext";
      hold = deferred();
      let n = routeCalls(p).length;
      await p.page.evaluate(() => document.getElementById("refresh").click());
      const c1 = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[0].since));
      check(!!c1, "Actualizar vuelve a pedir lo que se está viendo (la run abierta, solo con since); se vio: " + (c1 && c1.search));
      if (c1) check(!qs(c1).has("until"), "la run abierta se vuelve a pedir sin until; se vio: " + c1.search);
      await tick(p, 200);
      let count = await p.page.locator("#history-steps li[data-step]").count();
      check(count === 7, "mientras llega se sigue viendo lo anterior (7 pasos); se vieron: " + count);
      check(/construyó un muro/.test(norm(await text(p, "#history-selection"))), "y el evento elegido sigue a la vista mientras llega");
      const hd = hold; hold = null;
      hd.resolve(extended());
      await p.until(async () => (await p.page.locator("#history-steps li[data-step]").count()) === 8);
      await tick(p, 200);
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true", "al llegar, el paso abierto sigue abierto");
      check(/construyó un muro/.test(norm(await text(p, "#history-selection"))), "el evento elegido sigue siendo el mismo");
      const rowCur = norm(await p.page.locator('#history-events .history-event[aria-current="true"]').innerText());
      check(/construyó un muro/.test(rowCur), "y su fila sigue marcada; se vio: " + rowCur);
      let val = await p.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(Math.abs(val - val0) < 0.02, "la hora de la barra no cambia (" + val0.toFixed(3) + "); se vio: " + val);
      check(norm(await text(p, "#zoom-level")) === zoom0, "la cámara no cambia (" + zoom0 + "); se vio: " + (await zoom0 && norm(await text(p, "#zoom-level"))));
      const stops1 = await stopCenters(p);
      const sameStops = Object.keys(stops0).every((k) => stops1[k] && Math.abs(stops1[k].x - stops0[k].x) <= 0.7 && Math.abs(stops1[k].y - stops0[k].y) <= 0.7);
      check(sameStops, "las paradas del mapa siguen donde estaban (el paso nuevo añade una, pero no mueve las demás)");
      const focusAfter = await p.page.evaluate(() => { const a = document.activeElement; return { ev: a.classList.contains("history-event"), text: a.innerText || "", step: a.classList.contains("history-step") ? (a.closest("li[data-step]") || {}).dataset && a.closest("li[data-step]").dataset.step : null }; });
      check(focusAfter.ev && /construyó un muro/.test(focusAfter.text), "el foco no se pierde (sigue en el evento elegido); se vio: " + JSON.stringify({ ev: focusAfter.ev, step: focusAfter.step }));

      // si falla: queda lo anterior, aviso y «Reintentar»
      mode = "fail";
      await p.page.evaluate(() => document.getElementById("refresh").click());
      await p.until(async () => (await p.page.locator("#history-status").isVisible()) && /no se pudo actualizar/i.test(norm(await text(p, "#history-status"))));
      let st = norm(await text(p, "#history-status"));
      check(/no se pudo actualizar/i.test(st), "si falla al actualizar, aviso («No se pudo actualizar la historia»); se vio: " + st);
      const retry = p.page.locator("#history-retry");
      check(await retry.count() === 1 && /reintentar/i.test(norm(await retry.first().innerText())), "y «Reintentar»");
      check(await p.page.locator("#history-steps li[data-step]").count() === 8, "se mantienen los datos anteriores (8 pasos); se vio: " + (await p.page.locator("#history-steps li[data-step]").count()));
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true" && /construyó un muro/.test(norm(await text(p, "#history-selection"))), "el paso abierto y el evento elegido siguen igual tras el fallo");
      val = await p.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(Math.abs(val - val0) < 0.02, "y la hora sigue igual; se vio: " + val);

      mode = "ext";
      await retry.first().click();
      await p.until(async () => { const s = p.page.locator("#history-status"); return (await s.count()) === 0 || (await s.first().isHidden()) || !/no se pudo/i.test(norm(await s.first().innerText())); });
      await tick(p, 200);
      check(await p.page.locator("#history-steps li[data-step]").count() === 8, "«Reintentar» vuelve a pedir lo que se ve");
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true" && /construyó un muro/.test(norm(await text(p, "#history-selection"))), "y al llegar siguen el paso abierto y el evento elegido");
      val = await p.page.locator("#history-time").evaluate((r) => r.valueAsNumber);
      check(Math.abs(val - val0) < 0.02, "y la hora no cambia; se vio: " + val);

      // ese día o esa run ya no está guardada
      mode = "gone";
      await p.page.evaluate(() => document.getElementById("refresh").click());
      await p.until(async () => (await p.page.locator("#history-status").isVisible()) && /ya no está guardad/i.test(norm(await text(p, "#history-status"))));
      st = norm(await text(p, "#history-status"));
      check(/ya no está guardad/i.test(st), "si la run ya no está guardada, lo dice; se vio: " + st);
      const spansCount = await p.page.locator("#history-spans button[data-span]").count();
      check(spansCount === 2, "y deja elegir otra (la lista se queda con las que hay: 2); se vieron: " + spansCount);
      mode = "normal";
      await p.page.evaluate(() => { document.querySelector("#history-spans").open = true; });
      n = routeCalls(p).length;
      await p.page.locator('#history-spans button[data-span="0"]').click();
      const c2 = await waitRoute(p, n, (q) => q.get("since") === String(RUNS[1].since));
      check(!!c2, "elegir otra run en la lista pide su tramo; se vio: " + (c2 && c2.search));
      await p.until(async () => /AKM a 45.2 m/.test(norm(await text(p, "#history-current"))));
      check(norm(await text(p, "#history-current")).includes("AKM a 45.2 m"), "y se ve la run elegida (la de la muerte); se vio: " + norm(await text(p, "#history-current")).slice(0, 90));
    } finally { await p.close(); }
  });

  await part("V15 · sin días", async (check) => {
    const p = await openVista(open, { overrides: { day0: () => ({ ...DAY[0](), days: [], runs: [], steps: [], events: [], track: [], sessions: [] }) } });
    try {
      await enter(p);
      await p.until(async () => {
        const st = p.page.locator("#history-status");
        return (await st.count()) > 0 && (await st.first().isVisible()) && /no hay actividad/i.test(norm(await st.first().innerText()));
      });
      const st = norm(await text(p, "#history-status"));
      check(/no hay actividad en los últimos 30 días/i.test(st), "sin días dice que no hay actividad en los últimos 30 días; se vio: " + st);
      check(await p.page.locator("#history-steps li[data-step]").count() === 0, "sin días no hay pasos");
    } finally { await p.close(); }
  });

  await part("V15 · sin posiciones", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const panel = norm(await text(p, "#map-history"));
      check(/no hay posiciones/i.test(panel), "con pasos pero sin ninguna posición dice que no hay posiciones para dibujar la ruta; se leyó: " + panel.slice(0, 160));
      check(await p.page.locator("#history-steps li[data-step]").count() === 1, "y los pasos salen igual (1 paso del día 19); se vieron: " + (await p.page.locator("#history-steps li[data-step]").count()));
      const t = await stepText(p, 0);
      check(/primera señal/i.test(t) && /se pierde la señal/i.test(t), "las etiquetas del día 19 («Primera señal», «Se pierde la señal»); se vio: " + t);
    } finally { await p.close(); }
  });

  await part("V15 · paso truncado", async (check) => {
    const b2 = DAY[1]().steps[6];
    let hold = null;
    const p = await openVista(open, { overrides: {
      day1: () => truncatedDay(),
      other: (ctx) => {
        const q = new URL(ctx.url).searchParams;
        if (Math.abs(Number(q.get("since")) - b2.since) < 0.001 && Math.abs(Number(q.get("until")) - b2.until) < 0.001) return hold ? hold.promise : stepWindowBody(0);
        return { status: 400, body: { error: "ventana inesperada: " + ctx.url.search } };
      },
    } });
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      hold = deferred();
      const n = routeCalls(p).length;
      await stepBtn(p, 6).click();
      const c = await waitRoute(p, n, (q) => Math.abs(Number(q.get("since")) - b2.since) < 0.001 && Math.abs(Number(q.get("until")) - b2.until) < 0.001 && q.get("tz") === TZ);
      check(!!c, "un paso con más eventos de los que han llegado pide los suyos al abrirlo (since y until del paso, con tz); se vio: " + (c && c.search));
      await tick(p, 150);
      const zoom0 = norm(await text(p, "#zoom-level"));
      const stops0 = await stopCenters(p);
      hold.resolve(stepWindowBody(0));
      hold = null;
      await p.until(async () => (await p.page.locator("#history-events .history-event").count()) === 100);
      await tick(p, 150);
      const li = norm(await text(p, '#history-steps li[data-step="6"]'));
      check(/1 a 100 de 120/.test(li), "al llegar sus 120 eventos, la lista va de 100 en 100 («1 a 100 de 120»); se vio: " + li.slice(0, 70));
      await p.page.locator('#history-steps li[data-step="6"] button[data-page]').filter({ hasText: /siguientes/i }).first().click();
      await tick(p, 150);
      const first = norm(await p.page.locator("#history-events .history-event").first().innerText());
      check(/cogió Caja 101/.test(first), "y la segunda página empieza por «cogió Caja 101»; se vio: " + first);
      check(norm(await text(p, "#zoom-level")) === zoom0, "pedir los eventos del paso no mueve la cámara");
      const stops1 = await stopCenters(p);
      const same = Object.keys(stops0).every((k) => stops1[k] && Math.abs(stops1[k].x - stops0[k].x) <= 0.7 && Math.abs(stops1[k].y - stops0[k].y) <= 0.7);
      check(same, "ni cambia el resto (paradas y cámara igual)");
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true", "ni cierra el paso abierto");
    } finally { await p.close(); }

    const p2 = await openVista(open, { overrides: {
      day1: () => truncatedDay(),
      other: (ctx) => {
        const q = new URL(ctx.url).searchParams;
        if (Math.abs(Number(q.get("since")) - b2.since) < 0.001 && Math.abs(Number(q.get("until")) - b2.until) < 0.001) return stepWindowBody(50);
        return { status: 400, body: { error: "ventana inesperada: " + ctx.url.search } };
      },
    } });
    try {
      await enter(p2);
      await ready(p2);
      await p2.page.locator("#history-older").click();
      await ready(p2);
      await stepBtn(p2, 6).click();
      await p2.until(async () => /50 de 120/i.test(norm(await text(p2, '#history-steps li[data-step="6"]'))));
      const li = norm(await text(p2, '#history-steps li[data-step="6"]'));
      check(/se ven 50 de 120/i.test(li), "si tampoco caben, dice cuántos se ven de cuántos («Se ven 50 de 120»); se vio: " + li.slice(0, 140));
      check(await p2.page.locator("#history-events .history-event").count() === 50, "y enseña esos 50 eventos");
    } finally { await p2.close(); }
  });

  await part("V15 · fallos", async (check) => {
    let mode = "500";
    const p = await openVista(open, { overrides: { day0: () => (mode === "500" ? { status: 500, body: {} } : mode === "404" ? { status: 404, body: {} } : DAY[0]()) } });
    try {
      await enter(p);
      await p.until(async () => {
        const st = p.page.locator("#history-status");
        return (await st.count()) > 0 && (await st.first().isVisible()) && !/^cargando/i.test(norm(await st.first().innerText()));
      });
      let st = norm(await text(p, "#history-status"));
      check(/no se pudo cargar/i.test(st), "si falla la primera carga, aviso («No se pudo cargar la historia»); se vio: " + st);
      const retry = p.page.locator("#history-retry");
      check(await retry.count() === 1 && /reintentar/i.test(norm(await retry.first().innerText())), "y un botón «Reintentar»");
      mode = "ok";
      await retry.first().click();
      await ready(p);
      check(await p.page.locator("#history-steps li[data-step]").count() === 3, "«Reintentar» vuelve a pedir la historia y sale el día 22 (3 pasos)");
      st = (await p.page.locator("#history-status").isHidden()) ? "" : norm(await text(p, "#history-status"));
      check(st === "", "y el aviso desaparece al cargar; se vio: " + st);
    } finally { await p.close(); }

    const p2 = await openVista(open, { overrides: { day0: () => ({ status: 404, body: {} }) } });
    try {
      await enter(p2);
      await p2.until(async () => {
        const st = p2.page.locator("#history-status");
        return (await st.count()) > 0 && (await st.first().isVisible()) && !/^cargando/i.test(norm(await st.first().innerText()));
      });
      const st = norm(await text(p2, "#history-status"));
      check(/no está disponible|no disponible|no se pudo/i.test(st), "con un 404 avisa de que la historia no está disponible; se vio: " + st);
      check(await p2.page.locator("#history-steps li[data-step]").count() === 0, "y no inventa pasos");
    } finally { await p2.close(); }
  });

  // ---- V16 ---------------------------------------------------------------------------------------
  async function visibleInViewport(p, sel) {
    return p.page.evaluate((sel) => {
      const n = document.querySelector(sel);
      if (!n) return { ok: false, why: "no está en la página" };
      const r = n.getBoundingClientRect(), cs = getComputedStyle(n);
      const ok = cs.display !== "none" && cs.visibility !== "hidden" && r.width > 0 && r.height > 0 && r.top >= -1 && r.left >= -1 && r.bottom <= window.innerHeight + 1 && r.right <= window.innerWidth + 1;
      return { ok, rect: { top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }, vh: window.innerHeight, vw: window.innerWidth };
    }, sel);
  }
  async function fits(p, check, label) {
    const faults = await p.page.evaluate(() => {
      const bad = [], root = document.documentElement;
      if (root.scrollWidth > root.clientWidth + 1) bad.push("ancho " + root.scrollWidth + " de " + root.clientWidth);
      for (const n of document.querySelectorAll("#map-history *, #history-clock *, #player-menu *, .history-mark, #history-key")) {
        if (!n.checkVisibility()) continue;
        const r = n.getBoundingClientRect();
        if (n.matches("button:not(.history-stop), label:has(input), select, input[type=range], summary, a[href]") && Math.min(r.width, r.height) < 39.9) bad.push("pequeño " + Math.round(r.width) + "×" + Math.round(r.height) + " " + n.outerHTML.slice(0, 60));
        if (parseFloat(getComputedStyle(n).fontSize) < 12 && n.textContent.trim()) bad.push("texto de " + getComputedStyle(n).fontSize + " en " + n.tagName + "." + n.className);
      }
      return bad;
    });
    check(!faults.length, label + ": nada se sale a lo ancho, lo que se pulsa mide 40 × 40 px y ningún texto baja de 12 px; fallos: " + faults.slice(0, 6).join(" | "));
  }
  for (const [name, width, height] of [["V16 · 360", 360, 640], ["V16 · 390", 390, 844]]) await part(name, async (check) => {
    const p = await openVista(open, { width, height, touch: true });
    try {
      await enter(p, "Ana", true);
      await ready(p);
      for (const sel of ["#map-stage", "#history-tabs", "#history-current"]) {
        const v = await visibleInViewport(p, sel);
        check(v.ok, name + ": nada más abrir se ve " + sel + "; se vio: " + JSON.stringify(v.rect || v.why) + " en ventana " + v.vh);
      }
      await fits(p, check, name);
      await p.page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await tick(p, 120);
      let st = await p.page.evaluate(() => { const s = document.querySelector("#map-stage").getBoundingClientRect(); return { top: Math.round(s.top), bottom: Math.round(s.bottom), h: Math.round(s.height), vh: window.innerHeight }; });
      check(st.h >= 159.5 && st.top >= -1 && st.bottom <= st.vh + 1, name + ": al bajar por los pasos el mapa sigue a la vista con 160 px de alto o más; se vio: " + JSON.stringify(st));
      await p.page.locator("#history-older").tap();
      await ready(p);
      await p.page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await tick(p, 120);
      await stepBtn(p, 6).tap();
      await tick(p, 250);
      const geo = await p.page.evaluate(() => {
        const btn = document.querySelector('#history-steps li[data-step="6"] > button.history-step'), r = btn.getBoundingClientRect();
        const seen = (y) => btn.contains(document.elementFromPoint(r.left + r.width / 2, y));
        return { top: Math.round(r.top), bottom: Math.round(r.bottom), vh: window.innerHeight, seen: seen(r.top + 3) && seen(r.bottom - 3) };
      });
      check(geo.seen, name + ": el paso elegido se ve entero, sin que lo tape el mapa; se vio: " + JSON.stringify(geo));
      const kept = await visibleInViewport(p, "#map-stage");
      check(kept.ok && kept.rect.h >= 159, name + ": y el mapa sigue a la vista con el paso abierto; se vio: " + JSON.stringify(kept.rect || kept.why));
      check((await stepBtn(p, 6).getAttribute("aria-expanded")) === "true", name + ": el paso se abre al pulsarlo");
      await p.page.evaluate(() => window.scrollTo(0, 0));
      await tick(p, 120);
      await p.page.locator("#history-minute").tap();
      await tick(p, 150);
      const vMap = await visibleInViewport(p, "#map-stage"), vClock = await visibleInViewport(p, "#history-clock");
      check(vMap.ok && vClock.ok, name + ": con «Minuto a minuto» abierto se ven a la vez el mapa y #history-clock; mapa: " + JSON.stringify(vMap.rect || vMap.why) + " barra: " + JSON.stringify(vClock.rect || vClock.why));
      await fits(p, check, name + " con la barra");
      await p.page.locator("#history-minute").tap();
    } finally { await p.close(); }
  });
  for (const [name, width, height] of [["V16 · 640", 640, 360], ["V16 · 720", 720, 450]]) await part(name, async (check) => {
    const p = await openVista(open, { width, height, touch: false });
    try {
      await enter(p);
      await ready(p);
      const vMap = await visibleInViewport(p, "#map-stage"), vCur = await visibleInViewport(p, "#history-current");
      check(vMap.ok && (vMap.rect ? vMap.rect.h >= 110 : false), name + ": se ve el mapa con 110 px de alto o más; se vio: " + JSON.stringify(vMap.rect || vMap.why));
      check(vCur.ok, name + ": y #history-current a la vez; se vio: " + JSON.stringify(vCur.rect || vCur.why) + " en ventana " + vCur.vh);
      const overflow = await p.page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      check(overflow <= 1, name + ": nada se sale a lo ancho; sobra: " + overflow + " px");
    } finally { await p.close(); }
  });

  // ---- V17 ---------------------------------------------------------------------------------------
  await part("V17", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      await p.page.locator("#history-older").click();
      await ready(p);
      const ref = await stopCenters(p);
      const section = await p.page.locator("#map-history").evaluate((n) => n.getAttribute("aria-label") || (n.getAttribute("aria-labelledby") || "").split(" ").map((id) => document.getElementById(id)?.textContent || "").join(" "));
      check(/^historia de ana$/i.test(norm(section)), "el panel se llama «Historia de Ana»; se oyó: " + section);
      const name3 = await accessName(stepBtn(p, 2));
      check(/^parada 2, de 19:10 a 19:40, 30 min, en la base de los lobos/.test(name3), "el nombre de un paso se entiende solo («Parada 2, de 19:10 a 19:40, 30 min, en la base de Los Lobos, …»); se oyó: " + name3);
      const stopA = await accessName(p.page.locator('#history-stops .history-stop[data-step="0"]'));
      check(/^parada 1, (de|a las) 19:00/.test(stopA), "el nombre de un número del mapa empieza igual («Parada 1, a las 19:00…»); se oyó: " + stopA);
      check(/primera/i.test(stopA), "y distingue la primera parada; se oyó: " + stopA);
      const stopF = await accessName(p.page.locator('#history-stops .history-stop[data-step="12"]'));
      check(/^parada 7, de 21:22 a 21:30, 8 min/.test(stopF), "el nombre del número de F empieza como el de su paso; se oyó: " + stopF);
      check(/última/i.test(stopF), "y distingue la última parada; se oyó: " + stopF);
      const clName = await accessName(p.page.locator("#history-stops .history-stop[data-cluster]"));
      check(/^parada 2, de 19:10 a 19:40, 30 min/.test(clName), "el nombre del grupo empieza igual que el de una parada; se oyó: " + clName);
      check(/\b2\b/.test(clName) && /siguiente/i.test(clName), "y, al ser varios, dice cuántos y que se pulse para ver el siguiente; se oyó: " + clName);

      await stepBtn(p, 2).focus();
      await p.page.locator("#history-filter").evaluate((s) => { s.value = "combat"; s.dispatchEvent(new Event("change", { bubbles: true })); });
      await tick(p, 150);
      let focus = await p.page.evaluate(() => { const a = document.activeElement; const li = a.closest && a.closest("li[data-step]"); return { step: li ? li.dataset.step : null, stepBtn: a.classList.contains("history-step") }; });
      check(focus.step === "2" && focus.stepBtn, "al rehacer la lista no se pierde el foco (sigue en el paso 2); se vio: " + JSON.stringify(focus));
      await p.page.locator("#history-filter").evaluate((s) => { s.value = "all"; s.dispatchEvent(new Event("change", { bubbles: true })); });
      await tick(p, 150);

      await stepBtn(p, 8).click();
      await tick(p, 150);
      const link = p.page.locator("#history-events [data-card]").first(), who = norm(await link.innerText());
      await link.click();
      await p.until(async () => { await tick(p, 60); return p.page.locator("#detail").evaluate((d) => d.open); });
      await p.page.keyboard.press("Escape");
      await p.until(async () => { await tick(p, 60); return !await p.page.locator("#detail").evaluate((d) => d.open); });
      await tick(p, 150);
      const back = await p.page.evaluate(() => ({ link: document.activeElement.matches("#history-events [data-card]"), text: document.activeElement.innerText }));
      check(back.link && norm(back.text) === who, "al cerrar la ficha abierta desde un evento, el foco vuelve a su enlace («" + who + "»); se vio: " + JSON.stringify(back));

      await p.page.evaluate(() => document.getElementById("fit-map").click());
      await tick(p, 150);
      await p.page.locator('#history-stops .history-stop[data-step="12"]').focus();
      await p.page.evaluate(() => { document.getElementById("zoom-in").click(); document.getElementById("zoom-in").click(); });
      await tick(p, 150);
      focus = await p.page.evaluate(() => { const a = document.activeElement; return { stop: a.classList.contains("history-stop"), step: a.dataset ? a.dataset.step : null, tag: a.tagName, cls: a.className }; });
      check(focus.stop && focus.step === "12", "al rehacer el mapa no se pierde el foco (sigue en la parada 7); se vio: " + JSON.stringify(focus));

      await p.page.locator("#map-stage").focus();
      await p.page.keyboard.press("Home");
      await tick(p, 150);
      const afterHome = await stopCenters(p);
      const okHome = afterHome["0"] && ref["0"] && afterHome["12"] && ref["12"] && Math.abs(afterHome["0"].cx - ref["0"].cx) <= 2 && Math.abs(afterHome["12"].cy - ref["12"].cy) <= 2;
      check(okHome, "Inicio sobre #map-stage encuadra la ruta (como al abrir); se vio: " + JSON.stringify({ a: afterHome["0"], r: ref["0"] }));
      await p.page.keyboard.press("Escape");
      await tick(p, 150);
      check(await p.page.locator("#map-history").isHidden(), "Escape sale de la historia");
      check(await p.page.locator("#markers").isVisible(), "y vuelven los marcadores del mapa");
    } finally { await p.close(); }
  });

  // ---- V18 ---------------------------------------------------------------------------------------
  await part("V18", async (check) => {
    const p = await openVista(open);
    try {
      await enter(p);
      await ready(p);
      const key = norm(await text(p, "#history-key"));
      check(/continua/i.test(key), "#history-key explica la línea continua; se leyó: " + key);
      check(/discontinua/i.test(key), "#history-key explica la línea discontinua; se leyó: " + key);
      check(/n[uú]mer/i.test(key), "#history-key explica los números; se leyó: " + key);
      check(/tama[nñ]|grandes|mayor/i.test(key), "#history-key explica su tamaño; se leyó: " + key);
      const li2 = norm(await text(p, '#history-steps li[data-step="2"]'));
      check(/un grupo sin nombre/i.test(li2), "un grupo que empieza por #TEMP# se lee «un grupo sin nombre»; se vio: " + li2);
      let panel = norm(await text(p, "#map-history"));
      check(!/#TEMP#/.test(panel), "el texto #TEMP# no se ve en el panel; se leyó: " + ((panel.match(/.{0,25}#TEMP#.{0,25}/) || [""])[0]));
      await stepBtn(p, 2).click();
      await tick(p, 120);
      panel = norm(await text(p, "#map-history"));
      check(!/#TEMP#/.test(panel) && !/#TEMP#/.test(norm(await text(p, "#history-key"))), "tampoco al abrir el paso de su base");
    } finally { await p.close(); }
    const x = DAY[0]();
    const lastStep = x.steps[x.steps.length - 1];
    lastStep.base = { ...NAMELESS, name: '<img src=x onerror="window.__xss=1">' };
    const p2 = await openVista(open, { overrides: { day0: () => x } });
    try {
      await enter(p2);
      await ready(p2);
      await stepBtn(p2, 2).click();
      await tick(p2, 150);
      check(await p2.page.evaluate(() => window.__xss === undefined), "el nombre de base con <img onerror> no se ejecuta");
      const li = norm(await text(p2, '#history-steps li[data-step="2"]'));
      check(li.includes('<img src=x onerror="window.__xss=1">'), "el nombre de base se lee tal cual, escapado; se vio: " + li.slice(0, 140));
      check(await p2.page.locator("#map-history img").count() === 0, "y no crea ninguna imagen");
    } finally { await p2.close(); }
  });

  // ---- V20 ---------------------------------------------------------------------------------------
  await part("V20", async (check) => {
    const clipInit = () => { window.__copied = []; Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (t) => { window.__copied.push(t); } } }); };
    const cmp = (ctx) => { const n = V.asked(ctx.url.searchParams); return n === "other" ? DAY[0]() : respond()(ctx); };
    const p = await openVista(open, { responder: cmp, init: clipInit });
    try {
      await enter(p);
      await ready(p);
      check(await p.page.locator("#history-compare").isVisible(), "con un solo jugador hay botón «Comparar» (#history-compare)");
      await p.page.locator("#history-compare").click();
      await tick(p, 150);
      check(await p.page.locator("#map-history").isHidden(), "al pasar a comparar se sale de la historia del jugador");
      check(!(await p.page.locator("#history-tabs").isVisible()), "no queda la pestaña «Días»/«Runs» a la vista");
      check(await p.page.locator("#history-steps li[data-step]").count() === 0, "no quedan pasos");
      check(await p.page.locator("#history-stops .history-stop").count() === 0, "ni paradas en el mapa");
      check(await p.page.locator(".history-mark").count() === 0, "ni marcas");
      check(await p.page.locator("#compare-bar").isVisible(), "el lateral de Jugadores queda con la barra de comparar (#compare-bar)");
      const clickedBeto = await p.page.evaluate(() => {
        const b = Array.from(document.querySelectorAll("#map-player-list button.map-compare")).find((n) => ((n.getAttribute("aria-label") || "") + " " + n.textContent).toLowerCase().includes("beto"));
        if (!b) return false;
        b.click();
        return true;
      });
      check(clickedBeto, "la fila de Beto en Jugadores tiene su button.map-compare («Comparar» y su nombre)");
      await p.page.waitForSelector("#map-history[data-comparing]:not([hidden])");
      await tick(p, 150);
      check(await p.page.locator("#history-players [data-compare-player]").count() === 2, "en la comparación están los dos jugadores (A y B)");
      check(!(await p.page.locator("#history-tabs").isVisible()), "comparando no queda nada de la vista del jugador (pestañas)");
      check(await p.page.locator("#history-steps li[data-step]").count() === 0, "ni pasos en la comparación");
      check(await p.page.locator("#history-stops .history-stop").count() === 0, "ni paradas en el mapa");
      check(!(await p.page.locator("#history-minute").isVisible()) && (await p.page.locator("#history-clock").isVisible()), "ni «Minuto a minuto»: al comparar, la barra está siempre a la vista");
      check((await p.page.locator("#history-key").isHidden()) || !/n[uú]mer/i.test(await text(p, "#history-key")), "la leyenda no explica unos números que no están");
      const n = routeCalls(p).length;
      await p.page.locator('#history-players [data-compare-remove="' + BERTO + '"]').click();
      await p.page.waitForSelector("#map-history:not([data-comparing])");
      await tick(p, 150);
      const c = await waitRoute(p, n, (q) => q.get("last") === "day");
      check(!!c, "al quitar a uno vuelve a pedir la historia del que queda con last=day");
      await ready(p);
      check((await p.page.locator("#history-tabs").isVisible()) && (await p.page.locator("#history-tab-days").getAttribute("aria-selected")) === "true", "y vuelve a la vista, en «Días»");
      check(await p.page.locator("#history-steps li[data-step]").count() === 3, "con sus pasos (3 del día 22)");

      await p.page.locator("#history-older").click();
      await ready(p);
      await stepBtn(p, 4).click();
      await tick(p, 150);
      await p.page.locator("#history-events .history-event").filter({ hasText: /mató al jugador/ }).first().click();
      await tick(p, 150);
      check(await p.page.locator("#history-selection").isVisible(), "elegir un evento enseña #history-selection");
      const copyBtn = p.page.locator("#history-copy");
      check(await copyBtn.count() === 1 && /copiar/i.test(norm(await copyBtn.innerText())), "con el botón «Copiar» (#history-copy)");
      check(await p.page.locator("#history-clock").isHidden(), "sin la barra a la vista");
      await copyBtn.click();
      await tick(p, 100);
      let copied = await p.page.evaluate(() => window.__copied.slice());
      check(copied.length === 1 && copied[0] === '21/12/2026 20:00:00 · Ana · mató al jugador "Eva" con AKM a 80 m · X 6000 · Z 6000', "copia «fecha y hora · jugador · texto · X · Z» (sin barra); se copió: " + JSON.stringify(copied));
      await p.page.locator("#history-minute").click();
      await tick(p, 150);
      await stepBtn(p, 11).click();
      await tick(p, 150);
      await p.page.locator("#history-events .history-event").filter({ hasText: /entró en el grupo/ }).first().click();
      await tick(p, 150);
      await p.page.locator("#history-copy").click();
      await tick(p, 100);
      copied = await p.page.evaluate(() => window.__copied.slice());
      check(copied.length === 2 && copied[1] === "21/12/2026 21:15:00 · Ana · entró en el grupo", "con la barra a la vista sigue copiando el evento elegido (sin coordenadas si no las trae); se copió: " + JSON.stringify(copied[1]));
    } finally { await p.close(); }
  });
});
