"""La ruta de un jugador contada en orden: sitios, caminos y ratos fuera, y sus runs y sus días.

Puro: listas y números, sin base de datos ni aplicación. `Route` se monta una vez con todo lo guardado y cada ventana
(un día, una run, lo que se pida) solo lo recorta. Las reglas, una a una, en `tests/test_player_route.py`.
"""

from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from operator import itemgetter
from typing import Any
from zoneinfo import ZoneInfo

Event = dict[str, Any]
#: Hora y número de fila: dos líneas de la misma hora van en el orden en que se escribieron.
Key = tuple[float, int]

#: Un mismo sitio: para una estancia, para dos bajas seguidas y para el número del mapa.
SPOT_METERS = 75.0
STAY_SECONDS = 180.0
#: Dos estancias en el mismo sitio con menos que esto en medio, y sin alejarse más que esto, son una.
STAY_GAP = 120.0
STRAY_METERS = 150.0
#: Desde cuánto se cuenta una estancia como parada: lo menos con lo que quedan `MAX_STOPS`.
STOP_SECONDS = (180, 300, 600, 900, 1800, 3600, 7200)
MAX_STOPS = 24
#: Quien da posiciones en vivo y deja de darlas tanto rato es que se fue sin que conste.
HOLE_SECONDS = 15.0 * 60.0
#: Una línea suya justo antes de entrar o justo después de salir es de ese mismo rato.
TRACE_MARGIN = 60.0
#: Un reinicio del servidor echa a todos: volver antes de esto no es haberse ido.
CHAPTER_GAP = 900.0
#: «is connecting» llega antes de entrar y alguna línea de objeto, después de salir.
DOOR_BEFORE = 180.0
DOOR_AFTER = 60.0
DOORS = ("connected", "connecting")
#: Lo más que pasa desde que empieza a entrar hasta la línea de su personaje nuevo.
BIRTH_SECONDS = 180.0
DEATH_PAIR_SECONDS = 10.0
#: Sin la línea del personaje nuevo, lo que hace tan pronto o tan cerca del cuerpo aún puede ser del muerto.
CORPSE_SECONDS = 10.0
CORPSE_METERS = 100.0
#: Los puntos en vivo llegan tarde: cerca de una línea del registro, manda la línea.
LIVE_LAG = 15.0
#: Sin datos durante más tiempo y más lejos que esto, el camino se supone.
GUESS_SECONDS = 120.0
GUESS_METERS = 100.0
#: Al volver a entrar más lejos que esto, o más deprisa de lo que corre nada, no ha ido andando.
RETURN_METERS = 150.0
TOP_SPEED = 100.0
SPEED_SLACK = 10.0
BASE_METERS = 100.0
TRACK_METERS = 5.0
TRACK_SECONDS = 300.0
TRACK_REST = 30.0
TRACK_POINTS = 4000
#: Lo que separa un paso del siguiente.
TICK = 0.001


@dataclass(slots=True)
class Death:
    """Una muerte y las líneas que la cuentan: la que dice la causa y `died`."""

    lines: list[Event]

    @property
    def first(self) -> float:
        return self.lines[0]["t"]

    @property
    def last(self) -> float:
        return self.lines[-1]["t"]

    @property
    def cause(self) -> Event:
        return next((line for line in self.lines if line["kind"] != "died"), self.lines[0])

    @property
    def place(self) -> Event:
        """La línea que dice dónde fue o, si ninguna lo dice, la última."""
        return next((line for line in (self.cause, *self.lines) if line["pos"]), self.lines[-1])


@dataclass(slots=True)
class Run:
    first: Key
    born: bool
    #: La muerte o, si no consta, su última huella. Sin nada, sigue.
    end: float | None = None
    death: Death | None = None

    @property
    def start(self) -> float:
        return self.first[0]


@dataclass(slots=True)
class Chapter:
    """Un rato seguido dentro del servidor y dentro de una run."""

    run: Run
    since: float
    until: float
    open: bool
    presence: list[dict[str, Any]]
    stays: list[Stay] = field(default_factory=list)


@dataclass(slots=True)
class Stay:
    since: float
    until: float
    x: float
    z: float
    points: int


@dataclass(slots=True)
class Site:
    since: float
    until: float
    spot: tuple[float, float] | None = None
    stop: bool = False
    kill: bool = False
    death: bool = False


@dataclass(slots=True)
class Part:
    """Lo que cae de un capítulo en la ventana. `moves[i]` va de `sites[i]` a `sites[i + 1]`."""

    chapter: Chapter
    since: float
    until: float
    stays: list[Stay]
    #: Cuándo dice el registro que entró, que nació y que salió, si lo dice.
    entered: float | None = None
    born: float | None = None
    left: float | None = None
    sites: list[Site] = field(default_factory=list)
    moves: list[dict[str, Any] | None] = field(default_factory=list)


def on_map(pos: Any, world_size: float) -> bool:
    """El juego escribe (0, 0) o el mínimo de un float cuando no sabe dónde está."""
    return bool(pos) and any(pos) and all(math.isfinite(v) and 0.0 <= v <= world_size for v in pos)


def is_listed(event: Event) -> bool:
    """Línea de la lista de jugadores que el registro vuelca cada 5 minutos: solo dice dónde está."""
    return event["kind"] == "other" and event["text"] == "sin texto"


def zone_of(name: str | None) -> tuple[str, dt.tzinfo]:
    try:
        return (name, ZoneInfo(name)) if name else ("UTC", dt.UTC)
    except Exception:  # noqa: BLE001 - lo escribe el navegador: una zona rara no es un error
        return "UTC", dt.UTC


def pair_deaths(own: list[Event]) -> list[Death]:
    """Junta la línea que dice la causa con su `died`, que llegan en cualquier orden."""
    deaths: list[Death] = []
    alone: list[Death] = []  # Las que aún pueden tener otra línea.
    lines = [event for event in own if event["category"] == "death" or event["kind"] == "spawn"]
    for line in sorted(lines, key=itemgetter("t")):
        if line["kind"] == "spawn":
            alone = []  # Lo que muera desde aquí es otro personaje.
            continue
        alone = [death for death in alone if line["t"] - death.last <= DEATH_PAIR_SECONDS]
        died = line["kind"] == "died"
        pair = next((death for death in reversed(alone) if (death.lines[0]["kind"] == "died") is not died), None)
        if pair:
            pair.lines.append(line)
            alone = [death for death in alone if death is not pair]
        else:
            deaths.append(death := Death([line]))
            alone.append(death)
    return deaths


def split_sessions(
    own: list[Event],
    others: list[Event],
    points: list[float],
    *,
    kills: list[float],
    deaths: list[float],
    still_in: bool,
    now: float,
) -> list[dict[str, Any]]:
    """Los ratos conectado, el más nuevo primero. Se cortan en sus líneas de entrar y salir y en los huecos largos.

    `own`: sus eventos. `others`: lo demás que prueba que estaba (sus bajas, sus grupos). `points`: horas de sus
    posiciones en vivo, en orden. `still_in`: sigue conectado, así que el último rato no ha acabado.
    """
    doors = {"connected": 0, "disconnected": 2}
    traces = [(float(event["t"]), doors.get(event["kind"], 1)) for event in own if event["kind"] != "connecting"]
    traces += [(float(event["t"]), 1) for event in others if event["kind"] != "connecting"]
    traces += [(t, 1) for t in points]
    traces.sort()

    def had_recent_point(last: float) -> bool:
        return bisect_right(points, last) > bisect_left(points, last - HOLE_SECONDS)

    sessions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    last_seen = last_closed = -math.inf

    def close(end: float, known: bool) -> None:
        nonlocal current, last_closed
        assert current is not None
        current["end"], current["end_known"] = end, known
        sessions.append(current)
        last_closed, current = end, None

    for t, what in traces:
        if what == 0:
            if current is not None and not current["start_known"] and 0 <= t - current["start"] <= TRACE_MARGIN:
                current["start"], current["start_known"] = t, True
                last_seen = max(last_seen, t)
                continue
            if current is not None:
                close(last_seen, False)
            current = {"start": t, "end": None, "start_known": True, "end_known": False}
            last_seen = t
        elif what == 2:
            if current is None:
                current = {"start": t, "end": None, "start_known": False, "end_known": True}
            close(t, True)
        else:
            if current is not None and t - last_seen > HOLE_SECONDS and had_recent_point(last_seen):
                close(last_seen, False)
            if current is not None:
                last_seen = max(last_seen, t)
            elif t - last_closed > TRACE_MARGIN:
                current = {"start": t, "end": None, "start_known": False, "end_known": False}
                last_seen = t
    if current is not None:
        if not still_in:
            current["end"] = last_seen
        sessions.append(current)

    kills, deaths = sorted(kills), sorted(float(t) for t in deaths)
    for session in sessions:
        lo, hi = session["start"], now if session["end"] is None else session["end"]
        session["kills"] = bisect_right(kills, hi) - bisect_left(kills, lo)
        session["deaths"] = bisect_right(deaths, hi) - bisect_left(deaths, lo)
    return sessions[::-1]


class Route:
    """`lines`: (hora, fila, evento) de lo que hizo y de sus bajas. `live`: (hora, x, z). `others`: lo que solo se cuenta.

    `flags`: (posición, grupo). `now` no puede ser anterior a nada de lo que se le da.
    """

    def __init__(
        self,
        lines: list[tuple[float, int, Event]],
        live: list[tuple[float, float, float]],
        *,
        others: list[Event],
        deaths: list[Death],
        presence: list[dict[str, Any]],
        flags: list[tuple[list[float], dict[str, Any]]],
        steam64: str,
        world_size: float,
        now: float,
    ) -> None:
        self.now = now
        self.steam64 = steam64
        self.flags = flags
        trail = [
            (t, row, "kill" if event["role"] == "killer" else "seen" if is_listed(event) else "own", event)
            for t, row, event in lines
        ]
        logged = sorted(t for t, _row, _what, event in trail if event["pos"])
        for t, x, z in live:
            late = bisect_left(logged, t - LIVE_LAG)
            if on_map((x, z), world_size) and not (late < len(logged) and logged[late] <= t + LIVE_LAG):
                trail.append((t, -1, "seen", {"kind": "live", "pos": (x, z)}))
        trail.sort(key=itemgetter(0, 1))
        mine = [(t, what, event) for t, _row, what, event in trail if what != "seen"]
        self.kill_at = [t for t, what, _event in mine if what == "kill"]
        self.kill_spot = [event["pos"] for _t, what, event in mine if what == "kill"]
        self.said: dict[str, list[float]] = {}
        for t, what, event in mine:
            if what == "own":
                self.said.setdefault(event["kind"], []).append(t)
        counted = [(t, event["category"]) for t, _what, event in mine] + [(float(e["t"]), e["category"]) for e in others]
        counted.sort(key=itemgetter(0))
        self.event_at = [t for t, _category in counted]
        self.event_category = [category for _t, category in counted]
        self.presence = [{**row, "end": now if row["end"] is None else row["end"], "open": row["end"] is None} for row in presence]
        self.presence.sort(key=itemgetter("start"))
        self.runs = self._find_runs(trail, deaths)
        self._place(trail)
        self.chapters = self._find_chapters([t for t, what, _event in mine if what == "own"])
        for chapter in self.chapters:
            chapter.stays = self._stays(chapter.since, chapter.until)

    # -- lo que se sabe --------------------------------------------------------

    def _find_runs(self, trail: list[tuple[float, int, str, Event]], deaths: list[Death]) -> list[Run]:
        """Separa las vidas recorriendo sus huellas en orden."""
        told = {id(death.lines[0]): death for death in deaths}
        echoes = {id(line) for death in deaths for line in death.lines[1:]}
        runs: list[Run] = []
        here = corpse = None
        for index, (t, row, what, event) in enumerate(trail):
            run = runs[-1] if runs else None
            kind = event["kind"] if what == "own" else what
            death = told.get(id(event))
            spot = event["pos"] or (death.place["pos"] if death else None)
            if run is None:
                runs.append(run := Run((t, row), born=False))
            elif run.death:
                if id(event) in echoes or not self._is_back(run, corpse, t, kind, spot, event):
                    continue
                # Una vida no empieza hasta que la anterior ha acabado de morir, aunque sea a la misma hora.
                runs.append(run := Run((max(t, run.death.last + TICK), row), born=True))
            elif kind == "spawn" and (first := self._birth(trail, index, run)):
                # No consta que muriera (reaparecer estando vivo no lo dice), pero ya es otro personaje. El anterior duró
                # hasta ese momento o, si el nuevo entró por la puerta, hasta la última vez que se le vio.
                left = first < index or trail[first - 1][3]["kind"] == "disconnected"
                run.end = max(trail[first - 1][0] if left else t - TICK, run.start)
                start = max(trail[first][0], round(run.end + TICK, 3))
                runs.append(run := Run((start, trail[first][1]), born=True))
            if kind == "spawn":
                run.born = True
            here = spot or here
            if death:
                run.death, run.end, corpse = death, max(t, run.start), here
        return runs

    @staticmethod
    def _birth(trail: list[tuple[float, int, str, Event]], index: int, run: Run) -> int:
        """Dónde empieza en `trail` el personaje de la línea `spawn` de `index`; 0 si `run` ya es el suyo.

        Se escribe al crearlo: de lo de antes solo puede ser suyo entrar. Lo que esté lejos de donde nace es del anterior.
        """
        born, first = trail[index], index
        for i in range(index - 1, -1, -1):
            t, row, _what, event = trail[i]
            far = event["pos"] and born[3]["pos"] and math.dist(event["pos"], born[3]["pos"]) > CORPSE_METERS
            over = event["kind"] in ("spawn", "disconnected") or event.get("category") == "death"
            if (t, row) >= run.first and (far or over or born[0] - t > BIRTH_SECONDS):
                break
            if (t, row) <= run.first:
                return 0
            if event["kind"] in DOORS:
                first = i
        return first

    @staticmethod
    def _is_back(run: Run, corpse: Any, t: float, kind: str, spot: Any, event: Event) -> bool:
        """¿Esta huella es ya de otro personaje, o aún es del muerto?"""
        if kind == "spawn" or kind in DOORS:
            return True
        if run.end is None or t - run.end <= CORPSE_SECONDS:
            return False
        if kind != "seen" and kind != "disconnected" and event["category"] != "death" or kind == "kill":
            return True
        return bool(spot and corpse) and math.dist(spot, corpse) > CORPSE_METERS

    def _place(self, trail: list[tuple[float, int, str, Event]]) -> None:
        """Las posiciones que valen, y si a cada una llegó andando (`leg`), de un salto (`cut`) o se supone (`guess`)."""
        nexts = [run.start for run in self.runs[1:]] + [math.inf]
        # Desde que se sabe dónde murió hasta la vida siguiente, todo es el cadáver.
        ends = {id(run.death.place): back for run, back in zip(self.runs, nexts, strict=False) if run.death}
        self.t: list[float] = []
        self.x: list[float] = []
        self.z: list[float] = []
        back = -math.inf
        for t, _row, _what, event in trail:
            if t < back:
                continue
            back = ends.get(id(event), back)
            if not event["pos"]:
                continue
            if self.t and self.t[-1] == t:
                self.x[-1], self.z[-1] = event["pos"]
                continue
            self.t.append(t)
            self.x.append(event["pos"][0])
            self.z.append(event["pos"][1])
        births = {bisect_left(self.t, run.start) for run in self.runs}
        # Entre dos ratos conectado no se anda: quien aparece lejos ha vuelto a entrar, aunque su línea llegue después.
        entries: set[int] = set()
        gone = 0
        for row in self.presence:
            entries.update(range(gone, bisect_left(self.t, row["start"]) + 1))
            gone = bisect_right(self.t, row["end"])
        self.leg = [0.0] * len(self.t)
        self.cut = [True] * len(self.t)
        self.guess = [False] * len(self.t)
        for i in range(1, len(self.t)):
            gap, leg = self.t[i] - self.t[i - 1], self._apart(i, i - 1)
            self.leg[i] = leg
            self.cut[i] = i in births or (i in entries and leg > RETURN_METERS) or leg > TOP_SPEED * (gap + SPEED_SLACK)
            self.guess[i] = not self.cut[i] and gap > GUESS_SECONDS and leg > GUESS_METERS

    def _find_chapters(self, own_at: list[float]) -> list[Chapter]:
        spans: list[tuple[float, float, dict[str, Any]]] = []
        for row in self.presence:
            start, end = row["start"], row["end"]
            i, j = bisect_left(own_at, start - DOOR_BEFORE), bisect_right(own_at, end + DOOR_AFTER) - 1
            since = min(start, own_at[i]) if i < len(own_at) else start
            until = max(end, own_at[j]) if j >= 0 else end
            if spans:  # Sin pisar a la vecina.
                before = spans.pop()
                spans.append((before[0], min(before[1], start), before[2]))
                since = max(since, spans[-1][1])
            spans.append((since, until, row))
        chapters: list[Chapter] = []
        for run in self.runs:
            for since, until, row in spans:
                a, b = max(since, run.start), min(until, self.now if run.end is None else run.end)
                if a > b:
                    continue
                still_in = row["open"] and run.end is None
                before = chapters[-1] if chapters else None
                if before and before.run is run and a - before.until <= CHAPTER_GAP:
                    before.until, before.open = b, still_in
                    before.presence.append(row)
                else:
                    chapters.append(Chapter(run, a, b, still_in, [row]))
        return chapters

    # -- contarlo --------------------------------------------------------------

    def _apart(self, i: int, j: int) -> float:
        return math.hypot(self.x[i] - self.x[j], self.z[i] - self.z[j])

    def _range(self, since: float, until: float) -> tuple[int, int]:
        return bisect_left(self.t, since), bisect_right(self.t, until)

    def _stays(self, since: float, until: float) -> list[Stay]:
        """Los ratos sin salir de un sitio en un capítulo entero, que es de cuando entra a cuando se va.

        Hacen falta dos posiciones: no saber dónde está no es que esté parado. La que sí lo es y toca el principio o el
        final del capítulo llega hasta él, porque no consta que se moviera.
        """
        lo, hi = self._range(since, until)
        groups: list[list[Any]] = []  # Primera y última posición, y suma de x y de z.
        for i in range(lo, hi):
            x, z = self.x[i], self.z[i]
            if i > lo and not self.cut[i]:
                group = groups[-1]
                points = i - group[0]
                if math.hypot(x - group[2] / points, z - group[3] / points) <= SPOT_METERS:
                    group[1] = i
                    group[2] += x
                    group[3] += z
                    continue
            groups.append([i, i, x, z])
        stays: list[Stay] = []
        for first, last, x, z in groups:
            if self.t[last] - self.t[first] < STAY_SECONDS:
                continue
            start = since if first == lo else self.t[first]
            end = until if last == hi - 1 else self.t[last]
            stay = Stay(start, end, x / (last - first + 1), z / (last - first + 1), last - first + 1)
            before = stays[-1] if stays else None
            if (
                before
                and start - before.until <= STAY_GAP
                and math.hypot(before.x - stay.x, before.z - stay.z) <= SPOT_METERS
                and all(
                    math.hypot(self.x[i] - before.x, self.z[i] - before.z) <= STRAY_METERS
                    for i in range(bisect_right(self.t, before.until), first)
                )
            ):
                points = before.points + stay.points
                before.x = (before.x * before.points + x) / points
                before.z = (before.z * before.points + z) / points
                before.until, before.points = end, points
            else:
                stays.append(stay)
        return stays

    def _outline(self, since: float, until: float) -> tuple[list[Part], int]:
        """Los capítulos de la ventana, con sus sitios y sus caminos, y desde cuánto se cuenta una parada."""
        parts: list[Part] = []
        for chapter in self.chapters:
            a, b = max(chapter.since, since), min(chapter.until, until)
            if a <= b:
                stays = [
                    replace(stay, since=max(stay.since, a), until=min(stay.until, b))
                    for stay in chapter.stays
                    if stay.since <= b and stay.until >= a
                ]
                parts.append(part := Part(chapter, a, b, stays))
                self._doors(part)
        lengths = [stay.until - stay.since for part in parts for stay in part.stays]
        stop_seconds = STOP_SECONDS[-1]
        for seconds in STOP_SECONDS:
            if sum(length >= seconds for length in lengths) <= MAX_STOPS:
                stop_seconds = seconds
                break
        for part in parts:
            part.sites = self._sites(part, stop_seconds, until)
            part.moves = self._moves(part)
        return parts, stop_seconds

    def _sites(self, part: Part, stop_seconds: int, until: float) -> list[Site]:
        run, since, end = part.chapter.run, part.since, part.until
        # Entrar pueden ser tres líneas: «is connecting», «is connected» y la del personaje nuevo.
        first = Site(since, max(t for t in (since, part.entered, part.born) if t is not None))
        last = Site(end, end)
        lo, hi = self._range(since, end)
        if run.death and run.death.first == end:
            last = Site(end, min(run.death.last, until), death=True)
        elif lo < hi and end == part.chapter.until:
            # Desde que se le vio por última vez no consta que fuera a ninguna parte.
            last.since = self.t[hi - 1]
        sites = [first, last]
        told: list[Stay] = []
        for stay in part.stays:
            stop = stay.until - stay.since >= stop_seconds
            hosts = [first] if stay.since <= since else []
            if stay.until >= end and not last.death:
                hosts.append(last)
            if stop and not hosts:
                hosts.append(Site(stay.since, stay.until))
                sites += hosts
            for site in hosts:
                site.since, site.until = min(site.since, stay.since), max(site.until, stay.until)
                site.spot, site.stop = (stay.x, stay.z), site.stop or stop
            if hosts:
                told.append(stay)
        fight: Site | None = None
        for i in range(bisect_left(self.kill_at, since), bisect_right(self.kill_at, end)):
            t, spot = self.kill_at[i], self.kill_spot[i]
            if any(stay.since <= t <= stay.until for stay in told):
                continue
            before = self.kill_spot[i - 1]
            same = math.dist(spot, before) <= SPOT_METERS if spot and before else spot is before
            if fight and same and t - fight.until <= STAY_SECONDS:
                fight.until = t
            else:
                fight = Site(t, t, kill=True)
                sites.append(fight)
        out: list[Site] = []
        for site in sorted(sites, key=lambda site: (site.since, site is not first, site is last)):
            before = out[-1] if out else None
            if before and (site.since - before.until < 3 * TICK or self._same_spot(before, site, run)):
                if not site.death:
                    before.until = max(before.until, site.until)
                    before.stop, before.kill = before.stop or site.stop, before.kill or site.kill
                    before.spot = before.spot or site.spot
                    continue
                before.until = site.since - TICK
                if before.until < before.since:
                    out.pop()
            out.append(site)
        return out

    def _doors(self, part: Part) -> None:
        """Por dónde entra y sale en la ventana, que puede empezar o acabar en medio de un reinicio del servidor."""
        came = next((row for row in part.chapter.presence if row["end"] >= part.since), None)
        if came and came["start_known"] and part.since <= came["start"] <= part.until:
            part.entered = came["start"]
        went = next((row for row in reversed(part.chapter.presence) if row["start"] <= part.until), None)
        if went and went["end_known"] and went["end"] <= part.until:
            part.left = went["end"]
        times = self.said.get("spawn", [])
        i = bisect_right(times, min(part.until, part.chapter.since + BIRTH_SECONDS)) - 1
        if i >= 0 and times[i] >= part.since:
            part.born = times[i]

    def _where(self, site: Site, run: Run) -> tuple[float, float] | None:
        """Dónde está un sitio: su estancia o su primera posición; si no, la última conocida de esa run o la siguiente."""
        if site.spot:
            return site.spot
        lo, hi = self._range(run.start, run.death.last if run.death else self.now if run.end is None else run.end)
        i = bisect_left(self.t, site.since, lo, hi)
        if i > lo and (i == hi or self.t[i] > site.until):
            i -= 1
        return (self.x[i], self.z[i]) if i < hi else None

    def _same_spot(self, a: Site, b: Site, run: Run) -> bool:
        """Cerca uno del otro y sin haberse alejado entre medias."""
        spots = [spot for spot in (self._where(a, run), self._where(b, run)) if spot]
        if len(spots) == 2 and math.dist(*spots) > SPOT_METERS:
            return False
        between = range(bisect_right(self.t, a.until), bisect_left(self.t, b.since))
        return all(math.hypot(self.x[i] - x, self.z[i] - z) <= SPOT_METERS for i in between for x, z in spots)

    def _moves(self, part: Part) -> list[dict[str, Any] | None]:
        """Entre un sitio y el siguiente. Las vueltas que da dentro de una estancia no son camino."""
        lo, hi = self._range(part.since, part.until)
        if lo and self.t[lo - 1] >= part.chapter.run.start:
            lo -= 1  # Sin otra cosa, el primer sitio está donde se le vio antes.
        walked, guessed, jumps = [0.0], [0.0], [0]
        stays = iter(part.stays)
        stay = next(stays, None)
        for i in range(lo + 1, hi):
            while stay and stay.until < self.t[i]:
                stay = next(stays, None)
            still = stay is not None and stay.since <= self.t[i - 1]
            leg = 0.0 if self.cut[i] or still else self.leg[i]
            walked.append(walked[-1] + leg)
            guessed.append(guessed[-1] + (leg if self.guess[i] else 0.0))
            jumps.append(jumps[-1] + self.cut[i])
        moves: list[dict[str, Any] | None] = []
        for a, b in zip(part.sites, part.sites[1:], strict=False):
            if a.until + TICK > b.since - TICK / 2:
                moves.append(None)  # Murió donde estaba.
                continue
            i = max(bisect_right(self.t, a.until, lo, hi) - 1, lo)
            j = bisect_left(self.t, b.since, lo, hi)
            if j == hi or self.t[j] > b.until:
                j -= 1
            i, j = i - lo, max(j, i) - lo
            if lo == hi:
                i = j = 0
            moves.append(
                {
                    "kind": "move",
                    "since": a.until + TICK,
                    "until": b.since - TICK,
                    "meters": round(walked[j] - walked[i]),
                    "guessed": round(guessed[j] - guessed[i]),
                    "jumps": jumps[j] - jumps[i],
                }
            )
        return moves

    def _tags(self, part: Part, site: Site) -> list[str]:
        chapter, tags = part.chapter, []
        if site is part.sites[0]:
            tags += ["connected"] * (part.entered is not None) + ["spawn"] * (part.born is not None)
            tags = tags or ["inside" if chapter.since < part.since else "seen"]
        tags += ["stop"] * site.stop + ["kill"] * site.kill
        if site is part.sites[-1]:
            if site.death:
                tags.append("death")
            elif chapter.open and part.until == chapter.until:
                tags.append("now")
            elif part.left is not None:
                tags.append("disconnected")
            else:
                tags.append("continues" if part.until < chapter.until else "lost")
        return tags

    def _base(self, spot: tuple[float, float]) -> dict[str, Any] | None:
        near = [(math.dist(spot, flag), group) for flag, group in self.flags]
        away, group = min(near, key=itemgetter(0), default=(math.inf, {}))
        if away > BASE_METERS:
            return None
        # El líder puede no salir entre los miembros.
        owners = [group.get("leader_uid"), *(member.get("steam64") for member in group.get("members") or [])]
        return {"id": str(group.get("id") or ""), "name": str(group.get("name") or ""), "own": self.steam64 in owners}

    def steps(self, since: float, until: float) -> tuple[list[dict[str, Any]], int]:
        parts, stop_seconds = self._outline(since, until)
        steps: list[dict[str, Any]] = []
        gone, why = since, "offline"
        for part in parts:
            back = part.sites[0].since - TICK
            if back >= gone and (steps or self._events(gone, back)):
                steps.append({"kind": "away", "since": gone, "until": back, "why": why})
            for site, move in zip(part.sites, [*part.moves, None], strict=True):
                spot = self._where(site, part.chapter.run)
                pos = [round(spot[0]), round(spot[1])] if spot else None
                steps.append({"kind": "place", "since": site.since, "until": site.until, "tags": self._tags(part, site), "pos": pos})
                if move:
                    steps.append(move)
            gone, why = site.until + TICK, "dead" if site.death else "offline"
        if self._events(gone, until):
            steps.append({"kind": "away", "since": gone, "until": until, "why": why})
        end = math.nextafter(until, math.inf)
        for step in reversed(steps):  # Un evento es del último paso que ya había empezado.
            lo, hi = bisect_left(self.event_at, step["since"]), bisect_left(self.event_at, end)
            step["events"], step["counts"] = hi - lo, dict(Counter(self.event_category[lo:hi]))
            if step["kind"] == "place":
                step["kills"] = bisect_left(self.kill_at, end) - bisect_left(self.kill_at, step["since"])
            end = step["since"]
        places: list[list[int]] = []
        for n, step in enumerate((step for step in steps if step["kind"] == "place"), 1):
            step["n"], step["place"], step["base"] = n, None, None
            if spot := step["pos"]:
                known = next((i for i, place in enumerate(places) if math.dist(place, spot) <= SPOT_METERS), len(places))
                if known == len(places):
                    places.append(spot)
                step["place"], step["base"] = known + 1, self._base(spot)
        return steps, stop_seconds

    def _events(self, since: float, until: float) -> int:
        return max(0, bisect_right(self.event_at, until) - bisect_left(self.event_at, since))

    # -- filas -----------------------------------------------------------------

    def _row(self, since: float, until: float) -> dict[str, Any]:
        parts, _stop_seconds = self._outline(since, until)
        return {
            "since": since,
            "until": until,
            "meters": sum(move["meters"] for part in parts for move in part.moves if move),
            "kills": bisect_right(self.kill_at, until) - bisect_left(self.kill_at, since),
            "events": self._events(since, until),
        }

    def run_rows(self) -> list[dict[str, Any]]:
        """Las runs, la más nueva primero. Entre una y la siguiente no queda ningún rato sin dueño."""
        rows = []
        until = self.now
        for run in reversed(self.runs):
            since = run.start
            if run is self.runs[0] and self.event_at:
                since = min(since, self.event_at[0])
            end = self.now if run.end is None else run.end
            shared = [min(row["end"], end) - max(row["start"], run.start) for row in self.presence]
            inside = [seconds for seconds in shared if seconds > 0]
            row = {
                **self._row(since, until),
                "open": run.end is None,
                "born": run.born,
                "start": run.start,
                "end": run.end,
                "played": round(sum(inside)),
                "deaths": int(run.death is not None),
                "sessions": len(inside),
                "death": None,
            }
            if run.death:
                cause = run.death.cause
                row["death"] = {"t": run.death.first, "text": cause["text"]}
                if cause.get("other"):
                    row["death"]["other"] = cause["other"]
            rows.append(row)
            until = round(since - TICK, 3)
        return rows

    def day_rows(self, zone: dt.tzinfo) -> list[dict[str, Any]]:
        """Los días en los que entró, el más nuevo primero, con la medianoche de quien mira."""

        def midnight(day: dt.date) -> float:
            return dt.datetime.combine(day, dt.time(), zone).timestamp()

        days: dict[dt.date, list[float]] = {}  # Primer y último momento dentro, y cuánto jugó.
        for row in self.presence:
            start, end = row["start"], row["end"]
            day = dt.datetime.fromtimestamp(start, zone).date()
            while True:
                tomorrow = midnight(day + dt.timedelta(days=1))
                a, b = max(start, midnight(day)), min(end, tomorrow)
                known = days.setdefault(day, [a, a, 0.0])
                known[1], known[2] = max(known[1], min(b, tomorrow - TICK)), known[2] + b - a
                if end < tomorrow:
                    break
                day += dt.timedelta(days=1)
        today = dt.datetime.fromtimestamp(self.now, zone).date()
        ends = [run.death.first for run in self.runs if run.death]
        rows = []
        for day in sorted(days, reverse=True):
            since = midnight(day)
            until = self.now if day == today else midnight(day + dt.timedelta(days=1)) - TICK
            start, end, played = days[day]
            rows.append(
                {
                    "day": day.isoformat(),
                    **self._row(since, until),
                    "open": day == today,
                    "start": start,
                    "end": end,
                    "played": round(played),
                    "deaths": sum(since <= t <= until for t in ends),
                }
            )
        return rows

    # -- el dibujo -------------------------------------------------------------

    def track(self, since: float, until: float) -> tuple[list[list[float]], list[int], list[int]]:
        """Los puntos de la ventana, ya resumidos, y cuáles son un salto y cuáles se suponen."""
        kept = list(range(*self._range(since, until)))
        meters, seconds = TRACK_METERS, TRACK_SECONDS
        # Doblar una vez puede no quitar nada: se sigue hasta pasar de lo que mide un mapa.
        while kept and (meters == TRACK_METERS or (len(kept) > TRACK_POINTS and meters < 40_000)):
            kept = self._thin(kept, meters, seconds)
            meters, seconds = meters * 2, seconds * 2
        track = [[self.t[i], round(self.x[i]), round(self.z[i])] for i in kept]
        cuts = [n for n, i in enumerate(kept) if n == 0 or self.cut[i]]
        return track, cuts, [n for n, i in enumerate(kept) if n and self.guess[i]]

    def _thin(self, points: list[int], meters: float, seconds: float) -> list[int]:
        """Quita lo que no cambia el dibujo. Resumir no es inventar: solo salen posiciones conocidas."""
        kept = [points[0]]
        rest = self.t[points[0]]  # Desde cuándo no se mueve.
        for before, i in zip(points, points[1:], strict=False):
            edge = self.cut[i] or self.guess[i]
            if edge or self._apart(i, kept[-1]) >= meters:
                # La última de un rato quieto: sin ella parecería que se fue andando poco a poco.
                if before != kept[-1] and (edge or self.t[before] - rest > TRACK_REST):
                    kept.append(before)
                rest = self.t[i]
                kept.append(i)
            elif self.t[i] - self.t[kept[-1]] >= seconds or i == points[-1]:
                kept.append(i)
        return kept
