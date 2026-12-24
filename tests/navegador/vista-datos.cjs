// La historia de Ana para las pruebas de la parte 11 de CONTRATOS.md: tres días y tres runs, con sitios a distancias redondas.
// Son las 11:00 del 22 de diciembre en Madrid (10:00 UTC) y Ana sigue dentro.
//   Día 21: entra en A y va a B, la base de Los Lobos (30 min). De B a C no hay datos: se supone. En C mata a Eva y vuelve a B (45 min, 120 objetos).
//           De camino a D, el último kilómetro se supone. En D muere a manos de Berto. Cuatro minutos después nace en E, va a F y sale.
//   Día 22: entra en F, va a G, su base sin nombre, y ahí sigue.
//   Día 19: jugó media hora y no hay ninguna posición.
"use strict";
const { ANA, BERTO, CARLA, copy } = require("./banco.cjs");

const at = (d, h, m = 0, s = 0) => Date.UTC(2026, 11, d, h, m, s) / 1000;
const NOW = at(22, 10), WORLD = 15360, EVA = "76561190000000004", XSS = '<img src=x onerror="window.__xss=1">';
const WOLVES = { id: "grp_1_1_1_000001", name: "Los Lobos", own: false }, NAMELESS = { id: "grp_2_2_2_000002", name: "#TEMP#_1766000000", own: true };
const A = [3000, 3000], B = [6000, 3000], C = [6000, 6000], B2 = [6000, 3020], D = [9000, 3000], E = [1500, 9000], F = [3000, 9000], G = [3000, 12000];
const KILLED = 'asesinado por el jugador "Berto" con AKM a 45.2 m';

// ---- lo que pasó -------------------------------------------------------------------------------
const event = (t, kind, category, text, pos = null, more = {}) => ({ t, kind, category, role: "self", important: false, text, pos, ...more });
const EVENTS = [
  event(at(19, 10), "emote", "interaction", "hizo un gesto"),
  event(at(19, 10, 30), "take", "item", "cogió Clavos"),
  event(at(21, 18), "connected", "connection", "se conectó", A, { important: true }),
  event(at(21, 18, 0, 30), "spawn", "connection", "apareció con un personaje nuevo", A),
  event(at(21, 18, 12), "take", "item", "cogió Tablas", [5990, 3000]),
  event(at(21, 18, 15), "take", "item", "cogió Hacha", [6010, 3010]),
  event(at(21, 18, 20), "take", "item", "cogió Cuerda", [6000, 2990]),
  event(at(21, 18, 25), "hit", "hit", "recibió un golpe", [6015, 2995], { other: { steam64: CARLA, name: XSS } }),
  event(at(21, 18, 30), "take", "item", "cogió Vendas"),
  event(at(21, 19), "killed", "death", 'mató al jugador "Eva" con AKM a 80 m', C, { role: "killer", important: true, other: { steam64: EVA, name: "Eva" } }),
  ...Array.from({ length: 120 }, (_, i) => event(at(21, 19, 16) + i * 20, "take", "item", "cogió Caja " + (i + 1), [5980 + (i % 9) * 5, 3000 + (i % 7) * 5])),
  event(at(21, 20, 3), "hit", "hit", "recibió un disparo", [7125, 3015]),
  event(at(21, 20, 5), "unconscious", "hit", "cayó inconsciente", [7875, 3005], { important: true }),
  event(at(21, 20, 8), "killed", "death", KILLED, D, { important: true, other: { steam64: BERTO, name: "Berto" } }),
  event(at(21, 20, 8, 1), "died", "death", "murió (causa desconocida)", D, { important: true }),
  event(at(21, 20, 12), "spawn", "connection", "reapareció", E),
  event(at(21, 20, 15), "joined", "group", "entró en el grupo", null, { important: true, group: { id: WOLVES.id, name: WOLVES.name } }),
  event(at(21, 20, 30), "disconnected", "disconnection", "se desconectó", F, { important: true }),
  event(at(22, 8), "connected", "connection", "se conectó", F, { important: true }),
  event(at(22, 8, 40), "take", "item", "cogió Latas", [3010, 12010]),
  event(at(22, 9), "build", "build", "construyó un muro", [2990, 11990]),
  event(at(22, 9, 30), "take", "item", "cogió Agua"),
];
// Anda en línea recta, con un punto por minuto.
const walk = (from, to, [x0, z0], [x1, z1]) => Array.from({ length: Math.round((to - from) / 60) }, (_, i, all = Math.round((to - from) / 60)) =>
  [from + (i + 1) * 60, Math.round(x0 + (x1 - x0) * (i + 1) / all), Math.round(z0 + (z1 - z0) * (i + 1) / all)]);
const still = (from, to, [x, z]) => Array.from({ length: Math.floor((to - from) / 300) }, (_, i) => [from + (i + 1) * 300, x, z]);
const TRACK = [
  [at(21, 18), ...A], ...walk(at(21, 18), at(21, 18, 10), A, B), ...still(at(21, 18, 10), at(21, 18, 40), B),
  [at(21, 19), ...C], ...walk(at(21, 19), at(21, 19, 15), C, B2), ...still(at(21, 19, 15), at(21, 20), B2),
  ...walk(at(21, 20), at(21, 20, 5), B2, [8000, 3000]), [at(21, 20, 8), ...D],
  [at(21, 20, 12), ...E], ...walk(at(21, 20, 12), at(21, 20, 22), E, F), ...still(at(21, 20, 22), at(21, 20, 30), F), [at(21, 20, 30), ...F],
  [at(22, 8), ...F], [at(22, 8, 5), ...F], ...walk(at(22, 8, 5), at(22, 8, 30), F, G), ...still(at(22, 8, 30), NOW, G),
];
const CUTS = [at(21, 18), at(21, 20, 12)], GUESSES = [at(21, 19), at(21, 20, 8)]; // Por su hora: el índice depende de la ventana.

// ---- contado -----------------------------------------------------------------------------------
const place = (since, until, tags, pos, more = {}) => ({ kind: "place", since, until, tags, pos, base: null, kills: 0, ...more });
const move = (meters, guessed = 0, jumps = 0) => ({ kind: "move", meters, guessed, jumps });
const away = (why) => ({ kind: "away", why });
const LIFE_2 = [
  place(at(21, 18), at(21, 18, 0, 30), ["connected", "spawn"], A), move(3000),
  place(at(21, 18, 10), at(21, 18, 40), ["stop"], B, { base: WOLVES }), move(3000, 3000),
  place(at(21, 19), at(21, 19), ["kill"], C, { kills: 1 }), move(2980),
  place(at(21, 19, 15), at(21, 20), ["stop"], B2, { base: WOLVES }), move(3000, 1000),
  place(at(21, 20, 8), at(21, 20, 8, 1), ["death"], D),
];
const EVENING = [place(at(21, 20, 12), at(21, 20, 12), ["spawn"], E), move(1500), place(at(21, 20, 22), at(21, 20, 30), ["stop", "disconnected"], F)];
const TODAY = [place(at(22, 8), at(22, 8, 5), ["connected", "stop"], F), move(3000), place(at(22, 8, 30), NOW, ["stop", "now"], G, { base: NAMELESS })];
const NOTHING = [place(at(19, 10), at(19, 10, 30), ["seen", "lost"], null)];

// Pone los números, los sitios repetidos, los huecos y las cuentas que pondría el servidor.
function tell(steps, events) {
  const out = copy(steps), known = [];
  let n = 0;
  out.forEach((step, i) => {
    if (step.kind !== "place") { step.since = out[i - 1].until + .001; step.until = out[i + 1].since - .001; }
    else {
      step.n = ++n;
      let k = step.pos ? known.findIndex((p) => Math.hypot(p[0] - step.pos[0], p[1] - step.pos[1]) <= 75) : -1;
      if (step.pos && k < 0) k = known.push(step.pos) - 1;
      step.place = k < 0 ? null : k + 1;
    }
    Object.assign(step, { events: 0, counts: {} });
  });
  for (const e of events) {
    const step = out.findLast((s) => s.since <= e.t);
    step.events++;
    step.counts[e.category] = (step.counts[e.category] || 0) + 1;
  }
  return out;
}

const DAYS = [
  { day: "2026-12-22", since: at(21, 23), until: NOW, open: true, start: at(22, 8), end: NOW, played: 7200, meters: 3000, kills: 0, deaths: 0, events: 4 },
  { day: "2026-12-21", since: at(20, 23), until: at(21, 23) - .001, open: false, start: at(21, 18), end: at(21, 20, 30), played: 9000, meters: 13480, kills: 1, deaths: 1, events: 135 },
  { day: "2026-12-19", since: at(18, 23), until: at(19, 23) - .001, open: false, start: at(19, 10), end: at(19, 10, 30), played: 1800, meters: 0, kills: 0, deaths: 0, events: 2 },
];
const RUNS = [
  { since: at(21, 20, 12), until: NOW, open: true, born: true, start: at(21, 20, 12), end: null, played: 8280, meters: 4500, kills: 0, deaths: 0, sessions: 2, events: 7, death: null },
  { since: at(21, 18), until: at(21, 20, 12) - .001, open: false, born: true, start: at(21, 18), end: at(21, 20, 8), played: 7680, meters: 11980, kills: 1, deaths: 1, sessions: 1, events: 132,
    death: { t: at(21, 20, 8), text: KILLED, other: { steam64: BERTO, name: "Berto" } } },
  { since: at(19, 10), until: at(21, 18) - .001, open: false, born: false, start: at(19, 10), end: at(19, 10, 30), played: 1800, meters: 0, kills: 0, deaths: 0, sessions: 1, events: 2, death: null },
];
const SESSIONS = [
  { start: at(22, 8), end: null, start_known: true, end_known: false, kills: 0, deaths: 0 },
  { start: at(21, 18), end: at(21, 20, 30), start_known: true, end_known: true, kills: 1, deaths: 1 },
  { start: at(19, 10), end: at(19, 10, 30), start_known: false, end_known: false, kills: 0, deaths: 0 },
];

function body(since, until, steps, more = {}) {
  const inside = (t) => t >= since && t <= until, events = EVENTS.filter((e) => inside(e.t)), track = TRACK.filter((p) => inside(p[0]));
  const index = (times) => times.map((t) => track.findIndex((p) => p[0] === t)).filter((i) => i >= 0);
  return copy({
    server_id: "nexo-1", steam64: ANA, name: "Ana", retention_days: 30, since, until, track_since: TRACK[0][0], truncated: false, tz: "Europe/Madrid",
    sessions: SESSIONS, track, cuts: track.length ? [...new Set([0, ...index(CUTS)])].sort((a, b) => a - b) : [], guesses: index(GUESSES), events,
    days: DAYS, runs: RUNS, stop_seconds: 180, steps: tell(steps, events), ...more,
  });
}
const row = ({ since, until }, steps) => () => body(since, until, steps);
const DAY = [row(DAYS[0], TODAY), row(DAYS[1], [...LIFE_2, away("dead"), ...EVENING]), row(DAYS[2], NOTHING)];
const RUN = [row(RUNS[0], [...EVENING, away("offline"), ...TODAY]), row(RUNS[1], LIFE_2), row(RUNS[2], NOTHING)];

// Lo que contesta el central. `overrides` cambia una respuesta por su nombre: day0, day1, day2, run0, run1 o run2 (0 es lo último), y `other` contesta a las ventanas que no son de una fila.
function respond(overrides = {}) {
  return (ctx) => {
    const { searchParams: q } = ctx.url, name = asked(q);
    if (overrides[name]) return overrides[name](ctx);
    if (name === "other") return { status: 400, body: { error: "ventana inesperada: " + ctx.url.search } };
    return (name.startsWith("day") ? DAY : RUN)[name.at(-1)]();
  };
}
// Qué se pide: el nombre de la fila, u «other».
function asked(q) {
  const last = q.get("last"), since = q.get("since"), until = q.get("until");
  if (last) return since === null && until === null && ["day", "run"].includes(last) ? last + "0" : "other";
  for (const [name, rows] of [["day", DAYS], ["run", RUNS]]) {
    const i = rows.findIndex((r) => Math.abs(r.since - Number(since)) < .0005 && (r.open ? until === null : Math.abs(r.until - Number(until)) < .0005));
    if (since !== null && i >= 0) return name + i;
  }
  return "other";
}

module.exports = { at, NOW, WORLD, EVA, XSS, WOLVES, NAMELESS, A, B, C, B2, D, E, F, G, KILLED, EVENTS, TRACK, DAYS, RUNS, DAY, RUN, body, tell, place, move, away, respond, asked };
