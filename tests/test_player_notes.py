"""Notas, Twitch y usuario personalizados del jugador (BRIEF player-notes).

Van ligados al Steam64, así que se guardan una vez y salen en todos los
servidores del central. Se prueba la escritura (`PUT /api/players/{id}/notes`
con `players.view`, `players.notes` y CSRF), la lectura en `…/identity` y en el estado del
servidor (`…/state`, de donde sale la ficha), las validaciones, el permiso y
la migración aditiva sobre una base de una versión anterior.
"""

from __future__ import annotations

from pathlib import Path

from sgpanel import audit, users
from sgpanel.central import store as central_store
from sgpanel.central.notes import (
    MAX_ALIAS_CHARS,
    MAX_NOTES_CHARS,
    PlayerNotes,
)

from .central_helpers import (
    CSRF,
    OTHER,
    OWNER,
    PLAYER,
    T0,
    central_client,
    make_central_config,
    online_player,
    principal,
    snapshot_payload,
)

NOTES_PATH = "/api/players/{steam64}/notes"
IDENTITY = "/api/servers/{server_id}/players/{steam64}/identity"
STATE = "/api/servers/{server_id}/state"

EMPTY = {
    "notes": "",
    "twitch": "",
    "alias": "",
    "updated_at": None,
    "updated_by": None,
}


def _put(client, steam64: str, payload: dict | list | None = None, *, csrf: bool = True):
    headers = {"X-CSRF-Token": CSRF} if csrf else {}
    return client.put(
        NOTES_PATH.format(steam64=steam64),
        json=payload if payload is not None else {},
        headers=headers,
    )


def _seed_user(db: Path, steam64: str, name: str) -> None:
    users.init(db)
    users.record_login(db, steam64, name, T0)


def _send(client, server_id: str = "nexo-1", **kwargs):
    response = client.post(
        "/agent/v1/snapshot",
        json=snapshot_payload(server_id, **kwargs),
        headers={"Authorization": "Bearer tok-machine-a"},
    )
    assert response.status_code == 200, response.text


# -- guardar y leer ----------------------------------------------------------


def test_put_saves_and_identity_and_state_read_the_notes(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    _seed_user(cfg.db_path, OWNER, "Boss")

    with central_client(cfg, principal("players.view", "players.notes")) as client:
        _send(client, players=[online_player(PLAYER, name="Dev")])
        saved = _put(
            client,
            PLAYER,
            {"notes": "Juega de noche.\nCuidado con el grupo.", "twitch": "XQC", "alias": "El Jefe"},
        )

        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["notes"] == "Juega de noche.\nCuidado con el grupo."
        assert body["twitch"] == "xqc"
        assert body["alias"] == "El Jefe"
        assert isinstance(body["updated_at"], float) and body["updated_at"] > 0
        assert body["updated_by"] == {"steam64": OWNER, "name": "Boss"}

        identity = client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()
        assert identity["notes"] == body
        assert identity["can_edit_notes"] is True

        state = client.get(STATE.format(server_id="nexo-1")).json()
        player = next(item for item in state["players"] if item["steam64"] == PLAYER)
        assert player["notes"] == body
        assert player["can_edit_notes"] is True


def test_notes_are_shared_by_every_server(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        _send(client, "nexo-1", players=[online_player(PLAYER, name="Dev")])
        _put(client, PLAYER, {"notes": "Nota compartida", "alias": "Dev"})

        for server_id in ("nexo-1", "nexo-2"):
            identity = client.get(IDENTITY.format(server_id=server_id, steam64=PLAYER)).json()
            assert identity["notes"]["notes"] == "Nota compartida"
            assert identity["notes"]["alias"] == "Dev"


def test_identity_without_players_view_omits_the_notes_keys(tmp_path: Path) -> None:
    """Sin `players.view` no viaja `notes` (ni `can_edit_notes`), ni siquiera al propio."""
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        _put(client, PLAYER, {"notes": "Privada"})
    with central_client(cfg, principal(steam64=PLAYER)) as client:
        body = client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()
    assert "notes" not in body
    assert "can_edit_notes" not in body

    # Con `players.view` pero sin `players.notes`, se lee y no se puede editar.
    with central_client(cfg, principal("players.view")) as client:
        body = client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()
    assert body["notes"]["notes"] == "Privada"
    assert body["can_edit_notes"] is False


def test_player_without_row_reads_an_empty_notes_object(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        body = client.get(IDENTITY.format(server_id="nexo-1", steam64=OTHER)).json()
    assert body["notes"] == EMPTY
    assert body["can_edit_notes"] is False


# -- parcial -----------------------------------------------------------------


def test_partial_put_only_touches_the_present_fields(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        _put(client, PLAYER, {"notes": "Primera", "twitch": "dev", "alias": "Dev"})
        only_notes = _put(client, PLAYER, {"notes": "Segunda"}).json()
        assert (only_notes["notes"], only_notes["twitch"], only_notes["alias"]) == (
            "Segunda",
            "dev",
            "Dev",
        )
        only_alias = _put(client, PLAYER, {"alias": "Nuevo"}).json()
        assert (only_alias["notes"], only_alias["twitch"], only_alias["alias"]) == (
            "Segunda",
            "dev",
            "Nuevo",
        )
        only_twitch = _put(client, PLAYER, {"twitch": ""}).json()
        assert (only_twitch["notes"], only_twitch["twitch"], only_twitch["alias"]) == (
            "Segunda",
            "",
            "Nuevo",
        )
        # Sin campos: no se toca nada ni se mueve la marca de tiempo.
        same = _put(client, PLAYER, {}).json()
        assert same == only_twitch
        # Steam64 sin fila y sin campos: objeto vacío.
        assert _put(client, OTHER, {}).json() == EMPTY


def test_alias_is_trimmed_and_twitch_accepts_a_url(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        body = _put(
            client,
            PLAYER,
            {"alias": "  Manu  ", "twitch": "https://www.twitch.tv/Ninja_Live/"},
        ).json()
        assert body["alias"] == "Manu"
        assert body["twitch"] == "ninja_live"

        body = _put(client, PLAYER, {"twitch": "https://twitch.tv/AbC"}).json()
        assert body["twitch"] == "abc"

        body = _put(client, PLAYER, {"twitch": "  My_Login  "}).json()
        assert body["twitch"] == "my_login"


def test_empty_values_do_not_create_a_row_or_audit_entry(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        response = _put(client, PLAYER, {"alias": "   ", "twitch": "  ", "notes": ""})
        assert response.status_code == 200
        assert response.json() == EMPTY
        assert PlayerNotes(cfg.db_path).fill([PLAYER]) == {}
        assert audit.query(cfg.db_path, action="player_notes_update") == []


def test_equivalent_put_preserves_author_time_and_audits_only_changes(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    editor = principal("players.view", "players.notes")
    with central_client(cfg, editor, clock=lambda: T0) as client:
        saved = _put(client, PLAYER, {"alias": "Luna", "twitch": "xqc", "notes": "Hola"}).json()
        assert saved["updated_at"] == T0
        assert saved["updated_by"]["steam64"] == OWNER

    other = principal("players.view", "players.notes", steam64=OTHER)
    with central_client(cfg, other, clock=lambda: T0 + 60) as client:
        same = {"alias": " Luna ", "twitch": "https://www.twitch.tv/XqC/", "notes": "Hola"}
        assert _put(client, PLAYER, same).json() == saved
        assert PlayerNotes(cfg.db_path).get(PLAYER) == saved
        assert len(audit.query(cfg.db_path, action="player_notes_update")) == 1

        # Los espacios de las notas libres sí forman parte del texto.
        edited = _put(client, PLAYER, {**same, "notes": " Hola "}).json()
        assert edited["notes"] == " Hola "
        assert edited["updated_at"] == T0 + 60
        assert edited["updated_by"]["steam64"] == OTHER
        entries = audit.query(cfg.db_path, action="player_notes_update")
        assert len(entries) == 2
        assert entries[0]["detail"] == "campos=notes"


# -- validaciones ------------------------------------------------------------


def test_validations_reject_bad_values_with_422_and_keep_the_previous_row(
    tmp_path: Path,
) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        _put(client, PLAYER, {"notes": "Buena", "twitch": "dev", "alias": "Dev"})
        cases = [
            {"notes": "x" * (MAX_NOTES_CHARS + 1)},
            {"notes": 5},
            {"alias": "x" * (MAX_ALIAS_CHARS + 1)},
            {"alias": "dos\nlíneas"},
            {"alias": "dos\rlíneas"},
            {"alias": 5},
            {"twitch": "ab"},
            {"twitch": "a" * 26},
            {"twitch": "https://youtube.com/canal"},
            {"twitch": "http://twitch.tv/canal"},
            {"twitch": "https://twitch.tv/canal/extra"},
            {"twitch": 5},
        ]
        for payload in cases:
            response = _put(client, PLAYER, payload)
            assert response.status_code == 422, payload
            detail = response.json()["detail"]
            assert isinstance(detail, str) and detail

        # Nada de lo rechazado se guardó: sigue la fila buena.
        body = _put(client, PLAYER, {}).json()
        assert (body["notes"], body["twitch"], body["alias"]) == ("Buena", "dev", "Dev")


def test_limits_are_inclusive(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        notes = "n" * MAX_NOTES_CHARS
        alias = "a" * MAX_ALIAS_CHARS
        response = _put(client, PLAYER, {"notes": notes, "alias": alias})
        assert response.status_code == 200, response.text
        assert response.json()["notes"] == notes
        assert response.json()["alias"] == alias


def test_invalid_steam64_is_422(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        for bad in ("123", "no-es-steam", "7656119" + "x" * 10):
            response = _put(client, bad, {"notes": "x"})
            assert response.status_code == 422, bad
            assert response.json()["detail"] == "Steam64 inválido"


# -- permisos y CSRF ---------------------------------------------------------


def test_put_without_players_view_cannot_read_or_change_notes(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        saved = _put(client, PLAYER, {"notes": "Privada", "twitch": "canal", "alias": "Luna"})
        assert saved.status_code == 200

    with central_client(cfg, principal("players.notes", steam64=OTHER)) as client:
        for payload in ({}, [], {"alias": "Cambio"}):
            response = _put(client, PLAYER, payload)
            assert response.status_code == 403
            assert response.json() == {"detail": "permiso requerido: players.view"}
        assert PlayerNotes(cfg.db_path).get(PLAYER) == saved.json()
        assert len(audit.query(cfg.db_path, action="player_notes_update")) == 1


def test_put_without_players_notes_is_403(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", steam64=PLAYER)) as client:
        response = _put(client, PLAYER, {"notes": "No puedo"})
        assert response.status_code == 403
        assert response.json()["detail"] == "permiso requerido: players.notes"
        assert client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()[
            "notes"
        ] == EMPTY


def test_put_without_csrf_is_rejected(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        response = _put(client, PLAYER, {"notes": "Sin CSRF"}, csrf=False)
        assert response.status_code == 403
        assert "CSRF" in response.json()["detail"]
        assert client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()[
            "notes"
        ] == EMPTY


def test_owner_has_players_notes_implicitly(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal(owner=True)) as client:
        response = _put(client, PLAYER, {"alias": "dueño"})
        assert response.status_code == 200, response.text
        assert response.json()["alias"] == "dueño"
        identity = client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()
        assert identity["can_edit_notes"] is True


# -- migración aditiva -------------------------------------------------------

#: Esquema del central de antes de las notas (sin `player_notes`).
OLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS server_snapshots (
    server_id     TEXT PRIMARY KEY,
    agent_id      TEXT NOT NULL DEFAULT '',
    agent_version TEXT NOT NULL DEFAULT '',
    seq           INTEGER NOT NULL DEFAULT 0,
    sent_at       TEXT NOT NULL DEFAULT '',
    received_at   REAL NOT NULL,
    state         TEXT NOT NULL DEFAULT '{}',
    map           TEXT NOT NULL DEFAULT '{}',
    events_cursor TEXT
);
CREATE TABLE IF NOT EXISTS server_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id   TEXT NOT NULL,
    cursor      TEXT NOT NULL,
    at          REAL NOT NULL,
    category    TEXT NOT NULL DEFAULT '',
    payload     TEXT NOT NULL DEFAULT '{}',
    received_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_incidents (
    server_id   TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    opened_at   TEXT NOT NULL DEFAULT '',
    details     TEXT NOT NULL DEFAULT '{}',
    received_at REAL NOT NULL,
    PRIMARY KEY (server_id, incident_id)
);
CREATE TABLE IF NOT EXISTS cftools_identities (
    cftools_id  TEXT PRIMARY KEY,
    steam64     TEXT,
    name        TEXT,
    name_source TEXT NOT NULL DEFAULT '',
    fetched_at  REAL NOT NULL DEFAULT 0,
    miss_until  REAL
);
"""


def _old_database(db: Path) -> None:
    """BD de una versión anterior: las tablas de antes, con datos dentro."""
    audit.init_db(db)
    conn = audit.connect(db)
    try:
        conn.executescript(OLD_SCHEMA)
        conn.execute(
            "INSERT INTO server_snapshots (server_id, agent_id, received_at, state, map) "
            "VALUES ('nexo-1', 'machine-a', ?, '{}', '{}')",
            (T0,),
        )
        conn.execute(
            "INSERT INTO server_events (server_id, cursor, at, category, payload, received_at) "
            "VALUES ('nexo-1', 'c-1', ?, 'connection', '{}', ?)",
            (T0, T0),
        )
        conn.execute(
            "INSERT INTO cftools_identities (cftools_id, steam64, name, name_source, fetched_at) "
            "VALUES ('ct-1', ?, 'Viejo', 'gsm', ?)",
            (PLAYER, T0),
        )
        conn.commit()
    finally:
        conn.close()


def _counts(db: Path) -> tuple[int, int, int]:
    conn = audit.connect(db)
    try:
        return (
            int(conn.execute("SELECT COUNT(*) FROM server_snapshots").fetchone()[0]),
            int(conn.execute("SELECT COUNT(*) FROM server_events").fetchone()[0]),
            int(conn.execute("SELECT COUNT(*) FROM cftools_identities").fetchone()[0]),
        )
    finally:
        conn.close()


def test_old_database_migrates_additively_without_losing_data(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    cfg.ensure_dirs()
    _old_database(cfg.db_path)
    assert _counts(cfg.db_path) == (1, 1, 1)
    conn = audit.connect(cfg.db_path)
    try:
        before = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        conn.close()
    assert "player_notes" not in before

    # Al arrancar el central, la tabla se crea y lo de antes sigue intacto.
    PlayerNotes(cfg.db_path)
    conn = audit.connect(cfg.db_path)
    try:
        info = {row["name"]: row for row in conn.execute("PRAGMA table_info(player_notes)")}
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        conn.close()
    assert "player_notes" in tables
    assert set(info) == {"steam64", "notes", "twitch", "alias", "updated_at", "updated_by"}
    assert info["steam64"]["pk"] == 1
    for column in ("notes", "twitch", "alias"):
        assert info[column]["notnull"] == 1
        assert info[column]["dflt_value"] == "''"
    assert _counts(cfg.db_path) == (1, 1, 1)

    # Y se puede usar la función nueva con los datos viejos delante.
    with central_client(cfg, principal("players.view", "players.notes")) as client:
        saved = _put(client, PLAYER, {"notes": "Nueva nota", "alias": "Viejo"})
        assert saved.status_code == 200, saved.text
        identity = client.get(IDENTITY.format(server_id="nexo-1", steam64=PLAYER)).json()
        assert identity["notes"]["notes"] == "Nueva nota"
        state = client.get(STATE.format(server_id="nexo-1")).json()
        assert state["server_id"] == "nexo-1"
    assert _counts(cfg.db_path) == (1, 1, 1)

    # Una versión anterior del panel (su esquema de siempre) sigue arrancando
    # con la BD nueva y no borra ni la tabla ni las notas.
    conn = audit.connect(cfg.db_path)
    try:
        conn.executescript(OLD_SCHEMA)
        conn.commit()
        kept = conn.execute("SELECT notes FROM player_notes WHERE steam64 = ?", (PLAYER,)).fetchone()
    finally:
        conn.close()
    assert kept is not None and kept["notes"] == "Nueva nota"
    assert _counts(cfg.db_path) == (1, 1, 1)


def test_init_db_creates_the_table_idempotently(tmp_path: Path) -> None:
    db = tmp_path / "panel.db"
    central_store.init_db(db)
    central_store.init_db(db)
    conn = audit.connect(db)
    try:
        columns = [row["name"] for row in conn.execute("PRAGMA table_info(player_notes)")]
    finally:
        conn.close()
    assert columns == ["steam64", "notes", "twitch", "alias", "updated_at", "updated_by"]
