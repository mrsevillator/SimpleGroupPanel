"""Avisos de menciones en comentarios de tareas (Panel 2.0).

- `@Nombre` de un asignable crea alerta; a uno mismo no, y a quien no tiene
  `tasks.view` tampoco (no está entre los asignables).
- `GET /api/tasks/mentions`: items y `unread`, solo las propias, 403 sin
  `tasks.view`, máximo 20 items y extracto de 140 caracteres.
- `POST …/tasks/{task_id}/mentions/read`: marca leídas (idempotente) y exige
  CSRF.
- Borrar comentario o tarea borra sus alertas; `mentions` va en el JSON del
  comentario y `init_db` migra una BD anterior sin la columna.
"""

from __future__ import annotations

from pathlib import Path

from sgpanel import audit, users
from sgpanel.auditmodel import Actor, null_writer
from sgpanel.central import tasks as tasks_mod

from .central_helpers import (
    CSRF,
    HASH_A,
    OTHER,
    OWNER,
    PLAYER,
    T0,
    central_client,
    make_central_config,
    post,
    principal,
)

AVATAR = "https://avatars.akamai.steamstatic.com/abc.jpg"
FOURTH = "76561190000000004"


def _seed_user(cfg, steam64: str, name: str, *grants: str, avatar: str = "") -> None:
    """Alta sintética con nombre y permisos, como haría el login y un dueño."""
    users.init(cfg.db_path)
    users.record_login(cfg.db_path, steam64, name, T0)
    actor = Actor(steam64=OWNER, session_id="test", ip="10.0.0.7")
    for perm in grants:
        users.grant(cfg.db_path, steam64, perm, actor, T0, null_writer)
    if avatar:
        users.record_name_attempt(cfg.db_path, steam64, name, T0, avatar_url=avatar, ok=True)


def _create(client, *, server: str = "nexo-1", title: str = "Tarea", **extra):
    return post(client, f"/api/servers/{server}/tasks", {"title": title, **extra})


def _comment(client, task_id: int, text: str, *, server: str = "nexo-1"):
    return post(client, f"/api/servers/{server}/tasks/{task_id}/comments", {"text": text})


def _mentions(client) -> dict:
    response = client.get("/api/tasks/mentions")
    assert response.status_code == 200, response.text
    return response.json()


def _alert_rows(cfg, **where: object) -> list[tuple]:
    conn = audit.connect(cfg.db_path)
    try:
        clauses = " AND ".join(f"{key} = ?" for key in where)
        statement = "SELECT comment_id, steam64 FROM task_mention_alerts"
        if clauses:
            statement += " WHERE " + clauses
        return [tuple(row) for row in conn.execute(statement, tuple(where.values()))]
    finally:
        conn.close()


# -- creación de alertas ------------------------------------------------------


def test_mention_alerts_only_for_other_assignables(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, OWNER, "Zoe")
    _seed_user(cfg, PLAYER, "alba", "tasks.view", "tasks.edit", avatar=AVATAR)
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    _seed_user(cfg, FOURTH, "Carla", "players.view")  # activa, sin tasks.view

    with central_client(
        cfg, principal("tasks.view", "tasks.edit", steam64=PLAYER), clock=lambda: T0
    ) as client:
        task = _create(client, title="Arreglar script").json()
        response = _comment(client, task["id"], "@Beto mira esto, @alba y @Carla también")
        assert response.status_code == 201, response.text
        comment = response.json()
        # `@Carla` no es asignable; `@alba` es el propio autor y sí se guarda.
        assert comment["mentions"] == sorted([PLAYER, OTHER])

        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["comments"][0]["mentions"] == comment["mentions"]
        # A sí mismo no se avisa.
        assert _mentions(client) == {"unread": 0, "items": []}

    with central_client(cfg, principal("tasks.view", steam64=OTHER)) as client:
        payload = _mentions(client)
        assert payload["unread"] == 1
        assert payload["items"] == [
            {
                "comment_id": comment["id"],
                "server_id": "nexo-1",
                "task_id": task["id"],
                "task_title": "Arreglar script",
                "author": {"steam64": PLAYER, "name": "Central", "avatar_url": AVATAR},
                "excerpt": "@Beto mira esto, @alba y @Carla también",
                "created_at": int(T0),
            }
        ]


def test_comment_without_mentions_has_empty_list_and_no_alerts(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        task = _create(client).json()
        comment = _comment(client, task["id"], "sin mencionar a nadie").json()
        assert comment["mentions"] == []
        detail = client.get(f"/api/servers/nexo-1/tasks/{task['id']}").json()
        assert detail["comments"][0]["mentions"] == []
    assert _alert_rows(cfg) == []
    with central_client(cfg, principal("tasks.view", steam64=OTHER)) as client:
        assert _mentions(client) == {"unread": 0, "items": []}


def test_email_and_embedded_names_do_not_create_task_alerts(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        task = _create(client).json()
        text = "soporte@Beto.es, ñ@Beto, 4@Beto y _@Beto"
        assert _comment(client, task["id"], text).json()["mentions"] == []
        assert _alert_rows(cfg) == []
        real = _comment(client, task["id"], text + " (@beto)").json()
        assert real["mentions"] == [OTHER]
        assert _alert_rows(cfg) == [(real["id"], OTHER)]


# -- listado ------------------------------------------------------------------


def test_mentions_are_per_user_and_need_tasks_view(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "alba", "tasks.view")
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        task = _create(client).json()
        _comment(client, task["id"], "@alba y @Beto")

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        mine = _mentions(client)
        assert mine["unread"] == 1
        assert [item["comment_id"] for item in mine["items"]] == [1]
        # Marcar como leída la mía no toca la de Beto.
        read = post(client, f"/api/servers/nexo-1/tasks/{task['id']}/mentions/read", {})
        assert read.status_code == 200 and read.json() == {"unread": 0}

    with central_client(cfg, principal("tasks.view", steam64=OTHER)) as client:
        theirs = _mentions(client)
        assert theirs["unread"] == 1
        assert len(theirs["items"]) == 1

    with central_client(cfg, principal("chat.use", steam64=PLAYER)) as client:
        assert client.get("/api/tasks/mentions").status_code == 403
        assert (
            post(client, f"/api/servers/nexo-1/tasks/{task['id']}/mentions/read", {}).status_code
            == 403
        )


def test_mentions_limit_order_and_excerpt(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, OTHER, "Beto", "tasks.view")
    clock = [T0]
    with central_client(
        cfg, principal(owner=True, steam64=OWNER), clock=lambda: clock[0]
    ) as client:
        task = _create(client).json()
        for index in range(22):
            clock[0] = T0 + index * 61  # fuera de la ventana del límite de escrituras
            text = f"@Beto aviso {index} ".ljust(140 if index == 20 else 200, "x")
            response = _comment(client, task["id"], text)
            assert response.status_code == 201, (index, response.text)

    with central_client(cfg, principal("tasks.view", steam64=OTHER)) as client:
        payload = _mentions(client)
        assert payload["unread"] == 22
        assert len(payload["items"]) == 20
        items = payload["items"]
        # Más recientes primero: el último comentario (id 22) abre la lista.
        assert items[0]["comment_id"] == 22
        assert items[-1]["comment_id"] == 3
        stamps = [item["created_at"] for item in items]
        assert stamps == sorted(stamps, reverse=True)
        assert items[0]["excerpt"] == "@Beto aviso 21 ".ljust(139, "x") + "…"
        assert items[1]["excerpt"] == "@Beto aviso 20 ".ljust(140, "x")


# -- marcar leídas ------------------------------------------------------------


def test_read_only_through_rendered_comments_and_legacy_post(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "alba", "tasks.view")
    author = principal(owner=True, steam64=OWNER)
    reader = principal("tasks.view", steam64=PLAYER)
    with central_client(cfg, author) as client:
        task = _create(client).json()
        _comment(client, task["id"], "@alba uno")
    path = f"/api/servers/nexo-1/tasks/{task['id']}"
    with central_client(cfg, reader) as client:
        seen = client.get(path).json()["comments"][0]["id"]
    # Entre el GET de la ficha y su POST llega otra mención en la misma tarea.
    with central_client(cfg, author) as client:
        later = _comment(client, task["id"], "@alba dos").json()
    with central_client(cfg, reader) as client:
        read = path + "/mentions/read"
        assert post(client, read, {"up_to_comment_id": 0}).json() == {"unread": 2}
        for _ in range(2):
            assert post(client, read, {"up_to_comment_id": seen}).json() == {"unread": 1}
            assert [item["comment_id"] for item in _mentions(client)["items"]] == [later["id"]]
        assert client.post(read, headers={"X-CSRF-Token": CSRF}).json() == {"unread": 0}


def test_invalid_read_limit_never_marks_everything(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "alba", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        task = _create(client).json()
        _comment(client, task["id"], "@alba uno")
    path = f"/api/servers/nexo-1/tasks/{task['id']}/mentions/read"
    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        for value in (None, True, -1, 1.5, "1", 2**63):
            assert post(client, path, {"up_to_comment_id": value}).status_code == 422
        assert _mentions(client)["unread"] == 1


def test_mark_read_is_idempotent_and_needs_csrf(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "alba", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        first = _create(client, title="Una").json()
        second = _create(client, title="Otra").json()
        _comment(client, first["id"], "@alba en la primera")
        _comment(client, second["id"], "@alba en la segunda")
        panel = _create(client, server="_panel", title="Panel").json()
        _comment(client, panel["id"], "@alba en el panel", server="_panel")

    path = f"/api/servers/nexo-1/tasks/{first['id']}/mentions/read"
    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert _mentions(client)["unread"] == 3
        # Sin cabecera CSRF: 403.
        missing = client.post(path, json={}, follow_redirects=False)
        assert missing.status_code == 403
        assert _mentions(client)["unread"] == 3

        marked = post(client, path, {})
        assert marked.status_code == 200, marked.text
        assert marked.json() == {"unread": 2}
        again = post(client, path, {})
        assert again.status_code == 200
        assert again.json() == {"unread": 2}

        remaining = _mentions(client)
        assert remaining["unread"] == 2
        assert {item["task_title"] for item in remaining["items"]} == {"Otra", "Panel"}

        assert post(client, f"/api/servers/no-existe/tasks/1/mentions/read", {}).status_code == 404
        assert (
            post(client, f"/api/servers/nexo-1/tasks/99999/mentions/read", {}).status_code == 404
        )


# -- borrado en cascada -------------------------------------------------------


def test_deleting_comment_or_task_removes_alerts(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "alba", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        task = _create(client).json()
        first = _comment(client, task["id"], "@alba uno").json()
        second = _comment(client, task["id"], "@alba dos").json()
        assert len(_alert_rows(cfg, task_id=task["id"])) == 2

        deleted = post(
            client,
            f"/api/servers/nexo-1/tasks/{task['id']}/comments/{first['id']}/delete",
            {},
        )
        assert deleted.status_code == 200
        assert _alert_rows(cfg, comment_id=first["id"]) == []
        assert _alert_rows(cfg, comment_id=second["id"]) == [(second["id"], PLAYER)]

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert _mentions(client)["unread"] == 1

    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        assert post(client, f"/api/servers/nexo-1/tasks/{task['id']}/delete", {}).status_code == 200
    assert _alert_rows(cfg, task_id=task["id"]) == []

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert _mentions(client) == {"unread": 0, "items": []}


# -- tableros que ya no existen -----------------------------------------------


def test_alerts_from_removed_server_board_are_omitted(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg, PLAYER, "alba", "tasks.view")
    with central_client(cfg, principal(owner=True, steam64=OWNER)) as client:
        task = _create(client, server="nexo-2", title="De Livonia").json()
        response = _comment(client, task["id"], "@alba mira esto", server="nexo-2")
        assert response.status_code == 201, response.text

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        assert _mentions(client)["unread"] == 1

    # El servidor nexo-2 se quita de la config: la alerta deja de listarse.
    cfg_sin_nexo2 = make_central_config(
        tmp_path,
        servers=[{"id": "nexo-1", "name": "Nexo Chernarus", "map": "chernarusplus"}],
        agents=[{"id": "machine-a", "token_sha256": HASH_A, "servers": ["nexo-1"]}],
    )
    with central_client(cfg_sin_nexo2, principal("tasks.view", steam64=PLAYER)) as client:
        assert _mentions(client) == {"unread": 0, "items": []}


# -- migración ----------------------------------------------------------------


def test_migration_adds_mentions_to_old_schema(tmp_path: Path) -> None:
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
            "assignee TEXT NOT NULL DEFAULT '', "
            "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE task_comments ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, "
            "author TEXT NOT NULL, author_name TEXT NOT NULL DEFAULT '', "
            "text TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL)"
        )
        conn.execute(
            "INSERT INTO tasks (server_id, title, body, label, column_id, position, "
            "created_by, created_by_name, created_at, updated_at) "
            "VALUES ('nexo-1', 'Vieja', '', NULL, 'pendiente', 0, ?, 'Central', ?, ?)",
            (PLAYER, int(T0), int(T0)),
        )
        conn.execute(
            "INSERT INTO task_comments (task_id, author, author_name, text, created_at) "
            "VALUES (1, ?, 'Central', '@alba antes', ?)",
            (OWNER, int(T0)),
        )
        conn.commit()
    finally:
        conn.close()

    tasks_mod.init_db(cfg.db_path)
    conn = audit.connect(cfg.db_path)
    try:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(task_comments)")}
        alert_columns = [
            row["name"] for row in conn.execute("PRAGMA table_info(task_mention_alerts)")
        ]
        alert_indexes = {
            row["name"] for row in conn.execute("PRAGMA index_list(task_mention_alerts)")
        }
        # La versión anterior nombra las columnas y no conoce mentions.
        conn.execute(
            "INSERT INTO task_comments (task_id, author, author_name, text, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (1, OWNER, "Central", "@alba tras volver atrás", int(T0) + 1),
        )
        conn.commit()
        stored = conn.execute("SELECT mentions FROM task_comments ORDER BY id").fetchall()
    finally:
        conn.close()
    assert "mentions" in columns
    assert [row["mentions"] for row in stored] == [None, None]
    assert alert_columns == [
        "comment_id",
        "steam64",
        "server_id",
        "task_id",
        "created_at",
        "read_at",
    ]
    assert "idx_task_mention_alerts_unread" in alert_indexes

    with central_client(cfg, principal("tasks.view", steam64=PLAYER)) as client:
        detail = client.get("/api/servers/nexo-1/tasks/1").json()
        assert [(c["text"], c["mentions"]) for c in detail["comments"]] == [
            ("@alba antes", None),
            ("@alba tras volver atrás", None),
        ]
        assert _mentions(client) == {"unread": 0, "items": []}
