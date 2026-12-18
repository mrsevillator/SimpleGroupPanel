"""Herramientas de tareas (kanban) en NexoBot: publicación, gate y topes.

La IA falsa es un transporte guionizado (sin red): pide `list_tasks` y luego
contesta; se prueban filtros, `task_detail`, el gate por `tasks.view` y el
recorte a 16 KiB.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from sgpanel import audit, users
from sgpanel.central import config as central_config
from sgpanel.central import tasks as tasks_mod
from sgpanel.central.nexobot import (
    TASK_COMMENT_TEXT_CHARS,
    TASK_DETAIL_MAX_COMMENTS,
    TASKS_RESULT_MAX_BYTES,
    TASKS_TOOLS,
    NexoBot,
    tools_for,
)
from sgpanel.central.state import Central

from .central_helpers import (
    OWNER,
    PLAYER,
    central_client,
    make_central_config,
    principal,
)


def content(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def tool_call(name: str, args: dict[str, Any], call_id: str = "call_1") -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(args, ensure_ascii=False),
                            },
                        }
                    ],
                }
            }
        ]
    }


class FakeTransport:
    """Transporte falso del modelo: devuelve respuestas en orden."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = list(replies)
        self.payloads: list[dict[str, Any]] = []

    def post(self, url, payload, *, token="", timeout=120.0):  # noqa: ANN001
        self.payloads.append(copy.deepcopy(payload))
        if not self.replies:
            return content("fin")
        return self.replies.pop(0)


def _grant(cfg, steam64: str, perm: str) -> None:
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO grants (steam64, perm, granted_by, granted_at) "
            "VALUES (?, ?, 'test', 1.0)",
            (steam64, perm),
        )
        conn.commit()
    finally:
        conn.close()


def _name(cfg, steam64: str, name: str) -> None:
    """Nombre de perfil guardado para resolver el asignado en el directorio."""
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO steam_profiles (steam64, name, avatar_url, fetched_at) "
            "VALUES (?, ?, '', 1.0)",
            (steam64, name),
        )
        conn.commit()
    finally:
        conn.close()


def _setup(
    tmp_path: Path, replies: list[dict[str, Any]] | None = None
) -> tuple[Any, Central, NexoBot, FakeTransport]:
    table: dict[str, Any] = {
        "enabled": True,
        "url": "http://127.0.0.1:9/v1/chat/completions",
        "model": "modelo-prueba",
        "timeout_seconds": 5,
    }
    cfg = make_central_config(tmp_path, central={"nexobot": table})
    cfg.ensure_dirs()
    users.init(cfg.db_path)
    central = Central(cfg, central_config.load(cfg))
    transport = FakeTransport(list(replies or []))
    bot = NexoBot(cfg, central.spec, central, transport=transport)
    return cfg, central, bot, transport


def _task(
    central: Central,
    title: str,
    *,
    board: str = "nexo-1",
    body: str = "",
    column: str = "pendiente",
    assignee: str = "",
    at: float | None = None,
) -> dict[str, Any]:
    return central.tasks.create_task(
        board,
        title=title,
        body=body,
        column=column,
        assignee=assignee,
        author=OWNER,
        author_name="Central",
        at=at,
    )


# -- publicación y ronda de herramienta ------------------------------------


def test_la_ia_pide_list_tasks_y_contesta_en_dos_rondas(tmp_path: Path) -> None:
    cfg, central, bot, transport = _setup(
        tmp_path, [tool_call("list_tasks", {}), content("Hay dos tareas.")]
    )
    _name(cfg, PLAYER, "Ana Jugadora")
    _task(
        central,
        "Arreglar mapa",
        body="Revisar spawn",
        column="en_curso",
        assignee=PLAYER,
    )
    _task(central, "Renovar dominio", board=tasks_mod.PANEL_BOARD_ID)
    bot._author = OWNER

    reply = bot.answer({"author": {"id": OWNER, "name": "Central"}, "text": "¿qué tareas hay?"})

    assert reply == "Hay dos tareas."
    assert len(transport.payloads) == 2
    first = transport.payloads[0]
    names = [tool["function"]["name"] for tool in first["tools"]]
    assert "list_tasks" in names and "task_detail" in names
    # El prompt del sistema indica usar las herramientas de tareas.
    assert "list_tasks" in first["messages"][0]["content"]
    tool_messages = [
        item for item in transport.payloads[1]["messages"] if item.get("role") == "tool"
    ]
    assert len(tool_messages) == 1 and tool_messages[0]["tool_call_id"] == "call_1"
    payload = json.loads(tool_messages[0]["content"])
    assert payload["total"] == 2
    assert payload["returned"] == 2
    assert payload["truncated"] is False
    # «Panel» primero y luego los servidores; dentro, el orden del kanban.
    assert [item["board"] for item in payload["tasks"]] == ["Panel", "Nexo Chernarus"]
    panel, server = payload["tasks"]
    assert panel["server_id"] == tasks_mod.PANEL_BOARD_ID
    assert panel["title"] == "Renovar dominio"
    assert panel["assignee"] is None
    assert server["server_id"] == "nexo-1"
    assert server["title"] == "Arreglar mapa"
    assert server["column"] == "en_curso" and server["status"] == "En curso"
    assert server["assignee"] == "Ana Jugadora"
    assert server["comments"] == 0
    assert server["created_at"].endswith("Z") and server["updated_at"].endswith("Z")


# -- filtros --------------------------------------------------------------


def test_filtros_de_list_tasks(tmp_path: Path) -> None:
    cfg, central, bot, _transport = _setup(tmp_path)
    _name(cfg, PLAYER, "Ana Jugadora")
    _task(central, "Arreglar mapa", body="spawn roto", column="en_curso", assignee=PLAYER)
    _task(central, "Revisar logs", body="nada raro")
    _task(central, "Configurar RCON", board="nexo-2", column="hecho", assignee=PLAYER)
    _task(central, "Renovar dominio", board=tasks_mod.PANEL_BOARD_ID, body="la web del mapa")
    bot._author = OWNER

    everything = bot.run_tool("list_tasks", {})
    assert everything["total"] == 4

    by_server = bot.run_tool("list_tasks", {"server_id": "nexo-1"})
    assert [item["title"] for item in by_server["tasks"]] == ["Revisar logs", "Arreglar mapa"]
    assert all(item["board"] == "Nexo Chernarus" for item in by_server["tasks"])

    by_column = bot.run_tool("list_tasks", {"column": "pendiente"})
    assert [item["title"] for item in by_column["tasks"]] == ["Renovar dominio", "Revisar logs"]

    by_name = bot.run_tool("list_tasks", {"assignee": "ana"})
    assert [item["title"] for item in by_name["tasks"]] == [
        "Arreglar mapa",
        "Configurar RCON",
    ]

    unassigned = bot.run_tool("list_tasks", {"assignee": "none"})
    assert [item["title"] for item in unassigned["tasks"]] == [
        "Renovar dominio",
        "Revisar logs",
    ]

    by_query = bot.run_tool("list_tasks", {"query": "MAPA"})
    assert [item["title"] for item in by_query["tasks"]] == ["Renovar dominio", "Arreglar mapa"]

    limited = bot.run_tool("list_tasks", {"limit": 1})
    assert limited["total"] == 4
    assert limited["returned"] == 1 and limited["truncated"] is True
    assert len(limited["tasks"]) == 1

    assert "error" in bot.run_tool("list_tasks", {"server_id": "no-existe"})
    assert "error" in bot.run_tool("list_tasks", {"column": "inventada"})


# -- task_detail ----------------------------------------------------------


def test_task_detail_con_comentarios_y_tarea_inexistente(tmp_path: Path) -> None:
    cfg, central, bot, _transport = _setup(tmp_path)
    _name(cfg, PLAYER, "Ana Jugadora")
    created = _task(
        central,
        "Arreglar mapa",
        body="Revisar el spawn del pueblo",
        column="en_curso",
        assignee=PLAYER,
    )
    task_id = int(created["id"])
    for index in range(1, 13):
        text = "x" * 700 if index == 12 else f"comentario {index}"
        central.tasks.add_comment(
            "nexo-1",
            task_id,
            author=PLAYER,
            author_name="Ana Jugadora",
            text=text,
            at=1_800_000_000.0 + index,
        )
    bot._author = OWNER

    detail = bot.run_tool("task_detail", {"server_id": "nexo-1", "task_id": task_id})
    assert detail["task_id"] == task_id
    assert detail["title"] == "Arreglar mapa"
    assert detail["description"] == "Revisar el spawn del pueblo"
    assert detail["column"] == "en_curso" and detail["status"] == "En curso"
    assert detail["assignee"] == "Ana Jugadora"
    assert detail["created_by"] == "Central"
    assert detail["comment_count"] == 12
    # Solo los últimos 10, en orden cronológico y con el texto a 500.
    assert len(detail["comments"]) == TASK_DETAIL_MAX_COMMENTS
    assert detail["comments"][0]["text"] == "comentario 3"
    assert detail["comments"][-1]["text"] == "x" * TASK_COMMENT_TEXT_CHARS
    assert detail["comments"][0]["author"] == "Ana Jugadora"
    assert detail["comments"][0]["created_at"].endswith("Z")

    missing = bot.run_tool("task_detail", {"server_id": "nexo-1", "task_id": 9999})
    assert "error" in missing and "no encontrada" in missing["error"]
    assert "error" in bot.run_tool("task_detail", {"server_id": "no-existe", "task_id": 1})
    assert "error" in bot.run_tool("task_detail", {"server_id": "nexo-1", "task_id": "x"})

    # El tablero «Panel» también se puede consultar por su id.
    panel = _task(central, "Renovar dominio", board=tasks_mod.PANEL_BOARD_ID)
    detail_panel = bot.run_tool(
        "task_detail", {"server_id": tasks_mod.PANEL_BOARD_ID, "task_id": panel["id"]}
    )
    assert detail_panel["board"] == "Panel"
    assert detail_panel["title"] == "Renovar dominio"


# -- permisos -------------------------------------------------------------


def test_sin_tasks_view_no_se_ofrecen_ni_se_ejecutan(tmp_path: Path) -> None:
    cfg, _central, bot, transport = _setup(tmp_path, [content("no puedo")])
    bot._author = PLAYER
    bot.answer({"author": {"id": PLAYER, "name": "Ana"}, "text": "¿qué tareas hay?"})
    names = [tool["function"]["name"] for tool in transport.payloads[0]["tools"]]
    assert "list_tasks" not in names and "task_detail" not in names
    assert not any(tool in names for tool in ("list_tasks", "task_detail"))
    for name, args in (
        ("list_tasks", {}),
        ("task_detail", {"server_id": "nexo-1", "task_id": 1}),
    ):
        result = bot.run_tool(name, args)
        assert "error" in result and "tasks.view" in result["error"]

    # Sin autor conocido tampoco se ofrecen ni se ejecutan.
    bot._author = ""
    assert "error" in bot.run_tool("list_tasks", {})
    assert "list_tasks" not in {
        item["function"]["name"] for item in tools_for(False, bot._can_view_tasks())
    }

    # Con `tasks.view` concedido sí se ofrecen y se ejecutan.
    _grant(cfg, PLAYER, "tasks.view")
    bot._author = PLAYER
    assert "tasks" in bot.run_tool("list_tasks", {})
    transport.replies.append(content("ok"))
    bot.answer({"author": {"id": PLAYER, "name": "Ana"}, "text": "¿qué tareas hay?"})
    names = [tool["function"]["name"] for tool in transport.payloads[-1]["tools"]]
    assert "list_tasks" in names and "task_detail" in names


def test_herramientas_de_tareas_en_tools_for_por_defecto_no() -> None:
    """Las firmas antiguas de `tools_for` no publican las de tareas."""
    base = {item["function"]["name"] for item in tools_for(False)}
    assert "list_tasks" not in base and "task_detail" not in base
    with_tasks = [item["function"]["name"] for item in tools_for(False, True)]
    assert with_tasks[-2:] == ["list_tasks", "task_detail"]
    assert len(with_tasks) == len(base) + len(TASKS_TOOLS)


# -- recorte por tamaño ---------------------------------------------------


def test_list_tasks_sin_filtros_no_pasa_de_16_kib(tmp_path: Path) -> None:
    _cfg, central, bot, _transport = _setup(tmp_path)
    # 50 títulos largos: el JSON completo supera los 16 KiB.
    for index in range(50):
        _task(central, f"{index:02d} " + "x" * 115, board="nexo-1")
    bot._author = OWNER

    result = bot.run_tool("list_tasks", {})
    size = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    assert size <= TASKS_RESULT_MAX_BYTES
    assert result["truncated"] is True
    assert result["total"] == 50
    assert result["returned"] == len(result["tasks"]) < 50


# -- el tablero de tareas sigue igual por HTTP -----------------------------


def test_las_rutas_de_tareas_siguen_resolviendo_nombres(tmp_path: Path) -> None:
    """`_people` reutiliza `Central.task_directory` sin cambiar el contrato."""
    cfg = make_central_config(tmp_path)
    cfg.ensure_dirs()
    users.init(cfg.db_path)
    _name(cfg, PLAYER, "Ana Jugadora")
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO users (steam64, name, first_seen, last_login, disabled) "
            "VALUES (?, 'Ana Jugadora', 1.0, 1.0, 0)",
            (PLAYER,),
        )
        conn.commit()
    finally:
        conn.close()
    _grant(cfg, PLAYER, "tasks.view")
    with central_client(cfg, principal(owner=True)) as client:
        created = client.post(
            "/api/servers/nexo-1/tasks",
            json={"title": "Arreglar mapa", "assignee": PLAYER},
            headers={"X-CSRF-Token": "central-csrf"},
        )
        assert created.status_code == 201, created.text
        listing = client.get("/api/servers/nexo-1/tasks").json()
        assert listing["tasks"][0]["assignee"]["name"] == "Ana Jugadora"
