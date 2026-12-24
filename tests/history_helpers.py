"""Utilidades de los tests de la historia de un jugador: líneas del registro, fotos y consultas."""

from __future__ import annotations

import datetime as dt
import itertools
from pathlib import Path
from typing import Any

import pytest

from sgpanel.identity import steam64_to_uid
from sgpanel.sources import serverlog

from .central_helpers import central_client, make_central_config, principal
from .chatty_helpers import Clock
from .groups_helpers import SnapshotBench, steam

ANA, BERTO, EVA = steam(1), steam(2), steam(3)
NAMES = {ANA: "Ana", BERTO: "Berto", EVA: "Eva"}
STEAM_BY_UID = {steam64_to_uid(item): item for item in NAMES}
_cursor = itertools.count(1)


# -- líneas del registro -----------------------------------------------------


def who(steam64: str, x: float = 4500.0, z: float = 8200.0, *, name: str = "", dead: bool = False) -> str:
    """`Player "Ana" (id=… pos=<x, z, altura>)`, como lo escribe el registro."""
    label = name or NAMES[steam64]
    mark = " (DEAD)" if dead else ""
    return f'Player "{label}"{mark} (id={steam64_to_uid(steam64)} pos=<{x}, {z}, 300.0>)'


def log(t: float, text: str, *, linked: bool = True, known: bool = True) -> dict[str, Any]:
    """Evento tal como lo publica el agente, a partir de una línea del registro.

    `linked=False`: jugador sin grupo, a quien el agente no le sabe la cuenta.
    `known=False`: línea que el agente no sabe clasificar.
    """
    event = serverlog.parse_line(dt.date(2026, 12, 3), "12:00:00 | " + text)
    assert event is not None and (event.kind != "other") is known, text
    item = dict(event.as_dict())
    item.update(t=t, cursor=f"boot:{next(_cursor)}")
    if linked and not item["steam64"]:
        item["steam64"] = STEAM_BY_UID.get(str(item["uid"]), "")
    return item


def connected(
    t: float, steam64: str = ANA, *, x: float = 4500.0, z: float = 8200.0, **kwargs: Any
) -> dict[str, Any]:
    return log(t, f"{who(steam64, x, z)} is connected", **kwargs)


def disconnected(
    t: float, steam64: str = ANA, *, x: float = 4500.0, z: float = 8200.0, **kwargs: Any
) -> dict[str, Any]:
    return log(t, f"{who(steam64, x, z)} has been disconnected", **kwargs)


def emote(t: float, steam64: str = ANA, **kwargs: Any) -> dict[str, Any]:
    return log(t, f"{who(steam64)} performed EmoteThroat", **kwargs)


def killed(
    t: float,
    victim: str,
    killer: str,
    *,
    at: tuple[float, float] = (5000.0, 6000.0),
    by: tuple[float, float] = (5040.0, 6020.0),
    **kwargs: Any,
) -> dict[str, Any]:
    return log(
        t,
        f"{who(victim, *at, dead=True)} killed by {who(killer, *by)} with AKM from 45.2 meters",
        **kwargs,
    )


def died(t: float, x: float, z: float, steam64: str = ANA) -> dict[str, Any]:
    return log(t, f"{who(steam64, x, z, dead=True)} died. Stats> Water: 900 Energy: 800 Bleed sources: 0")


def take(t: float, x: float, z: float, steam64: str = ANA, item: str = "Nails") -> dict[str, Any]:
    """Línea de objeto de StorageLogger, que escribe `<x, altura, z>`."""
    return log(
        t,
        f'[StorageLog] [TAKE] [{steam64}] "{NAMES[steam64]}" [<{x}, 300.0, {z}>] '
        f"{item} from Barrel_Green TO hands at a distance of [1.20] m.",
    )


def spawned(t: float, x: float, z: float, how: str = "respawn", steam64: str = ANA) -> dict[str, Any]:
    """StorageLogger la escribe solo al crear un personaje, nunca al reconectar con el de siempre."""
    return log(t, f'[StorageLog] [SPAWN] [{steam64}] "{NAMES[steam64]}" [<{x}, 300.0, {z}>] {how}')


def listed(t: float, x: float, z: float, steam64: str = ANA) -> dict[str, Any]:
    """La lista de jugadores que el registro vuelca cada 5 minutos: solo dice dónde está."""
    return log(t, who(steam64, x, z), known=False)


# -- fotos y consultas -------------------------------------------------------


def here(
    steam64: str, x: float, z: float, *, online: bool = True, last: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Fila de `state.players` con la posición del mod, `[x, altura, z]`."""
    return {
        "uid": steam64_to_uid(steam64),
        "steam64": steam64,
        "name": NAMES[steam64],
        "dayz_name": NAMES[steam64],
        "group_id": "",
        "group_name": "",
        "role": "",
        "join_uptime_ms": None,
        "alive": 1,
        "in_players_db": True,
        "online": online,
        "online_since": None,
        "position": [x, 300.0, z],
        "last_event": last,
        "dead": False,
    }


class Bench(SnapshotBench):
    def photo(self, *players: dict[str, Any], events=(), groups=(), **kwargs: Any) -> None:
        items = list(events)
        batch = {"after": None, "items": items, "cursor": items[-1]["cursor"] if items else None}
        self.snapshot(*groups, players=list(players), events=batch, **kwargs)

    def walk(self, minutes: float, *, step: float = 6.0, speed: float = 3.0, x: float = 1000.0) -> float:
        """Fotos cada `step` s con Ana andando a `speed` m/s. Devuelve la hora de la última."""
        elapsed = 0.0
        while True:
            self.photo(here(ANA, x + speed * elapsed, 2000.0))
            if elapsed >= minutes * 60:
                return self.clock()
            elapsed += step
            self.clock.advance(step)

    def get(self, steam64: str = ANA, *, server_id: str = "nexo-1", **params: Any):
        return self.client.get(
            f"/api/servers/{server_id}/players/{steam64}/history", params=params
        )

    def history(self, steam64: str = ANA, **params: Any) -> dict[str, Any]:
        response = self.get(steam64, **params)
        assert response.status_code == 200, response.text
        return response.json()


def kinds(body: dict[str, Any]) -> list[str]:
    return [event["kind"] for event in body["events"]]


@pytest.fixture
def bench(tmp_path: Path):
    clock = Clock()
    cfg = make_central_config(tmp_path)
    who_ = principal("players.view", "map.view", "incidents.view")
    with central_client(cfg, who_, clock=clock) as client:
        yield Bench(client, cfg, clock)
