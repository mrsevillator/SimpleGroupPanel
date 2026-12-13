"""Constructores sintéticos de PBO, `config.bin` (`raP`) y `config.cpp`.

Los tests del catálogo no usan datos reales: este módulo escribe los mismos
formatos que lee `sgpanel/catalog/`, incluido el LZSS relativo de BIS (el de
`Cprs` y el que deja pboProject al comprimir un `config.bin` entero).
"""

from __future__ import annotations

import hashlib
import struct
from typing import Any

PBO_MAGIC = b"\x00sreV"
RAP_MAGIC = b"\x00raP"
METHOD_UNCOMPRESSED = 0
METHOD_PACKED = 0x43707273  # "Cprs"
METHOD_VERS = 0x56657273  # "sreV"


# ---------------------------------------------------------------------------
# LZSS
# ---------------------------------------------------------------------------
def lzss_compress(data: bytes, *, max_distance: int = 4095, min_match: int = 3) -> bytes:
    """Comprime con LZSS relativo de BIS (distancias medidas desde el presente)."""
    out = bytearray()
    table: dict[bytes, list[int]] = {}
    index = 0
    size = len(data)
    while index < size:
        flag_pos = len(out)
        out.append(0)
        flags = 0
        for bit in range(8):
            if index >= size:
                break
            best_length = 0
            best_distance = 0
            if size - index >= min_match:
                for candidate in table.get(data[index : index + min_match], ()):
                    distance = index - candidate
                    if distance > max_distance:
                        continue
                    length = 0
                    while (
                        length < 18
                        and index + length < size
                        and data[candidate + length] == data[index + length]
                    ):
                        length += 1
                    if length > best_length:
                        best_length = length
                        best_distance = distance
                        if best_length == 18:
                            break
            if best_length >= min_match:
                out.append(best_distance & 0xFF)
                out.append(((best_distance >> 4) & 0xF0) | (best_length - 3))
                consumed = best_length
            else:
                flags |= 1 << bit
                out.append(data[index])
                consumed = 1
            for step in range(consumed):
                position = index + step
                if size - position >= min_match:
                    table.setdefault(data[position : position + min_match], []).append(position)
            index += consumed
        out[flag_pos] = flags
    return bytes(out)


def lzss_spaces(count: int) -> bytes:
    """Stream LZSS mínimo que expande a `count` espacios (referencias al vacío).

    Es el relleno que produce pboProject antes del `\\0raP`: una referencia hacia
    atrás que cae antes del inicio de la salida y el decodificador rellena con
    0x20. Solo sirve para `count` múltiplos de 3.
    """
    if count % 3:
        raise ValueError("count debe ser múltiplo de 3")
    out = bytearray([0x00])
    for _ in range(count // 3):
        out += bytes([0x01, 0x00])
    return bytes(out)


# ---------------------------------------------------------------------------
# PBO
# ---------------------------------------------------------------------------
def build_pbo(
    entries: list[tuple[str, bytes]],
    *,
    prefix: str = "",
    compress: bool | set[str] = False,
    trailer: bool = True,
) -> bytes:
    """Escribe un PBO completo con cabecera `Vers` y, si se pide, sha1 final."""
    packed = set()
    if compress is True:
        packed = {name for name, _ in entries}
    elif isinstance(compress, set):
        packed = set(compress)

    header = bytearray()
    header += b"\x00" + struct.pack("<I", METHOD_VERS) + b"\x00" * 16
    header += b"prefix\x00" + prefix.encode("latin-1") + b"\x00"
    header += b"\x00"  # fin de propiedades

    blocks = bytearray()
    for name, payload in entries:
        raw = payload
        method = METHOD_UNCOMPRESSED
        original = 0
        if name in packed:
            raw = lzss_compress(payload)
            method = METHOD_PACKED
            original = len(payload)
        header += name.encode("latin-1") + b"\x00"
        header += struct.pack("<5I", method, original, 0, 0, len(raw))
        blocks += raw
    header += b"\x00" + b"\x00" * 20  # terminador de la tabla

    body = bytes(header) + bytes(blocks)
    if not trailer:
        return body
    return body + b"\x00" + hashlib.sha1(body).digest()


# ---------------------------------------------------------------------------
# config.bin (raP)
# ---------------------------------------------------------------------------
def _cstring(text: str) -> bytes:
    return text.encode("latin-1") + b"\x00"


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _scalar_parts(value: Any) -> tuple[int, bytes]:
    if isinstance(value, str):
        return 0, _cstring(value)
    if isinstance(value, bool):
        return 2, struct.pack("<i", 1 if value else 0)
    if isinstance(value, int):
        return 2, struct.pack("<i", value)
    if isinstance(value, float):
        return 1, struct.pack("<f", value)
    raise TypeError(f"valor no representable en config.bin: {value!r}")


def _scalar(value: Any) -> bytes:
    subtype, payload = _scalar_parts(value)
    return bytes([subtype]) + payload


def _array(values: list[Any]) -> bytes:
    out = bytearray(_varint(len(values)))
    for value in values:
        if isinstance(value, list):
            out += b"\x03" + _array(value)
        else:
            out += _scalar(value)
    return bytes(out)


class RapNode:
    """Nodo de un `config.bin` sintético, con sus entradas en orden."""

    def __init__(self, name: str = "", parent: str = ""):
        self.name = name
        self.parent = parent
        self.entries: list[tuple[Any, ...]] = []

    def cls(self, name: str, parent: str = "") -> "RapNode":
        node = RapNode(name, parent)
        self.entries.append(("class", name, node))
        return node

    def extern(self, name: str) -> "RapNode":
        self.entries.append(("extern", name))
        return self

    def delete(self, name: str) -> "RapNode":
        self.entries.append(("delete", name))
        return self

    def set(self, name: str, value: Any) -> "RapNode":
        self.entries.append(("array" if isinstance(value, list) else "scalar", name, value))
        return self

    def append(self, name: str, values: list[Any]) -> "RapNode":
        self.entries.append(("append", name, list(values)))
        return self

    def _encode(self) -> bytes:
        out = bytearray(_cstring(self.parent))
        out += _varint(len(self.entries))
        patches: list[tuple[int, RapNode]] = []
        for entry in self.entries:
            kind = entry[0]
            if kind == "class":
                _, name, node = entry
                out += b"\x00" + _cstring(name)
                patches.append((len(out), node))
                out += b"\x00" * 4
            elif kind == "scalar":
                _, name, value = entry
                subtype, payload = _scalar_parts(value)
                out += b"\x01" + bytes([subtype]) + _cstring(name) + payload
            elif kind == "array":
                _, name, values = entry
                out += b"\x02" + _cstring(name) + _array(values)
            elif kind == "extern":
                out += b"\x03" + _cstring(entry[1])
            elif kind == "delete":
                out += b"\x04" + _cstring(entry[1])
            elif kind == "append":
                _, name, values = entry
                out += b"\x05" + struct.pack("<I", 0) + _cstring(name) + _array(values)
            else:  # pragma: no cover - uso interno
                raise AssertionError(kind)
        self._patches = patches  # type: ignore[attr-defined]
        return bytes(out)


class RapBuilder:
    """Ensambla un `config.bin` con varios niveles de clases anidadas.

    Uso:
        b = RapBuilder()
        veh = b.cls("CfgVehicles")
        bag = veh.cls("Bag", "Clothing")
        bag.set("itemSize", [5, 7])
        bag.cls("Cargo").set("itemsCargoSize", [7, 8])
        data = b.build()
    """

    def __init__(self) -> None:
        self.root = RapNode()

    def cls(self, name: str, parent: str = "") -> RapNode:
        return self.root.cls(name, parent)

    def extern(self, name: str) -> "RapBuilder":
        self.root.extern(name)
        return self

    def set(self, name: str, value: Any) -> "RapBuilder":
        self.root.set(name, value)
        return self

    def build(self) -> bytes:
        bodies: list[bytes] = []
        nodes: list[RapNode] = []

        def walk(node: RapNode) -> None:
            nodes.append(node)
            bodies.append(node._encode())
            for entry in node.entries:
                if entry[0] == "class":
                    walk(entry[2])

        walk(self.root)
        offsets: list[int] = []
        cursor = 16
        for body in bodies:
            offsets.append(cursor)
            cursor += len(body)
        index_of = {id(node): position for position, node in enumerate(nodes)}
        patched: list[bytes] = []
        for position, node in enumerate(nodes):
            body = bytearray(bodies[position])
            for field, child in node._patches:  # type: ignore[attr-defined]
                struct.pack_into("<I", body, field, offsets[index_of[id(child)]])
            patched.append(bytes(body))
        header = RAP_MAGIC + b"\x00\x00\x00\x00" + struct.pack("<I", 8) + struct.pack("<I", 0)
        return header + b"".join(patched)


def build_rap(root: RapNode | None = None) -> bytes:
    """Atajo: serializa un `RapNode` raíz ya construido."""
    builder = RapBuilder()
    if root is not None:
        builder.root = root
    return builder.build()
