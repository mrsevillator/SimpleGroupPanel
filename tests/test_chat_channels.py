"""Dos canales del chat: `admins` y `nexobot`, fase del bot (BRIEF §2 y §3).

- Enviar y listar por canal; canal ausente = `admins`, otro valor = 400.
- El bot ignora `admins` (aunque lo mencionen) y contesta en `nexobot` a
  cualquier mensaje de una persona, sin mención; su respuesta va a `nexobot`.
- `bot_phase`/`bot_tool` recorren `queued` → `thinking` → `tools` → `null`.
- Migración idempotente de una BD de un solo canal y de `chat_reads`.
- No leídos por canal y marcas de lectura por canal.
"""

from __future__ import annotations

import copy
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from sgpanel import audit, users
from sgpanel.auditmodel import Actor
from sgpanel.central.chat import (
    BOT_CHANNEL,
    BOT_ID,
    BOT_NAME,
    DEFAULT_CHANNEL,
    ChatStore,
    init_db,
)

from .central_helpers import (
    OTHER,
    OWNER,
    T0,
    central_client,
    make_central_config,
    post,
    principal,
    wait_until,
)


def _content(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _tool_call_reply(name: str = "list_servers") -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": name, "arguments": "{}"},
                        }
                    ],
                }
            }
        ]
    }


class FakeTransport:
    def __init__(self, replies: list[dict[str, Any]] | None = None) -> None:
        self.replies = list(replies or [])
        self.payloads: list[dict[str, Any]] = []

    def post(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        token: str = "",
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        self.payloads.append(copy.deepcopy(payload))
        if self.replies:
            return self.replies.pop(0)
        return _content("respuesta")


def _cfg(tmp_path: Path, **nexobot: Any):
    table: dict[str, Any] = {
        "enabled": True,
        "url": "http://127.0.0.1:9/v1/chat/completions",
        "model": "modelo-prueba",
        "timeout_seconds": 5,
    }
    table.update(nexobot)
    return make_central_config(tmp_path, central={"nexobot": table})


# -- canales ---------------------------------------------------------------


def test_send_and_list_per_channel(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        admins = post(client, "/api/chat/messages", {"text": "para admins"})
        assert admins.status_code == 200, admins.text
        assert admins.json()["message"]["channel"] == "admins"

        nexo = post(
            client, "/api/chat/messages", {"text": "para el bot", "channel": "nexobot"}
        )
        assert nexo.status_code == 200, nexo.text
        assert nexo.json()["message"]["channel"] == "nexobot"

        listing = client.get("/api/chat/messages").json()
        assert [item["text"] for item in listing["messages"]] == ["para admins"]
        assert listing["messages"][0]["channel"] == "admins"
        assert listing["bot_busy"] is False
        assert listing["bot_phase"] is None and listing["bot_tool"] is None

        explicit = client.get("/api/chat/messages", params={"channel": "admins"}).json()
        assert [item["text"] for item in explicit["messages"]] == ["para admins"]

        bot_list = client.get("/api/chat/messages", params={"channel": "nexobot"}).json()
        assert [item["text"] for item in bot_list["messages"]] == ["para el bot"]
        assert bot_list["messages"][0]["channel"] == "nexobot"

    rows = audit.query(cfg.db_path, action="chat_post")
    assert len(rows) == 2
    assert any("channel=nexobot" in str(row) for row in rows)
    assert any("channel=admins" in str(row) for row in rows)


def test_invalid_channel_is_400(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        for bad in ("otros", "", "ADMINS"):
            assert (
                client.get("/api/chat/messages", params={"channel": bad}).status_code == 400
            ), bad
            assert (
                post(client, "/api/chat/messages", {"text": "hola", "channel": bad}).status_code
                == 400
            ), bad
        assert (
            post(client, "/api/chat/messages", {"text": "hola", "channel": 1}).status_code == 400
        )
        assert (
            post(client, "/api/chat/read", {"last_id": 1, "channel": "otros"}).status_code
            == 400
        )
        # Nada de lo rechazado se guardó.
        assert client.get("/api/chat/messages").json()["messages"] == []


def test_bot_ignores_admins_and_answers_nexobot_without_mention(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        bot = central.nexobot
        transport = FakeTransport([_content("Aquí estoy.")])
        bot.transport = transport

        # En `admins` no responde aunque lo mencionen.
        sent = post(client, "/api/chat/messages", {"text": "@NexoBot hola"})
        assert sent.status_code == 200
        time.sleep(0.2)
        assert transport.payloads == []
        assert bot.busy is False
        assert (
            client.get("/api/chat/messages", params={"channel": BOT_CHANNEL}).json()["messages"]
            == []
        )

        # En `nexobot` responde a cualquier mensaje, sin mención.
        sent = post(
            client, "/api/chat/messages", {"text": "¿qué tal?", "channel": BOT_CHANNEL}
        )
        assert sent.status_code == 200
        assert wait_until(
            lambda: any(
                item["author"]["id"] == BOT_ID
                for item in client.get(
                    "/api/chat/messages", params={"channel": BOT_CHANNEL}
                ).json()["messages"]
            )
            and bot.busy is False,
            timeout=10,
        )
        nexo = client.get("/api/chat/messages", params={"channel": BOT_CHANNEL}).json()[
            "messages"
        ]
        reply = nexo[-1]
        assert reply["author"]["id"] == BOT_ID and reply["text"] == "Aquí estoy."
        assert reply["channel"] == BOT_CHANNEL
        # La respuesta del bot va a `nexobot`, nunca a `admins`.
        admins = client.get("/api/chat/messages").json()["messages"]
        assert all(item["author"]["id"] != BOT_ID for item in admins)

        # El contexto del bot usa solo el historial de `nexobot`.
        assert len(transport.payloads) == 1
        context = transport.payloads[0]["messages"]
        user = [item for item in context if item.get("role") == "user"][-1]["content"]
        assert "¿qué tal?" in user
        assert "@NexoBot hola" not in user


# -- fase del bot ----------------------------------------------------------


def test_bot_phase_goes_queued_thinking_tools_and_back_to_null(tmp_path: Path) -> None:
    class GatedTransport:
        def __init__(self) -> None:
            self.calls = 0
            self.entered = threading.Event()
            self.release = threading.Event()

        def post(self, url, payload, *, token="", timeout=120.0):
            self.calls += 1
            if self.calls == 1:
                self.entered.set()
                assert self.release.wait(10), "la petición no se desbloqueó"
                return _tool_call_reply("list_servers")
            return _content("Listo.")

    cfg = _cfg(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        bot = client.app.state.central.nexobot
        transport = GatedTransport()
        bot.transport = transport

        def listing() -> dict[str, Any]:
            return client.get(
                "/api/chat/messages", params={"channel": BOT_CHANNEL}
            ).json()

        # Con el hilo sin arrancar, el mensaje queda en cola.
        real_start = bot.start
        bot.start = lambda: None  # type: ignore[method-assign]
        assert (
            post(
                client,
                "/api/chat/messages",
                {"text": "hola", "channel": BOT_CHANNEL},
            ).status_code
            == 200
        )
        queued = listing()
        assert queued["bot_busy"] is True
        assert queued["bot_phase"] == "queued"
        assert queued["bot_tool"] is None

        # Arranca el hilo: espera al modelo → `thinking`.
        bot.start = real_start  # type: ignore[method-assign]
        real_start()
        assert wait_until(lambda: transport.entered.is_set(), timeout=10)
        thinking = listing()
        assert thinking["bot_phase"] == "thinking"
        assert thinking["bot_tool"] is None

        # Ejecuta una herramienta → `tools` con su nombre (nunca argumentos).
        tool_entered = threading.Event()
        tool_release = threading.Event()

        def slow_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
            tool_entered.set()
            assert tool_release.wait(10), "la herramienta no se desbloqueó"
            return {"servers": []}

        bot.run_tool = slow_tool  # type: ignore[method-assign]
        transport.release.set()
        assert wait_until(lambda: tool_entered.is_set(), timeout=10)
        tools = listing()
        assert tools["bot_phase"] == "tools"
        assert tools["bot_tool"] == "list_servers"

        tool_release.set()
        assert wait_until(lambda: listing()["bot_phase"] is None, timeout=10)
        done = listing()
        assert done["bot_busy"] is False
        assert done["bot_phase"] is None
        assert done["bot_tool"] is None
        assert done["messages"][-1]["author"]["id"] == BOT_ID
        assert done["messages"][-1]["text"] == "Listo."


# -- migración -------------------------------------------------------------


def test_migration_from_a_single_channel_db_is_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "central.db"
    audit.init_db(db)
    conn = audit.connect(db)
    try:
        # Esquema anterior a los canales.
        conn.executescript(
            """
            CREATE TABLE chat_messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                at          REAL NOT NULL,
                author      TEXT NOT NULL,
                author_name TEXT NOT NULL DEFAULT '',
                bot         INTEGER NOT NULL DEFAULT 0,
                text        TEXT NOT NULL,
                mentions    TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX idx_chat_messages_at ON chat_messages(at);
            CREATE TABLE chat_reads (
                steam64      TEXT PRIMARY KEY,
                last_read_id INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        rows = [
            (1.0, OWNER, "Ana", 0, "charla entre admins", "[]"),
            (2.0, OTHER, "Beto", 0, "@NexoBot esto es para el bot", '["nexobot"]'),
            (3.0, BOT_ID, BOT_NAME, 1, "respuesta del bot", "[]"),
            (4.0, OTHER, "Beto", 0, "otra charla", "[]"),
        ]
        conn.executemany(
            "INSERT INTO chat_messages (at, author, author_name, bot, text, mentions) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO chat_reads (steam64, last_read_id) VALUES (?, ?)", (OWNER, 2)
        )
        conn.commit()
    finally:
        conn.close()

    store = ChatStore(db)

    admins, _ = store.messages(channel=DEFAULT_CHANNEL)
    nexo, _ = store.messages(channel=BOT_CHANNEL)
    assert [item["text"] for item in admins] == ["charla entre admins", "otra charla"]
    assert [item["text"] for item in nexo] == [
        "@NexoBot esto es para el bot",
        "respuesta del bot",
    ]
    assert all(item["channel"] == "admins" for item in admins)
    assert all(item["channel"] == "nexobot" for item in nexo)
    assert [item["id"] for item in admins] == [1, 4]
    # La lectura antigua cuenta para `admins`; `nexobot` empieza sin leer.
    assert store.last_read_id(OWNER, "admins") == 2
    assert store.last_read_id(OWNER, "nexobot") == 0

    conn = audit.connect(db)
    try:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(chat_messages)")}
        assert "channel" in columns
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(chat_messages)")}
        assert "idx_chat_messages_channel" in indexes
        before = [
            (int(row["id"]), str(row["channel"]))
            for row in conn.execute("SELECT id, channel FROM chat_messages ORDER BY id")
        ]
        total_before = int(
            conn.execute("SELECT COUNT(*) AS total FROM chat_messages").fetchone()["total"]
        )
    finally:
        conn.close()

    # Segunda pasada (y tercera): no cambia nada.
    init_db(db)
    init_db(db)
    conn = audit.connect(db)
    try:
        after = [
            (int(row["id"]), str(row["channel"]))
            for row in conn.execute("SELECT id, channel FROM chat_messages ORDER BY id")
        ]
        total_after = int(
            conn.execute("SELECT COUNT(*) AS total FROM chat_messages").fetchone()["total"]
        )
        read_columns = {row["name"] for row in conn.execute("PRAGMA table_info(chat_reads)")}
    finally:
        conn.close()
    assert after == before
    assert total_after == total_before == 4
    # `chat_reads` conserva el esquema original; los demás canales van aparte.
    assert read_columns == {"steam64", "last_read_id"}
    assert ChatStore(db).last_read_id(OWNER, "admins") == 2


# -- vuelta atrás y esquema de R1 ------------------------------------------


def test_old_mark_read_sql_still_works_on_the_new_schema(tmp_path: Path) -> None:
    """El SQL exacto del `mark_read` anterior funciona tras volver atrás.

    Con el esquema de R1 (`PRIMARY KEY (steam64, channel)`) este mismo INSERT
    falla con «ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE
    constraint»; aquí debe funcionar y conservar la lectura de `admins`.
    """
    db = tmp_path / "central.db"
    store = ChatStore(db)
    assert store.mark_read(OWNER, 5, "admins") == 5
    assert store.mark_read(OWNER, 9, "nexobot") == 9
    assert store.last_read_id(OWNER, "admins") == 5
    assert store.last_read_id(OWNER, "nexobot") == 9

    conn = audit.connect(db)
    try:
        info = list(conn.execute("PRAGMA table_info(chat_reads)"))
        assert {row["name"] for row in info} == {"steam64", "last_read_id"}
        pk = [row["name"] for row in info if int(row["pk"] or 0) > 0]
        assert pk == ["steam64"]
    finally:
        conn.close()

    # SQL literal del `mark_read` antiguo (R1/BRIEF §3 → vuelta al código previo).
    old_sql = (
        "INSERT INTO chat_reads (steam64, last_read_id) VALUES (?, ?) "
        "ON CONFLICT(steam64) DO UPDATE SET "
        "last_read_id = MAX(chat_reads.last_read_id, excluded.last_read_id)"
    )
    conn = audit.connect(db)
    try:
        conn.execute(old_sql, (OWNER, 7))
        conn.execute(old_sql, (OWNER, 3))  # no retrocede
        conn.commit()
        row = conn.execute(
            "SELECT last_read_id FROM chat_reads WHERE steam64 = ?", (OWNER,)
        ).fetchone()
    finally:
        conn.close()
    assert int(row["last_read_id"]) == 7
    assert store.last_read_id(OWNER, "admins") == 7
    # La lectura de `nexobot` no se ha tocado.
    assert store.last_read_id(OWNER, "nexobot") == 9

    # Contra el esquema de R1 el mismo SQL sí revienta.
    r1 = sqlite3.connect(":memory:")
    try:
        r1.execute(
            "CREATE TABLE chat_reads (steam64 TEXT NOT NULL, "
            "channel TEXT NOT NULL DEFAULT 'admins', "
            "last_read_id INTEGER NOT NULL DEFAULT 0, "
            "PRIMARY KEY (steam64, channel))"
        )
        with pytest.raises(sqlite3.OperationalError):
            r1.execute(old_sql, (OWNER, 1))
    finally:
        r1.close()


def test_migration_from_r1_channel_reads_schema(tmp_path: Path) -> None:
    """Una BD que llegó a tener el `chat_reads` de R1 vuelve al esquema original."""
    db = tmp_path / "central.db"
    audit.init_db(db)
    conn = audit.connect(db)
    try:
        conn.executescript(
            """
            CREATE TABLE chat_messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                at          REAL NOT NULL,
                author      TEXT NOT NULL,
                author_name TEXT NOT NULL DEFAULT '',
                bot         INTEGER NOT NULL DEFAULT 0,
                text        TEXT NOT NULL,
                mentions    TEXT NOT NULL DEFAULT '[]',
                channel     TEXT NOT NULL DEFAULT 'admins'
            );
            CREATE INDEX idx_chat_messages_at ON chat_messages(at);
            CREATE INDEX idx_chat_messages_channel ON chat_messages(channel, id);
            CREATE TABLE chat_reads (
                steam64      TEXT NOT NULL,
                channel      TEXT NOT NULL DEFAULT 'admins',
                last_read_id INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (steam64, channel)
            );
            """
        )
        conn.executemany(
            "INSERT INTO chat_reads (steam64, channel, last_read_id) VALUES (?, ?, ?)",
            [
                (OWNER, "admins", 5),
                (OWNER, "nexobot", 9),
                (OTHER, "admins", 2),
                (OTHER, "nexobot", 7),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    store = ChatStore(db)
    assert store.last_read_id(OWNER, "admins") == 5
    assert store.last_read_id(OWNER, "nexobot") == 9
    assert store.last_read_id(OTHER, "admins") == 2
    assert store.last_read_id(OTHER, "nexobot") == 7

    conn = audit.connect(db)
    try:
        read_cols = {row["name"] for row in conn.execute("PRAGMA table_info(chat_reads)")}
        admins_rows = [
            (str(row["steam64"]), int(row["last_read_id"]))
            for row in conn.execute(
                "SELECT steam64, last_read_id FROM chat_reads ORDER BY steam64"
            )
        ]
        channel_rows = [
            (str(row["steam64"]), str(row["channel"]), int(row["last_read_id"]))
            for row in conn.execute(
                "SELECT steam64, channel, last_read_id FROM chat_channel_reads "
                "ORDER BY steam64, channel"
            )
        ]
        tables = {
            str(row["name"])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        conn.close()
    assert read_cols == {"steam64", "last_read_id"}
    assert sorted(admins_rows) == sorted([(OTHER, 2), (OWNER, 5)])
    assert sorted(channel_rows) == sorted(
        [(OTHER, "nexobot", 7), (OWNER, "nexobot", 9)]
    )
    assert "chat_reads_r1" not in tables

    # Segunda pasada: nada cambia y el SQL antiguo sigue funcionando.
    init_db(db)
    conn = audit.connect(db)
    try:
        again = [
            (str(row["steam64"]), int(row["last_read_id"]))
            for row in conn.execute(
                "SELECT steam64, last_read_id FROM chat_reads ORDER BY steam64"
            )
        ]
        conn.execute(
            "INSERT INTO chat_reads (steam64, last_read_id) VALUES (?, ?) "
            "ON CONFLICT(steam64) DO UPDATE SET "
            "last_read_id = MAX(chat_reads.last_read_id, excluded.last_read_id)",
            (OWNER, 6),
        )
        conn.commit()
    finally:
        conn.close()
    assert again == sorted(admins_rows)
    assert ChatStore(db).last_read_id(OWNER, "admins") == 6
    assert ChatStore(db).last_read_id(OWNER, "nexobot") == 9


# -- no leídos por canal ---------------------------------------------------


def test_unread_per_channel_and_read_marks_per_channel(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        chat = client.app.state.central.chat
        mine = post(client, "/api/chat/messages", {"text": "mío"}).json()["message"]
        plain = chat.add(author=OTHER, author_name="Beto", text="charla", channel="admins")
        mention = chat.add(
            author=OTHER,
            author_name="Beto",
            text="@Central revisa",
            mentions=[OWNER],
            channel="admins",
        )
        human_bot = chat.add(
            author=OTHER, author_name="Beto", text="pregunta al bot", channel="nexobot"
        )
        bot_reply = chat.add(
            author=BOT_ID,
            author_name=BOT_NAME,
            text="respuesta",
            bot=True,
            channel="nexobot",
        )

        unread = client.get("/api/chat/unread").json()
        assert unread["mentions"] == 1
        assert unread["unread"] == {"admins": 2, "nexobot": 2}
        assert unread["last_read_id"] == 0
        assert unread["latest_id"] == bot_reply["id"]

        # Marcar leído `nexobot` no toca `admins`.
        assert (
            post(
                client,
                "/api/chat/read",
                {"last_id": bot_reply["id"], "channel": "nexobot"},
            ).json()
            == {"ok": True}
        )
        after_nexo = client.get("/api/chat/unread").json()
        assert after_nexo["unread"] == {"admins": 2, "nexobot": 0}
        assert after_nexo["mentions"] == 1
        assert after_nexo["last_read_id"] == 0  # campo actual: canal admins

        # Marcar `admins` (sin canal = admins) limpia menciones y no leídos.
        assert post(client, "/api/chat/read", {"last_id": mention["id"]}).status_code == 200
        after_admins = client.get("/api/chat/unread").json()
        assert after_admins["unread"] == {"admins": 0, "nexobot": 0}
        assert after_admins["mentions"] == 0
        assert after_admins["last_read_id"] == mention["id"]
        assert mine["author"]["id"] == OWNER and plain["id"] < mention["id"]
        assert human_bot["channel"] == "nexobot"


def test_bot_only_messages_count_as_unread_for_other_accounts(tmp_path: Path) -> None:
    """Los mensajes propios no suman; los del bot en `nexobot` sí."""
    cfg = make_central_config(tmp_path)
    audit.init_db(cfg.db_path)
    users.init(cfg.db_path)
    users.record_login(cfg.db_path, OTHER, "Beto", T0)
    users.grant(
        cfg.db_path,
        OTHER,
        "chat.use",
        Actor(steam64=OWNER, session_id="", ip=""),
        T0,
        audit.writer,
        by_owner=True,
    )
    with central_client(cfg, principal(owner=True)) as owner:
        chat = owner.app.state.central.chat
        chat.add(author=OTHER, author_name="Beto", text="pregunta", channel="nexobot")
        chat.add(
            author=BOT_ID,
            author_name=BOT_NAME,
            text="respuesta",
            bot=True,
            channel="nexobot",
        )
        assert owner.get("/api/chat/unread").json()["unread"]["nexobot"] == 2

    with central_client(cfg, principal("chat.use", steam64=OTHER)) as beto:
        unread = beto.get("/api/chat/unread").json()
        # Beto escribió uno de los dos mensajes: solo le queda el del bot.
        assert unread["unread"] == {"admins": 0, "nexobot": 1}
