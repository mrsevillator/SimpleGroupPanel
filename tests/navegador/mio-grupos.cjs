"use strict";
const { bench, copy, deferred, ANA, BERTO } = require("./banco.cjs");
const example = require("./grupos-ejemplo.json");
const base = "GET /api/servers/nexo-1/", route = base + "group-history", all = example[route];
const live = example.groups[0], gone = all.items[0], title = "Máximo de jugadores por grupo";
const groupButton = (id) => `button[data-group-card="${id}"]`;
const playerButton = (id) => `button[data-card="${id}"]`;
const card = "#group-history", feed = "#groups-history";
const changes = (root) => root + " [data-event-id]";
const focused = (page, selector) => page.evaluate((s) => document.activeElement.matches(s), selector);
const text = (page, selector) => page.locator(selector).innerText();
const shotOptions = (width) => ({ width, height: width < 700 ? 844 : 1000, touch: width < 700 });
const ready = (page, root) => page.locator(changes(root)).first().waitFor({ state: "attached" });
function pageOf(url, items = all.items, size = 50) {
  const id = url.searchParams.get("group_id"), before = url.searchParams.get("before");
  const rows = items.filter((x) => (!id || x.group_id === id) && (!before || x.id < Number(before)));
  return { ...all, items: rows.slice(0, size), next_before: rows.length > size ? rows[size - 1].id : null };
}
function snapshot(s, groups = example.groups) {
  s.groups = copy(groups);
  s.counts.groups = groups.length;
  s.health.rcon.ok = true;
  Object.assign(s.players[0], { name: "Ana", dayz_name: "Ana", group_id: live.id, group_name: groups[0].name, role: "member", online: true });
  Object.assign(s.players[1], { group_id: "otro", group_name: "No disponible" });
  return s;
}
function answers(overrides = {}) {
  return {
    [base + "state"]: ({ recorded }) => snapshot(recorded),
    [route]: ({ url }) => pageOf(url),
    [base + "incidents"]: ({ recorded }) => ({ ...recorded, incidents: [example.incident] }),
    ...overrides,
  };
}
async function escapeDialog(page, selector = "#detail") {
  await page.keyboard.press("Escape");
  await page.locator(selector).waitFor({ state: "hidden" });
  // El navegador devuelve el foco al cerrar y el panel lo repite al llegar el evento «close»: hay que dejarlo pasar antes de pulsar otra cosa.
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => setTimeout(done))));
}
async function openGroups(p) {
  await p.page.waitForSelector("#players-body tr[data-player]", { state: "attached" });
  await p.tab("groups");
}
async function assertFits(page, check, selector) {
  const problems = await page.locator(selector).evaluate((root) => {
    const bad = [];
    if (root.scrollWidth > root.clientWidth + 1 || document.documentElement.scrollWidth > innerWidth) bad.push("desbordamiento horizontal");
    for (const el of root.querySelectorAll("[data-group-card], .group-log button, .group-log summary, .group-online button, #jump-group-history, #group-query")) {
      const rect = el.getBoundingClientRect();
      if (!rect.height) continue;
      if (rect.height < (el.closest("p, td") ? 24 : 40) || parseFloat(getComputedStyle(el).fontSize) < 12 || rect.right > innerWidth + 1) bad.push(el.outerHTML.slice(0, 100));
    }
    return bad;
  });
  check(!problems.length, selector + " a ancho móvil: " + problems.join(", "));
}

bench("MIS GRUPOS", async ({ open, part, recorded }) => {
  await part("G1", async (check) => {
    const p = await open({ answers: answers() }), { page } = p;
    const link = "#players-body " + groupButton(live.id);
    await page.waitForSelector(link);
    check(p.count(route) === 0, "leer Jugadores no pide historial");
    const missing = page.locator("#players-body tr").nth(1);
    check((await missing.innerText()).includes("No disponible") && !await missing.locator("[data-group-card]").count(), "grupo ausente como texto");
    await page.focus(link);
    await page.keyboard.press("Enter");
    await ready(page, card);
    check(await text(page, "#detail-kind") === "Ficha de grupo" && await text(page, "#detail-title") === live.name, "abrir grupo desde la tabla");
    check(!p.count(base + "players/" + ANA + "/identity"), "el clic de grupo no debe abrir también al jugador");
    await escapeDialog(page);
    check(await p.until(() => focused(page, link)), "el foco vuelve al grupo de la tabla");
    const player = "#players-body " + playerButton(ANA);
    await page.focus(player);
    await page.keyboard.press("Enter");
    const inCard = "#detail " + groupButton(live.id);
    await page.focus(inCard);
    check(await page.locator(inCard).evaluate((el) => getComputedStyle(el).outlineStyle !== "none"), "foco visible en la ficha");
    await page.keyboard.press("Space");
    await ready(page, card);
    check(await text(page, "#detail-kind") === "Ficha de grupo" && await focused(page, "#detail-close"), "cambio de ficha por teclado");
    await escapeDialog(page);
    check(await p.until(() => focused(page, player)), "vuelta al botón que abrió el diálogo");
    await p.close();
  });

  await part("G2", async (check) => {
    const p = await open({ clock: true, answers: answers({
      [base + "state"]: ({ recorded, n }) => {
        const s = snapshot(recorded);
        if (n > 1) s.groups[0].members[0].name = "Ánabel";
        return s;
      },
    }) }), { page } = p;
    await openGroups(p);
    await ready(page, feed);
    const input = page.getByRole("searchbox", { name: "Buscar grupo o jugador", exact: true });
    for (const term of ["LARGUISIMO", live.id, "dÁni", ANA]) {
      await input.fill(term);
      check(await page.locator("#groups-body [data-group]").count() === 1 && await text(page, "#groups-count") === "1 de 5", "filtro y recuento por " + term);
    }
    check((await text(page, "#groups-body")).includes("Ana"), "identifica al miembro encontrado por Steam64");
    await p.advance(16000);
    check(await input.inputValue() === ANA && (await text(page, "#groups-body")).includes("Ánabel"), "se conserva el filtro y se ve la foto nueva");
    await input.fill("zzz-ninguno");
    check((await text(page, "#groups-body")).includes("Ningún grupo coincide con la búsqueda.") && await text(page, "#groups-count") === "0 de 5", "sin coincidencias");
    await input.press("Escape");
    check(!await input.inputValue() && await text(page, "#groups-count") === "5" && await focused(page, "#group-query"), "Escape restaura la tabla y deja el foco");
    check(p.count(route) === 1, "buscar y refrescar sin cambios de grupo no pide páginas");
    await p.close();
  });

  await part("G3", async (check) => {
    let tier = 2;
    const p = await open({ clock: true, answers: answers({
      [base + "state"]: ({ recorded, n }) => {
        const s = snapshot(recorded);
        s.groups[0].tier = tier;
        s.groups[0].members[0].online = n % 2 === 1;
        return s;
      },
      [route]: ({ url }) => {
        const items = tier === 2 ? all.items : [{ ...all.items.find((i) => i.kind === "tier"), at: "2026-12-22T01:00:00Z", id: 19, data: { from: 2, to: 1 } }, ...all.items];
        const data = pageOf(url, items, 4);
        if (url.searchParams.has("before")) data.items.unshift(items.find((i) => i.id === Number(url.searchParams.get("before"))));
        return data;
      },
    }) }), { page } = p;
    await page.click("#players-body " + groupButton(live.id));
    await ready(page, card);
    const rows = page.locator(changes(card)), more = page.locator("#group-history-more");
    check(await rows.count() === 4 && p.calls.some((c) => c.path.endsWith("/group-history") && new URLSearchParams(c.search).get("group_id") === live.id), "primera página asociada al grupo");
    await more.press("Enter");
    await more.waitFor({ state: "detached" });
    const expected = example[route + "?group_id=" + live.id].items;
    check(await focused(page, `#group-history [data-event-id="${expected[4].id}"]`), "al paginar el foco sigue por el primer evento añadido");
    check(p.calls.some((c) => c.search.includes("before=" + expected[3].id)) && await rows.count() === expected.length, "cursor, final y solapamiento sin duplicados");
    const detail = await text(page, card);
    for (const phrase of ["Berto salió", "Farah entró", "Carla", "Ana", "Los Lobos", "subió del nivel 1 al 2", "ya existía"]) check(detail.includes(phrase), phrase);
    check(!detail.includes("Cuervos") && await page.locator(changes(card) + " time[datetime][title*=UTC]").count() >= expected.length, "horas y aislamiento");
    const ana = page.locator(card + " " + playerButton(ANA)).last();
    await ana.focus();
    const top = await page.locator("#detail").evaluate((el) => el.scrollTop);
    await p.advance(16000);
    check(p.count(route) === 2 && await rows.count() === expected.length && top > 0 && await page.locator("#detail").evaluate((el) => el.scrollTop) === top && await ana.evaluate((el) => el === document.activeElement), "refresco sin reinicio, petición ni pérdida de foco");
    tier = 1;
    await p.advance(16000);
    check(await p.until(async () => (await text(page, card)).includes("bajó del nivel 2 al 1")) && p.count(route) === 3 && await rows.count() === expected.length + 1, "se actualiza el grupo sin perder páginas");
    check(await ana.evaluate((el) => el === document.activeElement) && !await more.count(), "conserva el foco y el final tras insertar un cambio");
    await ana.press("Enter");
    check(await text(page, "#detail-kind") === "Ficha de jugador" && !await page.locator(card).isVisible(), "enlace al jugador desde el historial");
    await p.close();
  });

  await part("G4 y G5", async (check) => {
    const p = await open({ clock: true, answers: answers({
      [route]: ({ url }) => url.search ? pageOf(url) : example[route + "?limit=8"],
    }) }), { page } = p;
    await openGroups(p);
    await ready(page, feed);
    check(await page.locator(changes(feed)).count() === 8, "primera página global");
    await page.click("#groups-history-more");
    await page.waitForSelector("#groups-history details");
    check(p.calls.some((c) => c.search === "?before=11") && !await page.locator("#groups-history-more").count(), "siguiente página global");
    const days = await page.locator(feed + " .group-day").allTextContents();
    check(days.length === 4 && days[0].includes("21") && days[3].includes("18"), "días locales descendentes");
    const summary = page.locator(feed + " summary");
    check(await summary.count() === 1 && (await summary.innerText()).includes("6 grupos"), "agrupa los seis grupos iniciales");
    await summary.press("Enter");
    check(await page.locator(feed + " details[open] [data-group-card]").count() === 6, "los seis grupos son navegables");
    await p.advance(16000);
    check(p.count(route) === 2 && await page.locator(feed + " details[open]").count() === 1, "conserva el despliegue y las páginas");
    const approximate = page.locator(feed + ' [data-kind="created"]');
    const words = await approximate.innerText();
    check(words.includes("Iria") && words.includes("puso la bandera") && /entre .*19:00:20\s+y\s+.*01:00:20/s.test(words), "intervalo en hora de Madrid entre dos días");
    for (const iso of [all.items[2].not_before, all.items[2].at]) {
      check(await approximate.locator(`time[datetime="${iso}"][title*="UTC"]`).count() === 1, "extremo " + iso);
    }
    await page.fill("#group-query", BERTO);
    check((await text(page, feed)).includes("Berto") && !(await text(page, feed)).includes(gone.group_name), "filtra cambios por Steam64");
    check((await summary.innerText()).includes("6 grupos") && await page.locator(feed + " details[open] [data-group-card]").count() === 1, "el filtro no altera el total de grupos iniciales");
    await page.fill("#group-query", "CUÉRVOS");
    check((await text(page, feed)).includes("Subieron la bandera") && !(await text(page, feed)).includes("Berto") && p.count(route) === 2, "filtro local por nombre");
    const link = page.locator(feed + " " + groupButton(gone.group_id)).first();
    await link.press("Enter");
    await ready(page, card);
    check(await text(page, "#detail-title") === gone.group_name && (await text(page, "#detail-overview")).includes("Grupo disuelto"), "ficha del grupo disuelto");
    check(await page.locator(changes(card)).count() === 4 && (await text(page, card)).includes("Bajaron la bandera") &&
      await page.locator(card + ' time[datetime="2027-01-26T17:30:20Z"][title*="UTC"]').count() === 1, "cambios de bandera y caducidad");
    await escapeDialog(page);
    check(await p.until(() => link.evaluate((el) => document.activeElement === el)), "foco al grupo disuelto");
    await p.close();
  });

  await part("G6", async (check) => {
    const p = await open({ answers: answers({
      [route]: ({ n }) => n === 1 ? { status: 503, body: {} } : n === 2 ? { ...all, items: [] } : { status: 404, body: {} },
    }) }), { page } = p;
    await openGroups(p);
    await page.getByRole("button", { name: "Reintentar" }).press("Enter");
    await page.waitForSelector(feed + " time");
    check((await text(page, feed)).includes("No hay cambios") && await page.locator(feed + ` time[datetime="${all.started_at}"][title*=UTC]`).count() === 1, "vacío con inicio de cobertura");
    await page.click("#groups-body " + groupButton(live.id));
    await page.getByText("Este servidor no ofrece historial de grupos.").waitFor();
    check(!await page.locator(card + " :is(.error,button)").count(), "404 discreto sin reintento");
    await p.close();
  });

  await part("G7", async (check) => {
    const p = await open({ answers: answers() }), { page } = p;
    await page.waitForSelector("#players-body [data-card]");
    await p.tab("incidents");
    await page.locator("#incidents-body").getByRole("button", { name: title }).press("Enter");
    check(await text(page, "#incident-title") === title, "nombre de la regla");
    const proof = await text(page, "#incident-evidence");
    check(/Conectados\s+5/.test(proof) && /Máximo permitido\s+4/.test(proof) && /Pico de conectados\s+6/.test(proof) && proof.includes("5 min"), "conectados, máximo, pico y minutos");
    const since = new Date(example.incident.evidence.since * 1000).toISOString();
    check(await page.locator(`#incident-evidence time[datetime="${since}"][title*=UTC]`).count() === 1 && await page.locator("#incident-evidence [data-card]").count() === 5, "inicio en epoch y miembros enlazados");
    const link = "#incident-facts " + groupButton(live.id);
    await page.press(link, "Enter");
    await ready(page, card);
    check(await text(page, "#detail-title") === live.name, "ficha del grupo desde la evidencia");
    await escapeDialog(page);
    check(await p.until(() => focused(page, link)), "foco a la incidencia");
    await page.press("#incident-evidence " + playerButton(ANA), "Enter");
    check(await text(page, "#detail-kind") === "Ficha de jugador", "navegación a la ficha del miembro");
    await p.close();
  });

  await part("Permisos", async (check) => {
    // open espera #nav-players. La segunda carga entra con una cuenta que carece de ese botón.
    let restricted = false;
    const p = await open({ answers: answers({
      "GET /api/me": ({ recorded }) => restricted ? { ...recorded, owner: false, perms: ["incidents.view"] } : recorded,
      [base + "state"]: ({ recorded }) => restricted ? { me: {}, health: recorded.health } : recorded,
    }) }), { page } = p;
    restricted = true;
    await page.reload();
    await page.waitForSelector("#nav-incidents", { state: "attached" });
    await p.tab("incidents");
    await page.locator("#incidents-body").getByText(title, { exact: true }).click();
    check(!await page.locator("#nav-groups, #incident-detail [data-card], #incident-detail [data-group-card], #incidents-body [data-group-card]").count() &&
      !await page.locator("#incident-profile").isVisible() && !p.count(route), "sin players.view no hay enlaces ni consultas de grupos");
    await p.close();
  });

  await part("Local", async (check) => {
    const s = snapshot(copy(recorded[base + "state"].body));
    const own = { ...s.players[0], self: true, actions: [], group: { ...live, role: "member" } };
    const p = await open({ answers: {
      "GET /api/me": ({ recorded }) => ({ ...recorded, steam64: ANA, owner: false, perms: ["players.view"] }),
      "GET /api/me/card": own,
      "GET /api/servers": { status: 404, body: {} }, "GET /api/state": s,
      ["GET /api/players/" + ANA + "/card"]: { ...s.players[0], actions: [], group: { ...live, role: "member" } },
    } }), { page } = p;
    await page.click("#players-body " + playerButton(ANA));
    await page.click("#player-summary " + groupButton(live.id));
    check(await text(page, "#detail-title") === live.name && !await page.locator(card).isVisible(), "enlace desde la ficha local");
    await escapeDialog(page);
    await p.tab("groups");
    await page.fill("#group-query", "Dani");
    check(await text(page, "#groups-count") === "1 de 5" && !await page.locator(feed).isVisible() && !p.calls.some((c) => c.path.includes("group-history")), "búsqueda sin historial en local");
    await p.tab("self");
    const ownButton = "#self-mount " + groupButton(live.id);
    await page.press(ownButton, "Enter");
    await escapeDialog(page);
    check(await p.until(() => focused(page, ownButton)), "al cerrar se recupera el foco en Mi personaje");
    await p.close();
  });

  await part("Nombres y teclado a 360 px", async (check) => {
    const bad = 'Jara <img src=x onerror="window.intruso=1"> & ' + "Ñ".repeat(115);
    const groups = copy(example.groups);
    groups[0].name = groups[0].members[0].name = bad;
    const items = copy(all.items);
    for (const i of items) {
      i.group_name = bad;
      if (i.kind === "renamed") i.data.from = bad;
      if (i.kind === "left") i.name = bad;
      if (i.data.leader) i.data.leader.name = bad;
    }
    const p = await open({ ...shotOptions(360), answers: answers({
      [base + "state"]: ({ recorded }) => snapshot(recorded, groups),
      [route]: ({ url }) => pageOf(url, items),
      [base + "incidents"]: ({ recorded }) => {
        const incident = copy(example.incident);
        incident.evidence.members[0].name = bad;
        return { ...recorded, incidents: [incident] };
      },
    }) }), { page } = p;
    await page.click("#players-body " + playerButton(ANA));
    await assertFits(page, check, "#detail");
    await page.click("#detail " + groupButton(live.id));
    await ready(page, card);
    check((await text(page, card)).includes(bad) && await text(page, "#detail-title") === bad, "nombre de jugador y grupo literal");
    await assertFits(page, check, "#detail");
    await escapeDialog(page);
    await openGroups(p);
    await ready(page, feed);
    await page.locator(feed + " summary").click();
    await assertFits(page, check, "#tab-groups");
    await page.fill("#group-query", "jara");
    check((await text(page, feed)).includes(bad), "conserva el nombre literal en la búsqueda");
    await p.tab("incidents");
    await page.locator("#incidents-body").getByText(title, { exact: true }).click();
    await assertFits(page, check, "#incident-detail");
    check((await text(page, "#incident-evidence")).includes(bad) && !await page.locator("img[src=x], [onerror]").count() && !await page.evaluate(() => window.intruso), "los nombres no generan etiquetas ni atributos");
    await p.close();
  });

  await part("Respuesta tardía", async (check) => {
    const late = deferred();
    const p = await open({ answers: answers({
      [route]: ({ url }) => url.searchParams.get("group_id") === live.id ? late.promise : pageOf(url),
    }) }), { page } = p;
    await page.click("#players-body " + groupButton(live.id));
    await p.until(() => p.count(route) === 1);
    await escapeDialog(page);
    await openGroups(p);
    await ready(page, feed);
    await page.locator(feed + " " + groupButton(gone.group_id)).first().click();
    await ready(page, card);
    late.resolve(example[route + "?group_id=" + live.id]);
    await p.until(() => p.calls.filter((c) => c.path.endsWith("group-history")).every((c) => c.done));
    await page.waitForTimeout(80);
    check(await text(page, "#detail-title") === gone.group_name && !(await text(page, card)).includes("Berto") && await page.locator(changes(card)).count() === 4, "la ficha anterior no contamina la actual");
    await p.close();
  });

  await part("G6 al paginar", async (check) => {
    const p = await open({ answers: answers({
      [route]: ({ n, url }) => n === 2 ? { status: 500, body: {} } : pageOf(url, all.items, 5),
    }) }), { page } = p;
    await page.click("#players-body " + groupButton(live.id));
    await page.click("#group-history-more");
    const retry = page.locator(card).getByRole("button", { name: "Reintentar" });
    await retry.waitFor();
    check(await page.locator(changes(card)).count() === 5, "la página anterior sigue visible tras el error");
    await retry.press("Enter");
    await retry.waitFor({ state: "detached" });
    const pages = p.calls.filter((c) => c.path.endsWith("group-history"));
    check(pages.length === 3 && pages[1].search === pages[2].search && await page.locator(changes(card)).count() === 8, "reintenta el mismo cursor en el mismo grupo");
    await p.close();
  });

  for (const width of [1440, 390]) await part("Capturas " + width, async (check) => {
    let mode = "normal";
    const p = await open({ ...shotOptions(width), answers: answers({
      [route]: ({ url }) => mode === "empty" ? { ...all, items: [] } :
        mode === "error" ? { status: 503, body: {} } : pageOf(url),
    }) }), { page } = p;
    const shot = async (label) => p.shot(`${width}-${label}`);
    const theme = (value) => page.locator(`.theme-switch [value="${value}"]`).evaluate((el) => el.click());
    await page.click("#players-body " + playerButton(ANA));
    await page.waitForSelector("#detail " + groupButton(live.id));
    await page.waitForTimeout(160);
    await shot("jugador");
    await escapeDialog(page);
    await openGroups(p);
    await ready(page, feed);
    await shot("grupos");
    await page.fill("#group-query", "Dani");
    await shot("busqueda");
    await theme("light");
    await shot("busqueda-claro");
    await page.press("#group-query", "Escape");
    await page.click("#groups-body " + groupButton(live.id));
    await ready(page, card);
    await page.click("#jump-group-history");
    await shot("historial-vivo-claro");
    await escapeDialog(page);
    await theme("dark");
    const openLive = async () => page.click("#groups-body " + groupButton(live.id));
    await openLive();
    await ready(page, card);
    await shot("grupo-vivo");
    await page.click("#jump-group-history");
    await shot("historial-vivo");
    await escapeDialog(page);
    await page.locator(feed + " " + groupButton(gone.group_id)).first().click();
    await ready(page, card);
    await shot("disuelto");
    await escapeDialog(page);
    for (mode of ["empty", "error"]) {
      await openLive();
      await page.locator(card + " .group-paging").filter({ hasText: mode === "empty" ? /No hay cambios/ : /Reintentar/ }).waitFor();
      await page.click("#jump-group-history");
      await shot(mode === "empty" ? "vacio" : "error");
      await escapeDialog(page);
    }
    await p.tab("incidents");
    await page.locator("#incidents-body").getByText(title, { exact: true }).click();
    await page.waitForSelector("#incident-evidence [data-card]");
    await shot("alerta");
    if (width < 700) {
      await page.locator("#incident-evidence .group-online").scrollIntoViewIfNeeded();
      await shot("alerta-miembros");
      await assertFits(page, check, "#incident-detail");
    }
    await p.close();
  });
});
