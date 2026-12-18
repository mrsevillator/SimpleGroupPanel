"""El panel debe seguir al guardado aunque el perfil conserve la copia anterior."""

import json
import shutil
from pathlib import Path

from sgpanel.sources import groups, vehicles
from sgpanel.routes.groups import _group_by_id

from .conftest import FIXTURES, make_config, logged_client


def _setup(tmp_path: Path):
    profile = tmp_path / "profiles"
    legacy = profile / "SimpleGroup"
    legacy.mkdir(parents=True)
    for name in ("config.json", "groups.json", "vehicles.json"):
        shutil.copyfile(FIXTURES / name, legacy / name)
    world = tmp_path / "storage_73"
    world.mkdir()
    db = world / "players.db"
    shutil.copyfile(FIXTURES / "players.db", db)
    return make_config(tmp_path, profile_dir=profile, players_db=db), world / "SimpleGroup", legacy


def test_storage_follows_db_even_when_empty_or_restored(tmp_path):
    cfg, directory, legacy = _setup(tmp_path)
    assert cfg.mod_config_path == legacy / "config.json"
    assert cfg.groups_path == directory / "groups.json"
    assert cfg.vehicles_path == directory / "vehicles.json"
    assert not groups.read_server_groups(cfg).groups
    assert not vehicles.read_vehicles(cfg.vehicles_path).readable
    assert not directory.exists()
    directory.mkdir()
    shutil.copyfile(legacy / "groups.json", cfg.groups_path)
    saved = groups.read_server_groups(cfg)
    assert saved.source == str(directory / "groups.json")
    assert _group_by_id(cfg, saved.groups[0].id) is not None
    original = cfg.dayz.players_db
    cfg.dayz.players_db = tmp_path / "storage_89" / "players.db"
    assert not groups.read_server_groups(cfg).groups
    assert _group_by_id(cfg, saved.groups[0].id) is None
    cfg.dayz.players_db = original
    assert groups.read_server_groups(cfg).groups == saved.groups


def test_only_local_backups_and_incomplete_migration(tmp_path):
    cfg, directory, legacy = _setup(tmp_path)
    directory.mkdir()
    shutil.copyfile(legacy / "groups.json", directory / "groups.json.bak")
    assert groups.read_server_groups(cfg).status == "backup"
    (directory / "migration.pending").write_text("SimpleGroup")
    shutil.copyfile(legacy / "groups.json", cfg.groups_path)
    assert groups.read_server_groups(cfg).status == "unreadable"
    assert not groups.read_server_groups(cfg).groups


def test_state_uses_active_vehicles_and_never_legacy_groups(tmp_path):
    cfg, directory, legacy = _setup(tmp_path)
    directory.mkdir()
    shutil.copyfile(legacy / "groups.json", cfg.groups_path)
    group = groups.read_server_groups(cfg).groups[0]
    doc = {"m_Version": 1, "m_Queues": [{"m_GroupID": group.id, "m_Vehicles": ["1:2:3:4"]}]}
    cfg.vehicles_path.write_text(json.dumps(doc))
    with logged_client(cfg) as client:
        response = client.get("/api/state")
        assert response.status_code == 200
        assert response.json()["groups"][0]["vehicles"] == 1
        cfg.groups_path.unlink()
        assert client.get("/api/state").json()["groups"] == []


def test_second_backup_slot_selected_within_active_storage(tmp_path):
    cfg, directory, legacy = _setup(tmp_path)
    directory.mkdir()
    for name in ("groups.json.bak", "groups.json.bak2"):
        shutil.copyfile(legacy / "groups.json", directory / name)
    (directory / "groups.json.bakslot").write_bytes(b"2")
    assert groups.read_server_groups(cfg).source == str(directory / "groups.json.bak2")
    (directory / "groups.json.bak2").write_bytes(b"broken")
    assert groups.read_server_groups(cfg).source == str(directory / "groups.json.bak")


def test_legacy_flat_layout_without_mission_storage(tmp_path):
    cfg = make_config(tmp_path)
    assert groups.read_server_groups(cfg).source == str(FIXTURES / "groups.json")
    assert cfg.vehicles_path == FIXTURES / "vehicles.json"
