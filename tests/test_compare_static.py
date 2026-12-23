"""Comparar dos jugadores en el mapa: se ejecutan las funciones reales de `app.js`.

La muerte de uno a manos del otro llega en las dos historias y tiene que salir una sola vez.
"""

from __future__ import annotations

import json
import math
import random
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


Track = list[list[float]]


def near(tmp_path: Path, a: Track, b: Track, cuts_a: tuple[int, ...] = (), cuts_b: tuple[int, ...] = (), radius: float = 100) -> Any:
    """Las cuentas de los ratos cerca; `cuts` son los puntos donde se corta el recorrido (el primero, siempre)."""
    sides = [{"track": track, "breaks": [int(i == 0 or i in cuts) for i in range(len(track))]} for track, cuts in ((a, cuts_a), (b, cuts_b))]
    return call(tmp_path, "closeEncounters", *sides, radius)


def rounded(found: Any) -> list[tuple[float, ...]]:
    return [tuple(round(row[key], 3) for key in ("start", "end", "at", "distance")) for row in found["encounters"]]


STILL: Track = [[0, 0, 0], [600, 0, 0]]


def test_passing_by_between_two_samples_counts(tmp_path: Path) -> None:
    # Pasa a 60 m a mitad de camino; en los dos puntos guardados está lejísimos.
    found = near(tmp_path, STILL, [[0, -300, 60], [60, 300, 60]])
    assert found["seconds"] == pytest.approx(60)
    assert rounded(found) == [(22, 38, 30, 60)]


def test_samples_at_different_times(tmp_path: Path) -> None:
    # Los dos van a la par, a 50 m, y ningún punto cae a la misma hora.
    a = [[t, t * 2, 0] for t in range(0, 301, 30)]
    b = [[t, t * 2, 50] for t in range(17, 330, 30)]
    found = near(tmp_path, a, b)
    assert found["seconds"] == pytest.approx(283)
    assert [row[:2] + row[3:] for row in rounded(found)] == [(17, 300, 50)]


def test_a_cut_is_not_crossed(tmp_path: Path) -> None:
    b = [[0, 50, 0], [30, 50, 0], [60, 50, 0], [90, 50, 0]]
    assert [row[:2] for row in rounded(near(tmp_path, STILL, b, cuts_b=(2,)))] == [(0, 30), (60, 90)]
    # Una posición suelta entre dos cortes no dice cuánto rato estuvo ahí.
    alone = near(tmp_path, STILL, b[:1])
    assert alone == {"seconds": 0, "encounters": []}


def test_a_short_step_away_does_not_split(tmp_path: Path) -> None:
    def away(seconds: float) -> Track:
        return [[0, 100, 0], [100, 100, 0], [100 + seconds / 2, 150, 0], [100 + seconds, 100, 0], [300, 90, 0]]

    assert [row[:2] for row in rounded(near(tmp_path, STILL, away(60)))] == [(0, 300)]
    assert [row[:2] for row in rounded(near(tmp_path, STILL, away(62)))] == [(0, 100), (162, 300)]


def test_never_near_is_not_the_same_as_not_knowing(tmp_path: Path) -> None:
    assert near(tmp_path, STILL, [[100, 5000, 0], [160, 5000, 0]]) == {"seconds": 60, "encounters": []}
    assert near(tmp_path, STILL, [[700, 0, 0], [760, 0, 0]]) == {"seconds": 0, "encounters": []}
    assert near(tmp_path, STILL, []) == {"seconds": 0, "encounters": []}


@pytest.mark.parametrize("seed", range(6))
def test_against_looking_second_by_second(tmp_path: Path, seed: int) -> None:
    """Dos paseos al azar con cortes: lo mismo que mirando cada décima de segundo."""
    rng = random.Random(seed)

    def walk() -> tuple[Track, tuple[int, ...]]:
        t, x, z, track = float(rng.randint(0, 40)), 0.0, 0.0, []
        for _ in range(60):
            track.append([t, x, z])
            t, x, z = t + rng.choice([20, 30, 30, 37]), x + rng.uniform(-90, 90), z + rng.uniform(-90, 90)
        return track, tuple(rng.sample(range(1, 60), 5))

    def where(track: Track, cuts: tuple[int, ...], t: float) -> tuple[float, float] | None:
        for i in range(1, len(track)):
            (t0, x0, z0), (t1, x1, z1) = track[i - 1], track[i]
            if i not in cuts and t0 <= t <= t1:
                f = (t - t0) / (t1 - t0)
                return x0 + f * (x1 - x0), z0 + f * (z1 - z0)
        return None

    (a, cuts_a), (b, cuts_b) = walk(), walk()
    step, known, rows, blind = 0.1, 0, [], True
    for k in range(int(max(a[-1][0], b[-1][0]) / step) + 1):
        t = k * step
        pa, pb = where(a, cuts_a, t), where(b, cuts_b, t)
        if pa is None or pb is None:
            blind = True
            continue
        known += 1
        d = math.dist(pa, pb)
        if d <= 100:
            if rows and not blind and t - rows[-1][1] <= 60:
                rows[-1][1] = t
                rows[-1][2] = min(rows[-1][2], d)
            else:
                rows.append([t, t, d])
            blind = False
    found = near(tmp_path, a, b, cuts_a, cuts_b)
    assert found["seconds"] == pytest.approx(known * step, abs=3)
    # Un roce de menos de medio segundo se le puede escapar a cualquiera de los dos.
    got = [(row["start"], row["end"], row["distance"]) for row in found["encounters"] if row["end"] - row["start"] > 0.5]
    want = [tuple(row) for row in rows if row[1] - row[0] > 0.5]
    assert len(got) == len(want) > 0
    for one, other in zip(got, want, strict=True):
        assert one == pytest.approx(other, abs=0.8)


def test_the_page_has_the_pieces() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for element in ("compare-bar", "compare-cancel", "history-compare", "history-players", "history-cursor-b", "compare-status", "history-distance", "history-near"):
        assert f'id="{element}"' in html, f"falta #{element} en index.html"
