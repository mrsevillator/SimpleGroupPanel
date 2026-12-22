"use strict";
const fs = require("node:fs"), path = require("node:path");
const { bench, ANA } = require("./banco.cjs");

const views = ["social", "players", "groups", "map", "events", "ranking", "tasks", "incidents", "bans",
  "lists", "chat", "chatty", "sessions", "audit", "access"];
const quick = ["players", "map", "incidents", "chat"];
const task = {
  id: 7, column: "pendiente", title: "Revisar el reinicio", body: "Confirmar la hora con el equipo.",
  position: 1, label: "config", created_at: 1797890200, created_by: { name: "Ana" },
  comment_count: 0, attachment_count: 0, attachments: [], assignee: null,
};
const viewport = (width) => ({ width, height: 844, touch: true });
const bar = "#mobile-nav", sheet = "#mobile-sections", more = "#mobile-more";
const ids = (page, selector) => page.locator(selector + " [data-view]").evaluateAll(nodes => nodes.map(n => n.dataset.view));
const focused = (page, selector) => page.evaluate(s => document.activeElement.matches(s), selector);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function fixtures(recorded) {
  const base = "/api/servers/nexo-1/";
  return {
    ["GET " + base + "tasks"]: { ...recorded["GET " + base + "tasks"].body, tasks: [task] },
    ["GET " + base + "tasks/7"]: { task, comments: [] },
    "GET /api/chatty/channels": { enabled: true, channels: [{ id: 1, login: "nexo", display_name: "Nexo", status: {
      mode: "helix", live: true, present: 2, viewer_count: 7, last_event_at: 1797890200,
    } }] },
    "GET /api/chatty/accounts": { accounts: [] },
    "GET /api/chatty/present": { total: 2, viewers: ["ana", "berto"].map(login => ({ login, channel_id: 1, since: 1797890100, last_seen: 1797890200 })) },
    "GET /api/chatty/events": { events: Array.from({ length: 10 }, (_, i) => ({
      at: 1797890200 - i * 60, kind: "message", channel: { login: "nexo" }, user: { login: "ana" }, text: "Mensaje " + (i + 1),
    })) },
    "GET /api/chatty/matches": { matches: [{ id: 1, incident_id: 11, server_id: "nexo-1", player_name: "Dev",
      steam64: ANA, viewer_login: "ana", channel: "nexo", name_source: "dayz", last_at: 1797890200 }] },
    "GET /api/me/sessions": recorded["GET /api/sessions?active=1&limit=51"].body,
    "GET /api/tasks/mentions": { unread: 2, items: [] },
    "GET /api/social/feed": { posts: Array.from({ length: 8 }, (_, i) => ({
      id: i + 1, created_at: 1797890200 - i * 120, author: { display_name: "Ana", handle: "ana", steam64: ANA },
      body: ["¿Alguien cerca de la costa?", "Vuelvo al servidor esta noche.", "Nos vemos en Chernarus."][i % 3],
      like_count: i, media: [], can_moderate: true,
    })), next_cursor: null },
    "GET /api/social/alerts": { unread: 3, items: [] },
    "GET /api/social/alerts/count": { unread: 3 },
    "GET /api/chat/unread": ({ n }) => ({ mentions: n === 1 ? 4 : 0, unread: { admins: n === 1 ? 4 : 0, nexobot: 0 } }),
    "GET /api/chat/messages": ({ url, recorded }) => ({ ...recorded,
      messages: url.searchParams.has("after") ? [] : [
        { id: 1, at: 1797890200, author: { id: ANA, name: "Ana" }, text: "¿Quién revisa el reinicio de esta noche?" },
        { id: 2, at: 1797890380, author: { id: "76561190000000002", name: "Berto" }, text: "Puedo estar a las 22:00." },
      ],
    }),
  };
}

// Las casillas comparten área de pulsación con su etiqueta. El terreno y los mandos de zoom pertenecen a M5/M6.
function inspect() {
  const faults = new Set(), elements = document.querySelectorAll("body *");
  const visible = node => node.checkVisibility({ visibilityProperty: true }) && node.getClientRects().length;
  const name = el => el.id || el.className || el.outerHTML.slice(0, 60);
  const widths = [document.documentElement, ...document.querySelectorAll(".view:not([hidden]), dialog[open], .table-wrap:has(.reflow)")];
  for (const root of widths) {
    if (root.scrollWidth > root.clientWidth + 1) faults.add("ancho " + name(root) + " " + root.scrollWidth + "/" + root.clientWidth);
  }
  for (const el of elements) {
    if (!(el instanceof HTMLElement) || el.closest(".sr-only, .skip:not(:focus), #map-stage, .zoom-tools, .reflow thead") || !visible(el)) continue;
    const rect = el.getBoundingClientRect(), style = getComputedStyle(el);
    if (!rect.width || !rect.height || style.clipPath === "inset(50%)") continue;
    const font = parseFloat(style.fontSize);
    if (font < 12 && [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) faults.add(name(el) + " texto " + font);
    if (el.matches("input:not([type=checkbox],[type=radio],[type=range],[type=file]), textarea, select, [contenteditable=true]") && font < 16)
      faults.add(name(el) + " campo " + font);
    if (!el.matches("button, a[href], input, select, textarea, summary, [role=button], [role=option], label:has(input:is([type=radio],[type=checkbox]))")) continue;
    const target = el.matches("input[type=checkbox], input[type=radio]") ? el.closest("label") || el : el;
    const r = target.getBoundingClientRect();
    const inline = el.matches("a[href], .row-link") && el.closest("td, p, .event-summary, .chat-row, .task-comment");
    const min = inline ? 24 : 40;
    if (Math.min(r.width, r.height) < min - .01) faults.add(name(target) + " " + Math.round(r.width) + "×" + Math.round(r.height));
    if ((r.left < -1 || r.right > innerWidth + 1) && !el.closest(".table-wrap, .detail-tabs")) faults.add(name(el) + " fuera de pantalla");
  }
  return [...faults];
}
async function audit(page, check, label) {
  const errors = await page.evaluate(inspect);
  check(!errors.length, label + " · " + errors.join(", "));
}

async function settle(page, id) {
  const ready = {
    players: "#players-body .row-link", groups: "#groups-body .row-link", incidents: "#incidents-body tr[data-incident]",
    events: "#events-body tr", social: "#social-list .social-post", tasks: "#task-open-7", chat: "#chat-archive .chat-row",
    chatty: "#chatty-feed-body time", audit: "#audit-body time", access: "#access-body tr", sessions: "#sessions-list tr",
    lists: "#entry-lists .entry-body > *", map: "#event-list li", bans: "#cf-ban-body tr", ranking: "#ranking-stat option",
  };
  await page.locator(ready[id]).first().waitFor({ state: "attached" });
  if (id !== "chat") await page.waitForFunction(id => !document.getElementById("tab-" + id).matches('[aria-busy="true"]'), id);
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

async function go(page, id, check) {
  const direct = quick.includes(id);
  if (!direct) await page.tap(more);
  await page.tap((direct ? bar : sheet) + ' [data-view="' + id + '"]');
  await settle(page, id);
  check(!await page.isVisible(sheet) && await page.isVisible("#tab-" + id), "abrir " + id);
  const active = page.locator(bar + ' [aria-current="page"]');
  check(await active.count() === 1 && await active.getAttribute(direct ? "data-view" : "id") === (direct ? id : "mobile-more"), "actual " + id);
  check(await focused(page, "#tab-" + id + " h1") && await page.evaluate(() => scrollY === 0), "foco y origen " + id);
}

async function header(page, check, id) {
  const top = await page.locator(".topbar").boundingBox(), title = await page.locator("#tab-" + id + " h1").boundingBox();
  check(top.y === 0 && top.height <= 64 && title.y < 90 && title.y >= top.height, id + " cabecera " + JSON.stringify({ top, title }));
  for (const s of ["#server-select", "#server-current .server-status", "#search-toggle", "#open-incidents", "#open-mentions"]) {
    check(await page.isVisible(s), id + " falta " + s);
  }
}

async function dialogs(p, width, check) {
  const { page } = p;
  async function popup(trigger, dialog, ready, shot) {
    const source = page.locator(trigger).first();
    await source.click();
    await page.waitForSelector(dialog + "[open]");
    if (ready) await page.locator(ready).first().waitFor({ state: "visible" });
    await audit(page, check, dialog + " desde " + trigger);
    if (shot && width === 390) await p.shot(shot);
    await page.keyboard.press("Escape");
    await page.waitForSelector(dialog, { state: "hidden" });
    check(await p.until(() => source.evaluate(el => el === document.activeElement)), "devolver foco a " + trigger);
  }
  await go(page, "players", check);
  await popup("#players-body .row-link", "#detail", "#detail-overview .profile-name", "390-ficha");
  await go(page, "groups", check);
  await popup("#groups-body .row-link", "#detail", "#detail-title");
  await go(page, "incidents", check);
  await popup("#incidents-body [data-focus^='incident:']", "#incident-detail", "#incident-facts dt");
  await go(page, "chatty", check);
  await popup("#chatty-matches-body [data-match-incident]", "#incident-detail", "#incident-facts dt");
  await go(page, "tasks", check);
  await popup("#task-open-7", "#task-detail", "#task-comments > *");
  await popup("#task-new", "#task-editor", "#task-description");
  await page.click(more);
  await popup("#open-health", "#health-dialog", "#health");
  await popup("#my-sessions", "#my-sessions-dialog", "#mine-list tr, #mine-list .empty");
  await page.keyboard.press("Escape");
  await page.click("#search-toggle");
  await page.fill("#global-search", "Dev");
  check(!await page.isVisible(bar), "ocultar barra mientras se escribe en la búsqueda");
  await page.waitForSelector("#search-results [role=option]");
  await audit(page, check, "búsqueda");
  await page.click("#search-close");
  check(await focused(page, "#search-toggle"), "foco al cerrar búsqueda");
  await popup("#open-mentions", "#task-mentions", "#task-mentions-title");
}

async function matrix(p, width, check) {
  const { page } = p;
  await page.waitForSelector("#players-body .row-link");
  await page.waitForSelector("#mobile-nav [data-view=chat] .count");
  await page.waitForFunction(() => document.getElementById("header-mentions-count").textContent === "5");
  check(same(await ids(page, bar), quick), "atajos con todos los permisos");
  check(await page.innerText("#header-mentions-count") === "5" && (await page.innerText("#header-incidents-count")).startsWith("2"), "recuentos superiores");
  await page.focus(more);
  await page.keyboard.press("Enter");
  check(await page.evaluate(() => document.querySelector("#mobile-sections").matches(":modal") && document.activeElement.closest("dialog")?.id === "mobile-sections"), "diálogo modal y foco");
  check(same(await ids(page, sheet), views), "todas las secciones");
  check(await page.evaluate(() => {
    const ids = [...document.querySelectorAll("[id]")].map(node => node.id);
    return new Set(ids).size === ids.length;
  }), "identificadores únicos");
  check(await page.evaluate(() => [...document.querySelectorAll("#mobile-views button, #mobile-nav [data-view]")].every(button => {
    const tab = document.getElementById("nav-" + button.dataset.view);
    return tab.firstElementChild.isEqualNode(button.firstElementChild) && tab.textContent.trim() === button.textContent.trim();
  })), "nombres, iconos y contadores de escritorio");
  for (const selector of ["#my-sessions", ".theme-switch", "#open-health", "#refresh", "#logout"]) {
    check(await page.isVisible(sheet + " " + selector), "acción " + selector);
  }
  check(await page.locator(sheet).evaluate(d => d.scrollHeight <= d.clientHeight + 1), "todas las secciones sin arrastrar");
  for (const [id, value] of Object.entries({ chat: 4, incidents: 2, tasks: 2, social: 3 })) {
    for (const where of quick.includes(id) ? [sheet, bar] : [sheet]) {
      const badge = page.locator(where + " [data-view=" + id + "] .count");
      check(await badge.isVisible() && await badge.innerText() === String(value), "contador " + where + "/" + id);
    }
  }
  await audit(page, check, "hoja");
  if (width === 390) await p.shot("390-hoja");
  await page.keyboard.press("Shift+Tab");
  check(await focused(page, "#logout"), "ciclo de tabulación");
  await page.keyboard.press("Escape");
  await page.waitForSelector(sheet, { state: "hidden" });
  check(await focused(page, more), "Escape devuelve el foco a Más");
  await page.click(more);
  await page.touchscreen.tap(10, 10);
  check(!await page.isVisible(sheet) && await focused(page, more), "tocar fuera");
  await page.click(more);
  await page.locator(sheet + " [data-view=groups]").press("Space");
  check(await focused(page, "#tab-groups h1"), "elegir con teclado");
  await page.tap("#server-toggle");
  await page.waitForSelector("#server-panel");
  check(await page.locator("#server-list .server-status").count() === 2 && await page.innerText("#server-count") === "2", "servidores y estados");
  await audit(page, check, "servidores");
  await page.keyboard.press("Escape");
  check(await focused(page, "#server-toggle") && !await page.isVisible("#server-panel"), "cerrar servidores");
  await page.click(more);
  await page.click(sheet + " [data-view=audit]");
  check(await focused(page, "#tab-audit h1"), "elegir con ratón");
  await page.click("#open-incidents");
  check(await focused(page, "#tab-incidents h1"), "incidencias de cabecera");
  for (const id of views) {
    await go(page, id, check);
    await header(page, check, id);
    await audit(page, check, id);
    if (width === 390 || (width === 360 && ["players", "incidents"].includes(id))) await p.shot(width + "-" + id);
    if (id === "events") {
      await page.click("#events-filters summary");
      await audit(page, check, "filtros de eventos");
      await page.click("#events-filters summary");
    }
    if (id === "map") {
      await page.click("#map-side-tab-players");
      await audit(page, check, "jugadores del mapa");
    }
    if (id === "social") {
      const menu = page.locator(".social-menu").nth(4);
      await menu.evaluate(node => {
        const nav = document.getElementById("mobile-nav").getBoundingClientRect();
        scrollBy(0, node.getBoundingClientRect().bottom - nav.top + 52);
      });
      await menu.locator("summary").click();
      await page.waitForSelector(".social-menu[open] > div");
      check(await p.until(() => menu.evaluate(el => el.querySelector("div").getBoundingClientRect().bottom <=
        document.getElementById("mobile-nav").getBoundingClientRect().top)), "menú de Nexo por encima de la barra");
      await audit(page, check, "menú de Nexo");
      await page.keyboard.press("Escape");
    }
    if (id === "chatty") {
      await page.click("#chatty-feed-channel");
      await page.waitForSelector("#chatty-feed-options label");
      await audit(page, check, "selector de Chatty");
      check(await page.evaluate(() => {
        const options = document.getElementById("chatty-feed-options").getBoundingClientRect();
        return options.top >= document.querySelector(".topbar").getBoundingClientRect().bottom &&
          options.bottom <= document.getElementById("mobile-nav").getBoundingClientRect().top;
      }), "selector de Chatty entre las dos barras");
      await page.keyboard.press("Escape");
      await page.locator("#chatty-feed-body").evaluate(el => el.scrollIntoView({ block: "start" }));
      if (width === 390) await p.shot("390-chatty-lista");
    }
    if (id === "chat") {
      await page.fill("#chat-text", "Lo reviso yo.");
      check(!await page.isVisible(bar) && await page.evaluate(() => document.querySelector("#chat-text").getBoundingClientRect().bottom <= innerHeight), "edición del chat");
      if (width === 390) await p.shot("390-chat-foco");
      await page.setViewportSize({ width, height: 465 });
      check(!await page.isVisible(bar) && await page.evaluate(() => {
        const box = document.activeElement.getBoundingClientRect();
        return document.activeElement.id === "chat-text" && box.top >= 0 && box.bottom <= innerHeight;
      }), "chat con espacio reducido por el teclado");
      await page.setViewportSize({ width, height: 844 });
      await page.keyboard.press("Tab");
      check(await page.isVisible(bar), "recuperar barra tras editar");
    }
    const end = await page.evaluate(id => {
      scrollTo(0, document.documentElement.scrollHeight);
      const nav = document.getElementById("mobile-nav").getBoundingClientRect();
      return nav.bottom === innerHeight && document.getElementById("tab-" + id).getBoundingClientRect().bottom <= nav.top + 1;
    }, id);
    check(end, id + " final legible y barra fija");
  }
  await dialogs(p, width, check);
  if (width === 390) {
    await page.click(more);
    await page.click('.theme-switch label[title="Claro"]');
    check(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme === "light"), "tema claro");
    await p.shot("390-claro-hoja");
    await page.keyboard.press("Escape");
    for (const id of ["players", "incidents", "events", "chat"]) {
      await go(page, id, check);
      await p.shot("390-claro-" + id);
    }
  }
}

async function accounts(open, recorded, check) {
  let perms = ["players.view", "map.view"], absent = false;
  const answers = {
    "GET /api/me": ({ recorded }) => ({ ...recorded, owner: false, perms }),
    "GET /api/servers/nexo-1/state": ({ recorded }) => {
      if (!perms.includes("players.view")) return { me: {}, health: recorded.health };
      if (absent) recorded.health.groups.status = "absent";
      return recorded;
    },
  };
  const p = await open({ ...viewport(390), answers });
  const { page } = p;
  try {
    await settle(page, "players");
    check(same(await ids(page, bar), ["players", "map", "social", "groups"]), "relleno de las cuatro plazas");
    await page.click(more);
    check(same(await ids(page, sheet), ["social", "players", "groups", "map", "events", "ranking"]), "cuenta limitada");
    await page.click(sheet + " [data-view=groups]");
    absent = true;
    await page.click(more);
    await page.click("#refresh");
    await page.waitForSelector("#nav-groups[hidden]", { state: "attached" });
    check(!await page.locator(sheet + " [data-view=groups]").count() && (await ids(page, bar))[3] === "events", "retirar grupos y rellenar el hueco");
    absent = false;
    await page.click("#refresh");
    await page.waitForSelector(sheet + " [data-view=groups]");
    check(!p.calls.some(c => /\/(chat|tasks|incidents|audit|sessions|users|bans-online)(\/|$)/.test(c.path)), "peticiones sin permiso");
    // open() espera siempre #nav-players. Al recargar se vuelve a leer la identidad con los permisos nuevos.
    perms = [];
    const start = p.calls.length;
    await page.reload();
    await page.waitForSelector("#tab-social:not([hidden])");
    await page.tap(more);
    check(same(await ids(page, bar), ["social", "ranking"]) && same(await ids(page, sheet), ["social", "ranking"]), "Nexo sin permisos y Ranking público");
    check(!await page.isVisible("#open-health") && !await page.isVisible("#open-incidents"), "sin salud ni incidencias");
    await audit(page, check, "sin permisos");
    await page.tap(sheet + " [data-view=social]");
    check(await focused(page, "#tab-social h1"), "foco de Nexo");
    check(p.calls.slice(start).every(c => /^\/api\/(icons$|me$|servers$|servers\/nexo-1\/(state|cftools\/info)$|social\/|session\/touch$)/.test(c.path)), "peticiones de cuenta sin permisos");
  } finally { await p.close(); }

  const long = "<b>Nombre</b>" + "ServidorLargo".repeat(12);
  const scope = await open({ ...viewport(360), answers: {
    ...fixtures(recorded),
    "GET /api/servers": ({ recorded }) => { recorded.servers[0].name = long; return recorded; },
    "GET /api/servers/nexo-1/state": ({ recorded }) => {
      recorded.players[0].name = recorded.players[0].group_name = recorded.groups[0].name = long;
      return recorded;
    },
    "GET /api/servers/_panel/tasks": recorded["GET /api/servers/nexo-1/tasks"].body,
  } });
  try {
    const { page } = scope;
    await settle(page, "players");
    check(await page.locator("#players-body .row-link").first().innerText() === long, "nombre de jugador como texto");
    for (const id of views) {
      await scope.tab(id);
      await settle(page, id);
      await audit(page, check, "nombre largo en " + id);
    }
    await page.tap("#server-toggle");
    await audit(page, check, "servidor largo");
    await page.keyboard.press("Escape");
    await page.selectOption("#server-select", "_panel");
    await page.waitForSelector("#tab-tasks:not([hidden])");
    await page.tap(more);
    check(same(await ids(page, sheet), ["social", "tasks", "sessions", "audit", "access"]), "solo secciones del Panel");
    check(same(await ids(page, bar), ["social", "tasks", "sessions", "audit"]), "atajos del Panel");
    await page.keyboard.press("Escape");
    await page.click("#server-toggle");
    await page.keyboard.press("Escape");
    check(!await page.isVisible("#server-panel") && await focused(page, "#server-toggle"), "servidores desde el tablero Panel");
    await page.selectOption("#server-select", "nexo-1");
    check(same(await ids(page, bar), quick), "atajos al recuperar el servidor");
  } finally { await scope.close(); }
}

async function orientations(p, check) {
  const { page } = p;
  await settle(page, "players");
  for (const [width, height] of [[768, 1024], [844, 390], [850, 1024]]) {
    await page.setViewportSize({ width, height });
    await page.waitForSelector(bar);
    await audit(page, check, width + " Jugadores");
    const top = await page.locator(".topbar").boundingBox(), bottom = await page.locator(bar).boundingBox();
    check(top.height + bottom.height <= height / 3, width + " altura fija");
    if (width !== 850) await p.shot(width === 844 ? "844-horizontal" : "768-tableta");
    if (width === 768) {
      for (const id of views) {
        await p.tab(id);
        await settle(page, id);
        await audit(page, check, width + " " + id);
      }
      await p.tab("players");
    }
    await page.click("#search-toggle");
    await page.waitForSelector("#search-dialog[open]");
    await page.keyboard.press("Escape");
    await page.click(more);
    await audit(page, check, width + " hoja");
    await page.keyboard.press("Escape");
  }
  await page.click(more);
  await page.setViewportSize({ width: 851, height: 900 });
  await page.waitForSelector(".tabs");
  check(!await page.isVisible(sheet) && !await page.isVisible(bar) && await page.isVisible(".topbar #refresh"), "volver a escritorio");
}

// M7. A 1440 px nada se mueve sin querer: cada pieza está donde dice escritorio.json y mide lo mismo. Si el cambio es a propósito,
// ACTUALIZA=1 SOLO=M7 node tests/navegador/movil.cjs lo vuelve a grabar, y el fichero va en la misma PR.
// Se mide con letras sin ancho: el de un texto cambia de un ordenador a otro con la fuente y el suavizado de Windows, y las cajas no.
async function desktop(p, check) {
  const { page } = p, file = path.join(__dirname, "escritorio.json"), now = {};
  await page.waitForSelector("#players-body .row-link");
  await page.waitForSelector("#server-bans-body tr");
  check(!await page.isVisible(bar) && !await page.isVisible(sheet), "la barra y la hoja del móvil se ven en escritorio");
  await page.evaluate(() => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync('@font-face { font-family: "Sin ancho"; src: local("Arial"), local("Liberation Sans"); size-adjust: 0%; } *, ::before, ::after { font-family: "Sin ancho" !important; }');
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
  });
  for (const id of views) {
    await p.tab(id);
    await settle(page, id);
    now[id] = await page.evaluate((id) => {
      const out = {}, times = {};
      const pieces = `.topbar, .topbar button, #server-select, .rail, .brand, .brand :is(svg, strong, small), .tabs button, .operator, .theme-switch, .statusline, #tab-${id} h1, #tab-${id} > .card`;
      for (const el of document.querySelectorAll(pieces)) {
        const name = el.id ? "#" + el.id : el.tagName.toLowerCase() + [...el.classList].map((c) => "." + c).join("");
        times[name] = (times[name] || 0) + 1;
        const { x, y, width, height } = el.getBoundingClientRect();
        out[times[name] > 1 ? `${name} (${times[name]})` : name] = [...[x, y, width, height].map((v) => Math.round(v * 10) / 10), parseFloat(getComputedStyle(el).fontSize)];
      }
      return out;
    }, id);
  }
  // Lo que está igual en todas las secciones se guarda una vez.
  const all = Object.fromEntries(Object.entries(now[views[0]]).filter(([name, box]) => views.every((id) => same(now[id][name], box))));
  if (process.env.ACTUALIZA) {
    const own = views.map((id) => [id, Object.fromEntries(Object.entries(now[id]).filter(([name]) => !all[name]))]);
    const block = (list) => "{\n" + Object.entries(list).map(([name, box]) => `    ${JSON.stringify(name)}: ${JSON.stringify(box)}`).join(",\n") + "\n  }";
    fs.writeFileSync(file, "{\n" + [["todas", all], ...own].map(([id, list]) => `  ${JSON.stringify(id)}: ${block(list)}`).join(",\n") + "\n}\n");
    return console.log("grabado " + file);
  }
  const saved = JSON.parse(fs.readFileSync(file, "utf8")), what = ["x", "y", "ancho", "alto", "letra"];
  for (const id of views) {
    const want = { ...saved.todas, ...saved[id] }, changes = [];
    for (const name of new Set([...Object.keys(want), ...Object.keys(now[id])])) {
      const before = want[name], after = now[id][name];
      if (!before || !after) changes.push(`${name} ${before ? "ya no está" : "es nuevo"}`);
      else for (let i = 0; i < 5; i++) if (Math.abs(before[i] - after[i]) > 1) changes.push(`${name}: ${what[i]} ${before[i]} → ${after[i]}`);
    }
    check(!changes.length, `${id}: ${changes.slice(0, 6).join("; ")}${changes.length > 6 ? ` y ${changes.length - 6} más` : ""}. Si es a propósito, vuelve a grabar escritorio.json`);
  }
}

bench("MÓVIL", async ({ open, part, recorded }) => {
  for (const width of [360, 390, 430]) {
    await part(String(width), async check => {
      const p = await open({ ...viewport(width), answers: fixtures(recorded) });
      try { await matrix(p, width, check); } finally { await p.close(); }
    });
  }
  await part("Permisos y servidores", check => accounts(open, recorded, check));
  await part("Tableta y horizontal", async check => {
    const p = await open({ ...viewport(768), answers: fixtures(recorded) });
    try { await orientations(p, check); } finally { await p.close(); }
  });
  await part("M7", async check => {
    const p = await open({ width: 1440, answers: fixtures(recorded) });
    try { await desktop(p, check); } finally { await p.close(); }
  });
});
