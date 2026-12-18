"""Baneos de CFTools con `object_id` y cruce con los jugadores de la foto.

Medido el 18-12-2026: `GET /v1/banlist/{id}/bans` solo responde con el
`object_id` (24 hex); con el UUID del grant contesta 500 `unexpected-error`.
El cliente traduce el UUID una vez con `GET /v1/@app/grants` (cacheado para
toda la vida del proceso) y recuerda 60 s un grant ausente.

Todo va contra `tests/cftools_fake.py`: ningún test habla con la API real.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from typing import Any

import pytest
from starlette.testclient import TestClient

from sgpanel.central import config as central_config
from sgpanel.central.cftools import (
    DETAIL_NO_BANLIST_GRANT,
    DETAIL_WAIT,
    CftoolsClient,
    CftoolsError,
    ban_row,
)
from sgpanel.central.config import CftoolsConfig
from sgpanel.config import ConfigError

from .central_helpers import (
    OTHER,
    PLAYER,
    bearer,
    central_client,
    make_central_config,
    online_player,
    principal,
    snapshot_payload,
)
from .cftools_fake import (
    BAN_ACTIVE,
    BAN_EXPIRED,
    BAN_INACTIVE,
    BANLIST_OBJECT,
    BANLIST_UUID,
    CID,
    CID_OTHER,
    CREATED,
    ban_entry,
    fake_cftools,
)
from .test_central_cftools_api import ENV, SID, _ticker, cftools_app

BANS_ONLINE = "/api/servers/nexo-1/cftools/bans-online"
CLEAN_STEAM = "76561190000000004"
UNKNOWN_STEAM = "76561190000000005"
CID_CLEAN = "bbbbbbbbbbbbbbbbbbbbbbbb"
GRANTS = "/v1/@app/grants"
BANS_GET = f"/v1/banlist/{BANLIST_OBJECT}/bans"


def _cfg(
    tmp_path: Path,
    *,
    banlist: bool = True,
    banlist_id: str = BANLIST_UUID,
    enabled: bool = True,
):
    table: dict[str, Any] = {"enabled": enabled}
    if banlist:
        table["banlist_id"] = banlist_id
    return make_central_config(
        tmp_path,
        servers=[
            {
                "id": "nexo-1",
                "name": "Nexo Chernarus",
                "map": "chernarusplus",
                "cftools_server_api_id": SID,
            },
            {"id": "nexo-2", "name": "Nexo Livonia", "map": "livonia"},
        ],
        central={"cftools": table, "command_wait_seconds": 5},
    )


def _client(fake: Any, banlist_id: str, *, clock: Any = None) -> CftoolsClient:
    return CftoolsClient(
        CftoolsConfig(enabled=True, banlist_id=banlist_id),
        base_url=fake.url,
        env=ENV,
        clock=clock,
    )


def _send(client: TestClient, **kwargs: Any):
    response = client.post(
        "/agent/v1/snapshot",
        json=snapshot_payload("nexo-1", **kwargs),
        headers=bearer("tok-machine-a"),
    )
    assert response.status_code == 200, response.text
    return response


# -- resolución UUID -> object_id -------------------------------------------


def test_uuid_is_translated_once_through_grants_and_all_bans_use_object_id():
    """Dos listas y las escrituras comparten la traducción: una sola llamada a grants."""
    now = [1000.0]
    with fake_cftools() as fake:
        fake.bans = [ban_entry("ban1", CID, reason="trampas", expires_at=None)]
        client = _client(fake, BANLIST_UUID, clock=_ticker(now))
        first, _ = client.list_bans(BANLIST_UUID)
        second, _ = client.list_bans(BANLIST_UUID)
        client.add_ban(BANLIST_UUID, CID_OTHER, None, "otro")
        client.remove_ban(BANLIST_UUID, "ban1")
        snapshot = client.list_all_bans(BANLIST_UUID)

    assert [row["ban_id"] for row in first] == ["ban1"]
    assert [row["ban_id"] for row in second] == ["ban1"]
    assert snapshot.detail is None
    assert len(fake.calls_to("GET", GRANTS)) == 1
    assert all(BANLIST_UUID not in call["path"] for call in fake.calls)
    assert len(fake.calls_to("GET", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 3
    assert len(fake.calls_to("POST", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 1
    assert len(fake.calls_to("DELETE", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 1


def test_object_id_is_used_directly_without_calling_grants():
    with fake_cftools() as fake:
        fake.bans = [ban_entry("ban1", CID)]
        client = _client(fake, BANLIST_OBJECT)
        rows, _ = client.list_bans(BANLIST_OBJECT)
        client.add_ban(BANLIST_OBJECT, CID, None, "motivo")
        client.remove_ban(BANLIST_OBJECT, "ban1")
        snapshot = client.list_all_bans(BANLIST_OBJECT)

    assert [row["ban_id"] for row in rows] == ["ban1"]
    assert snapshot.detail is None
    assert fake.calls_to("GET", GRANTS) == []
    assert len(fake.calls_to("GET", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 2
    assert len(fake.calls_to("POST", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 1
    assert len(fake.calls_to("DELETE", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 1


def test_missing_grant_is_clear_and_cached_sixty_seconds():
    now = [1000.0]
    with fake_cftools() as fake:
        fake.grants["banlist"] = []
        client = _client(fake, BANLIST_UUID, clock=_ticker(now))
        with pytest.raises(CftoolsError) as first:
            client.list_bans(BANLIST_UUID)
        with pytest.raises(CftoolsError) as second:
            client.list_bans(BANLIST_UUID)
        assert first.value.detail == DETAIL_NO_BANLIST_GRANT
        assert first.value.detail == "la aplicación no tiene grant sobre esa banlist"
        assert second.value.detail == DETAIL_NO_BANLIST_GRANT
        assert len(fake.calls_to("GET", GRANTS)) == 1
        assert fake.calls_to("GET", "/v1/banlist/") == []
        now[0] += 61
        with pytest.raises(CftoolsError):
            client.list_bans(BANLIST_UUID)
        assert len(fake.calls_to("GET", GRANTS)) == 2


def test_a_500_with_uuid_no_longer_happens():
    """El falso contesta 500 al UUID; el cliente solo pide el `object_id` y lee bien."""
    with fake_cftools() as fake:
        fake.bans = [ban_entry("ban1", CID, reason="trampas", expires_at=None)]
        client = _client(fake, BANLIST_UUID)
        snapshot = client.list_all_bans(BANLIST_UUID)

    assert snapshot.detail is None
    assert [row["ban_id"] for row in snapshot.rows] == ["ban1"]
    assert all(BANLIST_UUID not in call["path"] for call in fake.calls)
    assert any(call["path"] == f"/v1/banlist/{BANLIST_OBJECT}/bans" for call in fake.calls)


def test_grants_429_respects_the_backoff():
    now = [1000.0]
    with fake_cftools() as fake:
        fake.fail_once("grants", 429, {"error": "rate-limited"}, {"Retry-After": "30"})
        client = _client(fake, BANLIST_UUID, clock=_ticker(now))
        with pytest.raises(CftoolsError) as first:
            client.list_bans(BANLIST_UUID)
        assert first.value.status_code == 503
        assert first.value.detail == DETAIL_WAIT
        with pytest.raises(CftoolsError) as second:
            client.list_bans(BANLIST_UUID)
        assert second.value.status_code == 503
        assert len(fake.calls_to("GET", GRANTS)) == 1
        now[0] += 31
        rows, _ = client.list_bans(BANLIST_UUID)
        assert rows == []
        assert len(fake.calls_to("GET", GRANTS)) == 2


@pytest.mark.parametrize("failure", [500, 403, "timeout"])
def test_grants_failure_is_shared_for_one_minute(failure, monkeypatch):
    """Las fichas y la lista comparten la espera y conservan el tipo de error."""
    now = [1000.0]
    with fake_cftools() as fake:
        client = _client(fake, BANLIST_UUID, clock=_ticker(now))
        get = client.transport.get
        attempts = []

        def counting_get(url, **kwargs):
            if url.endswith(GRANTS):
                attempts.append(now[0])
                if failure == "timeout" and len(attempts) == 1:
                    raise TimeoutError
            return get(url, **kwargs)

        monkeypatch.setattr(client.transport, "get", counting_get)
        if failure != "timeout":
            fake.fail_once("grants", failure, {"error": "unexpected-error"})
        with pytest.raises(CftoolsError) as first:
            client.list_bans(BANLIST_UUID, CID)
        now[0] += 59.99
        with pytest.raises(CftoolsError) as second:
            client.list_bans(BANLIST_UUID, CID_OTHER)
        assert second.value.status_code == first.value.status_code == 502
        assert second.value.detail == first.value.detail != DETAIL_NO_BANLIST_GRANT
        assert second.value.retryable is (failure != 403)
        assert second.value.upstream_status == (0 if failure == "timeout" else failure)
        assert client.list_all_bans(BANLIST_UUID).detail
        assert attempts == [1000.0]
        assert not fake.calls_to("GET", BANS_GET)
        now[0] = 1060.0
        assert client.list_bans(BANLIST_UUID, CID) == ([], False)
        assert attempts == [1000.0, 1060.0]


def test_four_concurrent_readers_share_one_download_even_after_invalidation():
    with fake_cftools() as fake, ThreadPoolExecutor(max_workers=4) as pool:
        client = _client(fake, BANLIST_OBJECT)
        fake.bans = [ban_entry("ban1", CID)]
        start = Barrier(4, timeout=5)

        def read(_):
            start.wait()
            return client.list_all_bans(BANLIST_OBJECT)

        copies = list(pool.map(read, range(4)))
        assert len(fake.calls_to("GET", BANS_GET)) == 1
        assert all([row["id"] for row in result.rows] == ["ban1"] for result in copies)
        copies[0].rows[0]["reason"] = "cambio local"
        assert copies[1].rows[0]["reason"] != "cambio local"
        client.remove_ban(BANLIST_OBJECT, "ban1")
        assert all(not result.rows for result in pool.map(read, range(4)))
        assert len(fake.calls_to("GET", BANS_GET)) == 2


def test_download_started_before_revocation_cannot_repopulate_the_cache(monkeypatch):
    captured, resume = Event(), Event()
    with fake_cftools() as fake, ThreadPoolExecutor(max_workers=1) as pool:
        client = _client(fake, BANLIST_OBJECT)
        fake.bans = [ban_entry("ban1", CID)]
        get = client.transport.get

        def paused_get(url, **kwargs):
            response = get(url, **kwargs)
            captured.set()
            assert resume.wait(5)
            return response

        monkeypatch.setattr(client.transport, "get", paused_get)
        pending = pool.submit(client.list_all_bans, BANLIST_OBJECT)
        try:
            assert captured.wait(5)
            client.remove_ban(BANLIST_OBJECT, "ban1")
        finally:
            resume.set()
        assert pending.result(timeout=5).rows[0]["id"] == "ban1"
        assert client.list_all_bans(BANLIST_OBJECT).rows == []
        assert len(fake.calls_to("GET", BANS_GET)) == 2


def test_a_missing_grant_surfaces_as_detail_on_the_banlist_route(tmp_path: Path):
    cfg = _cfg(tmp_path)
    now = [1000.0]
    with fake_cftools() as fake:
        fake.grants["banlist"] = []
        with cftools_app(
            cfg, principal("players.ban"), fake, clock=_ticker(now)
        ) as client:
            first = client.get("/api/cftools/banlist")
            second = client.get("/api/cftools/banlist")

    assert first.status_code == 200, first.text
    body = first.json()
    assert body["configured"] is True
    assert body["unknown"] is True
    assert body["bans"] == []
    assert body["detail"] == "la aplicación no tiene grant sobre esa banlist"
    assert second.json() == body
    assert len(fake.calls_to("GET", GRANTS)) == 1


# -- configuración -----------------------------------------------------------


def test_config_accepts_uuid_or_object_id_and_rejects_garbage(tmp_path: Path):
    spec = central_config.load(
        _cfg(tmp_path, banlist_id="00000000-0000-4000-8000-0000000000B1")
    )
    assert spec.cftools.banlist_id == BANLIST_UUID
    spec = central_config.load(_cfg(tmp_path, banlist_id=BANLIST_OBJECT))
    assert spec.cftools.banlist_id == BANLIST_OBJECT
    for bad in ("no-es-un-uuid", "A" * 24, "0" * 23, BANLIST_OBJECT + "x", "../objeto"):
        with pytest.raises(ConfigError) as exc:
            central_config.load(_cfg(tmp_path, banlist_id=bad))
        message = str(exc.value)
        assert "central.cftools.banlist_id" in message
        assert "UUID" in message
        assert "object_id" in message


# -- lector de bans ----------------------------------------------------------


def test_ban_row_keeps_the_measured_fields():
    row = ban_row(ban_entry("ban1", CID, reason="trampas", expires_at=None))
    assert row is not None
    assert row["id"] == "ban1"
    assert row["ban_id"] == "ban1"
    assert row["identifier"] == CID
    assert row["status"] == "Ban.ACTIVE"
    assert row["created_at"] == CREATED
    assert row["expires_at"] is None
    assert row["reason"] == "trampas"
    assert row["active"] is True


@pytest.mark.parametrize("status,expected", [
    ("active", True), ("aCtIvE", True), ("bAn.AcTiVe", True),
    ("inactive", False), ("INACTIVE", False), ("expired", False),
    ("ExpIrEd", False), ("Ban.REVOKED", False), ("Ban.UNKNOWN", False), ("", False),
])
def test_only_active_status_can_mark_a_permanent_ban(status, expected):
    entry = ban_entry("ban1", CID, expires_at=None, status=status)
    assert ban_row({**entry, "active": True})["active"] is expected
    assert ban_row({**entry, "expires_at": "2020-01-01T00:00:00Z", "active": True})["active"] is False


def test_measured_status_distribution_has_872_active_bans():
    """Reproduce los 1.138 registros sin copiar identificadores ni motivos reales."""
    with fake_cftools() as fake:
        fake.bans = [
            ban_entry(f"ban-{group}-{i}", CID, expires_at=expiry, status=status)
            for group, (status, count, expiry) in enumerate((
                (BAN_ACTIVE, 872, None),
                (BAN_EXPIRED, 200, "2020-01-01T00:00:00Z"),
                (BAN_INACTIVE, 66, None),
            ))
            for i in range(count)
        ]
        rows = _client(fake, BANLIST_OBJECT).list_all_bans(BANLIST_OBJECT).rows
    assert len(rows) == 1138
    assert sum(row["active"] for row in rows) == 872
    assert {row["status"] for row in rows if not row["active"]} == {"Ban.EXPIRED", "Ban.INACTIVE"}


# -- ruta GET /api/servers/{server_id}/cftools/bans-online -------------------


def test_bans_online_matches_master_and_rechecks_expiry_on_cached_rows(tmp_path: Path):
    who = principal("players.view", "players.ban")
    with fake_cftools() as fake, cftools_app(_cfg(tmp_path), who, fake) as client:
        fake.bans = [
            ban_entry("permanent", CID, expires_at=None),
            ban_entry("inactive", CID, expires_at=None, status=BAN_INACTIVE),
            ban_entry("expired", CID, status=BAN_EXPIRED),
            ban_entry("revoked", CID, status="Ban.REVOKED"),
            ban_entry("temporary", CID, expires_at="2040-01-01T00:00:00Z"),
        ]
        client.app.state.central.identities.record_lookup(CID, PLAYER, 1_800_000_000.0)
        _send(client, players=[online_player(PLAYER)])
        now = [2_208_988_799.0]  # 2039-12-31 23:59:59 UTC
        client.app.state.clock = _ticker(now)
        master = client.get("/api/cftools/banlist").json()["bans"]
        rows = client.get(BANS_ONLINE).json()["players"][0]["bans"]
        assert {ban["ban_id"] for ban in master if ban["active"]} == {"permanent", "temporary"}
        assert {ban["id"] for ban in rows if ban["active"]} == {"permanent", "temporary"}
        assert len(rows) == 5
        now[0] += 1
        rows = client.get(BANS_ONLINE).json()["players"][0]["bans"]
        assert {ban["id"] for ban in rows if ban["active"]} == {"permanent"}
        assert len(fake.calls_to("GET", BANS_GET)) == 1


def test_bans_online_partial_list_never_counts_unseen_players_as_clean(tmp_path: Path):
    who = principal("players.view", "players.ban")
    with fake_cftools() as fake, cftools_app(_cfg(tmp_path), who, fake) as client:
        fake.bans = [ban_entry("first", CID)]
        fake.bans.extend(ban_entry(f"other-{i}", CID_CLEAN) for i in range(4999))
        fake.bans.append(ban_entry("beyond-limit", CID_OTHER))
        ids = client.app.state.central.identities
        ids.record_lookup(CID, PLAYER, 1_800_000_000.0)
        ids.record_lookup(CID_OTHER, OTHER, 1_800_000_000.0)
        _send(client, players=[online_player(s) for s in (PLAYER, OTHER, UNKNOWN_STEAM)])
        body = client.get(BANS_ONLINE).json()
        assert body["truncated"] is True and body["detail"] is None
        assert [p["steam64"] for p in body["players"]] == [PLAYER]
        assert body["clean"] == 0
        assert body["unchecked"] == 1
        assert body["unknown"] == 1
        assert len(fake.calls_to("GET", BANS_GET)) == 1
        assert not fake.calls_to("GET", "/v1/users/lookup")


def test_bans_online_crosses_photo_players_with_the_banlist(tmp_path: Path):
    cfg = _cfg(tmp_path)
    now = [1000.0]
    with fake_cftools() as fake:
        fake.bans = [
            ban_entry("ban1", CID, reason="trampas", expires_at=None),
            ban_entry(
                "ban2",
                CID,
                reason="viejo",
                expires_at="2020-01-01T00:00:00Z",
                created_at="2019-01-01T00:00:00Z",
            ),
            ban_entry("ban3", CID_OTHER, reason="otro", expires_at="2031-01-01T00:00:00Z"),
        ]
        with cftools_app(
            cfg, principal("players.ban", "players.view"), fake, clock=_ticker(now)
        ) as client:
            identities = client.app.state.central.identities
            identities.record_lookup(CID, PLAYER, 1_800_000_000.0)
            identities.record_lookup(CID_OTHER, OTHER, 1_800_000_000.0)
            identities.record_lookup(CID_CLEAN, CLEAN_STEAM, 1_800_000_000.0)
            other = online_player(OTHER, name="Otro")
            other["online"] = False
            _send(
                client,
                players=[
                    online_player(PLAYER, name="Dev"),
                    other,
                    online_player(CLEAN_STEAM, name="Limpio"),
                    online_player(UNKNOWN_STEAM, name="Nadie"),
                ],
            )
            first = client.get(BANS_ONLINE)
            second = client.get(BANS_ONLINE)

    assert first.status_code == 200, first.text
    body = first.json()
    assert body["configured"] is True
    assert body["detail"] is None
    assert isinstance(body["checked_at"], float)
    assert body["truncated"] is False
    assert body["unchecked"] == 0
    assert body["clean"] == 1
    assert body["unknown"] == 1
    by_steam = {player["steam64"]: player for player in body["players"]}
    assert list(by_steam) == [PLAYER, OTHER]
    dev = by_steam[PLAYER]
    assert dev["name"] == "Dev"
    assert dev["online"] is True
    assert dev["cftools_id"] == CID
    assert dev["bans"] == [
        {
            "id": "ban1",
            "reason": "trampas",
            "created_at": CREATED,
            "expires_at": None,
            "active": True,
        },
        {
            "id": "ban2",
            "reason": "viejo",
            "created_at": "2019-01-01T00:00:00Z",
            "expires_at": "2020-01-01T00:00:00Z",
            "active": False,
        },
    ]
    otro = by_steam[OTHER]
    assert otro["name"] == "Otro"
    assert otro["online"] is False
    assert otro["cftools_id"] == CID_OTHER
    assert [ban["id"] for ban in otro["bans"]] == ["ban3"]
    assert otro["bans"][0]["active"] is True
    # Dos lecturas seguidas: una sola descarga de la banlist (caché de 60 s),
    # una sola traducción del UUID y ningún `lookup` por jugador.
    assert second.status_code == 200
    assert len(fake.calls_to("GET", f"/v1/banlist/{BANLIST_OBJECT}/bans")) == 1
    assert len(fake.calls_to("GET", GRANTS)) == 1
    assert fake.calls_to("GET", "/v1/users/lookup") == []


def test_bans_online_without_banlist_id_is_configured_false(tmp_path: Path):
    cfg = _cfg(tmp_path, banlist=False)
    with fake_cftools() as fake, cftools_app(
        cfg, principal("players.ban", "players.view"), fake
    ) as client:
        response = client.get(BANS_ONLINE)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is False
    assert body["detail"] is None
    assert body["players"] == []
    assert body["clean"] == 0
    assert body["unknown"] == 0
    assert isinstance(body["checked_at"], float)
    assert fake.calls == []


def test_bans_online_without_credentials_is_configured_false(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        with central_client(cfg, principal("players.ban", "players.view")) as client:
            spec = client.app.state.central.spec.cftools
            client.app.state.central.cftools = CftoolsClient(
                spec, base_url=fake.url, env={}
            )
            response = client.get(BANS_ONLINE)

    assert response.status_code == 200, response.text
    assert response.json()["configured"] is False
    assert fake.calls == []


def test_bans_online_requires_players_ban(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake, cftools_app(
        cfg, principal("players.view"), fake
    ) as client:
        response = client.get(BANS_ONLINE)

    assert response.status_code == 403
    assert "players.ban" in response.json()["detail"]
    assert fake.calls == []


def test_bans_online_without_players_view_is_403_before_reading_the_list(tmp_path: Path):
    """403 completo: incluso los totales revelarían la presencia en el servidor."""
    with fake_cftools() as fake, cftools_app(_cfg(tmp_path), principal("players.ban"), fake) as client:
        fake.bans = [ban_entry("ban1", CID)]
        client.app.state.central.identities.record_lookup(CID, PLAYER, 1_800_000_000.0)
        _send(client, players=[online_player(PLAYER)])
        response = client.get(BANS_ONLINE)
        assert response.status_code == 403
        assert response.json() == {"detail": "permiso requerido: players.view"}
        assert fake.calls == []


def test_bans_online_cftools_failure_is_200_with_detail_and_empty_lists(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        fake.fail_once("bans_get", 500, {"error": "unexpected-error", "status": False})
        with cftools_app(cfg, principal("players.ban", "players.view"), fake) as client:
            _send(client, players=[online_player(PLAYER, name="Dev")])
            response = client.get(BANS_ONLINE)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is True
    assert "HTTP 500" in body["detail"]
    assert body["players"] == []
    assert body["clean"] == 0
    assert body["unknown"] == 0
    assert fake.calls_to("GET", "/v1/users/lookup") == []


def test_bans_online_a_429_wait_is_503(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        fake.fail_once(
            "bans_get", 429, {"error": "rate-limited"}, {"Retry-After": "30"}
        )
        with cftools_app(cfg, principal("players.ban", "players.view"), fake) as client:
            _send(client, players=[online_player(PLAYER, name="Dev")])
            response = client.get(BANS_ONLINE)

    assert response.status_code == 503
    assert response.json() == {"detail": DETAIL_WAIT}


def test_bans_online_unknown_server_is_404(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake, cftools_app(
        cfg, principal("players.ban", "players.view"), fake
    ) as client:
        response = client.get("/api/servers/no-existe/cftools/bans-online")

    assert response.status_code == 404
    assert fake.calls == []
