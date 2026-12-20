"""Nexo: mencionar a quien ha jugado sin perfil y CSP de los vídeos incrustados.

- `GET /api/social/handles` devuelve también jugadores sin perfil (Steam64 de
  `player_name_history`, `cftools_identities` y las últimas fotos), con
  `has_profile: false` y `matched_name` si hace falta.
- `POST /api/social/mention-profiles` crea el perfil de quien ya ha jugado.
- De punta a punta: buscar, crear, publicar/comentar «@handle» y ver el aviso.
"""

from __future__ import annotations

from pathlib import Path

from sgpanel import audit
from sgpanel.central import chatty, store as store_mod
from sgpanel.central.chatty import normalize_exact
from sgpanel.central.social import OFFICIAL_ACCOUNT, SocialStore

from .central_helpers import (
    CSRF,
    OTHER,
    OWNER,
    PLAYER,
    T0,
    TOKEN_A,
    bearer,
    central_client,
    make_central_config,
    online_player,
    principal,
    snapshot_payload,
)

ALICE = PLAYER
OFF_USER = "76561198000000090"
#: Steam64 inventados (`7656119800000xxxx`).
GHOST = "76561198000000011"
GHOST_ALIAS = "76561198000000012"
GHOST_PHOTO = "76561198000000013"
GHOST_CFTOOLS = "76561198000000014"
GHOST_ORDER_A = "76561198000000015"
GHOST_ORDER_B = "76561198000000016"
GHOST_ORDER_C = "76561198000000017"
GHOST_TARGET = "76561198000000031"
GHOST_UNPLAYED = "76561198000000032"
GHOST_NEXO = "76561198000000033"
GHOST_FOLD_A = "76561198000000051"
GHOST_FOLD_B = "76561198000000052"
GHOST_FOLD_C = "76561198000000053"
GHOST_FOLD_D = "76561198000000054"
GHOST_FOLD_E = "76561198000000055"
GHOST_FOLD_F = "76561198000000056"
PROFILE_FOLD_A = "76561198000000061"
PROFILE_FOLD_B = "76561198000000062"
PROFILE_FOLD_C = "76561198000000063"
PROFILE_FOLD_D = "76561198000000064"
PROFILE_FOLD_E = "76561198000000065"
PROFILE_FOLD_F = "76561198000000066"

CSP = (
    "default-src 'self'; img-src 'self' https://*.steamstatic.com "
    "https://i.ytimg.com; frame-src https://www.youtube-nocookie.com "
    "https://player.twitch.tv https://clips.twitch.tv"
)


def _req(client, method: str, path: str, payload: dict | None = None, *, csrf: bool = True):
    headers = {"X-CSRF-Token": CSRF} if csrf else {}
    return client.request(
        method,
        path,
        json=payload if payload is not None else {},
        headers=headers,
        follow_redirects=False,
    )


def _played(
    cfg,
    steam64: str,
    name: str,
    *,
    source: str = "dayz",
    at: float = T0,
) -> None:
    """Una fila del registro de nombres con `name_norm` como la rellena Chatty."""
    chatty.init_db(cfg.db_path)
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO player_name_history "
            "(steam64, source, name, name_norm, first_seen, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(steam64, source, name) DO UPDATE SET last_seen = excluded.last_seen",
            (steam64, source, name, normalize_exact(name), float(at), float(at)),
        )
        conn.commit()
    finally:
        conn.close()


def _cftools_named(
    cfg,
    steam64: str,
    name: str,
    *,
    cftools_id: str | None = None,
    fetched_at: float | None = None,
) -> None:
    store_mod.init_db(cfg.db_path)
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO cftools_identities "
            "(cftools_id, steam64, name, name_source, fetched_at) "
            "VALUES (?, ?, ?, 'lookup', ?)",
            (
                cftools_id or ("cft-" + steam64[-6:]),
                steam64,
                name,
                float(T0 if fetched_at is None else fetched_at),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _profile(
    cfg,
    steam64: str,
    display_name: str,
    *,
    handle: str | None = None,
    played: bool = False,
) -> None:
    if played:
        _played(cfg, steam64, display_name)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    store.ensure_profile(steam64, default_display_name=display_name, at=T0)
    if handle is not None:
        store.update_profile(steam64, handle=handle, at=T0)


def _handles(client, q: str) -> list[dict]:
    response = client.get("/api/social/handles", params={"q": q})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _alert_rows(cfg, steam64: str) -> list[dict]:
    conn = audit.connect(cfg.db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM social_alerts WHERE steam64 = ? ORDER BY id ASC",
            (steam64,),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _profile_rows(cfg, steam64: str) -> list[dict]:
    conn = audit.connect(cfg.db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM social_profiles WHERE steam64 = ?", (steam64,)
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _audit_rows(cfg, action: str) -> list[dict]:
    return [row for row in audit.query(cfg.db_path, limit=500) if row["action"] == action]


# -- búsqueda -----------------------------------------------------------------


def test_search_returns_player_without_profile_once(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, ALICE, "Alice", handle="alice", played=True)
    _played(cfg, GHOST, "Fantasma")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        items = _handles(client, "fan")
        assert len(items) == 1
        ghost = items[0]
        assert ghost["steam64"] == GHOST
        assert ghost["handle"] == ""
        assert ghost["display_name"] == "Fantasma"
        assert ghost["has_profile"] is False
        assert ghost["avatar_url"] is None
        assert ghost["steam_avatar_url"] is None
        assert ghost["official"] is False
        assert ghost["admin"] is False
        assert "matched_name" not in ghost

        # Quien ya tiene perfil no sale dos veces: solo como perfil.
        found = _handles(client, "alice")
        assert len([item for item in found if item.get("steam64") == ALICE]) == 0
        assert len([item for item in found if item["handle"] == "alice"]) == 1
        profile_item = next(item for item in found if item["handle"] == "alice")
        assert profile_item["has_profile"] is True
        assert profile_item["display_name"] == "Alice"

        # Un perfil cuyo alias coincide con q tampoco se duplica como jugador.
        _played(cfg, OTHER, "AliasDeBob")
        _profile(cfg, OTHER, "Bob", handle="bob")
    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        by_alias = _handles(client, "aliasdebob")
        assert [item["has_profile"] for item in by_alias] == []
        assert all(item.get("steam64") != OTHER for item in by_alias)


def test_search_ignores_case_and_accents_and_reports_matched_name(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, GHOST_ALIAS, "NuevoNick", at=T0 + 20)
    _played(cfg, GHOST_ALIAS, "ÁrbolRaro", at=T0 + 5)

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        for query in ("arbolraro", "ARBOLRARO", "árbolraro", "Arbol"):
            items = _handles(client, query)
            assert [item["display_name"] for item in items] == ["NuevoNick"], query
            assert items[0]["has_profile"] is False
            assert items[0]["matched_name"] == "ÁrbolRaro"


def test_search_ranks_and_limit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, "76561198000000041", "Be", handle="ana_b")
    _profile(cfg, "76561198000000042", "Zed", handle="ana_a")
    _profile(cfg, "76561198000000043", "AnaDisplay", handle="charlie")
    _profile(cfg, "76561198000000044", "Dana", handle="dana")
    _played(cfg, GHOST_ORDER_A, "AnaJugadora")
    _played(cfg, GHOST_ORDER_B, "Bobby", at=T0 + 20)
    _played(cfg, GHOST_ORDER_B, "Anabel", at=T0 + 5)
    _played(cfg, GHOST_ORDER_C, "ZetaAna")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        items = _handles(client, "ana")
        # Rango 0: handle que empieza por q, ordenado por handle.
        assert [item["handle"] for item in items[:2]] == ["ana_a", "ana_b"]
        # Rango 1: nombre visible / alias que empieza por q, por nombre.
        assert [item["display_name"] for item in items[2:5]] == [
            "AnaDisplay",
            "AnaJugadora",
            "Bobby",
        ]
        assert items[2]["has_profile"] is True
        assert items[3]["has_profile"] is False
        assert items[4]["has_profile"] is False
        assert items[4]["matched_name"] == "Anabel"
        # Rango 2: solo lo contiene, por nombre.
        assert [item["display_name"] for item in items[5:]] == ["Dana", "ZetaAna"]
        assert items[5]["has_profile"] is True
        assert items[6]["has_profile"] is False

    # Límite total de 8, mezclando perfiles y jugadores de un mismo rango.
    cfg2 = make_central_config(tmp_path / "limit")
    for index in range(6):
        _profile(
            cfg2,
            f"765611980000100{index}",
            f"Nick {index}",
            handle=f"nick{index}",
        )
    for index in range(6):
        _played(cfg2, f"765611980000200{index}", f"NickJugador {index}")
    with central_client(cfg2, principal(steam64=ALICE), clock=lambda: T0) as client:
        # Rango 1: "Nick 0..5" son el mismo nombre que "nick0" (el perfil tiene
        # el handle por delante, rango 0); ambos compiten en la bolsa común.
        many = _handles(client, "nick")
        assert len(many) == 8
        assert len({item["display_name"] for item in many}) == 8


def test_search_sources_cftools_snapshot_and_excludes_official(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _cftools_named(cfg, GHOST_CFTOOLS, "CftoolsNick")
    # Una fila de la cuenta oficial en el registro no debe salir como jugador.
    _played(cfg, OFFICIAL_ACCOUNT, "NexoFantasma")

    with central_client(cfg, principal(steam64=OWNER), clock=lambda: T0) as client:
        snap = snapshot_payload(
            "nexo-1", players=[online_player(GHOST_PHOTO, name="FotoNick")]
        )
        response = client.post(
            "/agent/v1/snapshot", json=snap, headers=bearer(TOKEN_A)
        )
        assert response.status_code == 200, response.text

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        cftools = _handles(client, "cftoolsnick")
        assert len(cftools) == 1
        assert cftools[0]["steam64"] == GHOST_CFTOOLS
        assert cftools[0]["has_profile"] is False
        assert cftools[0]["display_name"] == "CftoolsNick"

        photo = _handles(client, "fotonick")
        assert len(photo) == 1
        assert photo[0]["steam64"] == GHOST_PHOTO
        assert photo[0]["has_profile"] is False
        assert photo[0]["display_name"] == "FotoNick"
        assert photo[0]["handle"] == ""

        official_ghost = _handles(client, "nexofantasma")
        assert official_ghost == []
        by_nexo = _handles(client, "nexo")
        assert all(item["handle"] == "nexo" and item["has_profile"] is True for item in by_nexo)
        assert all(item.get("steam64") != OFFICIAL_ACCOUNT for item in by_nexo)

        # Validación de q sin cambios.
        assert client.get("/api/social/handles", params={"q": ""}).json() == {"items": []}
        assert client.get("/api/social/handles", params={"q": "   "}).json() == {"items": []}
        assert client.get("/api/social/handles", params={"q": "@"}).json() == {"items": []}
        too_long = client.get("/api/social/handles", params={"q": "a" * 21})
        assert too_long.status_code == 400


# -- plegado de nombres, rangos y rendimiento ---------------------------------


def test_search_folds_accents_keeps_letters_and_cyrillic(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, GHOST_FOLD_A, "Ñoño", at=T0)
    _played(cfg, GHOST_FOLD_B, "Oscar", at=T0 + 10)
    _played(cfg, GHOST_FOLD_C, "Urbano", at=T0)
    _played(cfg, GHOST_FOLD_D, "Lucía", at=T0)
    _played(cfg, GHOST_FOLD_E, "Иван", at=T0)
    _played(cfg, GHOST_FOLD_F, "Ébano", at=T0)

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        nono = _handles(client, "@ño")
        names = [item["display_name"] for item in nono]
        assert names, "«Ñoño» debe salir con @ño"
        assert names[0] == "Ñoño"
        assert "Oscar" not in names

        ebano = _handles(client, "@ébano")
        ebano_names = [item["display_name"] for item in ebano]
        assert "Ébano" in ebano_names
        assert "Urbano" not in ebano_names

        lucia = _handles(client, "@lucia")
        assert [item["display_name"] for item in lucia] == ["Lucía"]

        cirilico = _handles(client, "ива")
        assert [item["display_name"] for item in cirilico] == ["Иван"]


def test_search_folds_profile_display_name_and_cyrillic(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, PROFILE_FOLD_A, "Ñoño", handle="nono")
    _profile(cfg, PROFILE_FOLD_B, "Oscar", handle="oscar")
    _profile(cfg, PROFILE_FOLD_C, "Ébano", handle="ebano")
    _profile(cfg, PROFILE_FOLD_D, "Lucía", handle="marisol")
    _profile(cfg, PROFILE_FOLD_E, "Иван", handle="ivan")
    _profile(cfg, PROFILE_FOLD_F, "Urbano", handle="urbano")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        nono = _handles(client, "@ño")
        names = [item["display_name"] for item in nono]
        assert names and names[0] == "Ñoño"
        assert "Oscar" not in names

        ebano = _handles(client, "@ébano")
        ebano_names = [item["display_name"] for item in ebano]
        assert "Ébano" in ebano_names
        assert "Urbano" not in ebano_names

        lucia = _handles(client, "@lucia")
        assert "Lucía" in [item["display_name"] for item in lucia]

        cirilico = _handles(client, "ива")
        assert [item["display_name"] for item in cirilico] == ["Иван"]


def test_search_profiles_prefix_rank_before_limit_with_accents(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    for index, label in enumerate("abcdefgh"):
        _profile(
            cfg,
            f"765611980000400{index:02d}",
            f"A{label}ana",
            handle=f"perf{index}",
        )
    _profile(cfg, "76561198000040050", "Ana Maria", handle="mari")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        items = _handles(client, "ana")
        assert len(items) == 8
        assert items[0]["display_name"] == "Ana Maria"
        assert items[0]["has_profile"] is True
        # Rango 1 (empieza por «ana») por delante de los 8 «contiene» del LIMIT.
        assert [item["display_name"] for item in items[1:]] == [
            "Aaana",
            "Abana",
            "Acana",
            "Adana",
            "Aeana",
            "Afana",
            "Agana",
        ]


def test_search_handles_one_connection_and_batched_names(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, GHOST, "LuciaHistorial")
    _cftools_named(cfg, GHOST_CFTOOLS, "LuciaCftools")
    store = SocialStore(cfg.db_path, clock=lambda: T0)

    original_connect = audit.connect
    calls: list[str] = []

    def counting_connect(db_path):
        calls.append(str(db_path))
        return original_connect(db_path)

    monkeypatch.setattr(audit, "connect", counting_connect)
    items = store.search_handles(
        "lucia",
        dayz_names={GHOST_PHOTO: "LuciaFoto"},
    )
    assert len(calls) <= 1, f"una búsqueda abrió {len(calls)} conexiones"
    by_steam = {item["steam64"]: item for item in items}
    assert by_steam[GHOST]["display_name"] == "LuciaHistorial"
    assert by_steam[GHOST_CFTOOLS]["display_name"] == "LuciaCftools"
    assert by_steam[GHOST_PHOTO]["display_name"] == "LuciaFoto"


def test_handles_route_reads_steam_profiles_once(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, GHOST, "Fantasma")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        central = getattr(client.app, "state").central
        original = central.steam_profiles
        calls: list[int] = []

        def counting_steam_profiles():
            calls.append(1)
            return original()

        monkeypatch.setattr(central, "steam_profiles", counting_steam_profiles)
        assert [item["steam64"] for item in _handles(client, "fan")] == [GHOST]
        assert len(calls) == 1


# -- ruta nueva ---------------------------------------------------------------


def test_mention_profiles_creates_once_with_free_handle(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, ALICE, "Alice", handle="alice", played=True)
    _profile(cfg, OTHER, "Objetivo", handle="objetivo")
    _played(cfg, GHOST_TARGET, "Objetivo")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        created = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": GHOST_TARGET}
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["created"] is True
        profile = body["profile"]
        assert profile["steam64"] == GHOST_TARGET
        assert profile["display_name"] == "Objetivo"
        assert profile["handle"] == "objetivo_2"
        assert profile["has_profile"] is True
        assert profile["official"] is False
        assert profile["admin"] is False
        assert _profile_rows(cfg, GHOST_TARGET)[0]["handle_changed_at"] is None

        again = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": GHOST_TARGET}
        )
        assert again.status_code == 200, again.text
        assert again.json()["created"] is False
        assert again.json()["profile"]["handle"] == "objetivo_2"
        assert again.json()["profile"]["display_name"] == "Objetivo"
        assert again.json()["profile"]["has_profile"] is True
        assert len(_profile_rows(cfg, GHOST_TARGET)) == 1

        # Un perfil ya existente (aunque no haya jugado) da 200 sin crear nada.
        existing = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": ALICE}
        )
        assert existing.status_code == 200, existing.text
        assert existing.json()["created"] is False
        assert existing.json()["profile"]["handle"] == "alice"

    # Sin actuar como Nexo no deja auditoría.
    assert _audit_rows(cfg, "social_mention_profile") == []


def test_mention_profiles_validation_csrf_and_permissions(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, ALICE, "Alice", handle="alice", played=True)
    _played(cfg, GHOST_TARGET, "Objetivo")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        for bad in ("", "123", "7656119800000003", "76561198000000031x", "../" + GHOST_TARGET):
            response = _req(
                client, "POST", "/api/social/mention-profiles", {"steam64": bad}
            )
            assert response.status_code == 400, (bad, response.text)
        for bad_value in (76561198000000031, None, ["x"], {"a": 1}, True):
            response = _req(
                client, "POST", "/api/social/mention-profiles", {"steam64": bad_value}
            )
            assert response.status_code == 400, (bad_value, response.text)
        missing = _req(client, "POST", "/api/social/mention-profiles", {})
        assert missing.status_code == 400

        # No ha jugado: 404 y no se crea fila.
        not_played = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": GHOST_UNPLAYED}
        )
        assert not_played.status_code == 404
        assert not_played.json()["detail"] == "jugador no encontrado"
        assert _profile_rows(cfg, GHOST_UNPLAYED) == []
        assert _profile_rows(cfg, GHOST_NEXO) == []

        # Sin CSRF: igual que las demás POST.
        no_csrf = _req(
            client,
            "POST",
            "/api/social/mention-profiles",
            {"steam64": GHOST_TARGET},
            csrf=False,
        )
        assert no_csrf.status_code == 403
        assert "CSRF" in no_csrf.json()["detail"]

    # Autor silenciado: igual que al publicar.
    SocialStore(cfg.db_path, clock=lambda: T0).mute(ALICE, 1, "prueba", at=T0)
    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        silenced = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": GHOST_TARGET}
        )
        assert silenced.status_code == 403
        assert "silenciada hasta" in silenced.json()["detail"]
        assert _profile_rows(cfg, GHOST_TARGET) == []

    # Cuenta que nunca ha jugado: tampoco puede usar la ruta.
    with central_client(
        cfg, principal(steam64="76561198000000095"), clock=lambda: T0
    ) as client:
        denied = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": GHOST_TARGET}
        )
        assert denied.status_code == 403
        assert denied.json()["detail"] == (
            "Para mencionar tienes que haber jugado en algún servidor de Nexo"
        )

    # Actuando como Nexo: funciona aunque la cuenta real no haya jugado, y
    # deja auditoría con `as=nexo`.
    with central_client(
        cfg, principal("social.official", steam64=OFF_USER), clock=lambda: T0
    ) as client:
        as_nexo = _req(
            client,
            "POST",
            "/api/social/mention-profiles?as=nexo",
            {"steam64": GHOST_TARGET},
        )
        assert as_nexo.status_code == 200, as_nexo.text
        assert as_nexo.json()["created"] is True
        assert as_nexo.json()["profile"]["handle"] == "objetivo"
        repeat = _req(
            client,
            "POST",
            "/api/social/mention-profiles?as=nexo",
            {"steam64": GHOST_TARGET},
        )
        assert repeat.status_code == 200
        assert repeat.json()["created"] is False
        without_perm = _req(
            client,
            "POST",
            "/api/social/mention-profiles?as=otro",
            {"steam64": GHOST_UNPLAYED},
        )
        assert without_perm.status_code == 422

    rows = _audit_rows(cfg, "social_mention_profile")
    assert len(rows) == 2
    assert all(row["steam64"] == OFF_USER for row in rows)
    assert all(row["target"] == GHOST_TARGET for row in rows)
    assert all("as=nexo" in row["detail"] for row in rows)


def test_mention_profile_display_name_equals_search_for_each_source(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, ALICE, "Alice", handle="alice", played=True)
    _played(cfg, GHOST, "SoloHistorial")
    _cftools_named(
        cfg, GHOST_CFTOOLS, "CftoolsViejo", cftools_id="cft-old", fetched_at=T0 - 50
    )
    _cftools_named(
        cfg, GHOST_CFTOOLS, "CftoolsNick", cftools_id="cft-mid", fetched_at=T0 - 10
    )
    _cftools_named(
        cfg, GHOST_CFTOOLS, "", cftools_id="cft-empty", fetched_at=T0 + 10
    )

    with central_client(cfg, principal(steam64=OWNER), clock=lambda: T0) as client:
        snap = snapshot_payload(
            "nexo-1", players=[online_player(GHOST_PHOTO, name="FotoNick")]
        )
        response = client.post(
            "/agent/v1/snapshot", json=snap, headers=bearer(TOKEN_A)
        )
        assert response.status_code == 200, response.text

    expected = {
        GHOST: "SoloHistorial",  # solo player_name_history
        GHOST_CFTOOLS: "CftoolsNick",  # solo cftools_identities (el más reciente)
        GHOST_PHOTO: "FotoNick",  # solo la foto del servidor
    }
    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        viejo = [
            item
            for item in _handles(client, "cftoolsviejo")
            if item["steam64"] == GHOST_CFTOOLS
        ]
        assert len(viejo) == 1
        assert viejo[0]["display_name"] == "CftoolsNick"
        assert viejo[0]["matched_name"] == "CftoolsViejo"
        for steam64, name in expected.items():
            found = [item for item in _handles(client, name) if item["steam64"] == steam64]
            assert len(found) == 1, (steam64, name)
            assert found[0]["has_profile"] is False
            assert found[0]["display_name"] == name
            created = _req(
                client, "POST", "/api/social/mention-profiles", {"steam64": steam64}
            )
            assert created.status_code == 200, created.text
            assert created.json()["created"] is True
            assert created.json()["profile"]["display_name"] == found[0]["display_name"]


def test_ensure_profile_reports_created_once_atomically(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    first, created_first = store.ensure_profile_with_created(
        GHOST_TARGET, default_display_name="Atomico", at=T0
    )
    second, created_second = store.ensure_profile_with_created(
        GHOST_TARGET, default_display_name="OtroNombre", at=T0
    )
    assert created_first is True
    assert created_second is False
    assert second["handle"] == first["handle"]
    assert second["display_name"] == "Atomico"
    assert len(_profile_rows(cfg, GHOST_TARGET)) == 1


# -- de punta a punta ---------------------------------------------------------


def test_mention_player_end_to_end_post_comment_and_me(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, ALICE, "Alice", handle="alice", played=True)
    _played(cfg, GHOST_TARGET, "RecienJugado")

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        # Buscar.
        found = _handles(client, "recien")
        assert len(found) == 1
        assert found[0]["has_profile"] is False
        assert found[0]["display_name"] == "RecienJugado"

        # Crear.
        created = _req(
            client, "POST", "/api/social/mention-profiles", {"steam64": GHOST_TARGET}
        )
        assert created.status_code == 200, created.text
        handle = created.json()["profile"]["handle"]
        assert created.json()["created"] is True
        assert handle

        # Publicar mencionando.
        post_response = _req(
            client, "POST", "/api/social/posts", {"body": f"Hola @{handle}!"}
        )
        assert post_response.status_code == 201, post_response.text
        post = post_response.json()
        assert post["mentions"][0]["handle"] == handle
        assert post["mentions"][0]["current_handle"] == handle

        # Comentar mencionando.
        comment_response = _req(
            client,
            "POST",
            f"/api/social/posts/{post['id']}/comments",
            {"body": f"Otra vez @{handle}"},
        )
        assert comment_response.status_code == 201, comment_response.text
        comment = comment_response.json()
        assert comment["mentions"][0]["handle"] == handle

    rows = _alert_rows(cfg, GHOST_TARGET)
    assert [row["kind"] for row in rows] == ["mention", "mention"]
    assert rows[0]["post_id"] == post["id"] and rows[0]["comment_id"] is None
    assert rows[1]["post_id"] == post["id"] and rows[1]["comment_id"] == comment["id"]
    assert all(row["actor"] == ALICE for row in rows)

    # La persona mencionada entra en Nexo: su perfil es el creado y ve el aviso.
    with central_client(cfg, principal(steam64=GHOST_TARGET), clock=lambda: T0) as client:
        me = client.get("/api/social/me")
        assert me.status_code == 200, me.text
        me_body = me.json()
        assert me_body["steam64"] == GHOST_TARGET
        assert me_body["handle"] == handle
        assert me_body["display_name"] == "RecienJugado"
        assert me_body["created_at"] == int(T0)

        alerts = client.get("/api/social/alerts")
        assert alerts.status_code == 200, alerts.text
        items = alerts.json()["items"]
        assert len(items) == 2
        assert all(item["kind"] == "mention" for item in items)
        assert all(item["actor"]["steam64"] == ALICE for item in items)
        assert all(item["post_id"] == post["id"] for item in items)
        assert {item["comment_id"] for item in items} == {None, comment["id"]}


# -- CSP ----------------------------------------------------------------------


def test_csp_allows_youtube_thumbnails_and_embedded_players(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _profile(cfg, ALICE, "Alice", handle="alice", played=True)

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        response = client.get("/api/social/me")
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["referrer-policy"] == "no-referrer"
