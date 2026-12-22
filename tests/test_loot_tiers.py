"""Import and serve mission-specific loot tier layers."""

import struct
import zlib

import pytest

from sgpanel import loottiers
from sgpanel.__main__ import main
from sgpanel.config import ConfigError, load_config

from .central_helpers import bearer, central_client, make_central_config, principal, snapshot_payload
from .conftest import logged_client, make_config


@pytest.fixture
def imported(tmp_path):
    source = tmp_path / "ce"
    layers = source / "layers"
    layers.mkdir(parents=True)
    project = source / "terrain.xml"
    project.write_text(
        """<zg-config>
        <global><world size="15360"/><layer size="4"/></global>
        <areas><values><value name="Unique"/><value name="Tier1"/></values></areas>
        <layers>
          <layer name="south" value_flags="2"/>
          <layer name="north" value_flags="3"/>
        </layers>
        </zg-config>""",
        encoding="utf-8",
    )
    header = bytearray(18)
    header[2] = 11
    struct.pack_into("<HHBB", header, 12, 4, 4, 8, 0x10)  # Bottom-right origin.
    (layers / "south.tga").write_bytes(header + bytes([0, 255, 0x8E, 0]))
    (layers / "north.tga").write_bytes(header + bytes([0x8E, 0, 0, 255]))
    target = tmp_path / "loot"
    args = ["map-loot-tiers", "--project", str(project), "--out", str(target), "--max-size", "2"]
    assert main(args) == 0
    return target / loottiers.MANIFEST


def _alpha(path):
    # The panel encoder writes a single IDAT chunk with filter 0.
    blob = path.read_bytes()
    length = struct.unpack_from(">I", blob, 33)[0]
    assert blob[37:41] == b"IDAT"
    raw = zlib.decompress(blob[41:41 + length])
    return [raw[4], raw[8], raw[13], raw[17]]


def test_import_preserves_orientation_and_small_zones(imported):
    catalog = loottiers.load(imported)
    assert catalog.world_size == 15360
    assert [tier.label for tier in catalog.tiers] == ["Especial", "Tier 1"]
    assert catalog.tiers[1].color == "#22c55e"
    assert catalog.tiers[0].color == "#c084fc"
    assert _alpha(catalog.image("tier1")) == [112, 0, 0, 112]
    assert _alpha(catalog.image("unique")) == [112, 0, 0, 0]


def test_standalone_loot_tiers_from_panel_config(tmp_path, imported):
    cfg = make_config(tmp_path)
    cfg.path.write_text('[map]\nloot_tiers = "loot/loot-tiers.json"\n', encoding="utf-8")
    cfg.map = load_config(cfg.path).map
    with logged_client(cfg) as client:
        assert client.get("/api/map").json()["loot_tiers"] == cfg.map.loot_tiers.public()
        response = client.get("/api/map/loot-tiers/tier1")
        assert response.headers["content-type"] == "image/png"
        assert response.content == cfg.map.loot_tiers.image("tier1").read_bytes()
        assert client.get("/api/map/loot-tiers/not-present").status_code == 404


def test_central_loot_tiers_resolve_by_terrain_and_server(tmp_path, imported):
    cfg = make_central_config(tmp_path)
    cfg.raw["servers"][1]["map"] = "chernarusplus"
    cfg.raw["servers"][1]["loot_tiers"] = "custom/loot-tiers.json"
    cfg.raw["central"]["loot_tiers"] = {"ChernarusPlus": "loot/loot-tiers.json"}
    custom = tmp_path / "custom"
    custom.mkdir()
    catalog = loottiers.load(imported)
    (custom / "bunker.png").write_bytes(catalog.image("unique").read_bytes())
    (custom / loottiers.MANIFEST).write_text(
        '{"world_size": 15360, "tiers": [{"id": "bunker", "label": "Zona especial", "color": "#c084fc"}]}',
        encoding="utf-8",
    )

    with central_client(cfg, principal("map.view")) as client:
        for server, agent in (("nexo-1", "machine-a"), ("nexo-2", "machine-b")):
            response = client.post(
                "/agent/v1/snapshot",
                json=snapshot_payload(server, agent_id=agent),
                headers=bearer(f"tok-{agent}"),
            )
            assert response.status_code == 200
        assert client.get("/api/servers/nexo-1/map").json()["loot_tiers"] == catalog.public()
        custom_catalog = loottiers.load(custom / loottiers.MANIFEST)
        assert client.get("/api/servers/nexo-2/map").json()["loot_tiers"] == custom_catalog.public()
        response = client.get("/api/servers/nexo-2/map/loot-tiers/bunker")
        assert response.status_code == 200
        assert response.content == catalog.image("unique").read_bytes()
        assert client.get("/api/servers/nexo-2/map/loot-tiers/tier1").status_code == 404
    with central_client(cfg, principal("players.view")) as client:
        assert client.get("/api/servers/nexo-1/map/loot-tiers/tier1").status_code == 403


def test_loot_catalog_rejects_non_local_layer_id(tmp_path):
    config = tmp_path / "panel.toml"
    config.write_text('[map]\nloot_tiers = "loot-tiers.json"\n', encoding="utf-8")
    (tmp_path / loottiers.MANIFEST).write_text(
        '{"world_size": 15360, "tiers": [{"id": "../tier1", "label": "Tier 1", "color": "#22c55e"}]}',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match=r"map\.loot_tiers:.*id de capa inválido"):
        load_config(config)
