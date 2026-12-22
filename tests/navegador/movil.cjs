// Prueba de navegador de la parte 4 (Móvil) del contrato.
"use strict";
const { bench, copy } = require("./banco.cjs");

const WIDTHS = [[360, 800], [390, 844], [430, 932]];
const HEADER_MAX = 64;
const TITLE_MAX_TOP = 90;
// Medido en sgpanel/static a 1440×1000 (M7): no debe cambiar en escritorio.
const DESKTOP = { headerH: 56, railW: 230, titleX: 253.75, titleY: 75.09 };

const frames = (page) => page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const M3_FN = `
function cssSel(el) {
  if (!el) return "";
  if (el.id) return "#" + CSS.escape(el.id);
  let path = "", cur = el, depth = 0;
  while (cur && cur.nodeType === 1 && depth < 4) {
    let part = cur.tagName.toLowerCase();
    if (cur.classList.length) part += "." + [...cur.classList].slice(0, 2).map((c) => CSS.escape(c)).join(".");
    const parent = cur.parentElement;
    if (parent) {
      const same = [...parent.children].filter((c) => c.tagName === cur.tagName);
      if (same.length > 1) part += ":nth-of-type(" + (same.indexOf(cur) + 1) + ")";
    }
    path = path ? part + " " + path : part;
    if (cur.id) { path = "#" + CSS.escape(cur.id) + " " + path; break; }
    cur = parent; depth++;
  }
  return path.trim();
}
function measureScope(root) {
  if (!root) return null;
  const issues = [];
  const seen = new Set();
  const visible = (el) => {
    if (!el || !el.getClientRects().length) return false;
    if (el.closest(".sr-only")) return false;
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) === 0) return false;
      if ((cs.clipPath || "").includes("inset(50%")) return false;
      if (p !== root && /(hidden|clip)/.test(cs.overflow + " " + cs.overflowX + " " + cs.overflowY)) {
        const pr = p.getBoundingClientRect();
        if (pr.width <= 1.5 && pr.height <= 1.5) return false;
      }
    }
    return true;
  };
  const add = (el, ratio, desc) => {
    issues.push({ sel: cssSel(el), ratio, desc });
  };
  const targets = root.querySelectorAll("button, a[href], select, textarea, summary, [role=button], [role=tab], [role=link], [role=option], [role=switch], input:not([type=hidden]), .marker");
  for (const el of targets) {
    if (el.disabled || el.matches(":disabled") || el.getAttribute("aria-disabled") === "true") continue;
    const type = el.getAttribute("type");
    if (el.matches("input") && (type === "checkbox" || type === "radio")) {
      const label = (el.labels && el.labels[0]) || el.closest("label");
      const target = label || el;
      if (!visible(target) || seen.has(target)) continue;
      seen.add(target);
      const r = target.getBoundingClientRect();
      if (r.width + 0.4 < 40 || r.height + 0.4 < 40) {
        add(target, Math.min(r.width / 40, r.height / 40), Math.round(r.width) + "×" + Math.round(r.height) + " px (mín 40×40)");
      }
      continue;
    }
    if (!visible(el)) continue;
    const link = el.matches("a[href], .marker, [role=link]") || (el.matches(".row-link") && !!el.closest("td, p, li, dd, .account-cell"));
    const min = link ? 24 : 40;
    const r = el.getBoundingClientRect();
    if (r.width + 0.4 < min || r.height + 0.4 < min) {
      add(el, Math.min(r.width / min, r.height / min), Math.round(r.width) + "×" + Math.round(r.height) + " px (mín " + min + "×" + min + ")");
    }
  }
  for (const el of root.querySelectorAll("*")) {
    if (!visible(el)) continue;
    const tag = el.tagName;
    if (tag === "SCRIPT" || tag === "STYLE" || tag === "OPTION") continue;
    const cs = getComputedStyle(el);
    let text = false;
    for (const node of el.childNodes) if (node.nodeType === 3 && node.nodeValue.trim()) { text = true; break; }
    if (text) {
      const size = parseFloat(cs.fontSize);
      if (size > 0 && size < 11.95) add(el, size / 12, "texto " + size.toFixed(1) + " px (mín 12)");
    }
    for (const pseudo of ["::before", "::after"]) {
      const pcs = getComputedStyle(el, pseudo);
      const content = pcs.content;
      if (!content || content === "none" || content === "normal" || content === '""' || content === "''") continue;
      const size = parseFloat(pcs.fontSize);
      if (size > 0 && size < 11.95) add(el, size / 12, "texto " + pseudo + " " + size.toFixed(1) + " px (mín 12)");
    }
  }
  for (const el of root.querySelectorAll("input, textarea, select")) {
    if (!visible(el)) continue;
    const type = (el.getAttribute("type") || "text").toLowerCase();
    if (el.matches("input") && ["checkbox", "radio", "hidden", "file", "range", "color"].includes(type)) continue;
    const size = parseFloat(getComputedStyle(el).fontSize);
    if (size < 15.95) add(el, size / 16, "campo de texto a " + size.toFixed(1) + " px (mín 16)");
  }
  issues.sort((a, b) => a.ratio - b.ratio || a.sel.localeCompare(b.sel));
  return { count: issues.length, worst: issues.slice(0, 3) };
}
`;

const M4_FN = `
function overflowScope(root) {
  if (!root) return null;
  const vw = innerWidth;
  const issues = [];
  const visible = (el) => {
    if (!el || !el.getClientRects().length || el.closest(".sr-only")) return false;
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.display === "none" || cs.visibility === "hidden") return false;
      if ((cs.clipPath || "").includes("inset(50%")) return false;
      if (p !== root && /(hidden|clip)/.test(cs.overflow + " " + cs.overflowX + " " + cs.overflowY)) {
        const pr = p.getBoundingClientRect();
        if (pr.width <= 1.5 && pr.height <= 1.5) return false;
      }
    }
    return true;
  };
  for (const el of root.querySelectorAll("*")) {
    if (!visible(el)) continue;
    let text = false, rangeRight = 0, rangeLeft = vw;
    for (const node of el.childNodes) if (node.nodeType === 3 && node.nodeValue.trim()) {
      text = true;
      const range = document.createRange();
      range.selectNodeContents(node);
      const rr = range.getBoundingClientRect();
      if (rr.width > 0 && rr.height > 0) { rangeRight = Math.max(rangeRight, rr.right); rangeLeft = Math.min(rangeLeft, rr.left); }
    }
    if (!text) continue;
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    if (r.width > 0 && r.height > 0 && (rangeRight > vw + 1 || rangeLeft < -1)) {
      issues.push({ sel: cssSel(el), desc: "texto fuera del borde (" + Math.round(rangeLeft) + ".." + Math.round(rangeRight) + " de " + vw + ")" });
    } else if ((cs.overflowX === "hidden" || cs.overflowX === "clip") && el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1) {
      issues.push({ sel: cssSel(el), desc: "texto cortado (" + el.scrollWidth + ">" + el.clientWidth + ")" });
    }
  }
  return { docOverflow: Math.round((document.documentElement.scrollWidth - vw) * 10) / 10, issues };
}
`;

async function viewsOf(p) {
  return p.page.evaluate(() => {
    const views = [...document.querySelectorAll("[role=tab][id^=nav-]")].filter((b) => !b.hidden && !b.closest("[hidden]")).map((b) => {
      const count = b.querySelector(".count");
      const label = Array.from(b.childNodes).filter((n) => n.nodeType !== 1 || !n.classList.contains("count")).map((n) => n.textContent).join("").trim() || b.textContent.trim();
      return { name: b.id.slice(4), label: label.replace(/\s+/g, " ") };
    });
    const bar = document.querySelector("#mobile-nav");
    return { views, barViews: bar ? [...bar.querySelectorAll("[data-view]")].map((b) => b.dataset.view) : [], hasBar: !!bar, hasSheet: !!document.querySelector("#mobile-sections") };
  });
}

async function showView(p, view, barViews) {
  let tapped;
  if (barViews.includes(view)) {
    tapped = await tapAt(p.page, `#mobile-nav [data-view="${view}"]`);
  } else {
    await tapAt(p.page, "#mobile-more");
    const opened = await p.until(() => p.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 1000);
    if (!opened) return false;
    tapped = await tapAt(p.page, `#mobile-sections [data-view="${view}"]`);
  }
  if (!tapped) return false;
  const shown = await p.until(() => p.page.evaluate((name) => {
    const section = document.getElementById("tab-" + name);
    return !!section && !section.hidden && section.getClientRects().length > 0;
  }, view), 1500);
  if (!shown) return false;
  await p.until(async () => p.page.evaluate((name) => {
    const section = document.getElementById("tab-" + name);
    return !section || (!/Cargando/.test(section.innerText) && !section.querySelector('[aria-busy="true"]'));
  }, view), 1500);
  await sleep(35);
  return true;
}

// Texto de nodos de texto visibles cuya caja cae dentro de la franja superior.
const TOP_BAND_FN = `
function topFixed() {
  let max = 0;
  for (const el of document.querySelectorAll("body *")) {
    if (!el.getClientRects().length) continue;
    const cs = getComputedStyle(el);
    if (cs.position !== "fixed" && cs.position !== "sticky") continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.height > innerHeight / 2) continue;
    if (r.top <= 0.5 && r.bottom > 0) max = Math.max(max, r.bottom);
  }
  return Math.round(max * 10) / 10;
}
function visibleTextInTop() {
  const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode, value = node.nodeValue.trim(), parent = node.parentElement;
    if (!value || !parent) continue;
    if (parent.closest(".sr-only, .skip, script, style, noscript")) continue;
    const cs = getComputedStyle(parent);
    if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) === 0) continue;
    if (!parent.getClientRects().length) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const r = range.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    if (r.top >= -1 && r.bottom <= 64.5 && r.right <= innerWidth + 1 && r.left >= -1) out.push(value);
  }
  const pen = document.createElement("canvas").getContext("2d");
  for (const el of document.querySelectorAll("select")) {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el), text = el.selectedOptions[0]?.textContent.trim();
    if (!text || !el.getClientRects().length || r.top < -1 || r.bottom > 64.5 || r.right > innerWidth + 1 || r.left < -1) continue;
    pen.font = cs.font;
    if (pen.measureText(text).width <= r.width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) + 1) out.push(text);
  }
  return out.join(" ");
}
function boxInTop(el) {
  if (!el || !el.getClientRects().length) return null;
  const cs = getComputedStyle(el);
  if (cs.display === "none" || cs.visibility === "hidden") return null;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && r.top >= -1 && r.bottom <= 64.5 && r.left >= -1 && r.right <= innerWidth + 1;
}
`;

async function tapLocator(page, selector) {
  const loc = page.locator(selector).first();
  if (await loc.count() === 0) return false;
  try { await loc.scrollIntoViewIfNeeded(); await loc.tap(); return true; } catch { return false; }
}

async function tapAt(page, selector) {
  const pos = await page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el || !el.getClientRects().length) return null;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1 || r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) return null;
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  }, selector);
  if (!pos) return false;
  await page.touchscreen.tap(pos.x, pos.y);
  return true;
}

bench("MOVIL", async ({ open, check, part, recorded }) => {
  const stateBody = recorded["GET /api/servers/nexo-1/state"].body;
  const serverName = recorded["GET /api/servers"].body.servers[0].name;
  const openIncidents = (stateBody.incidents?.open_critical || 0) + (stateBody.incidents?.open_warning || 0) + (stateBody.incidents?.open_info || 0);
  const allPerms = recorded["GET /api/me"].body.perms.slice();
  const restrictedPerms = allPerms.filter((p) => p !== "chat.use" && p !== "incidents.view");

  // M1. Cabecera corta y contenido fijo arriba.
  await part("M1", async (check) => {
    await Promise.all(WIDTHS.map(async ([width, height]) => {
      const p = await open({ width, height, touch: true });
      try {
        await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
        const first = await p.page.evaluate((fn) => {
          const f = new Function(fn + "; return { fixed0: topFixed(), band: visibleTextInTop(), titleTop: (() => { const h = document.querySelector('.view:not([hidden]) h1'); return h ? Math.round(h.getBoundingClientRect().top * 10) / 10 : null; })(), search: boxInTop(document.querySelector('#search-toggle')), inc: boxInTop(document.querySelector('#open-incidents')), incText: document.querySelector('#open-incidents')?.innerText || '', searchText: document.querySelector('#search-toggle')?.getAttribute('aria-label') || '' };")();
          return f;
        }, TOP_BAND_FN);
        check(first.fixed0 <= HEADER_MAX, `${width}×${height}: con scrollY 0 lo fijo de arriba mide ${first.fixed0} px (máximo ${HEADER_MAX})`);
        check(first.band.includes(serverName), `${width}×${height}: no se lee el servidor elegido (${serverName}) en los ${HEADER_MAX} px de arriba; texto allí: «${first.band}»`);
        check(/en línea|online|conectado|activo/i.test(first.band), `${width}×${height}: no se lee el estado del servidor en los ${HEADER_MAX} px de arriba; texto allí: «${first.band}»`);
        check(first.search === true, `${width}×${height}: #search-toggle no está a la vista dentro de los ${HEADER_MAX} px de arriba`);
        check(first.inc === true, `${width}×${height}: #open-incidents no está a la vista dentro de los ${HEADER_MAX} px de arriba`);
        check(new RegExp("(^|\\D)" + openIncidents + "(\\D|$)").test(first.incText), `${width}×${height}: #open-incidents no muestra el número de incidencias abiertas (${openIncidents}); texto: «${first.incText.replace(/\s+/g, " ").trim()}»`);
        check(first.titleTop != null && first.titleTop < TITLE_MAX_TOP, `${width}×${height}: el título de la sección empieza en y=${first.titleTop} (debe empezar antes de ${TITLE_MAX_TOP})`);

        await p.page.evaluate(() => window.scrollTo(0, 600));
        await frames(p.page);
        const after = await p.page.evaluate((fn) => {
          const topFixed = new Function(fn + "; return topFixed;")();
          return { fixed: topFixed(), y: Math.round(scrollY) };
        }, TOP_BAND_FN);
        check(after.fixed <= HEADER_MAX, `${width}×${height}: tras bajar (scrollY ${after.y}) lo fijo de arriba mide ${after.fixed} px (máximo ${HEADER_MAX})`);
      } finally { await p.close(); }
    }));
  });

  // M2. Navegación móvil, hoja «Más» y recorrido de todas las secciones.
  await part("M2", async (check) => {
    const scenarios = [
      { label: "todos los permisos", perms: undefined },
      { label: "sin chat.use ni incidents.view", perms: restrictedPerms },
    ];
    for (const scenario of scenarios) {
      await Promise.all(WIDTHS.map(async ([width, height]) => {
        const p = await open({ width, height, touch: true, perms: scenario.perms, answers: { "GET /api/me/sessions": { sessions: [] } } });
        const tag = `${scenario.label} ${width}×${height}`;
        try {
          await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
          const base = await p.page.evaluate(() => {
            const bar = document.querySelector("#mobile-nav");
            const rect = bar ? bar.getBoundingClientRect() : null;
            const style = bar ? getComputedStyle(bar) : null;
            const views = [...document.querySelectorAll("[role=tab][id^=nav-]")].filter((b) => !b.hidden && !b.closest("[hidden]")).map((b) => b.id.slice(4));
            const barViews = bar ? [...bar.querySelectorAll("[data-view]")].map((b) => b.dataset.view) : [];
            return { hasBar: !!bar, rect: rect && { top: rect.top, bottom: rect.bottom, height: rect.height, width: rect.width }, position: style?.position, views, barViews, sheet: !!document.querySelector("#mobile-sections") };
          });
          if (!check(base.hasBar, `${tag}: no existe #mobile-nav`)) return;
          check(base.views.length > 0, `${tag}: la cuenta no muestra ninguna sección en [role=tab][id^=nav-]`);
          check(base.rect.height > 0 && base.rect.width > 0 && Math.abs(base.rect.bottom - height) <= 2 && ["fixed", "sticky"].includes(base.position), `${tag}: #mobile-nav no está fija abajo (posición ${base.position}, caja ${JSON.stringify(base.rect)}, alto ventana ${height})`);
          check(base.barViews.length === 4 && new Set(base.barViews).size === 4, `${tag}: #mobile-nav debe tener 4 secciones distintas; tiene ${base.barViews.length}: ${base.barViews.join(", ")}`);
          check(base.barViews.every((v) => base.views.includes(v)), `${tag}: la barra incluye secciones no permitidas: ${base.barViews.filter((v) => !base.views.includes(v)).join(", ")}`);
          if (!scenario.perms) {
            check(["players", "map", "incidents", "chat"].every((v) => base.barViews.includes(v)), `${tag}: con todos los permisos la barra debe llevar Jugadores, Mapa, Incidencias y Chat; lleva: ${base.barViews.join(", ")}`);
          } else {
            check(base.barViews.includes("players") && base.barViews.includes("map"), `${tag}: la barra debe incluir Jugadores y Mapa; lleva: ${base.barViews.join(", ")}`);
            check(!base.barViews.includes("chat") && !base.barViews.includes("incidents"), `${tag}: la barra muestra secciones sin permiso: ${base.barViews.join(", ")}`);
          }
          if (!check(base.sheet, `${tag}: no existe #mobile-sections`)) return;

          // Abrir la hoja con «Más».
          const moreOpen = await tapAt(p.page, "#mobile-more");
          if (!check(moreOpen, `${tag}: no se puede tocar #mobile-more («Más»)`) ) return;
          const sheetOpen = await p.until(() => p.page.evaluate(() => { const s = document.querySelector("#mobile-sections"); return !!s && !s.hidden && s.getClientRects().length > 0; }), 1200);
          if (!check(sheetOpen, `${tag}: #mobile-more no abre #mobile-sections`)) return;
          const sheetInfo = await p.page.evaluate(() => {
            const sheet = document.querySelector("#mobile-sections");
            const buttons = [...sheet.querySelectorAll("[data-view]")];
            const visibleBox = (el) => { if (!el || !el.getClientRects().length) return null; const cs = getComputedStyle(el); if (cs.display === "none" || cs.visibility === "hidden") return null; const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.top >= -1 && r.bottom <= innerHeight + 1 && r.left >= -1 && r.right <= innerWidth + 1; };
            return {
              views: buttons.map((b) => b.dataset.view),
              controls: Object.fromEntries(["#open-health", "#refresh", "#logout", "#my-sessions"].map((sel) => {
                const el = sheet.querySelector(sel);
                return [sel, { present: !!el, visible: !!visibleBox(el), disabled: !!el?.disabled, inSheet: !!el && sheet.contains(el) }];
              })),
              theme: (() => { const t = sheet.querySelector(".theme-switch"); return { present: !!t, visible: !!visibleBox(t), labels: t ? [...t.querySelectorAll("label")].filter((l) => visibleBox(l)).length : 0 }; })(),
            };
          });
          check(base.views.every((v) => sheetInfo.views.includes(v)) && sheetInfo.views.length >= base.views.length, `${tag}: #mobile-sections no trae todas las secciones permitidas (faltan: ${base.views.filter((v) => !sheetInfo.views.includes(v)).join(", ")})`);
          for (const [sel, info] of Object.entries(sheetInfo.controls)) {
            check(info.present && info.inSheet, `${tag}: ${sel} no está dentro de #mobile-sections`);
            check(info.visible, `${tag}: ${sel} no está a la vista en la hoja abierta`);
            check(!info.disabled, `${tag}: ${sel} está desactivado en la hoja`);
          }
          check(sheetInfo.theme.present && sheetInfo.theme.visible && sheetInfo.theme.labels === 3, `${tag}: el selector de tema no está a la vista en la hoja (visible=${sheetInfo.theme.visible}, opciones=${sheetInfo.theme.labels})`);

          // Utilizables: tema, actualizar, salud y mi perfil.
          const tappedTheme = await tapAt(p.page, '#mobile-sections .theme-switch label:has(input[value="light"])');
          if (check(tappedTheme, `${tag}: no se puede tocar la opción Claro del tema`)) {
            check(await p.until(() => p.page.evaluate(() => document.querySelector('#mobile-sections .theme-switch input[value="light"]')?.checked === true), 800), `${tag}: tocar el tema Claro no cambia el selector`);
          }
          const stateRoute = "GET /api/servers/nexo-1/state";
          const beforeRefresh = p.count(stateRoute);
          const tappedRefresh = await tapAt(p.page, "#mobile-sections #refresh");
          if (check(tappedRefresh, `${tag}: no se puede tocar #refresh en la hoja`)) {
            check(await p.until(() => p.count(stateRoute) > beforeRefresh, 2000), `${tag}: #refresh no vuelve a pedir ${stateRoute}`);
          }
          const tappedHealth = await tapAt(p.page, "#mobile-sections #open-health");
          if (check(tappedHealth, `${tag}: no se puede tocar #open-health en la hoja`)) {
            check(await p.until(() => p.page.evaluate(() => document.querySelector("#health-dialog")?.open === true), 1200), `${tag}: #open-health no abre #health-dialog`);
            await p.page.keyboard.press("Escape");
            await p.until(() => p.page.evaluate(() => document.querySelector("#health-dialog")?.open !== true), 800);
          }
          // La hoja sigue abierta tras los diálogos; si se cerró, se vuelve a abrir.
          if (await p.page.evaluate(() => !document.querySelector("#mobile-sections")?.getClientRects().length)) {
            await tapAt(p.page, "#mobile-more");
            await p.until(() => p.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 800);
          }
          const tappedMine = await tapAt(p.page, "#mobile-sections #my-sessions");
          if (check(tappedMine, `${tag}: no se puede tocar #my-sessions en la hoja`)) {
            check(await p.until(() => p.page.evaluate(() => document.querySelector("#my-sessions-dialog")?.open === true), 1200), `${tag}: #my-sessions no abre #my-sessions-dialog`);
            await p.page.keyboard.press("Escape");
            await p.until(() => p.page.evaluate(() => document.querySelector("#my-sessions-dialog")?.open !== true), 800);
          }
          if (await p.page.evaluate(() => !document.querySelector("#mobile-sections")?.getClientRects().length)) {
            await tapAt(p.page, "#mobile-more");
            await p.until(() => p.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 800);
          }
          await p.page.keyboard.press("Escape");
          const closedEsc = await p.until(() => p.page.evaluate(() => !document.querySelector("#mobile-sections")?.getClientRects().length), 800);
          check(closedEsc, `${tag}: Escape no cierra #mobile-sections`);
          check(await p.page.evaluate(() => document.activeElement?.id === "mobile-more"), `${tag}: al cerrar la hoja con Escape el foco debe volver a #mobile-more (está en ${await p.page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName)})`);
          // Tocar fuera cierra.
          await tapAt(p.page, "#mobile-more");
          await p.until(() => p.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 800);
          await p.page.touchscreen.tap(width / 2, 100);
          check(await p.until(() => p.page.evaluate(() => !document.querySelector("#mobile-sections")?.getClientRects().length), 800), `${tag}: tocar fuera no cierra #mobile-sections`);

          // Recorrer todas las secciones permitidas.
          for (const view of base.views) {
            const inBar = base.barViews.includes(view);
            let tapped;
            if (inBar) {
              tapped = await tapAt(p.page, `#mobile-nav [data-view="${view}"]`);
            } else {
              await tapAt(p.page, "#mobile-more");
              const opened = await p.until(() => p.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 800);
              if (!opened) { check(false, `${tag} ${view}: no se pudo abrir «Más»`); continue; }
              tapped = await tapAt(p.page, `#mobile-sections [data-view="${view}"]`);
            }
            if (!check(tapped, `${tag} ${view}: no se pudo tocar su botón ${inBar ? "de la barra" : "de la hoja"}`)) continue;
            const shown = await p.until(() => p.page.evaluate((name) => {
              const section = document.getElementById("tab-" + name);
              return !!section && !section.hidden && section.getClientRects().length > 0;
            }, view), 1500);
            check(shown, `${tag} ${view}: tocar su botón no abre la sección #tab-${view}`);
            if (!shown) continue;
            await p.until(async () => p.page.evaluate((name) => {
              const section = document.getElementById("tab-" + name);
              return !section || (!/Cargando/.test(section.innerText) && !section.querySelector('[aria-busy="true"]'));
            }, view), 1500);
            await sleep(35);
            check(await p.page.evaluate(() => !document.querySelector("#mobile-sections")?.getClientRects().length), `${tag} ${view}: la hoja no se cierra al elegir la sección`);
            const aria = await p.page.evaluate((name) => {
              const barButton = document.querySelector(`#mobile-nav [data-view="${name}"]`);
              const more = document.querySelector("#mobile-more");
              return { inBar: !!barButton, bar: barButton?.getAttribute("aria-current"), more: more?.getAttribute("aria-current") };
            }, view);
            if (aria.inBar) check(aria.bar === "page", `${tag} ${view}: el botón de la barra no lleva aria-current="page"`);
            else check(aria.more === "page", `${tag} ${view}: «Más» no lleva aria-current="page" cuando la sección actual no está en la barra`);

            // Al final, lo último visible de la sección no queda bajo la barra.
            await p.page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
            await frames(p.page);
            const bottom = await p.page.evaluate((name) => {
              const bar = document.querySelector("#mobile-nav")?.getBoundingClientRect();
              const section = document.getElementById("tab-" + name);
              const clipped = (el) => {
                for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
                  const cs = getComputedStyle(p);
                  const oy = /(auto|scroll|hidden|clip)/.test(cs.overflowY), ox = /(auto|scroll|hidden|clip)/.test(cs.overflowX);
                  if (!oy && !ox) continue;
                  const pr = p.getBoundingClientRect(), er = el.getBoundingClientRect();
                  if (oy && (er.bottom > pr.bottom + 1 || er.top < pr.top - 1)) return true;
                  if (ox && (er.right > pr.right + 1 || er.left < pr.left - 1)) return true;
                }
                return false;
              };
              let maxBottom = -Infinity, who = null;
              if (section) {
                for (const el of section.querySelectorAll("*")) {
                  if (!el.getClientRects().length || el.closest(".sr-only")) continue;
                  const cs = getComputedStyle(el);
                  if (cs.display === "none" || cs.visibility === "hidden") continue;
                  const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.nodeValue.trim());
                  const interactive = el.matches("button, a[href], input, select, textarea, label, summary, .marker, img, canvas, table");
                  if (!hasText && !interactive) continue;
                  const r = el.getBoundingClientRect();
                  if (r.width < 1 || r.height < 1) continue;
                  if (clipped(el)) continue;
                  if (r.bottom > maxBottom) { maxBottom = r.bottom; who = el.id || el.className || el.tagName; }
                }
              }
              return { barTop: bar?.top ?? innerHeight, maxBottom, who: String(who).slice(0, 60), y: Math.round(scrollY), docH: document.documentElement.scrollHeight };
            }, view);
            check(bottom.maxBottom <= bottom.barTop + 1, `${tag} ${view}: lo último de la vista (${bottom.who}, borde inferior ${Math.round(bottom.maxBottom)}) queda debajo de la barra (empieza en ${Math.round(bottom.barTop)})`);
          }

          // Contadores de la barra/hoja coherentes con los avisos de cada sección.
          const counts = await p.page.evaluate(() => {
            const out = [];
            for (const source of document.querySelectorAll(".tabs .count[id^=nav-]")) {
              if (source.hidden || !source.textContent.trim() || source.textContent.trim() === "—") continue;
              const view = source.id.replace(/^nav-/, "").replace(/-count$/, "");
              const buttons = [...document.querySelectorAll(`#mobile-nav [data-view="${view}"], #mobile-sections [data-view="${view}"]`)];
              out.push({ view, text: source.textContent.trim(), buttons: buttons.map((b) => b.textContent.trim()) });
            }
            return out;
          });
          for (const item of counts) {
            check(item.buttons.length >= 2 && item.buttons.every((text) => text.includes(item.text)), `${tag}: el contador de ${item.view} (${item.text}) no se ve en sus botones móviles (${item.buttons.join(" / ") || "sin botones"})`);
          }
        } finally { await p.close(); }
      }));
    }

    // Salir: comprobar en un panel desechable que el botón de la hoja hace la petición.
    const out = await open({ width: 390, height: 844, touch: true });
    try {
      await out.page.waitForSelector("#players-body .row-link", { state: "attached" });
      const logoutSeen = [];
      out.page.on("request", (req) => { try { if (req.method() === "POST" && new URL(req.url()).pathname === "/logout") logoutSeen.push(req.method()); } catch { /* Ignorar. */ } });
      await tapAt(out.page, "#mobile-more");
      await out.until(() => out.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 1000);
      const tapped = await tapAt(out.page, "#mobile-sections #logout");
      check(tapped, "salir 390×844: no se puede tocar #logout en la hoja");
      check(await out.until(() => logoutSeen.length > 0, 2000), "salir 390×844: #logout no pide POST /logout");
    } finally { await out.close(); }
  });

  // M3. Objetivos táctiles, textos y campos.
  await part("M3", async (check) => {
    await Promise.all(WIDTHS.map(async ([width, height]) => {
      const p = await open({ width, height, touch: true });
      try {
        await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
        const nav = await viewsOf(p);
        if (!check(nav.hasBar && nav.hasSheet, `${width}×${height}: falta ${!nav.hasBar ? "#mobile-nav" : "#mobile-sections"} para medir tamaños`)) return;
        const measure = (selector) => p.page.evaluate(({ fn, sel }) => {
          const f = new Function(fn + "; return measureScope;")();
          return f(document.querySelector(sel));
        }, { fn: M3_FN, sel: selector });
        const report = (scope, result) => {
          if (!result) return check(false, `${width}×${height} ${scope}: no se encontró el contenedor para medir`);
          check(result.count === 0, `${width}×${height} ${scope}: ${result.count} problemas de tamaño o texto; peores: ${result.worst.map((i) => `${i.sel} ${i.desc}`).join("; ")}`);
        };
        for (const view of nav.views) {
          if (!check(await showView(p, view.name, nav.barViews), `${width}×${height} ${view.name}: no se pudo abrir la sección para medir`)) continue;
          report(`sección ${view.name}`, await measure(`#tab-${view.name}`));
        }
        await tapAt(p.page, "#mobile-more");
        await p.until(() => p.page.evaluate(() => !!document.querySelector("#mobile-sections")?.getClientRects().length), 1000);
        report("hoja «Más»", await measure("#mobile-sections"));
        await p.page.keyboard.press("Escape");
        await p.until(() => p.page.evaluate(() => !document.querySelector("#mobile-sections")?.getClientRects().length), 800);

        if (await showView(p, "players", nav.barViews)) {
          const opened = await tapLocator(p.page, "#players-body [data-card]");
          if (check(opened, `${width}×${height} ficha de jugador: no se pudo abrir desde Jugadores`)) {
            await p.until(() => p.page.evaluate(() => {
              const d = document.querySelector("#detail");
              return d?.open === true && /Ficha de jugador/.test(document.querySelector("#detail-kind")?.textContent || "") && (document.querySelector("#detail-overview")?.innerText || "").trim().length > 5;
            }), 2000);
            await sleep(35);
            report("ficha de jugador", await measure("#detail"));
            await p.page.keyboard.press("Escape");
            await p.until(() => p.page.evaluate(() => document.querySelector("#detail")?.open !== true), 800);
          }
        }
        if (await showView(p, "groups", nav.barViews)) {
          const opened = await tapLocator(p.page, "#groups-body tr[data-group] button");
          if (check(opened, `${width}×${height} ficha de grupo: no se pudo abrir desde Grupos`)) {
            await p.until(() => p.page.evaluate(() => {
              const d = document.querySelector("#detail");
              return d?.open === true && /Ficha de grupo/.test(document.querySelector("#detail-kind")?.textContent || "");
            }), 1500);
            await sleep(35);
            report("ficha de grupo", await measure("#detail"));
            await p.page.keyboard.press("Escape");
            await p.until(() => p.page.evaluate(() => document.querySelector("#detail")?.open !== true), 800);
          }
        }
      } finally { await p.close(); }
    }));
  });

  // M4. Sin desbordar a lo ancho, con nombres largos y sin XSS.
  await part("M4", async (check) => {
    const long60 = "L".repeat(60), group24 = "G".repeat(24);
    const xss = '<img src=x onerror="window.__xss=1">';
    const groupId = stateBody.groups[0].id;
    const customState = copy(stateBody);
    customState.players[0].name = long60;
    customState.players[0].dayz_name = long60;
    customState.players[0].steam_name = long60;
    customState.players[0].group_name = group24;
    customState.players[0].group_id = groupId;
    customState.players[1].name = xss;
    customState.players[1].dayz_name = xss;
    customState.players[1].steam_name = xss;
    customState.players[1].group_name = group24;
    customState.players[1].group_id = groupId;
    customState.groups[0].name = group24;
    customState.groups[0].leader_name = long60;
    customState.groups[0].member_count = 2;
    customState.groups[0].members_online = 1;
    customState.groups[0].members = [
      { steam64: "76561190000000001", name: long60, join_uptime_ms: 167104, online: false },
      { steam64: "76561190000000002", name: xss, join_uptime_ms: 167104, online: true },
    ];
    const customMap = copy(recorded["GET /api/servers/nexo-1/map"].body);
    customMap.players[0].name = long60;
    customMap.players[1].name = xss;
    customMap.flags[0].name = group24;
    const answers = { "GET /api/servers/nexo-1/state": customState, "GET /api/servers/nexo-1/map": customMap };

    await Promise.all(WIDTHS.map(async ([width, height]) => {
      const p = await open({ width, height, touch: true, answers });
      try {
        await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
        const nav = await viewsOf(p);
        if (!check(nav.hasBar && nav.hasSheet, `${width}×${height}: falta ${!nav.hasBar ? "#mobile-nav" : "#mobile-sections"} para recorrer las secciones`)) return;
        const measureOverflow = (selector) => p.page.evaluate(({ src, sel }) => {
          const f = new Function(src + "; return overflowScope;")();
          return f(document.querySelector(sel));
        }, { src: M3_FN + M4_FN, sel: selector });
        for (const view of nav.views) {
          if (!check(await showView(p, view.name, nav.barViews), `${width}×${height} ${view.name}: no se pudo abrir la sección`)) continue;
          const result = await measureOverflow(`#tab-${view.name}`);
          if (!result) { check(false, `${width}×${height} ${view.name}: no se encontró la sección`); continue; }
          const worst = result.issues.slice(0, 3).map((i) => `${i.sel} ${i.desc}`).join("; ");
          check(result.docOverflow <= 1 && result.issues.length === 0, `${width}×${height} ${view.name}: ancho del documento ${result.docOverflow} px de más; ${result.issues.length} textos fuera o cortados${worst ? " — " + worst : ""}`);
          if (view.name === "players") {
            const xssInfo = await p.page.evaluate((payload) => {
              const section = document.getElementById("tab-players");
              const text = section?.innerText || "";
              return { executed: window.__xss !== undefined, shown: text.includes(payload), longShown: text.includes("L".repeat(60)), img: !!section?.querySelector('img[src="x"]') };
            }, xss);
            check(!xssInfo.executed, `${width}×${height}: el nombre con <img onerror> se ha ejecutado (window.__xss existe)`);
            check(xssInfo.shown && !xssInfo.img, `${width}×${height}: el nombre con <img onerror> no se lee tal cual (mostrado=${xssInfo.shown}, img=${xssInfo.img})`);
            check(xssInfo.longShown, `${width}×${height}: no se ve el nombre de 60 letras en Jugadores`);
          }
        }
        check(await p.page.evaluate(() => window.__xss === undefined), `${width}×${height}: window.__xss existe tras recorrer las secciones`);
      } finally { await p.close(); }
    }));
  });

  // M5. Gestos del mapa con el dedo.
  await part("M5", async (check) => {
    const offsets = [[-300, -300], [0, -300], [300, -300], [-300, 0], [300, 0], [-300, 300], [0, 300], [300, 300]];
    const mapBody = {
      ok: true, world_size: 15360, has_image: false, flags: [],
      players: offsets.map(([dx, dz], i) => ({
        uid: "map-p" + (i + 1), steam64: "7656119" + String(10000 + i).padStart(10, "0"),
        name: "Jugador" + (i + 1), x: 7680 + dx, z: 7680 + dz, event: "connected", age_seconds: 5,
        online: i % 2 === 0, group_id: null,
      })),
    };
    const names = Object.fromEntries(mapBody.players.map((pl) => ["player:" + pl.uid, pl.name]));
    const answers = { "GET /api/servers/nexo-1/map": mapBody };
    for (const pl of mapBody.players) {
      answers[`GET /api/servers/nexo-1/players/${pl.steam64}/identity`] = { steam64: pl.steam64, name: pl.name, dayz_name: pl.name, steam_name: pl.name, avatar_url: "", notes: {} };
      answers[`GET /api/servers/nexo-1/players/${pl.steam64}/cftools`] = {};
      answers[`GET /api/servers/nexo-1/players/${pl.steam64}/inventory`] = {};
    }

    await Promise.all(WIDTHS.map(async ([width, height]) => {
      const p = await open({ width, height, touch: true, answers });
      const tag = `${width}×${height} M5`;
      try {
        await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
        const nav = await viewsOf(p);
        if (!check(nav.hasBar, `${tag}: no existe #mobile-nav`)) return;
        if (!check(await showView(p, "map", nav.barViews), `${tag}: no se pudo abrir Mapa`)) return;
        const loaded = await p.until(() => p.page.evaluate(() => {
          const ms = [...document.querySelectorAll('#markers [data-marker^="player:"]')];
          return ms.length >= 8 && ms.every((m) => m.getClientRects().length > 0 && !m.hidden);
        }), 2500);
        if (!check(loaded, `${tag}: no aparecen los 8 marcadores del mapa`)) return;
        await frames(p.page);
        const positions = () => p.page.evaluate(() => {
          const out = {};
          for (const el of document.querySelectorAll('#markers [data-marker^="player:"]')) {
            if (el.hidden || !el.getClientRects().length) continue;
            const r = el.getBoundingClientRect();
            out[el.dataset.marker] = { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height, label: el.getAttribute("aria-label") || "" };
          }
          return out;
        });
        const stageBox = () => p.page.evaluate(() => { const r = document.querySelector("#map-stage").getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom }; });
        const somethingOpened = () => p.page.evaluate(() => {
          const d = document.querySelector("#detail"), menu = document.querySelector("#player-menu");
          return (d?.open === true) || (!!menu && !menu.hidden && menu.getClientRects().length > 0);
        });
        const spreadOf = (pos) => {
          const ks = Object.keys(pos); let best = 0;
          for (let i = 0; i < ks.length; i++) for (let j = i + 1; j < ks.length; j++) best = Math.max(best, Math.hypot(pos[ks[i]].x - pos[ks[j]].x, pos[ks[i]].y - pos[ks[j]].y));
          return best;
        };

        const zooms = await p.page.evaluate(() => ["#zoom-in", "#zoom-out"].map((sel) => { const el = document.querySelector(sel); if (!el) return null; const r = el.getBoundingClientRect(); return { w: r.width, h: r.height, visible: el.getClientRects().length > 0 && !el.hidden }; }));
        check(zooms[0] && zooms[1] && zooms.every((z) => z.visible && z.w >= 43.5 && z.h >= 43.5), `${tag}: #zoom-in/#zoom-out deben medir 44×44; miden ${zooms.map((z) => z ? Math.round(z.w) + "×" + Math.round(z.h) : "ausente").join(" y ")}`);

        // Acercar lo suficiente para que haya sitio donde mover.
        let pos = await positions();
        for (let i = 0; i < 8 && spreadOf(pos) < 60; i++) {
          await tapAt(p.page, "#zoom-in");
          await frames(p.page);
          await sleep(20);
          pos = await positions();
        }
        check(spreadOf(pos) >= 50, `${tag}: tras pulsar #zoom-in los marcadores apenas se separan (${Math.round(spreadOf(pos))} px)`);

        const checkMoved = async (before, after, expectX, expectY, what) => {
          const common = Object.keys(before).filter((k) => after[k]);
          const ok = common.length >= 4 && common.every((k) => Math.abs(after[k].x - before[k].x - expectX) <= 12 && Math.abs(after[k].y - before[k].y - expectY) <= 12);
          const sample = common.slice(0, 4).map((k) => `${Math.round(after[k].x - before[k].x)},${Math.round(after[k].y - before[k].y)}`).join(" ");
          check(ok, `${tag}: ${what} debería mover los marcadores ${expectX},${expectY} px (±12); se movieron: ${sample || "ninguno"} (visibles antes ${Object.keys(before).length}, después ${Object.keys(after).length})`);
        };

        // Arrastrar 80 px desde el terreno.
        let stage = await stageBox();
        let before = await positions();
        await p.drag([stage.x + 24, stage.y + stage.h - 24], [stage.x + 104, stage.y + stage.h - 24], 8);
        await frames(p.page); await sleep(30);
        let after = await positions();
        await checkMoved(before, after, 80, 0, "arrastrar 80 px desde el terreno");
        check(!(await somethingOpened()), `${tag}: arrastrar desde el terreno no debe abrir nada`);

        // Arrastrar 80 px desde un marcador (hacia el otro lado, para volver al centro).
        pos = after;
        stage = await stageBox();
        const cx = stage.x + stage.w / 2, cy = stage.y + stage.h / 2;
        const markerKey = Object.keys(pos).sort((a, b) => Math.hypot(pos[a].x - cx, pos[a].y - cy) - Math.hypot(pos[b].x - cx, pos[b].y - cy))[0];
        before = pos;
        await p.drag([pos[markerKey].x, pos[markerKey].y], [pos[markerKey].x - 80, pos[markerKey].y], 8);
        await frames(p.page); await sleep(30);
        after = await positions();
        await checkMoved(before, after, -80, 0, "arrastrar 80 px desde un marcador");
        check(!(await somethingOpened()), `${tag}: arrastrar desde un marcador no debe abrir nada`);

        // Dos dedos: de 80 a 160 px de separación alrededor del punto medio de dos marcadores.
        pos = after; stage = await stageBox();
        const keys = Object.keys(pos);
        let pair = null;
        for (let i = 0; i < keys.length; i++) for (let j = i + 1; j < keys.length; j++) {
          const a = pos[keys[i]], b = pos[keys[j]], d = Math.hypot(a.x - b.x, a.y - b.y);
          if (d < 30) continue;
          const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
          if (mx - stage.x < 90 || stage.right - mx < 90 || my - stage.y < 50 || stage.bottom - my < 50) continue;
          const score = Math.hypot(mx - (stage.x + stage.w / 2), my - (stage.y + stage.h / 2));
          if (!pair || score < pair.score) pair = { a: keys[i], b: keys[j], mx, my, d, score };
        }
        if (!check(!!pair, `${tag}: no hay dos marcadores visibles para hacer pinza`)) return;
        const beforeDist = pair.d;
        const beforeMid = { x: pair.mx, y: pair.my };
        await p.fingers("touchStart", [[pair.mx - 40, pair.my], [pair.mx + 40, pair.my]]);
        for (const half of [50, 60, 70, 80]) await p.fingers("touchMove", [[pair.mx - half, pair.my], [pair.mx + half, pair.my]]);
        await frames(p.page); await sleep(40);
        const pinched = await positions();
        if (!check(!!pinched[pair.a] && !!pinched[pair.b], `${tag}: los marcadores de la pinza desaparecen`)) { await p.fingers("touchEnd", []); return; }
        const afterDist = Math.hypot(pinched[pair.a].x - pinched[pair.b].x, pinched[pair.a].y - pinched[pair.b].y);
        const afterMid = { x: (pinched[pair.a].x + pinched[pair.b].x) / 2, y: (pinched[pair.a].y + pinched[pair.b].y) / 2 };
        check(afterDist / beforeDist >= 1.6 && afterDist / beforeDist <= 2.4, `${tag}: la pinza de 80 a 160 px debe doblar la distancia entre marcadores; pasó de ${Math.round(beforeDist)} a ${Math.round(afterDist)} px (×${(afterDist / beforeDist).toFixed(2)})`);
        const midMove = Math.hypot(afterMid.x - beforeMid.x, afterMid.y - beforeMid.y);
        check(midMove <= 15, `${tag}: la pinza no debe mover el punto medio más de 15 px; se movió ${Math.round(midMove)} px`);

        // Levantar un dedo: no debe haber salto; luego se sigue moviendo con un dedo.
        const liftBefore = pinched;
        await p.fingers("touchEnd", [[pair.mx - 80, pair.my, 0]]);
        await frames(p.page); await sleep(25);
        const liftAfter = await positions();
        let jump = 0;
        for (const k of Object.keys(liftBefore)) if (liftAfter[k]) jump = Math.max(jump, Math.hypot(liftAfter[k].x - liftBefore[k].x, liftAfter[k].y - liftBefore[k].y));
        check(jump <= 3, `${tag}: al levantar un dedo los marcadores saltan ${Math.round(jump)} px (máximo 3)`);
        let prev = liftAfter, moved = 0;
        for (const dx of [-10, -20, -30]) {
          await p.fingers("touchMove", [[pair.mx + 80 + dx, pair.my, 1]]);
          await frames(p.page); await sleep(15);
          const cur = await positions();
          let step = 0;
          for (const k of Object.keys(prev)) if (cur[k]) step = Math.max(step, Math.hypot(cur[k].x - prev[k].x, cur[k].y - prev[k].y));
          check(step <= 15, `${tag}: al seguir con el otro dedo hay un salto de ${Math.round(step)} px (máximo 15)`);
          moved += step; prev = cur;
        }
        await p.fingers("touchEnd", []);
        await frames(p.page); await sleep(20);
        check(Math.abs(moved - 30) <= 6, `${tag}: el otro dedo arrastra 30 px y el mapa se mueve ${Math.round(moved)}`);

        // touchCancel a medias y después un arrastre normal.
        await p.fingers("touchStart", [[pair.mx - 30, pair.my], [pair.mx + 30, pair.my]]);
        await p.fingers("touchMove", [[pair.mx - 50, pair.my], [pair.mx + 50, pair.my]]);
        await p.fingers("touchCancel", []);
        await frames(p.page); await sleep(25);
        stage = await stageBox();
        before = await positions();
        await p.drag([stage.x + 24, stage.y + stage.h - 24], [stage.x + 104, stage.y + stage.h - 24], 8);
        await frames(p.page); await sleep(30);
        after = await positions();
        await checkMoved(before, after, 80, 0, "tras touchCancel el siguiente arrastre");

        // Toque corto en un marcador: abre algo de ese jugador.
        pos = after;
        const tapKey = Object.keys(pos).sort((a, b) => Math.hypot(pos[a].x - (stage.x + stage.w / 2), pos[a].y - (stage.y + stage.h / 2)) - Math.hypot(pos[b].x - (stage.x + stage.w / 2), pos[b].y - (stage.y + stage.h / 2)))[0];
        const wantedName = names[tapKey] || (pos[tapKey].label.split(" · ")[0]);
        await sleep(200);
        await p.page.touchscreen.tap(pos[tapKey].x, pos[tapKey].y);
        const opened = await p.until(() => p.page.evaluate(() => {
          const d = document.querySelector("#detail"), menu = document.querySelector("#player-menu");
          return (d?.open === true) || (!!menu && !menu.hidden && menu.getClientRects().length > 0);
        }), 1500);
        if (check(opened, `${tag}: un toque corto en un marcador no abre #detail ni #player-menu`)) {
          const openedText = await p.page.evaluate(() => {
            const d = document.querySelector("#detail"), menu = document.querySelector("#player-menu");
            if (d?.open) return d.innerText;
            return menu?.innerText || "";
          });
          check(openedText.includes(wantedName), `${tag}: el toque en el marcador de ${wantedName} no abre algo de ese jugador; texto: «${openedText.slice(0, 120).replace(/\s+/g, " ")}»`);
        }
      } finally { await p.close(); }
    }));
  });

  // M6. Mapa grande y página desplazable desde main.
  await part("M6", async (check) => {
    await Promise.all(WIDTHS.map(async ([width, height]) => {
      const p = await open({ width, height, touch: true });
      const tag = `${width}×${height} M6`;
      try {
        await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
        const nav = await viewsOf(p);
        if (!check(nav.hasBar, `${tag}: no existe #mobile-nav`)) return;
        if (!check(await showView(p, "map", nav.barViews), `${tag}: no se pudo abrir Mapa`)) return;
        await p.until(() => p.page.evaluate(() => document.querySelectorAll("#markers [data-marker]").length > 0), 2000);
        await frames(p.page);
        const stage = await p.page.evaluate(() => { const el = document.querySelector("#map-stage"); if (!el) return null; const r = el.getBoundingClientRect(); return { h: r.height, innerH: innerHeight, ratio: r.height / innerHeight }; });
        check(stage && stage.ratio >= 0.6, `${tag}: #map-stage ocupa ${stage ? Math.round(stage.ratio * 100) : 0} % del alto (${stage ? Math.round(stage.h) + " de " + stage.innerH + " px" : "ausente"}); mínimo 60 %`);
        await p.page.evaluate(() => window.scrollTo(0, 0));
        await frames(p.page);
        const point = await p.page.evaluate(() => {
          const main = document.querySelector("main");
          if (!main) return null;
          for (let y = 70; y < innerHeight - 70; y += 8) {
            for (let x = 8; x < innerWidth - 8; x += 8) {
              const el = document.elementFromPoint(x, y);
              if (!el || !main.contains(el)) continue;
              if (el.closest("#map-stage, #mobile-nav, #mobile-sections, button, a, input, select, textarea, label, summary, [role=button]")) continue;
              return { x, y, tag: el.tagName, id: el.id };
            }
          }
          return null;
        });
        if (!check(!!point, `${tag}: no hay ningún punto de main fuera del mapa y de la barra para arrastrar`)) return;
        const y0 = await p.page.evaluate(() => Math.round(scrollY));
        await p.drag([point.x, point.y], [point.x, point.y - 150], 10);
        await frames(p.page); await sleep(60);
        const y1 = await p.page.evaluate(() => Math.round(scrollY));
        check(y1 > y0 + 30, `${tag}: arrastrar hacia arriba desde main (${point.tag}${point.id ? "#" + point.id : ""} en ${point.x},${point.y}) no baja la página (scrollY ${y0} → ${y1})`);
      } finally { await p.close(); }
    }));
  });

  // M7. En escritorio no cambia nada.
  await part("M7", async (check) => {
    const p = await open({ width: 1440, height: 1000 });
    try {
      await p.page.waitForSelector("#players-body .row-link", { state: "attached" });
      await p.tab("players");
      await frames(p.page);
      const info = await p.page.evaluate(() => {
        const shown = (sel) => { const el = document.querySelector(sel); if (!el) return false; return el.getClientRects().length > 0 && getComputedStyle(el).display !== "none" && getComputedStyle(el).visibility !== "hidden"; };
        const r = (sel) => { const el = document.querySelector(sel); if (!el) return null; const b = el.getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height }; };
        return { nav: shown("#mobile-nav"), sheet: shown("#mobile-sections"), header: r(".topbar"), rail: r(".rail"), title: r("#tab-players h1") };
      });
      check(!info.nav, "1440×1000: #mobile-nav no debe verse en escritorio");
      check(!info.sheet, "1440×1000: #mobile-sections no debe verse en escritorio");
      check(info.header && Math.abs(info.header.h - DESKTOP.headerH) <= 0.6, `1440×1000: el alto de la cabecera cambió: ${info.header ? info.header.h.toFixed(2) : "ausente"} px (hoy ${DESKTOP.headerH})`);
      check(info.rail && Math.abs(info.rail.w - DESKTOP.railW) <= 0.6, `1440×1000: el ancho del lateral cambió: ${info.rail ? info.rail.w.toFixed(2) : "ausente"} px (hoy ${DESKTOP.railW})`);
      check(info.title && Math.abs(info.title.x - DESKTOP.titleX) <= 1.2 && Math.abs(info.title.y - DESKTOP.titleY) <= 1.2, `1440×1000: la posición del título de la sección cambió: ${info.title ? info.title.x.toFixed(2) + "," + info.title.y.toFixed(2) : "ausente"} (hoy ${DESKTOP.titleX},${DESKTOP.titleY})`);
    } finally { await p.close(); }
  });
});
