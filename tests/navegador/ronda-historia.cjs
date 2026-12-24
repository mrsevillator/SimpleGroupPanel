// Segunda vuelta del modo historia (contrato, parte 6: P20, P22, P27, P30 y P31). Con un solo jugador la pantalla es la de la parte 11; al comparar, la parte 8.
// Lo que es solo de aspecto se mira en capturas.
"use strict";
const { bench, copy, DOWN, ANA } = require("./banco.cjs");
const grupos = require("./grupos-ejemplo.json");
const { tell, place, move } = require("./vista-datos.cjs");
const API = "GET /api/servers/nexo-1/", MAP = API + "map", STATE = API + "state", ROUTE = API + "players/" + ANA + "/history";
const ROUTE_PATH = "/api/servers/nexo-1/players/" + ANA + "/history";
const NOW = Date.parse("2026-12-22T10:00:00Z") / 1000, T0 = NOW - 7200; // T0 son las 09:00 en Madrid.
const flat = (text) => String(text ?? "").replace(/\s+/g, " ").trim();
const ev = (t, text, extra = {}) => ({ t, kind: "emote", category: "interaction", role: "self", important: false, text, pos: null, ...extra });
const connect = (t, pos = null) => ev(t, "se conectó", { kind: "connected", category: "connection", important: true, pos });
const leave = (t, pos = null) => ev(t, "se desconectó", { kind: "disconnected", category: "disconnection", important: true, pos });
const faint = (t, pos = null) => ev(t, "quedó inconsciente", { kind: "unconscious", important: true, pos });
const killed = (t, pos = null) => ev(t, "asesinado por Berto", { kind: "killed", category: "death", important: true, pos });
const kills = (t, pos = null, text = "mató al jugador \"Eva\"") => ev(t, text, { kind: "killed", category: "death", role: "killer", important: true, pos });
const session = (start, end, extra = {}) => ({ start, end, start_known: true, end_known: end != null, kills: 0, deaths: 0, ...extra });
// n + 1 puntos [t, x, z] en línea recta de a hasta b.
const line = (a, b, n) => Array.from({ length: n + 1 }, (_, i) => a.map((v, k) => Math.round(v + (b[k] - v) * i / n)));
// Filas de days y de runs de la parte 3 para una ventana.
const day = (since, until, extra = {}) => ({ day: new Date((since + 3600) * 1000).toISOString().slice(0, 10), since, until, open: false, start: since, end: until,
  played: Math.max(0, until - since), meters: 0, kills: 0, deaths: 0, events: 0, ...extra });
const run = (since, until, extra = {}) => ({ since, until, open: false, born: true, start: since, end: until, played: Math.max(0, until - since), meters: 0,
  kills: 0, deaths: 0, sessions: 1, events: 0, death: null, ...extra });
// La ruta del central (parte 3): la ventana pedida, o el último día / la última run si solo llega `last=`.
// `track` y `events` se recortan a la ventana; `steps` se cuentan con tell (n, huecos, events y counts), como el servidor.
const central = ({ sessions = [], days = [], runs = [], steps = [], track = [], events = [], cuts = null, guesses = [], stop_seconds = 0, ...over }) => ({ url }) => {
  const q = (k) => url.searchParams.has(k) ? Number(url.searchParams.get(k)) : null, last = url.searchParams.get("last");
  const row = last ? (last === "run" ? runs : days)[0] : [...days, ...runs].find((r) => r.since === q("since")) || { since: q("since"), until: q("until"), open: q("until") === null };
  const since = row.since, until = row.until ?? q("until") ?? NOW, inside = (t) => t >= since - 0.5 && t <= until + 0.5;
  const win = events.filter((e) => inside(e.t)), points = track.filter((p) => inside(p[0]));
  return copy({ server_id: "nexo-1", steam64: ANA, name: "Ana", retention_days: 30, since, until, track_since: sessions.at(-1)?.start ?? points[0]?.[0] ?? null,
    truncated: false, tz: "Europe/Madrid", stop_seconds, sessions, days, runs, steps: tell(steps, win),
    cuts: cuts ?? (points.length ? [0] : []), guesses, track: points, events: win, ...over });
};

bench("RONDA HISTORIA", async ({ open, part, recorded }) => {
  const world = copy(recorded[MAP].body), sample = world.players[0], WOLVES = grupos.groups[0];
  world.players = [{ ...sample, uid: "uid-0", steam64: ANA, name: "Ana", online: true, event: "position", age_seconds: 5, x: 5200, z: 6400, group_id: WOLVES.id },
    { ...sample, uid: "uid-1", steam64: null, name: "Vecino", online: true, event: "position", age_seconds: 5, x: 12000, z: 2500, group_id: null }];
  world.flags = [{ ...world.flags[0], group_id: WOLVES.id, name: WOLVES.name, x: 9000, z: 11000 }];
  const withGroups = ({ recorded: r }) => { r.groups = copy(grupos.groups); Object.assign(r.players.find((x) => x.steam64 === ANA), { name: "Ana", dayz_name: "Ana" }); return r; };
  const base = { [STATE]: withGroups, [MAP]: () => copy(world), [API + "group-history"]: () => ({ server_id: "nexo-1", started_at: null, items: [], next_before: null }) };

  const see = (p, sel) => p.page.evaluate((s) => { const el = document.querySelector(s); return !!el && el.getClientRects().length > 0; }, sel);
  const text = async (p, sel) => flat(await p.page.evaluate((s) => document.querySelector(s)?.textContent, sel));
  const zoom = async (p) => Number((await text(p, "#zoom-level")).replace(/[^\d]/g, ""));
  const chosen = (p) => p.page.evaluate(() => document.querySelector('#history-events [data-event][aria-current="true"]')?.dataset.event ?? null);
  const histCalls = (p) => p.calls.filter((c) => c.method === "GET" && c.path === ROUTE_PATH);
  const menu = async (p) => {
    await p.tab("map");
    // Existe unos 10 ms antes de pintarse, y sin pintar nadie puede tocarlo.
    await p.page.waitForSelector('#markers [data-marker="player:uid-0"]:not([hidden])', { state: "attached" });
    await p.page.evaluate(() => document.querySelector('#markers [data-marker="player:uid-0"]').click());
    await p.page.waitForSelector("#player-menu", { state: "visible" });
  };
  // La historia de la pantalla nueva está pintada: pasos en la lista y ningún aviso de que siga cargando.
  const painted = (p) => p.page.evaluate(() => {
    const panel = document.querySelector("#map-history"), status = document.querySelector("#history-status");
    if (!panel || panel.hidden) return false;
    const msg = status && !status.hidden ? status.textContent.trim() : "";
    return !/^cargando/i.test(msg) && document.querySelectorAll("#history-steps > li[data-step]").length > 0;
  });
  const loaded = async (p, from = 0) => {
    let stable = 0;
    await p.until(async () => {
      const calls = histCalls(p);
      if (calls.length <= from || calls.slice(from).some((c) => !c.done)) { stable = 0; return false; }
      stable = await painted(p) ? stable + 1 : 0;
      return stable >= 3;
    }, 20000);
    await p.frame();
  };
  const enter = async (p) => {
    const n = histCalls(p).length;
    await menu(p);
    await p.page.locator('#player-menu [data-player-action="history"]').click();
    await loaded(p, n);
  };
  // En la pantalla nueva las marcas del mapa son las del paso abierto.
  const openStep = async (p, index = 0) => {
    await p.page.locator(`#history-steps > li[data-step="${index}"] > button.history-step`).click();
    await p.frame();
    await p.page.waitForTimeout(40);
  };
  const listed = async (p, i) => {
    await p.page.locator(`#history-events [data-event="${i}"]`).first().click();
    await p.frame();
    await p.page.waitForTimeout(80);
  };
  // Con el reloj de la página parado: espera a que pase lo que se espera, avanzando el reloj a pasos cortos.
  const settle = async (p, test, tries = 200) => {
    for (let i = 0; i < tries; i++) {
      if (await test()) return true;
      await p.advance(100, 50);
      await p.page.waitForTimeout(10);
    }
    return Boolean(await test());
  };

  await part("P20", async (check) => {
    const card = (p) => p.page.evaluate(() => { const s = (q) => { const el = document.querySelector(q); return !!el && el.getClientRects().length > 0; }; return { menu: s("#player-menu"), title: s("#detail-title"), name: document.querySelector("#detail-title")?.textContent.trim() }; });
    let p = await open({ answers: base });
    await menu(p);
    await p.page.locator('#markers [data-marker^="flag:"]').first().focus();
    await p.page.keyboard.press("Enter");
    await p.until(async () => (await card(p)).title);
    let now = await card(p);
    check(now.title && !now.menu && now.name === WOLVES.name, `con el menú abierto, abrir una bandera con el teclado debería enseñar la ficha del grupo; se ve ${JSON.stringify(now)}`);
    await p.close();
    p = await open({ answers: base });
    await menu(p);
    await p.page.locator("#global-search").focus();
    await p.page.fill("#global-search", "Berto");
    await p.page.waitForSelector('#search-results [role="option"]');
    await p.page.keyboard.press("Enter");
    await p.until(async () => (await card(p)).title);
    now = await card(p);
    check(now.title && !now.menu && now.name === "Berto", `con el menú abierto, abrir un resultado de la búsqueda debería enseñar su ficha; se ve ${JSON.stringify(now)}`);
    await p.close();
  });

  await part("P22", async (check) => {
    const events = [connect(T0, [3000, 3000]), kills(T0 + 1500, [6000, 4500])];
    const track = line([T0, 3000, 3000], [T0 + 3000, 9000, 6000], 100);
    const story = { sessions: [session(T0, null)], track, events, steps: [place(T0, T0 + 3000, ["connected", "stop", "now"], [3000, 3000])],
      days: [day(T0, NOW, { open: true, end: NOW, start: T0, played: 3000, meters: 6708, deaths: 1, events: 2 })],
      runs: [run(T0, NOW, { open: true, end: null, played: 3000, meters: 6708, deaths: 1, events: 2 })] };
    let p = await open({ answers: { ...base, [MAP]: DOWN, [ROUTE]: central(story) } });
    await p.page.waitForSelector(`#players-body [data-card="${ANA}"]`, { state: "attached" });
    await p.page.evaluate((id) => document.querySelector(`#players-body [data-card="${id}"]`).click(), ANA);
    const from = histCalls(p).length;
    await p.page.locator('#detail [data-player-action="history"]').first().click();
    await loaded(p, from);
    // En la pantalla nueva las marcas salen con el paso abierto y el cursor con «Minuto a minuto».
    await openStep(p, 0);
    await p.page.locator("#history-minute").click();
    await p.frame();
    const state = () => p.page.evaluate(() => { const c = document.querySelector("#history-route"); let ink = 0; if (c.width) { const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; for (let i = 3; i < d.length; i += 4) if (d[i]) ink++; } return { ink, marks: document.querySelectorAll("#history-marks .history-mark").length, cursor: !document.querySelector("#history-cursor").hidden, zoom: !document.querySelector("#zoom-in").disabled }; });
    const s = await state();
    check(s.ink > 100 && s.marks === 2 && s.cursor, `con /map caído, la historia debería dibujarse igual: ${JSON.stringify(s)}`);
    if (check(s.zoom, "con /map caído, en la historia se debería poder acercar")) {
      const z = await zoom(p);
      await p.page.locator("#zoom-in").click();
      check(await p.until(async () => await zoom(p) > z), "acercar debería funcionar con /map caído");
    }
    await p.close();
    let down = false;
    p = await open({ clock: true, answers: { ...base, [MAP]: () => down ? DOWN : copy(world), [ROUTE]: central(story) } });
    await p.tab("map");
    await settle(p, () => p.page.evaluate(() => { const m = document.querySelector('#markers [data-marker="player:uid-0"]'); return !!m && !m.hidden; }));
    await p.page.evaluate(() => document.querySelector('#markers [data-marker="player:uid-0"]').click());
    await settle(p, () => p.page.evaluate(() => { const m = document.querySelector("#player-menu"); return !!m && !m.hidden; }));
    const from2 = histCalls(p).length;
    await p.page.evaluate(() => document.querySelector('#player-menu [data-player-action="history"]').click());
    await settle(p, async () => histCalls(p).length > from2 && histCalls(p).every((c) => c.done) && await painted(p));
    await p.page.evaluate(() => document.querySelector("#history-minute").click());
    await settle(p, () => p.page.evaluate(() => !document.querySelector("#history-clock").hidden));
    const terrain = () => p.page.evaluate(() => { const c = document.querySelector("#terrain"), d = c.width ? c.getContext("2d").getImageData(0, 0, c.width, c.height).data : []; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; });
    const drawn = await terrain();
    check(drawn > 1000, `la prueba no ha conseguido que se pinte el terreno (${drawn})`);
    down = true;
    await p.advance(75000, 5000);
    check(await terrain() > drawn * 0.5, "si /map lleva un rato fallando, el terreno no debería borrarse en modo historia");
    check(!(await p.page.locator("#zoom-in").isDisabled()), "si /map lleva un rato fallando, se debería poder seguir acercando");
    await p.close();
  });

  await part("P27", async (check) => {
    const D = [8000, 6000];
    const reach = async (p, want, near = Infinity) => {
      const got = new Set();
      for (let n = 0; n < 14 && got.size < want; n++) {
        // Marcas que se pueden pulsar: su icono está encima de todo en su centro y dentro del mapa.
        const free = await p.page.evaluate(({ at, near }) => { const s = document.querySelector("#map-stage").getBoundingClientRect(); return [...document.querySelectorAll("#history-marks .history-mark")].filter((m) => at.includes(m.dataset.event) || m.dataset.cluster).map((m) => { const r = (m.querySelector(".icon") || m).getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2; return { x, y, ok: Math.hypot(x - s.left - s.width / 2, y - s.top - s.height / 2) < near && x > s.left && y > s.top && x < s.right && y < s.bottom && document.elementFromPoint(x, y)?.closest(".history-mark") === m }; }).filter((m) => m.ok); }, { at: p.there, near: near === Infinity ? 1e9 : near });
        if (!free.length) break;
        const m = free[n % free.length];
        await p.page.mouse.click(m.x, m.y);
        await p.frame();
        await p.page.waitForTimeout(120);
        const id = await chosen(p);
        if (p.there.includes(id)) got.add(id);
      }
      return got;
    };
    const deathEvents = [connect(T0, [3000, 3000]), faint(T0 + 1170, D), killed(T0 + 1200, D), leave(T0 + 1260, D)];
    const death = { sessions: [session(T0, T0 + 1300, { deaths: 1 })], track: line([T0, 3000, 3000], [T0 + 1200, ...D], 40), events: deathEvents,
      steps: [place(T0, T0 + 600, ["connected", "stop"], [3000, 3000]), move(1500), place(T0 + 1170, T0 + 1300, ["stop", "death", "disconnected"], D)],
      days: [day(T0, T0 + 1300, { start: T0, end: T0 + 1300, played: 1300, deaths: 1, events: 4 })], runs: [run(T0, T0 + 1300, { deaths: 1, events: 4 })] };
    let p = await open({ width: 1440, height: 900, answers: { ...base, [ROUTE]: central(death) } });
    p.there = ["1", "2", "3"];
    await enter(p);
    await openStep(p, 2);
    const seen = await p.page.evaluate(() => [...document.querySelectorAll("#history-marks .history-mark")].filter((m) => Number(m.dataset.event) > 0).map((m) => m.getAttribute("aria-label")));
    check(seen.some((label) => /asesinado por Berto/.test(label)), `la muerte queda tapada por otro evento del mismo punto: ${JSON.stringify(seen)}`);
    // La marca con un grupo se pulsa donde está su icono (va por encima de la parada, que taparía el centro del botón).
    const mark = await p.page.evaluate(() => { const m = [...document.querySelectorAll("#history-marks .history-mark")].filter((n) => n.querySelector("svg")).at(-1); if (!m) return null; const r = (m.querySelector(".icon") || m).getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; });
    if (mark) await p.page.mouse.click(mark.x, mark.y);
    await p.frame();
    await p.page.waitForTimeout(60);
    check(await chosen(p) === "2", `la primera pulsación en el grupo debería elegir la muerte (2); elige ${await chosen(p)}`);
    let got = await reach(p, 3);
    check(got.size === 3, `inconsciente, muerte y desconexión en el mismo punto: desde el mapa solo se llega a ${[...got].join() || "ninguno"}`);
    await p.close();
    const crowdEvents = Array.from({ length: 70 }, (_, i) => i < 5 ? kills(T0 + i * 40, D, "baja junta " + i) : kills(T0 + i * 40, [2000 + (i % 9) * 1300, 2500 + Math.floor(i / 9) * 1300], "baja suelta " + i));
    const crowd = { sessions: [session(T0, T0 + 3600)], track: line([T0, 3000, 3000], [T0 + 3600, ...D], 120), events: crowdEvents,
      steps: [place(T0, T0 + 3600, ["connected", "now"], [3000, 3000])],
      days: [day(T0, T0 + 3600, { start: T0, end: T0 + 3600, played: 3600, events: 70 })], runs: [run(T0, T0 + 3600, { events: 70 })] };
    p = await open({ width: 1440, height: 900, answers: { ...base, [ROUTE]: central(crowd) } });
    p.there = ["0", "1", "2", "3", "4"];
    await enter(p);
    await openStep(p, 0);
    await listed(p, 0);
    got = await reach(p, 4, 70);
    check(got.size >= 4, `con muchas marcas y cinco en el mismo punto, desde el mapa solo se llega a ${[...got].join() || "ninguna"}`);
    await p.close();
    // Con el dedo cuenta el icono que se ve (va por encima del punto), no el punto de la marca de al lado.
    const nearEvents = [connect(T0, [5000, 5000]), connect(T0 + 1800, [5000, 6200])];
    const near = { sessions: [session(T0, T0 + 3600)], track: line([T0, 1000, 1000], [T0 + 3600, 9000, 9000], 60), events: nearEvents,
      steps: [place(T0, T0 + 3600, ["connected", "now"], [5000, 5000])],
      days: [day(T0, T0 + 3600, { start: T0, end: T0 + 3600, played: 3600, events: 2 })], runs: [run(T0, T0 + 3600, { events: 2 })] };
    p = await open({ width: 390, height: 844, touch: true, answers: { ...base, [ROUTE]: central(near) } });
    await enter(p);
    await openStep(p, 0);
    const icons = await p.page.evaluate(() => [...document.querySelectorAll("#history-marks .history-mark")].map((m) => { const b = (m.querySelector(".icon") || m).getBoundingClientRect(); return { event: m.dataset.event, x: b.x + b.width / 2, y: b.y + b.height / 2 }; }));
    const low = icons.find((m) => m.event === "0"), high = icons.find((m) => m.event === "1");
    check(icons.length === 2 && !!low && !!high && low.y - high.y > 30 && low.y - high.y < 45, `preparación: dos marcas a unos 37 px, y salen ${JSON.stringify(icons)}`);
    await p.page.touchscreen.tap(low.x, low.y);
    await p.frame();
    await p.page.waitForTimeout(120);
    check(await chosen(p) === "0", `tocar el icono de abajo elige la marca ${await chosen(p)}`);
    await p.close();
    // Y con el ratón: la zona invisible de una marca no tapa el icono de la de al lado. A 37 px, sea cual sea el encuadre.
    const places = () => p.page.evaluate(() => [...document.querySelectorAll("#history-marks .history-mark")].map((m) => { const b = (m.querySelector(".icon") || m).getBoundingClientRect(); return { event: m.dataset.event, x: b.x + b.width / 2, y: b.y + b.height / 2 }; }));
    const apart = (list) => { const a = list.find((m) => m.event === "0"), b = list.find((m) => m.event === "1"); return a && b ? a.y - b.y : 0; };
    let metres = 3000;
    for (const last of [false, true]) {
      p = await open({ width: 1440, height: 900, answers: { ...base, [ROUTE]: central({ ...near, events: [connect(T0, [5000, 5000]), connect(T0 + 1800, [5000, 5000 + metres])] }) } });
      await enter(p);
      await openStep(p, 0);
      if (last) break;
      metres *= 37 / apart(await places());
      await p.close();
    }
    for (const [first, then] of [["1", "0"], ["0", "1"]]) {
      let now = await places();
      check(now.length === 2 && apart(now) > 30 && apart(now) < 46, `preparación con ratón: dos marcas juntas, y salen ${JSON.stringify(now)}`);
      await p.page.mouse.click(now.find((m) => m.event === first).x, now.find((m) => m.event === first).y);
      await p.frame();
      await p.page.waitForTimeout(120);
      check(await chosen(p) === first, `con el ratón, el icono ${first} elige la marca ${await chosen(p)}`);
      now = await places();
      await p.page.mouse.click(now.find((m) => m.event === then).x, now.find((m) => m.event === then).y);
      await p.frame();
      await p.page.waitForTimeout(120);
      check(await chosen(p) === then, `con el ratón y la marca ${first} elegida, el icono ${then} elige la ${await chosen(p)}`);
      await p.page.keyboard.press("Escape").catch(() => {});
      await p.frame();
      if (!(await see(p, "#map-history"))) { await enter(p); await openStep(p, 0); }
    }
    await p.close();
  });

  await part("P30", async (check) => {
    const events = [connect(T0), kills(T0 + 600, [4460, 8190])];
    const story = { sessions: [session(T0, T0 + 3600)], track: line([T0, 4000, 5000], [T0 + 3600, 9000, 8300], 120), events,
      steps: [place(T0, T0 + 3600, ["connected", "stop", "now"], [4000, 5000])],
      days: [day(T0, T0 + 3600, { start: T0, end: T0 + 3600, played: 3600, events: 2 })], runs: [run(T0, T0 + 3600, { events: 2 })] };
    const located = '#event-context [data-player-action="history"]';
    const perms = ["map.view"]; // Ve el mapa, pero no puede abrir fichas.
    let p = await open({ perms, answers: { ...base, [STATE]: ({ recorded: r }) => ({ me: { perms }, health: r.health }), [ROUTE]: central(story) } });
    await p.tab("map");
    await p.page.waitForSelector("#markers [data-marker]", { state: "attached" });
    await p.page.evaluate(() => document.querySelector("#map-side-tab-players").click());
    const row = (name) => p.page.locator("#map-player-list li", { hasText: name }).locator(".map-player");
    await row("Vecino").click();
    check(await see(p, "#event-context") && !(await see(p, located)), "un jugador sin Steam64 no tiene historia: sin botón");
    await row("Ana").click();
    if (check(await see(p, located) && /Ver historia/.test(await text(p, located)), "al localizar a un jugador, #event-context debería llevar «Ver historia»")) {
      const n = histCalls(p).length;
      await p.page.locator(located).click();
      await loaded(p, n);
      check(await see(p, "#map-history") && await text(p, "#history-name") === "Ana", "«Ver historia» del aviso debería abrir la historia de Ana");
    }
    await p.close();
    p = await open({ answers: { ...base, [ROUTE]: central(story), [API + "server-events"]: ({ recorded: r }) => { r.events = [{ ...r.events[0], t: T0, steam64: ANA, name: "Ana", pos: [4319, 4915] }]; return r; } } });
    await p.tab("map");
    await p.page.locator("#event-list .event-locate").first().click();
    check(await see(p, located), "al localizar un evento de un jugador con Steam64, #event-context debería llevar «Ver historia»");
    await p.page.locator("#event-dismiss").click();
    await p.page.locator("#fit-map").click();
    await p.frame();
    await enter(p);
    await openStep(p, 0);
    await listed(p, 1);
    if (check(await see(p, "#history-copy") && /Copiar/.test(await p.page.evaluate(() => { const el = document.querySelector("#history-copy"); return el.getAttribute("aria-label") || el.textContent; })), "#history-selection debería llevar #history-copy «Copiar»")) {
      await p.page.evaluate(() => { window.__copied = []; Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (t) => { window.__copied.push(t); } } }); });
      await p.page.locator("#history-copy").click();
      await listed(p, 0);
      await p.page.locator("#history-copy").click();
      const [first, second] = await p.page.evaluate(() => window.__copied);
      check(first === '22/12/2026 09:10:00 · Ana · mató al jugador "Eva" · X 4460 · Z 8190', `«Copiar» debería dar fecha, jugador, texto y coordenadas; da «${first}»`);
      check(second === "22/12/2026 09:00:00 · Ana · se conectó", `sin posición, «Copiar» no debería inventarla; da «${second}»`);
    }
    await p.close();
  });

  await part("P31", async (check) => {
    const events = [connect(T0, [4000, 5000])];
    const story = { sessions: [session(T0, T0 + 3600), session(T0 - 86400, T0 - 82800, { start_known: false })],
      track: line([T0, 4000, 5000], [T0 + 3600, 9000, 8300], 120), events,
      steps: [place(T0, T0 + 3600, ["connected", "stop", "now"], [4000, 5000])],
      days: [day(T0, T0 + 3600, { start: T0, end: T0 + 3600, played: 3600, events: 1 }), day(T0 - 86400, T0 - 82800, { events: 0 })],
      runs: [run(T0, T0 + 3600, { events: 1 }), run(T0 - 86400, T0 - 82800, { born: false, events: 0 })] };
    const p = await open({ answers: { ...base, [ROUTE]: central(story) } });
    await menu(p);
    const usual = await text(p, "#fit-map");
    check(await text(p, "#detail-kind") === "Jugador en el mapa", `el menú debería decir «Jugador en el mapa»; dice «${await text(p, "#detail-kind")}»`);
    const n = histCalls(p).length;
    await p.page.locator('#player-menu [data-player-action="history"]').click();
    await loaded(p, n);
    // No hay lista de sesiones: las horas van en lo que se ve y en la lista de días y runs.
    const hours = (await text(p, "#history-current")) + " " + (await text(p, "#history-spans"));
    check(/09:00/.test(hours) && !/\d\d:\d\d:\d\d/.test(hours), `las horas de los días deberían ir sin segundos: ${hours}`);
    check(await text(p, "#fit-map") === "Encuadrar recorrido", `en modo historia, #fit-map debería decir «Encuadrar recorrido»; dice «${await text(p, "#fit-map")}»`);
    await p.page.locator("#history-exit").click();
    await p.frame();
    check(await text(p, "#fit-map") === usual, "al salir, #fit-map debería volver a su texto");
    await p.close();
  });
});
