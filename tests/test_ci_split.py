"""El reparto de la batería entre las máquinas del CI: entre todas la pasan entera y ninguna prueba se repite."""

from __future__ import annotations

import random

import pytest

from .conftest import part_of

NODEIDS = [f"tests/test_{name}.py::test_{n}[{n % 3}]" for name in "abcde" for n in range(7)]


@pytest.mark.parametrize("total", [1, 2, 3, 4, 7, len(NODEIDS) + 1])
def test_entre_todas_las_partes_esta_la_bateria_entera(total):
    parts = []
    for index in range(1, total + 1):
        shuffled = random.Random(index).sample(NODEIDS, len(NODEIDS))  # cada máquina, en otro orden
        parts.append(part_of(shuffled, f"{index}/{total}"))
    assert sorted(nodeid for part in parts for nodeid in part) == sorted(NODEIDS)
    assert max(map(len, parts)) - min(map(len, parts)) <= 1


@pytest.mark.parametrize("part", ["0/4", "5/4"])
def test_una_parte_que_no_existe_no_pasa_en_silencio(part):
    with pytest.raises(pytest.UsageError):
        part_of(NODEIDS, part)
