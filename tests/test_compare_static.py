"""Comparar dos jugadores en el mapa: se ejecutan las funciones reales de `app.js`.

La muerte de uno a manos del otro llega en las dos historias y tiene que salir una sola vez.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

STATIC = Path(__file__).resolve().parents[1] / "sgpanel" / "static"
ANA, BERTO, EVA = "76561190000000001", "76561190000000002", "76561190000000003"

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
const { name, args } = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const out = vm.runInContext(`((args) => { const value = ${name}(...args); return JSON.stringify({ value, args }); })`, ctx)(args);
process.stdout.write(out);
"""


def call(tmp_path: Path, name: str, *args: Any) -> Any:
    node = shutil.which("node")
    if node is None:
        pytest.skip("hace falta node")
    probe = tmp_path / "probe.cjs"
    probe.write_text(PROBE, encoding="utf-8")
    done = subprocess.run(
        [node, str(probe), str(STATIC / "app.js")],
        input=json.dumps({"name": name, "args": args}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    body = json.loads(done.stdout)
    assert body["args"] == list(args), "la función ha cambiado lo que recibe"
    return body["value"]


def event(t: float, kind: str = "emote", *, role: str = "self", other: str = "", text: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {
        "t": t,
        "kind": kind,
        "category": "death" if kind == "killed" else "other",
        "role": role,
        "important": kind == "killed",
        "text": text or f"{kind} {role} {t}",
        "pos": [t, 1.0] if role == "self" else [t, 2.0],
    }
    if other:
        row["other"] = {"steam64": other, "name": "x"}
    return row


def merge(tmp_path: Path, a: list[dict[str, Any]], b: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return call(tmp_path, "mergeHistoryEvents", {"steam": ANA, "events": a}, {"steam": BERTO, "events": b})


def test_events_of_both_players_go_by_time(tmp_path: Path) -> None:
    rows = merge(tmp_path, [event(10), event(30, text="a1"), event(30, text="a2")], [event(5), event(30, text="b1"), event(40)])
    assert [(row["t"], row["who"]) for row in rows] == [
        (5, [BERTO]),
        (10, [ANA]),
        (30, [ANA]),
        (30, [ANA]),
        (30, [BERTO]),
        (40, [BERTO]),
    ]
    assert [row["text"] for row in rows[2:5]] == ["a1", "a2", "b1"]


@pytest.mark.parametrize("killer_first", [True, False])
def test_one_killing_the_other_is_a_single_event(tmp_path: Path, killer_first: bool) -> None:
    kill = event(20, "killed", role="killer")
    death = event(20, "killed")
    if killer_first:
        rows = merge(tmp_path, [kill | {"other": {"steam64": BERTO, "name": "Berto"}}], [death | {"other": {"steam64": ANA, "name": "Ana"}}])
        who = [BERTO, ANA]
    else:
        rows = merge(tmp_path, [death | {"other": {"steam64": BERTO, "name": "Berto"}}], [kill | {"other": {"steam64": ANA, "name": "Ana"}}])
        who = [ANA, BERTO]
    assert len(rows) == 1
    # Manda la víctima: su texto y el sitio donde cayó.
    assert rows[0]["who"] == who and rows[0]["pos"] == death["pos"] and rows[0]["text"] == death["text"]
    assert rows[0]["killerPos"] == kill["pos"]


def test_two_kills_between_them_stay_two(tmp_path: Path) -> None:
    """Ana mata a Berto dos veces y Berto a Ana una, todo casi seguido."""
    a = [event(20, "killed", role="killer", other=BERTO), event(21, "killed", other=BERTO), event(25, "killed", role="killer", other=BERTO)]
    b = [event(20, "killed", other=ANA), event(21, "killed", role="killer", other=ANA), event(25, "killed", other=ANA)]
    assert [(row["t"], row["who"]) for row in merge(tmp_path, a, b)] == [
        (20, [BERTO, ANA]),
        (21, [ANA, BERTO]),
        (25, [BERTO, ANA]),
    ]


def test_killing_each_other_in_the_same_second_is_two_events(tmp_path: Path) -> None:
    a = [event(20, "killed", role="killer", other=BERTO), event(20, "killed", other=BERTO)]
    b = [event(20, "killed", other=ANA), event(20, "killed", role="killer", other=ANA)]
    rows = merge(tmp_path, a, b)
    assert sorted(row["who"] for row in rows) == sorted([[BERTO, ANA], [ANA, BERTO]])


def test_deaths_with_someone_else_are_not_joined(tmp_path: Path) -> None:
    """A la misma hora, Ana mata a Eva y Eva mata a Berto: no tienen nada que ver."""
    rows = merge(tmp_path, [event(20, "killed", role="killer", other=EVA)], [event(20, "killed", other=EVA)])
    assert [row["who"] for row in rows] == [[ANA], [BERTO]]


def test_a_kill_missing_on_one_side_still_shows(tmp_path: Path) -> None:
    """La otra respuesta puede venir recortada."""
    rows = merge(tmp_path, [event(20, "killed", role="killer", other=BERTO)], [])
    assert [row["who"] for row in rows] == [[ANA]]


def span(start: float, end: float | None) -> dict[str, Any]:
    return {"start": start, "end": end, "start_known": True, "end_known": end is not None, "kills": 0, "deaths": 0}


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        # La última de Ana no coincide con ninguna de Berto; la anterior, sí.
        ([span(900, None), span(500, 700), span(100, 300)], [span(600, 800), span(150, 200)], (500, 700)),
        ([span(900, None), span(500, 700)], [span(950, None)], (900, None)),
        ([span(500, 700)], [span(400, None)], (500, 700)),
        # Tocarse en un extremo no es coincidir.
        ([span(700, 900), span(100, 300)], [span(600, 700), span(200, 250)], (100, 300)),
        ([span(900, 950), span(500, 700)], [span(10, 20)], (900, 950)),
        ([], [span(600, 800), span(150, 200)], (600, 800)),
        ([span(900, 950)], [], (900, 950)),
    ],
)
def test_the_first_window_is_where_they_were_both_in(
    tmp_path: Path, a: list[dict[str, Any]], b: list[dict[str, Any]], expected: tuple[float, float | None]
) -> None:
    found = call(tmp_path, "comparisonSession", a, b)
    assert (found["start"], found["end"]) == expected


def test_without_sessions_there_is_no_window(tmp_path: Path) -> None:
    assert call(tmp_path, "comparisonSession", [], []) is None


def test_the_page_has_the_pieces() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for element in ("compare-bar", "compare-cancel", "history-compare", "history-players", "history-cursor-b", "compare-status"):
        assert f'id="{element}"' in html, f"falta #{element} en index.html"
