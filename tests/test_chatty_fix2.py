"""Regresiones de la ronda 2 de Chatty (REVIEW-R2, puntos 1-7 y 10-11).

Cada test falla con el código de la ronda 1 y pasa con el arreglo. Los dobles
vienen de `tests/chatty_helpers.py` y de `tests/test_chatty_presence.py`: ni
red, ni reloj real, ni nombres reales (Steam64 sintéticos).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet

from sgpanel import audit
from sgpanel.central import config as central_config
from sgpanel.central import nexobot as nexobot_mod
from sgpanel.central.chatty import ChattyStore
from sgpanel.central.chatty_capture import MAX_PENDING
from sgpanel.central.chatty_twitch import ChattyAccounts
from sgpanel.central.nexobot import CHATTY_RESULT_MAX_BYTES, NexoBot

from .central_helpers import (
    CSRF,
    OWNER,
    PLAYER,
    T0,
    central_client,
    make_central_config,
    post,
    principal,
)
from .chatty_helpers import Clock, FakeHttp, PausingHttp, names, privmsg
from .test_chatty_presence import _chatters, _connect, _helix_service


# -- 1. la rotación del token no reconecta IRC -------------------------------


def test_un_refresco_de_token_no_reconecta_irc_ni_pierde_mensajes(tmp_path: Path):
    http = FakeHttp()
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {
            "access_token": "access-2",
            "refresh_token": "refresh-2",
            "expires_in": 14400,
            "scope": "chat:read moderator:read:chatters user:read:moderated_channels",
        },
    )
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    _connect(service, clock)
    first = service._irc
    for line in names("canal_demo", ["ana"]):
        service.handle_line(line, clock())
    first.feed(privmsg("canal_demo", "ana", "m1", msg_id="1"),
               privmsg("canal_demo", "ana", "m2", msg_id="2"))
    service._irc_step(clock() + 1)          # lee m1 y m2
    first.feed(privmsg("canal_demo", "ana", "m3", msg_id="3"),
               privmsg("canal_demo", "ana", "m4", msg_id="4"))
    # El hilo de sondeo renueva el token de la cuenta: eso no cambia con qué
    # identidad está autenticado IRC, así que la conexión sigue viva.
    accounts.refresh_account(1, clock() + 2)
    service._irc_step(clock() + 3)          # lee m3 y m4 en el mismo socket
    first.feed(privmsg("canal_demo", "ana", "m5", msg_id="5"))
    service._irc_step(clock() + 4)
    service.flush(clock() + 5)
    texts = sorted(row["text"] for row in store.events(kinds=["message"])["events"])
    assert service._irc is first
    assert first.closed is False
    assert texts == ["m1", "m2", "m3", "m4", "m5"]


def test_al_reconectar_por_cambio_de_identidad_no_se_pierden_lineas(tmp_path: Path):
    """Antes de cerrar por una identidad nueva, se procesa lo que quedó en el socket."""
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/revoke", 200, {})
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    _connect(service, clock)
    first = service._irc
    for line in names("canal_demo", ["ana"]):
        service.handle_line(line, clock())
    first.feed(privmsg("canal_demo", "ana", "m1", msg_id="1"),
               privmsg("canal_demo", "ana", "m2", msg_id="2"))
    # Se borra la única cuenta: IRC pasa a anónimo (identidad nueva).
    assert accounts.delete_account(1) == [channel["id"]]
    service._irc_step(clock() + 1)          # drena y cierra
    service._irc_step(clock() + 2)          # reconecta
    second = service._irc
    assert second is not first and first.closed
    second.feed(privmsg("canal_demo", "ana", "m3", msg_id="3"))
    service._irc_step(clock() + 3)
    service.flush(clock() + 4)
    texts = sorted(row["text"] for row in store.events(kinds=["message"])["events"])
    assert texts == ["m1", "m2", "m3"]


# -- 2. el refresh token rotado no se pierde si SQLite falla ------------------


def _accounts(tmp_path: Path, http: FakeHttp):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    clock = Clock()
    store = ChattyStore(cfg.db_path, spec.chatty, clock=clock)
    accounts = ChattyAccounts(
        cfg.db_path,
        spec.chatty,
        store,
        env={
            "SGPANEL_TWITCH_CLIENT_ID": "cid",
            "SGPANEL_CHATTY_KEY": Fernet.generate_key().decode(),
        },
        http=http,
        clock=clock,
    )
    account_id = accounts._write_tokens(
        user_id="77",
        login="cuenta_bot",
        display_name="CuentaBot",
        scopes="chat:read",
        access="a1",
        refresh="r1",
        expires_at=clock() + 10,
        validated_at=clock(),
        now=clock(),
    )
    return accounts, clock, account_id


def _refresh_forms(http: FakeHttp) -> list[str]:
    return [
        str(form.get("refresh_token"))
        for form in http.forms()
        if form.get("grant_type") == "refresh_token"
    ]


def test_un_fallo_de_sqlite_inmediato_no_pierde_el_refresh_token_nuevo(tmp_path: Path):
    http = FakeHttp()
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {"access_token": "a2", "refresh_token": "r2", "expires_in": 14400, "scope": ["chat:read"]},
    )
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {"access_token": "a3", "refresh_token": "r3", "expires_in": 14400, "scope": ["chat:read"]},
    )
    accounts, clock, account_id = _accounts(tmp_path, http)
    original = accounts._store_refresh
    calls = {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return original(**kwargs)

    accounts._store_refresh = flaky
    first = accounts.refresh_account(account_id, clock())
    assert first is not None
    assert first["status"] == "ok"
    row = accounts.account_row(account_id)
    assert row is not None and row["status"] == "ok" and row["error"] == ""
    second = accounts.refresh_account(account_id, clock() + 1)
    assert second is not None
    # El segundo refresco viaja con el token nuevo (r2), no con el viejo (r1).
    assert _refresh_forms(http) == ["r1", "r2"]
    row = accounts.account_row(account_id)
    assert row is not None and row["status"] == "ok"
    assert accounts.box is not None
    assert accounts.box.decrypt(row["refresh_enc"]) == "r3"


def test_si_sqlite_sigue_caido_el_token_nuevo_queda_en_memoria_y_se_guarda(tmp_path: Path):
    http = FakeHttp()
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {"access_token": "a2", "refresh_token": "r2", "expires_in": 14400, "scope": ["chat:read"]},
    )
    accounts, clock, account_id = _accounts(tmp_path, http)
    original = accounts._store_refresh

    def broken(**_kwargs):
        raise sqlite3.OperationalError("database is locked")

    accounts._store_refresh = broken
    first = accounts.refresh_account(account_id, clock())
    # El par nuevo se conserva en memoria y la cuenta no se marca `invalid`.
    assert first is not None and first["status"] == "ok"
    row = accounts.account_row(account_id)
    assert row is not None and row["status"] == "ok" and row["error"] == ""
    # El siguiente intento escribe el par pendiente y no reenvía el viejo a Twitch.
    accounts._store_refresh = original
    second = accounts.refresh_account(account_id, clock() + 1)
    assert second is not None and second["status"] == "ok"
    assert _refresh_forms(http) == ["r1"]
    row = accounts.account_row(account_id)
    assert row is not None and row["status"] == "ok"
    assert accounts.box is not None
    assert accounts.box.decrypt(row["refresh_enc"]) == "r2"


# -- 3. el recorte de 32 KiB conserva la muerte y la coincidencia ------------


def _death(store, server_id, at, steam64, name, text):
    conn = audit.connect(store.db_path)
    try:
        payload = {"t": at, "category": "death", "steam64": steam64, "name": name, "text": text}
        conn.execute(
            "INSERT OR IGNORE INTO server_events (server_id, cursor, at, category, payload, received_at) "
            "VALUES (?, ?, ?, 'death', ?, ?)",
            (
                server_id,
                f"{steam64}:{at}",
                float(at),
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                float(at),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_el_recorte_conserva_la_muerte_y_la_coincidencia(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        cstore = central.chatty_store
        channel = cstore.add_channel(login="canal_demo", streamer_steam64=PLAYER, now=T0 - 100)
        for index in range(1000):
            login = f"espectador_{index:04d}"
            cstore.open_presence(channel["id"], login, at=T0 - 50, source="helix")
            cstore.touch_presence(channel["id"], login, at=T0 + 30, source="helix")
        cstore.open_presence(channel["id"], "tirador_ana", at=T0 - 50, source="helix")
        cstore.touch_presence(channel["id"], "tirador_ana", at=T0 + 30, source="helix")
        _death(central.store, "nexo-1", T0, PLAYER, "Pepe", 'Pepe murió. Asesinado por "Tirador_Ana" .')
        bot = central.nexobot
        bot._author = OWNER
        raw = bot.run_tool(
            "chatty_cross_deaths",
            {"since": str(int(T0 - 10)), "until": str(int(T0 + 60)), "steam64": PLAYER},
        )
        assert len(raw["deaths"]) == 1 and raw["truncated"] is False
        sent = NexoBot._trim_chatty_result("chatty_cross_deaths", raw)
        size = len(json.dumps(sent, ensure_ascii=False).encode("utf-8"))
        assert size <= CHATTY_RESULT_MAX_BYTES
        assert sent["truncated"] is True
        assert sent["deaths"], "la muerte no puede desaparecer del resultado"
        entry = sent["deaths"][0]
        assert entry["channels"], "el canal de la muerte no puede desaparecer"
        assert entry["channels"][0]["nick_matches"], "la coincidencia de nick no puede desaparecer"
        assert entry["channels"][0]["nick_matches"][0]["viewer_login"] == "tirador_ana"
        # Se recorta la lista anidada, no la muerte entera.
        assert len(entry["channels"][0]["present"]) < 1001
        # Y el objeto original no se muta.
        assert len(raw["deaths"][0]["channels"][0]["present"]) == 1001
        assert raw["truncated"] is False


# -- 4. viewers_at cuenta las presencias abiertas ----------------------------


def test_viewers_at_incluye_presencias_abiertas_sin_actividad(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    store = ChattyStore(cfg.db_path, spec.chatty, clock=Clock())
    channel = store.add_channel(login="canal_demo", now=T0 - 100)
    # JOIN antiguo y silencio: la presencia sigue abierta.
    store.open_presence(channel["id"], "mirona", at=T0 - 50, source="irc")
    # Presencia cerrada antes de la muerte: no cuenta.
    store.open_presence(channel["id"], "saliada", at=T0 - 50, source="irc")
    store.close_presence(channel["id"], "saliada", at=T0 - 40)
    # Presencia que aún no había empezado en `at`: tampoco.
    store.open_presence(channel["id"], "futura", at=T0 + 100, source="irc")
    assert [row["user_login"] for row in store.viewers_at(channel["id"], T0)] == ["mirona"]


# -- 5. la comprobación de moderador no asocia una cuenta borrada ------------


def _account_for_routes(accounts, now: float) -> int:
    return accounts._write_tokens(
        user_id="4242",
        login="cuenta_bot",
        display_name="CuentaBot",
        scopes="chat:read moderator:read:chatters user:read:moderated_channels",
        access="a1",
        refresh="r1",
        expires_at=now + 7200,
        validated_at=now,
        now=now,
    )


def _pausing_http() -> PausingHttp:
    http = PausingHttp()
    http.pause("/helix/moderation/channels")
    http.add("GET", "/helix/users", 200, {"data": [{"id": "999", "login": "canal_demo"}]})
    http.add(
        "GET",
        "/helix/moderation/channels",
        200,
        {"data": [{"broadcaster_id": "999"}], "pagination": {}},
    )
    http.add("POST", "id.twitch.tv/oauth2/revoke", 200, {})
    return http


def test_el_alta_con_una_cuenta_borrada_en_vuelo_devuelve_409(tmp_path: Path):
    http = _pausing_http()
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        accounts = central.chatty_accounts
        accounts.reconfigure(
            env={
                "SGPANEL_TWITCH_CLIENT_ID": "cid",
                "SGPANEL_CHATTY_KEY": Fernet.generate_key().decode(),
            },
            http=http,
        )
        account_id = _account_for_routes(accounts, central.chatty_store._now(None))
        out: dict = {}

        def add() -> None:
            out["resp"] = post(
                client, "/api/chatty/channels", {"login": "canal_demo", "account_id": account_id}
            )

        thread = threading.Thread(target=add)
        thread.start()
        assert http.wait_started(), "la ruta no llegó a Get Moderated Channels"
        assert accounts.delete_account(account_id) == []
        http.release()
        thread.join(10)
        assert out["resp"].status_code == 409
        assert central.chatty_store.channel_by_login("canal_demo") is None


def test_el_patch_con_una_cuenta_borrada_en_vuelo_devuelve_409(tmp_path: Path):
    http = _pausing_http()
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        accounts = central.chatty_accounts
        accounts.reconfigure(
            env={
                "SGPANEL_TWITCH_CLIENT_ID": "cid",
                "SGPANEL_CHATTY_KEY": Fernet.generate_key().decode(),
            },
            http=http,
        )
        now = central.chatty_store._now(None)
        account_id = _account_for_routes(accounts, now)
        channel = central.chatty_store.add_channel(login="canal_demo", now=now)
        out: dict = {}
        http.pause("/helix/moderation/channels")

        def patch() -> None:
            out["resp"] = client.patch(
                f"/api/chatty/channels/{channel['id']}",
                json={"account_id": account_id},
                headers={"X-CSRF-Token": CSRF},
                follow_redirects=False,
            )

        thread = threading.Thread(target=patch)
        thread.start()
        assert http.wait_started()
        accounts.delete_account(account_id)
        http.release()
        thread.join(10)
        assert out["resp"].status_code == 409
        row = central.chatty_store.channel_row(channel["id"])
        assert row is not None and row["account_id"] is None and row["account_role"] == ""


# -- 6. las presencias de Helix se cierran al bajar a IRC -------------------


def test_las_presencias_de_helix_se_cierran_tras_bajar_a_irc(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana", "bea"))
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    _connect(service, clock)
    assert service.poll_chatters(channel["id"], clock()) is True
    # Pierde el mod (403): el canal baja a IRC.
    http.routes = []
    http.add("GET", "/helix/chat/chatters", 403, {"message": "Forbidden"})
    service._rt(channel["id"])["last_chatters_poll"] = 0
    assert service.poll_chatters(channel["id"], clock() + 61) is False
    assert service.mode_of(channel["id"]) == "irc"
    # Reconexión de IRC y 353 nuevo: bea ya no está.
    service._schedule_reconnect(clock() + 70)
    service._next_connect = clock() + 70
    service._connect(clock() + 70)
    for line in names("canal_demo", ["ana"]):
        service.handle_line(line, clock() + 71)
    service._expire_unconfirmed(clock() + 70 + 3600)
    rows = {row["user_login"] for row in store.open_presence_rows(channel["id"])}
    assert rows == {"ana"}


# -- 7. Helix emite `join` al abrir una presencia ---------------------------


def test_helix_emite_join_al_abrir_presencia(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana"))
    service, store, accounts, clock, channel = _helix_service(tmp_path, http)
    assert service.poll_chatters(channel["id"], clock()) is True
    service.flush(clock() + 1)
    joins = store.events(kinds=["join"])["events"]
    assert [row["user"]["login"] for row in joins] == ["ana"]
    assert joins[0]["extra"].get("source") == "helix"
    # Una pasada más con la misma persona no repite el `join`.
    http.routes = []
    http.add("GET", "/helix/chat/chatters", 200, _chatters("ana"))
    service._rt(channel["id"])["last_chatters_poll"] = 0
    assert service.poll_chatters(channel["id"], clock() + 61) is True
    service.flush(clock() + 62)
    assert len(store.events(kinds=["join"])["events"]) == 1


# -- 10. `_requeue` es lineal ------------------------------------------------


def test_requeue_no_es_cuadratico_con_la_cola_llena(monkeypatch):
    import tempfile

    from .test_chatty_irc import _service as _irc_service

    with tempfile.TemporaryDirectory() as tmp:
        service, store, clock = _irc_service(Path(tmp))
        service._pending = [{"kind": "message", "n": index} for index in range(MAX_PENDING)]
        batch = [{"kind": "message", "n": -index} for index in range(5000)]
        start = time.perf_counter()
        dropped = service._requeue(batch)
        took = time.perf_counter() - start
        assert dropped == 5000
        assert len(service._pending) == MAX_PENDING
        assert took < 0.1, f"{took * 1000:.0f} ms con el lock tomado"


def test_requeue_descarta_antes_los_join_y_los_part(monkeypatch):
    from sgpanel.central import chatty_capture

    import tempfile

    from .test_chatty_irc import _service as _irc_service

    with tempfile.TemporaryDirectory() as tmp:
        service, store, clock = _irc_service(Path(tmp))
        monkeypatch.setattr(chatty_capture, "MAX_PENDING", 4)
        service._pending = [
            {"kind": "join", "n": 1},
            {"kind": "message", "n": 2},
            {"kind": "message", "n": 3},
            {"kind": "message", "n": 4},
        ]
        batch = [{"kind": "message", "n": 5}, {"kind": "part", "n": 6}]
        assert service._requeue(batch) == 2
        # Primero fuera el PART del lote y el JOIN viejo; los mensajes se quedan.
        assert [item["kind"] for item in service._pending] == ["message"] * 4


# -- 11. el gate falla cerrado ----------------------------------------------


def test_la_gate_deniega_si_falla_la_lectura_de_la_ficha(tmp_path: Path, monkeypatch):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        bot = central.nexobot
        bot._author = OWNER

        def boom(*_args, **_kwargs):
            raise RuntimeError("la BD de usuarios no responde")

        monkeypatch.setattr(nexobot_mod.users_mod, "get", boom)
        result = bot.run_tool("chatty_channels", {})
        assert "channels" not in result
        assert "error" in result
