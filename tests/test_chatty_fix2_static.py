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
    attributes: {}, removedAttrs: [],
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
  "chatty-channels","chatty-status"];
for (const id of ids) els[id] = makeEl(id);
const kindInputs = [];
const document = {
  getElementById: (id) => els[id] || null,
  querySelector: (sel) => (sel === "#tab-chatty" ? els["tab-chatty"] : null),
  querySelectorAll: (sel) => (sel === "#chatty-kinds input:checked" ? kindInputs.filter((i) => i.checked) : []),
  createElement: (tag) => { const e = makeEl(""); e.tag = tag; if (tag === "input") kindInputs.push(e); return e; },
};
const pending = [];
function fetch(url) {
  return new Promise((res, reject) => pending.push({ url, reject,
    resolve: (body) => res({ status: 200, ok: true, json: async () => body }) }));
}
const ctx = {
  document, window: {}, console, setTimeout, clearTimeout, setInterval, clearInterval,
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
  const present = take("/channels/1/present");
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
  els["chatty-present-channel"].value = "1";
  els["chatty-present-channel"].listeners.change[0]();
  await settle();
  const slow = take("/channels/1/present");
  els["chatty-present-channel"].value = "2";
  els["chatty-present-channel"].listeners.change[0]();
  await settle();
  const asked2 = pending.filter((p) => p.url.includes("/channels/2/present")).length;
  slow.resolve({ mode: "irc", viewers: [{ login: "espectador_canal_1" }], total: 1 });
  await settle();
  const painted1 = els["chatty-present-body"].innerHTML.includes("espectador_canal_1");
  if (asked2 !== 1) fail("el canal 2 no se pidió al cambiar el selector (" + asked2 + ")");
  if (painted1) fail("la respuesta vieja del canal 1 se pintó con el canal 2 seleccionado");
  const second = take("/channels/2/present");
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
