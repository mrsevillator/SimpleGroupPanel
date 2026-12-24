// Prueba del contrato «3. Historia de un jugador en el mapa» (H1 a H9), adaptada a la vista nueva (parte 11).
// Lo de un jugador que sigue siendo de esta parte: el menú del jugador (H1), entrar desde la ficha (H2), que lo demás no estorbe (H8)
// y lo que falta o falla (H9). Los días, runs, pasos, ruta, paradas, marcas y barra están en vista.cjs.
"use strict";
const { bench, deferred, ANA, BERTO, CARLA, copy } = require("./banco.cjs");
const V = require("./vista-datos.cjs");
const { WOLVES, DAYS, DAY, respond } = V;

const GRP = WOLVES.id;
const MAP_KEY = "GET /api/servers/nexo-1/map";
const STATE_KEY = "GET /api/servers/nexo-1/state";
const ROUTE = "GET /api/servers/nexo-1/players/" + ANA + "/history";
const IDLE = "76561190000000099"; // Sin ninguna sesión.

// Mapa: Ana con Steam64, Beto sin Steam64, Carla y la bandera de Los Lobos.
const MAP = {
  ok: true, world_size: 15360, has_image: false,
  flags: [{ group_id: GRP, name: WOLVES.name, tier: 3, x: 12913.68, z: 9299.7, members: 1, online_members: null }],
  players: [
    { uid: "uid-ana", steam64: ANA, name: "Ana", x: 4319, z: 4915, event: "disconnected", age_seconds: 1571652.5, online: null, group_id: GRP },
    { uid: "uid-beto", steam64: null, name: "Beto", x: 12953.8, z: 8421.8, event: "disconnected", age_seconds: 1664063.5, online: null, group_id: null },
    { uid: "uid-carla", steam64: CARLA, name: "Carla", x: 7000, z: 7000, event: "connected", age_seconds: 5, online: true, group_id: null },
  ],
};

// ---- lo que contestó un central de verdad (historia-completa.json) -------------------------------------
// La interfaz añade siempre tz y el orden de los parámetros no está fijado: se busca comparando los parámetros, sin tz.
const real = require("./historia-completa.json");
const routeOf = (steam) => "GET /api/servers/nexo-1/players/" + steam + "/history";
function recording(steam, search) {
  const route = routeOf(steam), want = new URLSearchParams(search);
  want.delete("tz");
  const names = [...want.keys()].sort().join();
  for (const key of Object.keys(real)) {
    if (!key.startsWith(route) || (key.length > route.length && key[route.length] !== "?")) continue;
    const have = new URLSearchParams(key.length > route.length ? key.slice(route.length + 1) : "");
    if ([...have.keys()].sort().join() !== names) continue;
    const same = [...have].every(([name, value]) => {
      const mine = want.get(name);
      if (mine === null) return false;
      return /^-?\d+(\.\d+)?$/.test(value) && /^-?\d+(\.\d+)?$/.test(mine) ? Math.abs(Number(value) - Number(mine)) < 0.002 : value === mine;
    });
    if (same) return real[key];
  }
  return null;
}
const latest = real[ROUTE], oldest = latest.sessions.at(-1), whole = real[ROUTE + "?since=" + oldest.start];
const story = (overrides = {}, steam = ANA, name = "Ana") => ({
  [MAP_KEY]: ({ recorded }) => {
    Object.assign(recorded.players[0], { steam64: steam, name, x: 5200, z: 6400 });
    return recorded;
  },
  [ROUTE]: ({ url }) => recording(steam, url.search) || latest,
  [routeOf(BERTO)]: ({ url }) => recording(BERTO, url.search) || real[routeOf(BERTO)],
  [routeOf(IDLE)]: ({ url }) => recording(IDLE, url.search) || real[routeOf(IDLE)],
  "GET /api/servers/nexo-1/group-history": { items: [], next_before: null },
  ...overrides,
});

// ---- utilidades -----------------------------------------------------------------------------------
const norm = (s) => String(s || "").replace(/\s+/g, " ").trim();
const PLAYER = ".marker.player", HISTORY = '[data-player-action="history"]';
const screen = (width) => ({ width, height: width <= 430 ? 844 : 1000, touch: width <= 430 });
// Adelanta el reloj falso (los rAF y temporizadores de la página solo corren con esto).
async function tick(p, ms = 80) { await p.page.clock.runFor(ms); await p.page.waitForTimeout(12); }
// Con el reloj congelado un waitFor no avanza: se espera en bucle adelantando el reloj.
async function shown(p, test, ms = 15000) {
  let ok = false;
  await p.until(async () => { await tick(p, 60); ok = await test(); return ok; }, ms);
  return ok;
}
const text = (p, selector) => p.page.locator(selector).innerText();
const focused = (p, selector) => p.page.evaluate((s) => document.activeElement.matches(s), selector);
const center = async (node) => { const b = await node.boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2]; };
const apart = ([x, y], [a, b]) => Math.hypot(x - a, y - b);

const playerMarker = (p, name) => p.page.locator(`.marker.player[aria-label^="${name} "]`);
async function clickMarker(p, locator) {
  const b = await locator.boundingBox();
  await p.page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
  await tick(p, 120);
}
// Espera a que la historia esté pintada en la vista nueva: pasos (o el aviso) y ninguna petición de historia en vuelo.
async function loaded(p, ms = 15000) {
  let stable = 0;
  await p.until(async () => {
    await p.page.clock.runFor(40);
    if (p.calls.some((c) => c.path.endsWith("/history") && !c.done)) { stable = 0; return false; }
    const painted = await p.page.evaluate(() => {
      const panel = document.querySelector("#map-history");
      if (!panel || panel.hidden) return false;
      const steps = document.querySelectorAll("#history-steps > li[data-step]").length, spans = document.querySelectorAll("#history-spans button[data-span]").length;
      const status = document.querySelector("#history-status"), message = status && !status.hidden ? status.textContent.trim() : "";
      return steps > 0 || spans > 0 || (!!message && !/^cargando/i.test(message));
    });
    stable = painted ? stable + 1 : 0;
    return stable >= 4;
  }, ms);
  await tick(p, 80);
}
// Entra en la historia de Ana desde el menú del marcador.
async function start(p, wait = true) {
  await p.page.locator(PLAYER).first().click();
  await p.page.locator("#player-menu " + HISTORY).click();
  if (wait) await loaded(p);
}
async function openStory(open, { width = 1440, answers = story(), perms } = {}) {
  const p = await open({ ...screen(width), clock: true, answers, perms });
  await p.page.waitForSelector("#nav-map", { state: "attached" });
  await p.tab("map");
  await p.page.waitForSelector(PLAYER, { state: "attached" });
  await tick(p, 120);
  return p;
}
// Abre la historia de Ana desde el menú del marcador con el mapa ya pintado.
async function openMap(open, { answers = {}, perms, extraAnswers = {} } = {}) {
  const base = { clock: true, answers: { [MAP_KEY]: MAP, [ROUTE]: respond(), ...extraAnswers, ...answers } };
  if (perms) {
    base.perms = perms;
    // Sin players.view el servidor manda /state recortado (con `me`), no la foto entera.
    if (!perms.includes("players.view")) base.answers[STATE_KEY] = (ctx) => ({ me: { perms }, health: ctx.recorded.health });
  }
  const p = await open(base);
  if (await p.page.locator("#nav-map").count()) await p.tab("map");
  await p.page.waitForSelector(".marker.player", { state: "attached" });
  await tick(p, 120);
  return p;
}
async function enterViaMenu(p) {
  await clickMarker(p, playerMarker(p, "Ana"));
  const hist = p.page.locator("#player-menu " + HISTORY);
  if (!(await hist.count())) return false;
  await hist.click();
  await tick(p, 120);
  return p.page.locator("#map-history").isVisible().catch(() => false);
}
// Muestra el reloj de la vista nueva, que no sale de entrada.
async function showClock(p) {
  if (await p.page.locator("#history-clock").isHidden()) { await p.page.locator("#history-minute").click(); await tick(p, 100); }
}
const rangeNow = (p) => p.page.locator("#history-time").evaluate((r) => ({ value: r.valueAsNumber, min: Number(r.min), max: Number(r.max) }));
async function seek(p, value, release = true) {
  await p.page.locator("#history-time").evaluate((r, { value, release }) => {
    r.value = String(value);
    r.dispatchEvent(new Event("input", { bubbles: true }));
    if (release) r.dispatchEvent(new Event("change", { bubbles: true }));
  }, { value, release });
  await tick(p, 120);
}
const stepButton = (p, i) => p.page.locator(`#history-steps li[data-step="${i}"] > button.history-step`);
async function openStep(p, i) {
  await stepButton(p, i).click();
  await tick(p, 100);
}
// Abre el primer paso que tenga eventos en la lista.
async function openStepWithEvents(p) {
  const total = await p.page.locator("#history-steps > li[data-step]").count();
  for (let i = 0; i < total; i++) {
    await openStep(p, i);
    if (await p.page.locator("#history-events .history-event").count()) return i;
  }
  return -1;
}
// Abre el paso donde cae un evento del tramo y lo pulsa en la lista.
async function listed(p, index) {
  const total = await p.page.locator("#history-steps > li[data-step]").count();
  for (let i = 0; i < total; i++) {
    await openStep(p, i);
    const row = p.page.locator(`#history-events [data-event="${index}"]`);
    if (await row.count()) { await row.first().click(); await tick(p, 120); return true; }
  }
  return false;
}
// Centro de las marcas y paradas relativos al recuadro del mapa.
async function marksOf(p, selector) {
  return p.page.evaluate((s) => {
    const stage = document.querySelector("#map-stage").getBoundingClientRect(), out = {};
    for (const el of document.querySelectorAll(s)) {
      const r = el.getBoundingClientRect();
      out[(el.getAttribute("aria-label") || el.textContent || el.dataset.event || "").trim()] = { x: r.left + r.width / 2 - stage.left, y: r.top + r.height / 2 - stage.top };
    }
    return out;
  }, selector);
}
// Marcadores del mapa, con su sitio en la pantalla.
const markersOf = (p) => p.page.evaluate(() => {
  const stage = document.querySelector("#map-stage").getBoundingClientRect();
  return [...document.querySelectorAll(".marker")].map((m) => {
    const r = m.getBoundingClientRect();
    return { key: m.dataset.marker || m.className + "|" + (m.getAttribute("aria-label") || ""), visible: !m.hidden && r.width > 0 && r.height > 0 && getComputedStyle(m).display !== "none",
      x: r.left + r.width / 2 - stage.left, y: r.top + r.height / 2 - stage.top };
  });
});
// En el móvil nada se sale de la pantalla, todo lo que se pulsa mide 40 px y el texto, 12.
async function fits(p, check) {
  const faults = await p.page.evaluate(() => {
    const bad = [], root = document.documentElement;
    if (root.scrollWidth > root.clientWidth) bad.push("ancho " + root.scrollWidth + " de " + root.clientWidth);
    for (const n of document.querySelectorAll("#map-history *, #player-menu *, #history-clock *, .history-mark, #history-key")) {
      if (!n.checkVisibility()) continue;
      const r = n.getBoundingClientRect();
      if (n.matches("button, label, select, input[type=range]") && Math.min(r.width, r.height) < 39.9) bad.push(n.outerHTML.slice(0, 60));
      if (parseFloat(getComputedStyle(n).fontSize) < 12 && n.textContent.trim()) bad.push("texto " + n.tagName);
    }
    return bad;
  });
  check(!faults.length, "no cabe o es pequeño en el móvil: " + faults.join(", "));
}

bench("HISTORIA", async ({ open, part, recorded }) => {
  await part("H1", async (check) => {
    const p = await openMap(open);
    try {
      const marker = playerMarker(p, "Ana");
      const box = await marker.boundingBox();
      await p.page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
      await tick(p, 120);
      const menu = p.page.locator("#player-menu");
      if (!check(await menu.isVisible().catch(() => false), "al pulsar el jugador Ana en el mapa no aparece #player-menu")) return;
      const said = norm(await menu.innerText());
      check(said.includes("Ana"), `#player-menu debería mostrar el nombre «Ana»; muestra «${said}»`);
      const card = menu.locator('[data-player-action="card"]');
      const hist = menu.locator('[data-player-action="history"]');
      check(await card.isVisible().catch(() => false) && /ver ficha/i.test(norm(await card.innerText().catch(() => ""))),
        "#player-menu debería ofrecer [data-player-action=\"card\"] «Ver ficha»");
      check(await hist.isVisible().catch(() => false) && /ver historia/i.test(norm(await hist.innerText().catch(() => ""))),
        "#player-menu debería ofrecer [data-player-action=\"history\"] «Ver historia»");
      const mb = await menu.boundingBox();
      const gap = mb ? Math.hypot(Math.max(mb.x - (box.x + box.width / 2), 0, box.x + box.width / 2 - (mb.x + mb.width)),
        Math.max(mb.y - (box.y + box.height / 2), 0, box.y + box.height / 2 - (mb.y + mb.height))) : Infinity;
      check(gap <= 120, `#player-menu debería salir junto al marcador; está a ${Math.round(gap)} px`);
      check(await menu.locator("button").count() === 2, "#player-menu solo debería ofrecer la ficha y la historia");
      check(!p.count(ROUTE), "la historia no debería pedirse hasta que se elige");

      // Escape cierra y devuelve el foco al marcador.
      await p.page.keyboard.press("Escape");
      await tick(p, 80);
      check(!(await menu.isVisible().catch(() => false)), "Escape debería cerrar #player-menu");
      check(await p.page.evaluate(() => {
        const el = document.activeElement;
        return !!el && el.classList.contains("marker") && (el.getAttribute("aria-label") || "").startsWith("Ana ");
      }), "al cerrar #player-menu con Escape el foco debería volver al marcador de Ana");

      // Pulsar fuera lo cierra.
      await clickMarker(p, marker);
      if (check(await menu.isVisible().catch(() => false), "al volver a pulsar el marcador debería abrirse #player-menu")) {
        const stage = await p.page.locator("#map-stage").boundingBox();
        await p.page.mouse.click(stage.x + 12, stage.y + stage.height - 12);
        await tick(p, 100);
        check(!(await menu.isVisible().catch(() => false)), "al pulsar en otro punto del mapa, #player-menu debería cerrarse");
      }
      await clickMarker(p, marker);
      if (check(await menu.isVisible(), "al volver a pulsar el marcador debería abrirse #player-menu")) {
        await p.page.locator("#tab-map h1").click();
        await tick(p, 100);
        check(!(await menu.isVisible()), "al pulsar fuera del mapa, #player-menu debería cerrarse");
      }

      // Teclado: Intro sobre el marcador abre el menú y Escape lo cierra devolviendo el foco.
      await p.page.evaluate(() => {
        const el = [...document.querySelectorAll(".marker.player")].find((m) => (m.getAttribute("aria-label") || "").startsWith("Ana "));
        el?.focus();
      });
      await p.page.keyboard.press("Enter");
      await tick(p, 120);
      check(await menu.isVisible().catch(() => false), "Intro sobre el marcador (enfocado) debería abrir #player-menu");
      await p.page.keyboard.press("Escape");
      await tick(p, 80);
      check(await p.page.evaluate(() => {
        const el = document.activeElement;
        return !!el && el.classList.contains("marker") && (el.getAttribute("aria-label") || "").startsWith("Ana ");
      }), "tras abrir el menú con Intro y cerrarlo con Escape, el foco debería volver al marcador");

      // Al elegir «Ver ficha» se cierra el menú y sale la ficha.
      await p.page.keyboard.press("Enter");
      await tick(p, 120);
      await menu.locator('[data-player-action="card"]').click();
      await tick(p, 150);
      check(!(await menu.isVisible().catch(() => false)), "al elegir «Ver ficha» debería cerrarse #player-menu");
      check(await p.page.evaluate(() => !!document.querySelector("#detail")?.open), "al elegir «Ver ficha» debería abrirse la ficha (#detail)");
      await p.page.locator("#detail-close").click();
      await tick(p, 100);

      // Al elegir «Ver historia» se cierra el menú y entra el modo historia.
      await clickMarker(p, marker);
      await menu.locator('[data-player-action="history"]').click();
      await tick(p, 150);
      check(!(await menu.isVisible().catch(() => false)), "al elegir «Ver historia» debería cerrarse #player-menu");
      check(await p.page.locator("#map-history").isVisible().catch(() => false), "al elegir «Ver historia» debería abrirse #map-history");

      // Sin Steam64 no hay menú: sale la etiqueta, como hoy.
      await p.page.keyboard.press("Escape");
      await tick(p, 120);
      await clickMarker(p, playerMarker(p, "Beto"));
      check(!(await menu.isVisible().catch(() => false)), "un jugador sin Steam64 no debería abrir #player-menu");
      const tip = p.page.locator("#map-tip");
      check(await tip.isVisible().catch(() => false) && norm(await tip.innerText().catch(() => "")).includes("Beto"),
        "un jugador sin Steam64 debería enseñar su etiqueta (#map-tip) con «Beto»");

      // Las banderas siguen abriendo su grupo directamente.
      await clickMarker(p, p.page.locator(".marker.flag"));
      check(!(await menu.isVisible().catch(() => false)), "al pulsar una bandera no debería salir #player-menu");
      const detailOpen = await p.page.evaluate(() => !!document.querySelector("#detail")?.open);
      const detailText = norm(await p.page.locator("#detail").innerText().catch(() => ""));
      check(detailOpen && /ficha de grupo/i.test(detailText), "al pulsar una bandera debería abrirse su ficha de grupo");
    } finally { await p.close(); }
  });

  await part("H2", async (check) => {
    const p = await open({ clock: true, answers: story() });
    try {
      await p.tab("players");
      await p.page.waitForSelector(`#players-body .row-link[data-card="${ANA}"]`, { state: "attached" });
      await p.page.locator(`#players-body .row-link[data-card="${ANA}"]`).click();
      await tick(p, 150);
      if (!check(await p.page.evaluate(() => !!document.querySelector("#detail")?.open), "al abrir la ficha de Ana no se abrió #detail")) return;
      const button = p.page.locator('#detail [data-player-action="history"]');
      if (!check(await button.isVisible().catch(() => false), "la ficha de Ana (con map.view) debería tener el botón [data-player-action=\"history\"]")) return;
      check(/ver historia/i.test(norm(await button.innerText())), `el botón de la ficha debería decir «Ver historia»; dice «${norm(await button.innerText())}»`);
      await button.click();
      await tick(p, 200);
      check(!(await p.page.evaluate(() => !!document.querySelector("#detail")?.open)), "al pulsar «Ver historia» en la ficha debería cerrarse la ficha");
      check(await p.page.locator("#map-history").isVisible().catch(() => false), "al pulsar «Ver historia» en la ficha debería abrirse el modo historia en el mapa");
      check(await p.page.evaluate(() => !document.querySelector("#tab-map")?.hidden), "al pulsar «Ver historia» en la ficha debería verse la pestaña del mapa");
      await loaded(p);
      check(norm(await p.page.locator("#history-name").innerText().catch(() => "")).includes("Ana"), "el modo historia debería llevar el nombre del jugador («Ana»)");
    } finally { await p.close(); }

    // Sin map.view la ficha no enseña el botón. Con players.view el servidor manda la foto entera (sin `me`).
    const perms = ["players.view"];
    const q = await open({ clock: true, perms, answers: story() });
    try {
      await q.tab("players");
      await q.page.waitForSelector(`#players-body .row-link[data-card="${ANA}"]`, { state: "attached" });
      await q.page.locator(`#players-body .row-link[data-card="${ANA}"]`).click();
      await tick(q, 150);
      check(await q.page.evaluate(() => !!document.querySelector("#detail")?.open), "con players.view debería abrirse la ficha de Ana");
      const visible = await q.page.locator('#detail [data-player-action="history"]').evaluateAll((els) => els.filter((e) => e.getClientRects().length).length).catch(() => 0);
      check(visible === 0, "sin map.view la ficha del jugador no debería enseñar el botón «Ver historia»");
      check(!q.count(ROUTE) && !q.count(MAP_KEY), "sin map.view no debería pedirse ni el mapa ni la historia");
    } finally { await q.close(); }
  });

  await part("H2 · solo con permiso de mapa", async (check) => {
    const perms = ["map.view"];
    const p = await openStory(open, { perms, answers: story({ [STATE_KEY]: ({ recorded: r }) => ({ me: { perms }, health: r.health }) }) }), { page } = p;
    check(!await page.locator("#nav-players").count(), "sin players.view no debería haber sección de jugadores");
    await page.locator(PLAYER).first().click();
    const menu = page.locator("#player-menu");
    check((await menu.innerText()).includes("Ana"), `el menú debería decir «Ana»; dice «${norm(await menu.innerText())}»`);
    const offers = await menu.locator("button").evaluateAll((els) => els.filter((e) => e.getClientRects().length).map((e) => e.dataset.playerAction + ": " + e.textContent.trim()));
    check(offers.join() === "history: Ver historia", `sin players.view el menú solo debería ofrecer «Ver historia»; ofrece ${offers.join(", ") || "nada"}`);
    await page.locator("#player-menu " + HISTORY).click();
    await loaded(p);
    // El día más viejo, que tiene eventos con nombres de jugadores y de grupos.
    await page.locator("#history-spans summary").click();
    const spans = page.locator("#history-spans button[data-span]");
    if (check(await spans.count() >= 1, "debería haber días en #history-spans")) {
      await spans.last().click();
      await tick(p, 120);
      await loaded(p);
      const steps = await page.locator("#history-steps > li[data-step]").count();
      let shownEvents = 0;
      for (let i = 0; i < steps; i++) {
        await stepButton(p, i).click();
        await tick(p, 80);
        shownEvents += await page.locator("#history-events .history-event").count();
        check(!await page.locator("#history-events [data-card], #history-events [data-group-card], #history-events [data-match-incident], #history-events button.row-link").count(), `sin players.view, los eventos del paso ${i} no deberían enlazar a fichas`);
      }
      check(shownEvents >= 5, `el día más viejo debería enseñar sus eventos (5); se vieron ${shownEvents}`);
    }
    const asked = p.calls.filter((c) => /\/players\/[^/]+\/(identity|inventory|cftools)$/.test(c.path) || /\/incidents$/.test(c.path)).map((c) => c.path);
    check(!asked.length, "sin players.view no debería pedir " + asked.join(", "));
    await p.close();
  });

  await part("H2 · panel local", async (check) => {
    const p = await open({ answers: {
      "GET /api/servers": { status: 404, body: {} },
      "GET /api/state": recorded[STATE_KEY].body,
      "GET /api/map": recorded[MAP_KEY].body,
      "GET /api/server-events": { events: [] },
      ["GET /api/players/" + ANA + "/card"]: { steam64: ANA, name: "Ana", actions: [], online: true },
    } });
    await p.page.waitForSelector("#players-body .row-link");
    await p.tab("map");
    await p.page.locator(PLAYER).first().click();
    await p.page.waitForSelector("#detail[open]");
    check(await p.page.locator("#player-menu").isHidden() && !await p.page.locator(HISTORY).count(), "sin central no hay historia que ofrecer: al pulsar al jugador se abre su ficha");
    check(!p.calls.some((c) => c.path.endsWith("/history")) && p.count("GET /api/players/" + ANA + "/card") > 0, "en el panel local la ficha se pide a /api/players/…/card, y la historia no se pide");
    await p.close();
  });

  await part("H8", async (check) => {
    const p = await openMap(open);
    try {
      const before = await markersOf(p);
      const layersBefore = await p.page.locator("#map-layers input[type=checkbox]").evaluateAll((els) => els.map((e) => e.checked));
      check(before.filter((m) => m.visible).length >= 3, `antes de entrar deberían verse los marcadores del mapa; se ven ${before.filter((m) => m.visible).length}`);
      if (!check(await enterViaMenu(p), "no se abrió #map-history")) return;
      await loaded(p);
      await showClock(p);
      // Un paso abierto con sus marcas, y la barra en su sitio.
      const span = await rangeNow(p);
      await seek(p, Math.round(span.min + (span.max - span.min) * .35));
      const openStepNow = await p.page.evaluate(() => {
        const button = document.querySelector('#history-steps li[data-step] > button.history-step[aria-expanded="true"]') || document.querySelector('#history-steps li[data-step] > button.history-step[aria-current="true"]');
        return button ? button.closest("li[data-step]").dataset.step : null;
      });
      if (!check(openStepNow !== null, "al soltar la barra del tiempo debería quedar un paso elegido")) return;
      const timeBefore = (await rangeNow(p)).value, marksBefore = await marksOf(p, ".history-mark"), stopsBefore = await marksOf(p, "#history-stops .history-stop");
      const shownMarkers = await p.page.evaluate(() => [...document.querySelectorAll(".marker")].filter((m) => !m.hidden && m.getClientRects().length && getComputedStyle(m).display !== "none").length);
      check(shownMarkers === 0, `en modo historia no deberían verse los demás jugadores ni las banderas; se ven ${shownMarkers} marcadores`);
      check(await p.page.locator("#map-side-tabs").isHidden(), "en modo historia no debería verse el lateral de eventos y jugadores");
      // 16 s con el reloj congelado: pasa un refresco del panel (cada 15 s).
      await p.advance(16000);
      await tick(p, 60);
      await p.page.waitForTimeout(60);
      const openAfter = await p.page.evaluate(() => {
        const button = document.querySelector('#history-steps li[data-step] > button.history-step[aria-expanded="true"]') || document.querySelector('#history-steps li[data-step] > button.history-step[aria-current="true"]');
        return button ? button.closest("li[data-step]").dataset.step : null;
      });
      check(openAfter === openStepNow, `un refresco del panel no debería cambiar el paso elegido; antes «${openStepNow}», después «${openAfter}»`);
      const timeAfter = (await rangeNow(p)).value;
      check(timeAfter === timeBefore, `un refresco del panel no debería cambiar el cursor de tiempo; antes ${timeBefore}, después ${timeAfter}`);
      const marksAfter = await marksOf(p, ".history-mark"), stopsAfter = await marksOf(p, "#history-stops .history-stop");
      const moved = Object.keys({ ...marksBefore, ...stopsBefore }).filter((k) => {
        const a = marksBefore[k] || stopsBefore[k], b = marksAfter[k] || stopsAfter[k];
        return !b || Math.hypot(a.x - b.x, a.y - b.y) > 0.75;
      });
      check(moved.length === 0, `un refresco del panel no debería mover las marcas ni las paradas; se movieron: ${moved.join(", ") || "ninguno"}`);
      // Salir: vuelve todo (lateral, capas y cámara).
      await p.page.locator("#history-exit").click();
      await tick(p, 150);
      check(!(await p.page.locator("#map-history").isVisible().catch(() => false)), "al salir debería ocultarse #map-history");
      check(await p.page.locator("#map-side-tabs").isVisible().catch(() => false), "al salir debería volver el lateral de eventos y jugadores");
      const after = await markersOf(p);
      const lost = before.filter((b) => {
        const a = after.find((x) => x.key === b.key);
        return b.visible && (!a || !a.visible || Math.hypot(a.x - b.x, a.y - b.y) > 1);
      });
      check(lost.length === 0, `al salir, los marcadores deberían volver al mismo sitio que antes de entrar; diferencias: ${lost.map((l) => l.key).join(", ") || "ninguna"}`);
      const layersAfter = await p.page.locator("#map-layers input[type=checkbox]").evaluateAll((els) => els.map((e) => e.checked));
      check(JSON.stringify(layersAfter) === JSON.stringify(layersBefore), "al salir, las capas deberían quedar como estaban");
    } finally { await p.close(); }
  });

  await part("H8 · capas, foco y cambio de servidor", async (check) => {
    const late = deferred();
    const p = await openStory(open, { answers: story({
      [MAP_KEY]: ({ recorded, n }) => { recorded.players[0].x += n * 3; return recorded; },
      [ROUTE]: ({ n }) => n === 1 ? latest : late.promise,
    }) }), { page } = p;
    await page.locator("#map-side-tab-players").click();
    await page.uncheck('[data-layer="flags"]');
    await page.locator("#zoom-in").click();
    await tick(p, 100);
    const before = await center(page.locator(PLAYER).first());
    await start(p);
    await showClock(p);
    const span = await rangeNow(p);
    await seek(p, Math.round(span.min + (span.max - span.min) * .35));
    await page.locator("#zoom-in").click();
    await tick(p, 100);
    const mark = await center(page.locator(".history-mark").first()), maps = p.count(MAP_KEY), asked = p.count(ROUTE), timeBefore = (await rangeNow(p)).value;
    await page.locator("#refresh").click();
    check(await p.until(() => p.count(MAP_KEY) > maps && p.count(ROUTE) > asked), "«Actualizar» debería volver a pedir el mapa y la historia");
    await tick(p, 150);
    check((await rangeNow(p)).value === timeBefore && apart(mark, await center(page.locator(".history-mark").first())) < 1, "«Actualizar» no debería mover ni la cámara ni el reloj");
    await page.keyboard.press("Escape");
    await tick(p, 120);
    check(await page.locator("#map-side-players").isVisible() && !await page.isChecked('[data-layer="flags"]') && apart(before, await center(page.locator(PLAYER).first())) < 2, "al salir con Escape deberían volver la lista de jugadores, las capas y la cámara de antes");
    check(await focused(p, PLAYER), "al salir con Escape, el foco debería volver al jugador");
    await start(p, false);
    await p.until(() => p.count(ROUTE) > asked + 1);
    await page.locator("#server-select").selectOption("nexo-2");
    late.resolve(latest);
    await tick(p, 150);
    check(await page.locator("#map-history").isHidden() && !await page.locator(".history-mark").count(), "al cambiar de servidor no debería quedar nada de la historia, ni aunque llegue tarde");
    await p.close();
  });

  await part("H8 · el alfiler vuelve", async (check) => {
    const p = await openStory(open), { page } = p;
    await page.locator("#event-list .event-locate").first().click();
    if (!await shown(p, () => page.locator("#event-pin .pin-dot").isVisible().catch(() => false), 5000)) return check(false, "al localizar el evento no apareció su alfiler (#event-pin .pin-dot)");
    const before = await text(p, "#event-context");
    await page.locator("#fit-map").click();
    await tick(p, 100);
    await start(p);
    check(await page.locator("#event-pin .pin-dot").isHidden() && await page.locator("#event-context").isHidden(), "en modo historia no debería verse el alfiler de un evento");
    await page.locator("#history-exit").click();
    await tick(p, 120);
    check(await page.locator("#event-pin .pin-dot").isVisible() && await text(p, "#event-context") === before, "al salir debería volver el alfiler con su texto");
    await p.close();
  });

  await part("H8 · el mismo evento al refrescar", async (check) => {
    const changed = copy(latest), chosen = latest.events[1];
    changed.events.splice(1, 0, { ...chosen, text: "otro evento simultáneo" }, { ...chosen, kind: "hit" });
    const p = await openStory(open, { answers: story({ [ROUTE]: ({ n }) => n === 1 ? latest : changed }) });
    await start(p);
    if (!check(await listed(p, 1), "no se ha podido abrir el evento 1")) { await p.close(); return; }
    const before = (await rangeNow(p)).value;
    await p.page.locator("#refresh").click();
    const kept = await shown(p, () => p.page.locator('#history-events [data-event="3"][aria-current="true"]').count().then((n) => n > 0).catch(() => false), 8000);
    if (check(kept, "tras refrescar, el evento elegido debería seguir marcado ([data-event=\"3\"][aria-current=true])")) {
      check((await text(p, "#history-selection")).includes(chosen.text) && (await rangeNow(p)).value === before, "si al refrescar llegan otros eventos de la misma hora, debería seguir elegido el que estaba y a su hora");
    }
    await p.close();
  });

  await part("H9 · central antiguo", async (check) => {
    const p = await openStory(open, { answers: story({ [ROUTE]: { status: 404, body: {} } }) });
    await start(p);
    const told = await shown(p, async () => {
      const status = p.page.locator("#history-status");
      return await status.isVisible().catch(() => false) && /no se pudo cargar/i.test(await status.innerText().catch(() => "")) && await p.page.locator("#history-retry").count() > 0;
    });
    check(told, "si el central no sabe de historia (404) debería salir un aviso con «Reintentar»");
    check(await p.page.locator("#map-history .error").count() === 0, "un central que no sabe de historia no es un error: el aviso no va en rojo");
    await p.close();
  });

  await part("H9 · sin mapa", async (check) => {
    const p = await open({ ...screen(390), clock: true, answers: story({ [MAP_KEY]: { status: 503, body: {} } }) }), { page } = p;
    await page.waitForSelector(`#players-body [data-card="${ANA}"]`, { state: "attached" });
    await page.locator(`#players-body [data-card="${ANA}"]`).first().evaluate((n) => n.click());
    await page.locator("#detail " + HISTORY).first().evaluate((n) => n.click());
    await loaded(p);
    await openStep(p, 0);
    const mark = page.locator(".history-mark").first(), a = await center(mark);
    await p.drag(a, [a[0] + 45, a[1] + 20]);
    await p.advance(200, 50);
    check(apart(await center(mark), [a[0] + 45, a[1] + 20]) < 3, "sin /map, el recorrido debería poder arrastrarse igual");
    await p.advance(16000);
    check(p.count(ROUTE) === 1, "el refresco automático no debería volver a pedir la historia");
    await p.close();
  });

  await part("Nombres con HTML a 360 px", async (check) => {
    const evil = '<img src=x onerror="alert(1)"> & ' + "Ñ".repeat(220), data = copy(whole);
    data.name = evil;
    for (const e of data.events) {
      e.text += evil;
      if (e.other) e.other.name = evil;
      if (e.group) e.group.name = evil;
    }
    const p = await openStory(open, { width: 360, answers: story({ [ROUTE]: data }, ANA, evil) }), { page } = p;
    await page.locator(PLAYER).first().tap();
    await fits(p, check);
    check((await text(p, "#player-menu")).includes(evil), "el nombre debería leerse tal cual en el menú");
    await page.locator("#player-menu " + HISTORY).tap();
    await loaded(p);
    await fits(p, check);
    if (check(await openStepWithEvents(p) >= 0, "algún paso debería tener eventos")) {
      await page.locator(".history-event").first().tap();
      await tick(p, 100);
      await fits(p, check);
      check(!await page.locator("#player-menu img, #map-history img, .history-mark img, #history-clock img").count() && (await text(p, "#history-events")).includes(evil), "los nombres deberían leerse tal cual en la historia, sin crear ninguna imagen");
    }
    await p.close();
  });

  await part("H1 · un jugador fuera de la vista", async (check) => {
    const p = await openStory(open), { page } = p;
    await page.locator("#zoom-in").click({ clickCount: 6 });
    await tick(p, 120);
    await page.locator(PLAYER).first().evaluate((n) => n.click());
    await tick(p, 100);
    check(await page.locator("#player-menu").isHidden(), "no debería abrirse el menú de un jugador que ha quedado fuera de la vista");
    await p.close();
  });

  // Un recorrido completo, con las capturas de cada pantalla. En el móvil se usa con el dedo.
  for (const width of process.env.UI_SHOTS ? [1440, 390] : [390]) await part("Recorrido a " + width, async (check) => {
    const mobile = width === 390;
    let mode = "normal";
    const p = await openStory(open, { width, answers: story({
      [MAP_KEY]: ({ recorded }) => {
        Object.assign(recorded.players[0], { steam64: ANA, name: "Ana", x: 5200, z: 6400 });
        Object.assign(recorded.players[1], { steam64: BERTO, name: "Berto", x: 10600, z: 5400, online: true, event: "connected", age_seconds: 5 });
        recorded.players.push({ ...recorded.players[0], uid: "sin-sesiones", steam64: IDLE, name: "Sol", x: 4000, z: 11000, online: true });
        return recorded;
      },
      [ROUTE]: ({ url }) => {
        if (mode === "error") return { status: 500, body: {} };
        if (mode === "sin-sesiones") return { ...copy(DAY[0]()), since: DAYS[0].since, until: DAYS[0].until, days: [], runs: [], sessions: [], steps: [], track: [], cuts: [], guesses: [], events: [] };
        if (mode === "sin-recorrido") {
          const d = copy(DAY[0]());
          d.track = []; d.cuts = []; d.guesses = [];
          d.events = d.events.map((e) => ({ ...e, pos: null }));
          d.steps = d.steps.map((s) => ({ ...s, pos: null }));
          return d;
        }
        return recording(ANA, url.search) || latest;
      },
    }) }), { page } = p;
    const shot = async (label) => { await p.frame(); await p.shot("historia-" + width + "-" + label); };
    const press = (node) => mobile ? node.tap() : node.click();
    const theme = (value) => page.locator('.theme-switch input[value="' + value + '"]').evaluate((n) => n.click());
    if (mobile) {
      const mapBox = await page.locator("#map-stage").boundingBox();
      check(mapBox.height >= screen(width).height * .6 - 1, "el mapa del móvil debería ocupar al menos el 60 % del alto de la pantalla");
    }
    await press(page.locator(PLAYER).first());
    await shot("menu");
    await press(page.locator("#player-menu " + HISTORY));
    await loaded(p);
    await shot("ultima");
    if (mobile) {
      await fits(p, check);
      await press(page.locator("#history-minute"));
      await tick(p, 120);
      const slider = await page.locator("#history-time").boundingBox();
      const geo = await page.evaluate(() => {
        const box = (s) => { const n = document.querySelector(s); if (!n) return null; const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, height: r.height, width: r.width, shown: n.checkVisibility() }; };
        return { stage: box("#map-stage"), clock: box("#history-clock"), time: box("#history-time"), nav: box("#mobile-nav"), vw: innerWidth, vh: innerHeight };
      });
      check(!!geo.stage && !!geo.clock && !!geo.time && geo.stage.shown && geo.clock.shown && geo.time.shown &&
        geo.stage.top >= -1 && geo.stage.bottom <= geo.vh && geo.stage.height >= 159.5 && geo.stage.left >= -1 && geo.stage.right <= geo.vw + 1 &&
        geo.clock.top >= geo.stage.top && geo.clock.bottom <= (geo.nav ? geo.nav.top : geo.vh) + 1 && geo.clock.left >= -1 && geo.clock.right <= geo.vw + 1 &&
        geo.time.top >= geo.clock.top && geo.time.bottom <= geo.clock.bottom + 1,
        "el mapa y la barra del tiempo deberían verse a la vez, enteros y por encima de la barra de secciones: " + JSON.stringify(geo));
      const range = await rangeNow(p);
      await p.drag([slider.x + 14, slider.y + 21], [slider.x + slider.width * .68, slider.y + 21]);
      await tick(p, 150);
      check((await rangeNow(p)).value > range.min + (range.max - range.min) * .3, "la barra del tiempo debería arrastrarse con el dedo");
      if (!await page.locator(".history-mark").count()) await openStep(p, 0);
      const mark = page.locator(".history-mark").last(), a = await center(mark);
      await p.drag(a, [a[0] + 45, a[1] - 25]);
      await tick(p, 150);
      check(apart(await center(mark), [a[0] + 45, a[1] - 25]) < 3 && !await mark.getAttribute("aria-current"), "arrastrar desde una marca debería mover el mapa, no elegirla");
      await page.waitForTimeout(200);
      await mark.tap();
      await tick(p, 120);
      check(await page.locator("#history-selection").isVisible() && /Copiar/.test(await text(p, "#history-selection")), "un toque en la marca debería elegir su evento");
    }
    // Otro día desde la lista entera.
    await page.locator("#history-spans summary").click();
    await tick(p, 100);
    await page.locator("#history-spans button[data-span]").last().click();
    await tick(p, 120);
    await loaded(p);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot("otro-dia");
    await theme("light");
    await shot("otro-dia-claro");
    await theme("dark");
    if (check(await openStepWithEvents(p) >= 0, "algún paso debería tener eventos")) {
      await press(page.locator(".history-event").first());
      await tick(p, 100);
      await shot("evento");
      if (mobile) {
        await page.locator("#history-events").evaluate((n) => n.scrollIntoView({ block: "end" }));
        await shot("lista");
      }
    }
    for (const [name, who, says] of [["sin-recorrido", "Ana", /No hay posiciones/], ["sin-sesiones", "Sol", /30 días/], ["error", "Ana", /Reintentar/]]) {
      mode = name;
      await page.locator("#history-exit").click();
      await tick(p, 120);
      await press(playerMarker(p, who));
      await press(page.locator("#player-menu " + HISTORY));
      const said = await shown(p, async () => {
        const status = page.locator("#history-status");
        return await status.isVisible().catch(() => false) && says.test(norm(await status.innerText().catch(() => "")));
      });
      check(said, "en el caso «" + name + "» #history-status debería decir " + says);
      if (mobile) await page.locator("#history-status").evaluate((n) => n.scrollIntoView({ block: "nearest" }));
      await shot(name);
    }
    await p.close();
  });

  // Más pantallas para mirarlas a ojo: abierta, a mitad, en otro día, en un paso y en un hueco, en oscuro y en claro.
  if (process.env.UI_SHOTS) await part("Capturas", async () => {
    for (const width of [1440, 390, 640]) {
      const p = await openStory(open, { width, answers: story() }), { page } = p;
      await start(p);
      const shots = async (label) => {
        for (const mode of ["dark", "light"]) {
          await page.locator(`.theme-switch input[value="${mode}"]`).evaluate((n) => n.click());
          await p.frame();
          await p.shot(`historia-${width}-${mode}-${label}`);
        }
      };
      await shots("abierta");
      if (width !== 640) {
        await showClock(p);
        const range = await rangeNow(p);
        await seek(p, Math.round(range.min + (range.max - range.min) * .5));
        await shots("mitad");
        await page.locator("#history-spans summary").click();
        await page.locator("#history-spans button[data-span]").last().click();
        await tick(p, 120);
        await loaded(p);
        await tick(p, 200);
        await shots("otro-dia");
        if (await openStepWithEvents(p) >= 0) {
          await page.locator(".history-event").last().click();
          await tick(p, 120);
          await shots("evento");
        }
      }
      await p.close();
    }
  });
});
