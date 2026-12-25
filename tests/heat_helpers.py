"""Utilidades de los tests del mapa de calor: un central quieto al que se le dan líneas del registro y se le pide que cuente."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from sgpanel import audit
from sgpanel.app import create_app
from sgpanel.central import heat
from sgpanel.central.heat_tracks import Mark, Track
from sgpanel.central.heat_view import Ask
from sgpanel.central.player_route import zone_of
from sgpanel.identity import steam64_to_uid

from .central_helpers import make_central_config
from .history_helpers import ANA, BERTO, NAMES, connected, disconnected, listed, log, who

NOW = 1_766_397_600.0  # 22-12-2025, 10:00 UTC
HOUR = 3600
WORLD = 15360.0
SERVER = "nexo-1"
#: Una línea como la manda el agente o, para las que nunca mandaría, su hora y lo que haya en `payload`.
Line = dict[str, Any] | tuple[float, str]


@pytest.fixture
def maps(tmp_path: Path) -> heat.HeatMaps:
    """El de un central sin arrancar: su hilo no corre y el reloj está quieto."""
    out = create_app(make_central_config(tmp_path)).state.central.heat
    out._clock = lambda: NOW
    out.world_size = lambda _server: WORLD
    return out


def store(maps: heat.HeatMaps, *lines: Line, server: str = SERVER) -> None:
    rows = [(line["t"], line["category"], json.dumps(line)) if isinstance(line, dict) else (line[0], "other", line[1]) for line in lines]
    conn = audit.connect(maps.db_path)
    conn.executemany(
        "INSERT INTO server_events (server_id, cursor, at, category, payload, received_at) VALUES (?, ?, ?, ?, ?, ?)",
        [(server, uuid4().hex, at, category, payload, NOW) for at, category, payload in rows],
    )
    conn.commit()
    conn.close()


def store_live(maps: heat.HeatMaps, *spots: tuple[int, float, float], steam64: str = ANA, server: str = SERVER) -> None:
    conn = audit.connect(maps.db_path)
    conn.executemany(
        "INSERT INTO player_positions (server_id, steam64, at, x, z) VALUES (?, ?, ?, ?, ?)",
        [(server, int(steam64), int(t), round(x), round(z)) for t, x, z in spots],
    )
    conn.commit()
    conn.close()


def count(maps: heat.HeatMaps) -> None:
    while maps.step():
        pass


def told(maps: heat.HeatMaps, view: str = "zones", days: int = 1, *, server: str = SERVER, **ask: Any) -> dict[str, Any]:
    return json.loads(maps.answer(server, Ask(view, days, zone_of("UTC")[1], **ask)))


def rows(maps: heat.HeatMaps, sql: str) -> list[tuple[Any, ...]]:
    conn = audit.connect(maps.db_path)
    try:
        return [tuple(row) for row in conn.execute(sql)]
    finally:
        conn.close()


# -- líneas ---------------------------------------------------------------------


def still(start: float, seconds: float, x: float, z: float, steam64: str = ANA) -> list[dict[str, Any]]:
    """Quieto en un sitio, con una línea por minuto."""
    return [listed(start + t, x, z, steam64) for t in range(0, int(seconds) + 1, 60)]


def stint(start: float, seconds: float, x: float, z: float, steam64: str = ANA) -> list[dict[str, Any]]:
    """Entra, se queda quieto y sale: justo `seconds` jugados."""
    return [connected(start, steam64, x=x, z=z), *still(start, seconds, x, z, steam64), disconnected(start + seconds, steam64, x=x, z=z)]


def pickup(t: float, x: float, z: float, steam64: str = ANA, item: str = "Nails") -> dict[str, Any]:
    where = f'[StorageLog] [PICKUP] [{steam64}] "{NAMES[steam64]}" [<{x}, 300.0, {z}>]'
    return log(t, f"{where} {item} from Ground TO hands at a distance of [{t % 997:.2f}] m.")


def hit(t: float, x: float, z: float, by: str | None = ANA, steam64: str = BERTO) -> dict[str, Any]:
    whom = who(by, x + 9, z) if by else "Infected"
    blow = f"hit by {whom} into Torso(1) for 9 damage (Bullet_762x39) with AKM from 9.5 meters"
    return log(t, f"{who(steam64, x, z)}[HP: {t % 97:.1f}] {blow}")


def lived(*lines: dict[str, Any], live: tuple[tuple[float, float, float], ...] = (), first: int = 0, last: int = 1) -> dict[int, Mark]:
    """Lo que deja un jugador, con las horas contadas desde la medianoche de 1970."""
    return track(*lines, live=live, now=last * HOUR).marks(first, last)


def track(*lines: dict[str, Any], live: tuple[tuple[float, float, float], ...] = (), now: float = 10**9) -> Track:
    seen: set[tuple[float, str]] = set()
    raw = [{"id": n, "at": line["t"], "category": line["category"], "payload": json.dumps(line)} for n, line in enumerate(lines)]
    return Track([heat.HeatMaps._line(row, seen)[1] for row in raw], list(live), WORLD, now)


def seconds(marks: dict[int, Mark], layer: str = "time") -> int:
    return 30 * sum(sum(getattr(mark, layer).values()) for mark in marks.values())


# -- partidas al azar --------------------------------------------------------------


Lives = tuple[list[dict[str, Any]], dict[str, list[tuple[int, float, float]]]]


def odd_game(seed: int, since: float, until: float, players: int = 4) -> Lives:
    """Las líneas y las posiciones en vivo de unos cuantos que entran, salen, nacen y mueren sin que conste siempre, con huecos de horas."""
    r = random.Random(seed)
    lines: list[dict[str, Any]] = []
    live: dict[str, list[tuple[int, float, float]]] = {}
    for n in range(players):
        steam = str(76561190000000001 + n)
        uid = steam64_to_uid(steam)
        t, x, z = since + r.randrange(40000), r.uniform(2000, 13000), r.uniform(2000, 13000)

        def say(kind: str, category: str, text: str = "sin texto") -> None:
            line = {"uid": uid, "steam64": steam, "kind": kind, "category": category, "text": text}
            lines.append({**line, "t": t, "pos": [round(x, 1), round(z, 1)], "raw": f"{kind} {uid} {t}"})

        while t < until - 60:
            if r.random() < 0.7:
                say("connected", "session")
            if r.random() < 0.5:
                x, z, t = r.uniform(2000, 13000), r.uniform(2000, 13000), t + r.choice([1, 5, 40])
                say("spawn", "session")
            for _ in range(r.choice([1, 2, 5, 12, 40])):
                gap, step = r.choice([30, 60, 300, 300, 300, 330, 900, 2000]), r.choice([0, 0, 0, 20, 300, 900])
                dx, dz = r.uniform(-step, step), r.uniform(-step, step)
                if n % 2 and r.random() < 0.9:
                    spots = [(t + k, x + dx * k / gap, z + dz * k / gap) for k in range(r.randrange(1, 30), gap, 30)]
                    live.setdefault(steam, []).extend(spots)
                t, x, z = t + gap, x + dx, z + dz
                say(*r.choice([("other", "other"), ("other", "other"), ("other", "other"), ("pickup", "item"), ("hit", "hit")]))
            if r.random() < 0.35:
                t += 5
                say("died", "death", r.choice(["murió", 'murió por el jugador "B" con AKM a 40 m']))
                for _ in range(r.choice([0, 0, 3, 8])):
                    t += 300
                    say("other", "other")
            if r.random() < 0.6:
                t += r.choice([1, 60, 1200])
                say("disconnected", "session")
            t += r.choice([3, 20, 400, 1500, 4000, 9000, 20000, 50000])
    seen = {steam: [spot for spot in spots if spot[0] < until] for steam, spots in live.items()}
    return [line for line in lines if line["t"] < until], seen
