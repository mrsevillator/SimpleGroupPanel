"""B3: el central sirve un documento de esquema 2 sin tocar el envoltorio.

El GET `/api/servers/{id}/players/{steam64}/inventory` no cambia (PLAN §1): el
envoltorio sigue siendo `steam64`, `photo`, `source_mod`, `taken_at`,
`can_refresh` y `pending`, y el documento viaja entero. Lo que sí se comprueba
es que el documento de `players.db` no se poda ni se reescribe por el camino
(no lleva posiciones que quitar) y que sigue exigiendo `inventory.view` para un
tercero.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from sgpanel import inventory_db as inv

from .central_helpers import (
    OTHER,
    PLAYER,
    bearer,
    central_client,
    make_central_config,
    principal,
)
from .test_invdb_wiring import db_document

INVENTORY = "/api/servers/nexo-1/players/{steam64}/inventory"
DOC = db_document(PLAYER)


def _agent(ui: TestClient, *, server_id: str = "nexo-1", token: str = "tok-machine-a") -> threading.Thread:
    """Hilo que hace de agente y contesta `inventory_photo` con el documento §3."""
    app = ui.app
    photo = json.loads(json.dumps(DOC))

    def loop() -> None:
        with TestClient(app, base_url="https://testserver") as agent:
            received = agent.get(
                "/agent/v1/commands",
                params={"server_id": server_id, "wait": 5},
                headers=bearer(token),
            )
            commands = received.json().get("commands") or []
            results = [
                {
                    "id": command["id"],
                    "ok": True,
                    "detail": "",
                    "data": {
                        "photo": photo,
                        "source_mod": "players.db",
                        "taken_at": photo["saved"]["saved_at"],
                        "can_refresh": False,
                    },
                }
                for command in commands
                if command.get("kind") == "inventory_photo"
            ]
            if results:
                agent.post(
                    "/agent/v1/results",
                    json={"server_id": server_id, "results": results},
                    headers=bearer(token),
                )

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return thread


def test_a_schema_2_document_passes_whole(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path, central={"command_wait_seconds": 5})
    with central_client(cfg, principal(steam64=PLAYER)) as ui:
        thread = _agent(ui)
        response = ui.get(INVENTORY.format(steam64=PLAYER))
        thread.join(10)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"steam64", "photo", "source_mod", "taken_at", "can_refresh", "pending"}
    assert body["source_mod"] == "players.db"
    assert body["can_refresh"] is False
    assert body["taken_at"] == DOC["saved"]["saved_at"]
    # El documento viaja entero y sin cambios: mismos nodos, mismos índices.
    photo = body["photo"]
    assert photo == DOC
    assert json.dumps(photo, sort_keys=True) == json.dumps(DOC, sort_keys=True)
    assert inv.validate_doc(photo) == 4
    assert photo["catalog"]["state"] == "ready"
    assert [node["class"] for node in photo["nodes"]] == [
        node["class"] for node in DOC["nodes"]
    ]


def test_the_central_does_not_add_position_keys(tmp_path: Path) -> None:
    """La proyección de la ficha no inventa ni poda nada en un documento §3."""
    cfg = make_central_config(tmp_path, central={"command_wait_seconds": 5})
    with central_client(cfg, principal("inventory.view", steam64=PLAYER)) as ui:
        thread = _agent(ui)
        response = ui.get(INVENTORY.format(steam64=OTHER))
        thread.join(10)

    assert response.status_code == 200, response.text
    # Un tercero sin `map.view` pasa por `scrub_positions`: el documento §3 no
    # lleva posiciones, así que sale idéntico.
    assert response.json()["photo"] == DOC
    assert "pos" not in json.dumps(response.json()["photo"])


def test_without_inventory_view_a_third_party_document_is_403(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path, central={"command_wait_seconds": 0.05})
    with central_client(cfg, principal(steam64=PLAYER)) as client:
        response = client.get(INVENTORY.format(steam64=OTHER))

    assert response.status_code == 403
    assert response.json() == {"detail": "permiso requerido: inventory.view"}


def test_a_schema_2_document_with_a_bad_steam64_is_400(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path, central={"command_wait_seconds": 0.05})
    with central_client(cfg, principal(steam64=PLAYER)) as client:
        response = client.get(INVENTORY.format(steam64="76561190000000"))

    assert response.status_code == 400
