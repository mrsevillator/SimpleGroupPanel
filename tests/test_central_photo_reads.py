"""Las peticiones del panel leen la última foto del servidor sin copiarla entera ni cambiarla.

Cada pestaña abierta pregunta cada pocos segundos: copiar la foto de todos los servidores en cada petición
deja al central sin tiempo para contestar cuando hay cientos de jugadores conocidos.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from .central_helpers import (
    TOKEN_A,
    TOKEN_B,
    bearer,
    central_client,
    make_central_config,
    principal,
    snapshot_payload,
)
from .groups_helpers import GROUP, group_row, member, steam

ANA, BETO = steam(1), steam(2)
READS = (
    "/api/me",
    "/api/servers",
    "/api/servers/nexo-1/state",
    "/api/servers/nexo-1/map",
    "/api/servers/nexo-1/me/card",
    "/api/servers/nexo-1/incidents",
)


def player(number: int) -> dict:
    return {
        "uid": f"uid-{number}",
        "steam64": steam(number),
        "name": f"Jugador {number}",
        "dayz_name": f"Jugador {number}",
        "online": True,
        "group_id": GROUP,
        "group_name": "Los Lobos",
        "position": [4500.0, 300.0, 8200.0],
        "last_event": {"kind": "connected", "at": "2026-12-20T10:00:00Z", "position": [4500.0, 8200.0, 300.0]},
    }


@pytest.fixture(params=["todo", "sin mapa"])
def client(request, tmp_path: Path):
    perms = ["players.view", "incidents.view"] + (["map.view"] if request.param == "todo" else [])
    with central_client(make_central_config(tmp_path), principal(*perms, steam64=ANA)) as opened:
        for server_id, token in (("nexo-1", TOKEN_A), ("nexo-2", TOKEN_B)):
            body = snapshot_payload(
                server_id, players=[player(1), player(2)], groups=[group_row([member(1), member(2)])]
            )
            answer = opened.post("/agent/v1/snapshot", json=body, headers=bearer(token))
            assert answer.status_code == 200, answer.text
        yield opened


def test_reading_does_not_copy_the_whole_photo(client, monkeypatch: pytest.MonkeyPatch) -> None:
    copied: list[str] = []
    real = copy.deepcopy

    def spy(value, *args, **kwargs):
        if isinstance(value, dict) and "received_at" in value and "state" in value:
            copied.append(str(value.get("server_id")))
        return real(value, *args, **kwargs)

    monkeypatch.setattr(copy, "deepcopy", spy)
    counts = {}
    for path in READS:
        copied.clear()
        client.get(path)
        counts[path] = len(copied)
    assert counts == {path: 0 for path in READS}
    # Quien vigila cada pocos segundos tampoco: conectados y fotos frescas.
    copied.clear()
    store = client.app.state.central.store
    moment = client.app.state.central.clock()
    store.online_players(moment)
    store.any_fresh(moment)
    assert copied == []


def test_reading_never_changes_the_stored_photo(client) -> None:
    store = client.app.state.central.store
    before = {name: json.dumps(store.latest(name), sort_keys=True) for name in ("nexo-1", "nexo-2")}
    for _ in range(2):
        for path in READS:
            client.get(path)
    assert {name: json.dumps(store.latest(name), sort_keys=True) for name in before} == before


def test_latest_is_still_a_copy(client) -> None:
    store = client.app.state.central.store
    store.latest("nexo-1")["state"]["players"].clear()
    assert len(store.latest("nexo-1")["state"]["players"]) == 2
