"""Horas del panel en la zona del navegador: se ejecutan las funciones reales de `app.js`.

Los instantes viajan en UTC y se pintan en hora local con el UTC en el `title`. Lo que llega
sin zona (agentes sin actualizar) es hora del servidor: se deja igual y se avisa.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "sgpanel" / "static"

PROBE = r"""
const vm = require("node:vm");
const source = require("node:fs").readFileSync(process.argv[2], "utf8");
const node = new Proxy(function () {}, {
  get: (target, key) => key === Symbol.toPrimitive ? () => "" : key === "length" ? 0 : node,
  apply: () => node, set: () => true, has: () => true,
});
class Observer { observe() {} unobserve() {} disconnect() {} }
const ctx = vm.createContext({
  window: { addEventListener() {} }, matchMedia: () => ({ matches: false, addEventListener() {} }),
  document: { querySelector: () => node, querySelectorAll: () => [], getElementById: () => node, createElement: () => node,
    addEventListener() {}, cookie: "", documentElement: node, body: node },
  ResizeObserver: Observer, IntersectionObserver: Observer, MutationObserver: Observer, performance: { now: () => 0 }, console,
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  location: { hash: "", search: "", pathname: "/" }, navigator: {}, URLSearchParams, AbortController,
});
vm.runInContext(source.replace(/\nsetup\(\);\s*$/, ""), ctx);
const winter = "2026-12-20T23:30:47Z", summer = "2026-07-20T22:30:47Z";
const result = vm.runInContext(`(${(winter, summer, days) => ({
  stamps: [winter, summer, winter.replace("Z", "+00:00"), Date.parse(winter) / 1000].map(localStamp),
  naive: localStamp("2026-12-20T23:30:47"), missing: localStamp(null),
  html: localTime(winter), epoch: localTime(Date.parse(summer) / 1000), server: localTime("2026-12-20T23:30:47"),
  none: localTime(null), hostile: localTime("<img src=x onerror=1>"), zones: [winter, summer].map((iso) => zoneLabel(new Date(iso))),
  days: days.map((day) => dayBounds(day)),
  empty: [0, -5, "1 Z", "2026-99-99T99:99:99Z"].map(localStamp), spelled: ["z", "+0000"].map((end) => localTime(winter.replace("Z", end))),
  odd: localTime("1 Z"), photo: [snapshotTime(null), snapshotTime(undefined), snapshotTime(winter)],
  hints: (state.data = { storage_meta: { available: true } }, [entryExpiry(winter),
    inventoryOrigin({ source: "live", taken_at: winter, data: { taken_at: winter } }),
    storageDetail({ id: "g", storage: { scanned_at: winter } })]),
  absent: incidentEvidence({ rule: "panel_while_playing", evidence: { overlap: {} } }),
})})(${JSON.stringify(winter)}, ${JSON.stringify(summer)}, ${process.argv[3]})`, ctx);
process.stdout.write(JSON.stringify(result));
"""

EXPECTED = {
    "Europe/Madrid": {
        "winter": "21/12/2026 00:30:47",
        "summer": "21/07/2026 00:30:47",
        "zones": ["Hora local · UTC+1", "Hora local · UTC+2"],
        "days": {
            "2026-12-20": ("2026-12-19T23:00:00.000Z", "2026-12-20T23:00:00.000Z"),
            "2026-07-20": ("2026-07-19T22:00:00.000Z", "2026-07-20T22:00:00.000Z"),
            # Ese día tiene 23 horas: el reloj se adelanta.
            "2027-03-28": ("2027-03-27T23:00:00.000Z", "2027-03-28T22:00:00.000Z"),
        },
    },
    "America/New_York": {
        "winter": "20/12/2026 18:30:47",
        "summer": "20/07/2026 18:30:47",
        "zones": ["Hora local · UTC−5", "Hora local · UTC−4"],
        "days": {
            "2026-12-20": ("2026-12-20T05:00:00.000Z", "2026-12-21T05:00:00.000Z"),
            # Ese día tiene 25 horas: el reloj se atrasa.
            "2026-11-01": ("2026-11-01T04:00:00.000Z", "2026-11-02T05:00:00.000Z"),
        },
    },
    "Asia/Kolkata": {
        "winter": "21/12/2026 05:00:47",
        "summer": "21/07/2026 04:00:47",
        "zones": ["Hora local · UTC+5:30", "Hora local · UTC+5:30"],
        "days": {"2026-12-20": ("2026-12-19T18:30:00.000Z", "2026-12-20T18:30:00.000Z")},
    },
    "UTC": {
        "winter": "20/12/2026 23:30:47",
        "summer": "20/07/2026 22:30:47",
        "zones": ["Hora local · UTC+0", "Hora local · UTC+0"],
        "days": {"2026-12-20": ("2026-12-20T00:00:00.000Z", "2026-12-21T00:00:00.000Z")},
    },
}


@pytest.mark.skipif(shutil.which("node") is None, reason="necesita node")
@pytest.mark.parametrize("zone", sorted(EXPECTED))
def test_times_and_day_filters_follow_the_browser_zone(zone, tmp_path):
    want = EXPECTED[zone]
    probe = tmp_path / "probe.cjs"
    probe.write_text(PROBE, encoding="utf-8")
    run = subprocess.run(
        ["node", str(probe), str(STATIC / "app.js"), json.dumps(list(want["days"]))],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "TZ": zone},
    )
    assert run.returncode == 0, run.stderr[-1500:]
    got = json.loads(run.stdout)
    assert got["stamps"] == [want["winter"], want["summer"], want["winter"], want["winter"]]
    assert got["zones"] == want["zones"]
    assert [tuple(day) for day in got["days"]] == list(want["days"].values())
    # El UTC exacto queda en el tooltip y el instante en `datetime`.
    assert want["winter"].split()[1] in got["html"] and want["winter"].split()[0] in got["html"]
    assert 'title="20/12/2026 23:30:47 UTC"' in got["html"]
    assert 'datetime="2026-12-20T23:30:47' in got["html"]
    assert 'title="20/07/2026 22:30:47 UTC"' in got["epoch"]
    # Sin zona es hora del servidor: ni se convierte ni se le inventa un UTC.
    assert got["naive"] == "20/12/2026 23:30:47"
    assert "hora del servidor" in got["server"].lower() and "UTC" not in got["server"]
    assert got["missing"] == "—" and "<time" not in got["none"]
    assert "<img" not in got["hostile"]
    # Un 0 es «sin fecha», no 1970; y un texto que no es una fecha no se convierte en una.
    assert got["empty"] == ["—"] * 4 and "<time" not in got["odd"]
    for html in got["spelled"]:
        assert want["winter"].split()[1] in html and 'datetime="2026-12-20T23:30:47.000Z"' in html
    assert got["photo"][:2] == ["", ""] and want["winter"].split()[1] in got["photo"][2]
    # «hace 3 min» o «En 5 d» no enseñan la hora: el tooltip lleva la local y la UTC.
    for html in got["hints"]:
        title = html.split('title="', 1)[1].split('"', 1)[0]
        assert want["winter"] in title and "20/12/2026 23:30:47 UTC" in title
    assert "—" not in got["absent"]


def test_no_view_announces_utc_times():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "Horas en UTC" not in html + app
    for header in ("Inicio (UTC)", "Fin (UTC)", "Último acceso (UTC)"):
        assert header not in html + app
    # El recuento de bloqueos sí va por día UTC en el agente.
    assert "Día (UTC)" in app
