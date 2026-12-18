"""Tareas por servidor (kanban) del central: rutas, permisos, límites y cascada.

Todo se prueba por HTTP contra la app real con el `Principal` de test de
`tests/central_helpers.py`:

- cada ruta feliz; 403 sin permiso y al borrar algo ajeno; CSRF ausente;
- 404 de tarea o adjunto de otro servidor;
- validaciones 422 del contrato (título, etiqueta, columna, `before_id`,
  adjuntos por bytes mágicos, tamaño, número y comentario vacío);
- orden tras varios `move`, límite de 20 escrituras/minuto, cabeceras del
  adjunto, borrado en cascada e `init_db` idempotente.
"""

from __future__ import annotations

import base64
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from sgpanel import audit, users
from sgpanel.auditmodel import Actor, null_writer
from sgpanel.central import tasks as tasks_mod

from .central_helpers import (
    OTHER,
    OWNER,
    PLAYER,
    T0,
    central_client,
    make_central_config,
    post,
    principal,
)

# Bytes mínimos con la firma de cada formato: basta para la detección por
# bytes mágicos (no se decodifica la imagen).
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"png-data"
JPEG = b"\xff\xd8\xff\xe0" + b"jpeg-data"
WEBP = b"RIFF" + (10).to_bytes(4, "little") + b"WEBP" + b"webp-data"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _att(data: bytes, mime: str | None = None) -> dict[str, str]:
    item = {"data": _b64(data)}
    if mime is not None:
        item["mime"] = mime
    return item


def _create(client, *, server: str = "nexo-1", title: str = "Tarea", **extra):
    return post(client, f"/api/servers/{server}/tasks", {"title": title, **extra})


def _tasks(client, *, server: str = "nexo-1") -> dict:
    response = client.get(f"/api/servers/{server}/tasks")
    assert response.status_code == 200, response.text
    return response.json()


def _titles(client, *, server: str = "nexo-1", column: str | None = None) -> list[str]:
    items = _tasks(client, server=server)["tasks"]
    if column is not None:
        items = [item for item in items if item["column"] == column]
    return [item["title"] for item in items]


AVATAR = "https://avatars.akamai.steamstatic.com/abc.jpg"
AVATAR_2 = "https://avatars.fastly.steamstatic.com/def.png"
FOURTH = "76561190000000004"
FIFTH = "76561190000000005"


def _seed_user(cfg, steam64: str, name: str, *grants: str, avatar: str = "") -> None:
    """Alta sintética con nombre y permisos, como haría el login y un dueño."""
    users.init(cfg.db_path)
    users.record_login(cfg.db_path, steam64, name, T0)
    actor = Actor(steam64=OWNER, session_id="test", ip="10.0.0.7")
    for perm in grants:
        users.grant(cfg.db_path, steam64, perm, actor, T0, null_writer)
    if avatar:
        users.record_name_attempt(cfg.db_path, steam64, name, T0, avatar_url=avatar, ok=True)


def _sql(cfg, statement: str, params: tuple = ()) -> None:
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


# -- rutas felices -----------------------------------------------------------


def test_list_returns_columns_labels_and_tasks(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view")) as client:
        payload = _tasks(client)
        assert payload["columns"] == [
            {"id": "pendiente", "label": "Pendiente"},
            {"id": "en_curso", "label": "En curso"},
            {"id": "en_pruebas", "label": "En pruebas"},
            {"id": "hecho", "label": "Hecho"},
        ]
        assert payload["labels"] == [
            {"id": "bug", "label": "Bug"},
            {"id": "evento", "label": "Evento"},
            {"id": "revision", "label": "Revisión"},
            {"id": "config", "label": "Config"},
            {"id": "otro", "label": "Otro"},
        ]
        assert payload["tasks"] == []


def test_full_happy_path(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    clock = [T0]
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER), clock=lambda: clock[0]) as client:
        created = _create(client, title="  Revisar script  ", body="  detalle  ", label="bug")
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["title"] == "Revisar script"
        assert task["body"] == "detalle"
        assert task["label"] == "bug"
        assert task["column"] == "pendiente"
        assert task["position"] == 0
        assert task["created_by"] == {"steam64": PLAYER, "name": "Central"}
        assert task["created_at"] == int(T0)
        assert task["updated_at"] == int(T0)
        assert task["comment_count"] == 0 and task["attachment_count"] == 0
        assert task["can_delete"] is True
        task_id = task["id"]

        clock[0] = T0 + 60
        edited = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}",
            {"title": "Otro título", "body": "otra cosa", "label": "config"},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["title"] == "Otro título"
        assert edited.json()["body"] == "otra cosa"
        assert edited.json()["label"] == "config"
        assert edited.json()["updated_at"] == int(T0 + 60)

        moved = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/move",
            {"column": "en_curso", "before_id": None},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["column"] == "en_curso"

        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments",
            {"text": "  mirando  ", "attachments": [{"data": _b64(PNG), "mime": "image/png"}]},
        )
        assert comment.status_code == 201, comment.text
        comment_body = comment.json()
        assert comment_body["text"] == "mirando"
        assert comment_body["author"] == {"steam64": PLAYER, "name": "Central", "avatar_url": ""}
        assert comment_body["created_at"] == int(T0 + 60)
        assert comment_body["can_delete"] is True
        assert len(comment_body["attachments"]) == 1
        attachment = comment_body["attachments"][0]
        assert attachment["mime"] == "image/png"
        assert attachment["size"] == len(PNG)
        assert attachment["url"] == f"/api/servers/nexo-1/tasks/attachments/{attachment['id']}"

        detail = client.get(f"/api/servers/nexo-1/tasks/{task_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["task"]["comment_count"] == 1
        assert body["task"]["attachment_count"] == 1
        assert body["comments"] == [comment_body]

        raw = client.get(attachment["url"])
        assert raw.status_code == 200
        assert raw.content == PNG

        deleted_comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments/{comment_body['id']}/delete",
            {},
        )
        assert deleted_comment.status_code == 200
        assert deleted_comment.json() == {"ok": True}
        assert client.get(attachment["url"]).status_code == 404

        deleted = post(client, f"/api/servers/nexo-1/tasks/{task_id}/delete", {})
        assert deleted.status_code == 200
        assert deleted.json() == {"ok": True}
        assert client.get(f"/api/servers/nexo-1/tasks/{task_id}").status_code == 404


def test_create_with_images_in_first_comment(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        response = _create(client, attachments=[_att(PNG, "image/jpeg"), _att(WEBP)])
        assert response.status_code == 201, response.text
        task = response.json()
        assert (task["comment_count"], task["attachment_count"]) == (1, 2)
        assert _tasks(client)["tasks"] == [task]
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["task"] == task
        [comment] = detail["comments"]
        assert comment["author"]["steam64"] == PLAYER
        assert comment["author"]["name"] == task["created_by"]["name"]
        assert comment["created_at"] == task["created_at"]
        assert comment["text"] == "" and comment["mentions"] == []
        assert comment["can_delete"] is True
        for item, data, mime in zip(comment["attachments"], (PNG, WEBP), ("image/png", "image/webp"), strict=True):
            image = client.get(item["url"])
            assert image.status_code == 200 and image.content == data
            assert image.headers["content-type"] == item["mime"] == mime
            assert client.get(item["url"].replace("nexo-1", "nexo-2")).status_code == 404


def test_create_without_images_has_no_comment(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        for extra in ({}, {"attachments": []}, {"attachments": None}):
            response = _create(client, **extra)
            assert response.status_code == 201, response.text
            task = response.json()
            assert task["comment_count"] == task["attachment_count"] == 0
            assert client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()["comments"] == []


def test_create_rejects_invalid_images_without_creating_task(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        for attachments, reason in [
            ([_att(PNG), _att(b"GIF89a", "image/png")], "PNG, JPEG o WebP"),
            ([{"data": "!"}], "base64"),
            ([_att(JPEG)] * 5, "4 adjuntos"),
            ([_att(PNG.ljust(2 * 1024 * 1024 + 1, b"0"))], "2 MiB"),
        ]:
            response = _create(client, attachments=attachments)
            assert response.status_code == 422, response.text
            assert reason in response.json()["detail"]
        assert _tasks(client)["tasks"] == []


def test_create_allows_four_images_and_exactly_two_mib_per_image(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        largest = JPEG.ljust(2 * 1024 * 1024, b"0")
        response = _create(client, attachments=[_att(largest)] + [_att(PNG)] * 3)
        assert response.status_code == 201, response.text
        assert response.json()["attachment_count"] == 4


def test_create_images_respects_total_request_limit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        # Cada imagen cabe, pero juntas en base64 superan los 4 MiB del central.
        image = _att(PNG.ljust(1_600_000, b"0"))
        assert _create(client, attachments=[image, image]).status_code == 413
        assert _tasks(client)["tasks"] == []


def test_create_with_images_requires_edit_permission(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert _create(client, attachments=[_att(PNG)]).status_code == 403
        assert _tasks(client)["tasks"] == []


def test_edit_adds_images_as_editor_and_preserves_previous_comments(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client, attachments=[_att(PNG)]).json()
        path = f"/api/servers/nexo-1/tasks/{task['id']}"
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        assert post(client, path, {"title": "Cambio", "attachments": [_att(b"bad")]}).status_code == 422
        assert client.get(path).json()["task"]["title"] == task["title"]
        response = post(client, path, {"attachments": [_att(JPEG)]})
        assert response.status_code == 200, response.text
        assert response.json()["attachment_count"] == 2
        assert post(client, path, {"title": "Cambio"}).json()["comment_count"] == 2
        first, second = client.get(path).json()["comments"]
        assert [c["author"]["steam64"] for c in (first, second)] == [OWNER, PLAYER]
        assert [c["attachments"][0]["mime"] for c in (first, second)] == ["image/png", "image/jpeg"]


def test_create_rolls_back_if_second_image_fails(tmp_path: Path) -> None:
    store = tasks_mod.TaskStore(tmp_path / "rollback.db")
    conn = audit.connect(store.db_path)
    try:
        conn.execute(
            "CREATE TRIGGER fail_second BEFORE INSERT ON task_attachments "
            "WHEN NEW.mime = 'image/jpeg' BEGIN SELECT RAISE(ABORT, 'segunda imagen'); END"
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError, match="segunda imagen"):
            store.create_task(
                "nexo-1", title="Con fotos", author=PLAYER,
                attachments=[(PNG, "image/png"), (JPEG, "image/jpeg")],
            )
        for table in ("tasks", "task_comments", "task_attachments"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    finally:
        conn.close()


def test_comment_author_keeps_name_and_uses_current_avatar(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view", "tasks.edit", avatar=AVATAR)
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        task_id = _create(client).json()["id"]
        path = f"/api/servers/nexo-1/tasks/{task_id}"
        response = post(client, path + "/comments", {"text": "hola"})
        assert response.status_code == 201, response.text
        assert response.json()["author"] == {"steam64": PLAYER, "name": "Central", "avatar_url": AVATAR}

    # La foto se sigue resolviendo aunque el autor ya no sea asignable.
    users.record_name_attempt(cfg.db_path, PLAYER, "Ana Nueva", T0, avatar_url=AVATAR_2, ok=True)
    _sql(cfg, "UPDATE users SET disabled = 1 WHERE steam64 = ?", (PLAYER,))
    with central_client(cfg, principal(owner=True)) as client:
        assert PLAYER not in {person["steam64"] for person in _tasks(client)["assignees"]}
        comment = client.get(path).json()["comments"][0]
        assert comment["author"] == {"steam64": PLAYER, "name": "Central", "avatar_url": AVATAR_2}


def test_comment_author_without_name_uses_directory(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view", "tasks.edit", avatar=AVATAR)
    who = replace(principal("tasks.view", "tasks.edit", steam64=PLAYER), name="")
    with central_client(cfg, who) as client:
        task_id = _create(client).json()["id"]
        path = f"/api/servers/nexo-1/tasks/{task_id}"
        expected = {"steam64": PLAYER, "name": "Ana", "avatar_url": AVATAR}
        response = post(client, path + "/comments", {"text": "hola"})
        assert response.status_code == 201, response.text
        assert response.json()["author"] == expected
        assert client.get(path).json()["comments"][0]["author"] == expected


def test_image_comments_without_name_follow_directory_on_create_and_edit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view", "tasks.edit", avatar=AVATAR)
    who = replace(principal("tasks.view", "tasks.edit", steam64=PLAYER), name="")
    with central_client(cfg, who) as client:
        task = _create(client, attachments=[_att(PNG)]).json()
        assert task["created_by"] == {"steam64": PLAYER, "name": PLAYER}
        path = f"/api/servers/nexo-1/tasks/{task['id']}"
        assert post(client, path, {"attachments": [_att(JPEG)]}).status_code == 200
        assert post(client, path + "/comments", {"text": "manual"}).status_code == 201
        comments = client.get(path).json()["comments"]
        assert [c["author"]["name"] for c in comments] == ["Ana"] * 3

        users.record_name_attempt(cfg.db_path, PLAYER, "Ana Nueva", T0, avatar_url=AVATAR_2, ok=True)
        detail = client.get(path).json()
        assert detail["task"]["created_by"] == task["created_by"]
        expected = {"steam64": PLAYER, "name": "Ana Nueva", "avatar_url": AVATAR_2}
        assert [c["author"] for c in detail["comments"]] == [expected] * 3


def test_comments_are_ordered_oldest_first_and_counts_follow(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        first = post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": "uno"})
        second = post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": "dos"})
        assert first.status_code == 201 and second.status_code == 201
        detail = client.get(f"/api/servers/nexo-1/tasks/{task_id}").json()
        assert [item["text"] for item in detail["comments"]] == ["uno", "dos"]
        assert detail["task"]["comment_count"] == 2


def test_comment_with_only_attachment_is_valid(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        response = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments",
            {"attachments": [_att(JPEG)]},
        )
        assert response.status_code == 201, response.text
        assert response.json()["text"] == ""
        assert response.json()["attachments"][0]["mime"] == "image/jpeg"


def test_attachment_headers_and_types(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    cases = [(PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp")]
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        for data, expected_mime in cases:
            comment = post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}/comments",
                {"attachments": [_att(data, "application/octet-stream")]},
            )
            assert comment.status_code == 201, comment.text
            attachment = comment.json()["attachments"][0]
            response = client.get(attachment["url"])
            assert response.status_code == 200
            assert response.content == data
            assert response.headers["content-type"] == expected_mime
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["content-disposition"] == "inline"
            assert response.headers["cache-control"] == "private, max-age=86400"


# -- permisos, CSRF y 404 de otro servidor -----------------------------------


def test_without_permission_is_403(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        assert client.get("/api/servers/nexo-1/tasks").status_code == 403
        assert client.options("/api/servers/nexo-1/tasks").status_code in (403, 405)

    with central_client(cfg, principal(owner=True)) as owner_client:
        task_id = _create(owner_client).json()["id"]
        attachment_id = post(
            owner_client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments",
            {"attachments": [_att(PNG)]},
        ).json()["attachments"][0]["id"]

    with central_client(cfg, principal("players.view")) as client:
        assert client.get(f"/api/servers/nexo-1/tasks/{task_id}").status_code == 403
        assert client.get(f"/api/servers/nexo-1/tasks/attachments/{attachment_id}").status_code == 403
        assert _create(client).status_code == 403
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}", {"title": "x"}).status_code == 403
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/move", {"column": "hecho"}).status_code == 403
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": None}).status_code == 403
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/delete", {}).status_code == 403
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": "x"}).status_code == 403

    with central_client(cfg, principal("tasks.view")) as client:
        assert client.get("/api/servers/nexo-1/tasks").status_code == 200
        assert _create(client).status_code == 403
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": "x"}).status_code == 403


def test_cannot_delete_someone_elses_comment_but_can_delete_the_task(tmp_path: Path) -> None:
    """Con `tasks.edit` se borra cualquier tarea; un comentario ajeno, no."""
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        task = _create(client).json()
        other_task = _create(client, title="Otra").json()
        assert task["can_delete"] is True
        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments",
            {"text": "mío"},
        ).json()

    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=OTHER)) as client:
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["task"]["can_delete"] is True
        assert detail["comments"][0]["can_delete"] is False
        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{task['id']}/comments/{comment['id']}/delete",
                {},
            ).status_code
            == 403
        )
        # El comentario sigue ahí; la tarea ajena se puede borrar.
        assert len(client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()["comments"]) == 1
        assert post(client, f"/api/servers/nexo-1/tasks/{task['id']}/delete", {}).status_code == 200
        assert client.get(f"/api/servers/nexo-1/tasks/{task['id']}").status_code == 404

    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        assert client.get(f"/api/servers/nexo-1/tasks/{other_task['id']}").json()["task"]["can_delete"] is True
        assert post(client, f"/api/servers/nexo-1/tasks/{other_task['id']}/delete", {}).status_code == 200


def test_own_comment_delete_needs_tasks_edit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        task = _create(client).json()
        comment = post(
            client, f"/api/servers/nexo-1/tasks/{task['id']}/comments", {"text": "mío"}
        ).json()

    path = f"/api/servers/nexo-1/tasks/{task['id']}/comments/{comment['id']}/delete"
    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert post(client, path, {}).status_code == 403
        assert len(client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()["comments"]) == 1

    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        assert post(client, path, {}).status_code == 200


def test_post_requires_csrf(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client).json()
        comment = post(
            client, f"/api/servers/nexo-1/tasks/{task['id']}/comments", {"text": "hola"}
        ).json()
        requests = [
            ("/api/servers/nexo-1/tasks", {"title": "sin csrf"}),
            (f"/api/servers/nexo-1/tasks/{task['id']}", {"title": "sin csrf"}),
            (f"/api/servers/nexo-1/tasks/{task['id']}/move", {"column": "hecho"}),
            (f"/api/servers/nexo-1/tasks/{task['id']}/assign", {"assignee": None}),
            (f"/api/servers/nexo-1/tasks/{task['id']}/delete", {}),
            (f"/api/servers/nexo-1/tasks/{task['id']}/comments", {"text": "sin csrf"}),
            (
                f"/api/servers/nexo-1/tasks/{task['id']}/comments/{comment['id']}/delete",
                {},
            ),
        ]
        for path, payload in requests:
            response = client.post(path, json=payload)
            assert response.status_code == 403, (path, response.text)


def test_other_server_is_404_for_task_and_attachment(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client, server="nexo-1").json()
        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments",
            {"attachments": [_att(PNG)]},
        ).json()
        attachment_id = comment["attachments"][0]["id"]

        assert client.get(f"/api/servers/nexo-2/tasks/{task['id']}").status_code == 404
        assert post(client, f"/api/servers/nexo-2/tasks/{task['id']}", {"title": "x"}).status_code == 404
        assert post(client, f"/api/servers/nexo-2/tasks/{task['id']}/move", {"column": "hecho"}).status_code == 404
        assert post(client, f"/api/servers/nexo-2/tasks/{task['id']}/assign", {"assignee": None}).status_code == 404
        assert post(client, f"/api/servers/nexo-2/tasks/{task['id']}/delete", {}).status_code == 404
        assert post(client, f"/api/servers/nexo-2/tasks/{task['id']}/comments", {"text": "x"}).status_code == 404
        assert (
            post(
                client,
                f"/api/servers/nexo-2/tasks/{task['id']}/comments/{comment['id']}/delete",
                {},
            ).status_code
            == 404
        )
        assert client.get(f"/api/servers/nexo-2/tasks/attachments/{attachment_id}").status_code == 404
        # La de nexo-2 no aparece en el tablero de nexo-1 y viceversa.
        assert _titles(client, server="nexo-2") == []
        assert _titles(client, server="nexo-1") == ["Tarea"]
        # Servidor desconocido.
        assert client.get("/api/servers/no-existe/tasks").status_code == 404
        assert _create(client, server="no-existe").status_code == 404


# -- validaciones 422 ---------------------------------------------------------


def test_task_validation_422(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        bad_bodies = [
            {"title": ""},
            {"title": "   "},
            {"title": "x" * 121},
            {"title": 123},
            {"title": "ok", "label": "desconocida"},
            {"title": "ok", "column": "archivado"},
            {"title": "ok", "body": "x" * 4001},
        ]
        for payload in bad_bodies:
            response = post(client, "/api/servers/nexo-1/tasks", payload)
            assert response.status_code == 422, (payload, response.text)
            assert isinstance(response.json().get("detail"), str)

        # Título largo se mide tras quitar espacios: 120 vale, 121 no.
        assert _create(client, title="x" * 120).status_code == 201
        assert _create(client, title="x" * 121).status_code == 422

        task_id = _tasks(client)["tasks"][0]["id"]
        for payload in ({"title": ""}, {"label": "nope"}, {"body": "x" * 4001}):
            assert post(client, f"/api/servers/nexo-1/tasks/{task_id}", payload).status_code == 422
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}", {"title": "válido"}).status_code == 200


def test_move_validation_422(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        a = _create(client, title="A").json()
        b = _create(client, title="B").json()
        post(client, f"/api/servers/nexo-1/tasks/{b['id']}/move", {"column": "en_curso"})

        assert (
            post(client, f"/api/servers/nexo-1/tasks/{a['id']}/move", {"column": "nope"}).status_code
            == 422
        )
        # `b` está en `en_curso`, no en `pendiente`.
        response = post(
            client,
            f"/api/servers/nexo-1/tasks/{a['id']}/move",
            {"column": "pendiente", "before_id": b["id"]},
        )
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{a['id']}/move",
                {"column": "hecho", "before_id": 99999},
            ).status_code
            == 422
        )
        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{a['id']}/move",
                {"column": "hecho", "before_id": "1"},
            ).status_code
            == 422
        )


def test_comment_validation_422(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        path = f"/api/servers/nexo-1/tasks/{task_id}/comments"
        too_big = PNG + b"0" * (2 * 1024 * 1024)
        assert len(too_big) > 2 * 1024 * 1024

        bad = [
            {},
            {"text": "   "},
            {"text": "x" * 2001},
            {"text": "ok", "attachments": [_att(b"no es imagen", "image/png")]},
            {"text": "ok", "attachments": [_att(b"GIF89a", "image/png")]},
            {"text": "ok", "attachments": [_att(too_big)]},
            {"text": "ok", "attachments": [{"data": "no-es-base64!!"}]},
            {"text": "ok", "attachments": "no es lista"},
            {"text": "ok", "attachments": [_att(PNG)] * 5},
            {"text": "ok", "attachments": [{"data": 123}]},
        ]
        for payload in bad:
            response = post(client, path, payload)
            assert response.status_code == 422, (str(payload)[:80], response.text)
            assert isinstance(response.json().get("detail"), str)

        # Cuatro adjuntos sí valen.
        ok = post(client, path, {"text": "ok", "attachments": [_att(PNG)] * 4})
        assert ok.status_code == 201, ok.text
        assert len(ok.json()["attachments"]) == 4


# -- orden tras varios move ---------------------------------------------------


def test_order_after_several_moves(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        a = _create(client, title="A").json()
        b = _create(client, title="B").json()
        c = _create(client, title="C").json()
        assert _titles(client, column="pendiente") == ["A", "B", "C"]

        def move(task_id: int, column: str, before_id: int | None = None):
            response = post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}/move",
                {"column": column, "before_id": before_id},
            )
            assert response.status_code == 200, response.text
            return response.json()

        move(c["id"], "pendiente", a["id"])
        assert _titles(client, column="pendiente") == ["C", "A", "B"]

        move(c["id"], "en_curso")
        assert _titles(client, column="pendiente") == ["A", "B"]
        assert _titles(client, column="en_curso") == ["C"]

        move(a["id"], "en_curso", c["id"])
        assert _titles(client, column="en_curso") == ["A", "C"]

        move(b["id"], "en_curso", None)
        assert _titles(client, column="en_curso") == ["A", "C", "B"]
        assert _titles(client, column="pendiente") == []

        # Dentro de la misma columna, antes de otro: la renumera.
        move(b["id"], "en_curso", c["id"])
        assert _titles(client, column="en_curso") == ["A", "B", "C"]

        # A `hecho`: las columnas salen en el orden fijo del tablero.
        move(a["id"], "hecho")
        ordered = [(item["title"], item["column"]) for item in _tasks(client)["tasks"]]
        assert ordered == [("B", "en_curso"), ("C", "en_curso"), ("A", "hecho")]

        # Las posiciones guardadas ordenan de menor a mayor y sin huecos.
        for column in ("en_curso", "hecho"):
            positions = [
                item["position"]
                for item in _tasks(client)["tasks"]
                if item["column"] == column
            ]
            assert positions == list(range(len(positions)))


# -- límite de ritmo ----------------------------------------------------------


def test_rate_limit_20_writes_per_minute_and_user(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True, steam64=PLAYER), clock=lambda: T0) as client:
        task_id = _create(client, attachments=[_att(PNG)]).json()["id"]
        # Crear con imágenes gasta una sola escritura: 19 más valen.
        for index in range(19):
            response = post(
                client, f"/api/servers/nexo-1/tasks/{task_id}", {"title": f"T{index}"}
            )
            assert response.status_code == 200, index
        blocked = post(client, f"/api/servers/nexo-1/tasks/{task_id}", {"title": "bloqueada"})
        assert blocked.status_code == 429
        assert isinstance(blocked.json().get("detail"), str)
        # Al agotar la cuota se rechaza la petición antes de decodificar.
        assert _create(client, attachments=[{"data": "!"}]).status_code == 429
        # Otra cuenta no está limitada.
    with central_client(cfg, principal("tasks.edit", steam64=OTHER), clock=lambda: T0) as client:
        assert _create(client).status_code == 201


def test_rate_limit_covers_move_and_comment(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True, steam64=PLAYER), clock=lambda: T0) as client:
        task_id = _create(client).json()["id"]
        for index in range(10):
            assert (
                post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": str(index)}).status_code
                == 201
            )
        for index in range(9):
            assert (
                post(
                    client,
                    f"/api/servers/nexo-1/tasks/{task_id}/move",
                    {"column": "en_curso" if index % 2 else "pendiente"},
                ).status_code
                == 200
            )
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/move", {"column": "pendiente"}).status_code == 429
        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": "más"}).status_code == 429


# -- borrado en cascada e idempotencia ---------------------------------------


def test_deleting_task_cascades_comments_and_attachments(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments",
            {"text": "con foto", "attachments": [_att(PNG), _att(JPEG)]},
        ).json()
        attachment_ids = [item["id"] for item in comment["attachments"]]
        post(client, f"/api/servers/nexo-1/tasks/{task_id}/comments", {"text": "sin foto"})

        assert post(client, f"/api/servers/nexo-1/tasks/{task_id}/delete", {}).status_code == 200

        for attachment_id in attachment_ids:
            assert client.get(f"/api/servers/nexo-1/tasks/attachments/{attachment_id}").status_code == 404
        assert client.get(f"/api/servers/nexo-1/tasks/{task_id}").status_code == 404

    conn = audit.connect(cfg.db_path)
    try:
        comments = conn.execute("SELECT COUNT(*) AS n FROM task_comments").fetchone()["n"]
        attachments = conn.execute("SELECT COUNT(*) AS n FROM task_attachments").fetchone()["n"]
        tasks = conn.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"]
    finally:
        conn.close()
    assert (tasks, comments, attachments) == (0, 0, 0)


def test_deleting_comment_cascades_its_attachments(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments",
            {"attachments": [_att(PNG)]},
        ).json()
        attachment_id = comment["attachments"][0]["id"]
        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}/comments/{comment['id']}/delete",
                {},
            ).status_code
            == 200
        )
        assert client.get(f"/api/servers/nexo-1/tasks/attachments/{attachment_id}").status_code == 404
        detail = client.get(f"/api/servers/nexo-1/tasks/{task_id}").json()
        assert detail["comments"] == []
        assert detail["task"]["comment_count"] == 0
        assert detail["task"]["attachment_count"] == 0


def test_init_db_twice_is_idempotent(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    tasks_mod.init_db(cfg.db_path)
    tasks_mod.init_db(cfg.db_path)
    with central_client(cfg, principal(owner=True)) as client:
        assert _create(client, title="tras init").status_code == 201
        assert _titles(client) == ["tras init"]
    tasks_mod.init_db(cfg.db_path)
    with central_client(cfg, principal(owner=True)) as client:
        assert _titles(client) == ["tras init"]
        assert _create(client, title="otra").status_code == 201


def test_author_name_is_frozen(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client).json()
        assert task["created_by"]["name"] == "Central"
        post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments",
            {"text": "hola"},
        )
    # Otro cliente con otro nombre de sesión: lo guardado no se reescribe.
    from sgpanel import deps

    another = deps.Principal(
        steam64=OWNER,
        session_id="sess-central",
        kind="steam",
        owner=True,
        perms=frozenset(),
        ip="10.0.0.7",
        name="Nombre Nuevo",
    )
    with central_client(cfg, another) as client:
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["task"]["created_by"]["name"] == "Central"
        assert detail["comments"][0]["author"]["name"] == "Central"


def test_audit_events_for_writes(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client).json()
        post(client, f"/api/servers/nexo-1/tasks/{task['id']}", {"title": "editada"})
        post(client, f"/api/servers/nexo-1/tasks/{task['id']}/move", {"column": "hecho"})
        comment = post(
            client, f"/api/servers/nexo-1/tasks/{task['id']}/comments", {"text": "hola"}
        ).json()
        post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments/{comment['id']}/delete",
            {},
        )
        post(client, f"/api/servers/nexo-1/tasks/{task['id']}/delete", {})

    actions = {row["action"] for row in audit.query(cfg.db_path, limit=100)}
    assert {"task_create", "task_edit", "task_move", "task_delete", "task_comment_delete"} <= actions


# -- P1-1: concurrencia del almacén ------------------------------------------


def test_concurrent_moves_keep_positions_dense_and_unique(tmp_path: Path) -> None:
    import threading

    # Varias rondas para forzar el intercalado entre el SELECT de posiciones y
    # su UPDATE (antes del BEGIN IMMEDIATE la corrupción era intermitente).
    for round_no in range(5):
        store = tasks_mod.TaskStore(tmp_path / f"move-{round_no}.db")
        ids = [
            store.create_task("nexo-1", title=f"T{i}", author=PLAYER)["id"]
            for i in range(80)
        ]
        barrier = threading.Barrier(2)

        def move_same_column() -> None:
            barrier.wait()
            for k in range(3):
                store.move_task("nexo-1", ids[k], column="pendiente", before_id=None)

        def move_to_hecho() -> None:
            barrier.wait()
            for k in range(40):
                store.move_task("nexo-1", ids[79 - k], column="hecho", before_id=None)

        threads = [
            threading.Thread(target=move_same_column),
            threading.Thread(target=move_to_hecho),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        tasks = store.list_tasks("nexo-1")
        for column in ("pendiente", "en_curso", "en_pruebas", "hecho"):
            positions = [item["position"] for item in tasks if item["column"] == column]
            assert positions == list(range(len(positions))), (
                round_no,
                column,
                positions,
            )


def test_concurrent_delete_and_comment_leave_no_orphans(tmp_path: Path) -> None:
    import threading

    store = tasks_mod.TaskStore(tmp_path / "orphans.db")
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 64
    for _ in range(50):
        task_id = store.create_task("nexo-1", title="v", author=PLAYER)["id"]
        barrier = threading.Barrier(2)

        def delete() -> None:
            barrier.wait()
            store.delete_task("nexo-1", task_id)

        def comment() -> None:
            barrier.wait()
            store.add_comment(
                "nexo-1",
                task_id,
                author=PLAYER,
                text="hi",
                attachments=[(png, "image/png")],
            )

        threads = [threading.Thread(target=delete), threading.Thread(target=comment)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    conn = audit.connect(store.db_path)
    try:
        comments = conn.execute(
            "SELECT COUNT(*) FROM task_comments WHERE task_id NOT IN (SELECT id FROM tasks)"
        ).fetchone()[0]
        attachments = conn.execute(
            "SELECT COUNT(*) FROM task_attachments WHERE task_id NOT IN (SELECT id FROM tasks)"
        ).fetchone()[0]
    finally:
        conn.close()
    assert (comments, attachments) == (0, 0)


# -- P1-2: ids fuera de rango ------------------------------------------------


def test_out_of_range_ids_are_404_not_500(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    huge = 2**63
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client).json()
        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments",
            {"text": "hola", "attachments": [_att(PNG)]},
        ).json()
        attachment_id = comment["attachments"][0]["id"]

        assert client.get(f"/api/servers/nexo-1/tasks/{huge}").status_code == 404
        assert client.get(f"/api/servers/nexo-1/tasks/attachments/{huge}").status_code == 404
        assert post(client, f"/api/servers/nexo-1/tasks/{huge}", {"title": "x"}).status_code == 404
        assert post(
            client, f"/api/servers/nexo-1/tasks/{huge}/move", {"column": "hecho"}
        ).status_code == 404
        assert post(client, f"/api/servers/nexo-1/tasks/{huge}/delete", {}).status_code == 404
        assert post(
            client, f"/api/servers/nexo-1/tasks/{huge}/comments", {"text": "x"}
        ).status_code == 404
        assert post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments/{huge}/delete",
            {},
        ).status_code == 404
        assert post(
            client,
            f"/api/servers/nexo-1/tasks/{huge}/comments/{comment['id']}/delete",
            {},
        ).status_code == 404
        # Límites por abajo: 0 tampoco existe.
        assert client.get("/api/servers/nexo-1/tasks/0").status_code == 404
        assert client.get("/api/servers/nexo-1/tasks/attachments/0").status_code == 404
        assert post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments/0/delete",
            {},
        ).status_code == 404


# -- P2: can_delete exige tasks.edit -----------------------------------------


def test_can_delete_false_without_tasks_edit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER)) as client:
        task = _create(client).json()
        comment = post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments",
            {"text": "mío"},
        ).json()
        assert task["can_delete"] is True
        assert comment["can_delete"] is True

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        listed = _tasks(client)["tasks"]
        assert [item["can_delete"] for item in listed] == [False]
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["task"]["can_delete"] is False
        assert [item["can_delete"] for item in detail["comments"]] == [False]

    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["task"]["can_delete"] is True
        assert detail["comments"][0]["can_delete"] is True


# -- P2: cota de base64 antes de decodificar y rate antes de decodificar -----


def test_base64_length_is_bounded_before_decoding(monkeypatch) -> None:
    max_encoded = 4 * ((tasks_mod.MAX_ATTACHMENT_BYTES + 2) // 3)
    assert max_encoded == 2_796_204
    called = []
    original = tasks_mod.base64.b64decode

    def spy(*args, **kwargs):
        called.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(tasks_mod.base64, "b64decode", spy)
    too_long = "A" * (max_encoded + 1)
    try:
        tasks_mod.validate_attachments([{"data": too_long}])
    except tasks_mod.TaskValidationError as exc:
        assert "2 MiB" in str(exc)
    else:
        raise AssertionError("se esperaba TaskValidationError")
    assert called == []


def test_comment_rate_limit_checked_before_decoding_attachments(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True, steam64=PLAYER), clock=lambda: T0) as client:
        task_id = _create(client).json()["id"]
        for index in range(19):
            assert (
                post(
                    client,
                    f"/api/servers/nexo-1/tasks/{task_id}/comments",
                    {"text": str(index)},
                ).status_code
                == 201
            )
        response = post(
            client,
            f"/api/servers/nexo-1/tasks/{task_id}/comments",
            {"attachments": [{"data": "no-es-base64!!"}]},
        )
        assert response.status_code == 429, response.text


# -- P3: move valida before_id antes de gastar cuota -------------------------


def test_move_validates_before_id_before_rate_limit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True, steam64=PLAYER), clock=lambda: T0) as client:
        a = _create(client, title="A").json()
        b = _create(client, title="B").json()
        moved = post(
            client, f"/api/servers/nexo-1/tasks/{b['id']}/move", {"column": "en_curso"}
        )
        assert moved.status_code == 200
        for index in range(17):
            assert (
                post(
                    client,
                    f"/api/servers/nexo-1/tasks/{a['id']}",
                    {"title": f"A{index}"},
                ).status_code
                == 200
            )
        response = post(
            client,
            f"/api/servers/nexo-1/tasks/{a['id']}/move",
            {"column": "pendiente", "before_id": b["id"]},
        )
        assert response.status_code == 422, response.text


# -- asignar tareas -----------------------------------------------------------


def test_migration_adds_assignee_to_old_schema(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    cfg.ensure_dirs()
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "CREATE TABLE tasks ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "server_id TEXT NOT NULL, title TEXT NOT NULL, "
            "body TEXT NOT NULL DEFAULT '', label TEXT, "
            "column_id TEXT NOT NULL DEFAULT 'pendiente', "
            "position INTEGER NOT NULL DEFAULT 0, "
            "created_by TEXT NOT NULL, created_by_name TEXT NOT NULL DEFAULT '', "
            "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)"
        )
        conn.execute("CREATE INDEX idx_tasks_server ON tasks(server_id, column_id, position)")
        conn.execute(
            "INSERT INTO tasks (server_id, title, body, label, column_id, position, "
            "created_by, created_by_name, created_at, updated_at) "
            "VALUES ('nexo-1', 'Vieja', '', NULL, 'pendiente', 0, ?, 'Central', ?, ?)",
            (PLAYER, int(T0), int(T0)),
        )
        conn.commit()
    finally:
        conn.close()

    tasks_mod.init_db(cfg.db_path)
    conn = audit.connect(cfg.db_path)
    try:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(tasks)")}
        row = conn.execute("SELECT title, assignee FROM tasks").fetchone()
    finally:
        conn.close()
    assert "assignee" in columns
    assert "idx_tasks_assignee" in indexes
    assert (row["title"], row["assignee"]) == ("Vieja", "")

    with central_client(cfg, principal(owner=True)) as client:
        listed = _tasks(client)["tasks"]
        assert [item["title"] for item in listed] == ["Vieja"]
        assert listed[0]["assignee"] is None


def test_assignees_lists_owners_and_tasks_view_only(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, OWNER, "Zoe")
    _seed_user(cfg, PLAYER, "alba", "tasks.view", avatar=AVATAR)
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    _sql(cfg, "UPDATE users SET disabled = 1 WHERE steam64 = ?", (OTHER,))
    _seed_user(cfg, FOURTH, "Carla", "players.view")
    _seed_user(cfg, FIFTH, "dani", "chat.use")

    with central_client(cfg, principal("tasks.view")) as client:
        payload = _tasks(client)
        assert payload["assignees"] == [
            {"steam64": PLAYER, "name": "alba", "avatar_url": AVATAR},
            {"steam64": OWNER, "name": "Zoe", "avatar_url": ""},
        ]


def test_assignee_name_and_avatar_resolve_on_read(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view", avatar=AVATAR)
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client, title="Asignada", assignee=PLAYER).json()
        assert task["assignee"] == {
            "steam64": PLAYER,
            "name": "Ana",
            "avatar_url": AVATAR,
            "assignable": True,
        }
    users.record_name_attempt(cfg.db_path, PLAYER, "Ana Nueva", T0, avatar_url=AVATAR_2, ok=True)
    with central_client(cfg, principal(owner=True)) as client:
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["task"]["assignee"]["name"] == "Ana Nueva"
        assert detail["task"]["assignee"]["avatar_url"] == AVATAR_2
        listed = _tasks(client)["tasks"][0]
        assert listed["assignee"]["name"] == "Ana Nueva"
        assert listed["assignee"]["avatar_url"] == AVATAR_2


def test_create_edit_remove_and_short_assign_route(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view", avatar=AVATAR)
    with central_client(cfg, principal(owner=True)) as client:
        created = _create(client, title="Asignada", assignee=PLAYER)
        assert created.status_code == 201, created.text
        task = created.json()
        assert task["assignee"] == {
            "steam64": PLAYER,
            "name": "Ana",
            "avatar_url": AVATAR,
            "assignable": True,
        }
        task_id = task["id"]

        edited = post(client, f"/api/servers/nexo-1/tasks/{task_id}", {"title": "Sigue"})
        assert edited.status_code == 200, edited.text
        assert edited.json()["assignee"]["steam64"] == PLAYER

        editor_assigned = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}", {"assignee": OWNER}
        )
        assert editor_assigned.status_code == 200, editor_assigned.text
        assert editor_assigned.json()["assignee"] == {
            "steam64": OWNER,
            "name": OWNER,
            "avatar_url": "",
            "assignable": True,
        }

        cleared = post(client, f"/api/servers/nexo-1/tasks/{task_id}", {"assignee": None})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["assignee"] is None

        assigned = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": PLAYER}
        )
        assert assigned.status_code == 200, assigned.text
        assert assigned.json()["assignee"]["steam64"] == PLAYER

        unassigned = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": None}
        )
        assert unassigned.status_code == 200, unassigned.text
        assert unassigned.json()["assignee"] is None

        blank = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": ""}
        )
        assert blank.status_code == 200, blank.text
        assert blank.json()["assignee"] is None


def test_assigned_account_can_lose_access_and_be_kept(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view", avatar=AVATAR)
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client, title="Asignada", assignee=PLAYER).json()

    _sql(cfg, "DELETE FROM grants WHERE steam64 = ? AND perm = 'tasks.view'", (PLAYER,))

    with central_client(cfg, principal(owner=True)) as client:
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()["task"]
        assert detail["assignee"] == {
            "steam64": PLAYER,
            "name": "Ana",
            "avatar_url": AVATAR,
            "assignable": False,
        }
        assert [item["steam64"] for item in _tasks(client)["assignees"]] == [OWNER, OTHER]

        # Mantener el mismo asignado en editar siempre vale.
        kept = post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}",
            {"title": "Sigue asignada", "assignee": PLAYER},
        )
        assert kept.status_code == 200, kept.text
        assert kept.json()["assignee"]["steam64"] == PLAYER
        assert kept.json()["assignee"]["assignable"] is False

        # Reasignar y quitar siguen funcionando.
        reassigned = post(
            client, f"/api/servers/nexo-1/tasks/{task['id']}/assign", {"assignee": OTHER}
        )
        assert reassigned.status_code == 200, reassigned.text
        assert reassigned.json()["assignee"]["steam64"] == OTHER
        assert reassigned.json()["assignee"]["assignable"] is True

        removed = post(
            client, f"/api/servers/nexo-1/tasks/{task['id']}/assign", {"assignee": None}
        )
        assert removed.status_code == 200, removed.text
        assert removed.json()["assignee"] is None


def test_assignee_validation_422(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view")
    _seed_user(cfg, OTHER, "Beto")  # activo, pero sin `tasks.view`

    with central_client(cfg, principal(owner=True)) as client:
        bad_values = [
            "123",
            "7656119000000000",
            "765611900000000000",
            "7656119000000000x",
            "76561190000000002 ",
            " 76561190000000002",
            "7656119000000000\u0661",
            12345,
            True,
        ]
        for value in bad_values:
            response = _create(client, title="x", assignee=value)
            assert response.status_code == 422, (value, response.text)
            assert isinstance(response.json().get("detail"), str)

        not_assignable = _create(client, title="x", assignee=OTHER)
        assert not_assignable.status_code == 422
        assert not_assignable.json()["detail"] == "No se puede asignar a esa cuenta"

        task = _create(client, title="válida").json()
        path = f"/api/servers/nexo-1/tasks/{task['id']}"
        assert post(client, path, {"assignee": OTHER}).status_code == 422
        assert post(client, path, {"assignee": "bad"}).status_code == 422

        for value in (OTHER, "bad"):
            response = post(client, path + "/assign", {"assignee": value})
            assert response.status_code == 422, (value, response.text)
            assert isinstance(response.json().get("detail"), str)
        wrong_account = post(client, path + "/assign", {"assignee": OTHER})
        assert wrong_account.json()["detail"] == "No se puede asignar a esa cuenta"

        assert _create(client, title="null", assignee=None).json()["assignee"] is None
        assert _create(client, title="vacío", assignee="").json()["assignee"] is None


def test_filter_by_assignee_me_none_and_invalid(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view")
    with central_client(cfg, principal(owner=True)) as client:
        _create(client, title="Mía de owner", assignee=OWNER)
        _create(client, title="De Ana", assignee=PLAYER)
        _create(client, title="Sin asignar")

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert [item["title"] for item in _tasks(client)["tasks"]] == [
            "Mía de owner",
            "De Ana",
            "Sin asignar",
        ]
        mine = client.get("/api/servers/nexo-1/tasks?assignee=me")
        assert mine.status_code == 200, mine.text
        assert [item["title"] for item in mine.json()["tasks"]] == ["De Ana"]
        none = client.get("/api/servers/nexo-1/tasks?assignee=none")
        assert none.status_code == 200, none.text
        assert [item["title"] for item in none.json()["tasks"]] == ["Sin asignar"]
        for value in ("otro", OWNER, ""):
            response = client.get(f"/api/servers/nexo-1/tasks?assignee={value}")
            assert response.status_code == 400, (value, response.text)
            assert isinstance(response.json().get("detail"), str)


def test_audit_task_assign_only_when_it_changes(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view")
    with central_client(cfg, principal(owner=True)) as client:
        task = _create(client, title="Sin asignar").json()
        task_id = task["id"]
        assert audit.query(cfg.db_path, action="task_assign", limit=100) == []

        assigned = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": PLAYER}
        )
        assert assigned.status_code == 200
        rows = audit.query(cfg.db_path, action="task_assign", limit=100)
        assert len(rows) == 1
        assert rows[0]["detail"] == f"task_id={task_id} assignee={PLAYER}"
        assert rows[0]["target"] == str(task_id)

        assert (
            post(client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": PLAYER}).status_code
            == 200
        )
        assert len(audit.query(cfg.db_path, action="task_assign", limit=100)) == 1

        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}",
                {"title": "Mismo asignado", "assignee": PLAYER},
            ).status_code
            == 200
        )
        assert len(audit.query(cfg.db_path, action="task_assign", limit=100)) == 1

        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}",
                {"assignee": None},
            ).status_code
            == 200
        )
        rows = audit.query(cfg.db_path, action="task_assign", limit=100)
        assert len(rows) == 2
        assert rows[0]["detail"] == f"task_id={task_id} assignee=none"

        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}",
                {"assignee": None},
            ).status_code
            == 200
        )
        assert len(audit.query(cfg.db_path, action="task_assign", limit=100)) == 2

        assert (
            post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}",
                {"assignee": PLAYER},
            ).status_code
            == 200
        )
        rows = audit.query(cfg.db_path, action="task_assign", limit=100)
        assert len(rows) == 3
        assert rows[0]["detail"] == f"task_id={task_id} assignee={PLAYER}"

        second = _create(client, title="Creada asignada", assignee=PLAYER)
        assert second.status_code == 201, second.text
        second_id = second.json()["id"]
        assert len(audit.query(cfg.db_path, action="task_assign", limit=100)) == 3
        creates = audit.query(cfg.db_path, action="task_create", limit=100)
        by_target = {row["target"]: row["detail"] for row in creates}
        assert f"assignee={PLAYER}" in by_target[str(second_id)]
        assert "assignee=" not in by_target[str(task_id)]


def test_rate_limit_covers_assign_route(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True, steam64=PLAYER), clock=lambda: T0) as client:
        task_id = _create(client).json()["id"]
        for index in range(19):
            response = post(
                client,
                f"/api/servers/nexo-1/tasks/{task_id}/assign",
                {"assignee": OWNER},
            )
            assert response.status_code == 200, (index, response.text)
        blocked = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": OWNER}
        )
        assert blocked.status_code == 429
        assert isinstance(blocked.json().get("detail"), str)


def test_assign_route_403_without_edit_and_404_without_task(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "Ana", "tasks.view")
    with central_client(cfg, principal(owner=True)) as client:
        task_id = _create(client).json()["id"]
        assert post(client, "/api/servers/no-existe/tasks/1/assign", {"assignee": None}).status_code == 404
        assert post(client, "/api/servers/nexo-1/tasks/99999/assign", {"assignee": None}).status_code == 404

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        response = post(
            client, f"/api/servers/nexo-1/tasks/{task_id}/assign", {"assignee": None}
        )
        assert response.status_code == 403
