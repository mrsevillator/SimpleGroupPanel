"""Herramientas de Chatty en NexoBot: publicación y gate por permiso (25-26)."""

from __future__ import annotations

import json
from pathlib import Path

from sgpanel import audit
from sgpanel.central import nexobot as nexobot_mod
from sgpanel.central.nexobot import CHATTY_RESULT_MAX_BYTES, CHATTY_TOOLS, tools_for

from .central_helpers import (
    OTHER,
    OWNER,
    PLAYER,
    T0,
    central_client,
    make_central_config,
    principal,
)
from .chatty_helpers import Clock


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


def test_las_herramientas_solo_se_publican_con_chatty_activo(tmp_path: Path):
    base = {item["function"]["name"] for item in tools_for(False)}
    with_chatty = {item["function"]["name"] for item in tools_for(True)}
    assert not any(name.startswith("chatty_") for name in base)
    assert {
        "chatty_channels",
        "chatty_present",
        "chatty_search",
        "chatty_player_watch",
        "chatty_present_at",
        "chatty_cross_deaths",
    } <= with_chatty
    assert len(with_chatty) == len(base) + len(CHATTY_TOOLS)
    # Con `[central.chatty] enabled = false` el bot ni siquiera las conoce.
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": False}})
    with central_client(cfg, principal(owner=True)) as client:
        assert client.app.state.central.nexobot.chatty_enabled is False
    cfg_on = make_central_config(tmp_path / "on", central={"chatty": {"enabled": True}})
    with central_client(cfg_on, principal(owner=True)) as client:
        assert client.app.state.central.nexobot.chatty_enabled is True


def test_run_tool_sin_chatty_view_del_autor_da_error(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        bot = client.app.state.central.nexobot
        bot._author = PLAYER
        for name, args in (
            ("chatty_channels", {}),
            ("chatty_present", {"channel": "canal_demo"}),
            ("chatty_search", {}),
            ("chatty_cross_deaths", {"since": "1", "until": "2"}),
        ):
            result = bot.run_tool(name, args)
            assert "error" in result
            assert "chatty.view" in result["error"]


def test_con_permiso_devuelve_datos_y_el_autor_del_bot_no_vale(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    clock = Clock(T0)
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        central = client.app.state.central
        channel = central.chatty_store.add_channel(login="canal_demo")
        central.chatty_store.add_events(
            [
                {
                    "channel_id": channel["id"],
                    "at": clock(),
                    "kind": "message",
                    "user_login": "sniperjoe",
                    "user_name": "SniperJoe",
                    "text": "hola",
                    "source": "irc",
                    "dedup": "irc:1",
                }
            ]
        )
        central.chatty_store.open_presence(channel["id"], "sniperjoe", at=clock())
        bot = central.nexobot
        # El dueño lo tiene implícito.
        bot._author = OWNER
        channels = bot.run_tool("chatty_channels", {})
        assert channels["approximate"] is True
        assert channels["channels"][0]["login"] == "canal_demo"
        present = bot.run_tool("chatty_present", {"channel": "canal_demo"})
        assert present["total"] == 1 and present["approximate"] is True
        found = bot.run_tool("chatty_search", {"channel": "canal_demo", "q": "hola"})
        assert found["matched"] == 1
        assert found["events"][0]["user"] == "sniperjoe"
        at = bot.run_tool(
            "chatty_present_at", {"channel": "canal_demo", "at": str(int(clock()))}
        )
        assert at["approximate"] is True and at["total"] == 1
        # El propio bot no tiene permisos: una mención suya no abre la puerta.
        bot._author = nexobot_mod.BOT_ID
        assert "error" in bot.run_tool("chatty_channels", {})
        # Sin autor conocido tampoco.
        bot._author = ""
        assert "error" in bot.run_tool("chatty_channels", {})


def test_chatty_view_solo_no_basta_para_cross_deaths(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        _grant(cfg, OTHER, "chatty.view")
        bot = central.nexobot
        bot._author = OTHER
        # Con `chatty.view` concedido, las herramientas de lectura funcionan.
        assert "channels" in bot.run_tool("chatty_channels", {})
        result = bot.run_tool("chatty_cross_deaths", {"since": "1800000000", "until": "1800000100"})
        assert "map.view" in result["error"]
        # Con el dueño, el cruce se ejecuta (sin datos devuelve lista vacía).
        bot._author = OWNER
        ok = bot.run_tool(
            "chatty_cross_deaths",
            {"since": "1800000000", "until": "1800000100", "steam64": PLAYER},
        )
        assert ok["deaths"] == []


def test_player_watch_por_steam64(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    clock = Clock(T0)
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        central = client.app.state.central
        channel = central.chatty_store.add_channel(login="canal_demo")
        central.chatty_store.upsert_match(
            channel_id=channel["id"],
            steam64=PLAYER,
            viewer_login="sniperjoe",
            player_name="Sn1per Joe",
            name_source="steam_current",
            score=1.0,
            at=clock(),
        )
        central.chatty_store.open_presence(channel["id"], "sniperjoe", at=clock())
        bot = central.nexobot
        bot._author = OWNER
        result = bot.run_tool("chatty_player_watch", {"steam64": PLAYER, "hours": 24})
        assert result["steam64s"] == [PLAYER]
        assert result["matches"][0]["present_now"] is True
        assert bot.run_tool("chatty_player_watch", {"steam64": "123"})["error"] == "steam64 inválido"


def test_el_resultado_se_recorta_a_32_kib(tmp_path: Path):
    events = [
        {
            "at": T0 + index,
            "channel": "canal_demo",
            "kind": "message",
            "user": "ana",
            "name": "Ana",
            "text": "x" * 300,
        }
        for index in range(500)
    ]
    result = {"events": events, "matched": 500, "kinds": {"message": 500}}
    trimmed = nexobot_mod.NexoBot._trim_chatty_result("chatty_search", result)
    assert trimmed["truncated"] is True
    assert len(trimmed["events"]) < 500
    size = len(json.dumps(trimmed, ensure_ascii=False).encode("utf-8"))
    assert size <= CHATTY_RESULT_MAX_BYTES
    # Las herramientas que no son de Chatty no se tocan.
    other = {"events": events}
    assert nexobot_mod.NexoBot._trim_chatty_result("list_servers", other) is other


def test_la_herramienta_nunca_devuelve_tokens(tmp_path: Path):
    from cryptography.fernet import Fernet

    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        central.chatty_accounts.reconfigure(
            env={
                "SGPANEL_TWITCH_CLIENT_ID": "cid",
                "SGPANEL_CHATTY_KEY": Fernet.generate_key().decode(),
            }
        )
        central.chatty_accounts._write_tokens(
            user_id="77",
            login="cuenta_bot",
            display_name="CuentaBot",
            scopes="chat:read",
            access="access-token-secreto",
            refresh="refresh-token-secreto",
            expires_at=T0 + 3600,
            validated_at=T0,
            now=T0,
        )
        bot = central.nexobot
        bot._author = OWNER
        text = json.dumps(bot.run_tool("chatty_channels", {}), ensure_ascii=False)
        assert "access-token-secreto" not in text
        assert "refresh-token-secreto" not in text
