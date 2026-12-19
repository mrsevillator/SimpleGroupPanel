"""B3: `players.db` cableado en el agente (PLAN §1-§3).

Cubre el catálogo en su hilo, la lista de mods por orden de fuente, el vigía de
guardados y `_execute_inventory` sirviendo el documento de esquema 2 (o cayendo
a la foto del mod). Todo con PBO y `players.db` sintéticos: nunca datos reales ni
un Steam64 real (`76561190000000001` es el de los fixtures).
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import playersdb_examples as ex  # noqa: E402

from sgpanel import catalog as catalog_pkg  # noqa: E402
from sgpanel import inventory_db as inv  # noqa: E402
from sgpanel.agent import invdb  # noqa: E402
from sgpanel.agent.commands import CommandExecutor  # noqa: E402
from sgpanel.agent.snapshot import iso_z  # noqa: E402
from sgpanel.config import ConfigError, DayzConfig, load_config  # noqa: E402
from sgpanel.identity import steam64_to_uid  # noqa: E402

from . import pbofake  # noqa: E402
from .conftest import STEAM64, make_config  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC).timestamp()
OTHER = "76561190000000002"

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


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #


def make_db(path: Path, rows: list[tuple[str, int, bytes | None]], *, wal: bool = False):
    """`players.db` sintética con las filas `(steam64, alive, blob)`."""
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    for index, (steam64, alive, blob) in enumerate(rows, start=1):
        conn.execute(
            "INSERT INTO Players VALUES (?, ?, ?, ?)",
            (index, alive, steam64_to_uid(steam64), blob),
        )
    conn.commit()
    return conn


def touch_row(conn: sqlite3.Connection, steam64: str, blob: bytes, *, alive: int = 1) -> None:
    conn.execute(
        "UPDATE Players SET Data = ?, Alive = ? WHERE UID = ?",
        (blob, alive, steam64_to_uid(steam64)),
    )
    conn.commit()


def make_server(tmp_path: Path) -> Path:
    """Servidor sintético con un addon vanilla (DemoPack 5×7, rejilla 7×8)."""
    server = tmp_path / "server"
    (server / "Addons").mkdir(parents=True)
    (server / "dta").mkdir()
    builder = pbofake.RapBuilder()
    node = builder.cls("CfgVehicles").cls("DemoPack", "Clothing")
    node.set("itemSize", [5, 7])
    node.set("itemsCargoSize", [7, 8])
    (server / "Addons" / "demo.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", builder.build())])
    )
    return server


def make_mod(tmp_path: Path, name: str, classname: str) -> Path:
    """Carpeta de mod con un PBO en `addons/`."""
    mod = tmp_path / name
    (mod / "addons").mkdir(parents=True)
    builder = pbofake.RapBuilder()
    builder.cls("CfgVehicles").cls(classname, "Clothing").set("itemSize", [2, 2])
    (mod / "addons" / "mod.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", builder.build())])
    )
    return mod


def agent_cfg(tmp_path: Path, *, server_dir: Path | None, players_db: Path | None):
    """Config de agente con `server_dir`/`players_db` y un perfil vacío."""
    profile = tmp_path / "profile"
    profile.mkdir(exist_ok=True)
    cfg = make_config(tmp_path, profile_dir=profile, players_db=players_db)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    if server_dir is not None:
        cfg.dayz = DayzConfig(
            profile_dir=profile,
            players_db=players_db,
            server_dir=server_dir,
        )
    return cfg


def wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class StubCatalog:
    """Catálogo con la forma que consume el cableado."""

    def __init__(self, classes: dict[str, dict] | None = None, *, state: str = "ready"):
        self.state = state
        self.fingerprint = "fp-stub"
        self.mods: list[str] = []
        self.unreadable: list[str] = []
        self.error = None if state == "ready" else "sin PBO"
        self._classes = classes or {}

    def lookup(self, classname: str):
        return self._classes.get(str(classname).lower())


def stub_builder(classes: dict[str, dict] | None = None, calls: list[int] | None = None):
    def build(server_dir, mods, cache_dir):
        if calls is not None:
            calls.append(len(mods))
        return StubCatalog(classes)

    return build


def gated_builder(
    release: threading.Event,
    classes: dict[str, dict] | None = None,
    calls: list[int] | None = None,
):
    """Como `stub_builder`, pero la construcción no acaba hasta que se suelta `release`.

    Para comprobar `building` sin depender del reparto de hilos: con un builder
    que vuelve al instante, el hilo del catálogo podía terminar antes de que el
    test leyera el estado (pasaba aislado y fallaba con la CPU cargada). El test
    suelta `release` en un `finally`, así que la espera no necesita tope.
    """

    def build(server_dir, mods, cache_dir):
        if calls is not None:
            calls.append(len(mods))
        release.wait()
        return StubCatalog(classes)

    return build


# --------------------------------------------------------------------------- #
# Catálogo: hilo aparte y revalidación por stat
# --------------------------------------------------------------------------- #


def test_catalog_is_built_in_a_background_thread(tmp_path: Path) -> None:
    """`start()` no bloquea: la construcción va en su propio hilo."""
    server = make_server(tmp_path)
    gate = threading.Event()
    built: list[str] = []

    def builder(server_dir, mods, cache_dir):
        built.append("start")
        gate.wait(5.0)
        built.append("end")
        return StubCatalog()

    manager = invdb.CatalogManager(server, tmp_path / "cache", builder=builder)
    started = time.monotonic()
    manager.start()
    elapsed = time.monotonic() - started

    assert elapsed < 1.0
    assert manager.meta()["state"] == "building"
    # Mientras se construye, los objetos salen sin tamaño (partial.json).
    assert manager.lookup("DemoPack") is None
    assert wait_for(lambda: built == ["start"])

    gate.set()
    manager.join(5.0)
    assert manager.meta()["state"] == "ready"
    assert built == ["start", "end"]
    assert manager.meta()["fingerprint"] == "fp-stub"


def test_catalog_meta_matches_the_contract(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    manager = invdb.CatalogManager(server, tmp_path / "cache", mods_source="process")
    manager.build()

    meta = manager.meta()
    assert set(meta) == {
        "state",
        "fingerprint",
        "mods_source",
        "mods",
        "unreadable",
        "unknown_classes",
    }
    assert meta["state"] == "ready"
    assert meta["mods_source"] == "process"
    assert isinstance(meta["fingerprint"], str) and meta["fingerprint"]
    # El catálogo real de los PBO sintéticos conoce DemoPack con su rejilla.
    entry = manager.lookup("demopack")
    assert entry is not None and entry["size"] == [5, 7] and entry["cargo"] == [7, 8]


def test_a_broken_build_is_an_error_and_never_raises(tmp_path: Path) -> None:
    def builder(server_dir, mods, cache_dir):
        raise RuntimeError("PBO roto")

    manager = invdb.CatalogManager(make_server(tmp_path), tmp_path / "cache", builder=builder)
    manager.build()

    assert manager.meta()["state"] == "error"
    assert manager.lookup("DemoPack") is None


def test_revalidate_without_changes_does_not_rebuild(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    calls: list[int] = []
    manager = invdb.CatalogManager(server, tmp_path / "cache", builder=stub_builder(calls=calls))
    manager.build()
    assert calls == [0]

    assert manager.revalidate() is False
    assert manager.meta()["state"] == "ready"
    assert calls == [0]


def test_revalidate_rebuilds_when_a_pbo_changes(tmp_path: Path) -> None:
    """Con un PBO tocado se reconstruye; el estado vuelve a `ready`.

    La reconstrucción espera a que el test la suelte: `building` se comprueba
    con la construcción todavía en curso, tarde lo que tarde el hilo principal.
    """
    server = make_server(tmp_path)
    calls: list[int] = []
    entry = {"size": [5, 7]}
    release = threading.Event()
    release.set()  # la primera construcción, síncrona, no espera
    builder = gated_builder(release, classes={"demopack": entry}, calls=calls)
    manager = invdb.CatalogManager(server, tmp_path / "cache", builder=builder)
    manager.build()
    assert manager.lookup("DemoPack") == entry
    release.clear()  # la reconstrucción no acaba hasta el `finally`

    pbo = server / "Addons" / "demo.pbo"
    stat = pbo.stat()
    pbo.write_bytes(pbo.read_bytes() + b"\x00")
    import os

    os.utime(pbo, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    try:
        assert manager.revalidate() is True
        assert manager.meta()["state"] == "building"
        # El catálogo anterior no se sirve mientras se reconstruye.
        assert manager.lookup("DemoPack") is None
    finally:
        release.set()
    manager.join(5.0)

    assert manager.meta()["state"] == "ready"
    assert manager.lookup("DemoPack") == entry
    assert calls == [0, 0]


def test_a_failed_catalog_is_not_rebuilt_on_every_order(tmp_path: Path) -> None:
    calls: list[int] = []

    def builder(server_dir, mods, cache_dir):
        calls.append(1)
        raise RuntimeError("PBO roto")

    manager = invdb.CatalogManager(make_server(tmp_path), tmp_path / "cache", builder=builder)
    manager.build()

    assert manager.meta()["state"] == "error"
    assert manager.revalidate() is False
    assert manager.revalidate() is False
    assert len(calls) == 1


def test_the_cmdline_is_not_read_at_construction(tmp_path: Path) -> None:
    """Leer la línea de comandos se hace en el hilo del catálogo, no al arrancar."""
    server = make_server(tmp_path)
    path = tmp_path / "players.db"
    make_db(path, [(STEAM64, 1, ex.nested())]).close()
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=path)
    reads: list[int] = []

    def reader() -> list[str]:
        reads.append(1)
        return []

    service = invdb.AgentInventory(cfg, cmdline_reader=reader, online_uids=lambda: None)
    assert reads == []

    service.catalog.build()
    assert reads == [1]
    assert service.catalog.meta()["mods_source"] == "none"


# --------------------------------------------------------------------------- #
# Lista de mods (PLAN §2)
# --------------------------------------------------------------------------- #


def test_mods_from_the_process_cmdline(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    mod_a = make_mod(tmp_path, "@A", "ModAThing")
    mod_b = make_mod(tmp_path, "@B", "ModBThing")
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=None)
    cfg.dayz.mods = ("@Ignored",)
    cmdline = f'"{server}/DayZServer_x64.exe" -mod={mod_a};{mod_b} -serverMod= '

    mods, source = invdb.resolve_mods(cfg, cmdline_reader=lambda: [cmdline])

    assert source == "process"
    assert [mod.name for mod in mods] == ["@A", "@B"]
    # El orden de la línea de comandos: `-mod` primero.
    assert mods[0] == mod_a and mods[1] == mod_b


def test_mods_of_another_server_are_ignored(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=None)
    cfg.dayz.mods = ("@FromConfig",)
    other = "D:/otro/servidor"

    mods, source = invdb.resolve_mods(
        cfg, cmdline_reader=lambda: [f'"{other}/DayZServer_x64.exe" -mod=@A']
    )

    assert source == "config"
    assert [mod.name for mod in mods] == ["@FromConfig"]
    assert mods[0] == server / "@FromConfig"


def test_mods_from_the_config_are_relative_to_server_dir(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=None)
    cfg.dayz.mods = ("@A",)

    mods, source = invdb.resolve_mods(cfg, cmdline_reader=lambda: [])

    assert source == "config"
    assert mods == [server / "@A"]


def test_without_mods_only_vanilla(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=None)

    assert invdb.resolve_mods(cfg, cmdline_reader=lambda: []) == ([], "none")


def test_a_broken_cmdline_reader_falls_back_to_the_config(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=None)
    cfg.dayz.mods = ("@A",)

    def reader():
        raise OSError("PowerShell no está")

    mods, source = invdb.resolve_mods(cfg, cmdline_reader=reader)
    assert source == "config" and [mod.name for mod in mods] == ["@A"]


def test_mods_are_never_discovered_by_walking_the_server_dir(tmp_path: Path) -> None:
    """Sin línea de comandos ni `[dayz] mods` no se recorren los `@*`."""
    server = make_server(tmp_path)
    make_mod(server, "@Present", "PresentThing")
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=None)

    mods, source = invdb.resolve_mods(cfg, cmdline_reader=lambda: [])
    assert mods == [] and source == "none"


# -- `[dayz] mods` en el fichero ---------------------------------------------


def _toml(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "panel.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_dayz_mods_is_parsed_from_the_toml(tmp_path: Path) -> None:
    path = _toml(
        tmp_path,
        '[server]\ndata_dir = "data"\n[dayz]\nprofile_dir = "profile"\n'
        'mods = ["@A", " @B ", ""]\n',
    )
    cfg = load_config(path)
    assert cfg.dayz.mods == ("@A", "@B")


def test_dayz_mods_must_be_a_list_of_text(tmp_path: Path) -> None:
    path = _toml(tmp_path, '[dayz]\nmods = "@A"\n')
    with pytest.raises(ConfigError):
        load_config(path)


def test_dayz_mods_relative_without_server_dir_is_rejected(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    cfg.dayz.mods = ("@A",)
    with pytest.raises(ConfigError) as error:
        cfg.validate()
    assert "dayz.mods" in str(error.value)


def test_dayz_mods_rejects_a_command_line_style_entry(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    cfg.dayz.server_dir = tmp_path
    cfg.dayz.mods = ("@A;@B",)
    with pytest.raises(ConfigError) as error:
        cfg.validate()
    assert "dayz.mods" in str(error.value)


# --------------------------------------------------------------------------- #
# Vigía de guardados (`saved.saved_at`)
# --------------------------------------------------------------------------- #


def watcher(tmp_path: Path, online: set[str] | None) -> invdb.SavedWatcher:
    path = tmp_path / "players.db"
    if not path.exists():
        make_db(path, [(STEAM64, 1, ex.nested())]).close()
    return invdb.SavedWatcher(
        path,
        period=5.0,
        online_uids=lambda: online,
        clock=lambda: NOW,
    )


def test_watcher_marks_the_connected_row_that_changed(tmp_path: Path) -> None:
    path = tmp_path / "players.db"
    writer = make_db(path, [(STEAM64, 1, ex.nested()), (OTHER, 1, ex.nested())], wal=True)
    online = {steam64_to_uid(STEAM64), steam64_to_uid(OTHER)}
    watch = invdb.SavedWatcher(path, period=5.0, online_uids=lambda: online, clock=lambda: NOW)

    # Primera pasada: solo la línea base, sin fecha inventada.
    assert watch.tick() is False
    assert watch.seen() == {}
    assert watch.saved(STEAM64) == {"saved_at": None, "precision_s": None}

    # Sin cambios en las filas, un toque del mtime no apunta nada nuevo.
    assert watch.tick() is False
    touch_row(writer, STEAM64, ex.nested(), alive=1)
    assert watch.tick() is False  # mismo contenido: el hash no cambia
    touch_row(writer, STEAM64, ex.shortened(ex.nested(), 8), alive=1)
    assert watch.tick() is True
    saved = watch.saved(STEAM64)
    assert saved["saved_at"] == "2026-12-13T10:00:00Z"
    assert saved["precision_s"] == 5.0
    # La otra fila no cambió: sigue sin fecha.
    assert watch.saved(OTHER) == {"saved_at": None, "precision_s": None}
    writer.close()


def test_watcher_ignores_rows_of_disconnected_players(tmp_path: Path) -> None:
    path = tmp_path / "players.db"
    writer = make_db(path, [(STEAM64, 1, ex.nested()), (OTHER, 1, ex.nested())])
    online = {steam64_to_uid(STEAM64)}
    watch = invdb.SavedWatcher(path, period=5.0, online_uids=lambda: online, clock=lambda: NOW)
    assert watch.tick() is False  # línea base

    touch_row(writer, OTHER, ex.shortened(ex.nested(), 8))
    assert watch.tick() is False
    assert watch.saved(OTHER) == {"saved_at": None, "precision_s": None}
    assert watch.saved(STEAM64) == {"saved_at": None, "precision_s": None}

    touch_row(writer, STEAM64, ex.shortened(ex.nested(), 8))
    assert watch.tick() is True
    assert watch.saved(STEAM64)["saved_at"] == "2026-12-13T10:00:00Z"
    writer.close()


def test_watcher_without_a_reliable_source_says_null(tmp_path: Path) -> None:
    watch = watcher(tmp_path, None)
    assert watch.tick() is False
    assert watch.saved(STEAM64) == {"saved_at": None, "precision_s": None}


def test_watcher_never_writes_to_the_database(tmp_path: Path) -> None:
    path = tmp_path / "players.db"
    writer = make_db(path, [(STEAM64, 1, ex.nested())])

    watch = invdb.SavedWatcher(
        path, online_uids=lambda: {steam64_to_uid(STEAM64)}, clock=lambda: NOW
    )
    assert watch.tick() is False  # línea base
    touch_row(writer, STEAM64, ex.shortened(ex.nested(), 8))
    entries = sorted(item.name for item in tmp_path.iterdir())
    before = path.stat().st_mtime_ns

    assert watch.tick() is True

    assert sorted(item.name for item in tmp_path.iterdir()) == entries
    # La lectura de `mode=ro` no cambia ni el mtime.
    assert path.stat().st_mtime_ns == before
    writer.close()


# --------------------------------------------------------------------------- #
# `_execute_inventory`
# --------------------------------------------------------------------------- #


def _command(kind: str, args: dict, *, cid: str = "c_inv") -> dict[str, Any]:
    return {
        "id": cid,
        "kind": kind,
        "args": args,
        "issued_by": "76561190000000003",
        "issued_at": iso_z(NOW),
        "expires_at": iso_z(NOW + 60),
    }


def _write_mod_photo(profile: Path) -> None:
    directory = profile / "StorageLogger" / "admin" / "snapshots"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{STEAM64}.json").write_text(
        json.dumps(
            {
                "source": "disconnect",
                "taken_at": "2026-12-12T18:00:00Z",
                "taken_at_tick": 1,
                "player": {
                    "steam64": STEAM64,
                    "name": "Dev",
                    "type": "Survivor",
                    "pos": [1.0, 2.0, 3.0],
                    "alive": True,
                },
                "hands": None,
                "attachments": [],
            }
        ),
        encoding="utf-8",
    )


def wired_executor(tmp_path: Path, *, rows: list[tuple[str, int, bytes | None]]):
    """Ejecutor con el inventario de `players.db` cableado y catálogo listo."""
    server = make_server(tmp_path)
    path = tmp_path / "players.db"
    make_db(path, rows, wal=True).close()
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=path)
    service = invdb.AgentInventory(
        cfg,
        cmdline_reader=lambda: [],
        online_uids=lambda: {steam64_to_uid(STEAM64)},
        clock=lambda: NOW,
    )
    service.catalog.build()
    executor = CommandExecutor(cfg, clock=lambda: NOW, groups_reader=lambda: None, inventory=service)
    return executor, service, path


def test_inventory_photo_comes_from_players_db(tmp_path: Path) -> None:
    executor, service, path = wired_executor(tmp_path, rows=[(STEAM64, 1, ex.nested())])
    assert service.watcher.tick() is False  # línea base del vigía
    writer = sqlite3.connect(path)
    writer.execute("UPDATE Players SET Alive = 0")
    writer.commit()
    writer.close()
    assert service.watcher.tick() is True

    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True, result
    data = result["data"]
    assert set(data) == {"photo", "source_mod", "taken_at", "can_refresh"}
    assert data["source_mod"] == "players.db"
    assert data["can_refresh"] is False
    assert data["taken_at"] == "2026-12-13T10:00:00Z"
    photo = data["photo"]
    assert photo["schema"] == 2 and photo["source"] == "players.db"
    assert inv.validate_doc(photo) == 4
    assert photo["saved"]["saved_at"] == data["taken_at"]
    assert photo["catalog"]["state"] == "ready"
    # El tamaño sale del catálogo de los PBO sintéticos (DemoPack 5×7).
    bag = photo["nodes"][0]
    assert bag["class"] == "DemoPack" and bag["size"] == [5, 7]
    assert bag["grid"] == {"w": 7, "h": 8, "source": "catalog"}
    # El UID del jugador no sale del agente, ni en el documento ni en el detalle.
    assert steam64_to_uid(STEAM64) not in json.dumps(result)


def test_inventory_photo_survives_a_concurrent_write(tmp_path: Path) -> None:
    """`players.db` en WAL con un escritor abierto: se lee la copia confirmada."""
    server = make_server(tmp_path)
    path = tmp_path / "players.db"
    writer = make_db(path, [(STEAM64, 0, ex.nested())], wal=True)
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=path)
    service = invdb.AgentInventory(cfg, cmdline_reader=lambda: [], online_uids=lambda: None)
    service.catalog.build()
    executor = CommandExecutor(cfg, clock=lambda: NOW, groups_reader=lambda: None, inventory=service)

    writer.execute("UPDATE Players SET Alive = 1")
    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True, result
    assert result["data"]["photo"]["saved"]["alive"] is False
    writer.commit()
    writer.close()


@pytest.mark.parametrize(
    "rows, detail",
    [
        ([], inv.NO_ROW_DETAIL),
        ([(STEAM64, 1, None)], inv.NO_DATA_DETAIL),
    ],
)
def test_no_row_and_no_data_fall_back_to_the_mod_photo(
    tmp_path: Path, rows, detail: str
) -> None:
    executor, _service, _path = wired_executor(tmp_path, rows=rows)
    _write_mod_photo(executor.cfg.dayz.profile_dir)

    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True, result
    data = result["data"]
    assert data["source_mod"] == "storagelogger"
    assert data["photo"]["player"]["steam64"] == STEAM64
    assert "schema" not in data["photo"]  # la foto del mod, esquema 1


def test_without_a_row_the_answer_is_still_ok(tmp_path: Path) -> None:
    """Sin foto de nadie: `ok` con `photo: null`, como antes de B3."""
    executor, _service, _path = wired_executor(tmp_path, rows=[])

    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True
    assert result["data"]["photo"] is None
    assert result["data"]["source_mod"] is None


def test_while_the_catalog_is_building_the_mod_photo_is_served(tmp_path: Path) -> None:
    """La construcción que lanza la orden espera a que el test la suelte."""
    server = make_server(tmp_path)
    path = tmp_path / "players.db"
    make_db(path, [(STEAM64, 1, ex.nested())]).close()
    cfg = agent_cfg(tmp_path, server_dir=server, players_db=path)
    calls: list[int] = []
    release = threading.Event()
    service = invdb.AgentInventory(
        cfg,
        builder=gated_builder(release, calls=calls),
        cmdline_reader=lambda: [],
        online_uids=lambda: None,
    )
    _write_mod_photo(cfg.dayz.profile_dir)
    executor = CommandExecutor(cfg, clock=lambda: NOW, groups_reader=lambda: None, inventory=service)

    try:
        result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

        assert result["data"]["source_mod"] == "storagelogger"
        assert service.catalog.meta()["state"] == "building"
    finally:
        release.set()
    service.join(5.0)

    # El `building` de arriba era una construcción en curso lanzada por la orden,
    # no el estado inicial de un catálogo que nunca arrancó.
    assert calls == [0]
    assert service.catalog.meta()["state"] == "ready"


def test_a_document_too_big_for_the_batch_falls_back_to_the_mod_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El lote del canal son 4 MiB: lo que no cabe no se manda ni se trunca."""
    executor, service, _path = wired_executor(tmp_path, rows=[(STEAM64, 1, ex.nested())])
    _write_mod_photo(executor.cfg.dayz.profile_dir)
    monkeypatch.setattr(invdb, "MAX_DOC_BYTES", 64)

    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True, result
    assert result["data"]["source_mod"] == "storagelogger"
    assert service.catalog.meta()["state"] == "ready"


class _ExplodingInventory:
    def photo_data(self, steam64: str):
        raise RuntimeError("boom")


def test_a_broken_inventory_falls_back_and_never_raises(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    cfg = agent_cfg(tmp_path, server_dir=None, players_db=None)
    cfg.dayz.profile_dir = profile
    _write_mod_photo(profile)
    executor = CommandExecutor(
        cfg, clock=lambda: NOW, groups_reader=lambda: None, inventory=_ExplodingInventory()
    )

    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True, result
    assert result["data"]["source_mod"] == "storagelogger"


def test_a_bad_steam64_is_still_rejected_before_touching_players_db(tmp_path: Path) -> None:
    executor, _service, _path = wired_executor(tmp_path, rows=[(STEAM64, 1, ex.nested())])
    result = executor.handle(_command("inventory_photo", {"steam64": "123"}))
    assert result["ok"] is False and result["detail"] == "bad_args"


def test_players_db_is_not_used_without_server_dir(tmp_path: Path) -> None:
    """Sin `server_dir` no hay catálogo: el cableado ni se construye."""
    path = tmp_path / "players.db"
    make_db(path, [(STEAM64, 1, ex.nested())]).close()
    cfg = agent_cfg(tmp_path, server_dir=None, players_db=path)
    assert invdb.build_agent_inventory(cfg) is None
    assert invdb.build_agent_inventory(agent_cfg(tmp_path, server_dir=make_server(tmp_path), players_db=None)) is None


class _FlakyConnection:
    """Conexión real que falla `failures` veces con `busy` antes de delegar."""

    def __init__(self, conn, failures: int) -> None:
        self._conn = conn
        self._failures = failures

    def execute(self, *args, **kwargs):
        if self._failures:
            self._failures -= 1
            raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(*args, **kwargs)

    def close(self) -> None:
        self._conn.close()


def test_busy_is_retried_through_the_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un `busy` de `players.db` se reintenta a los 200 ms (PLAN §1)."""
    _executor, service, _path = wired_executor(tmp_path, rows=[(STEAM64, 1, ex.nested())])
    real = inv.connect_readonly
    monkeypatch.setattr(inv, "connect_readonly", lambda target: _FlakyConnection(real(target), 1))

    data = service.photo_data(STEAM64)

    assert data is not None
    assert data["photo"]["status"] == "ok"
    assert data["source_mod"] == "players.db"


def test_busy_twice_falls_back_to_the_mod_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executor, _service, _path = wired_executor(tmp_path, rows=[(STEAM64, 1, ex.nested())])
    _write_mod_photo(executor.cfg.dayz.profile_dir)
    real = inv.connect_readonly
    monkeypatch.setattr(inv, "connect_readonly", lambda target: _FlakyConnection(real(target), 2))

    result = executor.handle(_command("inventory_photo", {"steam64": STEAM64}))

    assert result["ok"] is True, result
    assert result["data"]["source_mod"] == "storagelogger"
