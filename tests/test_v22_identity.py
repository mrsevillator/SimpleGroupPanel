"""BRIEF v2.2: nombre y foto de Steam de cualquier jugador, no solo de las cuentas.

Un jugador que solo aparece en la foto de un servidor también tiene perfil
(tabla `steam_profiles`) y la ficha lo enseña (`…/players/{steam64}/identity`).
Todo sin red: `app.state.steam_get` y `app.state.name_spawn` son los dobles que
ya usan `tests/test_names.py` y `tests/test_steam_routes.py`.
"""

from __future__ import annotations

import email.message
import urllib.error
from pathlib import Path
from types import SimpleNamespace

from sgpanel import names, users

from .central_helpers import (
    OTHER,
    PLAYER,
    central_client,
    make_central_config,
    online_player,
    principal,
    snapshot_payload,
)

STEAM64 = "76561190000000002"
#: Foto de 64 px del perfil, con el host que acepta `clean_avatar_url`.
AVATAR = (
    "https://avatars.akamai.steamstatic.com/"
    "0123456789abcdef0123456789abcdef01234567_medium.jpg"
)

IDENTITY = "/api/servers/nexo-1/players/{steam64}/identity"


def profile_xml(steam64: str, name: str, avatar: str = AVATAR) -> str:
    """Respuesta `?xml=1` mínima con nombre y foto (la forma que lee `names`)."""
    return (
        "<profile>"
        f"<steamID64>{steam64}</steamID64>"
        f"<steamID><![CDATA[{name}]]></steamID>"
        f"<avatarMedium><![CDATA[{avatar}]]></avatarMedium>"
        "</profile>"
    )


class SteamGet:
    """GET de Steam falso: un perfil por el Steam64 de la propia URL."""

    def __init__(self, names_by_id: dict[str, str] | None = None, error: BaseException | None = None) -> None:
        self.names = dict(names_by_id or {})
        self.error = error
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float = names.DEFAULT_TIMEOUT) -> object:
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        steam64 = url.split("/profiles/", 1)[1].split("/", 1)[0]
        return profile_xml(steam64, self.names.get(steam64, "Steam " + steam64[-2:]))


def rate_limited() -> urllib.error.HTTPError:
    """El 429 de Steam, que el refresco no puede confundir con un fallo de cuenta."""
    return urllib.error.HTTPError(
        names.profile_url(STEAM64),
        429,
        "Too Many Requests",
        email.message.Message(),
        None,
    )


def synthetic(count: int) -> list[str]:
    """`count` Steam64 sintéticos con la forma que valida el panel (sin datos reales)."""
    return [f"7656119{index:010d}" for index in range(1, count + 1)]


def state_for(get: object) -> SimpleNamespace:
    """Estado mínimo del refresco: GET inyectado y lote en línea (determinista)."""
    return SimpleNamespace(steam_get=get, name_spawn=lambda job: job())


# -- 1. un jugador de la foto sin cuenta en el panel -------------------------


def test_player_in_photo_without_panel_account_gets_steam_name_and_avatar(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    get = SteamGet({PLAYER: "SteamDev"})
    with central_client(cfg, principal("players.view", "map.view")) as client:
        client.app.state.steam_get = get
        client.app.state.name_spawn = lambda job: job()
        client.app.state.central.store.apply_snapshot(
            snapshot_payload("nexo-1", players=[online_player(PLAYER, name="NombreDayZ")])
        )

        # La primera lectura dispara el refresco; la segunda ya lo tiene.
        client.get("/api/servers/nexo-1/state")
        state = client.get("/api/servers/nexo-1/state").json()

    player = state["players"][0]
    assert player["steam_name"] == "SteamDev"
    assert player["avatar_url"] == AVATAR
    # La regla de siempre: `name` es el de DayZ y el de Steam va aparte.
    assert player["dayz_name"] == "NombreDayZ"
    assert player["name"] == "NombreDayZ"
    assert get.calls == [names.profile_url(PLAYER)]
    # Sin fila en `users` (no entró nunca al panel): el perfil va solo en `steam_profiles`.
    assert users.get(cfg.db_path, PLAYER) is None
    assert users.steam_profile_map(cfg.db_path)[PLAYER]["name"] == "SteamDev"


# -- 2. la ruta: misma política de acceso que `…/cftools` -------------------


def test_identity_own_steam64_without_players_view_is_200(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(steam64=PLAYER)) as client:
        response = client.get(IDENTITY.format(steam64=PLAYER))

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"steam64", "name", "dayz_name", "steam_name", "avatar_url"}
    assert body["steam64"] == PLAYER
    # Sin perfil ni foto todavía: vacíos, nunca inventados.
    assert (body["name"], body["dayz_name"], body["steam_name"], body["avatar_url"]) == (
        "",
        "",
        "",
        "",
    )


def test_identity_of_another_player_without_players_view_is_403(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(steam64=PLAYER)) as client:
        response = client.get(IDENTITY.format(steam64=OTHER))

    assert response.status_code == 403


def test_identity_with_invalid_steam64_is_400(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        response = client.get(IDENTITY.format(steam64="123"))

    assert response.status_code == 400


def test_identity_of_unknown_server_is_404(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        response = client.get(f"/api/servers/nope/players/{PLAYER}/identity")

    assert response.status_code == 404


def test_identity_serves_known_dayz_name_and_profile(tmp_path: Path) -> None:
    """Con la foto del servidor y el perfil ya guardados: los tres nombres y la foto."""
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        client.app.state.steam_get = SteamGet({PLAYER: "SteamDev"})
        client.app.state.name_spawn = lambda job: job()
        client.app.state.central.store.apply_snapshot(
            snapshot_payload("nexo-1", players=[online_player(PLAYER, name="NombreDayZ")])
        )
        client.get("/api/servers/nexo-1/state")  # deja el perfil en la base

        body = client.get(IDENTITY.format(steam64=PLAYER)).json()

    assert body == {
        "steam64": PLAYER,
        "name": "NombreDayZ",
        "dayz_name": "NombreDayZ",
        "steam_name": "SteamDev",
        "avatar_url": AVATAR,
        # BRIEF player-notes: con `players.view` llegan las notas (vacías aún).
        "notes": {
            "notes": "",
            "twitch": "",
            "alias": "",
            "updated_at": None,
            "updated_by": None,
        },
        "can_edit_notes": False,
    }


# -- 3. la ruta no espera a Steam -------------------------------------------


def test_identity_does_not_wait_for_steam_and_leaves_the_refresh_queued(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    jobs: list[object] = []
    get = SteamGet({PLAYER: "SteamDev"})
    with central_client(cfg, principal("players.view")) as client:
        client.app.state.steam_get = get
        # Un `name_spawn` que no ejecuta nada: si la ruta esperase, no habría respuesta.
        client.app.state.name_spawn = jobs.append

        response = client.get(IDENTITY.format(steam64=PLAYER))

        assert response.status_code == 200, response.text
        assert response.json() == {
            "steam64": PLAYER,
            "name": "",
            "dayz_name": "",
            "steam_name": "",
            "avatar_url": "",
            # BRIEF player-notes: con `players.view` llegan las notas (vacías aún).
            "notes": {
                "notes": "",
                "twitch": "",
                "alias": "",
                "updated_at": None,
                "updated_by": None,
            },
            "can_edit_notes": False,
        }
        assert len(jobs) == 1  # el refresco quedó pedido
        assert client.app.state.name_refresher.busy is True
        assert get.calls == []  # y no se llegó a Steam dentro de la petición


# -- 4. 429: corta el lote y no marca a nadie ------------------------------


def test_rate_limit_cuts_the_batch_and_marks_nobody(tmp_path: Path) -> None:
    """También para perfiles nuevos (sin cuenta en `users`): ni intento ni rastro."""
    db = tmp_path / "panel.db"
    users.init(db)
    get = SteamGet(error=rate_limited())
    refresher = names.SteamNameRefresher(db, state=state_for(get))

    assert refresher.refresh([STEAM64, OTHER, "76561190000000009"], 1_800_000_000.0) == [
        STEAM64,
        OTHER,
        "76561190000000009",
    ]

    assert len(get.calls) == 1  # el lote se cortó en la primera
    assert users.name_attempt_states(db) == {}  # nadie marcado como fallido
    assert users.steam_profile_map(db) == {}
    assert refresher.cooldown_until > 0.0


# -- 5. el tope por lote ----------------------------------------------------


def test_batch_limit_is_respected(tmp_path: Path) -> None:
    db = tmp_path / "panel.db"
    users.init(db)
    get = SteamGet()
    refresher = names.SteamNameRefresher(db, state=state_for(get))
    wanted = synthetic(names.BATCH_LIMIT + 5)

    launched = refresher.refresh(wanted, 1_800_000_000.0)

    assert len(launched) == names.BATCH_LIMIT
    assert launched == wanted[: names.BATCH_LIMIT]
    assert len(get.calls) == names.BATCH_LIMIT


# -- 6. una cuenta del panel sigue actualizando `users` como antes ----------


def test_panel_account_keeps_updating_users_name_and_avatar(tmp_path: Path) -> None:
    db = tmp_path / "panel.db"
    users.init(db)
    users.record_login(db, STEAM64, "", 1_800_000_000.0)
    get = SteamGet({STEAM64: "Cuenta"})
    refresher = names.SteamNameRefresher(db, state=state_for(get))

    refresher.refresh([STEAM64], 1_800_000_000.0)

    user = users.get(db, STEAM64)
    assert user is not None
    assert (user["name"], user["avatar_url"]) == ("Cuenta", AVATAR)
    assert users.name_attempt_states(db) == {STEAM64: (1_800_000_000.0, True)}
    # Y además queda el perfil, para que la ficha lo lea de un solo sitio.
    profile = users.steam_profile(db, STEAM64)
    assert profile is not None and profile["name"] == "Cuenta"
