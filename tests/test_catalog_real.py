"""Catálogo contra los PBO de una instalación real (se salta sin SGPANEL_DAYZ_DIR).

El oráculo final son los PBO instalados: si estos valores cambian con una
actualización del juego, se actualiza el test, no se toca la implementación.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sgpanel.catalog import build_catalog

DAYZ_DIR = os.environ.get("SGPANEL_DAYZ_DIR", "")

pytestmark = pytest.mark.skipif(
    not DAYZ_DIR or not Path(DAYZ_DIR).is_dir(),
    reason="SGPANEL_DAYZ_DIR no apunta a una instalación de DayZ",
)


@pytest.fixture(scope="module")
def catalog(tmp_path_factory: pytest.TempPathFactory):
    cache = tmp_path_factory.mktemp("catalog-cache")
    result = build_catalog(Path(DAYZ_DIR), [], cache)
    assert result.state == "ready", result.error
    return result


def test_vanilla_pbos_are_all_readable(catalog) -> None:
    assert catalog.unreadable == []


def test_akm(catalog) -> None:
    entry = catalog.lookup("AKM")
    assert entry is not None
    assert entry["size"] == [8, 3]
    assert entry["mod"] is None


def test_tshirt_white(catalog) -> None:
    entry = catalog.lookup("TShirt_White")
    assert entry is not None
    assert entry["size"] == [3, 2]
    assert entry["cargo"] == [3, 3]


def test_mountainbag_green(catalog) -> None:
    entry = catalog.lookup("MountainBag_Green")
    assert entry is not None
    assert entry["size"] == [5, 7]
    assert entry["cargo"] == [7, 8]
    assert len(entry["attachments"]) == 4


def test_barrel_green_cargo_comes_from_the_cargo_class(catalog) -> None:
    entry = catalog.lookup("Barrel_Green")
    assert entry is not None
    assert entry["cargo"] is not None
    assert entry["cargo"] == [10, 15]


def test_athletic_shoes_green(catalog) -> None:
    entry = catalog.lookup("AthleticShoes_Green")
    assert entry is not None
    assert entry["size"] == [3, 2]


def test_lookup_is_case_insensitive(catalog) -> None:
    assert catalog.lookup("akm") == catalog.lookup("AKM")
    assert catalog.lookup("NoSuchClassAnywhere") is None


def test_vanilla_class_has_a_spanish_name(catalog) -> None:
    """El `displayName` del config es `$STR_...`: el nombre sale del stringtable."""
    entry = catalog.lookup("TShirt_Beige")
    assert entry is not None
    assert entry["display_name"] == "Camiseta"

    akm = catalog.lookup("AKM")
    assert akm is not None
    assert akm["display_name"] == "KA-M"


def test_catalog_has_classes_and_no_mods(catalog) -> None:
    document = catalog.to_json()
    assert document["schema"] == 1
    assert document["mods"] == []
    assert len(document["classes"]) > 1000
