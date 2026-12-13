"""Presencia por modo y degradaciones de Helix (tests 6-9 del plan base)."""

from __future__ import annotations

import random
from pathlib import Path

from cryptography.fernet import Fernet

from sgpanel.central import config as central_config
from sgpanel.central.chatty import ChattyStore
from sgpanel.central.chatty_capture import ChattyService
from sgpanel.central.chatty_twitch import ChattyAccounts

from .central_helpers import make_central_config
from .chatty_helpers import Clock, FakeHttp, FakeIrc, irc_factory, join, names, part, privmsg

CID = "abcdef0123456789"


def _service(tmp_path: Path, *, http: FakeHttp | None = None, with_account: bool = False):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    clock = Clock()
    store = ChattyStore(cfg.db_path, spec.chatty, clock=clock)
    env: dict[str, str] = {}
    if with_account:
        env = {
            "SGPANEL_TWITCH_CLIENT_ID": "cid",
            "SGPANEL_CHATTY_KEY": Fernet.generate_key().decode(),
        }
    accounts = ChattyAccounts(
        cfg.db_path, spec.chatty, store, env=env, http=http, clock=clock
    )
    instances: list[FakeIrc] = []
    service = ChattyService(
        cfg,
        spec,
        store,
        accounts,
        clock=clock,
        irc_factory=irc_factory(instances),
        rng=random.Random(7),
    )
    service._refresh_channels()
    return service, store, accounts, clock, instances


def _connect(service: ChattyService, clock: Clock):
    service._connect(clock())
    return service._irc


# -- 6. modo IRC -------------------------------------------------------------


def test_irc_join_abre_y_part_cierra(tmp_path: Path):
    service, store, _accounts, clock, instances = _service(tmp_path)
    channel = store.add_channel(login="canal_demo")
    service._refresh_channels()
    _connect(service, clock)
    service.handle_line(join("canal_demo", "ana"), clock())
    rows = store.open_presence_rows(channel["id"])
    assert [row["user_login"] for row in rows] == ["ana"]
    moment = clock() + 5
    service.handle_line(part("canal_demo", "ana"), moment)
    assert store.open_presence_rows(channel["id"]) == []


def test_353_abre_en_bloque(tmp_path: Path):
    service, store, _accounts, clock, instances = _service(tmp_path)
    channel = store.add_channel(login="canal_demo")
    service._refresh_channels()
    _connect(service, clock)
    for line in names("canal_demo", ["ana", "bea", "ceci"]):
        service.handle_line(line, clock())
    rows = sorted(row["user_login"] for row in store.open_presence_rows(channel["id"]))
    assert rows == ["ana", "bea", "ceci"]


def test_tras_reconectar_las_no_confirmadas_se_cierran_a_los_10_min(tmp_path: Path):
    service, store, _accounts, clock, instances = _service(tmp_path)
    channel = store.add_channel(login="canal_demo")
    service._refresh_channels()
    _connect(service, clock)
    for line in names("canal_demo", ["ana", "bea"]):
        service.handle_line(line, clock())
    # Cae la conexión: las dos presencias quedan pendientes de confirmar.
    service._schedule_reconnect(clock())
    service._next_connect = clock()
    _connect(service, clock)
    # El 353 nuevo solo trae a ana.
    for line in names("canal_demo", ["ana"]):
        service.handle_line(line, clock() + 1)
    moment = clock() + 2
    service._expire_unconfirmed(moment)
    assert sorted(row["user_login"] for row in store.open_presence_rows(channel["id"])) == [
        "ana",
        "bea",
    ]
    service._expire_unconfirmed(moment + 601)
    assert [row["user_login"] for row in store.open_presence_rows(channel["id"])] == ["ana"]


# -- 7. chat_only ------------------------------------------------------------


def test_sala_grande_pasa_a_chat_only_y_caduca_por_inactividad(tmp_path: Path):
    service, store, _accounts, clock, instances = _service(tmp_path)
    channel = store.add_channel(login="canal_demo")
    service._refresh_channels()
    _connect(service, clock)
    # Cinco minutos sin JOIN/PART y 20 cuentas que escriben sin estar en la lista.
    service._rt(channel["id"])["last_join_seen"] = clock() - 400
    moment = clock()
    for index in range(20):
        service.handle_line(
            privmsg("canal_demo", f"user{index:02d}", "hola"), moment + index * 0.01
        )
    service.flush(moment + 1)
    assert service.mode_of(channel["id"]) == "chat_only"
    body = store.events(channel_ids=[channel["id"]], kinds=["capture_degraded"])
    assert any(event["extra"].get("reason") == "room_too_big" for event in body["events"])
    # La caducidad por inactividad cierra la presencia a los `idle_expire_minutes`.
    service.poll_once(moment + 31 * 60)
    assert store.open_presence_rows(channel["id"]) == []


# -- 8. Helix ----------------------------------------------------------------


def _helix_service(tmp_path: Path, http: FakeHttp):
    service, store, accounts, clock, instances = _service(
        tmp_path, http=http, with_account=True
    )
    accounts._write_tokens(
        user_id="4242",
        login="cuenta_bot",
        display_name="CuentaBot",
        scopes="chat:read moderator:read:chatters user:read:moderated_channels",
        access="access-1",
        refresh="refresh-1",
        expires_at=clock() + 7200,
        validated_at=clock(),
        now=clock(),
    )
    channel = store.add_channel(
        login="canal_demo",
        broadcaster_id="999",
        account_id=1,
        account_role="moderator",
    )
    service._refresh_channels()
    return service, store, accounts, clock, channel


def _chatters(*logins: str, cursor: str = "") -> dict:
    return {
        "data": [
            {"user_id": str(index), "user_login": login, "user_name": login.title()}
            for index, login in enumerate(logins, start=1)
        ],
        "pagination": {"cursor": cursor},
    }


def test_helix_pagina_y_cierra_solo_tras_dos_ausencias(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana", cursor="page2"))
    http.add("GET", "/helix/chat/chatters", 200, _chatters("bea"))
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    assert service.mode_of(channel["id"]) == "helix"
    service.poll_chatters(channel["id"], clock())
    assert sorted(row["user_login"] for row in store.open_presence_rows(channel["id"])) == [
        "ana",
        "bea",
    ]
    # Segunda pasada: solo ana (primera ausencia de bea) -> bea sigue.
    http.routes = []
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana"))
    service._rt(channel["id"])["last_chatters_poll"] = 0
    service.poll_chatters(channel["id"], clock() + 61)
    assert sorted(row["user_login"] for row in store.open_presence_rows(channel["id"])) == [
        "ana",
        "bea",
    ]
    # Tercera pasada: bea falta otra vez -> se cierra.
    service._rt(channel["id"])["last_chatters_poll"] = 0
    service.poll_chatters(channel["id"], clock() + 122)
    assert [row["user_login"] for row in store.open_presence_rows(channel["id"])] == ["ana"]


def test_403_baja_a_irc_y_lo_registra(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/chat/chatters", 403, {"message": "Forbidden"})
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    assert service.poll_chatters(channel["id"], clock()) is False
    assert service.mode_of(channel["id"]) == "irc"
    channel_now = store.channel(channel["id"])
    assert channel_now is not None and channel_now["account"]["role"] == ""
    service.flush(clock())
    body = store.events(channel_ids=[channel["id"]], kinds=["capture_degraded"])
    assert any(event["extra"].get("reason") == "not_moderator" for event in body["events"])


def test_401_refresca_una_vez_y_reintenta(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/chat/chatters", 401, {"message": "Unauthorized"})
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana"))
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {
            "access_token": "access-2",
            "refresh_token": "refresh-2",
            "expires_in": 3600,
            "scope": "chat:read",
        },
    )
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    assert service.poll_chatters(channel["id"], clock()) is True
    assert [row["user_login"] for row in store.open_presence_rows(channel["id"])] == ["ana"]
    row = accounts.account_rows()[0]
    # El refresh token rota: se guarda el nuevo, cifrado.
    assert accounts.box is not None
    assert accounts.box.decrypt(row["refresh_enc"]) == "refresh-2"
    assert accounts.box.decrypt(row["access_enc"]) == "access-2"


def test_429_no_cierra_presencias(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana"))
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    service.poll_chatters(channel["id"], clock())
    http.routes = []
    http.add("GET", "/helix/chat/chatters", 429, {"message": "Too Many Requests"})
    service._rt(channel["id"])["last_chatters_poll"] = 0
    service.poll_chatters(channel["id"], clock() + 61)
    assert [row["user_login"] for row in store.open_presence_rows(channel["id"])] == ["ana"]


# -- 9. arranque tras un cierre sucio ---------------------------------------


def test_arranque_cierra_las_presencias_de_un_cierre_sucio(tmp_path: Path):
    service, store, _accounts, clock, instances = _service(tmp_path)
    channel = store.add_channel(login="canal_demo")
    service._refresh_channels()
    _connect(service, clock)
    for line in names("canal_demo", ["ana", "bea"]):
        service.handle_line(line, clock())
    # Reinicio: el servicio que arranca cierra lo que quedó abierto con `last_seen`.
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    fresh = ChattyService(
        cfg,
        spec,
        store,
        service.accounts,
        clock=clock,
        irc_factory=irc_factory([]),
        rng=random.Random(3),
    )
    assert fresh.store.close_dirty_on_startup() == 2
    rows = store.open_presence_rows(channel["id"])
    assert rows == []
