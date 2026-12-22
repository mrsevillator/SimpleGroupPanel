"""La posición en vivo de los conectados llega al mapa y a la lista de jugadores.

El `map` de la foto solo trae la última posición que escribió el registro del
servidor (`.ADM`): para quien no genera eventos se renueva cada varios minutos.
La del mod (`players.json`, cada 10 s) ya viaja en `state.players[].position`.

Los ejes no coinciden: el mod escribe `[x, altura, z]` y el registro
`<x, z, altura>`. `position` igual a `last_event.position` es la del registro.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from .central_helpers import (
    OTHER,
    PLAYER,
    T0,
    bearer,
    central_client,
    make_central_config,
    monotonic_clock,
    online_player,
    principal,
    snapshot_payload,
)
from .conftest import STEAM64, FakeRconServer, logged_client, make_config
from .test_central_card import _declare_alt
from .test_state_sources import OTHER_STEAM64, _profile

SERVER = "nexo-1"
MAP = f"/api/servers/{SERVER}/map"
STATE = f"/api/servers/{SERVER}/state"

#: Posición del mod, `[x, altura, z]`, y la misma en el orden que usa el panel, `[x, z, altura]`.
LIVE = [1000.5, 250.0, 2000.5]
LIVE_XZ = [1000.5, 2000.5, 250.0]
#: Última línea del registro, `<x, z, altura>`.
LOG = [900.0, 1900.0, 240.0]


def player(
    steam64: str,
    *,
    name: str = "Dev",
    online: bool = True,
    live: Any = None,
    log: list[float] | None = None,
    group_id: str = "",
) -> dict[str, Any]:
    """Fila de `state.players` tal como la publica el agente."""
    row = online_player(steam64, name=name, position=log)
    if log is None:
        row["last_event"] = None
    row["online"] = online
    row["group_id"] = group_id
    row["group_name"] = "Nexo" if group_id else ""
    row["position"] = live if live is not None else log
    return row


def map_row(
    steam64: str,
    *,
    name: str = "Dev",
    age: float = 240.0,
    grouped: bool = False,
    online: bool | None = None,
) -> dict[str, Any]:
    """Fila de `map.players`: a quien no tiene grupo, el agente no le pone cuenta ni conexión."""
    return {
        "uid": "uid-" + steam64,
        "steam64": steam64 if grouped else None,
        "name": name,
        "x": LOG[0],
        "z": LOG[1],
        "event": "connected",
        "age_seconds": age,
        "online": online,
        "group_id": "grp-1" if grouped else None,
    }


class Bench:
    def __init__(self, client, clock: list[float]) -> None:
        self.client = client
        self.clock = clock

    def send(
        self,
        players: list[Any],
        rows: list[Any],
        *,
        source: str | None = "slplayers",
        rcon: bool = True,
    ) -> None:
        payload = snapshot_payload(SERVER, players=players)
        health = payload["state"]["health"]
        health["rcon"]["ok"] = rcon
        if source is not None:
            health["online_source"] = source
        payload["map"]["players"] = rows
        response = self.client.post(
            "/agent/v1/snapshot", json=payload, headers=bearer("tok-machine-a")
        )
        assert response.status_code == 200, response.text

    def rows(self) -> list[dict[str, Any]]:
        response = self.client.get(MAP)
        assert response.status_code == 200, response.text
        return response.json()["players"]

    def one(self) -> dict[str, Any]:
        rows = self.rows()
        assert len(rows) == 1, rows
        return rows[0]

    def state_player(self) -> dict[str, Any]:
        response = self.client.get(STATE)
        assert response.status_code == 200, response.text
        return response.json()["players"][0]


@pytest.fixture
def bench(tmp_path: Path):
    clock = [T0]
    cfg = make_central_config(tmp_path)
    who = principal("players.view", "map.view")
    with central_client(cfg, who, clock=monotonic_clock(clock)) as client:
        yield Bench(client, clock)


# -- mapa ------------------------------------------------------------------


def test_a_connected_player_is_drawn_where_the_mod_says(bench: Bench) -> None:
    bench.send([player(PLAYER, live=LIVE, log=LOG)], [map_row(PLAYER)])
    row = bench.one()
    assert (row["x"], row["z"]) == (1000.5, 2000.5)
    assert row["live"] is True and row["online"] is True
    assert row["age_seconds"] < 5
    assert row["uid"] == "uid-" + PLAYER and row["steam64"] == PLAYER


def test_a_connected_player_without_log_lines_is_on_the_map(bench: Bench) -> None:
    bench.send([player(PLAYER, name="Ana", live=LIVE, group_id="grp-1")], [])
    row = bench.one()
    assert row["age_seconds"] < 5
    del row["age_seconds"]
    assert row == {
        "uid": "uid-" + PLAYER,
        "steam64": PLAYER,
        "name": "Ana",
        "x": 1000.5,
        "z": 2000.5,
        "event": None,
        "online": True,
        "live": True,
        "group_id": "grp-1",
    }


def test_a_player_without_a_group_is_not_left_unconfirmed(bench: Bench) -> None:
    """El agente solo sabe quién está conectado entre los miembros de grupos."""
    bench.send(
        [player(PLAYER, online=False, log=LOG), player(OTHER, log=LOG)],
        [map_row(PLAYER), map_row(OTHER)],
    )
    rows = {row["uid"]: row for row in bench.rows()}
    gone, here = rows["uid-" + PLAYER], rows["uid-" + OTHER]
    assert gone["online"] is False and gone["steam64"] == PLAYER
    assert here["online"] is True and here["steam64"] == OTHER
    assert (gone["x"], gone["z"]) == (900.0, 1900.0)
    assert gone["live"] is False and here["live"] is False


def test_the_log_position_is_not_read_with_the_mod_axes(bench: Bench) -> None:
    """Conectado pero aún sin cuerpo: el agente repite la posición del registro."""
    bench.send([player(PLAYER, log=LOG)], [map_row(PLAYER)])
    row = bench.one()
    assert (row["x"], row["z"]) == (900.0, 1900.0)
    assert row["live"] is False and row["online"] is True
    assert row["age_seconds"] == pytest.approx(240, abs=2)


@pytest.mark.parametrize(
    "bad",
    [
        [20000.0, 5.0, 100.0],
        [100.0, 5.0, -3.0],
        [1.0, 2.0],
        ["a", 1.0, 2.0],
        [None, None, None],
        [True, 1.0, 2.0],
        "1,2,3",
        {"x": 1},
    ],
)
def test_an_impossible_mod_position_keeps_the_log_one(bench: Bench, bad: Any) -> None:
    bench.send([player(PLAYER, live=bad, log=LOG)], [map_row(PLAYER)])
    row = bench.one()
    assert (row["x"], row["z"]) == (900.0, 1900.0)
    assert row["live"] is False
    assert bench.state_player()["live_position"] is None


@pytest.mark.parametrize(
    ("source", "rcon", "expected"),
    [
        ("rcon", True, True),  # lista de RCon: conectado, pero sin posición en vivo
        (None, True, True),  # agente viejo, sin `online_source`
        (None, False, None),
        ("heartbeat", True, None),  # solo se sabe el total
        ("", False, None),
    ],
)
def test_without_the_mod_file_nothing_is_live(
    bench: Bench, source: str | None, rcon: bool, expected: bool | None
) -> None:
    bench.send(
        [player(PLAYER, log=LOG)], [map_row(PLAYER, grouped=True, online=True)], source=source, rcon=rcon
    )
    row = bench.one()
    assert row["live"] is False
    assert row["online"] is expected
    assert (row["x"], row["z"]) == (900.0, 1900.0)


def test_ages_keep_growing_between_photos(bench: Bench) -> None:
    bench.send(
        [player(PLAYER, online=False, log=LOG), player(OTHER, live=LIVE)], [map_row(PLAYER)]
    )
    bench.clock[0] += 12
    rows = {row["steam64"]: row for row in bench.rows()}
    assert rows[PLAYER]["age_seconds"] == pytest.approx(252, abs=2)
    assert rows[OTHER]["live"] is True
    assert rows[OTHER]["age_seconds"] == pytest.approx(12, abs=2)


def test_an_old_photo_is_not_live(bench: Bench) -> None:
    bench.send([player(PLAYER, live=LIVE, log=LOG)], [map_row(PLAYER)])
    bench.clock[0] += 31  # `agent_stale_seconds` = 30
    row = bench.one()
    assert row["live"] is False and row["online"] is None
    # Sigue siendo la última posición conocida.
    assert (row["x"], row["z"]) == (1000.5, 2000.5)
    assert row["age_seconds"] == pytest.approx(31, abs=2)
    assert bench.state_player()["live_position"] is None


def test_the_same_player_is_drawn_once(bench: Bench) -> None:
    """Un conectado puede llegar solo con UID, solo con cuenta, o con los dos."""
    only_uid = player(PLAYER, live=LIVE)
    only_uid["steam64"] = ""
    only_steam = player(OTHER, live=[1.0, 2.0, 3.0])
    only_steam["uid"] = ""
    bench.send([only_uid, only_steam], [map_row(PLAYER), map_row(OTHER, grouped=True)])
    rows = bench.rows()
    assert len(rows) == 2
    assert {(row["x"], row["z"]) for row in rows} == {(1000.5, 2000.5), (1.0, 3.0)}
    assert all(row["live"] is True and row["uid"] for row in rows)


def test_broken_rows_do_not_break_the_map(bench: Bench) -> None:
    bench.send(
        [None, 5, {"online": True}, {"online": True, "position": LIVE}, player(PLAYER, live=LIVE)],
        [None, "x", {"uid": 3}, map_row(PLAYER)],
    )
    rows = [row for row in bench.rows() if row.get("steam64") == PLAYER]
    assert len(rows) == 1 and rows[0]["live"] is True


# -- lista de jugadores ----------------------------------------------------


def test_the_state_says_which_position_is_live(bench: Bench) -> None:
    """`live_position` va en el orden del panel, `[x, z, altura]`."""
    bench.send([player(PLAYER, live=LIVE, log=LOG)], [])
    assert bench.state_player()["live_position"] == LIVE_XZ

    bench.send([player(PLAYER, log=LOG)], [])
    assert bench.state_player()["live_position"] is None

    bench.send([player(PLAYER, online=False, log=LOG)], [])
    assert bench.state_player()["live_position"] is None


# -- permisos --------------------------------------------------------------


def test_without_map_view_no_live_position_leaves_the_central(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        Bench(client, [T0]).send([player(PLAYER, live=LIVE, log=LOG)], [map_row(PLAYER)])
        response = client.get(STATE)
        assert response.status_code == 200
        row = response.json()["players"][0]
        assert "position" not in row and "live_position" not in row
        assert "position" not in row["last_event"]
        assert "2000.5" not in response.text and "1900.0" not in response.text
        assert client.get(MAP).status_code == 403


def test_the_alt_live_position_needs_map_view(tmp_path: Path) -> None:
    """La posición propia no pide `map.view`; la de una cuenta alternativa, sí."""
    cfg = make_central_config(tmp_path)
    _declare_alt(cfg, PLAYER, OTHER)
    card = f"/api/servers/{SERVER}/me/card"
    players = [
        player(PLAYER, name="Dev", live=[1.0, 2.0, 3.0]),
        player(OTHER, name="Alt", live=LIVE),
    ]
    with central_client(cfg, principal("players.view", steam64=PLAYER)) as client:
        Bench(client, [T0]).send(players, [])
        response = client.get(card)
        own, alt = (item["player"] for item in response.json()["accounts"])
        assert own["live_position"] == [1.0, 3.0, 2.0]
        assert "position" not in alt and "live_position" not in alt
        assert "2000.5" not in response.text

    with central_client(cfg, principal("players.view", "map.view", steam64=PLAYER)) as client:
        Bench(client, [T0]).send(players, [])
        alt = client.get(card).json()["accounts"][1]["player"]
        assert alt["live_position"] == LIVE_XZ


def test_the_local_panel_hides_live_positions_without_map_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_matrix import _state

    profile = _profile(tmp_path, players_online=[STEAM64, OTHER_STEAM64])
    cfg = make_config(tmp_path, rcon_port=1, profile_dir=profile)
    hidden = _state(cfg, principal("players.view"))
    assert hidden["players"]
    assert all("position" not in row and "live_position" not in row for row in hidden["players"])

    shown = _state(cfg, principal("players.view", "map.view"))
    dev = next(row for row in shown["players"] if row["steam64"] == STEAM64)
    assert dev["live_position"] == [7500.1, 8100.3, 250.2]


def test_the_local_panel_map_uses_the_mod_position(tmp_path: Path) -> None:
    profile = _profile(tmp_path, players_online=[STEAM64, OTHER_STEAM64])
    with FakeRconServer(players_text="") as server:
        cfg = make_config(tmp_path, rcon_port=server.port, profile_dir=profile)
        with logged_client(cfg) as client:
            body = client.get("/api/map").json()
    dev = next(row for row in body["players"] if row["steam64"] == STEAM64)
    assert (dev["x"], dev["z"]) == (7500.1, 8100.3)
    assert dev["live"] is True and dev["online"] is True
