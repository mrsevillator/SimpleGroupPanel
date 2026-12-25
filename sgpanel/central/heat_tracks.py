"""Lo que un jugador deja en el mapa de calor, hora a hora, con las mismas reglas que su historia (`player_route`).

Puro: listas y números, sin base de datos ni aplicación. Las reglas, una a una, en `tests/test_heat_tracks.py`.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Any

from .player_route import Death, Event, Route, Run, on_map, pair_deaths, split_sessions

HOUR = 3600
#: Lado de una celda, en metros: la de casi todo y la de los caminos.
CELL = 64.0
FINE = 32.0
#: Una celda es un solo número, `fila * STRIDE + columna`. Con la de los caminos da para un mapa de 131 km.
STRIDE = 4096
#: El tiempo jugado se guarda en muestras de 30 segundos, que es cada cuánto llega una posición en vivo.
TICK = 30
#: El registro lista a los jugadores cada 5 minutos: con ese hueco, se le supone andando de una posición a la otra.
GAP_SECONDS = 330.0
#: Si reaparece así de cerca, estuvo por allí todo el rato, salvo que sea tanto que lo normal es que se hubiera ido sin que conste.
NEAR_METERS = 150.0
NEAR_SECONDS = 3600.0
#: Con un hueco largo y lejos, de cada posición solo se sabe que estuvo un rato cerca.
EDGE_SECONDS = 150.0
#: «Al aparecer» son los primeros minutos de un personaje.
YOUNG_SECONDS = 1800.0
#: Para los viajes, está parado en un sitio si pasa estos 3 minutos del reloj sin salir de 200 m a la redonda: quien registra un
#: pueblo no se queda quieto, pero tampoco se va. Un viaje va de uno a otro que esté a 600 m o más, y no dura más de 2 horas.
HALT = 6
HALT_METERS = 200.0
TRIP_METERS = 600.0
TRIP_SECONDS = 7200.0


def cell_of(x: float, z: float, size: float = CELL) -> int:
    return int(z // size) * STRIDE + int(x // size)


@dataclass(slots=True)
class Mark:
    """Lo de un jugador en una hora. Por celda: muestras de tiempo, si pasó (un 1, pase lo que pase), objetos y golpes."""

    time: Counter[int] = field(default_factory=Counter)
    young: Counter[int] = field(default_factory=Counter)
    path: dict[int, int] = field(default_factory=dict)
    loot: Counter[int] = field(default_factory=Counter)
    hits: Counter[int] = field(default_factory=Counter)
    #: (sale, llega, x, z, x, z)
    trips: list[tuple[int, ...]] = field(default_factory=list)
    #: (hora, x, z donde aparece, x, z donde acaba sus primeros minutos, cuántos segundos se le siguió, si murió)
    births: list[tuple[int, ...]] = field(default_factory=list)
    #: (hora, x, z, x, z de quien le mató, si fue otro jugador, a cuántos metros). Lo que no consta es None.
    deaths: list[tuple[int | None, ...]] = field(default_factory=list)


class Track:
    """Un jugador en un tramo de horas. `rows`: (hora, fila, evento) de lo que hizo. `live`: (hora, x, z) en vivo.

    Un evento lleva `kind`, `category`, `text`, `pos` y, si le pegó o le mató otro jugador, `attack` con su `pos` y su
    `distance`. Las filas empiezan bastante antes del tramo: lo que pasa en una hora depende de lo de antes.
    """

    def __init__(self, rows: list[tuple[float, int, Event]], live: list[tuple[float, float, float]], world_size: float, now: float) -> None:
        for _t, _row, event in rows:
            event["role"] = "self"
            for spot in (event, event.get("attack")):
                if spot and not on_map(spot["pos"], world_size):
                    spot["pos"] = None
        self.own = [event for _t, _row, event in rows]
        self.deaths = pair_deaths(self.own)
        self.now = now
        last = max([now, *(t for t, _row, _event in rows), *(t for t, _x, _z in live)])  # `Route` no admite nada posterior a su `now`.
        self.route = Route(
            rows,
            live,
            others=[],
            deaths=self.deaths,
            presence=split_sessions(self.own, [], [t for t, _x, _z in live], kills=[], deaths=[], still_in=False, now=last),
            flags=[],
            steam64="",
            world_size=world_size,
            now=last,
        )

    def marks(self, first: int, last: int) -> dict[int, Mark]:
        """Lo que dejó en cada hora, de `first` a `last` sin incluirla. Las horas en las que no hizo nada no salen."""
        marks: defaultdict[int, Mark] = defaultdict(Mark)
        since, until = first * HOUR, last * HOUR
        ticks, cells = self._where(since - TRIP_SECONDS - HALT * TICK, until)
        self._time(marks, ticks, cells, since)
        self._trips(marks, ticks, cells, since)
        self._paths(marks, since, until)
        for event in self.own:
            if event["pos"] and since <= event["t"] < until:
                mark = marks[int(event["t"] // HOUR)]
                if event["kind"] == "pickup":
                    mark.loot[cell_of(*event["pos"])] += 1
                elif event.get("attack") and event["category"] == "hit":
                    mark.hits[cell_of(*event["pos"])] += 1
        for death in self.deaths:
            if since <= death.first < until and (spot := death.place["pos"]):
                marks[int(death.first // HOUR)].deaths.append((round(death.first), *_metres(spot), *_killer(death, spot)))
        self._births(marks, since, until)
        return dict(marks)

    # -- el tiempo ---------------------------------------------------------------

    def _where(self, since: float, until: float) -> tuple[list[int], list[int]]:
        """Las muestras de ese tramo y en qué celda estaba en cada una. Donde no consta ni se puede suponer, no hay muestra."""
        r = self.route
        ticks: list[int] = []
        cells: list[int] = []

        def fill(a: float, b: float, where: Callable[[int], int] | int) -> None:
            span = range(math.ceil(max(a, since) / TICK), math.ceil(min(b, until) / TICK))
            ticks.extend(span)
            cells.extend([where] * len(span) if isinstance(where, int) else map(where, span))

        lives = [run.start for run in r.runs]

        def life(i: int) -> Run:
            return r.runs[bisect_right(lives, r.t[i]) - 1]

        def linger(i: int, limit: float) -> None:
            """Tras una huella sin otra a la que ir: un rato ahí, mientras siga vivo. Lo de después puede no estar entre lo leído."""
            run = life(i)
            fill(r.t[i], min(r.t[i] + EDGE_SECONDS, limit, run.end if run.death else math.inf), cell_of(r.x[i], r.z[i]))

        for row, after in zip_longest(r.presence, r.presence[1:]):
            if row["end"] < since or row["start"] >= until:
                continue
            lo, hi = bisect_left(r.t, row["start"]), bisect_right(r.t, row["end"])
            if lo == hi:
                continue
            fill(max(row["start"], life(lo).start, r.t[lo] - EDGE_SECONDS), r.t[lo], cell_of(r.x[lo], r.z[lo]))
            for i in range(max(lo + 1, bisect_left(r.t, since)), min(hi, bisect_left(r.t, until) + 1)):
                a, b, here, there = r.t[i - 1], r.t[i], cell_of(r.x[i - 1], r.z[i - 1]), cell_of(r.x[i], r.z[i])
                if b - a > (GAP_SECONDS if r.cut[i] or r.leg[i] > NEAR_METERS else NEAR_SECONDS):
                    linger(i - 1, b)
                    if not r.cut[i]:
                        fill(b - EDGE_SECONDS, b, there)
                elif r.cut[i]:
                    continue
                elif here == there:
                    fill(a, b, here)
                else:
                    fill(a, b, self._walk(i))
            linger(hi - 1, row["end"] if row["end_known"] else after["start"] if after else self.now)
        return ticks, cells

    def _time(self, marks: defaultdict[int, Mark], ticks: list[int], cells: list[int], since: float) -> None:
        """Lo jugado en cada celda y, aparte, en los primeros minutos de cada personaje."""
        start = bisect_left(ticks, since / TICK)
        ticks, cells = ticks[start:], cells[start:]
        for hour, lo, hi in _groups(ticks, HOUR // TICK):
            marks[hour].time.update(cells[lo:hi])
        for run, end, _limit in self._young():
            a, b = bisect_left(ticks, run.start / TICK), bisect_left(ticks, end / TICK)
            for hour, lo, hi in _groups(ticks[a:b], HOUR // TICK):
                marks[hour].young.update(cells[a + lo : a + hi])

    def _walk(self, i: int) -> Callable[[int], int]:
        """La celda de cada muestra yendo en línea recta de la posición anterior a la `i`."""
        r = self.route
        t, x, z = r.t[i - 1], r.x[i - 1], r.z[i - 1]
        dt = r.t[i] - t
        dx, dz = (r.x[i] - x) / dt, (r.z[i] - z) / dt
        return lambda tick: cell_of(x + dx * (tick * TICK - t), z + dz * (tick * TICK - t))

    def _young(self) -> Iterator[tuple[Run, float, float]]:
        """Quien aparece, hasta cuándo son sus primeros minutos y cuándo empieza el siguiente.

        Si no consta que muriera, acaba donde empieza el siguiente. Su última huella no sirve: que hubo otro puede saberse días después.
        """
        for run, after in zip_longest(self.route.runs, self.route.runs[1:]):
            limit = after.start if after else math.inf
            if run.born:
                yield run, min(run.start + YOUNG_SECONDS, run.end if run.death else limit), limit

    # -- los viajes --------------------------------------------------------------

    def _trips(self, marks: defaultdict[int, Mark], ticks: list[int], cells: list[int], since: float) -> None:
        """De un sitio donde está un rato a otro. Son minutos fijos del reloj para que salga lo mismo empiece donde empiece el tramo."""
        r = self.route
        # Al otro lado de una muerte, de un salto o de un rato fuera, ya no es el mismo viaje.
        breaks = sorted({t for t, cut in zip(r.t, r.cut, strict=True) if cut} | {chapter.since for chapter in r.chapters})
        left: tuple[int, float, float, int] | None = None  # Cuándo, dónde y tras cuántos cortes.
        for window, lo, hi in _groups(ticks, HALT):
            if hi - lo < HALT - 1:
                continue
            spots = [((cell % STRIDE + 0.5) * CELL, (cell // STRIDE + 0.5) * CELL) for cell in cells[lo:hi]]
            x, z = (sum(axis) / len(spots) for axis in zip(*spots, strict=True))
            if any(math.hypot(a - x, b - z) > HALT_METERS for a, b in spots):
                continue
            t = window * HALT * TICK
            if (
                left
                and t >= since
                and t - left[0] <= TRIP_SECONDS
                and math.hypot(x - left[1], z - left[2]) >= TRIP_METERS
                and left[3] == bisect_right(breaks, t + HALT * TICK)
            ):
                marks[t // HOUR].trips.append((left[0] + HALT * TICK, t, *_metres(left[1:3]), *_metres((x, z))))
            left = (t, x, z, bisect_right(breaks, ticks[lo] * TICK))

    # -- los caminos -------------------------------------------------------------

    def _paths(self, marks: defaultdict[int, Mark], since: float, until: float) -> None:
        """Las celdas por las que pasó andando. Las vueltas que da donde se para no son camino, y lo que se supone tampoco."""
        r = self.route
        stays = iter([stay for chapter in r.chapters for stay in chapter.stays])
        stay = next(stays, None)
        for i in range(max(1, bisect_left(r.t, since)), bisect_left(r.t, until)):
            while stay and stay.until < r.t[i]:
                stay = next(stays, None)
            if r.cut[i] or r.guess[i] or not r.leg[i] or (stay and stay.since <= r.t[i - 1]):
                continue
            path = marks[int(r.t[i] // HOUR)].path
            x, z = r.x[i - 1], r.z[i - 1]
            steps = math.ceil(r.leg[i] / (FINE / 2))
            dx, dz = (r.x[i] - x) / steps, (r.z[i] - z) / steps
            path.update(dict.fromkeys((cell_of(x + dx * k, z + dz * k, FINE) for k in range(steps + 1)), 1))

    def _births(self, marks: defaultdict[int, Mark], since: float, until: float) -> None:
        """Dónde aparece y adónde llega. Se apunta al acabar sus primeros minutos, que es cuando se sabe."""
        r = self.route
        for run, end, limit in self._young():
            died = run.death is not None and end == run.end
            lo, hi = bisect_left(r.t, run.start), min(bisect_right(r.t, end), bisect_left(r.t, limit))
            if since <= end < until and hi - lo > 1:
                a, b = (r.x[lo], r.z[lo]), (r.x[hi - 1], r.z[hi - 1])
                birth = (round(run.start), *_metres(a), *_metres(b), round(r.t[hi - 1] - run.start), int(died))
                marks[int(end // HOUR)].births.append(birth)


def _metres(spot: Any) -> tuple[int, int]:
    return round(spot[0]), round(spot[1])


def _killer(death: Death, spot: Any) -> tuple[int | None, int | None, int, int | None]:
    attack = death.cause.get("attack")
    if not attack:
        return None, None, 0, None
    where = attack["pos"]
    far = attack["distance"] if attack["distance"] is not None else math.dist(where, spot) if where else None
    return (*(_metres(where) if where else (None, None)), 1, None if far is None else round(far))


def _groups(ticks: list[int], size: int) -> list[tuple[int, int, int]]:
    """(número de grupo, desde, hasta) de unas muestras en orden, de `size` en `size` por el reloj."""
    out = []
    lo = 0
    while lo < len(ticks):
        group = ticks[lo] // size
        hi = bisect_left(ticks, (group + 1) * size, lo)
        out.append((group, lo, hi))
        lo = hi
    return out
