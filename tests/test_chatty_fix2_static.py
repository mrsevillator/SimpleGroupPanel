"""Regresiones de la ronda 2 en `chatty.js` (REVIEW-R2, puntos e y d).

Se ejecuta el fichero real en Node con un DOM mínimo (como el repro del
revisor): sin navegador, pero con las respuestas del contrato controladas a
mano. Si Node no está instalado, los tests se saltan (igual que el chequeo de
sintaxis de `test_chatty_static.py`).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "sgpanel" / "static"

PROLOGUE = r'''
"use strict";
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");

function makeEl(id) {
  return {
    id, value: "", checked: false, dataset: {}, href: "", textContent: "", hidden: false,
    disabled: false, innerHTML: "", children: [], listeners: {}, className: "", type: "",
    attributes: {}, removedAttrs: [], style: {},
    getBoundingClientRect() { return this.rect; },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    append(...items) { this.children.push(...items); },
    setAttribute(name, value) { this.attributes[name] = String(value); },
    removeAttribute(name) {
      this.removedAttrs.push(name);
      delete this.attributes[name];
      if (name === "href") this.href = "";
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
  };
}
const els = {};
const ids = ["tab-chatty","chatty-download-csv","chatty-download-jsonl","chatty-feed-body","chatty-feed-channel",
  "chatty-feed-error","chatty-feed-form","chatty-feed-loaded","chatty-feed-more","chatty-feed-pager",
  "chatty-feed-search","chatty-feed-suspects","chatty-feed-total","chatty-kinds","chatty-period",
  "chatty-present-body","chatty-present-channel","chatty-present-meta","chatty-present-note","chatty-present-search",
  "chatty-feed-options","chatty-present-options","chatty-matches-channel","chatty-matches-options",
  "chatty-matches-body","chatty-matches-kind","chatty-channels","chatty-status"];
for (const id of ids) els[id] = makeEl(id);
for (const name of ["present", "feed", "matches"]) {
  const button = els["chatty-" + name + "-channel"], options = els["chatty-" + name + "-options"];
  const all = makeEl("all"), counter = makeEl("counter");
  options.querySelector = (sel) => sel === "[data-all]" ? all : counter;
  button.parentElement = { contains: (target) => [button, options, all].includes(target) };
  button.closest = options.closest = () => button.parentElement;
}
const kindInputs = [];
const document = {
  listeners: {}, addEventListener: makeEl("").addEventListener,
  getElementById: (id) => els[id] || null,
  querySelector: (sel) => ({
    "#tab-chatty": els["tab-chatty"],
    ".topbar": { getBoundingClientRect: () => ({ bottom: 56 }) },
    ".statusline": { getBoundingClientRect: () => ({ top: 604 }) },
  }[sel] || null),
  querySelectorAll: (sel) => (sel === "#chatty-kinds input:checked" ? kindInputs.filter((i) => i.checked) : []),
  createElement: (tag) => { const e = makeEl(""); e.tag = tag; if (tag === "input") kindInputs.push(e); return e; },
};
const pending = [];
function fetch(url) {
  return new Promise((res, reject) => pending.push({ url, reject,
    resolve: (body) => res({ status: 200, ok: true, json: async () => body }) }));
}
const timers = new Set();
function flushTimers() {
  for (const f of [...timers]) { timers.delete(f); f(); }
}
const ctx = {
  document, window: {}, console, setInterval, clearInterval,
  innerHeight: 640, listeners: {}, addEventListener: makeEl("").addEventListener,
  setTimeout(f) { timers.add(f); return f; },
  clearTimeout(f) { timers.delete(f); },
  URLSearchParams, Intl, Date, Number, Array, Object, String, Boolean, Math, Promise, JSON,
  facts: () => "", setCount: () => {}, fetch, csrfToken: () => "t", location: { replace() {} },
  esc: (s) => String(s), put: (el, html) => { el.innerHTML = html; },
  badge: (t) => `[${t}]`, empty: (n, msg) => `<empty>${msg}</empty>`,
  number: new Intl.NumberFormat("es-ES"), allowedView: () => true, has: () => false,
  CSS: { escape: (s) => s },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(src, ctx);
const Chatty = ctx.Chatty;
const tick = () => new Promise((r) => setImmediate(r));
async function settle() { for (let i = 0; i < 10; i++) await tick(); }
function take(fragment) {
  const i = pending.findIndex((p) => p.url.includes(fragment));
  if (i < 0) throw new Error("sin petición " + fragment + " en " + JSON.stringify(pending.map((p) => p.url)));
  return pending.splice(i, 1)[0];
}
function fail(message) { console.error("FALLO: " + message); process.exit(1); }
function choose(section, value, checked = true, flush = true) {
  els["chatty-" + section + "-options"].listeners.change[0]({ target: { type: "checkbox", value, checked } });
  if (flush) flushTimers();
}
async function boot() {
  Chatty.setup();
  const loading = Chatty.load(true);
  loading.catch((e) => console.error("load err", e));
  await settle();
  take("/api/chatty/channels").resolve({
    enabled: true, capabilities: {}, max_channels: 10,
    channels: [{ id: 1, login: "canal_uno", status: {} }, { id: 2, login: "canal_dos", status: {} }],
  });
  await settle();
  const present = take("/api/chatty/present?");
  if (present.url.includes("channel=")) fail("sin selección se deben pedir todos los canales");
  const matches = pending.find((p) => p.url.includes("match"));
  if (matches) { pending.splice(pending.indexOf(matches), 1); matches.resolve({ matches: [] }); }
  present.resolve({ mode: "irc", viewers: [{ login: "espectador_inicial" }], total: 1 });
  await settle();
  take("/api/chatty/events").resolve({ events: [], matched: 0, kinds: {} });
  await loading;
  await settle();
}
'''

CASE_E = r'''
(async () => {
  await boot();
  // Refresco del canal 1 en vuelo y el usuario cambia el selector al canal 2.
  els["chatty-present-search"].value = "";
  choose("present", "1");
  await settle();
  const slow = take("/api/chatty/present?channel=1&limit=");
  choose("present", "2");
  const both = take("/api/chatty/present?channel=1&channel=2");
  choose("present", "1", false);
  await settle();
  const asked2 = pending.filter((p) => p.url.includes("/api/chatty/present?channel=2&limit=")).length;
  slow.resolve({ mode: "irc", viewers: [{ login: "espectador_canal_1" }], total: 1 });
  both.resolve({ viewers: [{ login: "espectador_canal_1" }], total: 1 });
  await settle();
  const painted1 = els["chatty-present-body"].innerHTML.includes("espectador_canal_1");
  if (asked2 !== 1) fail("el canal 2 no se pidió al cambiar el selector (" + asked2 + ")");
  if (painted1) fail("la respuesta vieja del canal 1 se pintó con el canal 2 seleccionado");
  const second = take("/api/chatty/present?channel=2&limit=");
  second.resolve({ mode: "irc", viewers: [{ login: "espectador_canal_2" }], total: 1 });
  await settle();
  if (!els["chatty-present-body"].innerHTML.includes("espectador_canal_2")) fail("el canal 2 no se pintó");
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error("FALLO", (e && e.stack) || e); process.exit(1); });
'''

CASE_D = r'''
(async () => {
  await boot();
  els["chatty-feed-search"].value = "viejo";
  els["chatty-feed-form"].listeners.submit[0]({ preventDefault() {} });
  await settle();
  take("/api/chatty/events").resolve({ events: [], matched: 0, kinds: {} });
  await settle();
  const before = els["chatty-download-csv"].href;
  if (!before.includes("q=viejo")) fail("el enlace no salió de la consulta: " + before);

  // Sin ningún tipo marcado: ni petición nueva ni descarga con los filtros viejos.
  for (const input of kindInputs) input.checked = false;
  const eventsBefore = pending.filter((p) => p.url.includes("/api/chatty/events")).length;
  els["chatty-feed-form"].listeners.change[0]({ target: { id: "", dataset: { kind: "message" } } });
  await settle();
  const asked = pending.filter((p) => p.url.includes("/api/chatty/events")).length - eventsBefore;
  if (asked !== 0) fail("sin tipos no se debe pedir nada al servidor (" + asked + ")");
  if (!els["chatty-feed-error"].textContent.includes("al menos un tipo")) fail("falta el aviso de tipos");
  if (els["chatty-download-csv"].href !== "") fail("la descarga sigue con la consulta anterior: " + els["chatty-download-csv"].href);
  if (!els["chatty-download-csv"].removedAttrs.includes("href")) fail("no se quitó el href de la descarga");

  // Con un tipo marcado y otra búsqueda, filas y descarga salen de la consulta vigente.
  kindInputs[0].checked = true;
  els["chatty-feed-search"].value = "nuevo";
  els["chatty-feed-form"].listeners.submit[0]({ preventDefault() {} });
  await settle();
  take("/api/chatty/events").resolve({ events: [], matched: 0, kinds: {} });
  await settle();
  const after = els["chatty-download-csv"].href;
  if (!after.includes("q=nuevo")) fail("el enlace no sigue la consulta vigente: " + after);
  if (after.includes("q=viejo")) fail("la descarga sigue con la búsqueda vieja");
  if (after.includes("limit=200")) fail("la descarga arrastra limit=200");
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error("FALLO", (e && e.stack) || e); process.exit(1); });
'''


CASE_CHANNELS = r'''
(async () => {
  await boot();
  choose("feed", "1");
  const slow = take("/events?channel=1&since=");
  if (els["chatty-download-csv"].href) fail("se puede descargar una búsqueda anterior");
  choose("feed", "2");
  const both = take("/events?channel=1&channel=2");
  choose("matches", "2");
  const previous = take("/matches?channel=2&limit=1000");
  choose("matches", "1");
  take("/matches?channel=2&channel=1").resolve({ matches: [{ viewer_login: "vigente" }] });
  both.resolve({ events: [], matched: 0, kinds: {} });
  await settle();
  slow.resolve({ events: [], matched: 0, kinds: {} });
  previous.resolve({ matches: [{ viewer_login: "anterior" }] });
  await settle();
  if (!els["chatty-matches-body"].innerHTML.includes("vigente")) fail("se pintaron coincidencias antiguas");
  for (const format of ["csv", "jsonl"]) {
    const url = els["chatty-download-" + format].href;
    const params = new URLSearchParams(url.split("?")[1]);
    if (params.getAll("channel").join(",") !== "1,2" || params.get("format") !== format) fail(url);
  }
  choose("feed", "1", false, false);
  choose("feed", "2", false, false);
  if (pending.length || timers.size !== 1) fail("no se agruparon los cambios consecutivos");
  flushTimers();
  if (take("/events?since=").url.includes("channel=")) fail("quitar la última casilla no muestra todos");
  if (els["chatty-feed-channel"].textContent !== "Canales: Todos") fail("resumen incorrecto");
  process.exit(0);
})().catch((e) => { console.error("FALLO", (e && e.stack) || e); process.exit(1); });
'''


CASE_MATCH_TYPES = r'''
(async () => {
  await boot();
  const kind = els["chatty-matches-kind"], body = els["chatty-matches-body"];
  ctx.badge = (label, tone = "") => "[" + label + "|" + tone + "]";
  choose("matches", "2");
  const all = take("/matches?");
  if (all.url.includes("kind=")) fail(all.url);
  kind.value = "sniping";
  kind.listeners.change[0]();
  const warning = take("/matches?channel=2&limit=1000&kind=sniping");
  kind.value = "possible";
  kind.listeners.change[0]();
  take("/matches?channel=2&limit=1000&kind=possible").resolve({ matches: [
    { id: 8, incident_id: 17, server_id: "nexo-2", kind: "possible", viewer_login: "ana" },
  ] });
  await settle();
  warning.resolve({ matches: [{ kind: "sniping", viewer_login: "tarde" }] });
  all.reject(new Error("petición anterior"));
  await settle();
  if (!/<tr>\s*<td>\[Posible\|\]<\/td>/.test(body.innerHTML) ||
      !body.innerHTML.includes('data-match-incident="17"') || !body.innerHTML.includes('data-server-id="nexo-2"')) fail(body.innerHTML);
  kind.value = "";
  kind.listeners.change[0]();
  const reset = take("/matches?channel=2&limit=1000");
  if (reset.url.includes("kind=")) fail(reset.url);
  reset.resolve({ matches: [{ kind: "sniping", incident_id: 18 }] });
  await settle();
  if (!/<tr>\s*<td>\[Stream sniping\|warn\]<\/td>/.test(body.innerHTML) ||
      !body.innerHTML.includes('data-match-incident="18"')) fail(body.innerHTML);
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
'''


CASE_MATCH_STATUS = r'''
(async () => {
  const kind = els["chatty-matches-kind"], body = els["chatty-matches-body"];
  ctx.empty = (columns, text) => columns + ":" + text;
  kind.disabled = true;
  await boot();
  if (kind.disabled || body.innerHTML !== "9:Sin coincidencias en los últimos 30 días.") fail(body.innerHTML);
  kind.value = "possible";
  kind.listeners.change[0]();
  take("/matches?limit=1000&kind=possible").resolve({ matches: [] });
  await settle();
  if (!body.innerHTML.includes("con estos filtros")) fail(body.innerHTML);
  kind.value = "";
  choose("matches", "1");
  take("/matches?channel=1&limit=1000").resolve({ matches: [] });
  await settle();
  if (!body.innerHTML.includes("con estos filtros")) fail(body.innerHTML);

  kind.listeners.change[0]();
  const late = take("/matches?");
  const disabling = Chatty.load(true);
  take("/api/chatty/channels").resolve({ enabled: false, channels: [] });
  await disabling;
  late.resolve({ matches: [{ viewer_login: "tarde" }] });
  await settle();
  if (!kind.disabled || !els["chatty-matches-channel"].disabled ||
      body.innerHTML !== "9:Chatty no está activado en panel.toml.") fail(body.innerHTML);
  kind.listeners.change[0]();
  if (pending.length) fail("petición con Chatty desactivado: " + pending[0].url);
  await boot();
  if (kind.disabled || !body.innerHTML.startsWith("9:Sin coincidencias")) fail("no se reactivó el historial");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
'''


CASE_EMPTY_QUERY = r'''
(async () => {
  await boot();
  const period = { dataset: { minutes: "0" } };
  els["chatty-period"].listeners.click[0]({ target: { closest: () => period } });
  const first = take("/events?limit=200");
  const search = els["chatty-feed-search"];
  search.value = "pepe";
  els["chatty-feed-form"].listeners.input[0]({ target: search });
  first.resolve({ events: [{ kind: "message", text: "sin filtro" }], matched: 2, next_before: "cur1" });
  await settle();
  for (const format of ["csv", "jsonl"]) {
    const url = els["chatty-download-" + format].href;
    if (url !== "/api/chatty/download?format=" + format) fail(url);
  }
  els["chatty-feed-more"].listeners.click[0]();
  const second = take("/events?");
  if (second.url !== "/api/chatty/events?limit=200&before=cur1") fail(second.url);
  flushTimers();
  take("/events?q=pepe&limit=200").resolve({ events: [{ text: "pepe" }] });
  second.resolve({ events: [{ text: "viejo" }] });
  await settle();
  const html = els["chatty-feed-body"].innerHTML;
  if (!html.includes("pepe") || html.includes("viejo")) fail(html);
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
'''


CASE_PICKER = r'''
(async () => {
  await boot();
  const button = els["chatty-present-channel"], options = els["chatty-present-options"];
  button.rect = { top: 310, bottom: 341 };
  button.listeners.click[0]();
  function checkSpace() {
    const height = parseFloat(options.style.maxHeight);
    if (!(height > 0)) fail("falta acotar la altura");
    const top = options.dataset.above === "true" ? button.rect.top - 4 - height : button.rect.bottom + 4;
    if (top < 56 || top + height > 604) fail("opciones tapadas por las barras");
  }
  checkSpace();
  button.rect = { top: 420, bottom: 451 };
  ctx.listeners.scroll[0]();
  checkSpace();
  if (options.dataset.above !== "true") fail("no se recolocó hacia arriba");
  button.rect = { top: 100, bottom: 131 };
  ctx.listeners.resize[0]();
  checkSpace();
  if (options.dataset.above !== "false") fail("no se recolocó hacia abajo");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
'''


CASE_FOCUS = r'''
(async () => {
  await boot();
  const button = els["chatty-present-channel"], options = els["chatty-present-options"];
  button.rect = { top: 180, bottom: 211 };
  button.listeners.click[0]();
  document.listeners.focusin[0]({ target: options });
  if (options.hidden || button.attributes["aria-expanded"] !== "true") fail("se cerró dentro");
  document.listeners.focusin[0]({ target: els["chatty-matches-channel"] });
  if (!options.hidden || button.attributes["aria-expanded"] !== "false") fail("sigue abierto en otro selector");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
'''


CASE_PROFILES = r'''
(async () => {
  await boot();
  choose("present", "1");
  take("/present?").resolve({ viewers: [{ login: "nueva", channel_id: 3, channel_login: "reciente" }] });
  choose("matches", "1");
  const steam64 = "76561190000000001", cftools_id = "0123456789ABCDEF01234567";
  take("/matches?").resolve({ matches: [
    { player_name: "Ana", steam64, cftools_id, incident_id: 9 },
    { player_name: "Bea", steam64, cftools_id: null },
    { player_name: "Eva", steam64: steam64 + "0", cftools_id: "g".repeat(24) },
    { player_name: "Sol", steam64: [steam64], cftools_id: cftools_id + "/" },
  ] });
  await settle();
  if (!els["chatty-present-body"].innerHTML.includes("reciente")) fail("falta el login de la presencia");
  const rows = els["chatty-matches-body"].innerHTML.split("</tr>");
  if (!rows[0].includes("incident:9")) fail("se perdió la incidencia");
  for (const [i, service, href] of [
    [0, "Steam", "https://steamcommunity.com/profiles/" + steam64],
    [0, "CFTools", "https://app.cftools.cloud/profile/" + cftools_id],
    [1, "Steam", "https://steamcommunity.com/profiles/" + steam64],
  ]) {
    const link = (rows[i].match(/<a [^>]+>[^<]+<\/a>/g) || []).find(a => a.includes('href="' + href + '"'));
    if (!link || !link.includes('target="_blank"') || !link.includes('rel="noopener noreferrer"') ||
        !link.includes(">" + service + "<") || !link.includes('aria-label="' + service + " de " + (i ? "Bea" : "Ana"))) fail(rows[i]);
  }
  if (rows[1].includes("app.cftools") || rows[2].includes("<a ") || rows[3].includes("<a ")) fail("perfil inválido");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
'''


def _run_case(tmp_path: Path, body: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node no está instalado: no se puede ejecutar chatty.js")
    script = tmp_path / "probe.js"
    script.write_text(PROLOGUE + body, encoding="utf-8")
    result = subprocess.run(
        [node, str(script), str(STATIC / "chatty.js")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_el_selector_de_presentes_no_pinta_otro_canal(tmp_path: Path):
    """Con una carga del canal 1 en vuelo, cambiar al 2 pide y pinta el 2."""
    _run_case(tmp_path, CASE_E)


def test_sin_tipos_marcados_la_descarga_no_arrastra_la_busqueda_anterior(tmp_path: Path):
    _run_case(tmp_path, CASE_D)


def test_filtros_independientes_y_descargas_ante_respuestas_tardias(tmp_path: Path):
    _run_case(tmp_path, CASE_CHANNELS)


def test_historial_por_tipo_conserva_canal_y_descarta_respuestas_y_errores_tardios(tmp_path: Path):
    _run_case(tmp_path, CASE_MATCH_TYPES)


def test_historial_vacio_filtrado_y_desactivado_con_lectura_en_vuelo(tmp_path: Path):
    _run_case(tmp_path, CASE_MATCH_STATUS)


def test_todo_sin_filtros_conserva_la_consulta_vacia_hasta_el_debounce(tmp_path: Path):
    _run_case(tmp_path, CASE_EMPTY_QUERY)


def test_opciones_entre_barras_al_desplazar_y_redimensionar(tmp_path: Path):
    _run_case(tmp_path, CASE_PICKER)


def test_foco_directo_a_otro_selector_cierra_el_anterior(tmp_path: Path):
    _run_case(tmp_path, CASE_FOCUS)


def test_perfiles_validados_e_identificacion_de_canales_nuevos(tmp_path: Path):
    _run_case(tmp_path, CASE_PROFILES)
