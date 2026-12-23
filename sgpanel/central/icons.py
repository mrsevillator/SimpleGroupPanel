"""Iconos de objetos del panel central: PNG por clase en `data_dir/icons/`.

Los PNG **nunca** viven en el repo: se suben por la ruta del central y se
guardan en disco. El nombre de la clase se valida con una regex estricta y se
guarda en minúsculas como `<clase>.png`. Las escrituras son atómicas (`*.tmp`
en el mismo directorio + `os.replace`, como `_write_json` de `catalog/store.py`).
"""

from __future__ import annotations

import os
import re
import struct
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")

#: Tamaño máximo de un icono (1 MiB).
MAX_ICON_BYTES = 1 << 20

#: Nombre de clase válido. Se guarda en minúsculas.
CLASS_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")

#: Firma PNG.
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: Lado mínimo y máximo en píxeles del IHDR.
MIN_SIDE = 1
MAX_SIDE = 1024

#: 8 (firma) + 4 (longitud) + 4 («IHDR») + 13 (datos) + 4 (CRC).
PNG_HEADER_BYTES = 33


class IconInvalid(ValueError):
    """Nombre de clase o contenido PNG inválido (422 en la ruta)."""


class IconTooLarge(ValueError):
    """Icono por encima de `MAX_ICON_BYTES` (413 en la ruta)."""


def normalize_name(name: str) -> str:
    """Nombre de clase validado y en minúsculas; `ValueError` si no vale."""
    text = name if isinstance(name, str) else ""
    if not CLASS_RE.fullmatch(text):
        raise IconInvalid("nombre de clase inválido")
    return text.lower()


def _check_png(data: bytes) -> tuple[int, int]:
    """Valida firma PNG y chunk IHDR; devuelve `(ancho, alto)`."""
    if not data.startswith(PNG_SIGNATURE):
        raise IconInvalid("no tiene firma PNG")
    if len(data) < PNG_HEADER_BYTES:
        raise IconInvalid("PNG demasiado corto: falta el chunk IHDR")
    length = struct.unpack(">I", data[8:12])[0]
    if data[12:16] != b"IHDR" or length != 13:
        raise IconInvalid("chunk IHDR ilegible")
    width, height = struct.unpack(">II", data[16:24])
    if not (MIN_SIDE <= width <= MAX_SIDE and MIN_SIDE <= height <= MAX_SIDE):
        raise IconInvalid(
            f"tamaño fuera de rango [{MIN_SIDE}, {MAX_SIDE}]: {width}x{height}"
        )
    return width, height


def _when_free(step: Callable[[], T], tries: int = 250) -> T:
    """Repite `step` mientras otro tenga abierto el fichero, hasta medio segundo.

    Windows no deja cambiar ni borrar un fichero que alguien está leyendo, ni abrirlo justo cuando
    se cambia. Un cerrojo no serviría: con el disco parado, quien lee haría esperar a los demás.
    """
    while True:
        try:
            return step()
        except PermissionError:
            tries -= 1
            if not tries:
                raise
            time.sleep(0.002)


class IconStore:
    """Iconos PNG por clase guardados en un directorio."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def _path_for(self, name: str) -> Path:
        return self.directory / f"{normalize_name(name)}.png"

    def names(self) -> list[str]:
        """Clases disponibles (minúsculas, ordenadas) de los `*.png` válidos."""
        if not self.directory.is_dir():
            return []
        found: list[str] = []
        for entry in self.directory.iterdir():
            if entry.suffix != ".png" or not entry.is_file():
                continue
            if entry.stem != entry.stem.lower():
                continue
            if not CLASS_RE.fullmatch(entry.stem):
                continue
            found.append(entry.stem)
        return sorted(set(found))

    def read(self, name: str) -> bytes | None:
        """El PNG de esa clase, o `None` si no se puede leer; `ValueError` si el nombre no es válido."""
        target = self._path_for(name)
        try:
            return _when_free(target.read_bytes)
        except OSError:
            return None

    def put(self, name: str, data: bytes) -> None:
        """Guarda un PNG validado con escritura atómica.

        Lanza `IconTooLarge` si pasa de `MAX_ICON_BYTES` e `IconInvalid` (ambas
        `ValueError`) si el nombre o el PNG no valen.
        """
        target = self._path_for(name)
        if len(data) > MAX_ICON_BYTES:
            raise IconTooLarge(f"icono demasiado grande: {len(data)} bytes")
        _check_png(data)
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        try:
            with open(tmp, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            _when_free(lambda: os.replace(tmp, target))
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def delete(self, name: str) -> bool:
        """Borra el icono de esa clase; `True` si existía."""
        target = self._path_for(name)
        try:
            _when_free(target.unlink)
        except FileNotFoundError:
            return False
        return True


__all__ = [
    "CLASS_RE",
    "IconInvalid",
    "IconStore",
    "IconTooLarge",
    "MAX_ICON_BYTES",
    "normalize_name",
]
