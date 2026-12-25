// Un servidor pequeño para las pruebas de la parte 12 de CONTRATOS.md: seis sitios y sesenta días iguales, para que las cuentas salgan a mano, y lo que contestaría el
// central a cualquier `/heat`. Son las 11:00 del 22 de diciembre en Madrid. Un «rato» es una persona en un sitio durante una hora del reloj.
//   Cada día, a las 21:00 hay 10 personas, que es cuando más, y de 3:00 a 6:59 no hay nadie (PEOPLE).
//   Los días de antes, lo más pisado es el aeródromo (SITES[2]). Los últimos 7 ya no: hay más gente en el pueblo (3) y en la base sin nombre (5).
"use strict";
const zlib = require("node:zlib");
const { ANA, BERTO, copy } = require("./banco.cjs");

const W = 15360, HOUR = 3600, SIZE = 64, FINE = 32, NOW = Date.UTC(2026, 11, 22, 10) / 1000, VIEWS = ["zones", "paths", "fights", "loot", "spawns"];
const MAP = "/api/servers/nexo-1/map", HEAT = "/api/servers/nexo-1/heat";
const WOLVES = { id: "grp_1_1_1_000001", name: "Los Lobos" }, NAMELESS = { id: "grp_2_2_2_000002", name: "#TEMP#_1766000000" };
// Todos caen en el centro de una celda.
const SITES = [
  { x: 2976, z: 2976, base: null }, // 0. El puerto, donde aparece la gente.
  { x: 6048, z: 2976, base: WOLVES },
  { x: 4512, z: 10336, base: null }, // 2. El aeródromo.
  { x: 9056, z: 5984, base: null }, // 3. El pueblo.
  { x: 12000, z: 9056, base: null }, // 4. La base militar.
  { x: 8992, z: 12000, base: NAMELESS },
];
const PEOPLE = [2, 1, 1, 0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 3, 4, 4, 5, 6, 7, 8, 9, 10, 8, 4];

// ---- lo que pasó -------------------------------------------------------------------------------
const STINTS = [];
for (let ago = 0; ago < 60 * 24; ago++) {
  const t = NOW - ago * HOUR, clock = (t / HOUR + 1) % 24, d = Math.floor(ago / 24), sites = d < 7 ? [2, 3, 3, 4, 0, 1, 5, 5] : [2, 2, 2, 3, 4, 0, 1, 5];
  for (let i = 0; i < PEOPLE[clock]; i++) {
    const site = sites[(i + clock + d) % 8], wild = site === 2 || site === 4, hits = wild && (i + d * 3 + clock) % 6 === 0 ? 1 + i % 4 : 0, angle = i * 2.4 + d;
    const kill = hits && (i + d) % 2 === 0 ? { meters: 40 + (d * 37 + clock * 11) % 460, seen: d % 5 !== 0 } : null, from = (site + 1 + (i + d) % 5) % 6;
    STINTS.push({ t, clock, who: (d * 5 + i) % 45, site, minutes: 20 + (i * 7 + clock * 3 + d) % 41, took: (i + d) % 3 ? 0 : 1 + (i + clock) % 5, hits, from: (i + clock) % 2 ? null : from,
      kill: kill && { t: t + i * 60, x: SITES[site].x, z: SITES[site].z, from: kill.seen ? [Math.round(SITES[site].x + Math.cos(angle) * kill.meters), Math.round(SITES[site].z + Math.sin(angle) * kill.meters)] : null, meters: kill.seen ? kill.meters : null },
      died: !kill && (d + clock * 7 + i * 13) % 97 === 0, born: (i + d + clock) % 5 === 0, soon: (d + i) % 4 === 0 });
  }
}

// ---- contado -----------------------------------------------------------------------------------
const cellAt = (x, z, size = SIZE) => Math.floor(z / size) * (W / size) + Math.floor(x / size);
const add = (map, key, value = 1) => map.set(key, (map.get(key) || 0) + value);
const sum = (list, value) => list.reduce((total, item) => total + value(item), 0);
const distinct = (list) => new Set(list.map((s) => s.who)).size;
const apart = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
// Vacías que se saltan y cuánto vale la siguiente, por filas desde el suroeste.
function encode(cells) {
  const out = []; let last = -1;
  for (const [i, value] of [...cells].filter(([, value]) => value > 0).sort((a, b) => a[0] - b[0])) { out.push(i - last - 1, value); last = i; }
  return out;
}
// Cuántas se saltan y cuántas seguidas están.
function encodeRuns(cells) {
  const out = []; let end = 0;
  for (const i of [...cells].sort((a, b) => a - b)) { if (out.length && i === end) out[out.length - 1]++; else out.push(i - end, 1); end = i + 1; }
  return out;
}
function decode({ cells }) { const out = new Map(); let i = -1; for (let k = 0; k < cells.length; k += 2) { i += cells[k] + 1; out.set(i, cells[k + 1]); } return out; }
function decodeRuns({ cells }) { const out = new Set(); let i = 0; for (let k = 0; k < cells.length; k += 2) { i += cells[k]; for (let n = 0; n < cells[k + 1]; n++) out.add(i++); } return out; }
// Las celdas que cruza la recta de un sitio a otro.
function line(a, b, size) { const steps = Math.ceil(apart(a, b) / size * 2), out = new Set(); for (let k = 0; k <= steps; k++) out.add(cellAt(a.x + (b.x - a.x) * k / steps, a.z + (b.z - a.z) * k / steps, size)); return out; }
// Lo que ha estado alguien, repartido en 5 × 5 celdas: casi todo, en la del medio.
function spread(cells, { x, z }, ticks) {
  const edge = Math.floor(ticks / 40);
  for (let i = -2; i <= 2; i++) for (let j = -2; j <= 2; j++) add(cells, cellAt(x + i * SIZE, z + j * SIZE), i || j ? edge : ticks - 24 * edge);
}
const inHours = (clock, start, end) => start < end ? clock >= start && clock < end : clock >= start || clock < end;
const counts = (view, bases, site) => bases || !["zones", "loot", "spawns"].includes(view) || !SITES[site].base;

function cellsOf(view, list, bases) {
  const cells = new Map();
  for (const s of list) {
    const here = SITES[s.site];
    if (view === "zones" && counts(view, bases, s.site)) spread(cells, here, s.minutes * 2);
    if (view === "loot" && s.took && counts(view, bases, s.site)) add(cells, cellAt(here.x, here.z));
    if (view === "fights") add(cells, cellAt(here.x, here.z), s.hits + (s.kill ? 1 : 0));
    if (view === "paths" && s.from !== null) for (const cell of line(SITES[s.from], here, FINE)) add(cells, cell);
    if (view === "spawns" && s.born) { spread(cells, SITES[0], 20); if (counts(view, bases, s.site)) spread(cells, here, s.soon ? 20 : 40); }
  }
  return cells;
}
// Cuánto vale un sitio en la unidad de la vista.
function worth(view, list, site) {
  const here = list.filter((s) => s.site === site);
  if (view === "zones") return sum(here, (s) => s.minutes * 60);
  if (view === "loot") return here.filter((s) => s.took).length;
  if (view === "fights") return sum(here, (s) => s.hits + (s.kill ? 1 : 0));
  return sum(list.filter((s) => s.born), (s) => (site === 0 ? 600 : 0) + (s.site === site ? s.soon ? 600 : 1200 : 0));
}
function journeys(list, ends, max) {
  const all = new Map();
  for (const s of list) { const [a, b, seconds] = ends(s); if (a === b) continue; const key = a + ">" + b; if (!all.has(key)) all.set(key, { a, b, list: [] }); all.get(key).list.push({ who: s.who, seconds }); }
  const top = [...all.values()].sort((p, q) => q.list.length - p.list.length || p.a - q.a || p.b - q.b).slice(0, max), order = [...new Set(top.flatMap(({ a, b }) => [a, b]))], n = (site) => order.indexOf(site) + 1;
  return {
    links: top.map(({ a, b, list }) => ({ a: n(a), b: n(b), times: list.length, players: distinct(list), seconds: Math.round(sum(list, (s) => s.seconds) / list.length), meters: Math.round(apart(SITES[a], SITES[b])) })),
    stops: order.map((site) => ({ n: n(site), x: SITES[site].x, z: SITES[site].z, base: SITES[site].base })),
  };
}

// Lo que contesta el central a una petición. `q`: { view, days, start, end, compare, bases }.
function answer({ view, days, start = 0, end = 24, compare = false, bases = false }) {
  const since = NOW - (days * 24 - 1) * HOUR, chosen = STINTS.filter((s) => inHours(s.clock, start, end)), list = chosen.filter((s) => s.t >= since), against = compare && view !== "paths";
  const old = chosen.filter((s) => s.t < since && s.t >= since - days * 24 * HOUR), of = days * [...Array(24).keys()].filter((h) => inHours(h, start, end)).length * (against ? 2 : 1);
  const size = view === "paths" ? FINE : SIZE, cols = W / size, unit = view === "zones" || view === "spawns" ? 30 : 1, grid = (from) => ({ size, cols, unit, cells: encode(cellsOf(view, from, bases)) });
  const kills = list.filter((s) => s.kill).map((s) => s.kill), far = kills.filter((k) => k.meters !== null).map((k) => k.meters).sort((a, b) => a - b), walked = new Set();
  for (const s of list) {
    for (let i = -2; i <= 2; i++) for (let j = -2; j <= 2; j++) walked.add(cellAt(SITES[s.site].x + i * SIZE, SITES[s.site].z + j * SIZE));
    if (s.from !== null) for (const cell of line(SITES[s.from], SITES[s.site], SIZE)) walked.add(cell);
  }
  const picture = { grid: grid(list), before: against ? grid(old) : null };
  if (against) {
    picture.changes = SITES.map((site, i) => ({ x: site.x, z: site.z, now: worth(view, list, i), before: worth(view, old, i), base: site.base, i })).filter((c) => c.now !== c.before && counts(view, bases, c.i))
      .sort((a, b) => Math.abs(b.now - b.before) - Math.abs(a.now - a.before)).map(({ i, ...c }) => c);
  }
  const born = list.filter((s) => s.born);
  if (view === "paths") {
    const trips = list.filter((s) => s.from !== null);
    Object.assign(picture, { trips: trips.length }, journeys(trips, (s) => [s.from, s.site, apart(SITES[s.from], SITES[s.site]) / 3], 10));
  } else {
    picture.places = SITES.map((site, i) => {
      const here = list.filter((s) => s.site === i), took = here.filter((s) => s.took), dead = here.filter((s) => s.kill), at = { x: site.x, z: site.z, base: site.base }, value = worth(view, list, i);
      if (!value || !counts(view, bases, i)) return null;
      if (view === "zones") return { ...at, players: distinct(here), seconds: value, visits: here.length };
      if (view === "loot") return { ...at, players: distinct(took), visits: took.length, objects: sum(took, (s) => s.took) };
      if (view === "fights") return { ...at, players: distinct(dead), kills: dead.length, hits: sum(here, (s) => s.hits), seconds: sum(here, (s) => s.minutes * 60) };
      const young = i ? born.filter((s) => s.site === i) : born;
      return { ...at, players: distinct(young), seconds: value, visits: young.length };
    }).filter(Boolean).sort(view === "loot" ? (a, b) => b.visits - a.visits : view === "fights" ? (a, b) => b.kills - a.kills || b.hits - a.hits : (a, b) => b.seconds - a.seconds);
  }
  if (view === "spawns") Object.assign(picture, { births: born.length, died: born.filter((s) => s.soon).length }, journeys(born, (s) => [0, s.site, 1800], 9));
  if (view === "fights") picture.kills = copy(kills);
  return {
    server_id: "nexo-1", view, days, from: start, to: end, compare: against, bases, since, until: NOW, counted_at: NOW - 60, first: NOW - 90 * 24 * HOUR, comparable: true, progress: { done: of, of }, world_size: W,
    hours: PEOPLE.slice(),
    summary: { players: distinct(list), seconds: sum(list, (s) => s.minutes * 60), deaths: kills.length + list.filter((s) => s.died).length, killed: kills.length, meters: far.length ? far[far.length >> 1] : null, walked: { size: SIZE, cols: W / SIZE, cells: encodeRuns(walked) } },
    picture,
  };
}
const frames = (q) => Array.from({ length: 24 }, (_, k) => answer({ ...q, start: k, end: k === 23 ? 1 : k + 2, compare: false }));

// La petición, o null si el central no la entendería.
function asked(params) {
  const known = ["view", "days", "start", "end", "tz", "compare", "bases", "frames"], names = [...params.keys()], flag = (name) => ({ 1: true, true: true, 0: false, false: false })[params.get(name) ?? "0"];
  const whole = (name, by) => { const text = params.get(name); return text === null ? by : /^\d+$/.test(text) ? Number(text) : NaN; };
  const q = { view: params.get("view"), days: whole("days", 7), start: whole("start", 0), end: whole("end", 24), tz: params.get("tz"), compare: flag("compare"), bases: flag("bases"), frames: flag("frames") };
  const fine = names.every((name) => known.includes(name)) && new Set(names).size === names.length && VIEWS.includes(q.view) && [1, 7, 30].includes(q.days) && q.start >= 0 && q.start < 24 && q.end >= 0 && q.end <= 24 && q.start !== q.end && q.tz
    && [q.compare, q.bases, q.frames].every((value) => value !== undefined);
  return fine ? q : null;
}
// Contesta a `/heat`. `change(respuesta, petición, n)` puede cambiarla o devolver otra (también HANG, DOWN, { status, body } o una promesa).
const respond = (change) => ({ url, n }) => {
  const q = asked(url.searchParams);
  if (!q) return { status: 400, body: { ok: false, error: "petición que el central no entiende: " + url.search } };
  const body = q.frames ? { frames: frames(q) } : answer(q);
  return change?.(body, q, n) ?? body;
};

// ---- la imagen del mapa ------------------------------------------------------------------------
// El sur es mar hasta 1500 m. Hay un lago que no toca el borde: cuenta como tierra.
const sea = (x, z) => z < 1500, LAKE = { x: 12500, z: 3500, r: 700 };
const wet = (x, z) => sea(x, z) || Math.hypot(x - LAKE.x, z - LAKE.z) < LAKE.r, noise = (x, y) => (Math.imul(x * 374761393 + y * 668265263 | 0, 1274126177) >>> 24);
const image = () => png(256, (x, z, grain) => wet(x, z) ? [86 + grain % 2, 132, 160] : [70 + grain % 60, 90 + (grain >> 1) % 60, 50 + (grain >> 2) % 60]);
// La misma tierra como en la foto de satélite del juego: muy oscura, con el agua lisa y, en la esquina noroeste, un bosque casi del color del agua que se distingue de ella por la textura.
const FOREST = { x: 4200, z: 11000 }, forest = (x, z) => x < FOREST.x && z > FOREST.z;
const satellite = () => png(960, (x, z, grain) => {
  if (wet(x, z)) return [24 + grain % 2, 30 + grain % 2, 18];
  const field = forest(x, z) ? 0 : 6 + noise(Math.floor(x / 640) + 999, Math.floor(z / 640)) % 30;
  return [22 + field + grain % 15, 24 + field + (grain >> 1) % 15, 10 + (field >> 1) + (grain >> 2) % 15];
});
function png(side, colour) {
  const rows = [];
  for (let y = 0; y < side; y++) {
    const row = Buffer.alloc(1 + side * 3);
    for (let x = 0; x < side; x++) row.set(colour((x + .5) * W / side, W - (y + .5) * W / side, noise(x, y)), 1 + x * 3);
    rows.push(row);
  }
  const chunk = (type, data) => { const out = Buffer.alloc(12 + data.length); out.writeUInt32BE(data.length); out.write(type, 4, "latin1"); data.copy(out, 8); out.writeUInt32BE(zlib.crc32(out.subarray(4, 8 + data.length)), 8 + data.length); return out; };
  const head = Buffer.alloc(13); head.writeUInt32BE(side); head.writeUInt32BE(side, 4); head.set([8, 2, 0, 0, 0], 8);
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", head), chunk("IDAT", zlib.deflateSync(Buffer.concat(rows))), chunk("IEND", Buffer.alloc(0))]);
}
// Qué parte de la tierra (de 0 a 1) no ha pisado nadie, con esa imagen.
function untouched(body) {
  const walked = decodeRuns(body.summary.walked); let land = 0, empty = 0;
  for (let i = 0; i < (W / SIZE) ** 2; i++) { const x = (i % (W / SIZE) + .5) * SIZE, z = (Math.floor(i / (W / SIZE)) + .5) * SIZE; if (walked.has(i)) land++; else if (!sea(x, z)) { land++; empty++; } }
  return empty / land;
}
// Todo pisado menos unos círculos { x, z, r }.
const walkedBut = (holes) => ({ size: SIZE, cols: W / SIZE, cells: encodeRuns(Array.from({ length: (W / SIZE) ** 2 }, (_, i) => i).filter((i) => holes.every((h) => Math.hypot((i % (W / SIZE) + .5) * SIZE - h.x, (Math.floor(i / (W / SIZE)) + .5) * SIZE - h.z) > h.r))) });

// ---- en la pantalla ----------------------------------------------------------------------------
const panelMap = (withImage) => ({ recorded }) => ({ ...recorded, world_size: W, has_image: !!withImage, players: [
  { ...recorded.players[0], steam64: ANA, name: "Ana", x: 5200, z: 6400 }, { uid: "u-berto", steam64: BERTO, name: "Berto", x: 8800, z: 5200, event: "disconnected", age_seconds: 100, online: null, group_id: null }] });
// Abre el mapa con su imagen (`image: false`, sin ella; `image: "satellite"`, la oscura) y pasa al calor (`terrain: true`, se queda en el terreno). Lo demás va a `open`.
async function openHeat(open, { change, heat = respond(change), image: withImage = true, terrain = false, answers, ...more } = {}) {
  const p = await open({ ...more, answers: { ["GET " + MAP]: panelMap(withImage), ["GET " + HEAT]: heat, ...answers } });
  await p.page.route("**/map/image", (route) => route.fulfill({ contentType: "image/png", body: withImage === "satellite" ? satellite() : image() }));
  await p.tab("map");
  await p.page.waitForSelector("#markers .player", { state: "attached" });
  p.heatCalls = () => p.calls.filter((c) => c.path === HEAT);
  p.lastAsked = () => asked(new URLSearchParams(p.heatCalls().at(-1)?.search));
  p.press = (selector) => { const node = p.page.locator(selector).first(); return more.touch ? node.tap() : node.click(); };
  if (!terrain) { await p.press("#map-tab-heat"); await settled(p); }
  return p;
}
// Espera a que haya contestado todo lo pedido y esté pintado.
async function settled(p) {
  let quiet = 0;
  await p.until(async () => { quiet = p.heatCalls().length && p.heatCalls().every((c) => c.done) ? quiet + 1 : 0; return quiet > 3; });
  await p.frame(); await p.painted();
}
// Dónde cae en la ventana una coordenada del mundo.
const spot = (p, x, z) => p.page.evaluate(([a, b]) => { const s = document.querySelector("#map-stage").getBoundingClientRect(), at = project(mapView(), a, b); return [s.left + at.x, s.top + at.y]; }, [x, z]);
// El color [r, g, b, a] de `#heat-layer` en unas coordenadas del mundo; null si cae fuera del lienzo.
const ink = (p, points) => p.page.evaluate((list) => {
  const canvas = document.querySelector("#heat-layer"), box = canvas.getBoundingClientRect(), stage = document.querySelector("#map-stage").getBoundingClientRect(), view = mapView(), ctx = canvas.getContext("2d");
  return list.map(([x, z]) => {
    const at = project(view, x, z), px = Math.floor((stage.left + at.x - box.left) * canvas.width / box.width), py = Math.floor((stage.top + at.y - box.top) * canvas.height / box.height);
    return px < 0 || py < 0 || px >= canvas.width || py >= canvas.height ? null : [...ctx.getImageData(px, py, 1, 1).data];
  });
}, points);

module.exports = { W, HOUR, SIZE, FINE, NOW, VIEWS, MAP, HEAT, WOLVES, NAMELESS, SITES, PEOPLE, STINTS, LAKE, FOREST, sea, forest, cellAt, encode, encodeRuns, decode, decodeRuns, answer, frames, asked, respond, image, satellite, untouched, walkedBut, panelMap, openHeat, settled, spot, ink };
