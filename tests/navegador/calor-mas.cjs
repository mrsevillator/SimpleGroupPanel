// Prueba de navegador de la parte 12 de CONTRATOS.md: el mapa de calor, segunda mitad (K10 a K17 y K20).
"use strict";
const { bench, HANG, copy } = require("./banco.cjs");
const { W, HOUR, SIZE, NOW, HEAT, SITES, PEOPLE, LAKE, cellAt, encode, decode, encodeRuns, decodeRuns, answer, frames, openHeat, settled, untouched, walkedBut, spot, ink } = require("./calor-datos.cjs");

const flat = (s) => String(s ?? "").replace(/\s+/g, " ").trim();
const text = (p, s) => p.page.locator(s).first().innerText().then(flat);
const seen = (p, s) => p.page.locator(s).first().isVisible();
const rows = (p) => p.page.locator("#heat-list li").evaluateAll((all) => all.map((n) => n.innerText.replace(/\s+/g, " ").trim()));
const enter = async (p, s) => { await p.press(s); await settled(p); };
// Lo que no pide nada al central: solo se vuelve a dibujar.
const redraw = async (p, s) => { await p.press(s); await p.frame(); await p.painted(); };
const integer = (n) => Math.round(n).toLocaleString("es-ES", { useGrouping: "always" });
const light = ([r, g, b, a]) => (.2126 * r + .7152 * g + .0722 * b) * a / 255;
const chosenHours = (p) => p.page.locator('#heat-hours [data-heat-hour][aria-pressed="true"]').evaluateAll((all) => all.map((b) => Number(b.dataset.heatHour)));
const say = (value) => JSON.stringify(value);
// Cambia el dibujo de una vista y deja lo demás como está.
const drawn = (view, picture) => (body, q) => q.view === view && !q.frames ? { ...body, picture: { ...body.picture, ...picture } } : body;
const bare = { size: SIZE, cols: W / SIZE, unit: 1, cells: [] };
const upTo = (m) => Array.from({ length: m }, (_, i) => i);
// Cuántos píxeles pintados hay a menos de `r` de un punto del mundo.
const mass = (p, x, z, r) => p.page.evaluate(([a, b, r]) => {
  const canvas = document.querySelector("#heat-layer"), box = canvas.getBoundingClientRect(), stage = document.querySelector("#map-stage").getBoundingClientRect(), at = project(mapView(), a, b), k = canvas.width / box.width;
  const { data } = canvas.getContext("2d").getImageData(Math.round((stage.left + at.x - box.left) * k - r), Math.round((stage.top + at.y - box.top) * k - r), 2 * r, 2 * r);
  let n = 0; for (let i = 3; i < data.length; i += 4) if (data[i] > 100) n++;
  return n;
}, [x, z, r]);
// Lo distintos que son dos colores (en OKLab, por cien) para quien no ve bien el rojo o el verde (Machado y otros, 2009).
const EYES = [[[.152286, 1.052583, -.204868], [.114503, .786281, .099216], [-.003882, -.048116, 1.051998]], [[.367322, .860646, -.227968], [.280085, .672501, .047413], [-.01182, .04294, .968881]]];
function apart(a, b) {
  const by = (m, v) => m.map((row) => row.reduce((sum, k, i) => sum + k * v[i], 0)), linear = (c) => c.slice(0, 3).map((v) => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
  const lab = (v) => by([[.2104542553, .793617785, -.0040720468], [1.9779984951, -2.428592205, .4505937099], [.0259040371, .7827717662, -.808675766]],
    by([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566], [.0883024619, .2817188376, .6299787005]], v.map((n) => Math.max(0, n))).map(Math.cbrt));
  return Math.min(...EYES.map((eye) => { const p = lab(by(eye, linear(a))), q = lab(by(eye, linear(b))); return 100 * Math.hypot(...p.map((v, i) => v - q[i])); }));
}
const mean = (list) => [0, 1, 2].map((i) => list.reduce((sum, c) => sum + c[i], 0) / list.length);
// Lo que dice «Qué hay aquí» en un punto del mundo.
async function here(p, x, z) {
  await p.page.mouse.move(5, 5); await p.frame();
  await p.page.mouse.move(...await spot(p, x, z), { steps: 2 }); await p.until(() => seen(p, "#heat-tip"), 3000);
  return text(p, "#heat-tip");
}

bench("MAPA DE CALOR, SEGUNDA MITAD", async ({ open, part }) => {
  await part("K10", async (check) => {
    // Los metros no son los del dibujo: así las líneas son largas y se puede mirar cada una.
    const near = { t: NOW, x: 9024, z: 10016, from: [3000, 10016], meters: 120 }, far = { ...near, z: 6048, from: [3000, 6048], meters: 480 }, blind = { t: NOW, x: 12000, z: 12000, from: null, meters: null };
    const p = await openHeat(open, { change: drawn("fights", { grid: bare, kills: [near, far, blind] }) });
    await enter(p, '[data-heat-view="fights"]');
    const along = ({ x, z, from }, shift = 0) => ink(p, upTo(90).map((i) => [from[0] + (x - from[0]) * (i + 3) / 100, z + shift])), share = (list) => list.filter((c) => c?.[3] > 100).length / list.length;
    check(share(await along(near)) === 0, "en «Dónde se pelea» no hay líneas");
    await redraw(p, '[data-heat-mode="1"]');
    const a = await along(near), b = await along(far);
    check(share(a) > .97, `una línea seguida de quien dispara a quien muere: pintada en un ${integer(100 * share(a))} %`);
    check(share(b) > .3 && share(b) < .85, `a más de 300 m, la línea va a trazos: pintada en un ${integer(100 * share(b))} %`);
    check(share(await along(near, 600)) === 0 && share(await along(far, -600)) === 0, "no hay más líneas que las de las muertes");
    const colours = [a, b].map((list) => mean(list.filter((c) => c[3] > 200)));
    check(apart(...colours) > 8, `los dos colores se distinguen sin ver bien el rojo ni el verde: ${colours.map((c) => c.map(Math.round))}`);
    for (const [name, kill] of [["de cerca", near], ["de lejos", far]]) {
      const ends = [await mass(p, kill.x, kill.z, 7), await mass(p, ...kill.from, 7)];
      check(ends[0] > 1.6 * ends[1], `${name}: el final, donde muere, va marcado (${ends[0]} píxeles, y ${ends[1]} en el otro)`);
    }
    check(await mass(p, blind.x, blind.z, 6) > 20 && await mass(p, blind.x, blind.z, 6) === await mass(p, blind.x, blind.z, 30), "si no se sabe desde dónde, solo el punto");
    await p.close();
    const q = await openHeat(open, { change: (body) => ({ ...body, picture: { ...body.picture, kills: [] } }) }), site = [SITES[2].x, SITES[2].z];
    await enter(q, '[data-heat-view="fights"]'); const [bright] = await ink(q, [site]);
    await redraw(q, '[data-heat-mode="1"]'); const [dim] = await ink(q, [site]);
    check(dim[3] > 0 && light(dim) < .8 * light(bright), `debajo de las líneas, el calor va apagado: ${light(bright).toFixed()} y ${light(dim).toFixed()}`);
    await q.close();
  });

  await part("K11", async (check) => {
    const stops = [{ n: 1, x: 3008, z: 6048, base: null }, { n: 2, x: 12000, z: 6048, base: null }], links = [{ a: 1, b: 2, times: 12, players: 9, seconds: 1800, meters: 8992 }];
    // Puede ir curva: la busca un poco a cada lado.
    const crossed = async (p) => { let n = 0; for (const t of [.15, .3, .45, .6, .75]) { const x = 3008 + 8992 * t; if ((await ink(p, upTo(61).map((i) => [x, 6048 + (i - 30) * 60]))).some((c) => c?.[3] > 150)) n++; } return n; };
    const p = await openHeat(open, { change: drawn("spawns", { grid: bare, links, stops }) }); await enter(p, '[data-heat-view="spawns"]');
    check(await crossed(p) === 5, `una flecha de donde aparece a donde está a la media hora: se ve en ${await crossed(p)} de 5 trozos`);
    // Lo gruesa que es cerca de cada extremo.
    const thick = async (x) => Math.max(...await Promise.all([400, 500, 600, 700].map(async (d) => (await ink(p, upTo(121).map((i) => [x + (x > W / 2 ? -d : d), 6048 + (i - 60) * 13]))).filter((c) => c?.[3] > 100).length)));
    const ends = [await thick(12000), await thick(3008)];
    check(ends[0] > 1.3 * ends[1], `la punta va en el destino: de gruesa, ${ends[0]}, y ${ends[1]} en la salida`);
    await p.close();
    const q = await openHeat(open, { change: drawn("spawns", { grid: bare, links: [], stops: [] }) }); await enter(q, '[data-heat-view="spawns"]');
    check(await crossed(q) === 0, "sin viajes no hay flechas"); await q.close();
  });

  await part("K12 · huecos", async (check) => {
    const holes = [[5024, 6048, 1500], [9056, 10528, 1100], [3040, 11552, 800], [12512, 8032, 700], [13024, 12000, 600], [8032, 3040, 550], [2016, 3040, 500], [11040, 13536, 450], [13536, 5536, 400], [6048, 13024, 350]].map(([x, z, r]) => ({ x, z, r }));
    const p = await openHeat(open, { change: (body) => ({ ...body, summary: { ...body.summary, walked: walkedBut(holes) } }) }), asked = p.heatCalls().length;
    await redraw(p, '[data-heat-mode="1"]');
    const list = await rows(p), radii = list.map((row) => Number(row.match(/([\d.]+) m\b/)?.[1].replace(".", "")));
    check(p.heatCalls().length === asked, "«Sin pisar» no pide nada");
    check(list.length === 8 && list.every((row) => /sin nadie a la redonda/i.test(row)), `los ocho huecos más grandes: ${say(list)}`);
    check(radii.every((r, i) => Math.abs(r - holes[i].r) <= 70), `cuánto miden, de más a menos: ${radii}`);
    const marks = await p.page.locator("#heat-marks [data-heat-item]").evaluateAll((all) => all.map((n) => { const r = n.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }));
    const tops = await Promise.all(holes.slice(0, 8).map((h) => spot(p, h.x, h.z)));
    check(marks.length === 8 && marks.every(([x, y], i) => Math.hypot(x - tops[i][0], y - tops[i][1]) < 5), `los números, en su sitio: ${say(marks)}`);
    const big = holes[0], [middle, edge, second, trodden, water] = await ink(p, [[big.x, big.z - 200], [big.x + 1150, big.z], [holes[1].x, holes[1].z - 200], [7500, 8500], [9000, 700]]);
    check([middle, edge, second].every((c) => c[3] > 0 && c[2] > c[0]), `los huecos van en azul: ${say([middle, edge, second])}`);
    check(light(middle) > 1.15 * light(edge) && light(middle) > light(second), `más fuerte cuanto más lejos de la huella: ${[middle, edge, second].map((c) => light(c).toFixed())}`);
    check(trodden[3] === 0 && water[3] === 0, `lo pisado y el mar no se pintan: ${say([trodden, water])}`);
    const ring = async (r) => (await ink(p, upTo(120).map((i) => [big.x + Math.cos(i / 60 * Math.PI) * r, big.z + Math.sin(i / 60 * Math.PI) * r]))).filter((c) => c[0] > 150).length;
    check(await ring(radii[0]) > 30 && await ring(radii[0] - 260) === 0, `cada hueco, con su círculo: ${await ring(radii[0])} de 120 puntos`);
    await p.close();
  });

  await part("K12 · qué es mar", async (check) => {
    const at = { x: 7008, z: 736, r: 600 }, cols = W / SIZE, strip = new Set(upTo(cols * cols).filter((i) => { const x = (i % cols + .5) * SIZE, z = (Math.floor(i / cols) + .5) * SIZE; return z < 1500 ? Math.hypot(x - at.x, z - at.z) > at.r : z < 4000; }));
    const cases = [["con mar, no", {}, walkedBut([at]), at, false], ["sin imagen, todo es tierra", { image: false }, walkedBut([at]), at, true],
      ["un lago que no llega al borde es tierra", {}, walkedBut([{ ...LAKE, r: LAKE.r - 50 }]), LAKE, true], ["si por lo liso anda mucha gente, no es mar", {}, { size: SIZE, cols, cells: encodeRuns(strip) }, at, true]];
    for (const [name, more, walked, { x, z }, land] of cases) {
      const p = await openHeat(open, { ...more, change: (body) => ({ ...body, summary: { ...body.summary, walked } }) });
      await redraw(p, '[data-heat-mode="1"]');
      check((await ink(p, [[x, z - 150]]))[0][3] > 0 === land, name); await p.close();
    }
    // Una esquina de bosque sin pisar, casi del color del agua.
    const p = await openHeat(open, { image: "satellite" }); await redraw(p, '[data-heat-mode="1"]');
    const woods = await ink(p, [[900, 14600], [1500, 13000], [3000, 14200], [600, 11800], [3600, 12200]]), water = await ink(p, [[2000, 700], [7000, 900], [12000, 600]]);
    check(woods.every((c) => c[3] > 0), `un bosque oscuro no es mar: ${say(woods)}`);
    check(water.every((c) => c[3] === 0), `el mar no cuenta aunque nadie lo pise: ${say(water)}`);
    const said = Number((await text(p, "#heat-glance")).match(/(\d+)\s*%/)?.[1]), real = 100 * untouched(answer({ view: "zones", days: 7 }));
    check(Math.abs(said - real) <= 1.5, `sin pisar: dice ${said} % y es ${real.toFixed(1)} %`);
    await p.close();
  });

  await part("K13 · lista y mapa", async (check) => {
    const h = 3600, changes = [[212 * h, 31 * h], [40 * h, 100 * h], [138 * h, 100 * h], [5 * h, 0]].map(([now, before], i) => ({ x: SITES[i].x, z: SITES[i].z, base: null, now, before }));
    const p = await openHeat(open, { change: (body) => body.compare ? { ...body, picture: { ...body.picture, changes } } : body });
    await enter(p, "#heat-compare");
    check(p.lastAsked().compare && await p.page.locator("#heat-compare").getAttribute("aria-pressed") === "true", "«Comparar» lo pide y queda pulsado");
    const list = await rows(p), wanted = ["×7", "−60 %", "+38 %", "nuevo"], under = ["31 h antes · 212 h ahora", "100 h antes · 40 h ahora", "100 h antes · 138 h ahora", "0 min antes · 5 h ahora"];
    check(list.length === 4 && list.every((row, i) => row.includes(wanted[i]) && row.includes(under[i])), `lo que cambia cada sitio: ${say(list)}`);
    const { grid, before } = answer({ view: "zones", days: 7, compare: true }).picture, now = decode(grid), old = decode(before), diff = SITES.map(({ x, z }) => (now.get(cellAt(x, z)) || 0) - (old.get(cellAt(x, z)) || 0));
    const more = diff.indexOf(Math.max(...diff)), less = diff.indexOf(Math.min(...diff)), [up, down] = await ink(p, [more, less].map((i) => [SITES[i].x, SITES[i].z]));
    check(diff[more] > 0 && diff[less] < 0 && up[0] > up[2] + 40 && down[2] > down[0] + 40, `naranja donde hay más y azul donde hay menos: ${say([up, down])}`);
    const scale = await p.page.locator("#heat-legend i").evaluate((n) => getComputedStyle(n).backgroundImage.match(/rgb\([^)]+\)/g).map((c) => c.match(/\d+/g).map(Number))), cold = scale[0], warm = scale.at(-1);
    check(cold[2] > cold[0] && warm[0] > warm[2] && /^menos.*más/i.test(await text(p, "#heat-legend")), `y así lo cuenta la leyenda: ${say([cold, warm])}`);
    await p.close();
  });

  await part("K13 · cuándo sale", async (check) => {
    const p = await openHeat(open), button = p.page.locator("#heat-compare");
    for (const [days, name] of [[1, "Comparar con ayer"], [30, "Comparar con los 30 días de antes"], [7, "Comparar con los 7 días de antes"]]) { await enter(p, `[data-heat-days="${days}"]`); check(await text(p, "#heat-compare") === name, `con ${days}: «${await text(p, "#heat-compare")}»`); }
    for (const [view, mode, out] of [["zones", 0, true], ["zones", 1, false], ["paths", 0, false], ["fights", 0, true], ["fights", 1, false], ["loot", 0, true], ["spawns", 0, true]]) {
      if (!mode) await enter(p, `[data-heat-view="${view}"]`); else await redraw(p, '[data-heat-mode="1"]');
      check(await button.isVisible() === out, `${view}, manera ${mode}: «Comparar» ${out ? "tiene que verse" : "no sale"}`);
    }
    await enter(p, "#heat-compare"); await enter(p, '[data-heat-view="paths"]'); check(!p.lastAsked().compare, "en Rutas no se pide comparar");
    await p.close();
    const first = NOW - 5 * 24 * HOUR, q = await openHeat(open, { change: (body) => ({ ...body, first, comparable: false }) }), said = await text(q, "#heat-compare");
    check(await q.page.locator("#heat-compare").isDisabled() && /\b31\b/.test(said), `con cinco días de datos, dice desde cuándo se podrá, el 31: «${said}»`);
    await q.close();
    const r = await openHeat(open, { change: (body) => ({ ...body, comparable: false, progress: { done: 200, of: 336 } }) }), counting = await text(r, "#heat-compare");
    check(await r.page.locator("#heat-compare").isDisabled() && /contando/i.test(counting), `con días de sobra pero sin contar, lo dice en vez de dar una fecha pasada: «${counting}»`);
    await r.close();
  });

  await part("K13 · ida y vuelta", async (check) => {
    const p = await openHeat(open), same = async (when) => {
      const on = await p.page.locator("#heat-compare").getAttribute("aria-pressed") === "true", told = await text(p, "#heat-legend");
      check(on === /antes/i.test(told), `${when}: el botón dice ${on ? "comparar" : "sin comparar"} y la leyenda «${told}»`);
    };
    await enter(p, "#heat-compare"); await same("al comparar");
    await redraw(p, '[data-heat-mode="1"]'); await enter(p, "#refresh"); await enter(p, '[data-heat-mode="0"]');
    await same("tras pasar por «Sin pisar» y actualizar");
    await p.close();
  });

  await part("K13 · totales y unidades", async (check) => {
    const p = await openHeat(open), total = (grid) => [...decode(grid).values()].reduce((a, b) => a + b, 0) * grid.unit;
    await enter(p, "#heat-compare");
    const { grid, before } = answer({ view: "zones", days: 7, compare: true }).picture, now = total(grid) / 3600, then = total(before) / 3600, note = await text(p, "#heat-note");
    check(note.includes(integer(now)) && note.includes(integer(then)) && /%/.test(note), `la nota dice cuánto ha cambiado el total (${integer(now)} h ahora, ${integer(then)} h antes): «${note}»`);
    await enter(p, '[data-heat-view="loot"]');
    if (await p.page.locator("#heat-compare").getAttribute("aria-pressed") !== "true") await enter(p, "#heat-compare");
    check(/\d+ (vez|veces) antes/.test((await rows(p))[0]), `en Saqueo, lo de antes y lo de ahora llevan su unidad: «${(await rows(p))[0]}»`);
    await p.close();
  });

  await part("K14 · elegir", async (check) => {
    const p = await openHeat(open), button = (h) => p.page.locator(`#heat-hours [data-heat-hour="${h}"]`), middle = async (h) => { const b = await button(h).boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2]; };
    const now = async (when, start, end, hours, label) => {
      await settled(p); const q = p.lastAsked(), on = await chosenHours(p), said = await text(p, "#heat-hours-text");
      check(q.start === start && q.end === end && say(on) === say(hours) && said === label, `${when}: pide de ${q.start} a ${q.end}, marca ${on} y dice «${said}»`);
    };
    const high = await p.page.locator("#heat-hours [data-heat-hour]").evaluateAll((all) => all.map((b) => b.firstElementChild.getBoundingClientRect().height));
    check(high.length === 24 && PEOPLE.every((a, i) => PEOPLE.every((b, j) => a <= b || high[i] > high[j])), `la barra de cada hora, tan alta como su gente: ${high.map(Math.round)}`);
    check(Math.max(...high) > 20, `y se distinguen: la mayor mide ${Math.max(...high)} px`);
    await now("de entrada", 0, 24, upTo(24), "Todo el día");
    await p.press('[data-heat-hour="20"]'); await now("al pulsar una", 20, 21, [20], "20:00 a 21:00");
    for (const [from, to] of [[18, 22], [21, 17]]) {
      const asked = p.heatCalls().length, [a, b] = [Math.min(from, to), Math.max(from, to)], hours = upTo(24).slice(a, b + 1);
      await p.page.mouse.move(...await middle(from)); await p.page.mouse.down(); await p.page.mouse.move(...await middle(to), { steps: 6 });
      check(p.heatCalls().length === asked && say(await chosenHours(p)) === say(hours), `al arrastrar de ${from} a ${to} se ve el tramo y no se pide nada hasta soltar`);
      await p.page.mouse.up(); await now(`al arrastrar de ${from} a ${to}`, a, b + 1, hours, `${a}:00 a ${b + 1}:00`);
      check(p.heatCalls().length === asked + 1, "al soltar se pide una sola vez");
    }
    await p.press('[data-heat-hour="8"]'); await settled(p); const asked = p.heatCalls().length;
    await p.page.keyboard.press("ArrowRight"); await p.page.keyboard.press("ArrowRight");
    check(p.heatCalls().length === asked && await button(10).evaluate((b) => b === document.activeElement), "las flechas mueven el foco sin elegir");
    await p.page.keyboard.press("Enter"); await now("con Intro", 10, 11, [10], "10:00 a 11:00");
    await p.page.keyboard.press("Shift+ArrowRight"); await p.page.keyboard.press("Shift+ArrowRight"); await now("con Mayús y flechas", 10, 13, [10, 11, 12], "10:00 a 13:00");
    await enter(p, '[data-heat-view="loot"]'); await now("al cambiar de vista", 10, 13, [10, 11, 12], "10:00 a 13:00");
    await p.close();
  });

  await part("K14 · todo el día", async (check) => {
    const p = await openHeat(open), all = p.page.locator("#heat-all-day");
    check(await all.isDisabled(), "con el día entero, «Todo el día» no hace nada: va apagado");
    await enter(p, '[data-heat-hour="20"]');
    check(!await all.isDisabled() && /todo|24 h/i.test(await all.innerText()), `con horas elegidas se lee lo que hace: «${await all.innerText()}»`);
    const glance = await text(p, "#heat-glance"); check(glance.match(/(\d{2}):00/)?.[1] === "20", `la hora con más gente es de las elegidas (las 20): «${glance}»`);
    await all.click(); await settled(p); check(p.lastAsked().start === 0 && p.lastAsked().end === 24, "vuelve al día entero");
    await p.close();
  });

  await part("K14 · otro servidor", async (check) => {
    const two = ({ recorded }) => ({ ...recorded, servers: [...recorded.servers.filter((s) => s.id !== "nexo-2"), { ...copy(recorded.servers[0]), id: "nexo-2", name: "Otro" }] });
    const p = await openHeat(open, { answers: { "GET /api/servers": two, "GET /api/servers/nexo-2/heat": HANG } });
    await p.page.locator("#server-select").selectOption("nexo-2"); await p.until(() => p.calls.some((c) => c.path === "/api/servers/nexo-2/heat")); await p.frame();
    const high = await p.page.locator("#heat-hours [data-heat-hour]").evaluateAll((all) => all.map((b) => b.firstElementChild.getBoundingClientRect().height));
    check(Math.max(...high) - Math.min(...high) < 1, `no quedan las barras del servidor anterior: ${high.map(Math.round)}`);
    await p.close();
  });

  await part("K15", async (check) => {
    const p = await openHeat(open, { clock: true }), day = frames({ view: "zones", days: 7 }), first = (k) => day[k].picture.places.length ? `${integer(day[k].picture.places[0].x)} · ${integer(day[k].picture.places[0].z)}` : "";
    const before = await rows(p), asked = p.heatCalls().length, name = () => p.page.locator("#heat-play").getAttribute("aria-label"), top = async () => Math.max(...(await ink(p, SITES.map((s) => [s.x, s.z]))).map(light));
    await p.press("#heat-play"); await settled(p);
    const q = p.lastAsked(); check(p.heatCalls().length === asked + 1 && q.frames && q.view === "zones" && q.days === 7, `pide las 24 de una vez: ${p.heatCalls().at(-1).search}`);
    const lights = [];
    for (let k = 0; k < 24; k++) {
      const on = await chosenHours(p), list = await rows(p);
      check(say(on) === say(k === 23 ? [0, 23] : [k, k + 1]), `imagen ${k}: marca ${on}`);
      if (day[k].picture.places[0]?.base === null) check(list[0].includes(first(k)), `imagen ${k}: la lista es la suya: «${list[0]}», y tocaba ${first(k)}`);
      if (!day[k].picture.places.length) check(list.length === 1 && /no hay/i.test(list[0]), `imagen ${k}: no hay nadie: ${say(list)}`);
      lights.push(await top()); await p.advance(600, 600); await p.frame(); await p.painted(); // `frame` adelanta los otros 50 ms.
    }
    check(lights[20] > 1.3 * lights[1] && lights[20] > 1.3 * lights[8], `la escala es la misma en las 24: a las 21 hay diez veces más gente que a la 1 y se ve más claro (${lights.map(Math.round)})`);
    check(await name() === "Reproducir el día" && (await chosenHours(p)).length === 24 && say(await rows(p)) === say(before), "al acabar vuelve lo que se estaba viendo");
    await p.close();
  });

  await part("K15 · parar", async (check) => {
    const p = await openHeat(open, { clock: true }), name = () => p.page.locator("#heat-play").getAttribute("aria-label"), tick = async (ms) => { await p.advance(ms, 650); await p.frame(); };
    const start = async () => { await p.press("#heat-play"); await settled(p); }, over = async (how) => { const at = await chosenHours(p); await tick(1950); check(await name() === "Reproducir el día" && at.length === 24 && (await chosenHours(p)).length === 24, `${how}: se para y vuelve el día entero`); };
    await start(); await tick(1300); await p.press("#heat-play"); const at = await chosenHours(p); await tick(2600);
    check(say(at) === "[2,3]" && say(await chosenHours(p)) === say(at) && await name() === "Seguir", `en pausa no pasa de imagen: ${at} y ${await chosenHours(p)}`);
    await p.press("#heat-play"); await tick(650); check(say(await chosenHours(p)) === "[3,4]", "al seguir, continúa donde estaba");
    await p.press('[data-heat-days="1"]'); await settled(p); check(p.lastAsked().days === 1 && !p.lastAsked().frames, "un mando hace lo suyo"); await over("al tocar el periodo");
    await start(); await tick(650); await p.press("#zoom-in"); await p.frame(); await over("al acercar");
    await start(); await tick(650); await p.press("#map-tab-terrain"); await p.frame(); await p.press("#map-tab-heat"); await settled(p); await over("al ir al terreno y volver");
    await p.close();
    let slow = false;
    const q = await openHeat(open, { change: (body, r) => r.frames ? slow = HANG : body }); await q.press("#heat-play"); await q.until(() => slow === HANG);
    check(await q.page.locator("#heat-play").getAttribute("aria-label") === "Cancelar", "mientras llega se puede cancelar"); await q.press("#heat-play"); await q.frame();
    check(await q.page.locator("#heat-play").getAttribute("aria-label") === "Reproducir el día" && (await rows(q)).length > 3, "al cancelar queda lo que se veía"); await q.close();
  });

  await part("K16", async (check) => {
    const { summary } = answer({ view: "zones", days: 7 }), p = await openHeat(open), said = await text(p, "#heat-glance");
    check(said.includes("21:00") && said.includes(`${summary.players} jugadores distintos`) && said.includes(`${summary.deaths} muertes`), `hora, jugadores y muertes: «${said}»`);
    check(said.includes(`${summary.killed} entre jugadores, la mitad a menos de ${summary.meters} m`), `las que son entre jugadores y a qué distancia: «${said}»`);
    const percent = Number(said.match(/(\d+) %/)?.[1]), real = 100 * untouched(answer({ view: "zones", days: 7 }));
    check(Math.abs(percent - real) <= 1.5, `sin pisar: dice ${percent} % y es ${real.toFixed(1)} %`);
    await enter(p, '[data-heat-view="loot"]'); check(await text(p, "#heat-glance") === said, "no cambia con la vista"); await p.close();
    const only = (more) => async (image) => { const q = await openHeat(open, { image, change: (body) => ({ ...body, summary: { ...body.summary, ...more } }) }), out = await text(q, "#heat-glance"); await q.close(); return out; };
    const one = await only({ players: 1, deaths: 1, killed: 1, meters: 40 })(true), nobody = await only({ players: null, deaths: 3, killed: 0, meters: null })(false);
    check(/\b1 jugador distinto\b/.test(one) && /\b1 muerte\b/.test(one) && !/la mitad/.test(one), `en singular: «${one}»`);
    check(!/%/.test(nobody) && !/null|NaN|entre jugadores/.test(nobody), `sin imagen no hay parte sin pisar, y lo que no se sabe no se inventa: «${nobody}»`);
  });

  await part("K17", async (check) => {
    const p = await openHeat(open), site = SITES[2], sum = (grid, how) => { let out = 0; for (const [i, n] of decode(grid)) if (Math.hypot((i % grid.cols + .5) * grid.size - site.x, (Math.floor(i / grid.cols) + .5) * grid.size - site.z) <= 250) out = how(out, n); return out; };
    const add = (a, b) => a + b, most = (a, b) => Math.max(a, b), body = (view, more) => answer({ view, days: 7, ...more }).picture;
    const hours = integer(sum(body("zones").grid, add) * 30 / 3600), zones = await here(p, site.x, site.z);
    check(zones.includes(`${hours} h jugadas`) && /250 m/.test(zones), `las horas jugadas a 250 m (${hours}): «${zones}»`);
    const at = zones.match(/([\d.]+) · ([\d.]+)/)?.slice(1).map((n) => Number(n.replace(".", ""))) || []; check(Math.hypot(at[0] - site.x, at[1] - site.z) < 40, `y las coordenadas: «${zones}»`);
    for (const [view, how, wanted] of [["paths", most, (n) => `Han pasado ${n} veces por un mismo punto`], ["loot", most, (n) => `Han cogido algo ${n} veces en un mismo punto`], ["fights", add, (n) => `${n} golpes y muertes`]]) {
      await enter(p, `[data-heat-view="${view}"]`); const n = integer(sum(body(view).grid, how)), said = await here(p, site.x, site.z);
      check(said.includes(wanted(n)), `${view}: «${said}», y tocaba «${wanted(n)}»`);
    }
    await enter(p, '[data-heat-view="zones"]'); await enter(p, "#heat-compare");
    const both = body("zones", { compare: true }), [now, then] = [both.grid, both.before].map((grid) => integer(sum(grid, add) * 30 / 3600)), said = await here(p, site.x, site.z);
    check(said.includes(`${then} h antes`) && said.includes(`${now} h ahora`), `al comparar, lo de antes (${then} h) y lo de ahora (${now} h): «${said}»`);
    await p.page.mouse.move(5, 5); await p.frame(); check(!await seen(p, "#heat-tip"), "al salir del mapa se quita"); await p.close();
  });

  await part("K17 · sin mentir", async (check) => {
    const p = await openHeat(open), body = answer({ view: "fights", days: 7 }), walked = decodeRuns(body.summary.walked), fought = new Set(decode(body.picture.grid).keys());
    // Un punto pisado sin peleas en 300 m, y otro sin huellas en 300 m.
    const near = (set, x, z) => { for (let a = -320; a <= 320; a += SIZE) for (let b = -320; b <= 320; b += SIZE) if (set.has(cellAt(x + a, z + b))) return true; return false; };
    let quiet, empty; for (let x = 1000; x < 14400; x += 200) for (let z = 2200; z < 14400; z += 200) { if (!quiet && walked.has(cellAt(x, z)) && !near(fought, x, z)) quiet = [x, z]; if (!empty && !near(walked, x, z)) empty = [x, z]; }
    await enter(p, '[data-heat-view="fights"]'); const a = await here(p, ...quiet), b = await here(p, ...empty);
    check(!/nadie ha pasado/i.test(a), `en Combates, donde ha pasado gente sin pelear no se dice que no ha pasado nadie: «${a}»`);
    check(/nadie ha pasado/i.test(b), `donde no hay huellas sí: «${b}»`); await p.close();
    const [x, z] = empty, few = { size: SIZE, cols: W / SIZE, cells: encode(new Map([[cellAt(x, z), 1]])) };
    const q = await openHeat(open, { change: (body) => ({ ...body, picture: { ...body.picture, grid: { ...few, unit: body.picture.grid.unit } } }) });
    const moment = await here(q, x, z); check(/menos de 1 min/.test(moment), `un rato de medio minuto: «${moment}»`);
    await enter(q, '[data-heat-view="fights"]'); const single = await here(q, x, z); check(/\b1 golpe\b/.test(single) && !/golpes|muertes/.test(single), `en singular: «${single}»`);
    await q.close();
    const t = await openHeat(open, { width: 390, height: 844, touch: true }); await t.page.touchscreen.tap(...await spot(t, SITES[4].x, SITES[4].z - 900));
    check(await t.until(() => seen(t, "#heat-tip"), 3000), "en el móvil sale al tocar el mapa"); await t.close();
  });

  await part("K20", async (check) => {
    for (const width of [360, 390, 430]) {
      const p = await openHeat(open, { width, height: 800, touch: true });
      for (const view of ["zones", "paths", "fights"]) {
        if (view !== "zones") await enter(p, `[data-heat-view="${view}"]`);
        const page = await p.page.evaluate(() => {
          const box = (s) => { const r = document.querySelector(s).getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right }; };
          const small = [...document.querySelectorAll("#map-tabs button, #heat-controls button, #heat-base-label, #heat-clock button, #heat-list button, .map-toolbar button")].filter((b) => b.checkVisibility()).map((b) => [b, b.getBoundingClientRect()])
            .filter(([b, r]) => r.height < 43.5 || (r.width < 43.5 && !b.matches("[data-heat-hour]"))).map(([b, r]) => `${b.id || b.innerText || b.dataset.heatHour} ${Math.round(r.width)}×${Math.round(r.height)}`);
          return { wide: document.scrollingElement.scrollWidth - innerWidth, small, controls: box("#heat-controls"), stage: box("#map-stage"), clock: box("#heat-clock"), side: box("#heat-side"), tall: innerHeight };
        });
        const where = `${width} px, ${view}`;
        check(page.wide <= 0, `${where}: sobran ${page.wide} px a lo ancho`);
        check(!page.small.length, `${where}: mandos difíciles de tocar: ${page.small}`);
        check(page.clock.bottom - page.stage.top <= page.tall, `${where}: el mapa y sus horas caben en la pantalla (${Math.round(page.clock.bottom - page.stage.top)} de ${page.tall})`);
        check(page.stage.top - page.controls.top < page.tall / 2 && page.stage.left >= 0 && page.stage.right <= width, `${where}: el mapa se ve entero y sin bajar más de una pantalla`);
        check(page.side.top >= page.stage.bottom, `${where}: la lista va debajo`);
      }
      await p.close();
    }
  });
});
