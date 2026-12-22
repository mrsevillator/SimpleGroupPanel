"""Ejecuta las funciones reales de `app.js` en node, con un documento de mentira.

`document.querySelector(selector)` devuelve siempre el mismo elemento para el mismo selector: una prueba puede
rellenar un campo, llamar a la función que lo lee y mirar después lo que ha escrito en otro.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

STATIC = Path(__file__).resolve().parents[1] / "sgpanel" / "static"

PROBE = r"""
const vm = require("node:vm"), fs = require("node:fs");
const source = fs.readFileSync(process.argv[2], "utf8");
const any = new Proxy(function () {}, {
  get: (target, key) => key === Symbol.toPrimitive ? () => "" : key === "length" ? 0 : any,
  apply: () => any, set: () => true, has: () => true,
});
const elements = new Map();
const element = () => new Proxy({
  value: "", innerHTML: "", textContent: "", disabled: false, hidden: false, checked: false, dataset: {},
  matches: () => false, contains: () => false, querySelectorAll: () => [],
}, { get: (own, key) => key in own ? own[key] : any });
const $ = (selector) => {
  if (!elements.has(selector)) elements.set(selector, element());
  return elements.get(selector);
};
class Observer { observe() {} unobserve() {} disconnect() {} }
const store = { getItem: () => null, setItem() {}, removeItem() {} };
const ctx = vm.createContext({
  window: { addEventListener() {} }, matchMedia: () => ({ matches: false, addEventListener() {} }),
  document: { querySelector: $, querySelectorAll: () => [], getElementById: (id) => $("#" + id), createElement: element,
    addEventListener() {}, cookie: "", documentElement: any, body: any, activeElement: null },
  ResizeObserver: Observer, IntersectionObserver: Observer, MutationObserver: Observer, performance: { now: () => 0 }, console,
  requestAnimationFrame: () => 0, sessionStorage: store, localStorage: store,
  location: { hash: "", search: "", pathname: "/" }, navigator: {}, URLSearchParams, AbortController,
});
vm.runInContext(source.replace(/\nsetup\(\);\s*$/, ""), ctx);
const { body, data } = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(vm.runInContext(`((data, $) => { ${body} })`, ctx)(data, $)) ?? "null");
"""


def run(tmp_path: Path, body: str, data: Any = None) -> Any:
    """Ejecuta `body` dentro de `app.js`; `data` llega como variable y `$` da los elementos de mentira."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("hace falta node")
    probe = tmp_path / "app-js.cjs"
    probe.write_text(PROBE, encoding="utf-8")
    done = subprocess.run(
        [node, str(probe), str(STATIC / "app.js")],
        input=json.dumps({"body": body, "data": data}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)
