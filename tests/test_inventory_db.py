"""Documento de inventario esquema 2 contra los fixtures congelados (PLAN §3).

El blob de `nested()` se fabrica con los constructores de
`tests/playersdb_examples.py` (los mismos que usan los tests del lector). El
único ajuste es el GUID: el contrato numera los objetos `...0a00`..`...0a08`, así
que se compone la entidad con esos 16 bytes en lugar de la cola fija del
constructor `item()`.
"""

from __future__ import annotations

import copy
import json
import struct
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import playersdb_examples as ex  # noqa: E402

from sgpanel import inventory_db as inv  # noqa: E402
from sgpanel.sources import playersdb_blob as reader  # noqa: E402

FIXTURES = HERE / "fixtures" / "inventory_db"
STEAM64 = "76561190000000001"
READ_AT = "2026-12-13T10:03:00Z"
#: Prefijo de los GUID del fixture: 14 bytes a cero y el byte 0x0a.
GUID_PREFIX = bytes(14) + b"\x0a"


# --------------------------------------------------------------------------- #
# Constructores
# --------------------------------------------------------------------------- #


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def lookup_from(entries: dict):
    return lambda classname: entries.get(str(classname).lower())


def catalog_entry() -> dict:
    return load("catalog_min")


def node(idx, name, slot, script, *, loc=(0, 0, -1, -1), damage=b"", children=()):
    """Objeto con GUID `...0a<idx>` y el resto como `playersdb_examples.item`."""
    payload = GUID_PREFIX + bytes([idx]) + ex.size(damage) + ex.size(script)
    pos = struct.pack("<BBhh", *loc)
    return ex.size(ex.lp(name) + pos + ex.lp(slot) + ex.size(payload) + ex.series(children))


def unreadable():
    """Script que no decodifica: `variables` no acepta nada fuera de flags 0/1."""
    return b"\x02"


def bottle_script():
    """Cantidad 805.0 (`ca`), líquido 512 y comida sin etapa (WaterBottle)."""
    return b"\x01\x11" + ex.real(805.0) + ex.compact(512) + b"\x00\x00" + b"\xc7\x00"


def rag_script():
    """Cantidad con etiqueta `c8`: escala desconocida."""
    return b"\x01\x01" + b"\xc8\x00\x00" + b"\x00\x00"


def nested_blob() -> bytes:
    """Blob 144 con el árbol de `tests/fixtures/inventory_db/nested.json`."""
    rag = node(6, "Rag", "cargo", rag_script(), loc=(0, 0, 0, 1), damage=b"\xc7")
    case = node(5, "Mod_MysteryCase", "cargo", unreadable(), loc=(0, 0, 2, 4), children=[rag])
    mystery = node(3, "Mod_MysteryItem", "cargo", unreadable(), loc=(0, 0, 0, 1))
    bottle = node(2, "WaterBottle", "cargo", bottle_script(), loc=(0, 0, 0, 0), damage=b"\xc9\xff\xff")
    bandage = node(4, "BandageDressing", "cargo", ex.BASE, loc=(0, 1, 0, 4), damage=b"\xc9\x33\x33")
    jacket = node(
        0,
        "HuntingJacket_Autumn",
        "Body",
        ex.BASE,
        children=[
            node(1, "SmallProtectorCase", "cargo", ex.BASE, loc=(0, 1, 0, 0),
                 damage=b"\xc9\x99\x99", children=[bottle, mystery]),
            bandage,
            case,
        ],
    )
    return ex.blob([jacket, node(7, "MountainBag_Green", "Back", ex.BASE),
                    node(8, "Pliers", "HND", ex.BASE)])


def built_nested() -> tuple[dict, dict]:
    expected = load("nested")
    doc = inv.build_doc(
        reader.decode_blob(nested_blob()),
        lookup_from(catalog_entry()["classes"]),
        steam64=expected["steam64"],
        read_at=expected["read_at"],
        saved=expected["saved"],
        catalog_meta=expected["catalog"],
    )
    return doc, expected


# --------------------------------------------------------------------------- #
# Comparación con tolerancia
# --------------------------------------------------------------------------- #


def same(actual, expected, path="doc"):
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"{path}: se esperaba un objeto"
        assert sorted(actual) == sorted(expected), f"{path}: claves distintas"
        for key in expected:
            same(actual[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list), f"{path}: se esperaba una lista"
        assert len(actual) == len(expected), f"{path}: longitud distinta"
        for index, (left, right) in enumerate(zip(actual, expected)):
            same(left, right, f"{path}[{index}]")
    elif isinstance(expected, float):
        assert isinstance(actual, (int, float)) and not isinstance(actual, bool), path
        assert actual == pytest.approx(expected, abs=1e-9), f"{path}: {actual!r} != {expected!r}"
    elif expected is None:
        assert actual is None, f"{path}: {actual!r} != null"
    else:
        assert actual == expected and type(actual) is type(expected), f"{path}: {actual!r} != {expected!r}"


# --------------------------------------------------------------------------- #
# build_doc
# --------------------------------------------------------------------------- #


def test_build_doc_reproduces_nested_fixture():
    doc, expected = built_nested()
    assert doc["roots"] == expected["roots"]
    same(doc["nodes"], expected["nodes"], "nodes")
    same(doc, expected)


def test_nested_reader_is_ok_and_three_levels_deep():
    decoded = reader.decode_blob(nested_blob())
    assert decoded["status"] == "ok"
    doc, _ = built_nested()
    assert inv.validate_doc(doc) == 9
    jacket = doc["nodes"][0]
    case = doc["nodes"][jacket["children"][0]]
    bottle = doc["nodes"][case["children"][0]]
    assert (jacket["at"], case["at"]["kind"], bottle["class"]) == ({"kind": "slot", "slot": "Body"}, "cargo", "WaterBottle")


def test_unknown_class_with_children_gets_inferred_grid():
    doc, _ = built_nested()
    case = next(item for item in doc["nodes"] if item["class"] == "Mod_MysteryCase")
    assert case["known"] is False and case["size"] is None and case["slots"] is None
    assert case["grid"] == {"w": 2, "h": 3, "source": "inferred"}
    assert "grid_inferred" in case["flags"]


def test_rotated_item_swaps_span():
    doc, _ = built_nested()
    case = doc["nodes"][1]
    assert (case["size"], case["span"], case["fits"]) == ([3, 4], [4, 3], True)


def test_native_only_unsupported_is_not_partial():
    # Datos nativos (munición) que el lector no confirma: el panel no los
    # muestra, así que la lectura no es parcial.
    data = ex.blob([ex.item(2, "CustomItem", "Body", ex.BASE, extra=b"\x80")])
    decoded = reader.decode_blob(data)
    assert decoded["status"] == "unsupported"
    assert decoded["inventory"][0]["state"] is not None
    doc = inv.build_doc(
        decoded,
        lookup_from(catalog_entry()["classes"]),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    assert doc["status"] == "ok" and doc["detail"] == ""
    assert inv.validate_doc(doc) == 1
    assert doc["nodes"][0]["known"] is False
    assert doc["catalog"]["unknown_classes"] == ["CustomItem"]


def test_status_partial_when_character_state_is_unreadable():
    data = ex.blob([ex.item(2, "Drop", "Body", ex.BASE)], script=b"\x01\x04\xca")
    doc = inv.build_doc(
        reader.decode_blob(data),
        lookup_from(catalog_entry()["classes"]),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    assert doc["status"] == "partial"
    # El nodo sí se leyó: el estado ilegible es el del personaje.
    assert doc["nodes"][0]["class"] == "Drop"


@pytest.mark.parametrize(
    "code,level",
    [
        (0, "ruined"),
        (13107, "badly_damaged"),
        (19005, "badly_damaged"),
        (32767, "damaged"),
        (39321, "worn"),
        (45874, "worn"),
        (45875, "pristine"),
        (65535, "pristine"),
    ],
)
def test_health_levels_use_front_cuts(code, level):
    damage = b"\xc7" if code is None else b"\xc9" + code.to_bytes(2, "little")
    data = ex.blob([ex.item(2, "Rag", "Body", ex.BASE, damage=damage)])
    doc = inv.build_doc(
        reader.decode_blob(data),
        lookup_from(catalog_entry()["classes"]),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    health = doc["nodes"][0]["health"]
    assert health["level"] == level and health["explicit"] is True
    assert health["value"] == pytest.approx(code / 65535, abs=1e-12)


def test_health_without_block_is_unknown_but_explicit_false():
    doc, _ = built_nested()
    empty = doc["nodes"][0]["health"]
    assert empty == {"value": None, "level": "unknown", "explicit": False}


def test_quantity_and_liquid_mapping():
    script = b"\x01\x11" + ex.real(805.5) + ex.compact(8192) + b"\x00\x00" + b"\xc7\x00"
    data = ex.blob([ex.item(2, "WaterBottle", "HND", script)])
    doc = inv.build_doc(
        reader.decode_blob(data),
        lookup_from(catalog_entry()["classes"]),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    quantity = doc["nodes"][0]["quantity"]
    # La parte decimal por encima de 0.01 marca la cantidad como aproximada.
    assert quantity["approx"] is True and quantity["value"] == pytest.approx(805.5)
    assert quantity["max"] == 1000
    assert doc["nodes"][0]["liquid"] == {"code": 8192, "name": "gasoline"}


@pytest.mark.parametrize(
    "script,liquid,flag",
    [
        (b"\x01\x10" + ex.compact(0) + b"\x00\x00\xc7\x00", None, False),
        (b"\x01\x10" + ex.compact(1234) + b"\x00\x00\xc7\x00", {"code": 1234, "name": None}, False),
        (b"\x01\x10" + ex.compact(512) + b"\x00\x00\xc7\x00", {"code": 512, "name": "water"}, False),
    ],
)
def test_liquid_codes(script, liquid, flag):
    data = ex.blob([ex.item(2, "WaterBottle", "HND", script)])
    doc = inv.build_doc(
        reader.decode_blob(data),
        lookup_from(catalog_entry()["classes"]),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    assert doc["nodes"][0]["liquid"] == liquid
    assert ("quantity_scale_unknown" in doc["nodes"][0]["flags"]) is flag


def test_quantity_c8_is_unknown_scale():
    data = ex.blob([node(0, "Rag", "Body", rag_script())])
    doc = inv.build_doc(
        reader.decode_blob(data),
        lookup_from(catalog_entry()["classes"]),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    assert doc["nodes"][0]["quantity"] is None
    assert doc["nodes"][0]["flags"] == ["quantity_scale_unknown"]


def test_out_of_grid_and_cargo_ambiguous():
    item = ex.item(2, "HuntingJacket_Autumn", "cargo", ex.BASE, loc=(0, 0, 0, 5))
    data = ex.blob([item])
    entries = catalog_entry()["classes"]
    entries["huntingjacket_autumn"]["cargo_ambiguous"] = True
    doc = inv.build_doc(
        reader.decode_blob(data),
        lookup_from(entries),
        steam64=STEAM64,
        read_at=READ_AT,
        saved={},
        catalog_meta={"state": "ready", "mods_source": "config"},
    )
    node0 = doc["nodes"][0]
    # Sin padre con rejilla no se decide `fits`; el nodo sí arrastra el aviso.
    assert node0["fits"] is None
    assert node0["flags"] == ["cargo_ambiguous"]


# --------------------------------------------------------------------------- #
# validate_doc
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", ["nested", "partial", "empty"])
def test_validate_doc_accepts_fixtures(name):
    doc = load(name)
    assert inv.validate_doc(doc) == len(doc["nodes"])


def test_validate_doc_accepts_built_doc():
    doc, _ = built_nested()
    assert inv.validate_doc(doc) == 9


def tiny_node(children=(), *, at=None, health=None) -> dict:
    return {
        "id": "0" * 32,
        "class": "Thing",
        "display_name": None,
        "known": False,
        "mod": None,
        "at": at or {"kind": "slot", "slot": "Body"},
        "size": None,
        "span": None,
        "fits": None,
        "grid": None,
        "slots": None,
        "health": health,
        "quantity": None,
        "liquid": None,
        "flags": ["unknown_class"],
        "children": list(children),
    }


def tiny_doc(nodes, roots) -> dict:
    # El `id` sale del índice del nodo: único y estable sin escribirlo a mano.
    for index, node in enumerate(nodes):
        node["id"] = f"{index + 1:032x}"
    return {
        "schema": 2,
        "source": "players.db",
        "steam64": STEAM64,
        "status": "ok",
        "detail": "",
        "read_at": READ_AT,
        "saved": {
            "saved_at": None,
            "precision_s": None,
            "db_mtime": None,
            "alive": True,
            "storage_version": 144,
        },
        "catalog": {
            "state": "ready",
            "fingerprint": None,
            "mods_source": "none",
            "mods": [],
            "unreadable": [],
            "unknown_classes": [],
        },
        "roots": list(roots),
        "nodes": list(nodes),
    }


def test_tiny_doc_is_valid():
    doc = tiny_doc([tiny_node(children=[1]), tiny_node(children=[2]), tiny_node()], roots=[0])
    assert inv.validate_doc(doc) == 3


def test_validate_doc_rejects_extra_key():
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["extra"] = 1
    with pytest.raises(ValueError, match="inesperadas"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_extra_node_key():
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["nodes"][0]["position"] = [1, 2, 3]
    with pytest.raises(ValueError, match="inesperadas"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_out_of_range_index():
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["nodes"][0]["children"] = [7]
    with pytest.raises(ValueError, match="fuera de rango"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_cycle():
    doc = tiny_doc([tiny_node(children=[1]), tiny_node(children=[0])], roots=[])
    with pytest.raises(ValueError, match="ciclo"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_double_parent():
    doc = tiny_doc([tiny_node(children=[1, 2]), tiny_node(children=[2]), tiny_node()], roots=[0])
    with pytest.raises(ValueError, match="más de un padre"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_orphan():
    doc = tiny_doc([tiny_node(), tiny_node()], roots=[0])
    with pytest.raises(ValueError, match="sin padre"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_unknown_level():
    doc = tiny_doc([tiny_node(health={"value": 0.4, "level": "broken", "explicit": True})], roots=[0])
    with pytest.raises(ValueError, match="level"):
        inv.validate_doc(doc)


@pytest.mark.parametrize("flip", [0, 1, "false", None])
def test_validate_doc_rejects_non_bool_flip(flip):
    at = {"kind": "cargo", "col": 0, "row": 0, "flip": flip}
    doc = tiny_doc([tiny_node(at=at)], roots=[0])
    with pytest.raises(ValueError, match="flip"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_duplicate_id():
    doc = tiny_doc([tiny_node(), tiny_node()], roots=[0, 1])
    doc["nodes"][1]["id"] = doc["nodes"][0]["id"]
    with pytest.raises(ValueError, match="duplicado"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_too_deep():
    nodes = [tiny_node() for _ in range(34)]
    for index in range(len(nodes) - 1):
        nodes[index]["children"] = [index + 1]
    doc = tiny_doc(nodes, roots=[0])
    with pytest.raises(ValueError, match="profundidad"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_bad_schema_and_enums():
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["schema"] = 1
    with pytest.raises(ValueError, match="schema"):
        inv.validate_doc(doc)
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["status"] = "fine"
    with pytest.raises(ValueError, match="status"):
        inv.validate_doc(doc)
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["catalog"]["unknown_classes"] = ["b", "a"]
    with pytest.raises(ValueError, match="ordenada"):
        inv.validate_doc(doc)


def test_validate_doc_rejects_unknown_flag():
    doc = tiny_doc([tiny_node()], roots=[0])
    doc["nodes"][0]["flags"] = ["invented"]
    with pytest.raises(ValueError, match="flags"):
        inv.validate_doc(doc)


def test_validate_doc_does_not_mutate_input():
    doc = tiny_doc([tiny_node(children=[1]), tiny_node()], roots=[0])
    before = copy.deepcopy(doc)
    inv.validate_doc(doc)
    assert doc == before
