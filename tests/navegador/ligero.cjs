// R7: un refresco no repinta lo que no está a la vista, y al abrirlo sale lo último. Cuenta los elementos que se crean o se quitan, no los textos.
"use strict";
const { bench } = require("./banco.cjs");
const estado = (label) => ({ recorded, n }) => ({ ...recorded, players: recorded.players.map((p, i) => ({ ...p, name: `Jugador ${i} ${label(n)}`, dayz_name: `Jugador ${i} ${label(n)}`, online_since: null })),
  groups: recorded.groups.map((g, i) => ({ ...g, name: `Grupo ${i} ${label(n)}` })) });
const mapa = (label) => ({ recorded, n }) => ({ ...recorded, players: recorded.players.map((p, i) => ({ ...p, name: `Jugador ${i} ${label(n)}` })) });
const respuestas = (label) => ({ "GET /api/servers/nexo-1/state": estado(label), "GET /api/servers/nexo-1/map": mapa(label) });

// Vigila varios sitios y devuelve cuántos elementos se han cambiado en cada uno desde la última lectura.
const vigila = (p, ids) => p.page.evaluate((list) => {
  window.__cambios = {};
  for (const id of list) {
    const node = document.getElementById(id);
    if (!node) throw new Error("no está #" + id);
    window.__cambios[id] = 0;
    new MutationObserver((records) => { for (const r of records) window.__cambios[id] += [...r.addedNodes, ...r.removedNodes].filter((x) => x.nodeType === 1).length; }).observe(node, { childList: true, subtree: true });
  }
}, ids);
const lee = (p) => p.page.evaluate(() => { const out = { ...window.__cambios }; for (const id in window.__cambios) window.__cambios[id] = 0; return out; });
const refresca = async (p, rounds = 2) => {
  for (let i = 0; i < rounds; i++) {
    const n = p.count("GET /api/servers/nexo-1/state");
    await p.page.evaluate(() => document.getElementById("refresh").click());
    await p.until(() => p.count("GET /api/servers/nexo-1/state") > n);
    await p.advance(400, 100);
  }
};
const abre = async (open, label, tab) => {
  const p = await open({ clock: true, answers: respuestas(label) });
  await p.page.waitForSelector("#players-body [data-player]", { state: "attached" });
  await p.tab(tab);
  await p.advance(1500, 300);
  return p;
};

bench("R7", async ({ open, part }) => {
  await part("R7 oculto", async (check) => {
    const p = await abre(open, (n) => "v" + n, "map");
    await p.page.waitForSelector("#markers button", { state: "attached" });
    await vigila(p, ["players-body", "groups-body"]);
    await refresca(p);
    const seen = await lee(p), last = p.count("GET /api/servers/nexo-1/state");
    for (const id of ["players-body", "groups-body"]) check(seen[id] === 0, `con el mapa abierto, dos refrescos cambian ${seen[id]} elementos de #${id}; no se ve, así que tenían que ser 0`);
    for (const [tab, body, text] of [["players", "players-body", "Jugador 0 v"], ["groups", "groups-body", "Grupo 0 v"]]) {
      await p.tab(tab);
      const shown = await p.page.locator("#" + body).innerText(), found = Number(shown.match(new RegExp(text + "(\\d+)"))?.[1]);
      check(found >= last, `al abrir ${tab} se tiene que ver lo último (v${last}) y se ve «v${found}»`);
    }
    await p.close();
  });
  await part("R7 igual", async (check) => {
    for (const [tab, ids] of [["players", ["players-body"]], ["groups", ["groups-body"]], ["map", ["markers", "map-player-list"]]]) {
      const p = await abre(open, () => "fijo", tab);
      if (tab === "map") await p.page.evaluate(() => document.getElementById("map-side-tab-players").click());
      await p.advance(300, 100);
      await vigila(p, ids);
      await refresca(p);
      const seen = await lee(p);
      for (const id of ids) check(seen[id] === 0, `con los mismos datos, dos refrescos cambian ${seen[id]} elementos de #${id}; tenían que ser 0`);
      await p.close();
    }
  });
  // Lo que sí se ve se tiene que poner al día.
  await part("R7 a la vista", async (check) => {
    const p = await abre(open, (n) => "v" + n, "players");
    await refresca(p, 1);
    const last = p.count("GET /api/servers/nexo-1/state"), shown = await p.page.locator("#players-body").innerText();
    check(shown.includes("Jugador 0 v" + last), "con Jugadores abierto, el refresco no enseña el último nombre");
    await p.close();
  });
});
