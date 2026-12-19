"""Cuentas de Twitch: device flow, cifrado y comprobación de moderador (§4.A)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from cryptography.fernet import Fernet

from sgpanel.central import config as central_config
from sgpanel.central.chatty import ChattyStore
from sgpanel.central.chatty_capture import VALIDATE_SECONDS
from sgpanel.central.chatty_twitch import CHATTY_KEY_FILE, ChattyAccounts, HttpResult

from .central_helpers import central_client, make_central_config, principal, post
from .chatty_helpers import Clock, FakeHttp, PausingHttp

DEVICE = {
    "device_code": "device-code-secreto",
    "user_code": "ABCD-1234",
    "verification_uri": "https://www.twitch.tv/activate",
    "interval": 5,
    "expires_in": 600,
}
TOKENS = {
    "access_token": "access-token-1",
    "refresh_token": "refresh-token-1",
    "expires_in": 14400,
    "scope": "moderator:read:chatters user:read:moderated_channels chat:read",
}
VALID = {
    "client_id": "cid",
    "login": "cuenta_bot",
    "scopes": ["moderator:read:chatters", "user:read:moderated_channels", "chat:read"],
    "user_id": "77",
    "expires_in": 14000,
}


def _accounts(tmp_path: Path, http: FakeHttp, key: str | None = None):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    clock = Clock()
    store = ChattyStore(cfg.db_path, spec.chatty, clock=clock)
    env = {
        "SGPANEL_TWITCH_CLIENT_ID": "cid",
        "SGPANEL_CHATTY_KEY": key or Fernet.generate_key().decode(),
    }
    accounts = ChattyAccounts(cfg.db_path, spec.chatty, store, env=env, http=http, clock=clock)
    return cfg, spec, store, accounts, clock


def _db_bytes(db_path: Path) -> bytes:
    out = b""
    for path in db_path.parent.glob(db_path.name + "*"):
        out += path.read_bytes()
    return out


def test_device_flow_pending_a_ok_sin_filtrar_el_device_code(tmp_path: Path):
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/device", 200, DEVICE)
    http.add("POST", "id.twitch.tv/oauth2/token", 400, {"message": "authorization_pending"})
    http.add("POST", "id.twitch.tv/oauth2/token", 200, TOKENS)
    http.add("GET", "id.twitch.tv/oauth2/validate", 200, VALID)
    cfg, spec, store, accounts, clock = _accounts(tmp_path, http)
    flow = accounts.start_flow(author="76561190000000001", now=clock())
    assert flow["user_code"] == "ABCD-1234"
    assert flow["verification_uri"] == "https://www.twitch.tv/activate"
    assert "device_code" not in flow
    assert "device-code-secreto" not in repr(flow)

    first = accounts.poll_flow(flow["flow_id"], author="76561190000000001", now=clock())
    assert first == {"status": "pending"}
    # Sin pasar el intervalo no se vuelve a sondear.
    again = accounts.poll_flow(flow["flow_id"], author="76561190000000001", now=clock() + 1)
    assert again == {"status": "pending"}
    assert len([call for call in http.calls if "oauth2/token" in call["url"]]) == 1

    clock.advance(6)
    done = accounts.poll_flow(flow["flow_id"], author="76561190000000001", now=clock())
    assert done["status"] == "ok"
    account = done["account"]
    assert account["login"] == "cuenta_bot"
    assert account["scopes"] == [
        "moderator:read:chatters",
        "user:read:moderated_channels",
        "chat:read",
    ]
    assert "access_enc" not in account and "refresh_enc" not in account
    assert "access-token-1" not in repr(done)

    # Los tokens están cifrados en la base: el texto plano no aparece en el fichero.
    raw = _db_bytes(cfg.db_path)
    assert b"access-token-1" not in raw
    assert b"refresh-token-1" not in raw
    assert b"device-code-secreto" not in raw
    row = accounts.account_rows()[0]
    assert accounts.box is not None
    assert accounts.box.decrypt(row["access_enc"]) == "access-token-1"
    assert accounts.box.decrypt(row["refresh_enc"]) == "refresh-token-1"
    # El flujo se borra al acabar.
    assert accounts.live_flows() == 0


def test_flow_ajeno_o_desconocido_da_none(tmp_path: Path):
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/device", 200, DEVICE)
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    flow = accounts.start_flow(author="76561190000000001", now=clock())
    assert accounts.poll_flow(flow["flow_id"], author="76561190000000002", now=clock()) is None
    assert accounts.poll_flow("no-existe", author="76561190000000001", now=clock()) is None


def test_flujo_caducado_y_denegado(tmp_path: Path):
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/device", 200, DEVICE)
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    flow = accounts.start_flow(author="autor", now=clock())
    expired = accounts.poll_flow(flow["flow_id"], author="autor", now=clock() + 601)
    assert expired == {"status": "expired"}

    http.routes = []
    http.add("POST", "id.twitch.tv/oauth2/device", 200, DEVICE)
    http.add("POST", "id.twitch.tv/oauth2/token", 400, {"message": "access_denied"})
    flow = accounts.start_flow(author="autor", now=clock())
    denied = accounts.poll_flow(flow["flow_id"], author="autor", now=clock())
    assert denied == {"status": "denied"}
    assert accounts.live_flows() == 0


def test_tope_de_cinco_flujos(tmp_path: Path):
    http = FakeHttp()
    for _ in range(6):
        http.add("POST", "id.twitch.tv/oauth2/device", 200, DEVICE)
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    for _ in range(5):
        accounts.start_flow(author="autor", now=clock())
    try:
        accounts.start_flow(author="autor", now=clock())
    except Exception as exc:  # TwitchError
        assert "flujos" in str(exc) or "flows" in str(exc)
    else:  # pragma: no cover - el tope tiene que saltar
        raise AssertionError("el sexto flujo no se rechazó")


def _stored_account(accounts: ChattyAccounts, clock: Clock, *, expires_in: float = 7200) -> int:
    return accounts._write_tokens(
        user_id="77",
        login="cuenta_bot",
        display_name="CuentaBot",
        scopes="moderator:read:chatters user:read:moderated_channels chat:read",
        access="access-viejo",
        refresh="refresh-viejo",
        expires_at=clock() + expires_in,
        validated_at=clock(),
        now=clock(),
    )


def test_el_refresco_rota_el_refresh_token_y_lo_persiste(tmp_path: Path):
    http = FakeHttp()
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {
            "access_token": "access-nuevo",
            "refresh_token": "refresh-nuevo",
            "expires_in": 14400,
            "scope": "chat:read",
        },
    )
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    _stored_account(accounts, clock, expires_in=10)
    row = accounts.account_rows()[0]
    token = accounts.access_token(row, clock())
    assert token == "access-nuevo"
    fresh = accounts.account_rows()[0]
    assert accounts.box is not None
    assert accounts.box.decrypt(fresh["refresh_enc"]) == "refresh-nuevo"
    # El body del refresco lleva el refresh token viejo, no el nuevo.
    form = http.forms()[0]
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "refresh-viejo"
    assert "client_secret" not in form


def test_401_en_el_refresco_deja_la_cuenta_invalida(tmp_path: Path):
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/token", 400, {"message": "Invalid refresh token"})
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    channel_store = ChattyStore(_cfg.db_path, _spec.chatty)
    channel_store.add_channel(
        login="canal_demo",
        account_id=_stored_account(accounts, clock, expires_in=10),
        account_role="moderator",
    )
    row = accounts.account_rows()[0]
    assert accounts.access_token(row, clock()) is None
    fresh = accounts.account_rows()[0]
    assert fresh["status"] == "invalid"
    assert accounts.capabilities()["live"] is False


def test_validacion_horaria_actualiza_validated_at(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "id.twitch.tv/oauth2/validate", 200, VALID)
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    _stored_account(accounts, clock)
    moment = clock() + 3600
    assert accounts.validate_all(moment) == 1
    row = accounts.account_rows()[0]
    assert row["validated_at"] == moment
    assert row["expires_at"] == moment + 14000
    assert row["status"] == "ok"


def _channel_probe(account_id: int) -> dict:
    return {
        "id": 1,
        "login": "canal_demo",
        "broadcaster_id": "",
        "account": {"id": account_id, "login": "cuenta_bot", "role": ""},
    }


def test_comprobacion_de_moderador_broadcaster(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/users", 200, {"data": [{"id": "77", "login": "canal_demo"}]})
    cfg, spec, store, accounts, clock = _accounts(tmp_path, http)
    account_id = _stored_account(accounts, clock)
    channel = store.add_channel(login="canal_demo", account_id=account_id, account_role="")
    role, broadcaster = accounts.channel_role(channel, now=clock())
    assert (role, broadcaster) == ("broadcaster", "77")
    assert (store.channel(channel["id"]) or {}).get("account") is not None


def test_comprobacion_de_moderador_pagina(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/users", 200, {"data": [{"id": "999", "login": "canal_demo"}]})
    http.add(
        "GET",
        "/helix/moderation/channels",
        200,
        {"data": [{"broadcaster_id": "111"}], "pagination": {"cursor": "p2"}},
    )
    http.add(
        "GET",
        "/helix/moderation/channels",
        200,
        {"data": [{"broadcaster_id": "999"}], "pagination": {}},
    )
    cfg, spec, store, accounts, clock = _accounts(tmp_path, http)
    account_id = _stored_account(accounts, clock)
    channel = store.add_channel(login="canal_demo", account_id=account_id, account_role="")
    role, broadcaster = accounts.channel_role(channel, now=clock())
    assert (role, broadcaster) == ("moderator", "999")
    urls = [url for url in http.urls() if "/moderation/channels" in url]
    assert len(urls) == 2 and "after=p2" in urls[1]


def test_comprobacion_de_moderador_que_no_lo_es(tmp_path: Path):
    http = FakeHttp()
    http.add("GET", "/helix/users", 200, {"data": [{"id": "999", "login": "canal_demo"}]})
    http.add(
        "GET", "/helix/moderation/channels", 200, {"data": [{"broadcaster_id": "111"}], "pagination": {}}
    )
    cfg, spec, store, accounts, clock = _accounts(tmp_path, http)
    account_id = _stored_account(accounts, clock)
    channel = store.add_channel(login="canal_demo", account_id=account_id, account_role="")
    role, broadcaster = accounts.channel_role(channel, now=clock())
    assert (role, broadcaster) == ("", "999")


def test_borrar_cuenta_revoca_y_desasocia_sus_canales(tmp_path: Path):
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/revoke", 200, {})
    cfg, spec, store, accounts, clock = _accounts(tmp_path, http)
    account_id = _stored_account(accounts, clock)
    channel = store.add_channel(
        login="canal_demo", account_id=account_id, account_role="moderator"
    )
    channels = accounts.delete_account(account_id, now=clock())
    assert channels == [channel["id"]]
    assert accounts.account_rows() == []
    fresh = store.channel(channel["id"])
    assert fresh is not None and fresh["account"] is None
    assert fresh["status"]["mode"] == "irc"
    assert any("oauth2/revoke" in url for url in http.urls())


def test_un_refresco_que_acaba_tras_el_borrado_no_recrea_la_cuenta(tmp_path: Path):
    """Un refresco en vuelo termina después del borrado y la cuenta no reaparece."""
    http = PausingHttp()
    http.pause("id.twitch.tv/oauth2/token")
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {
            "access_token": "access-tras-borrado",
            "refresh_token": "refresh-tras-borrado",
            "expires_in": 14400,
            "scope": "chat:read",
        },
    )
    http.add("POST", "id.twitch.tv/oauth2/revoke", 200, {})
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    account_id = _stored_account(accounts, clock, expires_in=10)
    result: dict[str, object] = {}

    def refresh() -> None:
        result["row"] = accounts.refresh_account(account_id, clock())

    def remove() -> None:
        result["channels"] = accounts.delete_account(account_id, now=clock())

    thread = threading.Thread(target=refresh)
    thread.start()
    assert http.wait_started(), "el refresco no llegó a pedir el token"
    # El borrado corre mientras el refresco espera a Twitch: con el lock por
    # cuenta termina después; sin él, borra la fila y deja que el refresco la
    # recree con el upsert por `user_id`.
    deleter = threading.Thread(target=remove)
    deleter.start()
    deleter.join(0.5)
    http.release()
    thread.join(5)
    deleter.join(5)
    assert not thread.is_alive() and not deleter.is_alive()
    # La escritura del refresco va con `WHERE id`: no hay upsert que resucite
    # una fila borrada.
    assert accounts.account_rows() == []
    assert accounts.accounts() == []
    assert result.get("channels") == []


def test_un_400_tardio_no_invalida_una_fila_ya_renovada(tmp_path: Path):
    """La credencial con la que empezó el refresco manda: si cambió, no se escribe."""
    http = FakeHttp()
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {
            "access_token": "access-nuevo",
            "refresh_token": "refresh-nuevo",
            "expires_in": 14400,
            "scope": "chat:read",
        },
    )
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    _stored_account(accounts, clock, expires_in=10)
    stale = accounts.account_rows()[0]
    fresh = accounts.refresh_account(int(stale["id"]), clock())
    assert fresh is not None
    # Un refresco que llega con la fila vieja no pide otro token: el de la fila
    # renovada sigue vigente.
    again = accounts._refresh_row(stale, clock() + 1)
    assert again is not None and again["status"] == "ok"
    assert len(http.urls()) == 1
    # Y el 400 tardío de ese refresco viejo no invalida la fila ya renovada.
    accounts._mark_invalid(
        int(stale["id"]), "el refresh token ya no vale", refresh_enc=stale["refresh_enc"]
    )
    row = accounts.account_rows()[0]
    assert row["status"] == "ok"
    assert accounts.box is not None
    assert accounts.box.decrypt(row["refresh_enc"]) == "refresh-nuevo"
    assert accounts.capabilities()["live"] is True
    # Control: con la credencial actual sí marca inválida.
    accounts._mark_invalid(int(row["id"]), "el refresh token ya no vale", refresh_enc=row["refresh_enc"])
    assert accounts.account_rows()[0]["status"] == "invalid"


def test_el_refresco_guarda_los_scopes_aunque_lleguen_en_array(tmp_path: Path):
    """`scope` como array se normaliza al mismo formato que la validación."""
    http = FakeHttp()
    http.add(
        "POST",
        "id.twitch.tv/oauth2/token",
        200,
        {
            "access_token": "access-nuevo",
            "refresh_token": "refresh-nuevo",
            "expires_in": 14400,
            "scope": [
                "moderator:read:chatters",
                "user:read:moderated_channels",
                "chat:read",
            ],
        },
    )
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, http)
    _stored_account(accounts, clock, expires_in=10)
    assert accounts.access_token(accounts.account_rows()[0], clock()) == "access-nuevo"
    row = accounts.account_rows()[0]
    assert row["scopes"] == (
        "moderator:read:chatters user:read:moderated_channels chat:read"
    )
    capabilities = accounts.capabilities()
    assert capabilities["irc_auth"] is True
    assert capabilities["helix_chatters"] is True


# -- las rutas de cuentas ----------------------------------------------------


def test_ruta_device_sin_clave_da_503_y_solo_nombra_la_variable(tmp_path: Path):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    with central_client(cfg, principal(owner=True)) as client:
        client.app.state.central.chatty_accounts.reconfigure(
            env={"SGPANEL_TWITCH_CLIENT_ID": "cid", "SGPANEL_CHATTY_KEY": "no-es-una-clave"}
        )
        response = post(client, "/api/chatty/accounts/device", {})
        assert response.status_code == 503
        assert "SGPANEL_CHATTY_KEY" in response.json()["error"]
        assert "no-es-una-clave" not in response.text
        accounts = client.get("/api/chatty/accounts").json()
        assert accounts["accounts"] == []
        assert accounts["capabilities"]["accounts"] is False


def test_ruta_device_completa_con_fake_http(tmp_path: Path):
    http = FakeHttp()
    http.add("POST", "id.twitch.tv/oauth2/device", 200, DEVICE)
    http.add("POST", "id.twitch.tv/oauth2/token", 200, TOKENS)
    http.add("GET", "id.twitch.tv/oauth2/validate", 200, VALID)
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    key = Fernet.generate_key().decode()
    with central_client(cfg, principal(owner=True)) as client:
        central = client.app.state.central
        central.chatty_accounts.reconfigure(
            env={"SGPANEL_TWITCH_CLIENT_ID": "cid", "SGPANEL_CHATTY_KEY": key},
            http=http,
        )
        created = post(client, "/api/chatty/accounts/device", {})
        assert created.status_code == 201, created.text
        body = created.json()
        assert set(body) == {"flow_id", "user_code", "verification_uri", "expires_in", "interval"}
        assert "device_code" not in body
        # El canje va por POST con CSRF: el sondeo que termina bien escribe.
        status = post(client, f"/api/chatty/accounts/device/{body['flow_id']}", {})
        assert status.status_code == 200 and status.json()["status"] == "ok"
        # Sin CSRF no canjea ni persiste la cuenta.
        assert client.post(f"/api/chatty/accounts/device/{body['flow_id']}").status_code in (403, 405)
        # Y el GET ya no existe para esa ruta.
        assert client.get(f"/api/chatty/accounts/device/{body['flow_id']}").status_code == 405
        accounts = client.get("/api/chatty/accounts").json()
        assert [item["login"] for item in accounts["accounts"]] == ["cuenta_bot"]
        text = repr(accounts)
        assert "access-token-1" not in text and "refresh-token-1" not in text
        removed = client.delete(
            f"/api/chatty/accounts/{accounts['accounts'][0]['id']}",
            headers={"X-CSRF-Token": "central-csrf"},
        )
        assert removed.status_code == 200 and removed.json() == {"ok": True}


class StrictTwitch:
    """Twitch de mentira con las reglas de un cliente público.

    Según la documentación de Twitch (leída el 2026-12-19), el refresh token de
    un cliente público es de un solo uso y caduca a los 30 días de generarse, y
    el token de acceso dura 4 horas. Aquí un refresh token ya usado o con más de
    30 días da 400, y un token de acceso caducado da 401 al validarlo.
    """

    REFRESH_LIFE = 30 * 86400.0
    ACCESS_LIFE = 4 * 3600.0

    def __init__(self) -> None:
        self.clock: Clock | None = None
        self.live_refresh: dict[str, float] = {}
        self.access_expiry: dict[str, float] = {}
        self.issued = 0
        self.rejected = 0

    def issue(self) -> tuple[str, str]:
        assert self.clock is not None
        self.issued += 1
        now = self.clock()
        access, refresh = f"access-{self.issued}", f"refresh-{self.issued}"
        self.access_expiry[access] = now + self.ACCESS_LIFE
        self.live_refresh[refresh] = now
        return access, refresh

    @staticmethod
    def _reply(status: int, body: dict) -> HttpResult:
        return HttpResult(status=status, body=json.dumps(body).encode("utf-8"), headers={})

    def request(self, method, url, *, headers=None, form=None, timeout=20.0) -> HttpResult:
        assert self.clock is not None
        now = self.clock()
        if method == "POST" and "oauth2/token" in url:
            born = self.live_refresh.pop(str((form or {}).get("refresh_token") or ""), None)
            if born is None or now - born > self.REFRESH_LIFE:
                self.rejected += 1
                return self._reply(400, {"status": 400, "message": "Invalid refresh token"})
            access, refresh = self.issue()
            return self._reply(
                200,
                {
                    "access_token": access,
                    "refresh_token": refresh,
                    "expires_in": int(self.ACCESS_LIFE),
                    "scope": VALID["scopes"],
                    "token_type": "bearer",
                },
            )
        if method == "GET" and "oauth2/validate" in url:
            token = str((headers or {}).get("Authorization") or "").removeprefix("OAuth ")
            expiry = self.access_expiry.get(token)
            if expiry is None or expiry <= now:
                return self._reply(401, {"status": 401, "message": "invalid access token"})
            return self._reply(200, {**VALID, "expires_in": int(expiry - now)})
        return self._reply(404, {"message": "no route"})


def test_una_cuenta_sigue_viva_mas_de_30_dias_con_la_validacion_horaria(tmp_path: Path):
    """La validación de cada hora renueva el token antes de que caduque y guarda el
    refresh token nuevo: pasados 35 días la cuenta sigue sin pasar a «Caducada»."""
    twitch = StrictTwitch()
    _cfg, _spec, _store, accounts, clock = _accounts(tmp_path, twitch)
    twitch.clock = clock
    access, refresh = twitch.issue()
    accounts._write_tokens(
        user_id="77",
        login="cuenta_bot",
        display_name="CuentaBot",
        scopes="moderator:read:chatters user:read:moderated_channels chat:read",
        access=access,
        refresh=refresh,
        expires_at=clock() + StrictTwitch.ACCESS_LIFE,
        validated_at=clock(),
        now=clock(),
    )
    start = clock()
    while clock() - start < 35 * 86400.0:
        clock.advance(VALIDATE_SECONDS)
        assert accounts.validate_all(clock()) == 1, (clock() - start) / 86400.0
    row = accounts.account_rows()[0]
    assert row["status"] == "ok"
    assert twitch.rejected == 0
    # Un refresco cada 4 horas: más de 200 en 35 días, cada uno con un token nuevo.
    assert twitch.issued > 200
    assert accounts.box is not None
    assert accounts.box.decrypt(row["refresh_enc"]) == f"refresh-{twitch.issued}"


def test_las_cuentas_siguen_tras_reiniciar_el_central(tmp_path: Path):
    """Sin `SGPANEL_CHATTY_KEY` la clave se genera una sola vez en `chatty.key`,
    junto a la base: el central reiniciado la reutiliza y las cuentas siguen."""
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    clock = Clock()
    env = {"SGPANEL_TWITCH_CLIENT_ID": "cid"}

    def boot() -> ChattyAccounts:
        store = ChattyStore(cfg.db_path, spec.chatty, clock=clock)
        return ChattyAccounts(
            cfg.db_path, spec.chatty, store, env=env, http=FakeHttp(), clock=clock
        )

    first = boot()
    _stored_account(first, clock)
    key_file = Path(cfg.db_path).parent / CHATTY_KEY_FILE
    assert key_file.is_file()
    key = key_file.read_bytes()

    again = boot()
    assert key_file.read_bytes() == key  # no se genera otra clave
    row = again.account_rows()[0]
    assert row["status"] == "ok"
    assert again.access_token(row, clock()) == "access-viejo"
