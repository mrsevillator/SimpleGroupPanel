"""Caché del catálogo: huella, invalidación barata y escritura atómica."""

from __future__ import annotations

from pathlib import Path

import pytest

from sgpanel.catalog import build_catalog, rap

from . import pbofake


def _config(name: str, size: tuple[int, int] = (2, 3), extra: str = "") -> bytes:
    builder = pbofake.RapBuilder()
    vehicles = builder.cls("CfgVehicles")
    node = vehicles.cls(name, "Clothing")
    node.set("itemSize", list(size))
    if extra:
        node.set("descriptionShort", extra)
    return builder.build()


def _server(tmp_path: Path) -> tuple[Path, list[Path]]:
    server = tmp_path / "server"
    addons = server / "Addons"
    addons.mkdir(parents=True)
    pbos = []
    for name in ("A", "B"):
        path = addons / f"{name.lower()}.pbo"
        path.write_bytes(pbofake.build_pbo([("config.bin", _config(name))]))
        pbos.append(path)
    return server, pbos


@pytest.fixture()
def counter(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = rap.parse_config

    def counting(data: bytes) -> "rap.RapClass":
        calls.append(len(data))
        return original(data)

    monkeypatch.setattr(rap, "parse_config", counting)
    return calls


def test_same_fingerprint_does_not_reparse(tmp_path: Path, counter: list[int]) -> None:
    server, pbos = _server(tmp_path)
    cache = tmp_path / "cache"

    first = build_catalog(server, [], cache)
    assert first.state == "ready", first.error
    assert len(counter) == len(pbos)

    counter.clear()
    second = build_catalog(server, [], cache)
    assert counter == []
    assert second.fingerprint == first.fingerprint
    assert second.lookup("A") == first.lookup("A")

    assert (cache / "index.json").is_file()
    assert list(cache.glob("addon-*.json"))
    assert list(cache.glob("effective-*.json"))
    assert not list(cache.glob("*.tmp"))


def test_touching_one_pbo_reparses_only_that(tmp_path: Path, counter: list[int]) -> None:
    server, pbos = _server(tmp_path)
    cache = tmp_path / "cache"
    first = build_catalog(server, [], cache)
    assert first.state == "ready"

    counter.clear()
    pbos[1].write_bytes(
        pbofake.build_pbo(
            [("config.bin", _config("B", (9, 9), extra="contenido nuevo y más largo"))]
        )
    )
    second = build_catalog(server, [], cache)
    assert len(counter) == 1
    assert second.fingerprint != first.fingerprint
    changed = second.lookup("B")
    assert changed is not None and changed["size"] == [9, 9]
    assert second.lookup("A") == first.lookup("A")


def test_missing_index_rehashes_but_keeps_the_effective_cache(
    tmp_path: Path, counter: list[int]
) -> None:
    server, _pbos = _server(tmp_path)
    cache = tmp_path / "cache"
    first = build_catalog(server, [], cache)
    (cache / "index.json").unlink()

    counter.clear()
    second = build_catalog(server, [], cache)
    assert second.state == "ready"
    # Sin índice se releen los configs para rehashear, pero la huella coincide
    # y el catálogo resuelto sale de `effective-<huella>.json`: ni un parseo.
    assert counter == []
    assert second.fingerprint == first.fingerprint


def test_cached_addon_is_immutable_and_keyed_by_digest(tmp_path: Path, counter: list[int]) -> None:
    server, _pbos = _server(tmp_path)
    cache = tmp_path / "cache"
    build_catalog(server, [], cache)
    addon_files = sorted(cache.glob("addon-*.json"))
    assert len(addon_files) == 2
    before = {path.name: path.read_bytes() for path in addon_files}

    build_catalog(server, [], cache)
    after = {path.name: path.read_bytes() for path in addon_files}
    assert before == after
