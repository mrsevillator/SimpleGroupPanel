"""De las horas ya contadas (`heat_tracks`) a lo que pinta la pantalla: la rejilla, su lista de sitios y sus números.

Puro: no sabe de dónde salen las horas. Una respuesta lleva todo lo de una imagen, para que el mapa, la lista y los números
cuenten siempre lo mismo. Las reglas, una a una, en `tests/test_heat_view.py`.
"""

from __future__ import annotations

import datetime as dt
import math
from array import array
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from functools import cached_property
from heapq import heapify, heappop
from itertools import accumulate
from operator import sub
from statistics import median
from typing import Any

from .heat_tracks import CELL, FINE, HOUR, STRIDE, TICK, cell_of

VIEWS = ("zones", "paths", "fights", "loot", "spawns")
DAYS = (1, 7, 30)
#: Un sitio de la lista es lo que hay a menos de esto de su centro, y dos sitios no están más cerca que lo segundo.
SPOT_METERS = 450.0
APART_METERS = 850.0
PLACES = 8
TRIPS = 10
ARROWS = 9
#: Los sitios entre los que se buscan viajes.
STOPS = 60
#: Lo que está así de cerca de una bandera es la base.
BASE_METERS = 100.0
LABEL_METERS = 150.0
#: Las horas de cada imagen al reproducir el día.
FRAME_HOURS = 2

Grid = Counter[int]
#: Una hora de una capa: de quién es cada trozo, cuántas celdas tiene, las de todos seguidas y cuánto hay en cada una.
Cells = tuple[array, array, array, array]
#: De las capas que son listas, una hora son sus filas, con el jugador delante. Un jugador 0 es alguien que ya no consta.
Reader = Callable[[str, Iterable[int]], Iterator[Any]]


@dataclass(frozen=True, slots=True)
class Ask:
    """Lo que se pide. `start` y `end`: horas del día en `zone`; de 22 a 4 pasa por medianoche."""

    view: str
    days: int
    zone: dt.tzinfo
    start: int = 0
    end: int = 24
    bases: bool = False
    compare: bool = False

    def hours(self, now: float, back: int = 0) -> list[int]:
        """Las horas pedidas del periodo que acaba ahora o, con `back`, del que acabó tantos periodos antes."""
        last = int(now // HOUR) - 24 * self.days * back
        return [hour for hour in range(last - 24 * self.days + 1, last + 1) if self.wants(self.clock(hour))]

    def clock(self, hour: int) -> int:
        return dt.datetime.fromtimestamp(hour * HOUR, self.zone).hour

    def wants(self, clock: int) -> bool:
        return self.start <= clock < self.end if self.start < self.end else clock >= self.start or clock < self.end

    def day(self) -> list[Ask]:
        """El día entero para reproducirlo: una imagen por hora del reloj, de dos horas cada una."""
        return [replace(self, start=start, end=(start + FRAME_HOURS) % 24 or 24, compare=False) for start in range(24)]


@dataclass(frozen=True, slots=True)
class Flag:
    x: float
    z: float
    id: str
    name: str


class Picture:
    """Una vista de un mapa. `read(capa, horas)` da lo contado de cada hora, y nada de las que no tienen."""

    def __init__(self, ask: Ask, read: Reader, now: float, world_size: float, flags: list[Flag]) -> None:
        self.ask, self.read, self.now, self.flags = ask, read, now, flags
        self.side = CELL
        self.cols = math.ceil(world_size / CELL)
        self.world_size = world_size
        self.wanted = ask.hours(now)
        #: Lo que vale un 1 de la rejilla: segundos en las de tiempo.
        self.unit = TICK if ask.view in ("zones", "spawns") else 1

    # -- las celdas --------------------------------------------------------------

    def count(self, layer: str, hours: Iterable[int], *, once: bool = False) -> Grid:
        """Cuánto suma cada celda. `once`: uno por jugador y hora, haya lo que haya."""
        total: Grid = Counter()
        for _ids, _sizes, cells, amounts in self.read(layer, hours):
            if once:
                total.update(cells)
            else:
                for cell, n in zip(cells, amounts, strict=True):
                    total[cell] += n
        return total

    def disc(self, x: float, z: float, radius: float = SPOT_METERS) -> frozenset[int]:
        """Las celdas con el centro a menos de `radius`."""
        reach = math.ceil(radius / CELL)
        col, row = int(x // CELL), int(z // CELL)
        return frozenset(
            r * STRIDE + c
            for r in range(max(0, row - reach), min(self.cols, row + reach + 1))
            for c in range(max(0, col - reach), min(self.cols, col + reach + 1))
            if math.hypot((c + 0.5) * CELL - x, (r + 0.5) * CELL - z) < radius
        )

    @cached_property
    def based(self) -> frozenset[int]:
        """Las celdas de las bases: donde vive la gente no es una zona a la que se va."""
        return frozenset().union(*(self.disc(flag.x, flag.z, BASE_METERS) for flag in self.flags))

    def without_bases(self, grid: Grid) -> Grid:
        if not self.ask.bases:
            for cell in self.based & grid.keys():
                del grid[cell]
        return grid

    def soft(self, grid: Grid) -> list[list[float]]:
        """La rejilla suavizada, que es como se ve: los sitios de la lista son las manchas del mapa."""
        rows = [[0.0] * self.cols for _ in range(self.cols)]
        for cell, n in grid.items():
            row, col = divmod(cell, STRIDE)
            if row < self.cols and col < self.cols:
                rows[row][col] = n
        for _ in range(4):
            rows = _slide(rows)
        return rows

    def peaks(
        self, rows: list[list[float]], count: int, floor: float = 0.0, taken: Iterable[tuple[float, float]] = ()
    ) -> list[tuple[float, float]]:
        """El centro de las manchas más vivas, separadas entre sí y de los sitios ya cogidos."""
        heap = [(-n, r, c) for r, row in enumerate(rows) for c, n in enumerate(row) if n > 0]
        heapify(heap)
        least = heap[0][0] * floor if heap else 0.0
        out: list[tuple[float, float]] = []
        while heap and len(out) < count and heap[0][0] <= least:
            _n, r, c = heappop(heap)
            x, z = (c + 0.5) * CELL, (r + 0.5) * CELL
            if all(math.hypot(x - a, z - b) >= APART_METERS for a, b in (*taken, *out)):
                out.append((x, z))
        return out

    def base_at(self, x: float, z: float) -> dict[str, str] | None:
        near = min(self.flags, key=lambda flag: math.hypot(flag.x - x, flag.z - z), default=None)
        if near is None or math.hypot(near.x - x, near.z - z) > LABEL_METERS:
            return None
        return {"id": near.id, "name": near.name}

    def near(self, spots: list[tuple[float, float]], layer: str, hours: list[int]) -> tuple[list[set[int]], list[int], list[int]]:
        """De cada sitio: qué gente distinta, cuántas veces fue alguien (una por jugador y hora) y cuánto suman."""
        discs = [self.disc(x, z) - (frozenset() if self.ask.bases else self.based) for x, z in spots]
        people: list[set[int]] = [set() for _ in spots]
        visits, amounts = [0] * len(spots), [0] * len(spots)
        for ids, sizes, cells, counts in self.read(layer, hours):
            for who, lo, hi in _chunks(ids, sizes):
                for k, disc in enumerate(discs):
                    if not disc.isdisjoint(cells[lo:hi]):
                        people[k].add(who)
                        visits[k] += 1
                        amounts[k] += sum(counts[i] for i in range(lo, hi) if cells[i] in disc)
        return people, visits, amounts

    def places(self, grid: Grid, layer: str, value: str) -> list[dict[str, Any]]:
        """Los sitios más vivos de la rejilla, por `value`."""
        spots = self.peaks(self.soft(grid), PLACES)
        people, visits, amounts = self.near(spots, layer, self.wanted)
        places = [
            {
                "x": round(x),
                "z": round(z),
                value: amounts[k] * self.unit,
                "visits": visits[k],
                "players": _people(people[k]),
                "base": self.base_at(x, z),
            }
            for k, (x, z) in enumerate(spots)
        ]
        order = "visits" if value == "objects" else value
        return sorted((place for place in places if place["visits"]), key=lambda place: -place[order])

    # -- los sitios donde se para la gente --------------------------------------------

    def stops(self, ends: Grid) -> dict[int, tuple[int, int]]:
        """Junta en sitios las celdas sueltas: a cuál va cada una. Las que no están cerca de ninguno no salen."""
        spots = self.peaks(self.soft(ends), STOPS, floor=0.01)
        held: defaultdict[int, list[int]] = defaultdict(list)
        for cell in ends:
            k = min(range(len(spots)), key=lambda k: math.dist(_middle(cell), spots[k]), default=None)
            if k is not None and math.dist(_middle(cell), spots[k]) <= SPOT_METERS:
                held[k].append(cell)
        out: dict[int, tuple[int, int]] = {}
        for own in held.values():
            total = sum(ends[cell] for cell in own)
            x, z = (round(sum(_middle(cell)[axis] * ends[cell] for cell in own) / total) for axis in (0, 1))
            out.update(dict.fromkeys(own, (x, z)))
        return out

    def links(self, pairs: list[tuple[int, int, int, int]], count: int, *, apart: bool = False) -> dict[str, Any]:
        """Los pares de sitios más repetidos. `pairs`: (jugador, celda de salida, de llegada, segundos).

        `apart`: los sitios de los que se sale y a los que se llega no se mezclan.
        """
        starts, goals = Counter(a for _who, a, _b, _s in pairs), Counter(b for _who, _a, b, _s in pairs)
        begin = self.stops(starts if apart else starts + goals)
        finish = self.stops(goals) if apart else begin
        found: defaultdict[tuple[tuple[int, int], tuple[int, int]], list[tuple[int, int]]] = defaultdict(list)
        for who, start, goal, seconds in pairs:
            a, b = begin.get(start), finish.get(goal)
            if a and b and math.dist(a, b) >= SPOT_METERS:
                found[a, b].append((who, seconds))
        top = sorted(found.items(), key=lambda item: (-len(item[1]), item[0]))[:count]
        spots: dict[tuple[int, int], int] = {}
        links = []
        for (a, b), trips in top:
            links.append(
                {
                    "a": spots.setdefault(a, len(spots) + 1),
                    "b": spots.setdefault(b, len(spots) + 1),
                    "times": len(trips),
                    "players": _people({who for who, _s in trips}),
                    "seconds": round(sum(s for _who, s in trips) / len(trips)),
                    "meters": round(math.dist(a, b)),
                }
            )
        return {"links": links, "stops": [{"n": n, "x": x, "z": z, "base": self.base_at(x, z)} for (x, z), n in spots.items()]}

    # -- cada vista ----------------------------------------------------------------

    def grid(self, hours: list[int]) -> Grid:
        view = self.ask.view
        if view == "paths":
            return self.count("path", hours)
        if view == "loot":
            return self.without_bases(self.count("loot", hours, once=True))
        if view == "fights":  # De un solo tiro no queda línea de golpe, solo la muerte.
            return self.count("hits", hours) + self.dead(self.kills(hours))
        return self.without_bases(self.count("time" if view == "zones" else "young", hours))

    def tell(self) -> dict[str, Any]:
        view, ask = self.ask.view, self.ask
        grid = self.grid(self.wanted)
        size = FINE if view == "paths" else CELL
        doc: dict[str, Any] = {"grid": self.encoded(grid, size), "before": None}
        if view == "paths":
            trips = [(who, cell_of(x0, z0), cell_of(x1, z1), b - a) for who, a, b, x0, z0, x1, z1 in self.items("trips")]
            return {**doc, "trips": len(trips), **self.links(trips, TRIPS)}
        if ask.compare:
            before = self.grid(ask.hours(self.now, back=1))
            doc["before"], doc["changes"] = self.encoded(before, size), self.changes(grid, before)
        if view == "loot":
            return {**doc, "places": self.places(grid, "loot", "objects")}
        if view == "fights":
            return {**doc, **self.fights(grid)}
        if view == "spawns":
            births = list(self.items("births"))
            arrows = [(who, cell_of(x0, z0), cell_of(x1, z1), seconds) for who, _t, x0, z0, x1, z1, seconds, _died in births]
            return {
                **doc,
                "places": self.places(grid, "young", "seconds"),
                "births": len(births),
                "died": sum(birth[-1] for birth in births),
                **self.links(arrows, ARROWS, apart=True),
            }
        return {**doc, "places": self.places(grid, "time", "seconds")}

    def items(self, layer: str, hours: list[int] | None = None) -> Iterator[list[Any]]:
        for rows in self.read(layer, self.wanted if hours is None else hours):
            yield from rows

    def kills(self, hours: list[int] | None = None) -> list[list[Any]]:
        """Las muertes a manos de otro jugador."""
        return [row for row in self.items("deaths", hours) if row[6]]

    @staticmethod
    def dead(kills: list[list[Any]]) -> Grid:
        return Counter(cell_of(x, z) for _who, _t, x, z, *_ in kills)

    def fights(self, grid: Grid) -> dict[str, Any]:
        """Los sitios con más muertes y, si no llenan la lista, los que tienen más golpes."""
        kills = self.kills()
        dead, played = self.dead(kills), self.count("time", self.wanted)
        spots = self.peaks(self.soft(dead), PLACES)
        spots += self.peaks(self.soft(grid), PLACES - len(spots), taken=tuple(spots))
        places = []
        for x, z in spots:
            disc = self.disc(x, z)
            fallen = sum(dead[cell] for cell in disc)
            places.append(
                {
                    "x": round(x),
                    "z": round(z),
                    "kills": fallen,
                    "hits": sum(grid[cell] for cell in disc) - fallen,
                    "players": _people({row[0] for row in kills if cell_of(row[2], row[3]) in disc}),
                    "seconds": TICK * sum(played[cell] for cell in disc),
                    "base": self.base_at(x, z),
                }
            )
        return {
            "places": sorted(places, key=lambda place: (-place["kills"], -place["hits"])),
            "kills": [
                {"t": t, "x": x, "z": z, "from": None if kx is None else [kx, kz], "meters": far}
                for _who, t, x, z, kx, kz, _by, far in kills
            ],
        }

    def changes(self, now: Grid, before: Grid) -> list[dict[str, Any]]:
        """Donde más ha subido o bajado respecto al periodo de antes."""
        moved = Counter({cell: now[cell] - before[cell] for cell in now.keys() | before.keys()})
        rows = [[abs(n) for n in row] for row in self.soft(moved)]
        spots = self.peaks(rows, PLACES, floor=0.04)
        if self.ask.view == "loot":  # Veces, como en la lista: sumar celdas contaría muchas a quien registra un pueblo.
            sums = [self.near(spots, "loot", hours)[1] for hours in (self.wanted, self.ask.hours(self.now, back=1))]
        else:
            discs = [self.disc(x, z) for x, z in spots]
            sums = [[sum(grid[cell] for cell in disc) * self.unit for disc in discs] for grid in (now, before)]
        out = [
            {"x": round(x), "z": round(z), "now": a, "before": b, "base": self.base_at(x, z)}
            for (x, z), a, b in zip(spots, *sums, strict=True)
            if a != b
        ]
        return sorted(out, key=lambda place: -abs(place["now"] - place["before"]))

    # -- los números de siempre ----------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        """Lo que no depende de la vista: cuánta gente, cuántas muertes y por dónde ha pasado alguien."""
        who: set[int] = set()
        walked: set[int] = set()
        samples = 0
        for ids, _sizes, cells, counts in self.read("time", self.wanted):
            who.update(ids)
            walked.update(cells)
            samples += sum(counts)
        fine: set[int] = set()
        for _ids, _sizes, cells, _counts in self.read("path", self.wanted):
            fine.update(cells)
        walked.update({cell // STRIDE // 2 * STRIDE + cell % STRIDE // 2 for cell in fine})
        deaths = list(self.items("deaths"))
        who.update(row[0] for row in deaths)
        far = [row[7] for row in deaths if row[6] and row[7] is not None]
        return {
            "players": _people(who),
            "seconds": samples * TICK,
            "deaths": len(deaths),
            "killed": sum(bool(row[6]) for row in deaths),
            "meters": round(median(far)) if far else None,
            "walked": self.runs(walked),
        }

    # -- cómo viaja --------------------------------------------------------------------

    def _index(self, cells: Iterable[int], cols: int) -> list[tuple[int, int]]:
        """(número de celda contando por filas desde el suroeste, celda), en orden y sin las que se salen del mapa."""
        return sorted((cell // STRIDE * cols + cell % STRIDE, cell) for cell in cells if cell // STRIDE < cols and cell % STRIDE < cols)

    def encoded(self, grid: Grid, size: float) -> dict[str, Any]:
        """`cells` alterna cuántas celdas vacías se saltan y cuánto vale la siguiente."""
        cols = math.ceil(self.world_size / size)
        out: list[int] = []
        at = 0
        for index, cell in self._index(grid, cols):
            out += (index - at, grid[cell])
            at = index + 1
        return {"size": round(size), "cols": cols, "unit": self.unit, "cells": out}

    def runs(self, cells: set[int]) -> dict[str, Any]:
        """`cells` alterna cuántas celdas se saltan y cuántas seguidas están."""
        out: list[int] = []
        at = 0
        for index, _cell in self._index(cells, self.cols):
            if out and index == at:
                out[-1] += 1
            else:
                out += (index - at, 1)
            at = index + 1
        return {"size": round(CELL), "cols": self.cols, "cells": out}


def _chunks(ids: array, sizes: array) -> Iterator[tuple[int, int, int]]:
    """(jugador, desde, hasta) de cada trozo de una hora."""
    at = 0
    for who, size in zip(ids, sizes, strict=True):
        yield who, at, at + size
        at += size


def _people(who: set[int]) -> int | None:
    """Cuántos son o, si de alguno ya no consta quién es, nada."""
    return None if 0 in who else len(who)


def _middle(cell: int) -> tuple[float, float]:
    return (cell % STRIDE + 0.5) * CELL, (cell // STRIDE + 0.5) * CELL


def _slide(rows: list[list[float]]) -> list[list[float]]:
    """Suma cada celda con las dos de cada lado a lo largo de su fila, y traspone: dos pasadas suman un cuadrado."""
    out = []
    for row in rows:
        if any(row):
            total = [0.0, 0.0, 0.0, *accumulate(row)]
            row = list(map(sub, [*total[5:], total[-1], total[-1]], total))
        out.append(row)
    return [list(column) for column in zip(*out, strict=True)]
