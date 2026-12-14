"""Nombres en castellano: `stringtable.csv` de los PBO (`sgpanel/catalog/strings.py`).

Los CSV y los PBO de estos tests son sintéticos (`tests/pbofake.py`); el
oráculo real está en `test_catalog_real.py`, que se salta sin `SGPANEL_DAYZ_DIR`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sgpanel.catalog import build_catalog, strings

from . import pbofake

HEADER = ("Language", "original", "english", "czech", "spanish")


def _csv(rows: list[dict[str, str]], header: tuple[str, ...] = HEADER) -> bytes:
    """`stringtable.csv` con la cabecera del juego y una fila por clave."""
    lines = [",".join(f'"{name}"' for name in header)]
    for row in rows:
        cells = [row.get("key", "")]
        cells += [row.get(name.lower(), "") for name in header[1:]]
        lines.append(",".join(f'"{cell}"' for cell in cells))
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _config(name: str, display_name: str, size: tuple[int, int] = (2, 3)) -> bytes:
    builder = pbofake.RapBuilder()
    node = builder.cls("CfgVehicles").cls(name, "Clothing")
    node.set("displayName", display_name)
    node.set("itemSize", list(size))
    return builder.build()


def _server(tmp_path: Path, rows: list[dict[str, str]]) -> Path:
    """Servidor mínimo con los textos donde los pone el juego: `dta/languagecore.pbo`."""
    server = tmp_path / "server"
    (server / "Addons").mkdir(parents=True)
    (server / "dta").mkdir()
    (server / "dta" / "languagecore.pbo").write_bytes(
        pbofake.build_pbo([("stringtable.csv", _csv(rows))])
    )
    return server


# ---------------------------------------------------------------------------
# Tabla del CSV
# ---------------------------------------------------------------------------
def test_table_prefers_spanish_then_english_then_original() -> None:
    table = strings.parse_table(
        _csv(
            [
                {"key": "str_a", "spanish": "Camiseta", "english": "T-Shirt"},
                {"key": "str_b", "spanish": "", "english": "T-Shirt"},
                {"key": "str_c", "original": "T-Shirt"},
            ]
        )
    )
    assert table == {"str_a": "Camiseta", "str_b": "T-Shirt", "str_c": "T-Shirt"}


def test_table_drops_rows_without_any_text() -> None:
    table = strings.parse_table(_csv([{"key": "str_a", "spanish": "Camiseta"}, {"key": "str_b"}]))
    assert table == {"str_a": "Camiseta"}


def test_table_keeps_commas_and_newlines_inside_quotes() -> None:
    table = strings.parse_table(
        _csv([{"key": "str_a", "spanish": "Camiseta roja, de manga corta\ncon cuello"}])
    )
    assert table == {"str_a": "Camiseta roja, de manga corta\ncon cuello"}


def test_table_without_language_columns_is_dropped() -> None:
    assert strings.parse_table(_csv([{"key": "str_a"}], ("Language", "czech"))) is None
    assert strings.parse_table(b"") is None


def test_table_with_binary_junk_is_dropped() -> None:
    # Ni UTF-8 ni cp1252: un CSV que no es texto se ignora.
    assert strings.parse_table(bytes([0x81, 0x8D, 0x90, 0x9D])) is None


def test_table_accepts_utf8_bom() -> None:
    table = strings.parse_table(b"\xef\xbb\xbf" + _csv([{"key": "str_a", "spanish": "Camiseta"}]))
    assert table == {"str_a": "Camiseta"}


# ---------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------
def test_display_name_is_resolved_case_insensitively(tmp_path: Path) -> None:
    server = _server(
        tmp_path, [{"key": "str_cfgvehicles_tshirt_beige0", "spanish": "Camiseta beige"}]
    )
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("TShirt_Beige", "$STR_CfgVehicles_TShirt_Beige0"))])
    )
    catalog = build_catalog(server, [], tmp_path / "cache")
    assert catalog.state == "ready", catalog.error
    entry = catalog.lookup("TShirt_Beige")
    assert entry is not None
    assert entry["display_name"] == "Camiseta beige"


def test_language_falls_back_to_english_and_original(tmp_path: Path) -> None:
    server = _server(
        tmp_path,
        [
            {"key": "str_english_only", "english": "Bandage"},
            {"key": "str_original_only", "original": "Rag"},
        ],
    )
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo(
            [
                (
                    "config.bin",
                    _config("BandageDressing", "$STR_english_only"),
                )
            ]
        )
    )
    (server / "Addons" / "rare.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("Rag", "$STR_original_only"))])
    )
    catalog = build_catalog(server, [], tmp_path / "cache")
    assert catalog.lookup("BandageDressing")["display_name"] == "Bandage"
    assert catalog.lookup("Rag")["display_name"] == "Rag"


def test_missing_key_leaves_the_class_without_a_name(tmp_path: Path) -> None:
    server = _server(tmp_path, [{"key": "str_otra_cosa", "spanish": "Otra cosa"}])
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("Stranger", "$STR_cfgVehicles_stranger0"))])
    )
    catalog = build_catalog(server, [], tmp_path / "cache")
    entry = catalog.lookup("Stranger")
    assert entry is not None
    assert entry["display_name"] is None


def test_literal_display_name_is_untouched(tmp_path: Path) -> None:
    server = _server(tmp_path, [{"key": "str_literal", "spanish": "No me uses"}])
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("Literal", "Literal"))])
    )
    catalog = build_catalog(server, [], tmp_path / "cache")
    assert catalog.lookup("Literal")["display_name"] == "Literal"


def test_mod_overrides_a_vanilla_key(tmp_path: Path) -> None:
    server = _server(
        tmp_path, [{"key": "str_cfgvehicles_barrel_green0", "spanish": "Bidón"}]
    )
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("Barrel_Green", "$STR_CfgVehicles_Barrel_Green0"))])
    )
    mod = tmp_path / "@Mod"
    (mod / "addons").mkdir(parents=True)
    (mod / "addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo(
            [
                (
                    "stringtable.csv",
                    _csv([{"key": "str_cfgvehicles_barrel_green0", "spanish": "Barril"}]),
                )
            ]
        )
    )
    catalog = build_catalog(server, [mod], tmp_path / "cache")
    assert catalog.state == "ready", catalog.error
    assert catalog.mods == ["@Mod"]
    assert catalog.lookup("Barrel_Green")["display_name"] == "Barril"


def test_corrupt_stringtable_is_ignored(tmp_path: Path) -> None:
    server = _server(tmp_path, [])
    (server / "dta" / "languagecore.pbo").write_bytes(
        pbofake.build_pbo([("stringtable.csv", bytes([0x81, 0x8D, 0x90]))])
    )
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("Barrel_Green", "$STR_cfgVehicles_Barrel_Green0"))])
    )
    catalog = build_catalog(server, [], tmp_path / "cache")
    assert catalog.state == "ready", catalog.error
    assert catalog.unreadable == []
    entry = catalog.lookup("Barrel_Green")
    assert entry is not None and entry["display_name"] is None


# ---------------------------------------------------------------------------
# Caché
# ---------------------------------------------------------------------------
@pytest.fixture()
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = strings.parse_table

    def counting(data: bytes) -> "dict[str, str] | None":
        calls.append(len(data))
        return original(data)

    monkeypatch.setattr(strings, "parse_table", counting)
    return calls


def test_warm_start_does_not_reparse_the_csv(tmp_path: Path, parsed: list[int]) -> None:
    server = _server(tmp_path, [{"key": "str_camiseta", "spanish": "Camiseta"}])
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("TShirt_Beige", "$STR_camiseta"))])
    )
    cache = tmp_path / "cache"
    first = build_catalog(server, [], cache)
    assert first.lookup("TShirt_Beige")["display_name"] == "Camiseta"
    assert len(parsed) == 1
    assert list(cache.glob("strings-*.json"))

    parsed.clear()
    second = build_catalog(server, [], cache)
    assert parsed == []
    assert second.fingerprint == first.fingerprint
    assert second.lookup("TShirt_Beige")["display_name"] == "Camiseta"

    # Sin el catálogo resuelto, pero con el índice: el sha del CSV sale del
    # índice (ni se relee el PBO) y la tabla, de `strings-<sha>.json`.
    for path in cache.glob("effective-*.json"):
        path.unlink()
    parsed.clear()
    third = build_catalog(server, [], cache)
    assert parsed == []
    assert third.fingerprint == first.fingerprint
    assert third.lookup("TShirt_Beige")["display_name"] == "Camiseta"


def test_changing_the_csv_invalidates_the_catalog(tmp_path: Path, parsed: list[int]) -> None:
    server = _server(tmp_path, [{"key": "str_camiseta", "spanish": "Camiseta"}])
    (server / "Addons" / "gear.pbo").write_bytes(
        pbofake.build_pbo([("config.bin", _config("TShirt_Beige", "$STR_camiseta"))])
    )
    cache = tmp_path / "cache"
    first = build_catalog(server, [], cache)
    assert first.lookup("TShirt_Beige")["display_name"] == "Camiseta"

    (server / "dta" / "languagecore.pbo").write_bytes(
        pbofake.build_pbo(
            [
                (
                    "stringtable.csv",
                    _csv([{"key": "str_camiseta", "spanish": "Camiseta de lino"}]),
                )
            ]
        )
    )
    parsed.clear()
    second = build_catalog(server, [], cache)
    assert second.fingerprint != first.fingerprint
    assert second.lookup("TShirt_Beige")["display_name"] == "Camiseta de lino"
    assert len(parsed) == 1
