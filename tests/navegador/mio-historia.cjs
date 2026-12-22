"use strict";
const { bench, copy, deferred, ANA, BERTO } = require("./banco.cjs");
const example = require("./historia-completa.json");
const base = "GET /api/servers/nexo-1/", map = base + "map", state = base + "state";
const path = (steam) => base + "players/" + steam + "/history";
const route = path(ANA), latest = example[route], oldest = latest.sessions.at(-1), all = example[route + "?since=" + oldest.start];
const empty = "76561190000000099";
const marker = "#markers .player", history = '[data-player-action="history"]';
const sessions = "#history-sessions button:not([data-session=all])";
const tick = (page) => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
const center = async (node) => {
  const b = await node.boundingBox();
  return [b.x + b.width / 2, b.y + b.height / 2];
};
const delta = ([x, y], [a, b]) => Math.hypot(x - a, y - b);
const focused = (page, selector) => page.evaluate(s => document.activeElement.matches(s), selector);
const text = (page, selector) => page.locator(selector).innerText();
const time = (page) => page.locator("#history-time").evaluate(r => r.valueAsNumber);
const seek = async (page, t) => {
  await page.locator("#history-time").evaluate((r, t) => {
    r.value = t;
    r.dispatchEvent(new Event("input", { bubbles: true }));
  }, t);
  await tick(page);
};
const bounds = (width) => ({ width, height: width <= 430 ? 844 : 1000, touch: width <= 430 });
const opts = (overrides = {}, steam = ANA, name = "Ana") => ({
  [map]: ({ recorded }) => {
    Object.assign(recorded.players[0], { steam64: steam, name, x: 5200, z: 6400 });
    return recorded;
  },
  [route]: ({ url }) => example[route + url.search] || latest,
  [path(BERTO)]: example[path(BERTO)],
  [path(empty)]: example[path(empty)],
  [base + "group-history"]: { items: [], next_before: null },
  ...overrides,
});
async function openMap(open, width = 1440, answers = opts(), perms) {
  const p = await open({ ...bounds(width), answers, perms });
  await p.page.waitForSelector("#nav-map", { state: "attached" });
  await p.tab("map");
  await p.page.waitForSelector(marker);
  await tick(p.page);
  return p;
}
async function start(p, touch = false) {
  const node = p.page.locator(marker).first();
  if (touch) await node.tap(); else await node.click();
  const action = p.page.locator("#player-menu " + history);
  if (touch) await action.tap(); else await action.click();
  await p.page.waitForSelector("#map-history");
}
async function ready(page, since = latest.since) {
  await page.waitForFunction(t => document.querySelector("#history-time").min === String(t) && !document.querySelector("#history-clock").hidden, since);
  await tick(page);
}
async function fits(page, check) {
  const faults = await page.evaluate(() => {
    const bad = [], root = document.documentElement;
    if (root.scrollWidth > innerWidth) bad.push("ancho " + root.scrollWidth);
    for (const n of document.querySelectorAll("#map-history *, #player-menu *, #history-clock *, .history-mark, #history-key")) {
      if (!n.checkVisibility()) continue;
      const r = n.getBoundingClientRect();
      if (n.matches("button, label, select, input[type=range]") && Math.min(r.width, r.height) < 39.9) bad.push(n.outerHTML.slice(0, 60));
      if (parseFloat(getComputedStyle(n).fontSize) < 12 && n.textContent.trim()) bad.push("texto " + n.tagName);
    }
    return bad;
  });
  check(!faults.length, "móvil: " + faults.join(", "));
}
bench("HISTORIA", async ({ open, part, recorded }) => {
  await part("H1 · menú, foco, ficha, etiqueta y bandera", async check => {
    const p = await openMap(open), { page } = p, first = page.locator(marker).first();
    await first.focus();
    await page.keyboard.press("Enter");
    check((await text(page, "#player-menu")).includes("Ana") && await page.locator("#player-menu button").count() === 2, "menú de Ana");
    check(!p.count(route), "se anticipó la petición");
    await page.keyboard.press("Escape");
    check(await focused(page, marker) && await page.locator("#player-menu").isHidden(), "Escape no devolvió el foco");
    await first.click();
    await page.locator("#tab-map h1").click();
    check(await page.locator("#player-menu").isHidden(), "clic fuera");
    await first.click();
    await page.getByRole("button", { name: "Ver ficha", exact: true }).click();
    await page.waitForSelector("#detail-overview .profile-name");
    check(await page.locator("#player-menu").isHidden(), "menú tras elegir ficha");
    await page.keyboard.press("Escape");
    await page.locator(marker).last().click();
    check(await page.locator("#map-tip").isVisible() && await page.locator("#player-menu").isHidden(), "sin Steam64");
    await page.locator("#markers .flag").first().click();
    check(await text(page, "#detail-kind") === "Ficha de grupo", "bandera");
    await p.close();
  });
  await part("H2 · ficha y permisos", async check => {
    for (const permit of [false, true]) {
      const perms = recorded["GET /api/me"].body.perms.filter(x => permit || x !== "map.view");
      const p = await open({ answers: opts(), perms }), { page } = p;
      await page.locator("#players-body .row-link").first().click();
      await page.waitForSelector("#detail-overview .profile-name");
      check(await page.locator("#detail " + history).count() === Number(permit), "atajo según map.view");
      if (permit) {
        await page.locator("#detail " + history).press("Enter");
        await ready(page);
        check(await page.locator("#tab-map").isVisible() && await page.locator("#detail").isHidden(), "ficha → mapa");
      } else check(!p.count(route) && !p.count(map), "petición sin permiso de mapa");
      await p.close();
    }
    // El banco espera #nav-players al abrir. Cambiamos de cuenta y recargamos con los permisos reducidos.
    let restricted = false;
    const p = await open({ answers: opts({
      "GET /api/me": ({ recorded }) => restricted ? { ...recorded, owner: false, perms: ["map.view"] } : recorded,
      [state]: ({ recorded }) => restricted ? { me: {}, health: recorded.health } : recorded,
    }) });
    restricted = true;
    await p.page.reload();
    await p.page.waitForSelector("#nav-map");
    await p.tab("map");
    check(!await p.page.locator("#nav-players").count(), "no se activó la cuenta sin players.view");
    await p.page.locator(marker).first().click();
    check(await p.page.locator("#player-menu button").count() === 1 && await p.page.locator("#player-menu " + history).isVisible(), "menú sin players.view");
    await p.page.locator("#player-menu " + history).click();
    await ready(p.page);
    await p.page.locator("[data-session=all]").click();
    await ready(p.page, oldest.start);
    check(!await p.page.locator("#history-events button.row-link").count(), "enlaces sin permiso");
    check(!p.calls.some(c => /\/(identity|inventory|cftools|incidents)$/.test(c.path)), "petición sin permiso");
    await p.close();
  });
  await part("H1–H2 · panel local", async check => {
    const p = await open({ answers: {
      "GET /api/servers": { status: 404, body: {} },
      "GET /api/state": recorded[state].body,
      "GET /api/map": recorded[map].body,
      "GET /api/server-events": { events: [] },
      ["GET /api/players/" + ANA + "/card"]: { steam64: ANA, name: "Ana", actions: [], online: true },
    } });
    await p.page.waitForSelector("#players-body .row-link");
    await p.tab("map");
    await p.page.locator(marker).first().click();
    await p.page.waitForSelector("#detail[open]");
    check(await p.page.locator("#player-menu").isHidden() && !await p.page.locator(history).count(), "el panel local ofreció historia");
    check(!p.calls.some(c => c.path.endsWith("/history")) && p.count("GET /api/players/" + ANA + "/card") > 0, "ruta local incorrecta");
    await p.close();
  });
  await part("H3–H4 · sesiones, ventanas y orden de respuesta", async check => {
    const slow = deferred(), p = await openMap(open, 1440, opts({ [route]: ({ url, n }) => n === 2 ? slow.promise : example[route + url.search] || latest }));
    const { page } = p, buttons = page.locator(sessions);
    await start(p);
    await ready(page);
    const calls = () => p.calls.filter(c => c.method + " " + c.path === route);
    check(calls()[0].search === "" && await buttons.count() === latest.sessions.length, "última sin parámetros y todas las sesiones");
    check(await buttons.first().getAttribute("aria-current") === "true" && /En curso/.test(await buttons.first().innerText()), "selección inicial");
    check(/≈/.test(await buttons.nth(1).innerText()) && /≈/.test(await buttons.nth(2).innerText()) && /2 h 30 min.*1 baja.*1 muerte/.test(await buttons.last().innerText()), "aproximación, duración y recuentos");
    check(await page.locator("#map-history time:not([datetime][title*='UTC'])").count() === 0, "hora UTC ausente");
    await buttons.nth(2).click();
    await p.until(() => calls().length === 2);
    await buttons.last().click();
    await ready(page, oldest.start);
    const query = s => "?since=" + s.start + "&until=" + s.end;
    check(calls()[1].search === query(latest.sessions[2]) && calls()[2].search === query(oldest), "ventana cerrada incorrecta");
    slow.resolve(example[route + query(latest.sessions[2])]);
    await p.until(() => calls()[1].done);
    await tick(page);
    check(await time(page) === oldest.start && (await text(page, "#history-events")).includes("AKM"), "ganó una respuesta antigua");
    await buttons.first().press("Enter");
    await ready(page);
    check(calls().at(-1).search === "?since=" + latest.since, "se añadió until a una sesión abierta");
    await page.locator("[data-session=all]").click();
    await ready(page, oldest.start);
    check(calls().at(-1).search === "?since=" + oldest.start && await page.locator("#history-sessions [aria-current]").count() === 1, "ventana de Todas");
    await p.close();
  });
  await part("H5–H7 · geometría, huecos, cámara y reloj", async check => {
    const t = latest.since;
    const track = [[t, 3000, 8000], [t + 30, 5000, 8000], [t + 631, 10000, 8000], [t + 1231, 12000, 8000]];
    const data = { ...latest, until: t + 1231, track, events: track.map(([t, x, z], i) => ({ ...latest.events[0], text: "Marca " + i, t, pos: [x, z] })) };
    const p = await openMap(open, 1440, opts({ [route]: data })), { page } = p;
    await start(p);
    await ready(page);
    const marks = page.locator(".history-mark"), cursor = page.locator("#history-cursor");
    const ink = () => page.evaluate(() => {
      const canvas = document.querySelector("#history-route"), r = canvas.getBoundingClientRect(), ctx = canvas.getContext("2d");
      const x = Array.from(document.querySelectorAll(".history-mark"), b => b.getBoundingClientRect().left + 20 - r.left);
      return x.slice(1).map((right, i) => ctx.getImageData(Math.round(x[i] + 30), 0, Math.round(right - x[i] - 60), canvas.height).data.some(v => v));
    });
    check(JSON.stringify(await ink()) === "[true,false,true]", "línea en hueco de 601 s o falta línea con 600 s");
    const pts = await Promise.all([0, 1, 2, 3].map(i => center(marks.nth(i))));
    const stage = await page.locator("#map-stage").boundingBox();
    check(pts.every(([x, y]) => x >= stage.x && x <= stage.x + stage.width && y >= stage.y && y <= stage.y + stage.height), "no encuadra los puntos");
    await seek(page, t + 15);
    check(delta(await center(cursor), [(pts[0][0] + pts[1][0]) / 2, pts[0][1]]) < 2, "interpolación incorrecta");
    const moment = page.locator("#history-moment time");
    check(Date.parse(await moment.getAttribute("datetime")) === (t + 15) * 1000 && /UTC/.test(await moment.getAttribute("title")) && /09:40:15/.test(await moment.innerText()), "hora local o UTC");
    await seek(page, t + 400);
    check(delta(await center(cursor), pts[1]) < 2, "se interpoló en un hueco");
    await page.locator("#history-time").press("ArrowRight");
    check(await time(page) > t + 400, "el teclado no mueve el cursor");
    check(await page.locator("#history-ticks").evaluate(c => c.getContext("2d").getImageData(0, 0, c.width, c.height).data.some(v => v)), "faltan marcas de tiempo");
    await page.locator("#map-stage").press("ArrowLeft");
    await tick(page);
    check(Math.abs((await center(marks.first()))[0] - pts[0][0] - 60) < 1 && JSON.stringify(await ink()) === "[true,false,true]", "arrastre del lienzo desincronizado");
    await page.locator("#zoom-in").click();
    await tick(page);
    check(Math.abs(delta(await center(marks.nth(1)), await center(marks.nth(2))) / delta(pts[1], pts[2]) - 1.5) < .02, "escala de marcas");
    await p.close();
  });
  await part("H6 · marcas, lista, enlaces y filtro", async check => {
    const extra = { ...latest.events[0], text: "Acción secundaria", important: false };
    const data = { ...all, events: [extra, ...all.events] };
    const p = await openMap(open, 1440, opts({ [route]: data })), { page } = p;
    await start(p);
    await ready(page, oldest.start);
    const marks = page.locator(".history-mark"), list = page.locator("#history-events");
    const important = all.events.filter(e => e.important);
    const represented = await marks.evaluateAll(nodes => nodes.reduce((n, m) => n + Number(m.dataset.cluster || 1), 0));
    check(represented === important.filter(e => e.pos).length && (await marks.nth(1).getAttribute("aria-label")).endsWith(important[1].text), "cantidad o etiqueta de marcas");
    check(await page.locator("#history-filter").inputValue() === "important" && !(await list.innerText()).includes(extra.text), "filtro inicial");
    await page.selectOption("#history-filter", "all");
    check((await list.innerText()).includes(extra.text), "filtro desactivado");
    await page.selectOption("#history-filter", "important");
    check(await list.locator(".history-event svg").evaluateAll(icons => new Set(icons.map(i => i.innerHTML)).size) >= 7, "faltan iconos distintos");
    await list.getByText(/AKM/).click();
    await tick(page);
    check(await time(page) === important[1].t && delta(await center(marks.nth(1)), await center(page.locator("#map-stage"))) < 2, "selección de evento");
    for (const [link, target, label] of [['[data-card="' + BERTO + '"]', "#detail-kind", "Ficha de jugador"], ["[data-group-card]", "#detail-kind", "Ficha de grupo"], ["[data-match-incident]", "#incident-reference", "Incidencia #1"]]) {
      const button = list.locator(link).first();
      await button.click();
      await page.waitForSelector(target);
      check(await text(page, target) === label, "enlace a " + label);
      await page.keyboard.press("Escape");
      await page.waitForSelector(target, { state: "hidden" });
      check(await page.locator("#map-history").isVisible() && await button.evaluate(n => n === document.activeElement), "foco tras " + label);
    }
    await p.close();
  });
  await part("H6 · lista larga y marca fuera de la página", async check => {
    const events = latest.track.slice(0, 155).map(([t, x, z], i) => ({
      ...latest.events[0], t, pos: i === 0 || i === 154 ? [x, z] : null, text: "Registro " + i,
    }));
    const p = await openMap(open, 1440, opts({ [route]: { ...latest, events } })), { page } = p;
    await start(p);
    await ready(page);
    check(await page.locator("#history-events .history-event").count() < events.length, "se montó toda la lista");
    await page.getByRole("button", { name: "Eventos siguientes" }).press("Enter");
    check(await focused(page, ".history-event"), "foco al pasar de página");
    await page.getByRole("button", { name: "Eventos anteriores" }).press("Enter");
    await page.locator(".history-mark").last().press("Enter");
    await tick(page);
    check(await time(page) === events.at(-1).t && (await text(page, "#history-events [aria-current]")).includes("Registro 154"), "no se recuperó la página de la marca");
    await p.close();
  });
  await part("H8 · refresco, salida, capas y cambio de servidor", async check => {
    const late = deferred();
    const p = await openMap(open, 1440, opts({
      [map]: ({ recorded, n }) => { recorded.players[0].x += n * 3; return recorded; },
      [route]: ({ n }) => n === 1 ? latest : late.promise,
    })), { page } = p;
    await page.locator("#map-side-tab-players").click();
    await page.uncheck('[data-layer="flags"]');
    await page.locator("#zoom-in").click();
    await tick(page);
    const before = await center(page.locator(marker).first());
    await start(p);
    await ready(page);
    check(await page.locator("#markers .player").first().isHidden() && await page.locator("#map-side-tabs").isHidden() && await page.locator("#map-layers").isHidden(), "capas vivas visibles");
    await seek(page, latest.since + 180);
    await page.locator("#zoom-in").click();
    await tick(page);
    const after = await center(page.locator(".history-mark").first()), n = p.count(map);
    await page.locator("#refresh").click();
    check(await p.until(() => p.count(map) > n), "sin refresco");
    await tick(page);
    check(p.count(route) === 2 && await time(page) === latest.since + 180 && delta(after, await center(page.locator(".history-mark").first())) < 1, "refresco movió la cámara o el reloj");
    await page.keyboard.press("Escape");
    await tick(page);
    check(await page.locator("#map-side-players").isVisible() && !await page.isChecked('[data-layer="flags"]') && delta(before, await center(page.locator(marker).first())) < 2, "no restauró el lateral, capas o cámara");
    check(await focused(page, marker), "foco al salir");
    await start(p);
    await p.until(() => p.count(route) > 2);
    await page.locator("#server-select").selectOption("nexo-2");
    late.resolve(latest);
    await tick(page);
    check(await page.locator("#map-history").isHidden() && !await page.locator(".history-mark").count(), "persistió historia de otro servidor");
    await p.close();
  });
  await part("H8 · el alfiler vuelve después de la historia", async check => {
    const p = await openMap(open, 1440, opts()), { page } = p;
    await page.locator("#event-list .event-locate").first().click();
    await page.waitForSelector("#event-pin .pin-dot");
    const before = await text(page, "#event-context");
    await page.locator("#fit-map").click();
    await tick(page);
    await start(p);
    await ready(page);
    check(await page.locator("#event-pin .pin-dot").isHidden() && await page.locator("#event-context").isHidden(), "quedó el alfiler en historia");
    await page.locator("#history-exit").click();
    await tick(page);
    check(await page.locator("#event-pin .pin-dot").isVisible() && await text(page, "#event-context") === before, "no volvió el alfiler");
    await p.close();
  });
  await part("H9 · truncado, 404, sin datos y reintento", async check => {
    const p = await openMap(open, 1440, opts({ [route]: ({ n }) => n === 1 ? { status: 404, body: {} } :
      n === 2 ? { status: 503, body: {} } : { ...latest, truncated: true, track: [] } })), { page } = p;
    await start(p);
    await page.getByText(/versión del central/).waitFor();
    check(await page.locator("#map-history .error").count() === 0, "404 en rojo");
    await page.locator("#history-exit").click();
    await start(p);
    await page.locator("#history-retry").click();
    await ready(page);
    const msg = await text(page, "#history-status");
    check(msg.includes("Hay demasiados eventos: faltan los más antiguos, empezando por los que no son importantes.") && /desde/.test(msg) && await page.locator("#history-status time").count() === 1, "truncado o track_since");
    await p.close();
  });
  await part("CSP · nombres hostiles a 360 px", async check => {
    const evil = '<img src=x onerror="alert(1)"> & ' + "Ñ".repeat(220);
    const data = copy(all);
    data.name = evil;
    for (const e of data.events) {
      e.text += evil;
      if (e.other) e.other.name = evil;
      if (e.group) e.group.name = evil;
    }
    const p = await openMap(open, 360, opts({ [route]: data }, ANA, evil)), { page } = p;
    await page.locator(marker).first().tap();
    await fits(page, check);
    check((await text(page, "#player-menu")).includes(evil), "el nombre no es literal");
    await page.locator("#player-menu " + history).tap();
    await ready(page, oldest.start);
    await fits(page, check);
    await page.locator(".history-event").first().tap();
    await fits(page, check);
    check(!await page.locator("#player-menu img, #map-history img, .history-mark img, #history-clock img").count() && (await text(page, "#history-events")).includes(evil), "inyección en nombre, evento o enlace");
    await p.close();
  });
  await part("Terreno", async check => {
    const t = latest.since, a = [3000, 6000], b = [6000, 6000];
    const story = { ...latest, until: t + 30, track: [[t, ...a], [t + 30, ...b]],
      events: [{ ...all.events[1], t: t + 15, pos: [4500, 6000] }] };
    let down = false;
    const p = await open({ clock: true, answers: opts({ [route]: story, [map]: ({ recorded }) => down ? { status: 503, body: {} } :
      { ...recorded, has_image: true, players: [{ ...recorded.players[0], steam64: ANA }] } }) });
    const { page } = p;
    const png = await page.evaluate(() => {
      const c = document.createElement("canvas"), ctx = c.getContext("2d");
      c.width = 256; c.height = 256;
      for (let x = 0; x < 256; x++) {
        ctx.fillStyle = x < 75 ? "#192613" : "#ebe4bc";
        ctx.fillRect(x, 0, 1, 256);
      }
      return c.toDataURL().split(",")[1];
    });
    await page.route("**/map/image", r => r.fulfill({ contentType: "image/png", body: Buffer.from(png, "base64") }));
    await p.tab("map");
    await page.waitForFunction(() => document.querySelector("#map-source").textContent === "Imagen del servidor");
    await p.advance(200, 50);
    await page.locator(marker).first().evaluate(n => n.click());
    await page.locator("#player-menu " + history).evaluate(n => n.click());
    await page.waitForSelector("#history-clock");
    await p.advance(300, 50);
    const sample = () => page.evaluate(() => {
      const terrain = document.querySelector("#terrain"), route = document.querySelector("#history-route");
      const x = Math.floor(terrain.width / 2), y = Math.floor(terrain.height / 2);
      const pixel = (c, a, b) => [...c.getContext("2d").getImageData(a, b, 1, 1).data];
      return [-120, 120].map(dx => [pixel(terrain, x + dx, y + 32), pixel(route, x + dx, y)]);
    });
    const before = await sample();
    check(before[0][0][0] < 60 && before[1][0][0] > 200 && before.every(([, line]) => line[3] > 200),
      "debe verse la línea a 100 m/s, incluso al matar, sobre ambas zonas de la imagen");
    down = true;
    await p.advance(75000, 5000);
    check(JSON.stringify(before) === JSON.stringify(await sample()), "se perdió la imagen del servidor al caducar /map");
    await p.close();
  });
  await part("Identidad", async check => {
    const changed = copy(latest), chosen = latest.events[1];
    changed.events.splice(1, 0, { ...chosen, text: "otro evento simultáneo" }, { ...chosen, kind: "hit" });
    const p = await openMap(open, 1440, opts({ [route]: ({ n }) => n === 1 ? latest : changed })), { page } = p;
    await start(p);
    await ready(page);
    await page.locator('#history-events [data-event="1"]').click();
    await page.locator("#refresh").click();
    await page.waitForSelector('#history-events [data-event="3"][aria-current=true]');
    check((await text(page, "#history-selection")).includes(chosen.text) && await time(page) === chosen.t, "cambió el evento al insertar otros en la misma hora");
    await p.close();
  });
  await part("Sin mapa", async check => {
    const p = await open({ ...bounds(390), clock: true, answers: opts({ [map]: { status: 503, body: {} } }) }), { page } = p;
    await page.waitForSelector(`#players-body [data-card="${ANA}"]`, { state: "attached" });
    await page.locator(`#players-body [data-card="${ANA}"]`).first().evaluate(n => n.click());
    await page.locator("#detail " + history).first().evaluate(n => n.click());
    await page.waitForSelector("#history-clock");
    await p.advance(500, 50);
    const mark = page.locator(".history-mark").first(), a = await center(mark);
    await p.drag(a, [a[0] + 45, a[1] + 20]);
    await p.advance(200, 50);
    check(delta(await center(mark), [a[0] + 45, a[1] + 20]) < 3, "no se puede arrastrar sin /map");
    await p.advance(16000);
    check(p.count(route) === 1, "el refresco automático volvió a pedir la historia");
    await p.close();
  });
  await part("Menú fuera de vista", async check => {
    const p = await openMap(open), { page } = p;
    await page.locator("#zoom-in").click({ clickCount: 6 });
    await tick(page);
    const first = page.locator(marker).first();
    await first.evaluate(n => n.click());
    check(await page.locator("#player-menu").isHidden(), "quedó abierto el menú de un marcador fuera de vista");
    await p.close();
  });
  if (process.env.UI_SHOTS) await part("Capturas", async check => {
    const t = latest.since, end = latest.until;
    const sessions = Array.from({ length: 15 }, (_, i) => ({ ...latest.sessions[0], start: t - i * 86400, end: end - i * 86400, end_known: true }));
    const track = sessions.slice().reverse().flatMap(({ start }, i) => latest.track.map(([s, x, z]) =>
      [s - t + start, 1100 + x + (i % 3) * 3200, z - 8000 + Math.floor(i / 3) * 2050]));
    const events = sessions.slice().reverse().map(({ start }, i) => ({ ...latest.events[0], t: start, pos: track[i * latest.track.length].slice(1) }));
    const many = { ...latest, since: sessions.at(-1).start, sessions, events, track };
    const pos = latest.track[89].slice(1), at = latest.track[89][0];
    const death = { ...latest, sessions: [{ ...sessions[0], deaths: 1 }, ...sessions.slice(1)], track: latest.track.filter((_, i) => i <= 89 || i >= 140),
      events: [latest.events[0], { ...latest.events[1], t: at - 5, pos }, { ...all.events[3], t: at, pos }, { ...all.events[4], t: at + 10, pos }] };
    for (const width of [1440, 390, 640]) {
      const p = await open({ ...bounds(width), ...(width === 640 ? { height: 360, touch: true } : {}),
        answers: opts({ [route]: ({ url }) => !url.search ? { ...latest, sessions } : url.searchParams.has("until") ? death : many }) });
      const { page } = p;
      await p.tab("map");
      await page.waitForSelector(marker);
      await tick(page);
      await start(p);
      await ready(page);
      const shots = async label => {
        for (const mode of ["dark", "light"]) {
          await page.locator(`.theme-switch input[value="${mode}"]`).evaluate(n => n.click());
          await tick(page);
          await p.shot(`historia-${width}-${mode}-${label}`);
        }
      };
      await shots("abierta");
      if (width !== 640) {
        await seek(page, (t + end) / 2);
        await shots("mitad");
        await page.locator("[data-session=all]").evaluate(n => n.click());
        await ready(page, many.since);
        await page.waitForTimeout(300);
        await shots("todas");
        await page.locator('[data-session="0"]').evaluate(n => n.click());
        await ready(page);
        await seek(page, at + 810);
        await shots("hueco");
        await seek(page, t);
        const cluster = page.locator('.history-mark[data-cluster="3"]');
        await cluster.waitFor();
        await shots("muerte");
        await cluster.evaluate(n => n.click());
        await tick(page);
        await cluster.evaluate(n => n.click());
        await tick(page);
        check((await text(page, "#history-selection")).includes("Mosin"), "no quedó elegida la muerte");
        await shots("copiar");
      }
      await p.close();
    }
  });
  for (const width of [1440, 390]) {
    const mobile = width === 390;
    await part("H1, H3, H5–H9 · " + width, async check => {
      let mode = "normal";
      const p = await openMap(open, width, opts({
        [map]: ({ recorded }) => {
          Object.assign(recorded.players[0], { steam64: ANA, name: "Ana", x: 5200, z: 6400 });
          Object.assign(recorded.players[1], { steam64: BERTO, name: "Berto", x: 10600, z: 5400 });
          recorded.players.push({ ...recorded.players[0], uid: "sin-sesiones", steam64: empty, name: "Sol", x: 4000, z: 11000 });
          return recorded;
        },
        [route]: ({ url }) => mode === "error" ? { status: 500, body: {} } : example[route + url.search] || latest,
      })), { page } = p;
      const shot = async label => { await tick(page); await p.shot("historia-" + width + "-" + label); };
      const click = async node => mobile ? node.tap() : node.click();
      const light = async value => page.locator('.theme-switch input[value="' + value + '"]').evaluate(n => n.click());
      await click(page.locator(marker).first());
      await shot("menu");
      await click(page.locator("#player-menu " + history));
      await ready(page);
      await shot("ultima");
      if (mobile) {
        await fits(page, check);
        const slider = await page.locator("#history-time").boundingBox(), stage = await page.locator("#map-stage").boundingBox();
        check(slider.y + slider.height < 844 - 53 && stage.y < slider.y && stage.height >= 844 * .6 - 1, "no se ven mapa y cursor a la vez");
        await p.drag([slider.x + 14, slider.y + 21], [slider.x + slider.width * .68, slider.y + 21]);
        check(await time(page) > latest.since + 1000, "arrastre del reloj");
        const mark = page.locator(".history-mark").last(), a = await center(mark);
        await p.drag(a, [a[0] + 45, a[1] - 25]);
        await tick(page);
        check(delta(await center(mark), [a[0] + 45, a[1] - 25]) < 3 && !await mark.getAttribute("aria-current"), "arrastre desde la marca");
        await page.waitForTimeout(200);
        await mark.tap();
        check(await time(page) === latest.events[1].t, "toque en la marca");
      }
      await click(page.locator("[data-session=all]"));
      await ready(page, oldest.start);
      await page.evaluate(() => window.scrollTo(0, 0));
      await shot("todas");
      await light("light");
      await shot("todas-claro");
      await light("dark");
      await click(page.locator(".history-event").filter({ hasText: "AKM" }).first());
      await tick(page);
      await shot("evento");
      if (mobile) {
        await page.locator("#history-events").evaluate(n => n.scrollIntoView({ block: "end" }));
        await shot("lista");
      }
      for (mode of ["sin-recorrido", "sin-sesiones", "error"]) {
        await page.locator("#history-exit").click();
        await tick(page);
        await click(page.locator(marker).nth(mode === "sin-recorrido" ? 1 : mode === "sin-sesiones" ? 2 : 0));
        await click(page.locator("#player-menu " + history));
        await page.locator("#history-status").filter({ hasText: /actualización|30 días|Reintentar/ }).waitFor();
        const msg = await text(page, "#history-status");
        check((mode === "error" ? /Reintentar/ : mode === "sin-recorrido" ? /actualización/ : /30 días/).test(msg), mode);
        if (mobile) await page.locator("#history-status").evaluate(n => n.scrollIntoView({ block: "nearest" }));
        await shot(mode);
      }
      await p.close();
    });
  }
});
