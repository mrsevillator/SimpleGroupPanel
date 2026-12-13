// Inventario de players.db. Se pinta únicamente la rama abierta del árbol de índices.
(() => {
  "use strict";

  const mounts = new WeakMap();
  const stack = [];
  const svgNS = "http://www.w3.org/2000/svg";
  const numbers = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 2 });
  const slots = [
    ["Headgear", "Cabeza", 85, 24], ["Eyewear", "Ojos", 97, 40],
    ["Shoulder", "Hombro", 52, 94], ["Mask", "Cara", 97, 57],
    ["Armband", "Brazalete", 43, 120], ["Melee", "Cuerpo a cuerpo", 130, 88],
    ["Body", "Cuerpo", 71, 143], ["Back", "Espalda", 115, 104],
    ["Hips", "Cinturón", 85, 185], ["Vest", "Chaleco", 102, 133],
    ["Legs", "Piernas", 70, 260], ["Gloves", "Guantes", 154, 201],
    ["Feet", "Pies", 69, 402], ["HND", "En las manos"],
  ];
  const order = ["hnd", "shoulder", "melee", "vest", "body", "hips", "legs", "back"];
  const labels = new Map([...slots, ["Chemlight", "Luz química"], ["WalkieTalkie", "Radio"],
    ["GasCooker", "Hornillo"], ["CookingEquipment", "Utensilios"]].map(([key, text]) => [key.toLowerCase(), text]));
  const names = new Map([
    ["HuntingJacket_Autumn", "Chaqueta de caza"], ["SmallProtectorCase", "Estuche protector"],
    ["WaterBottle", "Botella de agua"], ["MountainBag_Green", "Mochila de montaña"],
    ["Pliers", "Alicates"], ["BandageDressing", "Venda"], ["Rag", "Trapo"], ["TShirt_White", "Camiseta blanca"],
  ]);
  const conditions = {
    pristine: ["●", "Prístino"], worn: ["◕", "Desgastado"], damaged: ["◐", "Dañado"],
    badly_damaged: ["◔", "Muy dañado"], ruined: ["×", "Ruina"], unknown: ["?", "Estado desconocido"],
  };

  // Trazos propios. El módulo y la vista previa no dependen de la inicialización de app.js.
  const paths = {
    headgear: "M3 15v-3a9 9 0 0 1 18 0v3H3Zm0 0-1 2h13l2 3h3l1-5M8 5v5m8-5v5",
    mask: "m4 6 8 3 8-3v9l-8 6-8-6Zm4 7 4 3 4-3",
    eyewear: "M2 9h8v4a4 4 0 0 1-8 0Zm12 0h8v4a4 4 0 0 1-8 0Zm-4 2h4M2 9l2-4m18 4-2-4",
    shoulder: "M3 19v-5q0-5 5-6l1-5m6 0 1 5q5 1 5 6v5M5 10l5 4-3 6m12-10-5 4 3 6",
    melee: "M5 19 18 6m-2-2 4 4m-7 1-2-2 5-5 6 6-5 5-2-2M3 18l3 3-2 1-2-2Z",
    body: "m9 3-5 3-2 12 4 1 2-9-1 11h10l-1-11 2 9 4-1-2-12-5-3-3 4Zm3 4v14M8 15h2m4 0h2",
    vest: "M5 3h4q3 8 6 0h4v6l2 3-2 9H5l-2-9 2-3Zm3 7h8M5 14h14m-9 0v6m4-6v6",
    back: "M9 5V3h6v2M5 9q0-4 4-4h6q4 0 4 4v12H5ZM3 12v7m18-7v7M8 21v-7h8v7M9 10h6",
    armband: "m3 8 16-4 2 12-16 4Zm1 3 15-4M5 17l15-4",
    gloves: "M7 21 3 12q-1-4 2-3l3 4V5q0-3 3-1v6-7q1-2 3 0v7-6q1-2 3 1v6-4q2-2 3 1l-1 8-3 5ZM8 18h9",
    hips: "M2 9h7v6H2Zm13 0h7v6h-7ZM9 8h6v8H9Zm4 4h3M5 9v6m14-6v6",
    legs: "M6 3h12l2 18h-6l-2-11-2 11H4Zm0 4h12M6 13h3m6 0h3",
    feet: "M5 3h8v9l7 3q2 1 1 5H3v-6Zm-2 14h18M9 7h4m-4 3h4",
    hnd: "m2 16 4-3 6 1 5-4q3-1 3 2l-7 7-5 1-4 2ZM8 8l5-3 4 2-5 3Zm0 0v3m5-6V2",
    pliers: "M7 3v4l3 3h4l3-3V3l-3 2v2h-4V5Zm3 7-2 4-2 7m8-11 2 4 2 7M12 12v.2",
    case: "M2 6h20v13H2zM2 10h4m4 0h4m4 0h4M6 9h4v4H6zm8 0h4v4h-4zM8 6V4h8v2M5 16v3m14-3v3",
    flask: "M9 2h6v5l3 4v10H6V11l3-4Zm0 4h6M6 12h12M6 18h12",
    aid: "M4 5h16l2 3v10l-2 2H4l-2-2V8Zm8 4v7m-3.5-3.5h7",
    roll: "M4 12a8 8 0 1 0 16 0 8 8 0 0 0-16 0Zm5 0a3 3 0 1 0 6 0 3 3 0 0 0-6 0Zm11 0v8h-8",
    cloth: "m3 16 3-12 15 3-3 13-15-4 6-3 9 3m-9-3 2-8",
    box: "m3 7 9-4 9 4v10l-9 4-9-4Zm0 0 9 4 9-4m-9 4v10M8 5l9 4v4",
    chemlight: "m4 17 13-13 3 3L7 20zM3 21l2-2M7 4v3M3 8l3 1m11 5v4m1-5 3 2",
    walkietalkie: "M6 8h12l-1 13H7zM8 8V2m6 6V6h2v2M9 12h6m-6 3h6m-6 3h2",
    gascooker: "M6 21v-6l3-3v-2h6v2l3 3v6ZM6 16h12M3 6l3 4h12l3-4m-9 1q-3-1 0-5 3 4 0 5Z",
    cookingequipment: "M4 10h16v6q0 4-4 4H8q-4 0-4-4ZM2 7h20M9 7V4h6v3M2 12h2m16 0h2",
    person: "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-3c0-7 16-7 16 0v3Z",
    grid: "M3 3h7v7H3zm11 0h7v7h-7zM3 14h7v7H3zm11 0h7v7h-7z",
    clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2",
    alert: "M12 3 1 21h22ZM12 9v5m0 3v.2",
    open: "M13 4h7v7m0-7-10 10M9 5H4v15h15v-5",
    close: "M5 5l14 14m0-14L5 19",
    arrow: "M10 5 3 12l7 7m-7-7h18",
  };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = "invdb-" + cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function svg(tag, attributes) {
    const node = document.createElementNS(svgNS, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    return node;
  }
  function icon(key) {
    const image = svg("svg", { class: "invdb-icon", viewBox: "0 0 24 24", "aria-hidden": true });
    image.append(svg("path", { d: Object.hasOwn(paths, key) ? paths[key] : paths.box }));
    return image;
  }
  function button(cls, label) {
    const node = el("button", cls);
    node.type = "button";
    node.setAttribute("aria-label", label);
    return node;
  }
  function nameOf(item) {
    return item.display_name?.trim() || names.get(item.class) ||
      item.class.replace(/_/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2");
  }
  function slotOf(item) { return item.at.slot?.toLowerCase() || ""; }
  function slotLabel(slot) { return labels.get(slot.toLowerCase()) || slot; }
  function container(item) { return !!(item.grid || item.slots?.length || item.children.length); }
  function glyph(item) {
    const type = item.class;
    if (slotOf(item) !== "hnd" && labels.has(slotOf(item))) return slotOf(item);
    if (/bottle|canteen|flask/i.test(type)) return "flask";
    if (/pliers/i.test(type)) return "pliers";
    if (/bandage|tape|rope|roll/i.test(type)) return "roll";
    if (/aid|vitamin|tablet|medical/i.test(type)) return "aid";
    if (/rag|cloth/i.test(type)) return "cloth";
    if (/bag|pack/i.test(type)) return "back";
    if (/jacket|shirt|coat/i.test(type)) return "body";
    return container(item) ? "case" : "box";
  }
  function condition(item) {
    if (item.health?.explicit === false) return "? Estado no guardado";
    if (item.flags.includes("state_unreadable")) return "? Estado ilegible";
    return (conditions[item.health?.level] || conditions.unknown).join(" ");
  }
  function quantity(item) {
    const q = item.quantity;
    if (!q) return item.flags.includes("quantity_scale_unknown") ? "Cantidad desconocida" : "";
    return (q.approx ? "≈" : "") + numbers.format(q.value) + (q.max == null ? "" : " / " + numbers.format(q.max));
  }
  function liquid(item) {
    const l = item.liquid;
    if (!l?.code) return "";
    if (l.code === 512) return "Agua";
    if (l.code === 8192) return "Gasolina";
    return l.name || "Líquido " + l.code;
  }
  function size(pair) { return pair ? pair.join("×") : "Tamaño desconocido"; }
  function location(item) {
    const at = item.at;
    return at.kind === "slot" ? "Ranura " + at.slot :
      `Columna ${at.col + 1}, fila ${at.row + 1}` + (at.flip ? ", girado" : "");
  }
  function describe(item, parent) {
    return [nameOf(item), item.class, parent && nameOf(parent), location(item), size(item.span || item.size),
      item.fits === false && "Fuera de rejilla", !item.known && "Clase desconocida", condition(item),
      quantity(item) && "Cantidad " + quantity(item), liquid(item)].filter(Boolean).join(" · ");
  }
  function stateText(item) {
    const state = el("span", "condition", condition(item));
    state.dataset.level = item.health?.explicit ? item.health.level : "unknown";
    return state;
  }
  function itemButton(item, cls, parent) {
    const label = describe(item, parent);
    const tile = button(cls, label);
    tile.setAttribute("aria-haspopup", "dialog");
    tile.title = label;
    tile.dataset.id = item.id;
    tile.dataset.glyph = glyph(item);
    if (!item.known) tile.classList.add("invdb-unknown");
    return tile;
  }
  function openButton(item) {
    const open = button("open", "Abrir " + nameOf(item));
    open.dataset.id = item.id;
    open.setAttribute("aria-haspopup", "dialog");
    open.append("Abrir", icon("open"));
    return open;
  }
  function row(item, parent) {
    const line = el("div", "item");
    const tile = itemButton(item, "entry", parent);
    const info = el("span", "info");
    info.append(el("strong", "name", nameOf(item)), stateText(item));
    const amount = [quantity(item), liquid(item)].filter(Boolean).join(" · ");
    if (amount) info.append(el("span", "amount", amount));
    tile.append(icon(glyph(item)), info);
    line.append(tile);
    if (container(item)) line.append(openButton(item));
    return line;
  }

  function socket(key, item, partial, parent, label = slotLabel(key)) {
    const cell = el("div", "socket");
    cell.dataset.slot = key.toLowerCase();
    const tile = item ? itemButton(item, "equipped", parent) : el("div", "vacant");
    tile.append(icon(item ? glyph(item) : key.toLowerCase()), el("span", "slot", label));
    if (item) {
      tile.append(el("strong", "name", nameOf(item)));
      if (key === "HND" || !container(item) || parent) tile.append(stateText(item));
      if (quantity(item) || liquid(item)) tile.append(el("span", "amount", [quantity(item), liquid(item)].filter(Boolean).join(" · ")));
    } else {
      tile.title = key + (partial ? " · Sin confirmar" : " · Vacía");
      tile.setAttribute("aria-label", tile.title);
    }
    cell.append(tile);
    if (item && container(item)) cell.append(openButton(item));
    return cell;
  }

  function heading(key, text, count) {
    const head = el("h3", "heading");
    head.append(icon(key), text, el("span", "count", count));
    return head;
  }
  // Anclajes en las coordenadas del SVG de la ficha, independientes del ancho de sus columnas.
  function connectSlots(board) {
    const figure = board.querySelector(".invdb-figure");
    const matrix = figure.getScreenCTM()?.inverse();
    if (!matrix || !figure.clientWidth) return;
    const links = svg("g", { class: "invdb-links" });
    slots.forEach(([, , x, y], i) => {
      if (x == null) return;
      const cell = board.children[i + 1];
      const box = cell.getBoundingClientRect();
      const edge = new DOMPoint(i % 2 ? box.left : box.right, box.top + box.height / 2);
      if (cell.dataset.slot === "feet") { edge.x = box.left + box.width / 2; edge.y = box.top; }
      const start = edge.matrixTransform(matrix);
      const link = svg("g", { class: cell.querySelector("button") ? "invdb-attached" : "invdb-available" });
      link.append(svg("line", { x1: start.x, y1: start.y, x2: x, y2: y }), svg("circle", { cx: x, cy: y, r: 2.8 }));
      links.append(link);
    });
    figure.querySelector(".invdb-links")?.remove();
    figure.append(links);
  }
  function equipment(roots, partial) {
    const panel = el("section", "equipment");
    const board = el("div", "board");
    const person = svg("svg", { class: "invdb-figure", viewBox: "0 0 180 430", "aria-hidden": true });
    person.append(svg("use", { href: "#loadout-survivor" }));
    board.append(person);
    const remaining = new Set(roots);
    for (const [key] of slots) {
      const item = roots.find(obj => slotOf(obj) === key.toLowerCase());
      remaining.delete(item);
      board.append(socket(key, item, partial));
    }
    panel.append(heading("person", "Equipo", (roots.length - remaining.size) + " / " + slots.length), board);
    if (remaining.size) {
      const others = el("div", "sockets");
      for (const item of remaining) {
        const key = item.at.slot || "Sin ranura";
        others.append(socket(key, item, partial, null, key));
      }
      panel.append(heading("grid", "Otras ranuras", remaining.size), others);
    }
    return panel;
  }

  function accessories(pack, children, partial) {
    const remaining = new Set(children.filter(item => item.at.kind === "slot"));
    const sockets = el("div", "sockets");
    for (const key of pack.slots || []) {
      const item = children.find(child => slotOf(child) === key.toLowerCase() && remaining.has(child));
      remaining.delete(item);
      sockets.append(socket(key, item, partial, pack));
    }
    for (const item of remaining) sockets.append(socket(item.at.slot, item, partial, pack));
    return sockets;
  }

  function positive(n) { return Number.isSafeInteger(n) && n > 0; }
  function fits(item, grid) {
    const { col, row } = item.at;
    if (!grid || item.fits === false || !Number.isSafeInteger(col) || !Number.isSafeInteger(row) ||
        col < 0 || row < 0 || col >= grid.w || row >= grid.h) return false;
    if (!item.span) return true; // Ancla conocida, huella desconocida.
    const [w, h] = item.span;
    return positive(w) && positive(h) && col + w <= grid.w && row + h <= grid.h;
  }
  function place(item, pack) {
    const tile = itemButton(item, "tile", pack);
    const { col, row, flip } = item.at;
    const [w, h] = item.span || [];
    tile.style.gridColumn = (col + 1) + (w ? " / span " + w : "");
    tile.style.gridRow = (row + 1) + (h ? " / span " + h : "");
    if (flip) tile.append(el("span", "turn", "↻"));
    if (!item.known || !item.span) {
      tile.classList.add("invdb-unknown");
      tile.append(el("b", "question", "?"));
    } else {
      tile.append(icon(glyph(item)));
      if (w >= 3 && h >= 2) tile.append(el("strong", "name", nameOf(item)));
      if (w >= 3 && h >= 3) tile.append(stateText(item));
      if (w === 1 && h >= 2 && item.quantity) tile.append(el("small", "units", numbers.format(item.quantity.value)));
    }
    tile.dataset.level = item.health?.explicit ? item.health.level : "unknown";
    return tile;
  }

  // La lista junto a la rejilla conserva nombre, estado y controles incluso para una celda de 36 px.
  function contents(doc, pack) {
    const body = el("div", "contents");
    const children = pack.children.map(index => doc.nodes[index]);
    const sockets = accessories(pack, children, doc.status === "partial");
    if (sockets.childElementCount) body.append(sockets);
    const grid = pack.grid;
    const usable = grid && positive(grid.w) && positive(grid.h);
    const surface = el("div", "surface");
    const board = el("div", "grid");
    const list = el("div", "list");
    const outside = el("div", "outside");
    if (usable) {
      board.setAttribute("role", "group");
      board.setAttribute("aria-label", nameOf(pack) + " · " + size([grid.w, grid.h]));
      board.style.setProperty("--invdb-cols", grid.w);
      board.style.setProperty("--invdb-rows", grid.h);
      if (grid.source === "inferred") {
        board.classList.add("invdb-inferred");
        body.append(el("span", "estimate", "Tamaño mínimo estimado"));
      }
      const scroll = el("div", "scroll");
      scroll.append(board);
      surface.append(scroll);
      body.append(surface);
    }
    if (pack.flags.includes("cargo_ambiguous")) body.append(el("span", "estimate", "Rejilla ambigua según config"));
    for (const child of children) {
      if (child.at.kind !== "cargo") continue;
      if (!usable || !fits(child, grid)) outside.append(row(child, pack));
      else {
        board.append(place(child, pack));
        list.append(row(child, pack));
      }
    }
    if (list.childElementCount) surface.append(list);
    if (outside.childElementCount) {
      const title = el("strong", "outside-title", "Fuera de rejilla");
      title.prepend(icon("alert"));
      outside.prepend(title);
      body.append(outside);
    }
    return body;
  }
  function packHeading(item) {
    const head = el("div", "pack-head");
    head.title = describe(item);
    const name = el("h4", "pack-name", nameOf(item));
    name.prepend(icon(glyph(item)));
    head.append(name);
    if (item.grid) head.append(el("span", "dimensions", size([item.grid.w, item.grid.h])));
    return head;
  }
  function layout(doc) {
    const roots = doc.roots.map(i => doc.nodes[i]);
    const panels = el("div", "layout");
    const cargo = el("section", "cargo");
    const rank = item => {
      const index = order.indexOf(slotOf(item));
      return index < 0 ? order.length : index;
    };
    const packs = roots.filter(container).sort((a, b) => rank(a) - rank(b));
    cargo.append(heading("grid", "Contenedores", packs.length));
    for (const item of packs) {
      const section = el("section", "pack");
      const head = packHeading(item);
      head.append(openButton(item));
      const meta = el("div", "meta");
      meta.append(slotLabel(item.at.slot || "Sin ranura"), stateText(item));
      section.append(head, meta, contents(doc, item));
      cargo.append(section);
    }
    if (!packs.length) cargo.append(el("p", "muted", "Sin contenedores equipados."));
    panels.append(equipment(roots, doc.status === "partial"), cargo);
    return panels;
  }

  function warnings(doc) {
    const { catalog } = doc;
    const messages = [];
    if (doc.status === "partial") messages.push("Lectura parcial" + (doc.detail ? " · " + doc.detail : ""));
    if (catalog.state !== "ready") messages.push(catalog.state === "building" ? "Catálogo en preparación" : "Error de catálogo");
    if (catalog.mods_source === "none") messages.push("Sin lista de mods, solo vanilla");
    const notice = el("div", "notices");
    function report(entries, single, many) {
      if (!entries.length) return;
      const line = el("span", "warning", entries.length + " " + (entries.length === 1 ? single : many));
      const examples = entries.slice(0, 3).join(", ");
      line.append(el("span", "examples", examples + (entries.length > 3 ? "…" : "")));
      notice.append(line);
    }
    if (messages.length) notice.append(el("span", "warning", messages.join(" · ")));
    report(catalog.unreadable, "PBO ilegible", "PBO ilegibles");
    report(catalog.unknown_classes, "clase desconocida", "clases desconocidas");
    if (notice.childElementCount) notice.prepend(icon("alert"));
    return notice;
  }
  function emptyState(doc) {
    const line = el("div", "empty");
    const titles = { no_row: "Sin inventario guardado", no_data: "Sin datos de inventario",
      catalog_building: "Preparando el catálogo", error: "No se pudo leer el inventario" };
    line.append(icon("back"), el("strong", "empty-title", titles[doc.status] || "Inventario vacío"));
    if (doc.detail && doc.status !== "partial") line.append(el("p", "muted", doc.detail));
    return line;
  }
  function stamp(node, doc) {
    const { saved_at, db_mtime, precision_s } = doc.saved;
    const date = new Date(saved_at || db_mtime || NaN);
    node.hidden = !Number.isFinite(date.getTime()) || ["no_row", "no_data", "error", "catalog_building"].includes(doc.status);
    if (node.hidden) return;
    const clock = date.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
    node.title = (saved_at ? "Guardado" : "Modificación de la base") + " · " + date.toISOString().slice(0, 19).replace("T", " ") + " UTC" +
      (saved_at && precision_s ? " · Precisión " + precision_s + " s" : "");
    const minutes = Math.max(0, Math.floor((Date.now() - date) / 60000));
    node.replaceChildren(icon("clock"), saved_at ? `Guardado hace ${minutes} min` : "Guardado antes de " + clock);
  }

  // Las ventanas son hermanas dentro de la ficha. La jerarquía se deduce de los datos,
  // no del orden de apertura (un estuche también puede abrirse desde la rejilla principal).
  const mobile = matchMedia("(max-width: 640px)");
  function bringForward(win) {
    const index = stack.indexOf(win);
    if (index >= 0) stack.splice(index, 1);
    stack.push(win);
    stack.forEach((entry, i) => {
      entry.element.style.zIndex = 20 + i;
      entry.element.inert = mobile.matches && entry !== win;
    });
  }
  function position(win, x = win.x, y = win.y) {
    if (mobile.matches) return;
    const rect = win.element.closest("dialog")?.getBoundingClientRect();
    const right = Math.min(innerWidth, rect?.right ?? innerWidth);
    const left = Math.max(0, rect?.left ?? 0);
    const width = win.element.offsetWidth, height = win.element.offsetHeight;
    win.x = Math.max(left + 8, Math.min(x ?? (left + right - width) / 2, right - width - 8));
    win.y = Math.max(8, Math.min(y ?? (innerHeight - height) / 2, innerHeight - height - 8));
    win.element.style.left = win.x + "px";
    win.element.style.top = win.y + "px";
  }
  function windowShell(win, close) {
    const dialog = win.element;
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "false");
    dialog.tabIndex = -1;
    const bar = el("div", "bar");
    const back = button("back", "Atrás");
    back.append(icon("arrow"), "Atrás");
    const dismiss = button("close", "Cerrar");
    dismiss.append(icon("close"));
    dismiss.title = "Cerrar (Esc)";
    dismiss.onclick = back.onclick = () => close(win);
    bar.append(back, win.crumb, dismiss);
    dialog.append(bar, win.panel);
    dialog.addEventListener("focusin", () => bringForward(win));
    dialog.addEventListener("pointerdown", () => bringForward(win));
    let offset;
    bar.onpointerdown = event => {
      if (mobile.matches || event.button !== 0 || event.target.closest("button")) return;
      event.preventDefault();
      bar.setPointerCapture(event.pointerId);
      offset = [event.clientX - win.x, event.clientY - win.y];
      dialog.focus({ preventScroll: true });
    };
    bar.onpointermove = event => {
      if (bar.hasPointerCapture(event.pointerId)) position(win, event.clientX - offset[0], event.clientY - offset[1]);
    };
  }
  function itemDetails(item) {
    const detail = el("div", "detail");
    const description = el("div", "info");
    description.append(stateText(item), el("span", "amount", [quantity(item), liquid(item)].filter(Boolean).join(" · ")),
      el("span", "muted", location(item) + " · " + size(item.span || item.size)), el("code", "class", item.class));
    detail.append(icon(glyph(item)), description);
    return detail;
  }

  function mount(node, steam, fetchJson) {
    dispose(node);
    const controller = new AbortController();
    const { signal } = controller;
    const wrapper = el("section", "root");
    wrapper.setAttribute("aria-label", "Inventario");
    const main = el("div", "main");
    const header = el("div", "header");
    const title = el("h2", "title", "Inventario");
    title.tabIndex = -1;
    title.prepend(icon("back"));
    const time = el("span", "stamp");
    const source = el("span", "source", "Tamaños según config");
    const notice = el("div", "notice", "Cargando inventario…");
    notice.setAttribute("role", "status");
    const body = el("div", "body");
    header.append(title, time, source);
    main.append(header, notice, body);
    wrapper.append(main);
    node.replaceChildren(wrapper);
    const windows = new Map(), byId = new Map(), parent = new Map();
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) if (entry.target.isConnected) connectSlots(entry.target);
    });
    let doc, loading = false, poll;

    function announce(text) {
      notice.textContent = text;
      const top = stack.at(-1);
      if (text && mobile.matches && top && wrapper.contains(top.element)) top.panel.prepend(notice);
      else main.insertBefore(notice, body);
    }
    function pathTo(id) {
      const path = [];
      for (let cursor = id; cursor; cursor = parent.get(cursor)) path.unshift(cursor);
      return path;
    }
    function draw(win) {
      const item = byId.get(win.id);
      const path = pathTo(win.id).map(id => nameOf(byId.get(id))).join(" › ");
      win.crumb.textContent = win.crumb.title = path;
      win.element.setAttribute("aria-label", path);
      win.panel.replaceChildren(packHeading(item), container(item) ? contents(doc, item) : itemDetails(item));
      position(win);
    }

    // Conservar la acción concreta (baldosa o «Abrir») aunque cambien los índices del documento.
    function target(control) {
      if (!control || !wrapper.contains(control)) return null;
      const owner = control.closest(".invdb-window");
      return { owner: owner?.dataset.window, id: control.dataset.id, cls: control.classList[0],
        cargo: !!control.closest(".invdb-cargo") };
    }
    function restore(ref) {
      if (!ref) return;
      const scope = ref.owner ? windows.get(ref.owner)?.element : main;
      const candidates = scope?.querySelectorAll("." + CSS.escape(ref.cls)) || [];
      const control = [...candidates].find(el => el.dataset.id === ref.id && !!el.closest(".invdb-cargo") === ref.cargo);
      const top = stack.at(-1);
      const fallback = top && wrapper.contains(top.element) ? top.element : title;
      (control || fallback).focus({ preventScroll: true });
    }
    function remove(win) {
      windows.delete(win.id);
      stack.splice(stack.indexOf(win), 1);
      win.element.remove();
      main.inert = mobile.matches && windows.size > 0;
      if (stack.length) stack.at(-1).element.inert = false;
      if (win.element.contains(notice)) announce(notice.textContent);
    }
    function close(win) {
      for (const other of windows.values()) {
        if (pathTo(other.id).includes(win.id)) remove(other);
      }
      restore(win.opener);
    }
    function open(control) {
      const id = control.dataset.id;
      let win = windows.get(id);
      if (!win) {
        const previous = stack.at(-1);
        win = { id, element: el("section", "window"), crumb: el("strong", "crumb"), panel: el("div", "panel") };
        if (previous && !mobile.matches) {
          win.x = previous.x + 24;
          win.y = previous.y + 24;
        }
        windows.set(id, win);
        win.element.dataset.window = id;
        windowShell(win, close);
        wrapper.append(win.element);
        draw(win);
      }
      win.opener = target(control);
      bringForward(win);
      main.inert = mobile.matches;
      const first = win.panel.querySelector(".invdb-tile, .invdb-equipped, .invdb-entry");
      (first || win.element).focus({ preventScroll: true });
    }

    function activate(event) {
      const control = event.target.closest("button[data-id]");
      if (!control || event.repeat) return;
      if (event.type === "keydown" && event.key !== "Enter") return;
      if (event.type === "click" && event.detail && event.pointerType !== "touch" && !control.matches(".invdb-open")) return;
      event.preventDefault();
      open(control);
    }
    for (const type of ["click", "dblclick", "keydown"]) wrapper.addEventListener(type, activate, { signal });
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const win = stack.at(-1);
      const origin = event.target instanceof Element ? event.target : document.activeElement;
      if (!win || !wrapper.contains(win.element) || win.element.closest("dialog") !== origin?.closest("dialog")) return;
      event.preventDefault(); // La ficha puede ser un <dialog> modal del panel.
      close(win);
    }, { signal, capture: true });
    window.addEventListener("resize", () => {
      main.inert = mobile.matches && windows.size > 0;
      for (const win of windows.values()) {
        win.element.inert = mobile.matches && win !== stack.at(-1);
        position(win);
      }
    }, { signal });

    function render(photo) {
      let focus = target(document.activeElement);
      doc = photo;
      byId.clear();
      parent.clear();
      for (const item of doc.nodes) {
        byId.set(item.id, item);
        for (const index of item.children) parent.set(doc.nodes[index].id, item.id);
      }
      stamp(time, doc);
      source.hidden = !doc.roots.length;
      const available = doc.status === "ok" || doc.status === "partial";
      observer.disconnect();
      body.replaceChildren(warnings(doc), available && doc.roots.length ? layout(doc) : emptyState(doc));
      const board = body.querySelector(".invdb-board");
      if (board) observer.observe(board);
      const removed = [];
      for (const win of [...windows.values()].reverse()) {
        if (available && byId.has(win.id)) draw(win);
        else {
          removed.push(win.element.querySelector(".invdb-pack-name").textContent);
          if (focus?.owner === win.id) focus = win.opener;
          remove(win);
        }
      }
      const closed = removed.slice(0, 3).join(", ") + (removed.length > 3 ? "…" : "");
      announce(closed ? "Ventanas cerradas al actualizar el inventario · " + closed : "");
      restore(focus);
    }
    async function read() {
      if (loading || signal.aborted) return;
      loading = true;
      poll = setTimeout(() => { poll = null; tick(); }, 180000);
      try {
        const data = await fetchJson(signal);
        if (signal.aborted) return;
        if (data.steam64 !== steam || data.photo?.steam64 !== steam || data.photo?.schema !== 2) {
          dispose(node);
          node.textContent = "La respuesta de inventario no corresponde a esta ficha.";
          return;
        }
        render(data.photo);
      } catch (error) {
        if (signal.aborted) return;
        if (error.status === 401 || error.status === 403) {
          dispose(node);
          node.hidden = true;
          return;
        }
        announce(doc ? "No se pudo actualizar. Se conserva la última lectura." : "No se pudo consultar el inventario.");
      } finally {
        loading = false;
      }
    }
    function tick() {
      if (!node.isConnected) { dispose(node); return; }
      if (document.hidden || !node.getClientRects().length) return;
      if (doc) stamp(time, doc);
      if (poll == null) read();
    }
    const timer = setInterval(tick, 30000);
    document.addEventListener("visibilitychange", tick, { signal });
    mounts.set(node, () => {
      controller.abort();
      clearInterval(timer);
      clearTimeout(poll);
      observer.disconnect();
      for (const win of windows.values()) remove(win);
      wrapper.remove();
    });
    read();
  }
  function dispose(node) {
    mounts.get(node)?.();
    mounts.delete(node);
  }
  window.SGInventoryDb = { mount, dispose };
})();
