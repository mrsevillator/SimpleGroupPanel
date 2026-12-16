"""Tablero de tareas «Panel» (`PANEL_BOARD_ID`): tareas que no son de ningún servidor.

- crear, listar, mover y borrar en `/api/servers/_panel/tasks`, con los mismos
  permisos que el tablero de un servidor;
- sus tareas no se ven desde un servidor ni al revés;
- la config del central rechaza un servidor real con el id reservado, así que
  ninguno puede pisar el tablero.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sgpanel import audit
from sgpanel.central import config as central_config
from sgpanel.central import tasks as tasks_mod
from sgpanel.config import ConfigError

from .central_helpers import PLAYER, central_client, make_central_config, post, principal

PANEL = tasks_mod.PANEL_BOARD_ID
BASE = f"/api/servers/{PANEL}/tasks"


def _titles(client, board: str, column: str | None = None) -> list[str]:
    response = client.get(f"/api/servers/{board}/tasks")
    assert response.status_code == 200, response.text
    items = response.json()["tasks"]
    if column is not None:
        items = [item for item in items if item["column"] == column]
    return [item["title"] for item in items]


def test_reserved_id_is_the_same_in_tasks_and_config() -> None:
    assert PANEL == "_panel"
    assert central_config.RESERVED_SERVER_ID == PANEL


def test_panel_board_create_list_move_delete(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        payload = client.get(BASE).json()
        assert [column["id"] for column in payload["columns"]] == [
            "pendiente",
            "en_curso",
            "en_pruebas",
            "hecho",
        ]
        assert payload["tasks"] == []

        first = post(client, BASE, {"title": "Renovar dominio"})
        assert first.status_code == 201, first.text
        second = post(client, BASE, {"title": "Pagar host", "label": "otro"})
        assert second.status_code == 201, second.text
        first_id, second_id = first.json()["id"], second.json()["id"]
        assert _titles(client, PANEL) == ["Renovar dominio", "Pagar host"]

        detail = client.get(f"{BASE}/{first_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["task"]["title"] == "Renovar dominio"

        moved = post(client, f"{BASE}/{second_id}/move", {"column": "en_pruebas"})
        assert moved.status_code == 200, moved.text
        assert moved.json()["column"] == "en_pruebas"
        assert _titles(client, PANEL, "en_pruebas") == ["Pagar host"]
        assert _titles(client, PANEL, "pendiente") == ["Renovar dominio"]

        comment = post(client, f"{BASE}/{first_id}/comments", {"text": "hecho el lunes"})
        assert comment.status_code == 201, comment.text

        deleted = post(client, f"{BASE}/{first_id}/delete", {})
        assert deleted.status_code == 200, deleted.text
        assert _titles(client, PANEL) == ["Pagar host"]
        assert client.get(f"{BASE}/{first_id}").status_code == 404


def test_panel_and_server_boards_are_separate(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        general = post(client, BASE, {"title": "General"}).json()
        server = post(client, "/api/servers/nexo-1/tasks", {"title": "Del servidor"}).json()

        assert _titles(client, PANEL) == ["General"]
        assert _titles(client, "nexo-1") == ["Del servidor"]

        # Una tarea del Panel no se alcanza por un servidor ni al revés.
        assert client.get(f"/api/servers/nexo-1/tasks/{general['id']}").status_code == 404
        assert post(client, f"/api/servers/nexo-1/tasks/{general['id']}/delete", {}).status_code == 404
        assert client.get(f"{BASE}/{server['id']}").status_code == 404
        assert post(client, f"{BASE}/{server['id']}/move", {"column": "hecho"}).status_code == 404
        assert post(client, f"{BASE}/{server['id']}/delete", {}).status_code == 404
        assert _titles(client, "nexo-1") == ["Del servidor"]


def test_panel_board_uses_the_same_permissions(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as owner_client:
        task_id = post(owner_client, BASE, {"title": "General"}).json()["id"]

    with central_client(cfg, principal("players.view")) as client:
        assert client.get(BASE).status_code == 403
        assert post(client, BASE, {"title": "x"}).status_code == 403

    with central_client(cfg, principal("tasks.view")) as client:
        assert _titles(client, PANEL) == ["General"]
        assert post(client, BASE, {"title": "x"}).status_code == 403
        assert post(client, f"{BASE}/{task_id}/move", {"column": "hecho"}).status_code == 403
        assert post(client, f"{BASE}/{task_id}/delete", {}).status_code == 403

    # Con `tasks.edit`, sin ser autor ni dueño, también se borra (regla del dueño).
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        listed = client.get(BASE).json()["tasks"]
        assert [item["can_delete"] for item in listed] == [True]
        assert post(client, f"{BASE}/{task_id}/delete", {}).status_code == 200
        assert _titles(client, PANEL) == []


def test_panel_writes_are_audited_with_the_board_id(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task_id = post(client, BASE, {"title": "General"}).json()["id"]
        assert post(client, f"{BASE}/{task_id}/delete", {}).status_code == 200

    rows = [row for row in audit.query(cfg.db_path, limit=100) if row["action"].startswith("task_")]
    assert sorted((row["action"], row["server_id"]) for row in rows) == [
        ("task_create", PANEL),
        ("task_delete", PANEL),
    ]


def test_real_server_cannot_take_the_reserved_id(tmp_path: Path) -> None:
    cfg = make_central_config(
        tmp_path,
        servers=[
            {"id": "nexo-1", "name": "Nexo Chernarus", "map": "chernarusplus"},
            {"id": PANEL, "name": "Impostor", "map": "livonia"},
        ],
        agents=[
            {"id": "machine-a", "token_sha256": "a" * 64, "servers": ["nexo-1", PANEL]},
        ],
    )
    with pytest.raises(ConfigError) as exc:
        central_config.load(cfg)
    assert "reservado" in str(exc.value)


@pytest.mark.parametrize("near", ["_Panel", "panel", "Panel", "_panel_2"])
def test_similar_ids_are_still_valid_servers(tmp_path: Path, near: str) -> None:
    """Solo el id exacto está reservado: no se rompe una config existente."""
    cfg = make_central_config(
        tmp_path,
        servers=[{"id": near, "name": "Servidor", "map": "chernarusplus"}],
        agents=[{"id": "machine-a", "token_sha256": "a" * 64, "servers": [near]}],
    )
    spec = central_config.load(cfg)
    assert [item.id for item in spec.servers] == [near]
