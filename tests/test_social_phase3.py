"""Red social «Nexo» (fase 3): cuenta oficial «Nexo», etiqueta Admin, `as=nexo`
y feed «Para ti».
"""

from __future__ import annotations

import base64
from pathlib import Path

from sgpanel import audit, perms, users
from sgpanel.central import chatty
from sgpanel.central.social import (
    OFFICIAL_ACCOUNT,
    OFFICIAL_HANDLE,
    SocialStore,
    encode_foryou_after_cursor,
    encode_foryou_page_cursor,
    handle_base,
    init_db,
)

from .central_helpers import (
    CSRF,
    OWNER,
    T0,
    central_client,
    make_central_config,
    principal,
)

ALICE = "76561190000000051"
BOB = "76561190000000052"
VIEWER = "76561190000000053"
MOD = "76561190000000054"
OFF_USER = "76561190000000055"
OFF_USER_2 = "76561190000000056"
BADGE = "76561190000000057"
DISABLED_BADGE = "76561190000000058"
UNPLAYED = "76561190000000059"

PNG = (
    b"\x89PNG\r\n\x1a\n"
    + b"\x00\x00\x00\rIHDR"
    + (16).to_bytes(4, "big")
    + (8).to_bytes(4, "big")
    + b"\x08\x06\x00\x00\x00png-data"
)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _req(client, method: str, path: str, payload: dict | None = None, *, csrf: bool = True):
    headers = {"X-CSRF-Token": CSRF} if csrf else {}
    return client.request(
        method,
        path,
        json=payload if payload is not None else {},
        headers=headers,
        follow_redirects=False,
    )


def _as(path: str, value: str = "nexo") -> str:
    sep = "&" if "?" in path else "?"
    return f"{path}{sep}as={value}"


def _played(cfg, steam64: str, name: str = "JugadorNexo", *, at: float = T0) -> None:
    chatty.init_db(cfg.db_path)
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO player_name_history "
            "(steam64, source, name, name_norm, first_seen, last_seen) "
            "VALUES (?, 'dayz', ?, ?, ?, ?) "
            "ON CONFLICT(steam64, source, name) DO UPDATE SET last_seen = excluded.last_seen",
            (steam64, name, name.lower(), float(at), float(at)),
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
    played: bool = True,
) -> None:
    if played:
        _played(cfg, steam64, display_name)
    store = SocialStore(cfg.db_path)
    store.ensure_profile(steam64, default_display_name=display_name, at=T0)
    if handle is not None:
        store.update_profile(steam64, handle=handle, display_name=display_name, at=T0)


def _seed_user(cfg, steam64: str, name: str) -> None:
    users.init(cfg.db_path)
    if users.get(cfg.db_path, steam64) is None:
        users.record_login(cfg.db_path, steam64, name, T0)


def _grant_badge(cfg, steam64: str, *, disabled: bool = False) -> None:
    _seed_user(cfg, steam64, "Badge")
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO grants (steam64, perm, granted_by, granted_at) "
            "VALUES (?, 'social.badge', ?, ?)",
            (steam64, OWNER, T0),
        )
        if disabled:
            conn.execute("UPDATE users SET disabled = 1 WHERE steam64 = ?", (steam64,))
        conn.commit()
    finally:
        conn.close()


def _disable_user(cfg, steam64: str) -> None:
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute("UPDATE users SET disabled = 1 WHERE steam64 = ?", (steam64,))
        conn.commit()
    finally:
        conn.close()


def _foryou_pages(client, *, as_value: str | None = None, limit: int = 20):
    pages: list[list[dict]] = []
    cursor = None
    for _ in range(limit):
        params: dict = {"tab": "foryou"}
        if cursor is not None:
            params["cursor"] = cursor
        if as_value is not None:
            params["as"] = as_value
        response = client.get("/api/social/feed", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        pages.append(page["posts"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    return pages


def _mk_post(store: SocialStore, author: str, body: str, at: float) -> int:
    return store.create_post(author, body=body, at=at)["id"]


def _insert_posts(cfg, rows: list[tuple[str, str, float]]) -> list[int]:
    """Inserta posts directamente en SQL (rápido para muchos) y devuelve sus ids."""
    conn = audit.connect(cfg.db_path)
    ids: list[int] = []
    try:
        for author, body, at in rows:
            cursor = conn.execute(
                "INSERT INTO social_posts (author, body, created_at) VALUES (?, ?, ?)",
                (author, body, int(at)),
            )
            ids.append(int(cursor.lastrowid or 0))
        conn.commit()
    finally:
        conn.close()
    return ids


def _seen_rows(cfg, steam64: str) -> set[tuple[int, int]]:
    conn = audit.connect(cfg.db_path)
    try:
        rows = conn.execute(
            "SELECT post_id, seen_at FROM social_seen WHERE steam64 = ?",
            (steam64,),
        ).fetchall()
    finally:
        conn.close()
    return {(int(row["post_id"]), int(row["seen_at"])) for row in rows}


def _raw_cursor(text: str) -> str:
    """Base64url sin relleno de `text`, para fabricar cursores raros en los tests."""
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


# -- permisos -----------------------------------------------------------------


def test_permissions_catalog_templates_and_owner_implicit() -> None:
    assert "social.official" in perms.PERMISSIONS
    assert "social.badge" in perms.PERMISSIONS
    for role, template in perms.ROLE_TEMPLATES.items():
        assert "social.official" not in template, role
        assert "social.badge" not in template, role
    owner_perms = perms.effective(frozenset(), True)
    assert {"social.official", "social.badge"} <= owner_perms
    assert not ({"social.official", "social.badge"} & perms.effective(frozenset(), False))


# -- cuenta oficial «Nexo» ----------------------------------------------------


def test_official_account_exists_and_handle_is_reserved(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    official = store.get_profile(OFFICIAL_ACCOUNT)
    assert official is not None
    assert official["steam64"] == "nexo"
    assert official["handle"] == OFFICIAL_HANDLE == "nexo"
    assert official["display_name"] == "Nexo"

    # Un jugador llamado «Nexo» recibe otra variante.
    assert handle_base("Nexo") != "nexo"
    _played(cfg, ALICE, "Nexo")
    profile = store.ensure_profile(
        ALICE, default_display_name="Nexo", at=T0
    )
    assert profile["handle"] != "nexo"
    assert profile["display_name"] == "Nexo"

    # PATCH a `nexo` está reservado: 409.
    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        response = _req(client, "PATCH", "/api/social/me", {"handle": "nexo"})
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "ese nombre de usuario está reservado"

    # Otro jugador tampoco puede tomarlo.
    _played(cfg, BOB, "Bob")
    with central_client(cfg, principal(steam64=BOB), clock=lambda: T0) as client:
        response = _req(client, "PATCH", "/api/social/me", {"handle": "nexo"})
        assert response.status_code == 409


def test_init_db_migrates_player_holding_nexo_and_is_idempotent(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    other_id = _mk_post(store, "someone", "post que sobrevive", T0 - 100)

    # Base simulada de la fase 2: sin fila oficial, `social_seen` no existía y
    # un jugador tenía el handle `nexo` con un cambio reciente.
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute("DELETE FROM social_profiles WHERE steam64 = ?", (OFFICIAL_ACCOUNT,))
        conn.execute("DROP TABLE social_seen")
        conn.execute(
            "INSERT INTO social_profiles "
            "(steam64, handle, display_name, bio, handle_changed_at, created_at) "
            "VALUES (?, 'nexo', 'Jugador Nexo', '', ?, ?)",
            (ALICE, int(T0 - 10), int(T0 - 1000)),
        )
        conn.commit()
    finally:
        conn.close()

    # Una mención @nexo anterior apunta al jugador (guarda su Steam64).
    mention_post = store.create_post("writer", body="hola @nexo", at=T0 - 50)
    assert mention_post["mentions"][0]["current_handle"] == "nexo"

    init_db(cfg.db_path)
    init_db(cfg.db_path)

    migrated = store.get_profile(ALICE)
    assert migrated is not None
    assert migrated["handle"] != "nexo"
    assert migrated["handle_changed_at"] is None
    # Puede elegir otro handle sin esperar 30 días.
    changed = store.update_profile(ALICE, handle="alice_nueva", at=T0 + 1)
    assert changed is not None and changed["handle"] == "alice_nueva"

    official = store.get_profile(OFFICIAL_ACCOUNT)
    assert official is not None and official["handle"] == "nexo"
    assert store.get_profile_by_handle("nexo")["steam64"] == OFFICIAL_ACCOUNT
    assert store.get_post(other_id)["body"] == "post que sobrevive"

    # Las menciones guardadas siguen apuntando al jugador.
    after = store.get_post(mention_post["id"])
    assert after is not None
    assert after["mentions"][0]["handle"] == "nexo"
    assert after["mentions"][0]["current_handle"] == "alice_nueva"
    assert after["mentions"][0]["display_name"] == "Jugador Nexo"

    conn = audit.connect(cfg.db_path)
    try:
        official_rows = conn.execute(
            "SELECT COUNT(*) AS n FROM social_profiles WHERE steam64 = ?",
            (OFFICIAL_ACCOUNT,),
        ).fetchone()
        seen_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'social_seen'"
        ).fetchone()
    finally:
        conn.close()
    assert int(official_rows["n"]) == 1
    assert seen_table is not None


# -- actuar como Nexo ---------------------------------------------------------


def test_acting_as_official_without_permission_is_403_everywhere(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, ALICE, "Alice")
    _profile(cfg, BOB, "Bob")
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    target_post = _mk_post(store, BOB, "post", T0 - 10)

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        checks = [
            ("GET", _as("/api/social/me"), None),
            ("GET", _as("/api/social/feed?tab=foryou"), None),
            ("GET", _as("/api/social/alerts"), None),
            ("GET", _as("/api/social/alerts/count"), None),
            ("GET", _as("/api/social/tags/dayz"), None),
            ("GET", _as("/api/social/media/1"), None),
            ("GET", _as("/api/social/handles?q=nexo"), None),
            ("GET", _as("/api/social/profiles/nexo"), None),
            ("GET", _as(f"/api/social/posts/{target_post}"), None),
            ("GET", _as(f"/api/social/posts/{target_post}/comments"), None),
            ("POST", _as("/api/social/posts"), {"body": "no"}),
            ("PATCH", _as("/api/social/me"), {"bio": "x"}),
            ("POST", _as(f"/api/social/posts/{target_post}/like"), {}),
            ("DELETE", _as(f"/api/social/posts/{target_post}/like"), {}),
            ("POST", _as(f"/api/social/posts/{target_post}/repost"), {}),
            ("DELETE", _as(f"/api/social/posts/{target_post}/repost"), {}),
            ("POST", _as("/api/social/follow/bob"), {}),
            ("DELETE", _as("/api/social/follow/bob"), {}),
            ("POST", _as(f"/api/social/posts/{target_post}/comments"), {"body": "x"}),
            ("POST", _as("/api/social/alerts/read"), {"all": True}),
        ]
        for method, path, payload in checks:
            response = _req(client, method, path, payload)
            assert response.status_code == 403, (method, path, response.text)
            assert response.json()["detail"] == "no puedes usar la cuenta oficial"

        # `as` solo admite `nexo`.
        for path in ("/api/social/me", "/api/social/feed?tab=foryou", "/api/social/alerts"):
            response = client.get(_as(path, "otro"))
            assert response.status_code == 422, (path, response.text)
        bad_post = _req(client, "POST", _as("/api/social/posts", "otro"), {"body": "x"})
        assert bad_post.status_code == 422


def test_acting_as_official_full_flow_alerts_and_audit(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, BOB, "Bob")
    clock = [T0]

    with central_client(cfg, principal(steam64=BOB), clock=lambda: clock[0]) as bob_client:
        bob_post = _req(bob_client, "POST", "/api/social/posts", {"body": "post de Bob"})
        assert bob_post.status_code == 201, bob_post.text
        bob_post_id = bob_post.json()["id"]

        with central_client(
            cfg, principal("social.official", steam64=OFF_USER), clock=lambda: clock[0]
        ) as client:
            # GET /me con as=nexo: perfil de Nexo.
            me = client.get("/api/social/me", params={"as": "nexo"})
            assert me.status_code == 200, me.text
            me_body = me.json()
            assert me_body["steam64"] == "nexo"
            assert me_body["handle"] == "nexo"
            assert me_body["display_name"] == "Nexo"
            assert me_body["acting_as_official"] is True
            assert me_body["can_act_as_official"] is True
            assert me_body["can_participate"] is True
            assert me_body["participate_reason"] == ""
            assert me_body["admin"] is False
            assert me_body["steam_avatar_url"] is None
            assert me_body["avatar_url"] is None
            assert me_body["official"] == {
                "steam64": "nexo",
                "handle": "nexo",
                "display_name": "Nexo",
                "avatar_url": None,
                "steam_avatar_url": None,
                "official": True,
                "admin": False,
            }

            # Publicar como Nexo (cuenta real que nunca ha jugado).
            created = _req(
                client,
                "POST",
                _as("/api/social/posts"),
                {"body": "hola desde Nexo"},
            )
            assert created.status_code == 201, created.text
            nexo_post = created.json()
            nexo_post_id = nexo_post["id"]
            assert nexo_post["author"]["steam64"] == "nexo"
            assert nexo_post["author"]["handle"] == "nexo"
            assert nexo_post["author"]["official"] is True
            assert nexo_post["author"]["admin"] is False
            assert nexo_post["author"]["steam_avatar_url"] is None
            assert nexo_post["can_delete"] is True

            # Comentar, dar like, compartir y seguir como Nexo.
            comment = _req(
                client,
                "POST",
                _as(f"/api/social/posts/{bob_post_id}/comments"),
                {"body": "comentario oficial"},
            )
            assert comment.status_code == 201, comment.text
            comment_body = comment.json()
            assert comment_body["author"]["steam64"] == "nexo"
            assert comment_body["author"]["official"] is True
            assert comment_body["can_delete"] is True
            comment_id = comment_body["id"]

            like = _req(client, "POST", _as(f"/api/social/posts/{bob_post_id}/like"))
            assert like.status_code == 200, like.text
            assert like.json() == {"liked": True, "like_count": 1}

            repost = _req(client, "POST", _as(f"/api/social/posts/{bob_post_id}/repost"))
            assert repost.status_code == 200, repost.text
            assert repost.json() == {"reposted": True, "repost_count": 1}

            follow = _req(client, "POST", _as("/api/social/follow/bob"))
            assert follow.status_code == 200, follow.text
            assert follow.json()["following"] is True

            viewed = client.get(
                f"/api/social/posts/{bob_post_id}", params={"as": "nexo"}
            ).json()
            assert viewed["liked_by_me"] is True
            assert viewed["reposted_by_me"] is True
            assert viewed["can_delete"] is False
            assert viewed["like_count"] == 1
            assert viewed["repost_count"] == 1
            assert viewed["comment_count"] == 1

            # Los campos «míos» de la cuenta real no se contaminan.
            real_view = client.get(f"/api/social/posts/{bob_post_id}").json()
            assert real_view["liked_by_me"] is False
            assert real_view["reposted_by_me"] is False
            real_post_view = client.get(f"/api/social/posts/{nexo_post_id}").json()
            assert real_post_view["can_delete"] is False
            nexo_own_view = client.get(
                f"/api/social/posts/{nexo_post_id}", params={"as": "nexo"}
            ).json()
            assert nexo_own_view["can_delete"] is True

            # Perfil y feed «Siguiendo» de Nexo.
            profile = client.get(
                "/api/social/profiles/bob", params={"as": "nexo"}
            ).json()
            assert profile["followed_by_me"] is True
            assert profile["posts"][0]["liked_by_me"] is True
            assert profile["posts"][0]["reposted_by_me"] is True
            real_profile = client.get("/api/social/profiles/bob").json()
            assert real_profile["followed_by_me"] is False
            following = client.get(
                "/api/social/feed", params={"tab": "following", "as": "nexo"}
            ).json()
            assert bob_post_id in [post["id"] for post in following["posts"]]
            real_following = client.get(
                "/api/social/feed", params={"tab": "following"}
            ).json()
            assert bob_post_id not in [post["id"] for post in real_following["posts"]]

            # PATCH /me cambia solo el perfil de Nexo; su handle no se cambia.
            edited = _req(
                client,
                "PATCH",
                _as("/api/social/me"),
                {
                    "display_name": "Nexo Oficial",
                    "bio": "cuenta oficial",
                    "avatar": _b64(PNG),
                },
            )
            assert edited.status_code == 200, edited.text
            edited_body = edited.json()
            assert edited_body["handle"] == "nexo"
            assert edited_body["display_name"] == "Nexo Oficial"
            assert edited_body["bio"] == "cuenta oficial"
            assert edited_body["avatar_url"] is not None
            assert edited_body["steam_avatar_url"] is None
            assert edited_body["acting_as_official"] is True

            bad_handle = _req(
                client, "PATCH", _as("/api/social/me"), {"handle": "otro_nexo"}
            )
            assert bad_handle.status_code == 409, bad_handle.text

            # GET /me sin `as`: cuenta real, con `can_act_as_official` y `official`.
            real_me = client.get("/api/social/me").json()
            assert real_me["steam64"] == OFF_USER
            assert real_me["acting_as_official"] is False
            assert real_me["can_act_as_official"] is True
            assert real_me["official"]["steam64"] == "nexo"
            assert real_me["official"]["display_name"] == "Nexo Oficial"
            assert real_me["official"]["official"] is True
            assert real_me["official"]["admin"] is False

            # Mención @nexo: el aviso es de Nexo y solo se ve con as=nexo.
            mention = _req(
                bob_client,
                "POST",
                "/api/social/posts",
                {"body": "hola @nexo"},
            )
            assert mention.status_code == 201, mention.text
            mention_id = mention.json()["id"]
            own_alerts = client.get("/api/social/alerts", params={"as": "nexo"}).json()
            mention_items = [
                item
                for item in own_alerts["items"]
                if item["kind"] == "mention" and item["post_id"] == mention_id
            ]
            assert len(mention_items) == 1
            assert mention_items[0]["actor"]["steam64"] == BOB
            assert mention_items[0]["actor"]["official"] is False
            assert mention_items[0]["actor"]["admin"] is False
            real_alerts = client.get("/api/social/alerts").json()
            assert mention_id not in [item["post_id"] for item in real_alerts["items"]]
            assert client.get(
                "/api/social/alerts/count", params={"as": "nexo"}
            ).json()["unread"] >= 1
            assert client.get("/api/social/alerts/count").json()["unread"] == 0
            marked = _req(
                client, "POST", _as("/api/social/alerts/read"), {"all": True}
            )
            assert marked.status_code == 200, marked.text
            assert marked.json()["unread"] == 0
            after_read = client.get(
                "/api/social/alerts", params={"as": "nexo"}
            ).json()
            assert all(item["read"] for item in after_read["items"])

            # Editar y borrar el post de Nexo, y quitar like/repost/seguir.
            edited_post = _req(
                client,
                "PATCH",
                _as(f"/api/social/posts/{nexo_post_id}"),
                {"body": "editado por Nexo"},
            )
            assert edited_post.status_code == 200, edited_post.text
            assert edited_post.json()["body"] == "editado por Nexo"
            deleted_post = _req(
                client, "DELETE", _as(f"/api/social/posts/{nexo_post_id}")
            )
            assert deleted_post.status_code == 200, deleted_post.text
            deleted_comment = _req(
                client, "DELETE", _as(f"/api/social/comments/{comment_id}")
            )
            assert deleted_comment.status_code == 200, deleted_comment.text
            unlike = _req(
                client, "DELETE", _as(f"/api/social/posts/{bob_post_id}/like")
            )
            assert unlike.status_code == 200, unlike.text
            unrepost = _req(
                client, "DELETE", _as(f"/api/social/posts/{bob_post_id}/repost")
            )
            assert unrepost.status_code == 200, unrepost.text
            unfollow = _req(client, "DELETE", _as("/api/social/follow/bob"))
            assert unfollow.status_code == 200, unfollow.text

    # Auditoría: actor real y `as=nexo` en todas las escrituras como Nexo.
    rows = audit.query(cfg.db_path, limit=500)
    nexo_rows = [
        row
        for row in rows
        if row["steam64"] == OFF_USER and "as=nexo" in row["detail"]
    ]
    actions = {row["action"] for row in nexo_rows}
    expected = {
        "social_post_create",
        "social_post_edit",
        "social_post_delete",
        "social_comment_create",
        "social_comment_delete",
        "social_like",
        "social_unlike",
        "social_repost",
        "social_unrepost",
        "social_follow",
        "social_unfollow",
        "social_profile_update",
        "social_alerts_read",
    }
    assert expected <= actions, expected - actions
    # Ninguna de las acciones nuevas se registra para un jugador normal.
    normal_like = [
        row for row in rows if row["action"] == "social_like" and row["steam64"] != OFF_USER
    ]
    assert normal_like == []


def test_acting_as_official_uses_the_nexo_rate_bucket(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, OFF_USER, "Real")
    with central_client(
        cfg, principal("social.official", steam64=OFF_USER), clock=lambda: T0
    ) as client:
        for index in range(10):
            response = _req(
                client,
                "POST",
                _as("/api/social/posts"),
                {"body": f"nexo {index}"},
            )
            assert response.status_code == 201, (index, response.text)
        blocked = _req(
            client, "POST", _as("/api/social/posts"), {"body": "nexo 11"}
        )
        assert blocked.status_code == 429
        assert "10 por hora" in blocked.json()["detail"]
        # El cubo de la cuenta real no se ha tocado.
        real = _req(client, "POST", "/api/social/posts", {"body": "real"})
        assert real.status_code == 201, real.text
        assert real.json()["author"]["steam64"] == OFF_USER


def test_acting_as_official_bypasses_played_and_mute(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    _played(cfg, UNPLAYED, "Silenciado")
    store.ensure_profile(UNPLAYED, default_display_name="Silenciado", at=T0)
    store.mute(UNPLAYED, 1, "prueba", at=T0)

    with central_client(
        cfg, principal("social.official", steam64=UNPLAYED), clock=lambda: T0
    ) as client:
        real = _req(client, "POST", "/api/social/posts", {"body": "real"})
        assert real.status_code == 403
        assert "silenciada" in real.json()["detail"]
        as_nexo = _req(
            client, "POST", _as("/api/social/posts"), {"body": "como Nexo"}
        )
        assert as_nexo.status_code == 201, as_nexo.text
        assert as_nexo.json()["author"]["steam64"] == "nexo"

    # Una cuenta real que nunca ha jugado ni está silenciada: igual.
    with central_client(
        cfg, principal("social.official", steam64=OFF_USER), clock=lambda: T0
    ) as client:
        real = _req(client, "POST", "/api/social/posts", {"body": "real"})
        assert real.status_code == 403
        assert "jugado" in real.json()["detail"]
        as_nexo = _req(
            client, "POST", _as("/api/social/posts"), {"body": "como Nexo 2"}
        )
        assert as_nexo.status_code == 201, as_nexo.text


def test_moderation_and_reports_ignore_as_and_official_cannot_be_muted(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, BOB, "Bob")
    _played(cfg, ALICE, "Alice")

    with central_client(cfg, principal(steam64=BOB), clock=lambda: T0) as client:
        first = _req(client, "POST", "/api/social/posts", {"body": "uno"}).json()
        second = _req(client, "POST", "/api/social/posts", {"body": "dos"}).json()

    with central_client(
        cfg, principal("social.moderate", steam64=MOD), clock=lambda: T0
    ) as mod:
        reports = mod.get("/api/social/reports", params={"as": "nexo"})
        assert reports.status_code == 200, reports.text
        hidden = _req(
            mod, "POST", _as(f"/api/social/posts/{first['id']}/hide"), {}
        )
        assert hidden.status_code == 200, hidden.text
        assert hidden.json()["hidden"] is True
        mute = _req(
            mod,
            "POST",
            _as("/api/social/mute/nexo"),
            {"hours": 1, "reason": "porque sí"},
        )
        assert mute.status_code == 409, mute.text
        assert mute.json()["detail"] == "la cuenta oficial no se puede silenciar"

    # Denunciar ignora `as`: la hace la cuenta real, aunque no tenga el permiso.
    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        report = _req(
            client,
            "POST",
            _as("/api/social/reports"),
            {"post_id": second["id"], "reason": "spam"},
        )
        assert report.status_code == 201, report.text
        assert report.json()["reporter"] == ALICE
        denied = client.get("/api/social/reports", params={"as": "nexo"})
        assert denied.status_code == 403


def test_hidden_official_post_is_visible_when_acting_as_nexo(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _played(cfg, ALICE, "Alice")

    with central_client(
        cfg, principal("social.official", steam64=OFF_USER), clock=lambda: T0
    ) as client:
        post = _req(
            client, "POST", _as("/api/social/posts"), {"body": "oficial oculto"}
        ).json()
        post_id = post["id"]

    with central_client(
        cfg, principal("social.moderate", steam64=MOD), clock=lambda: T0
    ) as mod:
        response = _req(
            mod, "POST", _as(f"/api/social/posts/{post_id}/hide"), {}
        )
        assert response.status_code == 200, response.text

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        assert client.get(f"/api/social/posts/{post_id}").status_code == 404
        recent = client.get("/api/social/feed", params={"tab": "recent"}).json()
        assert post_id not in [item["id"] for item in recent["posts"]]
        pages = _foryou_pages(client)
        all_ids = [item["id"] for page in pages for item in page]
        assert post_id not in all_ids

    with central_client(
        cfg, principal("social.official", steam64=OFF_USER), clock=lambda: T0
    ) as client:
        assert client.get(f"/api/social/posts/{post_id}").status_code == 404
        acting = client.get(
            f"/api/social/posts/{post_id}", params={"as": "nexo"}
        )
        assert acting.status_code == 200, acting.text
        assert acting.json()["hidden"] is True
        recent = client.get(
            "/api/social/feed", params={"tab": "recent", "as": "nexo"}
        ).json()
        assert post_id in [item["id"] for item in recent["posts"]]

    # En «Para ti» los ocultos no salen ni para moderadores.
    with central_client(
        cfg, principal("social.moderate", steam64=MOD), clock=lambda: T0
    ) as mod:
        pages = _foryou_pages(mod)
        all_ids = [item["id"] for page in pages for item in page]
        assert post_id not in all_ids


# -- etiqueta Admin y marca de oficial ---------------------------------------


def test_author_admin_and_official_flags_everywhere(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    for steam64, name in ((ALICE, "Alice"), (OWNER, "Owner"), (BADGE, "Badge")):
        _played(cfg, steam64, name)
    _grant_badge(cfg, BADGE)

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        alice_post = _req(client, "POST", "/api/social/posts", {"body": "de alice"})
        assert alice_post.status_code == 201, alice_post.text
        alice_post_id = alice_post.json()["id"]
        assert alice_post.json()["author"]["admin"] is False
        assert alice_post.json()["author"]["official"] is False

    with central_client(cfg, principal(steam64=BADGE), clock=lambda: T0) as client:
        badge_post = _req(client, "POST", "/api/social/posts", {"body": "de badge"}).json()
        assert badge_post["author"]["admin"] is True
        assert badge_post["author"]["official"] is False
        badge_post_id = badge_post["id"]
        comment = _req(
            client,
            "POST",
            f"/api/social/posts/{alice_post_id}/comments",
            {"body": "comentario badge"},
        )
        assert comment.status_code == 201, comment.text
        assert comment.json()["author"]["admin"] is True
        badge_comment_id = comment.json()["id"]
        repost = _req(client, "POST", f"/api/social/posts/{alice_post_id}/repost")
        assert repost.status_code == 200, repost.text
        follow = _req(client, "POST", "/api/social/follow/alice")
        assert follow.status_code == 200, follow.text

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        quote = _req(
            client,
            "POST",
            "/api/social/posts",
            {"body": "cita a badge", "quote_of": badge_post_id},
        )
        assert quote.status_code == 201, quote.text
        quote_id = quote.json()["id"]
        assert quote.json()["quote"]["author"]["admin"] is True

    with central_client(cfg, principal(steam64=OWNER), clock=lambda: T0) as client:
        owner_post = _req(client, "POST", "/api/social/posts", {"body": "de owner"})
        assert owner_post.status_code == 201, owner_post.text
        assert owner_post.json()["author"]["admin"] is True
        assert owner_post.json()["author"]["official"] is False

    store = SocialStore(cfg.db_path, clock=lambda: T0)
    nexo_post_id = _mk_post(store, OFFICIAL_ACCOUNT, "de Nexo", T0)

    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        # Posts y cita.
        post_view = client.get(f"/api/social/posts/{badge_post_id}").json()
        assert post_view["author"]["admin"] is True
        assert post_view["author"]["official"] is False
        quote_view = client.get(f"/api/social/posts/{quote_id}").json()
        assert quote_view["quote"]["author"]["admin"] is True
        assert quote_view["author"]["admin"] is False
        nexo_view = client.get(f"/api/social/posts/{nexo_post_id}").json()
        assert nexo_view["author"]["official"] is True
        assert nexo_view["author"]["admin"] is False
        owner_view = client.get(f"/api/social/posts/{owner_post.json()['id']}").json()
        assert owner_view["author"]["admin"] is True

        # Comentarios.
        comments = client.get(f"/api/social/posts/{alice_post_id}/comments").json()
        found = [item for item in comments["comments"] if item["id"] == badge_comment_id]
        assert found and found[0]["author"]["admin"] is True

        # Perfiles.
        badge_profile = client.get("/api/social/profiles/badge").json()
        assert badge_profile["admin"] is True
        assert badge_profile["official"] is False
        nexo_profile = client.get("/api/social/profiles/nexo").json()
        assert nexo_profile["official"] is True
        assert nexo_profile["admin"] is False
        # `reposted_by` en el perfil (repost de Badge a un post de Alice).
        repost_items = [
            item
            for item in badge_profile["posts"]
            if item["reposted_by"] is not None
        ]
        assert repost_items
        assert repost_items[0]["reposted_by"]["steam64"] == BADGE
        assert repost_items[0]["reposted_by"]["admin"] is True

        # `actor` de los avisos.
        alerts = client.get("/api/social/alerts").json()["items"]
        badge_alerts = [
            item for item in alerts if item["actor"]["steam64"] == BADGE
        ]
        assert badge_alerts
        assert all(item["actor"]["admin"] is True for item in badge_alerts)
        assert all(item["actor"]["official"] is False for item in badge_alerts)

        # Autocompletado.
        by_badge = client.get("/api/social/handles", params={"q": "badge"}).json()["items"]
        assert by_badge and by_badge[0]["handle"] == "badge"
        assert by_badge[0]["admin"] is True
        assert by_badge[0]["official"] is False
        by_nexo = client.get("/api/social/handles", params={"q": "nexo"}).json()["items"]
        nexo_item = [item for item in by_nexo if item["handle"] == "nexo"]
        assert nexo_item and nexo_item[0]["official"] is True
        assert nexo_item[0]["admin"] is False

        # Denuncias (post y comentario).
        report_post = _req(
            client,
            "POST",
            "/api/social/reports",
            {"post_id": badge_post_id, "reason": "spam"},
        )
        assert report_post.status_code == 201, report_post.text
        assert report_post.json()["post"]["author"]["admin"] is True
        report_comment = _req(
            client,
            "POST",
            "/api/social/reports",
            {"comment_id": badge_comment_id, "reason": "spam"},
        )
        assert report_comment.status_code == 201, report_comment.text
        assert report_comment.json()["comment"]["author"]["admin"] is True

    with central_client(
        cfg, principal("social.moderate", steam64=MOD), clock=lambda: T0
    ) as mod:
        queue = mod.get("/api/social/reports", params={"state": "open"}).json()
        reports = queue["reports"]
        post_report = [
            item
            for item in reports
            if item["kind"] == "post" and item["post_id"] == badge_post_id
        ]
        comment_report = [
            item for item in reports if item["comment_id"] == badge_comment_id
        ]
        assert len(post_report) == 1 and post_report[0]["post"]["author"]["admin"] is True
        assert len(comment_report) == 1
        assert comment_report[0]["comment"]["author"]["admin"] is True

    # Usuario con `social.badge` pero deshabilitado: deja de ser admin.
    _disable_user(cfg, BADGE)
    with central_client(cfg, principal(steam64=ALICE), clock=lambda: T0) as client:
        post_view = client.get(f"/api/social/posts/{badge_post_id}").json()
        assert post_view["author"]["admin"] is False
        quote_view = client.get(f"/api/social/posts/{quote_id}").json()
        assert quote_view["quote"]["author"]["admin"] is False
        comments = client.get(f"/api/social/posts/{alice_post_id}/comments").json()
        found = [item for item in comments["comments"] if item["id"] == badge_comment_id]
        assert found and found[0]["author"]["admin"] is False
        badge_profile = client.get("/api/social/profiles/badge").json()
        assert badge_profile["admin"] is False
        alerts = client.get("/api/social/alerts").json()["items"]
        badge_alerts = [item for item in alerts if item["actor"]["steam64"] == BADGE]
        assert badge_alerts and all(item["actor"]["admin"] is False for item in badge_alerts)
        by_badge = client.get("/api/social/handles", params={"q": "badge"}).json()["items"]
        assert by_badge and by_badge[0]["admin"] is False

    # Dueño y Nexo siempre: dueño admin; Nexo oficial y no admin.
    assert post_view["author"]["official"] is False
    assert nexo_view["author"]["official"] is True
    assert owner_view["author"]["admin"] is True


def test_me_exposes_official_fields(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        me = client.get("/api/social/me").json()
        assert me["can_act_as_official"] is False
        assert me["official"] is None
        assert me["acting_as_official"] is False
        assert me["admin"] is False

    with central_client(
        cfg, principal("social.official", steam64=OFF_USER), clock=lambda: T0
    ) as client:
        me = client.get("/api/social/me").json()
        assert me["steam64"] == OFF_USER
        assert me["can_act_as_official"] is True
        assert me["acting_as_official"] is False
        assert me["official"]["steam64"] == "nexo"
        assert me["official"]["official"] is True
        assert me["official"]["admin"] is False
        assert me["can_participate"] is False

        acting = client.get("/api/social/me", params={"as": "nexo"}).json()
        assert acting["steam64"] == "nexo"
        assert acting["acting_as_official"] is True
        assert acting["can_participate"] is True
        assert acting["participate_reason"] == ""
        assert acting["admin"] is False
        assert acting["official"]["steam64"] == "nexo"


# -- «Para ti» -----------------------------------------------------------------


def test_foryou_pinned_window_unseen_and_none_for_nexo(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    clock = [T0]
    store = SocialStore(cfg.db_path, clock=lambda: clock[0])
    out_of_window = _mk_post(store, OFFICIAL_ACCOUNT, "viejo", T0 - 3 * 86400 - 5)
    edge = _mk_post(store, OFFICIAL_ACCOUNT, "borde", T0 - 3 * 86400)
    seen_before = _mk_post(store, OFFICIAL_ACCOUNT, "visto antes", T0 - 300)
    fresh = _mk_post(store, OFFICIAL_ACCOUNT, "nuevo", T0 - 200)
    normal = _mk_post(store, ALICE, "normal", T0 - 100)

    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
            (VIEWER, seen_before, int(T0 - 1000)),
        )
        conn.commit()
    finally:
        conn.close()

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: clock[0]) as client:
        first = client.get("/api/social/feed", params={"tab": "foryou"})
        assert first.status_code == 200, first.text
        page = first.json()
        posts = page["posts"]
        assert [post["id"] for post in posts if post["pinned"]] == [fresh]
        assert posts[0]["id"] == fresh
        assert posts[0]["reposted_by"] is None
        assert all("pinned" in post for post in posts)
        all_pages = _foryou_pages(client)
        page1_ids = {post["id"] for post in all_pages[0]}
        assert fresh in page1_ids
        ids = {post["id"] for page in all_pages for post in page}
        assert {out_of_window, edge, seen_before, fresh, normal} <= ids
        pinned_all = [post["id"] for page in all_pages for post in page if post["pinned"]]
        assert pinned_all == [fresh]

        # Al servirlos se anotan en `social_seen` con seen_at = t0.
        conn = audit.connect(cfg.db_path)
        try:
            row = conn.execute(
                "SELECT seen_at FROM social_seen WHERE steam64 = ? AND post_id = ?",
                (VIEWER, fresh),
            ).fetchone()
            normal_row = conn.execute(
                "SELECT 1 FROM social_seen WHERE steam64 = ? AND post_id = ?",
                (VIEWER, normal),
            ).fetchone()
        finally:
            conn.close()
        assert row is not None and int(row["seen_at"]) == int(T0)
        assert normal_row is None

        # Mismo t0 (misma primera página): sigue fijado.
        repeat = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        assert [post["id"] for post in repeat["posts"] if post["pinned"]] == [fresh]

        # Primera página posterior (t0 + 1): ya no está fijado.
        clock[0] = T0 + 1
        later_pages = _foryou_pages(client)
        later_all = [post for page in later_pages for post in page]
        assert not any(post["pinned"] for post in later_all)
        assert fresh in [post["id"] for post in later_all]

    # Quien mira es Nexo: nunca hay fijados.
    with central_client(
        cfg, principal(steam64=OFFICIAL_ACCOUNT), clock=lambda: T0
    ) as client:
        pages = _foryou_pages(client)
        all_posts = [post for page in pages for post in page]
        assert not any(post["pinned"] for post in all_posts)
        assert normal in [post["id"] for post in all_posts]


def test_foryou_recommended_scoring_formula_exact_order(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    p1 = _mk_post(store, "a", "post uno", T0 - 3600)
    p2 = _mk_post(store, "b", "post dos", T0 - 7200)
    p3 = _mk_post(store, "c", "post tres", T0 - 1800)

    # p1: 2 likes, 1 repost, 2 comentarios.
    store.set_like(p1, "l1", True, at=T0 - 100)
    store.set_like(p1, "l2", True, at=T0 - 100)
    store.set_repost(p1, "r1", True, at=T0 - 100)
    store.create_comment(p1, "c1", body="uno", at=T0 - 100)
    store.create_comment(p1, "c2", body="dos", at=T0 - 100)
    # p2: 1 like, sin reposts ni comentarios.
    store.set_like(p2, "l3", True, at=T0 - 100)
    # p3: un like posterior a t0 no cuenta.
    store.set_like(p3, "l4", True, at=T0 + 100)

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        page = client.get("/api/social/feed", params={"tab": "foryou"}).json()

    scores = {
        p1: (2 + 2 * 1 + 1.5 * 2 + 1) / ((1 + 2) ** 1.5),
        p2: (1 + 1) / ((2 + 2) ** 1.5),
        p3: 1 / ((0.5 + 2) ** 1.5),
    }
    expected = sorted(
        [(p1, T0 - 3600), (p2, T0 - 7200), (p3, T0 - 1800)],
        key=lambda item: (-scores[item[0]], -item[1], -item[0]),
    )
    assert [post["id"] for post in page["posts"]] == [item[0] for item in expected]
    assert [post["id"] for post in page["posts"]] == [p1, p3, p2]


def test_foryou_two_posts_per_author_per_page_and_carry_over(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    for index in range(10):
        author = f"b{index}"
        _mk_post(store, author, f"{author}-1", T0 - 100)
        _mk_post(store, author, f"{author}-2", T0 - 100)
    a_posts = [_mk_post(store, "a", f"a-{index}", T0 - 100) for index in range(5)]

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        pages = _foryou_pages(client)

    flat = [post for page in pages for post in page]
    ids = [post["id"] for post in flat]
    assert len(ids) == 25
    assert len(set(ids)) == 25
    # Con 10 autores de 2 posts y uno de 5: la primera página respeta el tope
    # por autor; la segunda se completa con los aplazados (el autor de 5 lleva
    # 3) antes de pasar a los anteriores.
    assert [len(page) for page in pages] == [20, 5]
    first_per_author: dict[str, int] = {}
    for post in pages[0]:
        author_id = post["author"]["steam64"]
        first_per_author[author_id] = first_per_author.get(author_id, 0) + 1
    assert all(count <= 2 for count in first_per_author.values())
    # Los posts de «a» que no cupieron pasan en su orden a la página siguiente.
    a_sequence = [post["id"] for post in flat if post["id"] in a_posts]
    assert a_sequence == list(reversed(a_posts))
    assert len([post for post in pages[0] if post["id"] in a_posts]) == 2
    assert len([post for post in pages[1] if post["id"] in a_posts]) == 3


def test_foryou_page_fills_with_deferred_when_only_one_author_remains(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    recent = [
        _mk_post(store, "a", f"a-{index}", T0 - 100 - index) for index in range(30)
    ]
    older = [
        _mk_post(store, "b", f"viejo-{index}", T0 - 8 * 86400 - index)
        for index in range(5)
    ]

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        pages = _foryou_pages(client)

    assert [len(page) for page in pages] == [20, 15]
    assert [post["id"] for post in pages[0]] == recent[:20]
    assert all(post["author"]["steam64"] == "a" for post in pages[0])
    # La segunda página: los 10 restantes del autor y después los 5 anteriores.
    assert [post["id"] for post in pages[1]] == recent[20:] + older


def test_foryou_affinity_boosts_matching_hashtags(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    # Etiquetas propias de v1.
    _mk_post(store, "v1", "mi post #dayz", T0 - 1000)
    p_match = _mk_post(store, "a", "con #dayz", T0 - 100)
    p_other = _mk_post(store, "b", "con #otro", T0 - 100)
    with central_client(cfg, principal(steam64="v1"), clock=lambda: T0) as client:
        page = client.get("/api/social/feed", params={"tab": "foryou"}).json()
    assert page["posts"][0]["id"] == p_match
    assert [post["id"] for post in page["posts"][:2]] == [p_match, p_other]

    # Las etiquetas de los posts a los que doy like también cuentan.
    seed = _mk_post(store, "c", "antiguo #arma", T0 - 40 * 86400)
    store.set_like(seed, "v2", True, at=T0 - 500)
    p_match2 = _mk_post(store, "d", "también #arma", T0 - 100)
    p_plain = _mk_post(store, "e", "sin #nada", T0 - 100)
    with central_client(cfg, principal(steam64="v2"), clock=lambda: T0) as client:
        page2 = client.get("/api/social/feed", params={"tab": "foryou"}).json()
    assert page2["posts"][0]["id"] == p_match2
    assert [post["id"] for post in page2["posts"][:2]] == [p_match2, p_plain]


def test_foryou_excludes_own_and_hidden_even_for_moderators(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    own = _mk_post(store, VIEWER, "mío", T0 - 100)
    hidden = _mk_post(store, "other", "oculto", T0 - 100)
    visible = _mk_post(store, "third", "visible", T0 - 100)
    store.set_hidden(hidden, "mod", True, at=T0 - 50)

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        page = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        ids = [post["id"] for post in page["posts"]]
        assert visible in ids
        assert own not in ids
        assert hidden not in ids

    with central_client(
        cfg, principal("social.moderate", steam64=MOD), clock=lambda: T0
    ) as mod:
        page = mod.get("/api/social/feed", params={"tab": "foryou"}).json()
        ids = [post["id"] for post in page["posts"]]
        assert hidden not in ids
        assert visible in ids
        assert own in ids


def test_foryou_older_segment_after_recommended(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    recent = _mk_post(store, "a", "reciente", T0 - 86400)
    older = [
        _mk_post(store, "b", f"viejo {index}", T0 - 8 * 86400 - index)
        for index in range(4)
    ]
    oldest = _mk_post(store, "c", "el más viejo", T0 - 9 * 86400)

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        page = client.get("/api/social/feed", params={"tab": "foryou"}).json()
    ids = [post["id"] for post in page["posts"]]
    # Orden exacto: reciente y luego los anteriores de más nuevo a más viejo.
    assert ids[0] == recent
    assert ids[1:5] == older
    assert ids[5] == oldest
    assert len(ids) == 6
    assert all(post["pinned"] is False for post in page["posts"])


def test_foryou_stability_across_pages_with_mutations(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    authors = [f"u{index:02d}" for index in range(23)]
    created: list[int] = []
    for index in range(45):
        created.append(
            _mk_post(store, authors[index % 23], f"post {index}", T0 - 100)
        )

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        pages = _foryou_pages(client)
        expected = [[post["id"] for post in page] for page in pages]
        assert [len(page) for page in expected] == [20, 20, 5]

        # Cambios posteriores a t0: un post nuevo, un like en la última página.
        new_post = _mk_post(store, "nuevo", "después de t0", T0 + 5)
        store.set_like(expected[2][0], "tarde", True, at=T0 + 5)

        # Un borrado y una ocultación después de t0 en la segunda página.
        deleted_id = expected[1][0]
        hidden_id = expected[1][5]
        store.delete_post(deleted_id, at=T0 + 1)
        store.set_hidden(hidden_id, "mod", True, at=T0 + 1)

        first = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        assert [post["id"] for post in first["posts"]] == expected[0]
        second = client.get(
            "/api/social/feed",
            params={"tab": "foryou", "cursor": first["next_cursor"]},
        ).json()
        expected_second = [
            post_id
            for post_id in expected[1]
            if post_id not in {deleted_id, hidden_id}
        ]
        assert [post["id"] for post in second["posts"]] == expected_second
        assert len(second["posts"]) == 18  # sale con menos de 20, sin desplazar
        third = client.get(
            "/api/social/feed",
            params={"tab": "foryou", "cursor": second["next_cursor"]},
        ).json()
        assert [post["id"] for post in third["posts"]] == expected[2]
        assert third["next_cursor"] is None

        all_ids = (
            [post["id"] for post in first["posts"]]
            + [post["id"] for post in second["posts"]]
            + [post["id"] for post in third["posts"]]
        )
        assert len(all_ids) == len(set(all_ids)) == 43
        assert new_post not in all_ids
        assert deleted_id not in all_ids and hidden_id not in all_ids
        assert set(all_ids) == set(created) - {deleted_id, hidden_id}


def test_foryou_invalid_cursor_is_400_and_readable_without_playing(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(steam64=UNPLAYED), clock=lambda: T0) as client:
        assert client.get("/api/social/feed", params={"tab": "foryou"}).status_code == 200
        bad = client.get(
            "/api/social/feed", params={"tab": "foryou", "cursor": "basura"}
        )
        assert bad.status_code == 400


def test_foryou_cleans_social_seen_old_rows_once_per_hour(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    clock = [T0]
    store = SocialStore(cfg.db_path, clock=lambda: clock[0])
    nexo_post = _mk_post(store, OFFICIAL_ACCOUNT, "oficial", T0 - 100)
    normal_post = _mk_post(store, "other", "normal", T0 - 50)
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
            (VIEWER, 9001, int(T0 - 31 * 86400)),
        )
        conn.execute(
            "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
            (VIEWER, 9002, int(T0 - 100)),
        )
        conn.commit()
    finally:
        conn.close()

    store.feed("foryou", (VIEWER, False))

    def _seen_ids() -> set[int]:
        conn = audit.connect(cfg.db_path)
        try:
            rows = conn.execute("SELECT post_id FROM social_seen WHERE steam64 = ?", (VIEWER,)).fetchall()
        finally:
            conn.close()
        return {int(row["post_id"]) for row in rows}

    ids = _seen_ids()
    assert 9001 not in ids  # más de 30 días
    assert 9002 in ids
    assert nexo_post in ids  # recién servido como fijado
    assert normal_post not in ids  # en `social_seen` solo se anotan de Nexo
    conn = audit.connect(cfg.db_path)
    try:
        seen_at = conn.execute(
            "SELECT seen_at FROM social_seen WHERE steam64 = ? AND post_id = ?",
            (VIEWER, nexo_post),
        ).fetchone()
    finally:
        conn.close()
    assert int(seen_at["seen_at"]) == int(T0)

    # Otra fila vieja: a los 30 minutos no se limpia (máx. una vez por hora).
    conn = audit.connect(cfg.db_path)
    try:
        conn.execute(
            "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
            (VIEWER, 9003, int(T0 - 40 * 86400)),
        )
        conn.commit()
    finally:
        conn.close()
    clock[0] = T0 + 1800
    store.feed("foryou", (VIEWER, False))
    assert 9003 in _seen_ids()
    clock[0] = T0 + 3700
    store.feed("foryou", (VIEWER, False))
    assert 9003 not in _seen_ids()


def test_foryou_future_cursor_is_400_and_leaves_social_seen_intact(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    pinned = _mk_post(store, OFFICIAL_ACCOUNT, "fijado", T0 - 100)
    _mk_post(store, "a", "normal", T0 - 50)

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        first = client.get("/api/social/feed", params={"tab": "foryou"})
        assert first.status_code == 200, first.text
        assert pinned in [post["id"] for post in first.json()["posts"] if post["pinned"]]
        # Una marca caducada que se borraría si la limpieza usara el t0 del cursor.
        conn = audit.connect(cfg.db_path)
        try:
            conn.execute(
                "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
                (VIEWER, 9001, int(T0 - 31 * 86400)),
            )
            conn.commit()
        finally:
            conn.close()
        before = _seen_rows(cfg, VIEWER)
        assert pinned in {post_id for post_id, _ in before}
        assert 9001 in {post_id for post_id, _ in before}

        future = int(T0 + 10 * 86400)
        for crafted in (
            encode_foryou_page_cursor(future, 1),
            encode_foryou_page_cursor(future, 0),
            encode_foryou_after_cursor(future, future - 8 * 86400, 1),
        ):
            bad = client.get(
                "/api/social/feed", params={"tab": "foryou", "cursor": crafted}
            )
            assert bad.status_code == 400, bad.text
            assert bad.json()["detail"] == "cursor inválido"
        # Ni se limpia social_seen ni se anota nada con el t0 fabricado.
        assert _seen_rows(cfg, VIEWER) == before


def test_foryou_cleanup_measures_retention_from_now_not_from_cursor_t0(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    clock = [T0 - 3700]
    SocialStore(cfg.db_path, clock=lambda: clock[0])  # crea el esquema
    _insert_posts(
        cfg,
        [(f"u{index:02d}", f"post {index}", T0 - 7200 - index) for index in range(25)],
    )

    with central_client(
        cfg, principal(steam64=VIEWER), clock=lambda: clock[0]
    ) as client:
        first = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        assert len(first["posts"]) == 20
        cursor = first["next_cursor"]
        assert cursor is not None
        conn = audit.connect(cfg.db_path)
        try:
            # 30 días y 30 minutos antes de ahora (T0): con la hora del cursor
            # (T0 − 3700) aún sobreviviría; con la hora actual, no.
            conn.execute(
                "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
                (VIEWER, 9001, int(T0 - 30 * 86400 - 1800)),
            )
            conn.execute(
                "INSERT INTO social_seen (steam64, post_id, seen_at) VALUES (?, ?, ?)",
                (VIEWER, 9002, int(T0 - 30 * 86400 + 100)),
            )
            conn.commit()
        finally:
            conn.close()
        clock[0] = T0
        second = client.get(
            "/api/social/feed", params={"tab": "foryou", "cursor": cursor}
        )
        assert second.status_code == 200, second.text

    remaining = {post_id for post_id, _ in _seen_rows(cfg, VIEWER)}
    assert 9001 not in remaining
    assert 9002 in remaining


def test_foryou_comment_counts_are_as_of_t0(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    posts = [
        _mk_post(store, f"a{index:02d}", f"post {index}", T0 - 100)
        for index in range(25)
    ]
    # Un comentario en el primero y otro en el segundo: con ellos por delante del
    # resto (por id desc) en el orden; sin ellos, pasarían al final.
    deleted_comment = store.create_comment(posts[0], "x", body="uno", at=T0 - 50)
    hidden_comment = store.create_comment(posts[1], "y", body="dos", at=T0 - 50)
    assert deleted_comment is not None and hidden_comment is not None

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        first = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        cursor = first["next_cursor"]
        assert cursor is not None
        second = client.get(
            "/api/social/feed", params={"tab": "foryou", "cursor": cursor}
        ).json()
        page0_ids = [post["id"] for post in first["posts"]]
        page1_ids = [post["id"] for post in second["posts"]]
        assert page0_ids[:2] == [posts[1], posts[0]]
        assert page0_ids + page1_ids == (
            [posts[1], posts[0]] + list(reversed(posts[2:]))
        )
        assert second["next_cursor"] is None

        # Después de t0 se borra un comentario y se oculta otro.
        store.delete_comment(int(deleted_comment["id"]), at=T0 + 1)
        store.set_comment_hidden(int(hidden_comment["id"]), "mod", True, at=T0 + 1)

        # Las páginas con el mismo t0 no cambian.
        same0 = client.get(
            "/api/social/feed",
            params={"tab": "foryou", "cursor": encode_foryou_page_cursor(int(T0), 0)},
        )
        same1 = client.get(
            "/api/social/feed", params={"tab": "foryou", "cursor": cursor}
        )
        assert same0.status_code == 200, same0.text
        assert same1.status_code == 200, same1.text
        assert [post["id"] for post in same0.json()["posts"]] == page0_ids
        assert [post["id"] for post in same1.json()["posts"]] == page1_ids
        assert same1.json()["next_cursor"] is None


def test_foryou_older_pages_by_keyset_two_recommended_and_130_older(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    r1 = _mk_post(store, "a", "reciente uno", T0 - 200)
    r2 = _mk_post(store, "b", "reciente dos", T0 - 100)
    older_ids = _insert_posts(
        cfg,
        [("old", f"antiguo {index}", T0 - 8 * 86400 - index) for index in range(130)],
    )

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        pages = _foryou_pages(client, limit=30)

    flat = [post["id"] for page in pages for post in page]
    assert [len(page) for page in pages] == [20, 20, 20, 20, 20, 20, 12]
    assert flat == [r2, r1] + older_ids
    assert len(flat) == len(set(flat)) == 132


def test_foryou_older_deletion_between_pages_does_not_shift(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    older_ids = _insert_posts(
        cfg,
        [("old", f"antiguo {index}", T0 - 8 * 86400 - index) for index in range(85)],
    )

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        first = client.get("/api/social/feed", params={"tab": "foryou"})
        assert first.status_code == 200, first.text
        first_page = first.json()
        assert [post["id"] for post in first_page["posts"]] == older_ids[:20]
        assert first_page["next_cursor"] is not None

        # Se borra un post que iba a salir en la segunda página de anteriores.
        deleted_id = older_ids[25]
        store.delete_post(deleted_id, at=T0 + 1)

        pages = [[post["id"] for post in first_page["posts"]]]
        cursor = first_page["next_cursor"]
        while cursor is not None:
            response = client.get(
                "/api/social/feed", params={"tab": "foryou", "cursor": cursor}
            )
            assert response.status_code == 200, response.text
            page = response.json()
            pages.append([post["id"] for post in page["posts"]])
            cursor = page["next_cursor"]

    expected = [post_id for post_id in older_ids if post_id != deleted_id]
    flat = [post_id for page in pages for post_id in page]
    assert [len(page) for page in pages] == [20, 20, 20, 20, 4]
    assert flat == expected
    assert deleted_id not in flat
    assert len(flat) == len(set(flat)) == 84


def test_foryou_preselection_cap_spills_the_rest_into_older(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    SocialStore(cfg.db_path, clock=lambda: T0)  # crea el esquema
    expected_ids = _insert_posts(
        cfg,
        [
            (f"u{index:04d}", f"post {index}", T0 - 100 - index)
            for index in range(1005)
        ],
    )

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        pages = _foryou_pages(client, limit=80)

    flat = [post["id"] for page in pages for post in page]
    assert [len(page) for page in pages] == [20] * 50 + [5]
    assert flat == expected_ids
    assert len(flat) == len(set(flat)) == 1005


def test_foryou_cursor_with_missing_page_is_400(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    for index in range(25):
        _mk_post(store, f"a{index:02d}", f"post {index}", T0 - 100)

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        page = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        assert len(page["posts"]) == 20
        assert page["next_cursor"] is not None
        second = client.get(
            "/api/social/feed",
            params={"tab": "foryou", "cursor": page["next_cursor"]},
        )
        assert second.status_code == 200, second.text
        assert len(second.json()["posts"]) == 5
        assert second.json()["next_cursor"] is None

        # La página 1 existe; la 2 no.
        ok = client.get(
            "/api/social/feed",
            params={
                "tab": "foryou",
                "cursor": encode_foryou_page_cursor(int(T0), 1),
            },
        )
        assert ok.status_code == 200, ok.text
        assert [post["id"] for post in ok.json()["posts"]] == [
            post["id"] for post in second.json()["posts"]
        ]
        for missing_page in (2, 50):
            bad = client.get(
                "/api/social/feed",
                params={
                    "tab": "foryou",
                    "cursor": encode_foryou_page_cursor(int(T0), missing_page),
                },
            )
            assert bad.status_code == 400, bad.text
            assert bad.json()["detail"] == "cursor inválido"


def test_foryou_manipulated_after_cursor_is_400(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store = SocialStore(cfg.db_path, clock=lambda: T0)
    older_ids = _insert_posts(
        cfg,
        [("old", f"antiguo {index}", T0 - 8 * 86400 - index) for index in range(30)],
    )

    with central_client(cfg, principal(steam64=VIEWER), clock=lambda: T0) as client:
        first = client.get("/api/social/feed", params={"tab": "foryou"}).json()
        cursor = first["next_cursor"]
        assert cursor is not None
        assert len(first["posts"]) == 20

        tampered = ("A" if cursor[0] != "A" else "B") + cursor[1:]
        bad_cursors = [
            "basura",
            tampered,
            cursor + "=",
            cursor + "!",
            _raw_cursor(f"fy2:a:{int(T0)}:{int(T0 - 8 * 86400)}:1"),
            _raw_cursor(f"fy1:a:{int(T0)}:{int(T0 - 8 * 86400)}"),
            _raw_cursor(f"fy1:a:{int(T0)}:{int(T0 - 8 * 86400)}:1:1"),
            _raw_cursor(f"fy1:a:{int(T0)}:-1:1"),
            _raw_cursor(f"fy1:a:{int(T0)}:{int(T0 - 8 * 86400)}:-1"),
            _raw_cursor(f"fy1:a:{int(T0)}:{int(T0 - 8 * 86400)}:{2**63}"),
            _raw_cursor(f"fy1:a:1_800:{int(T0 - 8 * 86400)}:1"),
            _raw_cursor(f"fy1:p:{int(T0)}:1:1"),
            _raw_cursor(f"fy1:p:{int(T0)}"),
            _raw_cursor(f"fy1:x:{int(T0)}:1"),
            # Posición por encima del comienzo de los anteriores.
            encode_foryou_after_cursor(int(T0), int(T0), 10**9),
            encode_foryou_after_cursor(int(T0), int(T0 - 6 * 86400), 1),
        ]
        for bad in bad_cursors:
            response = client.get(
                "/api/social/feed", params={"tab": "foryou", "cursor": bad}
            )
            assert response.status_code == 400, f"{bad}: {response.text}"
            assert response.json()["detail"] == "cursor inválido"

        # El cursor original sigue siendo válido y continúa por la posición
        # exacta del último anterior de la primera página.
        ok = client.get(
            "/api/social/feed", params={"tab": "foryou", "cursor": cursor}
        )
        assert ok.status_code == 200, ok.text
        assert [post["id"] for post in ok.json()["posts"]] == older_ids[20:30]
        assert ok.json()["next_cursor"] is None
        assert encode_foryou_after_cursor(
            int(T0), int(T0 - 8 * 86400 - 19), older_ids[19]
        ) == cursor
