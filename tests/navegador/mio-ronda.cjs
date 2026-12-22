"use strict";
const { bench, copy, ANA, HANG } = require("./banco.cjs");
const groups = require("./grupos-ejemplo.json");
const base = "GET /api/servers/nexo-1/", route = base + "group-history", group = groups.groups[0];

bench("RONDA COMPLEMENTARIA", async ({ open, part, recorded }) => {
  const map = copy(recorded[base + "map"].body);
  map.players = group.members.map((m, i) => ({ ...map.players[0], ...m, uid: "miembro-" + i, group_id: group.id,
    live: m.online, age_seconds: 300, x: 4300 + i * 340, z: 7840 + i % 3 * 400 }));
  map.flags = [{ ...map.flags[0], group_id: group.id, name: group.name, tier: group.tier, x: 4500, z: 8200 }];
  const answers = {
    [base + "state"]: ({ recorded: s }) => {
      s.groups = copy(groups.groups);
      s.counts.groups = s.groups.length;
      s.health.online_source = "slplayers";
      Object.assign(s.players[0], { name: "Ana", dayz_name: "Ana", group_id: group.id, group_name: group.name,
        role: "member", online: true, alive: true, dead: false, live_position: [4300, 7840, 300] });
      return s;
    },
    [base + "map"]: map,
    [route]: ({ url }) => {
      const id = url.searchParams.get("group_id"), log = copy(groups[route]);
      if (id) log.items = log.items.filter(e => e.group_id === id);
      return log;
    },
  };
  async function ready(width, height, overrides = {}) {
    const p = await open({ width, height, touch: width <= 850, answers: { ...answers, ...overrides } });
    await p.page.waitForSelector("#players-body [data-card]");
    await p.page.evaluate(() => document.fonts.ready);
    return p;
  }
  async function groupCard(p) {
    await p.tab("groups");
    await p.page.locator("#groups-body [data-group-card]").first().click();
    await p.page.waitForSelector("#group-history [data-event-id]");
  }
  const light = p => p.page.evaluate(() => document.querySelector('.theme-switch [value="light"]').click());
  const fits = p => p.page.evaluate(() => [...document.querySelectorAll("html, dialog[open], .view:not([hidden])")]
    .every(node => node.scrollWidth <= node.clientWidth + 1));

  await part("Respuesta tardía", async check => {
    const p = await ready(1440, 960);
    await p.tab("map");
    await p.page.waitForSelector("#markers .player");
    // Simula un transporte que entrega la respuesta incluso después de abortar.
    await p.page.evaluate(() => {
      const fetchPage = window.fetch, stringify = JSON.stringify;
      window.pending = {};
      window.serialized = { state: 0, map: 0 };
      JSON.stringify = function (data, ...rest) {
        if (data?.players && data?.groups) serialized.state++;
        if (data?.players && data?.flags) serialized.map++;
        return stringify(data, ...rest);
      };
      window.fetch = (url, opts) => {
        const key = url.split("/").pop();
        if (!["state", "map"].includes(key) || pending[key]) return fetchPage(url, opts);
        return new Promise(resolve => {
          pending[key] = { signal: opts.signal, release: () => resolve(new Response("{}", { status: 403 })) };
        });
      };
      document.querySelector("#refresh").click();
    });
    await p.page.waitForFunction(() => pending.state && pending.map);
    await p.page.locator("#refresh").click();
    await p.page.waitForFunction(() => !document.querySelector("#tab-map[aria-busy], #refresh[aria-busy]"));
    const measured = await p.page.evaluate(() => {
      for (const read of Object.values(pending)) read.release();
      return { aborted: Object.values(pending).every(read => read.signal.aborted), ...serialized };
    });
    check(measured.aborted && measured.state === 1 && measured.map === 1, "cancelación y serializaciones " + JSON.stringify(measured));
    await p.page.waitForTimeout(100);
    check(await p.page.locator("#state-error").isHidden() && await p.page.locator("#map-status").isHidden() &&
      await p.page.locator("#markers .player").count() === group.members.length, "el 403 tardío sustituyó la respuesta más reciente");
    await p.close();
  });
  await part("Lecturas", async check => {
    const p = await open({ clock: true, answers: { ...answers, [base + "map"]: HANG } });
    await p.page.waitForSelector("#players-body [data-card]");
    await p.page.evaluate(() => {
      const original = window.fetch;
      window.reads = { active: 0, peak: 0, aborted: 0 };
      window.fetch = (path, opts) => {
        if (!path.endsWith("/map")) return original(path, opts);
        reads.peak = Math.max(reads.peak, ++reads.active);
        opts.signal.addEventListener("abort", () => reads.aborted++, { once: true });
        return original(path, opts).finally(() => reads.active--);
      };
    });
    await p.tab("map");
    await p.advance(17000);
    check(p.count(base + "map") === 2, "falta la nueva lectura del mapa");
    await p.tab("players");
    const result = await p.page.evaluate(() => window.reads);
    check(result.peak === 1 && result.active === 0 && result.aborted === 2, "cancelación o solape del mapa " + JSON.stringify(result));
    await p.close();
  });
  await part("Plazo del mapa", async check => {
    // Sin un reemplazo a los 15 s, el plazo de la propia lectura sigue vigente.
    const p = await open({ clock: true, answers: { ...answers, [base + "map"]: HANG,
      "GET /api/me": ({ n, recorded }) => n === 1 ? recorded : HANG } });
    await p.page.waitForSelector("#players-body [data-card]");
    await p.tab("map");
    await p.until(() => p.count(base + "map") === 1);
    await p.advance(19000);
    check(await p.page.locator("#tab-map").getAttribute("aria-busy") === "true", "se cortó antes de tiempo");
    await p.advance(2000);
    check(!await p.page.locator("#tab-map").getAttribute("aria-busy") &&
      /tardó demasiado/.test(await p.page.locator("#map-status").innerText()), "el mapa perdió el límite de 20 s");
    await p.close();
  });
  await part("Bandera", async check => {
    const p = await ready(390, 844, { [base + "map"]: { ...map, players: [] } });
    await p.tab("map");
    await p.page.waitForSelector(".marker.flag");
    await p.page.evaluate(() => document.querySelector('[data-layer="flags"]').click());
    await groupCard(p);
    await p.page.locator("#detail [data-map-group]").tap();
    await p.page.waitForFunction(() => {
      const flag = document.querySelector(".marker.flag").getBoundingClientRect();
      const stage = document.querySelector("#map-stage").getBoundingClientRect();
      return flag.width && Math.abs(flag.left + flag.width / 2 - stage.left - stage.width / 2) < 2 &&
        Math.abs(flag.top + flag.height / 2 - stage.top - stage.height / 2) < 2;
    });
    check(await p.page.locator("#map-player-query").inputValue() === group.name, "el buscador pierde el grupo sin posiciones");
    await p.close();
  });
  for (const [width, height] of [[360, 800], [768, 1024], [1440, 960], [640, 360]]) {
    await part(String(width), async check => {
      const p = await ready(width, height), { page } = p;
      const shot = async name => {
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
        check(await fits(p), "desborda " + name);
        await p.shot(width + "-" + name);
      };
      check(!/cada\s+\d/i.test(await page.locator("#poll-label").textContent()), "intervalo fijo en el pie");
      if (width <= 850) {
        const status = await page.locator("#server-toggle").evaluate(el => ({
          edge: parseFloat(getComputedStyle(el).borderTopWidth), arrow: el.querySelector("[data-icon]").getBoundingClientRect().width
        }));
        check(status.edge && status.arrow, "falta el borde o la flecha");
        check((await page.locator("#server-select").boundingBox()).width <= 250, "selector demasiado ancho");
      }
      if (width !== 640) await shot("cabecera");
      if (width === 360) {
        await groupCard(p);
        const expires = page.locator("#detail-overview .facts time[datetime][title]");
        check(Date.parse(await expires.getAttribute("datetime")) === group.flag_expires_at * 1000, "caducidad de la bandera incorrecta");
        await shot("grupo");
        await page.locator("#group-history .group-kind").selectOption("flag");
        const kinds = await page.locator("#group-history [data-kind]").evaluateAll(rows => rows.map(row => row.dataset.kind));
        check(kinds.length && kinds.every(k => ["created", "dissolved", "flag_raised", "flag_lowered", "tier"].includes(k)), "filtro de la ficha " + kinds);
        const member = page.locator('#detail .member-list [data-card="' + ANA + '"]');
        await member.tap();
        await page.waitForSelector("#detail-back");
        await shot("volver");
        await page.locator("#detail-back").press("Enter");
        check(await member.evaluate(el => el === document.activeElement), "no devuelve el foco al miembro");
        check(await page.locator("#group-history .group-kind").inputValue() === "flag", "se pierde el filtro al volver");
        await page.locator("#detail-close").tap();
        await light(p);
        await page.evaluate(() => scrollTo(0, 0));
        await shot("grupos-claro");
      }
      if (width === 768) {
        await p.tab("groups");
        await page.locator("#groups-history .group-kind").selectOption("members");
        await page.waitForSelector("#groups-history [data-event-id]");
        await page.locator("#groups-history").evaluate(node => node.scrollIntoView({ block: "start" }));
        await shot("historial-filtrado");
        await light(p);
        await shot("historial-filtrado-claro");
      }
      if (width === 1440) {
        await groupCard(p);
        await page.locator("#detail [data-map-group]").click();
        await page.waitForSelector("#markers .player");
        await shot("mapa-grupo");
        await light(p);
        await shot("mapa-grupo-claro");
      }
      if (width === 640) {
        const tab = page.locator('#mobile-nav [data-view="map"]');
        await tab.tap();
        await page.waitForSelector("#markers .player");
        const outline = () => page.locator("#tab-map h1").evaluate(h => getComputedStyle(h).outlineStyle);
        check(await outline() === "none", "recuadro al tocar");
        await shot("horizontal");
        await page.locator('#mobile-nav [data-view="players"]').click();
        await tab.click();
        check(await outline() === "none", "recuadro con ratón");
        await page.locator('#mobile-nav [data-view="players"]').press("Enter");
        await tab.press("Enter");
        check(await outline() !== "none", "foco invisible con teclado");
      }
      await p.close();
    });
  }
});
