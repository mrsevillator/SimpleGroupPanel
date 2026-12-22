// Las respuestas se controlan desde el banco. Solo el reloj de la página se adelanta.
"use strict";
const { bench, HANG, DOWN, deferred, ANA, BERTO, copy } = require("./banco.cjs");
const me = "GET /api/me", servers = "GET /api/servers", base = servers + "/nexo-1/";
const state = base + "state", map = base + "map", localState = "GET /api/state", localMap = "GET /api/map";
const perms = ["players.view", "map.view"];
const fail = status => ({ status, body: { detail: "Error de prueba " + status } });
const text = (p, selector) => p.page.locator(selector).textContent();
const click = (p, selector) => p.page.locator(selector).evaluate(node => node.click());
const idle = p => p.page.waitForSelector("#refresh[aria-busy]", { state: "detached" });
const ready = async p => {
  await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
  await idle(p);
  return p;
};
async function showMap(p) {
  await p.tab("map");
  await p.page.waitForSelector("#markers .player", { state: "visible" });
  await click(p, "#map-side-tab-players");
}
const wake = p => p.page.evaluate(() => window.dispatchEvent(new Event("online")));
async function refresh(p) {
  await wake(p);
  await idle(p);
  await p.page.waitForSelector("#tab-map[aria-busy]", { state: "detached" });
}

bench("REFRESCO", async ({ open, part, recorded }) => {
  function photo(name = "Ana") {
    const data = copy(recorded[state].body);
    data.health.online_source = "slplayers";
    Object.assign(data.players[0], { uid: "ana", name, dayz_name: name, alive: true, online: true, live_position: [6123, 8234, 117] });
    Object.assign(data.players[1], { uid: "berto", online: false, online_since: null, live_position: null });
    data.players[1].last_event.position = [10734, 5240, 256];
    return data;
  }
  function points() {
    const data = copy(recorded[map].body);
    Object.assign(data.players[0], { uid: "ana", name: "Ana", x: 6123, z: 8234, online: true, live: true, age_seconds: 91 });
    Object.assign(data.players[1], { uid: "berto", name: "Berto", x: 10734, z: 5240, online: false, live: false, age_seconds: 37, steam64: BERTO });
    return data;
  }
  const panel = (answers = {}, options = {}) => open({ clock: true, perms, answers: { [state]: photo(), [map]: points(), ...answers }, ...options }).then(ready);

  for (const route of [me, servers, state, map]) await part("R1 " + route, async check => {
    let stuck = false;
    const p = await panel({
      [route]: ({ n, recorded }) => {
        if (n === 2) { stuck = true; return HANG; }
        if (route === servers && n > 2) recorded.servers[0].name = "Recuperado";
        if (route === state) return photo(n > 2 ? "Recuperada" : "Ana");
        if (route === map) {
          const data = points();
          if (n > 2) data.players[0].x = 7123;
          return data;
        }
        if (route === me && n > 2) recorded.name = "Recuperada";
        return recorded;
      },
    });
    if (route === map) await showMap(p);
    await p.page.evaluate(path => {
      const original = window.fetch;
      window.fetch = (url, options) => {
        if (url === path) {
          window.fetch = original;
          const started = performance.now();
          options.signal?.addEventListener("abort", () => { window.cutoff = performance.now() - started; });
        }
        return original(url, options);
      };
    }, route.slice(4));
    if (route === servers) await p.advance(5500);
    else await wake(p);
    check(await p.until(() => stuck), "no se llegó a la petición colgada");
    await p.advance(26000);
    const cutoff = await p.page.evaluate(() => window.cutoff);
    if (route === map) check(cutoff >= 14000 && cutoff < 17000, "el siguiente sondeo no sustituye al mapa colgado: " + cutoff);
    else check(Math.abs(cutoff - 20000) < 100, "no cancela a los 20 segundos");
    check(await p.until(() => p.count(route) >= 3), "no reintenta en el siguiente sondeo");
    const selector = route === map ? "#map-player-list" : route === me ? "#account-name" : route === servers ? "#server-list" : "#players-body";
    check(await p.until(async () => (await text(p, selector)).includes(route === map ? "7123" : route === servers ? "Recuperado" : "Recuperada")), "no llega la respuesta nueva");
    await p.close();
  });

  await part("R1 cuerpo, señales y órdenes", async check => {
    const deferredOrder = deferred();
    const p = await panel({
      "GET /api/me/sessions": HANG,
      "POST /api/session/touch": () => deferredOrder.promise,
      ["PUT /api/players/" + ANA + "/notes"]: () => deferredOrder.promise,
      ["DELETE /api/me/alts/" + BERTO]: () => deferredOrder.promise,
    });
    await p.page.evaluate(([ana, berto]) => {
      const fetchOriginal = window.fetch;
      window.results = {};
      window.fetch = async (path, opts) => {
        if (path === "/api/state") return { ok: true, status: 200, json: () => new Promise((resolve, reject) => {
          opts.signal.addEventListener("abort", () => reject(opts.signal.reason));
        }) };
        return fetchOriginal(path, opts);
      };
      const save = key => error => { results[key] = error.message; };
      request("/api/state").catch(save("body"));
      request("/api/me/sessions").catch(save("normal"));
      const control = new AbortController();
      request("/api/me/sessions", undefined, "GET", control.signal).catch(save("own"));
      for (const [verb, url] of [["POST", "/api/session/touch"], ["PUT", "/api/players/" + ana + "/notes"], ["DELETE", "/api/me/alts/" + berto]]) {
        request(url, {}, verb).then(() => { results[verb] = "ok"; }, save(verb));
      }
    }, [ANA, BERTO]);
    await p.advance(18500);
    check(await p.page.evaluate(() => !results.body), "corta el cuerpo antes de 20 s");
    await p.advance(3000);
    check(await p.page.evaluate(() => /tardó|tiempo|espera/i.test(results.body) && !/signal/i.test(results.body)), "el cuerpo no tiene un límite comprensible");
    await p.advance(20500);
    check(await p.page.evaluate(() => !results.normal), "corta los demás GET antes de 45 s");
    await p.advance(5000);
    check(await p.page.evaluate(() => !!results.normal && !results.own && !results.POST && !results.PUT && !results.DELETE), "señal o plazos incorrectos");
    deferredOrder.resolve({ ok: true, notes: "", alias: "", twitch: "" });
    check(await p.until(() => p.page.evaluate(() => ["POST", "PUT", "DELETE"].every(k => results[k] === "ok"))), "alguna orden no llegó a completarse");
    await p.close();
  });

  await part("R2", async check => {
    const p = await panel();
    await showMap(p);
    for (const event of ["visibilitychange", "online"]) {
      const before = [p.count(state), p.count(map)];
      if (event === "visibilitychange") {
        await p.page.evaluate(() => {
          Object.defineProperty(document, "hidden", { configurable: true, value: true });
          document.dispatchEvent(new Event("visibilitychange"));
        });
        await p.page.waitForTimeout(80);
        check(p.count(state) === before[0] && p.count(map) === before[1], "refresca al ocultarse");
        await p.page.evaluate(() => {
          delete document.hidden;
          document.dispatchEvent(new Event("visibilitychange"));
        });
      } else await wake(p);
      check(await p.until(() => p.count(state) > before[0] && p.count(map) > before[1], 950), "no reacciona en menos de 1 s a " + event);
      await idle(p);
    }
    await p.close();
  });

  await part("R3", async check => {
    let version = 0, slow = false;
    const hold = deferred();
    const p = await panel({
      [servers]: ({ n, recorded }) => {
        recorded.servers[1].last_snapshot_at = String(n);
        recorded.servers[0].last_snapshot_at = "2026-12-22T10:00:" + ["00", "10", "20"][version] + "Z";
        return recorded;
      },
      [state]: () => slow ? hold.promise : photo(),
    });
    await showMap(p);
    await p.advance(5500);
    check(p.count(state) === 1 && p.count(map) === 1, "refresca por otro servidor");
    for (version = 1; version <= 2; version++) {
      const before = p.count(servers);
      await p.advance(5000);
      check(p.count(servers) === before + 1 && await p.until(() => p.count(state) === version + 1 && p.count(map) === version + 1, 900), "no sigue la foto " + version);
      await idle(p);
      await p.advance(5000);
      check(p.count(state) === version + 1 && p.count(map) === version + 1, "refresco adicional por reloj");
    }
    version = 2;
    await p.advance(10500);
    check(await p.until(() => p.count(state) === 4 && p.count(map) === 4), "no recupera la cadencia de 15 s");
    await idle(p);
    slow = true;
    await wake(p);
    check(await p.until(() => p.count(state) === 5), "no se retuvo /state");
    await wake(p);
    await wake(p);
    await p.advance(1500);
    check(p.count(state) === 5, "dos /state simultáneos");
    slow = false;
    hold.resolve(photo());
    await idle(p);
    check(p.count(state) === 6, "no agrupa los avisos pendientes en un refresco");
    await p.close();
  });

  await part("R4 fallos y recuperación", async check => {
    let badState, badMap;
    const p = await panel({ [state]: () => badState || photo(), [map]: () => badMap || points() });
    await showMap(p);
    badState = DOWN;
    badMap = fail(503);
    await p.advance(5200);
    await refresh(p);
    const warnings = async () => Promise.all(["#state-error", "#map-status"].map(s => text(p, s)));
    const first = await warnings();
    check(first.every(t => /no se pudieron actualizar.*hace [45] s/i.test(t)), "no avisa con la antigüedad de cada lectura " + first);
    await p.advance(3300);
    const later = await warnings();
    check(later.every((t, i) => t !== first[i] && /hace [789] s/.test(t)), "el aviso no avanza solo");
    check(await p.page.locator("#markers .player").count() === 2, "pierde marcadores tras un 503");
    await p.tab("players");
    check((await text(p, "#players-body")).includes("Ana"), "pierde jugadores tras un fallo de red");
    badState = badMap = null;
    await p.tab("map");
    await refresh(p);
    check(await p.until(() => p.page.evaluate(() => ["state-error", "map-status"].every(id => document.getElementById(id).hidden))), "sigue avisando al recuperarse");
    badState = fail(500);
    badMap = DOWN;
    await p.advance(55000);
    check(await p.page.locator("#markers .player").count() === 2, "caduca el mapa antes de tiempo");
    await p.tab("players");
    check((await text(p, "#players-body")).includes("Ana"), "caduca /state antes de tiempo");
    await p.advance(7000);
    check((await text(p, "#players-body")).includes("No se pudo cargar el directorio."), "conserva el directorio más de 60 s");
    check(await p.page.locator("#markers .player").count() === 0, "conserva marcadores más de 60 s");
    await p.close();
  });

  await part("R4 sesión caducada", async check => {
    const p = await panel({ [state]: ({ n }) => n === 1 ? photo() : fail(401) });
    await wake(p);
    check(await p.until(() => p.page.url().endsWith("/login#sesion-caducada")), "el 401 no sale del panel");
    await p.close();
  });

  await part("R4 descarga interrumpida", async check => {
    const p = await panel();
    await p.page.evaluate(() => {
      const original = window.fetch;
      window.fetch = (url, opts) => url.endsWith("/state") ?
        new Response(new ReadableStream({ start(c) { c.error(new TypeError("red interrumpida")); } })) : original(url, opts);
    });
    await refresh(p);
    check((await text(p, "#players-body")).includes("Ana") && /hace/.test(await text(p, "#state-error")), "borra la foto al cortarse el cuerpo tras un 200");
    await p.close();
  });

  for (const status of [403, 404]) await part("R4 " + status, async check => {
    const p = await panel({ [state]: ({ n }) => n === 1 ? photo() : fail(status), [map]: ({ n }) => n === 1 ? points() : fail(status) });
    await showMap(p);
    await refresh(p);
    check(await p.page.locator("#markers .player").count() === 0 && !/hace/.test(await text(p, "#map-status")), "mantiene las posiciones");
    await p.tab("players");
    check((await text(p, "#players-body")).includes("No se pudo cargar el directorio."), "mantiene el directorio");
    await p.close();
  });

  await part("R4 cambio de servidor", async check => {
    const next = servers + "/nexo-2/", hold = deferred();
    const p = await panel({
      [state]: ({ n }) => n === 1 ? photo() : fail(502),
      [map]: ({ n }) => n === 1 ? points() : DOWN,
      [next + "state"]: () => hold.promise, [next + "map"]: fail(503),
      [next + "cftools/info"]: {}, [next + "server-events"]: { events: [] },
    });
    await showMap(p);
    await refresh(p);
    check(/hace/.test(await text(p, "#state-error")) && /hace/.test(await text(p, "#map-status")), "faltan avisos antes de cambiar");
    await click(p, '[data-server="nexo-2"]');
    check(await p.until(() => p.count(next + "state") === 1), "no cambia de servidor");
    check(await p.page.locator("#markers .player").count() === 0 && !(await text(p, "#players-body")).includes("Ana"), "mezcla servidores con una petición en vuelo");
    check(await p.until(async () => !(await text(p, "#state-error")) && !/hace/.test(await text(p, "#map-status"))), "quedan avisos del anterior");
    hold.resolve(fail(500));
    await idle(p);
    await p.tab("players");
    check((await text(p, "#players-body")).includes("No se pudo cargar el directorio."), "reutiliza la foto del anterior");
    await p.close();
  });

  async function card(p, steam) {
    const button = p.page.locator('#players-body [data-card="' + steam + '"]');
    await button.focus();
    await button.press("Enter");
    await p.page.waitForSelector("#detail[open] .profile-xy");
    return button;
  }
  async function closeCard(p, button, check) {
    await p.page.keyboard.press("Escape");
    check(await p.until(() => button.evaluate(node => node === document.activeElement)), "no devuelve el foco al cerrar la ficha");
  }
  const bertoRoutes = Object.fromEntries(["identity", "cftools"].map(name => {
    const path = base + "players/";
    const body = copy(recorded[path + ANA + "/" + name].body);
    Object.assign(body, { steam64: BERTO, name: "Berto", dayz_name: "Berto" });
    return [path + BERTO + "/" + name, body];
  }));
  await part("R5", async check => {
    const p = await panel(bertoRoutes);
    const positions = await p.page.locator('#players-body [data-label="Posición"]').allTextContents();
    check(positions[0].includes("6123, 8234, 117") && positions[1].includes("10734, 5240, 256"), "orden o procedencia de las coordenadas");
    for (const steam of [ANA, BERTO]) {
      const button = await card(p, steam);
      const section = await text(p, "#detail .profile-facts section:last-child");
      check(steam === ANA ? /En vivo.*X 6123.*Z 8234.*117/s.test(section) : /último evento.*X 10\.?734.*Z 5240.*256/is.test(section), "posición incorrecta en la ficha " + section);
      await closeCard(p, button, check);
    }
    await p.close();
  });
  await part("R6", async check => {
    const p = await panel();
    await showMap(p);
    for (const id of ["ana", "berto"]) {
      const marker = p.page.locator('#markers [data-id="' + id + '"]');
      await marker.focus();
      const labels = [await marker.getAttribute("aria-label"), await text(p, "#map-tip"), await text(p, '#map-player-list [data-marker="player:' + id + '"]')];
      check(labels.every(s => id === "ana" ? /En vivo/.test(s) && !/hace|Último registro/.test(s) : /hace 37 s/.test(s) && !/En vivo/.test(s)), "marcador, etiqueta o lista de " + id + " " + labels);
    }
    check(!/última posición ADM/i.test(await text(p, "#tab-map")), "nota antigua de las capas");
    await p.close();
  });

  await part("R7", async check => {
    let version = "uno";
    const p = await panel({ [state]: () => {
      const data = photo("Ana " + version);
      data.groups[0].name = "Grupo " + version;
      return data;
    } });
    const observe = (...selectors) => p.page.evaluate(selectors => {
      window.changes = [];
      window.observer?.disconnect();
      window.observer = new MutationObserver(list => changes.push(...list.map(r => r.target.nodeName)));
      for (const s of selectors) observer.observe(document.querySelector(s), { childList: true, subtree: true, attributes: true, characterData: true });
    }, selectors);
    const quiet = () => p.page.evaluate(() => !changes.length);
    await p.tab("groups");
    await showMap(p);
    await p.advance(300);
    await observe("#players-body", "#groups-body", "#markers", "#map-player-list");
    await refresh(p);
    check(await quiet(), "reescribe las tablas o los marcadores con datos idénticos");
    version = "dos";
    await refresh(p);
    check(await quiet(), "reescribe las tablas ocultas al cambiar /state");
    await p.tab("groups");
    check((await text(p, "#groups-body")).includes("Grupo dos"), "abre Grupos desactualizado");
    await observe("#groups-body", "#players-body");
    await refresh(p);
    check(await quiet(), "reescribe Grupos sin cambios");
    version = "tres";
    await refresh(p);
    check((await text(p, "#groups-body")).includes("Grupo tres") && !(await text(p, "#players-body")).includes("Ana tres"), "no aísla Grupos de Jugadores");
    await p.tab("players");
    check((await text(p, "#players-body")).includes("Ana tres"), "abre Jugadores desactualizado");
    await observe("#groups-body", "#players-body");
    await refresh(p);
    check(await quiet(), "reescribe Jugadores sin cambios");
    await p.close();
  });

  await part("Versiones anteriores y permisos", async check => {
    const p = await panel({ [state]: recorded[state].body, [map]: recorded[map].body });
    check((await text(p, "#players-body")).includes("4319, 4915, 267"), "pierde la posición sin live_position");
    const button = await card(p, ANA);
    check((await text(p, "#detail")).includes("Posición del último evento"), "falta el origen de la posición antigua");
    await closeCard(p, button, check);
    await showMap(p);
    check(!/En vivo/.test(await text(p, "#map-player-list")), "deduce live sin esa clave");
    await p.close();
    const data = photo('<img src=x onerror="alert(1)">');
    for (const player of data.players) { delete player.live_position; delete player.last_event.position; }
    const limited = await panel({ [state]: data }, { perms: ["players.view"] });
    await refresh(limited);
    check(!limited.count(map) && !await limited.page.locator("#nav-map").count(), "mapa sin permiso");
    check(!(await limited.page.locator("#players-body img").count()) && (await text(limited, "#players-body")).includes("<img"), "nombre sin escapar");
    await limited.close();
  });

  await part("Panel local", async check => {
    let bad = false;
    const p = await panel({
      [servers]: fail(404), [localState]: () => bad ? DOWN : photo(), [localMap]: () => bad ? fail(500) : points(),
      "GET /api/server-events": { events: [] },
      ["GET /api/players/" + ANA + "/card"]: { steam64: ANA, name: "Ana", actions: [], online: true },
    });
    check((await text(p, "#players-body")).includes("6123, 8234, 117"), "falta la posición local");
    const button = await card(p, ANA);
    check(/En vivo.*X 6123.*Z 8234/s.test(await text(p, "#detail")), "ficha local sin posición en vivo");
    await closeCard(p, button, check);
    await showMap(p);
    bad = true;
    await refresh(p);
    check(p.count(localState) === 2 && p.count(localMap) === 2 && p.count(servers) === 1, "sondeo local incorrecto");
    check(/hace/.test(await text(p, "#state-error")) && /hace/.test(await text(p, "#map-status")) && /En vivo/.test(await text(p, "#map-player-list")), "no conserva el mapa o el directorio local");
    await p.close();
  });

  for (const width of [1440, 390, 360]) await part("Presentación " + width, async check => {
    let bad = false;
    const mobile = width < 500;
    const p = await panel({ ...bertoRoutes, [state]: () => bad ? DOWN : photo(), [map]: () => bad ? fail(503) : points() },
      { width, height: mobile ? 844 : 1000, touch: mobile });
    const shot = async label => {
      check(await p.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "desborda " + label);
      if (width !== 360) await p.shot(width + "-" + label);
    };
    const scroll = selector => p.page.locator(selector).evaluate(node => node.scrollIntoView({ block: "center" }));
    if (mobile) await scroll("#players-body");
    await shot("jugadores");
    for (const steam of [ANA, BERTO]) {
      const button = await card(p, steam);
      await shot(steam === ANA ? "ficha-vivo" : "ficha-evento");
      await closeCard(p, button, check);
    }
    await showMap(p);
    if (mobile) await scroll("#map-stage");
    for (const id of ["ana", "berto"]) {
      await p.page.locator('#markers [data-id="' + id + '"]').evaluate(node => node.focus({ preventScroll: true }));
      await shot("mapa-" + id);
    }
    await p.page.keyboard.press("Escape");
    if (mobile) {
      await scroll("#map-player-list");
      check(await p.page.locator("#map-player-list").evaluate(list => list.clientHeight >= list.firstElementChild.offsetHeight &&
        [...list.querySelectorAll(".map-player-meta")].every(meta => meta.scrollWidth <= meta.clientWidth)), "lista lateral oculta o cortada");
      await shot("lateral");
    }
    bad = true;
    await p.advance(6500);
    await refresh(p);
    if (mobile) await scroll("#map-stage");
    await shot("mapa-aviso");
    await p.tab("players");
    await shot("jugadores-aviso");
    await click(p, 'input[name="theme"][value="light"]');
    await shot("jugadores-claro");
    await p.close();
  });
});
