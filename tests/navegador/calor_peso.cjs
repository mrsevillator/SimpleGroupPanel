// K19: el mapa de calor va suave en un móvil corriente. Mide como mapa_peso.cjs (medida.cjs).
//   node tests/navegador/calor_peso.cjs              todo
//   node tests/navegador/calor_peso.cjs "pintar"     solo las partes que empiezan así
// Con PANEL_STATIC=<otra copia> mide esa, para comparar.
"use strict";
const { bench, deferred } = require("./banco.cjs");
const { medidor, suma, mejorDe } = require("./medida.cjs");
const { W, SIZE, FINE, encode, encodeRuns, openHeat } = require("./calor-datos.cjs");
const steam = (n) => "7656119" + String(n).padStart(10, "0");
const MAPA = "/api/servers/nexo-1/map";
let tareas;

// ---- datos grandes, con semilla fija ------------------------------------------------------------
function azar(seed) {
  let s = seed >>> 0;
  return () => { s = (s + 0x6D2B79F5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
function zonas() {
  const cols = W / SIZE, rand = azar(20261225), total = 20000;
  const centros = Array.from({ length: 16 }, () => ({ x: 18 + rand() * (cols - 36), y: 18 + rand() * (cols - 36), r: 6 + rand() * 24, a: .35 + rand() }));
  const peso = new Float64Array(cols * cols);
  for (let y = 0; y < cols; y++) for (let x = 0; x < cols; x++) {
    let s = 0;
    for (const b of centros) { const dx = (x - b.x) / b.r, dy = (y - b.y) / b.r; s += b.a * Math.exp(-(dx * dx + dy * dy)); }
    peso[y * cols + x] = s;
  }
  const orden = Array.from(peso.keys()).sort((a, b) => peso[b] - peso[a] || a - b).slice(0, total);
  const celdas = new Map();
  for (const i of orden) celdas.set(i, Math.max(1, Math.round(30 * (1 + Math.pow(rand(), 2) * 900) * (0.4 + peso[i] * 1.5))));
  const sitios = centros.slice(0, 8).map((b, i) => {
    const x = Math.max(1, Math.min(cols - 2, Math.round(b.x))), y = Math.max(1, Math.min(cols - 2, Math.round(b.y))), idx = y * cols + x;
    if (!celdas.has(idx)) { celdas.delete(orden.at(-1)); celdas.set(idx, 30 * 500); }
    return { x: x * SIZE + SIZE / 2, z: y * SIZE + SIZE / 2, base: i % 3 === 0 ? { id: "grp_1_1_1_000001", name: "Los Lobos" } : null,
      players: 40 + ((i * 29) % 170), seconds: 30 * (2000 - i * 173), visits: 60 + i * 17 };
  }).sort((a, b) => b.seconds - a.seconds);
  const andado = new Set(), wr = azar(77);
  for (let n = 0; n < 500 && andado.size < total; n++) {
    let x = Math.floor(wr() * cols), y = Math.floor(wr() * cols), rumbo = wr() * Math.PI * 2;
    for (let s = 0; s < 500 && andado.size < total; s++) {
      andado.add(y * cols + x);
      if (wr() < .2) rumbo += (wr() - .5) * 1.2;
      x = Math.max(0, Math.min(cols - 1, x + Math.round(Math.cos(rumbo))));
      y = Math.max(0, Math.min(cols - 1, y + Math.round(Math.sin(rumbo))));
    }
  }
  while (andado.size < total) { for (let i = 0; i < cols * cols && andado.size < total; i++) if (!andado.has(i)) andado.add(i); }
  return {
    grid: { size: SIZE, cols, unit: 30, cells: encode(celdas) },
    places: sitios,
    summary: { players: 214, seconds: 30 * [...celdas.values()].reduce((a, b) => a + b, 0), deaths: 312, killed: 188, meters: 214,
      walked: { size: SIZE, cols, cells: encodeRuns(andado) } },
  };
}
function rutas() {
  const cols = W / FINE, rand = azar(303112), total = 60000;
  const sitios = [[38, 58], [420, 72], [92, 188], [242, 150], [382, 232], [42, 362], [198, 402], [342, 402], [130, 282], [432, 332]]
    .map(([cx, cy], i) => ({ n: i + 1, x: cx * FINE + FINE / 2, z: cy * FINE + FINE / 2, base: i % 4 === 0 ? { id: "grp_2_2_2_000002", name: "#TEMP#_1766000000" } : null }));
  const valores = new Map();
  const mete = (i, v = 1) => { if (valores.size < total || valores.has(i)) valores.set(i, (valores.get(i) || 0) + v); };
  const pares = [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5], [5, 6], [6, 7], [7, 8], [8, 9], [1, 7]];
  const enlaces = pares.map(([a, b], k) => {
    const ac = Math.floor(sitios[a].x / FINE), ar = Math.floor(sitios[a].z / FINE), bc = Math.floor(sitios[b].x / FINE), br = Math.floor(sitios[b].z / FINE);
    const mx = (ac + bc) / 2 + (rand() - .5) * 50, my = (ar + br) / 2 + (rand() - .5) * 50, pasos = Math.ceil(Math.hypot(bc - ac, br - ar) * 2), ancho = 2 + (k % 4);
    for (let s = 0; s <= pasos; s++) {
      const t = s / pasos, x = Math.round((1 - t) * (1 - t) * ac + 2 * (1 - t) * t * mx + t * t * bc), y = Math.round((1 - t) * (1 - t) * ar + 2 * (1 - t) * t * my + t * t * br);
      for (let w = -ancho; w <= ancho; w++) {
        const cx = Math.max(0, Math.min(cols - 1, x + w)), cy = Math.max(0, Math.min(cols - 1, y + Math.round(w * .4)));
        mete(cy * cols + cx, 1 + k % 3);
      }
    }
    const metros = Math.round(Math.hypot(sitios[a].x - sitios[b].x, sitios[a].z - sitios[b].z));
    return { a: sitios[a].n, b: sitios[b].n, times: 920 - k * 47 + (k % 3) * 9, players: 18 + ((k * 23) % 60), seconds: Math.round(metros / 3), meters: metros };
  }).sort((p, q) => q.times - p.times);
  for (let n = 0; n < 600 && valores.size < total; n++) {
    const s = sitios[Math.floor(rand() * sitios.length)];
    let x = Math.floor(s.x / FINE), y = Math.floor(s.z / FINE), rumbo = rand() * Math.PI * 2;
    for (let k = 0; k < 900 && valores.size < total; k++) {
      rumbo += (rand() - .5) * .9;
      x = Math.max(0, Math.min(cols - 1, x + Math.round(Math.cos(rumbo))));
      y = Math.max(0, Math.min(cols - 1, y + Math.round(Math.sin(rumbo))));
      mete(y * cols + x, 1);
    }
  }
  return { grid: { size: FINE, cols, unit: 1, cells: encode(valores) }, links: enlaces, stops: sitios, trips: enlaces.reduce((a, l) => a + l.times, 0) };
}
function marco(k) {
  const cols = W / SIZE, rand = azar(505 + k * 97), total = 6000;
  const centros = Array.from({ length: 6 }, () => ({ x: 26 + rand() * (cols - 52), y: 26 + rand() * (cols - 52) }));
  const celdas = new Map();
  for (let intento = 0; celdas.size < total && intento < 300000; intento++) {
    const c = centros[intento % centros.length], ang = rand() * Math.PI * 2, r = Math.sqrt(rand()) * 23;
    const x = Math.max(0, Math.min(cols - 1, Math.round(c.x + Math.cos(ang) * r))), y = Math.max(0, Math.min(cols - 1, Math.round(c.y + Math.sin(ang) * r))), i = y * cols + x;
    if (!celdas.has(i)) celdas.set(i, Math.max(1, Math.round(30 * (1 + Math.pow(rand(), 2) * 400))));
  }
  return { size: SIZE, cols, unit: 30, cells: encode(celdas) };
}
const Z = zonas(), R = rutas(), MARCOS = Array.from({ length: 24 }, (_, k) => marco(k));
function datos(body, q) {
  if (q.frames) {
    if (q.view === "zones") {
      for (let k = 0; k < body.frames.length; k++) {
        const f = body.frames[k];
        f.picture = { ...f.picture, grid: MARCOS[k] };
        f.summary = { ...f.summary, walked: Z.summary.walked };
      }
    }
    return body;
  }
  if (q.days === 30 && q.view === "zones") {
    body.picture = { ...body.picture, grid: Z.grid, places: Z.places };
    body.summary = { ...body.summary, ...Z.summary };
  } else if (q.days === 30 && q.view === "paths") {
    body.picture = { ...body.picture, grid: R.grid, links: R.links, stops: R.stops, trips: R.trips };
    body.summary = { ...body.summary, players: 214, seconds: 4120000, deaths: 312, killed: 188, meters: 214, walked: Z.summary.walked };
  }
  return body;
}
function cambio(bloqueo) {
  return (body, q) => {
    datos(body, q);
    if (bloqueo && bloqueo.test(q)) { bloqueo.body = body; return bloqueo.promise; }
    return body;
  };
}

// ---- el mismo estado y mapa de mapa_peso.cjs: 220 jugadores y 80 grupos --------------------------
const estado = ({ recorded, n }) => ({ ...recorded,
  players: Array.from({ length: 220 }, (_, i) => ({ ...recorded.players[0], uid: "u" + i, steam64: steam(i), name: "Jugador " + i, dayz_name: "Jugador " + i, steam_name: "Steam " + i,
    online: i < 60, dead: false, group_id: i % 3 ? "g" + i % 80 : null, group_name: i % 3 ? "Grupo " + i % 80 : "", live_position: i < 60 ? [(i * 137 + n * 3) % 15000, (i * 911) % 15000, 100] : null })),
  groups: Array.from({ length: 80 }, (_, i) => ({ ...recorded.groups[0], id: "g" + i, name: "Grupo " + i,
    members: Array.from({ length: 5 }, (_, k) => ({ steam64: steam(i + k * 80), name: "Jugador " + (i + k * 80), join_uptime_ms: 1, online: false })) })) });
const mapa = ({ recorded, n }) => ({ ...recorded, world_size: W, has_image: true,
  players: Array.from({ length: 220 }, (_, i) => ({ uid: "u" + i, steam64: steam(i), name: "Jugador " + i, x: (i * 137 + (i < 60 ? n * 3 : 0)) % 15000, z: (i * 911) % 15000,
    event: "connected", age_seconds: 30, online: i < 60, live: i < 60, group_id: null })),
  flags: Array.from({ length: 80 }, (_, i) => ({ group_id: "g" + i, name: "Grupo " + i, tier: 2, x: (i * 733) % 15000, z: (i * 379) % 15000, members: 5, online_members: 1 })) });

async function abrir(open, bloqueo) {
  const p = await openHeat(open, { width: 390, height: 844, touch: true, terrain: true, change: cambio(bloqueo),
    answers: { "GET /api/servers/nexo-1/state": estado, ["GET " + MAPA]: mapa } });
  await p.page.evaluate(() => document.querySelector("#map-stage").scrollIntoView({ block: "center" }));
  await p.frame(); await p.painted();
  tareas ??= await medidor(p.context);
  return p;
}
async function esperarDatos(p, vista, dias, extra = "") {
  await p.until(() => {
    const c = p.heatCalls().at(-1);
    return c && c.done && c.search.includes("view=" + vista) && c.search.includes("days=" + dias) && !/[?&]frames=(?:1|true)/.test(c.search) && (!extra || c.search.includes(extra));
  }, 15000);
  await p.page.waitForTimeout(80);
  await p.frame(); await p.painted();
}
async function conCalor(p, vista, dias = 30) {
  await p.press("#map-tab-heat");
  await esperarDatos(p, "zones", 7);
  if (vista === "paths") { await p.press('[data-heat-view="paths"]'); await esperarDatos(p, "paths", 7); }
  if (dias !== 7) { await p.press(`[data-heat-days="${dias}"]`); await esperarDatos(p, vista, dias); }
}
const hayTinta = (p) => p.page.evaluate(() => {
  const c = document.querySelector("#heat-layer"); if (!c || !c.width || !c.height || c.hidden) return false;
  const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
  for (let i = 3; i < d.length; i += 12) if (d[i]) return true;
  return false;
});
const imagen = (p) => p.page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));

async function puntoLibre(p) {
  return p.page.evaluate(() => {
    const box = document.querySelector("#map-stage").getBoundingClientRect(), around = [-16, -8, 0, 8, 16];
    for (let y = box.top + box.height * .75; y > box.top + box.height * .35; y -= 5) for (let x = box.right - 30; x > box.left + box.width * .45; x -= 5)
      if (around.every((dx) => around.every((dy) => { const node = document.elementFromPoint(x + dx, y + dy); return node?.closest("#map-stage") && !node.closest("button"); }))) return [x, y];
    // Con el terreno lleno de marcadores no hay hueco: vale un punto del mapa (también encima de un marcador; arrastrar lo mueve igual).
    for (const fy of [.5, .4, .6, .3, .7]) for (const fx of [.5, .4, .6, .3, .7]) {
      const x = box.left + box.width * fx, y = box.top + box.height * fy, node = document.elementFromPoint(x, y);
      if (node?.closest("#map-stage")) return [x, y];
    }
    return null;
  });
}
async function puntoPellizco(p) {
  return p.page.evaluate(() => {
    const box = document.querySelector("#map-stage").getBoundingClientRect();
    for (const fy of [.5, .4, .6, .3, .7]) for (const fx of [.5, .4, .6, .3, .7]) {
      const x = box.left + box.width * fx, y = box.top + box.height * fy;
      if ([x - 60, x - 20, x, x + 20, x + 60].every((px) => { const node = document.elementFromPoint(px, y); return node && node.closest("#map-stage") && !node.closest("button, input"); })) return [x, y];
    }
    return null;
  });
}
async function arrastra(p) {
  await p.page.evaluate(() => document.querySelector("#map-stage").scrollIntoView({ block: "center" }));
  await p.page.waitForTimeout(120);
  const start = await puntoLibre(p);
  if (!start) throw new Error("no hay un hueco sin mandos donde apoyar el dedo");
  const antes = await p.page.evaluate(() => mapView().left), MOVES = 36;
  await p.fingers("touchStart", [start]);
  const list = await tareas(p.page, async () => { for (let i = 1; i <= MOVES; i++) { await p.fingers("touchMove", [[start[0] - i * 4, start[1] - i * 2]]); await imagen(p); } });
  await p.fingers("touchEnd", []);
  await p.page.waitForTimeout(250);
  const despues = await p.page.evaluate(() => mapView().left);
  return { ms: Math.round(suma(list) / MOVES), movido: Math.round(antes - despues) };
}
async function pellizca(p) {
  await p.page.evaluate(() => document.querySelector("#map-stage").scrollIntoView({ block: "center" }));
  await p.page.waitForTimeout(120);
  const start = await puntoPellizco(p);
  if (!start) throw new Error("no hay un hueco sin mandos donde apoyar los dedos");
  const [x, y] = start, IMAGENES = 24, dedos = (d) => [[x - d, y], [x + d, y]];
  const antes = await p.page.evaluate(() => mapView().scale);
  await p.fingers("touchStart", dedos(30));
  const list = await tareas(p.page, async () => { for (let i = 1; i <= IMAGENES; i++) { await p.fingers("touchMove", dedos(30 + i * 3.75)); await imagen(p); } });
  await p.fingers("touchEnd", []);
  await p.page.waitForTimeout(250);
  const despues = await p.page.evaluate(() => mapView().scale);
  return { ms: Math.round(suma(list) / IMAGENES), zoom: despues / antes };
}

bench("PESO DEL MAPA DE CALOR", async ({ open, part }) => {
  // Pintar una respuesta grande desde que llega: ninguna tarea de más de 150 ms.
  for (const vista of ["zones", "paths"]) {
    await part("pintar · " + (vista === "zones" ? "zonas" : "rutas"), async (check) => {
      let visto = {};
      const [ms] = await mejorDe([150], async () => {
        const late = deferred();
        const bloqueo = { test: (q) => !q.frames && q.view === vista && q.days === 30, promise: late.promise, body: null };
        const p = await abrir(open, bloqueo);
        await p.press("#map-tab-heat");
        await esperarDatos(p, "zones", 7);
        if (vista === "paths") { await p.press('[data-heat-view="paths"]'); await esperarDatos(p, "paths", 7); }
        await p.press('[data-heat-days="30"]');
        if (!await p.until(() => Boolean(bloqueo.body), 15000)) throw new Error("no se ha pedido la vista de 30 días");
        const list = await tareas(p.page, async () => {
          late.resolve(bloqueo.body);
          await p.page.waitForTimeout(1200);
          await p.page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
          await p.page.waitForTimeout(150);
        });
        const ms = Math.round(list.length ? Math.max(...list) : 0);
        visto = { items: await p.page.locator("#heat-list button[data-heat-item]").count(), tinta: await hayTinta(p) };
        console.log(`pintar ${vista}: ${ms} ms seguidos (máximo 150)`);
        await p.close();
        return [ms];
      });
      check(visto.items === (vista === "paths" ? 10 : 8), `la lista de ${vista} no trae ${vista === "paths" ? 10 : 8} sitios (trae ${visto.items})`);
      check(visto.tinta, `el lienzo del calor de ${vista} no se ha pintado`);
      check(ms < 150, `pintar ${vista} bloquea la página ${ms} ms seguidos en un móvil; máximo 150`);
    });
  }

  // Arrastrar con un dedo y acercar con dos: menos de 35 ms por imagen y el mapa se mueve.
  for (const vista of ["zones", "paths"]) {
    const nombre = vista === "zones" ? "zonas" : "rutas";
    for (const gesto of ["arrastre", "pellizco"]) {
      const etiqueta = (gesto === "arrastre" ? "arrastre" : "pellizco") + " · " + nombre;
      await part(etiqueta, async (check) => {
        let movido = 0, zoom = 0;
        const [ms] = await mejorDe([35], async () => {
          const p = await abrir(open);
          await conCalor(p, vista, 30);
          await p.page.evaluate(() => document.querySelector("#map-stage").scrollIntoView({ block: "center" }));
          await p.page.waitForTimeout(100);
          const r = gesto === "arrastre" ? await arrastra(p) : await pellizca(p);
          movido = r.movido || 0; zoom = r.zoom || 0;
          console.log(`${etiqueta}: ${r.ms} ms por imagen (máximo 35)${gesto === "arrastre" ? `, ${movido} px` : `, zoom ×${zoom.toFixed(2)}`}`);
          await p.close();
          return [r.ms];
        });
        if (gesto === "arrastre") check(movido > 100, `el dedo tenía que mover el mapa unos 144 px y lo ha movido ${movido}`);
        else check(zoom > 1.05, `el pellizco tenía que acercar el mapa y el zoom ha quedado en ×${zoom.toFixed(2)}`);
        check(ms < 35, `al ${gesto === "arrastre" ? "arrastrar" : "acercar con dos dedos"} en ${nombre}, cada imagen cuesta ${ms} ms de procesador en un móvil; máximo 35`);
      });
    }
  }

  // Reproducir el día: 24 imágenes de unas 6.000 celdas, menos de 100 ms al pasar de una a la siguiente.
  await part("reproducir", async (check) => {
    let salto = false, horas = "";
    const [ms] = await mejorDe([100], async () => {
      const p = await abrir(open);
      await conCalor(p, "zones", 30);
      const n = p.heatCalls().length;
      await p.press("#heat-play");
      await p.until(() => { const calls = p.heatCalls(); return calls.length > n && calls.at(-1).done && /[?&]frames=(?:1|true)/.test(calls.at(-1).search); }, 15000);
      await p.page.waitForFunction(() => document.querySelectorAll('#heat-hours [data-heat-hour][aria-pressed="true"]').length === 2, null, { timeout: 15000 });
      await imagen(p);
      await p.page.waitForTimeout(60);
      const list = await tareas(p.page, () => p.page.evaluate(() => new Promise((done) => {
        const root = document.querySelector("#heat-hours");
        const estado = () => [...root.querySelectorAll("[data-heat-hour]")].map((b) => b.getAttribute("aria-pressed")).join("");
        const antes = estado(); let fired = false;
        const mo = new MutationObserver(() => {
          if (!fired && estado() !== antes) { fired = true; window.__salto = true; mo.disconnect(); requestAnimationFrame(() => requestAnimationFrame(done)); }
        });
        mo.observe(root, { subtree: true, attributes: true, attributeFilter: ["aria-pressed"] });
        setTimeout(() => { if (!fired) { mo.disconnect(); done(); } }, 5000);
      })));
      salto = await p.page.evaluate(() => Boolean(window.__salto));
      horas = await p.page.evaluate(() => [...document.querySelectorAll('#heat-hours [data-heat-hour][aria-pressed="true"]')].map((b) => b.dataset.heatHour).join(","));
      const ms = Math.round(suma(list));
      console.log(`reproducir: ${ms} ms por imagen (máximo 100)`);
      await p.close();
      return [ms];
    });
    check(salto, "al reproducir el día no cambia de imagen");
    check(horas.split(",").filter(Boolean).length === 2, `al reproducir, las horas marcadas no son dos: «${horas}»`);
    check(ms < 100, `al pasar de una imagen a la siguiente reproduciendo, la página trabaja ${ms} ms en un móvil; máximo 100`);
  });

  // Lo que no se ve no cuesta: con el terreno, arrastrar cuesta lo mismo que antes de abrir el calor (20 %).
  await part("sin ver · terreno", async (check) => {
    const p = await abrir(open);
    await p.page.evaluate(() => document.querySelector("#map-stage").scrollIntoView({ block: "center" }));
    await p.frame(); await p.painted();
    const antes = Math.min((await arrastra(p)).ms, (await arrastra(p)).ms);
    await p.press("#map-tab-heat");
    await esperarDatos(p, "zones", 7);
    await p.press('[data-heat-days="30"]');
    await esperarDatos(p, "zones", 30);
    await p.press("#map-tab-terrain");
    await p.page.waitForTimeout(150);
    await p.frame(); await p.painted();
    const despues = Math.min((await arrastra(p)).ms, (await arrastra(p)).ms);
    console.log(`arrastrar con el terreno: ${antes} ms antes de abrir el calor, ${despues} ms después (máximo ${Math.round(antes * 1.2)})`);
    check(antes > 0, "no se ha podido medir el arrastre del terreno antes del calor");
    check(despues <= antes * 1.2, `con la pestaña del terreno, arrastrar cuesta ${despues} ms por imagen frente a ${antes} antes de abrir el calor (máximo 20 % más)`);
    await p.close();
  });

  // Con el calor, los marcadores no se recolocan.
  await part("sin ver · marcadores", async (check) => {
    const p = await abrir(open);
    await conCalor(p, "zones", 7);
    await p.page.evaluate(() => {
      window.__movidos = 0;
      const root = document.querySelector("#markers");
      window.__obs = new MutationObserver((list) => {
        for (const m of list) {
          if (m.type === "attributes" && m.target instanceof Element && m.target.classList.contains("marker") && (m.attributeName === "style" || m.attributeName === "transform")) window.__movidos++;
          if (m.type === "childList") window.__movidos += m.addedNodes.length + m.removedNodes.length;
        }
      });
      window.__obs.observe(root, { subtree: true, childList: true, attributes: true, attributeFilter: ["style", "transform"] });
    });
    await p.page.evaluate(() => document.querySelector("#map-stage").scrollIntoView({ block: "center" }));
    await arrastra(p);
    const movidos = await p.page.evaluate(() => { window.__obs.disconnect(); return window.__movidos; });
    console.log(`marcadores recolocados con el calor: ${movidos}`);
    check(movidos === 0, `con el mapa de calor abierto se han recolocado marcadores ${movidos} veces al arrastrar`);
    await p.close();
  });
});
