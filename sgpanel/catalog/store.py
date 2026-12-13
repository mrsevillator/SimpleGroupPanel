"""Caché en disco del catálogo: configs parseados y catálogo resuelto.

Dos capas:

- `addon-<sha256 del config>.json`: árbol sin resolver de un PBO. Es inmutable
  (el nombre es el hash de su contenido).
- `effective-<huella>.json`: catálogo resuelto. La huella es el sha256 de la
  lista ordenada `(pbo, sha256 del config)` más la revisión del lector.

La invalidación es barata: un `index.json` guarda `(ruta, tamaño, mtime_ns)` de
cada PBO con su sha, así que un arranque en caliente solo hace `stat` y, como
mucho, relee el PBO que cambió.

Todas las escrituras son atómicas: `.tmp` en el mismo directorio y `os.replace`.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from . import cfgtext, rap
from .merge import READER_REVISION

CACHE_SCHEMA = 1
INDEX_NAME = "index.json"


def _read_json(path: Path) -> Any:
    try:
        text = path.read_text("utf-8")
    except OSError:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _write_json(path: Path, payload: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    os.replace(tmp, path)


def parse_members(members: list[tuple[str, bytes]]) -> dict[str, Any]:
    """Convierte los miembros config de un PBO en un payload de caché."""
    configs: list[rap.RapClass] = []
    partial = False
    for name, data in members:
        if name.lower().endswith(".cpp"):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("latin-1")
            tree, marked = cfgtext.parse_cpp(text)
            partial = partial or marked
        else:
            tree = rap.parse_config(data)
        configs.append(tree)
    return {
        "schema": CACHE_SCHEMA,
        "revision": READER_REVISION,
        "partial": partial,
        "configs": [config.to_json() for config in configs],
    }


class Store:
    """Índice y ficheros de caché de un directorio del catálogo."""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._path = self.cache_dir / INDEX_NAME
        self._index: dict[str, tuple[int, int, str]] = {}
        self._dirty = False
        self._load_index()

    # -- índice ---------------------------------------------------------
    def _load_index(self) -> None:
        raw = _read_json(self._path)
        if not isinstance(raw, dict) or raw.get("schema") != CACHE_SCHEMA:
            return
        addons = raw.get("addons")
        if not isinstance(addons, dict):
            return
        entries: dict[str, tuple[int, int, str]] = {}
        for key, value in addons.items():
            if (
                isinstance(key, str)
                and isinstance(value, list)
                and len(value) == 3
                and isinstance(value[0], int)
                and isinstance(value[1], int)
                and isinstance(value[2], str)
            ):
                entries[key] = (value[0], value[1], value[2])
        self._index = entries

    def remembered(self, key: str, signature: tuple[int, int]) -> str | None:
        """sha recordado para `key` si `(tamaño, mtime_ns)` siguen iguales."""
        entry = self._index.get(key)
        if entry is None or entry[0] != signature[0] or entry[1] != signature[1]:
            return None
        return entry[2]

    def remember(self, key: str, signature: tuple[int, int], digest: str) -> None:
        if self._index.get(key) != (signature[0], signature[1], digest):
            self._index[key] = (signature[0], signature[1], digest)
            self._dirty = True

    def flush(self) -> None:
        if not self._dirty:
            return
        payload = {
            "schema": CACHE_SCHEMA,
            "revision": READER_REVISION,
            "addons": {key: list(value) for key, value in self._index.items()},
        }
        _write_json(self._path, payload)
        self._dirty = False

    # -- addons ---------------------------------------------------------
    def _addon_path(self, digest: str) -> Path:
        return self.cache_dir / f"addon-{digest}.json"

    def load_addon(self, digest: str) -> dict[str, Any] | None:
        raw = _read_json(self._addon_path(digest))
        if not isinstance(raw, dict):
            return None
        if raw.get("schema") != CACHE_SCHEMA or raw.get("revision") != READER_REVISION:
            return None
        configs = raw.get("configs")
        if not isinstance(configs, list):
            return None
        return raw

    def save_addon(self, digest: str, payload: dict[str, Any]) -> None:
        _write_json(self._addon_path(digest), payload)

    # -- catálogo resuelto ----------------------------------------------
    def _effective_path(self, fingerprint: str) -> Path:
        return self.cache_dir / f"effective-{fingerprint}.json"

    def load_effective(self, fingerprint: str) -> dict[str, Any] | None:
        raw = _read_json(self._effective_path(fingerprint))
        if not isinstance(raw, dict):
            return None
        if raw.get("schema") != CACHE_SCHEMA or raw.get("revision") != READER_REVISION:
            return None
        if raw.get("fingerprint") != fingerprint or not isinstance(raw.get("classes"), dict):
            return None
        return raw

    def save_effective(self, fingerprint: str, payload: dict[str, Any]) -> None:
        _write_json(self._effective_path(fingerprint), payload)


def fingerprint(digests: list[tuple[str, str | None]]) -> str:
    """Huella del catálogo: lista ordenada `(ruta, sha)` y revisión del lector."""
    digest = hashlib.sha256()
    digest.update(READER_REVISION.encode("ascii"))
    for key, sha in digests:
        digest.update(b"\0")
        digest.update(key.encode("utf-8"))
        digest.update(b"=")
        digest.update((sha or "-").encode("ascii"))
    return digest.hexdigest()
