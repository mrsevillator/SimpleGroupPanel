"""Lectura de una fila de `players.db`: WAL, busy, sin fila y cero escrituras.

El esquema sale de `sgpanel/sources/playersdb.py` y de `tests/fixtures/players.db`
(`DB_Versions(1,0)` y `Players(Id, Alive, UID, Data)`). No se usan datos reales.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import playersdb_examples as ex  # noqa: E402

from sgpanel import inventory_db as inv  # noqa: E402
from sgpanel.identity import steam64_to_uid  # noqa: E402
from sgpanel.sources import playersdb  # noqa: E402

STEAM64 = "76561190000000001"
OTHER_STEAM64 = "76561190000000002"
CATALOG_META = {
    "state": "ready",
    "fingerprint": "test-catalog-min",
    "mods_source": "config",
    "mods": ["@ExampleMod"],
    "unreadable": [],
}
SCHEMA = """
CREATE TABLE DB_Versions (Id INTEGER PRIMARY KEY NOT NULL, Structure INTEGER NOT NULL DEFAULT 0);
INSERT INTO DB_Versions (Id, Structure) VALUES (1, 0);
CREATE TABLE "Players" (
    Id    INTEGER PRIMARY KEY NOT NULL,
    Alive INTEGER NOT NULL,
    UID   CHAR(64) UNIQUE NOT NULL,
    Data  BLOB NULL
);
"""


def make_db(path: Path, *, wal: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def lookup(classname: str):
    """Catálogo vacío: todo es desconocido, que es lo que el validador tolera."""
    return None


def read(path: Path, steam64: str = STEAM64, saved: dict | None = None) -> dict:
    return inv.read_player(
        path,
        steam64,
        lookup=lookup,
        catalog_meta=CATALOG_META,
        saved=saved if saved is not None else {"saved_at": None, "precision_s": None},
    )


def stat_of(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_mtime_ns, info.st_size


def test_wal_with_open_writer_and_concurrent_write(tmp_path):
    path = tmp_path / "players.db"
    writer = make_db(path, wal=True)
    uid = steam64_to_uid(STEAM64)
    writer.execute("INSERT INTO Players VALUES (1, 0, ?, ?)", (uid, ex.nested()))
    writer.commit()

    # Escritura concurrente sin confirmar: el lector debe ver la copia confirmada.
    writer.execute("UPDATE Players SET Alive = 1 WHERE Id = 1")
    before = stat_of(path)
    doc = read(path)
    after = stat_of(path)

    assert doc["status"] == "ok"
    assert inv.validate_doc(doc) == 4
    assert doc["saved"]["alive"] is False
    assert doc["saved"]["storage_version"] == 144
    assert [node["at"]["kind"] for node in doc["nodes"]] == ["slot", "cargo", "cargo", "slot"]
    # Cero escrituras por leer: ni el contenido ni el tamaño del `.db` cambian.
    assert before == after
    assert (tmp_path / "players.db-wal").exists()

    writer.commit()
    confirmed = read(path)
    assert confirmed["saved"]["alive"] is True
    assert [node["class"] for node in confirmed["nodes"]] == [
        node["class"] for node in doc["nodes"]
    ]
    writer.close()


def test_read_does_not_touch_the_database(tmp_path):
    path = tmp_path / "players.db"
    writer = make_db(path)
    writer.execute("INSERT INTO Players VALUES (1, 1, ?, ?)", (steam64_to_uid(STEAM64), ex.nested()))
    writer.commit()
    writer.close()

    before = stat_of(path)
    entries = sorted(item.name for item in tmp_path.iterdir())
    doc = read(path)
    assert doc["status"] == "ok"
    assert stat_of(path) == before
    # Ni `-wal`, ni `-journal`, ni `-shm`: la lectura no escribe nada.
    assert sorted(item.name for item in tmp_path.iterdir()) == entries


def test_no_row(tmp_path):
    path = tmp_path / "players.db"
    writer = make_db(path)
    writer.execute("INSERT INTO Players VALUES (1, 1, ?, ?)", (steam64_to_uid(OTHER_STEAM64), ex.nested()))
    writer.commit()
    writer.close()

    doc = read(path)
    assert doc["status"] == "no_row"
    assert doc["detail"] == inv.NO_ROW_DETAIL
    assert doc["saved"]["alive"] is None
    assert (doc["roots"], doc["nodes"]) == ([], [])
    assert inv.validate_doc(doc) == 0
    assert steam64_to_uid(STEAM64) not in json.dumps(doc)


def test_no_data(tmp_path):
    path = tmp_path / "players.db"
    writer = make_db(path)
    writer.execute("INSERT INTO Players VALUES (1, 1, ?, NULL)", (steam64_to_uid(STEAM64),))
    writer.commit()
    writer.close()

    doc = read(path)
    assert doc["status"] == "no_data"
    assert doc["saved"]["alive"] is True
    assert (doc["roots"], doc["nodes"]) == ([], [])
    assert inv.validate_doc(doc) == 0
    assert steam64_to_uid(STEAM64) not in doc["detail"]


def test_uid_is_44_chars_and_padded():
    uid = steam64_to_uid(STEAM64)
    assert len(uid) == 44 and uid.endswith("=")
    assert steam64_to_uid(OTHER_STEAM64) != uid


def test_detail_never_carries_the_uid(tmp_path):
    uid = steam64_to_uid(STEAM64)
    path = tmp_path / "players.db"
    writer = make_db(path)
    writer.execute("INSERT INTO Players VALUES (1, 1, ?, ?)", (uid, b"\x00\x01"))
    writer.commit()
    writer.close()

    doc = read(path)
    assert doc["status"] == "error"
    # B3b (Neon P2 #5): el `detail` ya no lleva el mensaje del decodificador, así
    # que no hay `offset` que mirar. La propiedad que protege el test —el UID no
    # sale del agente— se mantiene, y el detalle sigue acotado.
    assert doc["detail"] == "blob ilegible: DecodeError"
    assert uid not in json.dumps(doc)
    assert len(doc["detail"]) <= inv.MAX_DETAIL
    assert inv.validate_doc(doc) == 0


def test_text_data_is_an_error_and_bounded(tmp_path):
    path = tmp_path / "players.db"
    writer = make_db(path)
    writer.execute("INSERT INTO Players VALUES (1, 1, ?, CAST(x'00ff' AS TEXT))", (steam64_to_uid(STEAM64),))
    writer.commit()
    writer.close()

    doc = read(path)
    assert doc["status"] == "error"
    assert "blob" in doc["detail"]
    assert len(doc["detail"]) <= inv.MAX_DETAIL
    assert inv.validate_doc(doc) == 0


def test_missing_database_is_an_error(tmp_path):
    doc = read(tmp_path / "nope.db")
    assert doc["status"] == "error"
    assert "players.db" in doc["detail"]
    assert len(doc["detail"]) <= inv.MAX_DETAIL
    assert inv.validate_doc(doc) == 0


def test_invalid_steam64_is_an_error(tmp_path):
    doc = read(tmp_path / "nope.db", steam64="not-a-steam64")
    assert doc["status"] == "error"
    assert doc["detail"].startswith("Steam64 inválido")
    assert inv.validate_doc(doc) == 0


class _FlakyConnection:
    """Conexión real que falla `failures` veces con `busy` antes de delegar."""

    def __init__(self, conn, failures: int):
        self._conn = conn
        self._failures = failures

    def execute(self, *args, **kwargs):
        if self._failures:
            self._failures -= 1
            raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(*args, **kwargs)

    def close(self):
        self._conn.close()


def busy_db(tmp_path) -> Path:
    path = tmp_path / "players.db"
    writer = make_db(path)
    writer.execute("INSERT INTO Players VALUES (1, 1, ?, ?)", (steam64_to_uid(STEAM64), ex.nested()))
    writer.commit()
    writer.close()
    return path


def test_busy_is_retried_once(tmp_path, monkeypatch):
    path = busy_db(tmp_path)
    real = playersdb.connect_readonly
    monkeypatch.setattr(inv, "connect_readonly", lambda target: _FlakyConnection(real(target), 1))

    started = time.monotonic()
    doc = read(path)
    elapsed = time.monotonic() - started
    assert doc["status"] == "ok"
    assert elapsed >= inv.RETRY_DELAY_S * 0.75
    assert inv.validate_doc(doc) == 4


def test_busy_after_the_retry_is_an_error(tmp_path, monkeypatch):
    path = busy_db(tmp_path)
    real = playersdb.connect_readonly
    monkeypatch.setattr(inv, "connect_readonly", lambda target: _FlakyConnection(real(target), 2))

    started = time.monotonic()
    doc = read(path)
    elapsed = time.monotonic() - started
    assert doc["status"] == "error"
    # B3b (Neon P2 #5): `detail` lleva el tipo, no el texto crudo de SQLite.
    assert doc["detail"] == "consulta fallida: OperationalError"
    assert elapsed >= inv.RETRY_DELAY_S * 0.75
    assert steam64_to_uid(STEAM64) not in json.dumps(doc)
    assert inv.validate_doc(doc) == 0


def test_saved_block_is_passed_through(tmp_path):
    path = busy_db(tmp_path)
    saved = {
        "saved_at": "2026-12-13T10:02:37Z",
        "precision_s": 5,
        "db_mtime": "2026-12-13T10:02:38Z",
        "alive": None,
        "storage_version": None,
    }
    doc = read(path, saved=saved)
    assert doc["saved"] == {
        "saved_at": "2026-12-13T10:02:37Z",
        "precision_s": 5,
        "db_mtime": "2026-12-13T10:02:38Z",
        "alive": True,
        "storage_version": 144,
    }
    # El dict del llamante no se modifica.
    assert saved["alive"] is None and saved["storage_version"] is None
