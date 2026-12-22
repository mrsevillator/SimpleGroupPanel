// Prueba del contrato «1. Refresco» (CONTRATOS.md): R1 a R6.
// Comprueba lo que ve y hace una persona: textos, lo que está a la vista, coordenadas, peticiones a la API
// y que un nombre con HTML se lea tal cual sin ejecutarse.
"use strict";
const { bench, HANG, DOWN, deferred, ANA, BERTO, CARLA, copy } = require("./banco.cjs");

const S1 = "GET /api/servers/nexo-1/state", M1 = "GET /api/servers/nexo-1/map";
const S2 = "GET /api/servers/nexo-2/state";
const SV = "GET /api/servers", ME = "GET /api/me";
// Nombre con HTML: se tiene que leer tal cual y no ejecutarse.
const XSS = '<img src=x onerror="window.__xss=1">';
const CUARTO = "76561190000000004";
const dormir = (ms) => new Promise((listo) => setTimeout(listo, ms));

// Adelanta el reloj de la página en pasos hasta que se cumpla `test`. Devuelve los ms de reloj gastados, o -1.
async function esperar(p, test, max = 1000, paso = 50) {
  let gastado = 0;
  for (;;) {
    if (await test()) return gastado;
    if (gastado >= max) return -1;
    await p.page.clock.runFor(paso);
    await p.page.waitForTimeout(15);
    gastado += paso;
  }
}

// Texto visible de un elemento (null si no está en el documento).
const texto = (p, sel) => p.page.evaluate((s) => {
  const n = document.querySelector(s);
  return n ? (n.innerText || n.textContent || "").replace(/\s+/g, " ").trim() : null;
}, sel);

// ¿Está en el documento, sin hidden, con tamaño y sin display:none / visibility:hidden?
const aLaVista = (p, sel) => p.page.evaluate((s) => {
  const n = document.querySelector(s);
  if (!n) return false;
  for (let e = n; e; e = e.parentElement) {
    if (e.hidden || getComputedStyle(e).display === "none") return false;
  }
  const st = getComputedStyle(n), r = n.getBoundingClientRect();
  return st.visibility !== "hidden" && r.width > 0 && r.height > 0;
}, sel);

const numeros = (t) => (String(t).match(/\d+/g) || []);
const tieneNumero = (t, n) => numeros(t).includes(String(n));

bench("REFRESCO", async ({ open, check, part, recorded }) => {
  // --- Datos de prueba con la forma de api.json -------------------------------------------
  const base = { state: recorded[S1].body, map: recorded[M1].body,
    incidents: recorded["GET /api/servers/nexo-1/incidents?state=open&limit=200"].body };

  // Jugador del directorio. `conLive: false` deja el jugador sin la clave live_position (central viejo).
  function jugador(steam64, name, opciones = {}) {
    const { event = [100, 200, 10], conLive = false, live = null, ...resto } = opciones;
    const p = {
      uid: "uid-" + steam64, steam64, name, group_id: "", group_name: "", role: "member", join_uptime_ms: 1000,
      alive: 1, in_players_db: true, adm_name: name, online: false, online_since: null, position: event,
      last_event: { kind: "disconnected", at: "2026-12-22T09:45:00Z", text: "has been disconnected", position: event },
      dead: false, dayz_name: name, steam_name: name, avatar_url: "",
      notes: { notes: "", twitch: "", alias: "", updated_at: null, updated_by: null }, can_edit_notes: false,
    };
    if (conLive) p.live_position = live;
    return { ...p, ...resto };
  }
  function estado(players, extra = {}) {
    const s = copy(base.state);
    s.players = players;
    s.counts = { ...s.counts, players: players.length, online: players.filter((p) => p.online).length };
    return { ...s, ...extra };
  }
  // Jugador del mapa. `conLive: false` deja al jugador sin la clave live (central viejo).
  function enMapa(uid, name, opciones = {}) {
    const { steam64 = null, x = 4000, z = 5000, age_seconds = 30, online = false, conLive = false, live = false } = opciones;
    const p = { uid, steam64, name, x, z, event: "disconnected", age_seconds, online, group_id: null };
    if (conLive) p.live = live;
    return p;
  }
  function mapa(players, extra = {}) {
    const m = copy(base.map);
    m.players = players;
    return { ...m, ...extra };
  }
  const cambiarServidores = (servidores, cambios) => ({ ...servidores, servers: servidores.servers.map((s) => ({ ...s, ...cambios(s) })) });

  // ===========================================================================================
  // R1. Una petición colgada no para el panel: a los 45 s como mucho vuelve a pedir lo mismo y
  //     enseña lo nuevo. Las órdenes (POST/PUT/DELETE) no se cortan aunque tarden 60 s.
  // ===========================================================================================
  await part("R1", async (check) => {
    const uno = estado([jugador(ANA, "Ana Primera", { event: [111, 222, 3] })]);
    const dos = estado([jugador(ANA, "Ana Segunda", { event: [333, 444, 5] })]);
    const orden = "POST /api/incidents/" + base.incidents.incidents[0].id + "/close";

    // a) /state cuelga una vez (n=2) y las siguientes traen otro nombre de jugador.
    const stColgado = open({ clock: true, answers: { [S1]: ({ n }) => (n === 1 ? uno : n === 2 ? HANG : dos) } });
    // b) /api/me cuelga una vez (n=2) y las siguientes traen otra cuenta.
    const meColgado = open({ clock: true, answers: {
      [ME]: ({ n, recorded: guardado }) => (n === 1 ? guardado : n === 2 ? HANG : { ...guardado, name: "Cuenta Nueva" }),
    } });
    // c) /api/servers cuelga una vez (n=2) y las siguientes traen el servidor con otro estado.
    const svColgado = open({ clock: true, answers: {
      [SV]: ({ n, recorded: guardado }) => (n === 1 ? guardado : n === 2 ? HANG : cambiarServidores(guardado, (s) => ({ status: "agent_down" }))),
    } });
    // d) /map cuelga una vez (n=2), con el mapa abierto; las siguientes traen otro jugador.
    const mapaUno = mapa([enMapa("u1", "Mapa Primero", { steam64: ANA, conLive: true, live: true })]);
    const mapaDos = mapa([enMapa("u1", "Mapa Segundo", { steam64: ANA, conLive: true, live: true })]);
    const mapColgado = open({ clock: true, answers: { [M1]: ({ n }) => (n === 1 ? mapaUno : n === 2 ? HANG : mapaDos) } });

    // a)
    {
      const p = await stColgado;
      await p.until(() => p.page.evaluate(() => document.querySelector("#players-body").textContent.includes("Ana Primera")), 2000);
      await p.advance(45000);
      const n = p.count(S1);
      check(n >= 3, `con /state colgado una vez, a los 45 s se esperaba que lo hubiera vuelto a pedir (${n} peticiones a /state)`);
      const visto = await texto(p, "#players-body");
      check(visto.includes("Ana Segunda"), `con /state colgado una vez, a los 45 s se esperaba ver «Ana Segunda»; se ve «${(visto || "").slice(0, 90)}»`);
      await p.close();
    }
    // b)
    {
      const p = await meColgado;
      // La carga inicial terminada (lista pintada) antes de mover el reloj: si no, se adelantaría a la página.
      await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
      await p.advance(45000);
      const n = p.count(ME);
      check(n >= 3, `con /api/me colgado una vez, a los 45 s se esperaba que lo hubiera vuelto a pedir (${n} peticiones a /api/me)`);
      const cuenta = await texto(p, "#account-name");
      check((cuenta || "").includes("Cuenta Nueva"), `con /api/me colgado una vez, a los 45 s se esperaba ver la cuenta nueva; se ve «${cuenta}»`);
      await p.close();
    }
    // c)
    {
      const p = await svColgado;
      await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
      await p.advance(45000);
      const n = p.count(SV);
      check(n >= 3, `con /api/servers colgado una vez, a los 45 s se esperaba que lo hubiera vuelto a pedir (${n} peticiones a /api/servers)`);
      const actual = (await texto(p, "#server-current")) || "";
      check(actual !== "En línea" && /sin conexión|caído|sin datos|desconocido/i.test(actual),
        `con /api/servers colgado una vez, a los 45 s se esperaba ver el estado nuevo del servidor (agent_down); se ve «${actual}»`);
      await p.close();
    }
    // d)
    {
      const p = await mapColgado;
      await p.tab("map");
      await p.until(() => p.count(M1) >= 1, 1000);
      await p.until(() => p.page.evaluate(() => [...document.querySelectorAll("#markers [aria-label]")].some((b) => (b.getAttribute("aria-label") || "").includes("Mapa Primero"))), 1000);
      await p.advance(45000);
      const n = p.count(M1);
      check(n >= 3, `con /map colgado una vez, a los 45 s se esperaba que lo hubiera vuelto a pedir (${n} peticiones a /map)`);
      const etiquetas = await p.page.evaluate(() => [...document.querySelectorAll("#markers [aria-label]")].map((b) => b.getAttribute("aria-label") || ""));
      check(etiquetas.some((e) => e.includes("Mapa Segundo")), `con /map colgado una vez, a los 45 s se esperaba ver «Mapa Segundo» en los marcadores; hay ${JSON.stringify(etiquetas).slice(0, 160)}`);
      await p.close();
    }
    // e) La orden «Ignorar» tarda 60 s en contestar: no se corta y al contestar se da por hecha.
    {
      const tarde = deferred();
      const incidencia = base.incidents.incidents[0];
      const lista = copy(base.incidents);
      const p = await open({ clock: true, answers: {
        [orden]: () => tarde.promise,
        "GET /api/servers/nexo-1/incidents": () => lista,
      } });
      await p.tab("incidents");
      const boton = `#incidents-body tr[data-incident="${incidencia.id}"] [data-incident-ignore]`;
      await p.page.waitForSelector(boton);
      await p.page.click(boton);
      await p.until(() => p.count(orden) >= 1, 2000);
      check(p.count(orden) === 1, `al pulsar «Ignorar» se esperaba una orden ${orden} (van ${p.count(orden)})`);
      // 60 s de reloj con la orden todavía sin contestar: el panel no puede darla por perdida.
      await p.advance(60000);
      const sigue = await p.page.evaluate((sel) => {
        const b = document.querySelector(sel);
        return b ? { hay: true, ocupado: b.disabled || b.getAttribute("aria-busy") === "true", texto: b.textContent } : { hay: false };
      }, `#incidents-body tr[data-incident="${incidencia.id}"] [data-incident-ignore]`);
      check(p.count(orden) === 1, `la orden «Ignorar» de 60 s no se puede cortar ni repetir; hay ${p.count(orden)} peticiones a ${orden}`);
      check(sigue.hay && sigue.ocupado, `a los 60 s de espera la orden «Ignorar» se esperaba todavía en curso (botón ocupado); hay=${sigue.hay} ocupado=${sigue.ocupado}`);
      // Contesta tarde: la incidencia cerrada desaparece de la bandeja de abiertas.
      lista.incidents = lista.incidents.filter((i) => i.id !== incidencia.id);
      tarde.resolve({ incident: { ...incidencia, state: "closed", closed_at: 1797892000, closed_iso: "2026-12-22T10:26:40Z", closed_by: "Dev", note: "Ignorada a mano" } });
      const hecha = await p.until(() => p.page.evaluate((id) => !document.querySelector(`#incidents-body tr[data-incident="${id}"]`), incidencia.id), 2000);
      check(hecha, `cuando la orden «Ignorar» contesta, la incidencia ${incidencia.id} se esperaba dada por hecha (fuera de las abiertas) y sigue en la bandeja`);
      await p.close();
    }
  });

  // ===========================================================================================
  // R2. Al volver, refresca: al verse la pestaña o volver la red, /state en < 1 s y /map si el
  //     mapa está abierto. Al ocultarse no pide nada.
  // ===========================================================================================
  await part("R2", async (check) => {
    const st = estado([jugador(ANA, "Ana R2", { event: [111, 222, 3] })]);
    const mp = mapa([enMapa("u1", "Ana R2", { steam64: ANA, x: 4000, z: 5000 })]);
    const p = await open({ clock: true, answers: { [S1]: st, [M1]: mp } });
    await p.tab("map");
    await p.until(() => p.count(S1) >= 1 && p.count(M1) >= 1, 2000);
    await p.page.waitForSelector("#markers [aria-label]", { state: "attached" });
    await dormir(200);

    // Cambia la visibilidad como el navegador: propiedades propias y su evento.
    const visibilidad = (visible) => p.page.evaluate((v) => {
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (v ? "visible" : "hidden") });
      Object.defineProperty(document, "hidden", { configurable: true, get: () => !v });
      document.dispatchEvent(new Event("visibilitychange"));
    }, visible);

    let nS = p.count(S1), nM = p.count(M1);
    await visibilidad(false);
    await dormir(200);
    check(p.count(S1) === nS && p.count(M1) === nM, `al ocultarse la pestaña no se esperaba ninguna petición (state ${p.count(S1) - nS}, map ${p.count(M1) - nM})`);

    await visibilidad(true);
    let t = await esperar(p, () => p.count(S1) > nS && p.count(M1) > nM, 1000);
    check(t >= 0, `al volver a verse la pestaña se esperaba /state y /map en menos de 1 s (state ${p.count(S1) - nS}, map ${p.count(M1) - nM} en 1 s)`);

    // Y con la red de vuelta, sin tocar la visibilidad.
    nS = p.count(S1); nM = p.count(M1);
    await p.page.evaluate(() => window.dispatchEvent(new Event("online")));
    t = await esperar(p, () => p.count(S1) > nS && p.count(M1) > nM, 1000);
    check(t >= 0, `al volver la red (online) se esperaba /state y /map en menos de 1 s (state ${p.count(S1) - nS}, map ${p.count(M1) - nM} en 1 s)`);

    // Con el mapa cerrado, al volver solo se pide /state: nada de /map.
    await p.tab("players");
    await dormir(200);
    nS = p.count(S1); nM = p.count(M1);
    await visibilidad(false);
    await dormir(200);
    check(p.count(S1) === nS && p.count(M1) === nM, `al ocultarse con el mapa cerrado no se esperaba ninguna petición (state ${p.count(S1) - nS}, map ${p.count(M1) - nM})`);
    await visibilidad(true);
    t = await esperar(p, () => p.count(S1) > nS, 1000);
    check(t >= 0, `al volver a verse, con el mapa cerrado, se esperaba /state en menos de 1 s (${p.count(S1) - nS} /state en 1 s)`);
    check(p.count(M1) === nM, `con el mapa cerrado no se esperaba ninguna petición a /map al volver (hubo ${p.count(M1) - nM})`);
    await p.close();
  });

  // ===========================================================================================
  // R3. Sigue a la foto: si last_snapshot_at cambia, /state (y /map) en < 1 s; si no cambia,
  //     ritmo de cada 15 s (máximo 5 /state en 60 s). Nunca dos /state a la vez.
  // ===========================================================================================
  await part("R3", async (check) => {
    // a) last_snapshot_at nuevo en cada respuesta de /api/servers: pide /state y /map en < 1 s.
    {
      const p = await open({ clock: true, answers: {
        [SV]: ({ n, recorded: guardado }) => cambiarServidores(guardado, () => ({ last_snapshot_at: "2026-12-22T10:00:0" + (n % 10) + "Z" })),
        [S1]: ({ n }) => estado([jugador(ANA, "Ana Foto " + n, { event: [10 * n, 20 * n, 1] })]),
        [M1]: ({ n }) => mapa([enMapa("u1", "Mapa Foto " + n, { steam64: ANA, x: 4000, z: 5000, conLive: true, live: true })]),
      } });
      await p.tab("map");
      await p.until(() => p.page.evaluate(() => {
        const marcas = [...document.querySelectorAll("#markers [aria-label]")].map((b) => b.getAttribute("aria-label") || "").join(" | ");
        return marcas.includes("Mapa Foto 1") && (document.querySelector("#players-body").textContent || "").includes("Ana Foto 1");
      }), 3000);
      const nV = p.count(SV), nS = p.count(S1), nM = p.count(M1);
      const hasta = await esperar(p, () => p.count(SV) > nV, 6000, 100);
      check(hasta >= 0, "el panel no ha vuelto a pedir /api/servers en 6 s");
      const t = await esperar(p, () => p.count(S1) > nS && p.count(M1) > nM, 1000);
      check(t >= 0, `con last_snapshot_at nuevo se esperaba /state y /map en menos de 1 s (state ${p.count(S1) - nS}, map ${p.count(M1) - nM} en 1 s)`);
      // Que lo nuevo llegue a verse (las respuestas ya están pedidas; se espera sin tocar el reloj).
      const enElMapa = await p.until(() => p.page.evaluate((mapa) => [...document.querySelectorAll("#markers [aria-label]")].some((b) => (b.getAttribute("aria-label") || "").includes("Mapa Foto " + mapa)), p.count(M1)), 3000);
      const marcas = await p.page.evaluate(() => [...document.querySelectorAll("#markers [aria-label]")].map((b) => b.getAttribute("aria-label") || "").join(" | "));
      // Una tabla que no está a la vista no se repinta (R7): la lista se mira al abrirla.
      await p.tab("players");
      const loNuevo = enElMapa && await p.until(() => p.page.evaluate((estado) => (document.querySelector("#players-body").textContent || "").includes("Ana Foto " + estado), p.count(S1)), 3000);
      const jugadores = await texto(p, "#players-body");
      check(loNuevo, `con la foto nueva se esperaba ver en pantalla el /state y el /map nuevos; marcadores «${marcas.slice(0, 110)}», lista «${(jugadores || "").slice(0, 80)}»`);
      await p.close();
    }
    // b) last_snapshot_at siempre igual: cada 15 s y como mucho 5 /state en 60 s.
    {
      const p = await open({ clock: true, answers: { [S1]: ({ n }) => estado([jugador(ANA, "Ana Ritmo " + n, { event: [10 * n, 20 * n, 1] })]) } });
      await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
      await dormir(150);
      const n0 = p.count(S1);
      await p.advance(10000);
      check(p.count(S1) === n0, `sin foto nueva no se esperaban /state de más: en 10 s y con dos /api/servers hubo ${p.count(S1) - n0} (antes ${n0})`);
      await p.advance(50000);
      const n = p.count(S1);
      check(n <= 5, `sin foto nueva no puede haber más de 5 /state en 60 s (hubo ${n})`);
      check(n >= 4, `sin foto nueva se esperaba el ritmo de cada 15 s: al menos 4 /state en 60 s (hubo ${n})`);
      await p.close();
    }
    // c) Nunca dos /state a la vez: con /state sin contestar no se lanza otro encima.
    {
      const pendientes = [];
      // La primera foto contesta normal; de la segunda en adelante se queda colgada.
      const p = await open({ clock: true, answers: { [S1]: ({ n }) => {
        if (n === 1) return estado([jugador(ANA, "Ana Tarde")]);
        const d = deferred(); pendientes.push(d); return d.promise;
      } } });
      await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
      // Cuenta en la propia página las llamadas a /state que siguen sin respuesta.
      await p.page.evaluate(() => {
        const original = window.fetch.bind(window);
        window.__state = { ahora: 0, max: 0 };
        window.fetch = (...args) => {
          const url = String(args[0] && args[0].url ? args[0].url : args[0]);
          if (!/\/state(\?|$)/.test(url)) return original(...args);
          window.__state.ahora++;
          window.__state.max = Math.max(window.__state.max, window.__state.ahora);
          const fin = () => { window.__state.ahora--; };
          return original(...args).then((r) => { fin(); return r; }, (e) => { fin(); throw e; });
        };
      });
      await p.advance(45000);
      const vistos = await p.page.evaluate(() => window.__state);
      check(p.count(S1) >= 2, `con /state sin contestar se esperaba volver a pedirlo; solo hubo ${p.count(S1)} petición`);
      check(vistos.max <= 1, `nunca puede haber dos /state a la vez; se vieron ${vistos.max} sin contestar a la vez`);
      for (const d of pendientes) d.resolve(estado([jugador(ANA, "Ana Tarde")]));
      await p.close();
    }
  });

  // ===========================================================================================
  // R4. Un fallo suelto no vacía la pantalla: la lista y los marcadores siguen y se avisa de
  //     cuánto hace de lo que se ve. Más de 60 s sin respuesta buena, se vacía como hoy.
  //     401/403/404 y el cambio de servidor, como hoy y al momento.
  // ===========================================================================================
  await part("R4", async (check) => {
    const st = estado([jugador(ANA, "Ana Estable", { event: [111, 222, 3] })]);
    const stNueva = estado([jugador(ANA, "Ana Renovada", { event: [444, 555, 7] })]);
    const mp = mapa([enMapa("u1", "Ana Mapa", { steam64: ANA, x: 4000, z: 5000, conLive: true, live: true })]);
    const fallo500 = { status: 500, body: { ok: false, error: "Fallo interno de prueba" } };
    const verLista = (p, nombre) => p.until(() => p.page.evaluate((n) => document.querySelector("#players-body").textContent.includes(n), nombre), 3000);

    // Aviso de datos viejos: dice que no se han podido actualizar y cuánto hace de los que se ven.
    const AVISO = /actualiz/i, HACE = /hace\s+\d+\s*(s\b|seg|min)/i;
    const revisarAviso = async (p, nombre) => {
      const lista = (await texto(p, "#players-body")) || "";
      check(lista.includes("Ana Estable"), `con ${nombre} en /state se esperaba que la lista de jugadores siguiera ahí; se ve «${lista.slice(0, 110)}»`);
      check(await aLaVista(p, "#players-body"), `con ${nombre} en /state la lista de jugadores se esperaba a la vista`);
      const aviso = (await texto(p, "#state-error")) || "";
      check(await aLaVista(p, "#state-error") && AVISO.test(aviso) && HACE.test(aviso),
        `con ${nombre} en /state se esperaba #state-error a la vista, avisando de que no se han podido actualizar los datos y de cuánto hace de los que se ven; se ve «${aviso.slice(0, 120)}»`);
    };

    // Cada escenario abre su propio panel. Se corren en dos tandas para que la prueba entera tarde poco.
    // Un 500 y un DOWN sueltos: primero el aviso, luego la recuperación con los datos nuevos.
    const listaConFallo = async (nombre, fallo) => {
      const p = await open({ clock: true, answers: { [S1]: ({ n }) => (n === 1 ? st : n === 2 ? fallo : stNueva) } });
      await verLista(p, "Ana Estable");
      await dormir(150);
      await p.advance(16000);
      await revisarAviso(p, nombre);
      await p.advance(15000);
      const lista = (await texto(p, "#players-body")) || "";
      check(lista.includes("Ana Renovada"), `tras un ${nombre} y volver a contestar bien, se esperaba ver los datos nuevos; se ve «${lista.slice(0, 110)}»`);
      check(!(await aLaVista(p, "#state-error")), `tras recuperarse de ${nombre}, #state-error se esperaba oculto; se ve «${((await texto(p, "#state-error")) || "").slice(0, 110)}»`);
      await p.close();
    };
    // Un HANG suelto: a los 30 s del cuelgue ya avisa y la lista sigue.
    const listaColgada = async () => {
      const p = await open({ clock: true, answers: { [S1]: ({ n }) => (n === 1 ? st : HANG) } });
      await verLista(p, "Ana Estable");
      await dormir(150);
      await p.advance(45000);
      await revisarAviso(p, "un HANG");
      await p.close();
    };
    // Más de 60 s seguidos fallando: se vacía como hoy.
    const listaVaciaTras60 = async () => {
      const p = await open({ clock: true, answers: { [S1]: ({ n }) => (n === 1 ? st : fallo500) } });
      await verLista(p, "Ana Estable");
      await dormir(150);
      await p.advance(76000);
      const lista = (await texto(p, "#players-body")) || "";
      check(/no se pudo cargar el directorio/i.test(lista), `tras más de 60 s sin una respuesta buena se esperaba vaciar la lista con «No se pudo cargar el directorio.»; se ve «${lista.slice(0, 130)}»`);
      check(!lista.includes("Ana Estable"), `tras más de 60 s sin una respuesta buena no se esperaban jugadores en la lista; se ve «${lista.slice(0, 130)}»`);
      await p.close();
    };
    await Promise.all([listaConFallo("un 500", fallo500), listaConFallo("un DOWN", DOWN), listaColgada(), listaVaciaTras60()]);

    // Un 403 y un 404: se vacía al momento, sin esperar 60 s.
    const listaConCodigo = async (codigo) => {
      const p = await open({ clock: true, answers: { [S1]: ({ n }) => (n === 1 ? st : { status: codigo, body: { ok: false, error: "Respuesta de prueba " + codigo } }) } });
      await verLista(p, "Ana Estable");
      await dormir(150);
      await p.advance(16000);
      const lista = (await texto(p, "#players-body")) || "";
      check(/no se pudo cargar el directorio/i.test(lista) && !lista.includes("Ana Estable"),
        `con un ${codigo} en /state se esperaba vaciar la lista al momento con «No se pudo cargar el directorio.»; se ve «${lista.slice(0, 130)}»`);
      await p.close();
    };
    // Un /map que falla: los marcadores siguen y #map-status avisa. Igual con 500, DOWN y HANG.
    const mapaConFallo = async (nombre, fallo, espera) => {
      const p = await open({ clock: true, answers: { [M1]: ({ n }) => (n === 1 ? mp : fallo) } });
      await p.tab("map");
      await p.until(() => p.page.evaluate(() => document.querySelectorAll("#markers button").length > 0), 3000);
      await dormir(150);
      await p.advance(espera);
      const marcadores = await p.page.evaluate(() => [...document.querySelectorAll("#markers button")].map((b) => ({ visible: !b.hidden && b.getClientRects().length > 0, etiqueta: b.getAttribute("aria-label") || "" })));
      const vivos = marcadores.filter((m) => m.visible && m.etiqueta.includes("Ana Mapa"));
      check(vivos.length > 0, `con ${nombre} en /map se esperaba que los marcadores siguieran a la vista; hay ${marcadores.filter((m) => m.visible).length} de ${marcadores.length} a la vista`);
      const aviso = (await texto(p, "#map-status")) || "";
      check(await aLaVista(p, "#map-status") && /no se (pudo|pudieron|ha podido|han podido)|error|fallo|sin actualizar/i.test(aviso),
        `con ${nombre} en /map se esperaba #map-status a la vista avisando del fallo; se ve «${aviso.slice(0, 120)}»`);
      await p.close();
    };
    // Cambiar de servidor con datos viejos en pantalla: no se pueden ver los jugadores del otro.
    const cambioDeServidor = async () => {
      const lento = deferred();
      const stDos = estado([jugador(BERTO, "Beto Dos", { event: [10, 20, 30] })]);
      const p = await open({ clock: true, answers: { [S1]: st, [S2]: () => lento.promise } });
      await verLista(p, "Ana Estable");
      await dormir(150);
      await p.page.evaluate(() => {
        const select = document.getElementById("server-select");
        select.value = "nexo-2";
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      const pidio = await p.until(() => p.count(S2) >= 1, 2000);
      check(pidio, "al cambiar de servidor no se pidió /state del servidor nuevo");
      const lista = (await texto(p, "#players-body")) || "";
      check(!lista.includes("Ana Estable"), `al cambiar de servidor no se pueden ver los jugadores del servidor anterior; se ve «${lista.slice(0, 120)}»`);
      lento.resolve(stDos);
      const llega = await p.until(() => p.page.evaluate(() => document.querySelector("#players-body").textContent.includes("Beto Dos")), 3000);
      check(llega, `cuando /state del servidor nuevo contesta se esperaban sus jugadores; se ve «${((await texto(p, "#players-body")) || "").slice(0, 120)}»`);
      await p.close();
    };
    await Promise.all([listaConCodigo(403), listaConCodigo(404), mapaConFallo("un 500", fallo500, 16000),
      mapaConFallo("un DOWN", DOWN, 16000), mapaConFallo("un HANG", HANG, 45000), cambioDeServidor()]);
  });

  // ===========================================================================================
  // R5. Posición en vivo: la columna «Posición» de Jugadores usa live_position y, si es null o
  //     no viene, la del último evento. La ficha dice «En vivo» o que es la del último evento.
  //     Y los nombres con HTML se leen tal cual, sin ejecutarse.
  // ===========================================================================================
  await part("R5", async (check) => {
    const st = estado([
      jugador(ANA, "Ana Viva", { event: [11, 22, 1], conLive: true, live: [1111, 2222, 33] }),
      jugador(BERTO, "Beto Nulo", { event: [3333, 4444, 5], conLive: true, live: null }),
      jugador(CARLA, "Carla Antigua", { event: [5555, 6666, 7] }),
      jugador(CUARTO, XSS, { event: [77, 88, 1], conLive: true, live: [7777, 8888, 9] }),
    ]);
    const p = await open({ clock: true, answers: { [S1]: st } });
    await p.until(() => p.page.evaluate(() => document.querySelector("#players-body").textContent.includes("Carla Antigua")), 3000);

    // Columna «Posición»: la celda data-label de #players-body de cada jugador.
    const celdas = await p.page.evaluate(() => [...document.querySelectorAll("#players-body tr")].map((tr) => {
      const celda = [...tr.querySelectorAll("td")].find((td) => /posici[oó]n/i.test(td.getAttribute("data-label") || ""));
      return { fila: tr.textContent.replace(/\s+/g, " ").trim(), posicion: celda ? celda.textContent : null };
    }));
    const celdaDe = (nombre) => (celdas.find((c) => c.fila.includes(nombre)) || {}).posicion;
    const revisarCelda = (nombre, esperados, sobran) => {
      const celda = celdaDe(nombre);
      if (!check(celda != null, `no se encontró la celda data-label «Posición» de «${nombre}» en #players-body`)) return;
      check(esperados.every((n) => tieneNumero(celda, n)), `la columna «Posición» de «${nombre}» se esperaba con [${esperados.join(", ")}]; se ve «${celda}»`);
      check(sobran.every((n) => !tieneNumero(celda, n)), `la columna «Posición» de «${nombre}» no debería enseñar [${sobran.join(", ")}] (la del último evento); se ve «${celda}»`);
    };
    revisarCelda("Ana Viva", [1111, 2222], [11, 22]);          // con live_position
    revisarCelda("Beto Nulo", [3333, 4444], []);               // live_position: null -> último evento
    revisarCelda("Carla Antigua", [5555, 6666], []);           // sin la clave -> último evento
    revisarCelda(XSS, [7777, 8888], [77, 88]);                 // nombre con HTML, también con live_position

    // El nombre con HTML se lee tal cual y no se ha ejecutado.
    const listaEscrita = (await texto(p, "#players-body")) || "";
    check(listaEscrita.includes(XSS), `el nombre «${XSS}» se esperaba leer tal cual en #players-body; se ve «${listaEscrita.slice(0, 140)}»`);
    check(await p.page.evaluate(() => typeof window.__xss === "undefined"), "el nombre con <img onerror> se ha ejecutado en la lista de jugadores (window.__xss existe)");

    // Ficha: el apartado de la posición dice «En vivo» o que es la del último evento.
    const abrirFicha = async (nombre) => {
      const pulsado = await p.page.evaluate((nm) => {
        const fila = [...document.querySelectorAll("#players-body tr")].find((tr) => tr.textContent.includes(nm));
        const boton = fila && fila.querySelector("button[data-card], button.row-link");
        if (!boton) return false;
        boton.click();
        return true;
      }, nombre);
      if (!check(pulsado, `no se encontró cómo abrir la ficha de «${nombre}» en #players-body`)) return false;
      const abierta = await p.until(() => p.page.evaluate(() => Boolean(document.querySelector("#detail") && document.querySelector("#detail").open)), 3000);
      return check(abierta, `al pulsar «${nombre}» en Jugadores no se abrió la ficha (#detail)`);
    };
    const cerrarFicha = async () => {
      await p.page.keyboard.press("Escape");
      await p.until(() => p.page.evaluate(() => !(document.querySelector("#detail") && document.querySelector("#detail").open)), 2000);
    };
    // El apartado de la posición: el bloque más pequeño de la ficha que menciona «Posición» y enseña esas coordenadas.
    const apartadoPosicion = (nums) => p.page.evaluate((ns) => {
      const detail = document.querySelector("#detail");
      if (!detail) return null;
      const candidatos = [...detail.querySelectorAll("*")].filter((n) => /posici[oó]n/i.test(n.textContent || ""));
      const conNumeros = candidatos.filter((n) => ns.every((v) => (n.textContent.match(/\d+/g) || []).includes(String(v))));
      const menor = conNumeros.sort((a, b) => a.textContent.length - b.textContent.length)[0];
      return { menciona: candidatos.length > 0, bloque: menor ? menor.textContent.replace(/\s+/g, " ").trim() : null };
    }, nums);

    let visto = await abrirFicha("Ana Viva");
    if (visto) {
      let apartado = await apartadoPosicion([1111, 2222]);
      check(apartado && apartado.bloque, `en la ficha de «Ana Viva» no se encontró el apartado de la posición con [1111, 2222]`);
      const bloque = (apartado && apartado.bloque) || "";
      check(/en vivo/i.test(bloque), `en la ficha de un jugador con live_position el apartado de la posición se esperaba que dijera «En vivo»; se ve «${bloque.slice(0, 140)}»`);
      await cerrarFicha();
    }
    visto = await abrirFicha("Beto Nulo");
    if (visto) {
      const apartado = await apartadoPosicion([3333, 4444]);
      const bloque = (apartado && apartado.bloque) || "";
      check(Boolean(apartado && apartado.bloque), `en la ficha de «Beto Nulo» no se encontró el apartado de la posición con [3333, 4444]`);
      check(/[uú]ltimo evento/i.test(bloque), `en la ficha de un jugador con live_position null el apartado de la posición se esperaba que dijera que es la del último evento; se ve «${bloque.slice(0, 140)}»`);
      check(!/en vivo/i.test(bloque), `en la ficha de un jugador sin posición en vivo no debería decir «En vivo»; se ve «${bloque.slice(0, 140)}»`);
      await cerrarFicha();
    }
    visto = await abrirFicha("Carla Antigua");
    if (visto) {
      const apartado = await apartadoPosicion([5555, 6666]);
      const bloque = (apartado && apartado.bloque) || "";
      check(Boolean(apartado && apartado.bloque), `en la ficha de «Carla Antigua» no se encontró el apartado de la posición con [5555, 6666]`);
      check(/[uú]ltimo evento/i.test(bloque) && !/en vivo/i.test(bloque), `en la ficha de un jugador sin la clave live_position el apartado de la posición se esperaba el del último evento y sin «En vivo»; se ve «${bloque.slice(0, 140)}»`);
      await cerrarFicha();
    }
    visto = await abrirFicha(XSS);
    if (visto) {
      const ficha = await p.page.evaluate(() => document.querySelector("#detail").textContent.replace(/\s+/g, " "));
      check(ficha.includes(XSS), `el nombre «${XSS}» se esperaba leer tal cual en la ficha; se ve «${ficha.slice(0, 140)}»`);
      check(await p.page.evaluate(() => typeof window.__xss === "undefined"), "el nombre con <img onerror> se ha ejecutado en la ficha (window.__xss existe)");
      await cerrarFicha();
    }
    await p.close();
  });

  // ===========================================================================================
  // R6. Mapa: live true/false/sin clave en la etiqueta del marcador y en la lista lateral.
  //     La nota de las capas ya no dice que todos van con la última posición ADM.
  // ===========================================================================================
  await part("R6", async (check) => {
    const mp = mapa([
      enMapa("u1", "Mapa Vivo", { steam64: ANA, x: 4000, z: 5000, age_seconds: 5, conLive: true, live: true }),
      enMapa("u2", "Mapa Quieto", { steam64: BERTO, x: 6000, z: 7000, age_seconds: 120, conLive: true, live: false }),
      enMapa("u3", "Mapa Clásico", { steam64: CARLA, x: 8000, z: 9000, age_seconds: 300 }),
      enMapa("u4", XSS, { steam64: CUARTO, x: 10000, z: 11000, age_seconds: 3, conLive: true, live: true }),
    ]);
    const p = await open({ clock: true, answers: { [M1]: mp, [S1]: estado([jugador(ANA, "Mapa Vivo")]) } });
    await p.tab("map");
    await p.until(() => p.page.evaluate(() => document.querySelectorAll("#markers button").length >= 4), 3000);

    const etiquetas = await p.page.evaluate(() => [...document.querySelectorAll("#markers button")].map((b) => b.getAttribute("aria-label") || ""));
    const etiqueta = (nombre) => etiquetas.find((e) => e.includes(nombre)) || "";
    const vivo = etiqueta("Mapa Vivo"), quieto = etiqueta("Mapa Quieto"), clasico = etiqueta("Mapa Clásico");
    check(/en vivo/i.test(vivo), `la etiqueta del marcador de un jugador con live: true se esperaba que dijera «En vivo»; se ve «${vivo}»`);
    check(!/[uú]ltimo registro hace/i.test(vivo), `la etiqueta del marcador de un jugador en vivo no puede decir «Último registro hace…»; se ve «${vivo}»`);
    check(/hace\s+(2\s*min|120\s*s)/i.test(quieto) && !/en vivo/i.test(quieto), `la etiqueta del marcador de un jugador con live: false y age_seconds 120 se esperaba «hace 2 min» y sin «En vivo»; se ve «${quieto}»`);
    check(/hace\s+(5\s*min|300\s*s)/i.test(clasico) && !/en vivo/i.test(clasico), `la etiqueta del marcador de un jugador sin la clave live (age_seconds 300) se esperaba «hace 5 min» y sin «En vivo»; se ve «${clasico}»`);
    check(etiqueta(XSS).includes(XSS), `la etiqueta del marcador se esperaba con el nombre «${XSS}» tal cual; se ve «${etiqueta(XSS)}»`);
    check(await p.page.evaluate(() => typeof window.__xss === "undefined"), "el nombre con <img onerror> se ha ejecutado en los marcadores (window.__xss existe)");

    // Lista lateral de jugadores (#map-player-list, pestaña #map-side-tab-players).
    await p.page.click("#map-side-tab-players");
    await p.until(() => p.page.evaluate(() => { const l = document.querySelector("#map-player-list"); return Boolean(l) && !l.hidden && l.children.length >= 4; }), 3000);
    const filas = await p.page.evaluate(() => [...document.querySelectorAll("#map-player-list li")].map((li) => li.textContent.replace(/\s+/g, " ").trim()));
    const fila = (nombre) => filas.find((f) => f.includes(nombre)) || "";
    const filaViva = fila("Mapa Vivo"), filaQuieta = fila("Mapa Quieto"), filaClasica = fila("Mapa Clásico");
    check(/en vivo/i.test(filaViva), `la lista lateral se esperaba que dijera «En vivo» para un jugador con live: true; se ve «${filaViva}»`);
    check(!/[uú]ltimo registro hace/i.test(filaViva), `la lista lateral no puede decir «Último registro hace…» de un jugador en vivo; se ve «${filaViva}»`);
    check(/hace\s+(2\s*min|120\s*s)/i.test(filaQuieta) && !/en vivo/i.test(filaQuieta), `la lista lateral de un jugador con live: false y age_seconds 120 se esperaba «hace 2 min» y sin «En vivo»; se ve «${filaQuieta}»`);
    check(/hace\s+(5\s*min|300\s*s)/i.test(filaClasica) && !/en vivo/i.test(filaClasica), `la lista lateral de un jugador sin la clave live (age_seconds 300) se esperaba «hace 5 min» y sin «En vivo»; se ve «${filaClasica}»`);
    check(fila(XSS).includes(XSS), `la lista lateral se esperaba con el nombre «${XSS}» tal cual; se ve «${fila(XSS)}»`);

    // La nota de las capas ya no puede decir que todos van con la última posición ADM.
    const nota = await p.page.evaluate(() => /[uú]ltima posici[oó]n ADM/i.test(document.querySelector("#tab-map").textContent || ""));
    check(!nota, "la nota de las capas del mapa todavía dice que todos los jugadores van con la última posición ADM");
    await p.close();
  });
});
