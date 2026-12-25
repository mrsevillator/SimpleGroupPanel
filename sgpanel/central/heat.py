"""Mapa de calor: un hilo cuenta lo que pasó en cada hora y las peticiones solo suman horas ya contadas.

Contar un día de un servidor lleno cuesta segundos, así que no se hace cuando alguien lo pide. El hilo va de lo más nuevo a
lo más viejo, a tramos de un día como mucho, y descansa más de lo que trabaja. Las últimas horas aún pueden cambiar y se
vuelven a contar cada pocos minutos; las demás se cuentan una vez, salvo que lleguen líneas suyas con retraso.

Qué cuenta y con qué reglas, en `heat_tracks`; cómo se enseña, en `heat_view`.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import threading
import time
import zlib
from array import array
from collections import OrderedDict, defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
from dataclasses import replace
from functools import partial
from hashlib import blake2b
from operator import itemgetter
from pathlib import Path
from typing import Any

from .. import audit
from ..identity import steam64_to_uid
from .config import CentralSpec
from .heat_tracks import FINE, HOUR, STRIDE, Mark, Track
from .heat_view import DAYS, Ask, Flag, Picture
from .player_history import PlayerHistory, _loads, _num
from .player_route import Event, on_map

logger = logging.getLogger("sgpanel.heat")

SCHEMA = """
CREATE TABLE IF NOT EXISTS heat_hours (
    server_id TEXT NOT NULL,
    layer     TEXT NOT NULL,
    hour      INTEGER NOT NULL,
    n         INTEGER NOT NULL,
    who       BLOB,
    data      BLOB NOT NULL,
    PRIMARY KEY (server_id, layer, hour)
);
CREATE TABLE IF NOT EXISTS heat_done (
    server_id TEXT NOT NULL,
    hour      INTEGER NOT NULL,
    rules     INTEGER NOT NULL,
    PRIMARY KEY (server_id, hour)
) WITHOUT ROWID;
"""

#: Se sube al cambiar lo que se cuenta o cómo: al arrancar se tira lo contado con otras reglas y se cuenta otra vez.
RULES = 1
#: Las capas de `Mark`: las que son celdas y las que son listas.
CELLS = ("time", "young", "path", "loot", "hits")
LISTS = ("trips", "births", "deaths")
#: Horas de una tanda, y las de antes y las de después que hay que leer para contarla bien.
BATCH = 24
BEFORE = 3
AFTER = 1
#: Las horas que aún pueden cambiar, contando la de ahora, y cada cuánto se vuelven a contar.
OPEN_HOURS = 3
EVERY = 300.0
#: Dos periodos enteros de los largos, para comparar, y un día de margen.
KEEP_HOURS = 24 * (2 * max(DAYS) + 1)
#: Lo que descansa por cada segundo que trabaja y cuando no queda nada.
REST = 2.0
IDLE = 30.0
#: Lo que se guarda de respuestas ya hechas, en bytes.
ANSWERS = 8_000_000
#: `kv`: el último evento que se miró para ver si llegó tarde.
SEEN = "heat.seen"

#: El golpe mortal que el registro cuenta con «died» y no con «killed by»: el agente solo guarda la causa, en el texto.
LAST_BLOW = re.compile(r'murió por el jugador "(?P<name>[^"]*)"(?:.* a (?P<far>\d+(?:\.\d+)?) m$)?')

UID = "json_extract(CASE WHEN json_valid(payload) THEN payload ELSE '{}' END, '$.uid')"
#: Lo último de un jugador antes de lo leído: quien murió ayer y entra hoy es otro personaje. Van sin las líneas de la lista, que pueden
#: ser muchas de su cadáver, y con la última que haya, que dice hasta cuándo estuvo. En una sola consulta, SQLite las ordena todas.
LAST_WORDS = tuple(
    "SELECT id, at, category, payload FROM server_events INDEXED BY idx_server_events_uid "  # noqa: S608 - UID es fijo
    f"WHERE server_id = ? AND {UID} = ? AND at < ? {which} ORDER BY at DESC, id DESC LIMIT {count}"
    for which, count in (("AND category != 'other'", 6), ("", 1))
)
SPOTS = "SELECT at, x, z FROM player_positions WHERE server_id = ? AND steam64 = ? AND at >= ? AND at < ? ORDER BY at"
LAST_SPOT = "SELECT at, x, z FROM player_positions WHERE server_id = ? AND steam64 = ? AND at < ? ORDER BY at DESC LIMIT 1"
PLAYERS = """
WITH RECURSIVE who(s) AS (
    SELECT min(steam64) FROM player_positions WHERE server_id = :server
    UNION ALL
    SELECT (SELECT min(steam64) FROM player_positions WHERE server_id = :server AND steam64 > s) FROM who WHERE s IS NOT NULL
)
SELECT s FROM who WHERE s IS NOT NULL
"""


class HeatMaps:
    """Las horas contadas de todos los servidores y sus vistas. `store` da la última foto de cada uno."""

    def __init__(self, db_path: str | Path, spec: CentralSpec, store: Any, clock: Callable[[], float] | None = None) -> None:
        self.db_path = Path(db_path)
        self.spec = spec
        self.store = store
        self._clock = clock or time.time
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: Cuándo se contaron por última vez las horas abiertas de cada servidor, y cuántas veces se ha guardado algo suyo.
        self._counted: dict[str, float] = {}
        self._saves: defaultdict[str, int] = defaultdict(int)
        self._forgot = -1
        self._answers: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()
        self._answers_lock = threading.Lock()
        with closing(audit.connect(self.db_path)) as conn:
            conn.executescript(SCHEMA)
            if conn.execute("SELECT 1 FROM heat_done WHERE rules != ? LIMIT 1", (RULES,)).fetchone():
                conn.execute("DELETE FROM heat_done")
                conn.execute("DELETE FROM heat_hours")
            conn.commit()

    # -- el hilo -----------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="sgpanel-calor", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=10.0)

    def _run(self) -> None:
        rest = 5.0  # Arrancar es lo primero.
        while not self._stop.wait(rest):
            started = time.monotonic()
            try:
                worked = self.step()
            except Exception:  # noqa: BLE001 - el mapa de calor no tumba el panel; se vuelve a intentar
                logger.exception("Mapa de calor: no se pudo contar")
                worked = False
            rest = max(1.0, REST * (time.monotonic() - started)) if worked else IDLE

    def step(self) -> bool:
        """Cuenta la tanda pendiente más nueva. Falso si no quedaba ninguna."""
        now = float(self._clock())
        with closing(audit.connect(self.db_path)) as conn:
            self._note_late(conn, now)
            self._forget(conn, now)
            todo = [(hours, server.id) for server in self.spec.servers if (hours := self._pending(conn, server.id, now))]
            if not todo:
                return False
            hours, server_id = max(todo)
            marks = self._count(conn, server_id, hours, now)
            self._save(conn, server_id, hours, marks, now)
        return True

    def _note_late(self, conn: sqlite3.Connection, now: float) -> None:
        """Las horas de las que han llegado líneas después de darlas por buenas se cuentan otra vez."""
        last = int(conn.execute("SELECT coalesce(max(id), 0) FROM server_events").fetchone()[0])
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (SEEN,)).fetchone()
        if row is None or int(row["value"]) != last:
            late = []
            if row is not None:
                late = conn.execute(
                    "SELECT DISTINCT server_id, CAST(at / 3600 AS INTEGER) AS hour FROM server_events NOT INDEXED "
                    "WHERE id > ? AND id <= ? AND at < ?",
                    (int(row["value"]), last, (int(now // HOUR) - OPEN_HOURS + 1 + AFTER) * HOUR),
                ).fetchall()
            conn.execute("BEGIN IMMEDIATE")
            # Con ella hay que contar otra vez todas las horas que la leen, no solo la suya.
            conn.executemany(
                "DELETE FROM heat_done WHERE server_id = ? AND hour BETWEEN ? AND ?",
                [(old["server_id"], old["hour"] - AFTER, old["hour"] + BEFORE) for old in late],
            )
            conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SEEN, str(last))
            )
            conn.commit()

    def _forget(self, conn: sqlite3.Connection, now: float) -> None:
        """Una vez por hora: pasada la retención de los eventos se guarda cuánto, pero no quién; y más allá, nada."""
        hour = int(now // HOUR)
        if hour == self._forgot:
            return
        nameless = self._nameless(now)
        conn.execute("BEGIN IMMEDIATE")
        for (server_id,) in conn.execute("SELECT server_id FROM heat_done UNION SELECT server_id FROM heat_hours").fetchall():
            for layer in (*CELLS, *LISTS):
                conn.execute(
                    "UPDATE heat_hours SET who = NULL WHERE server_id = ? AND layer = ? AND hour < ? AND who IS NOT NULL",
                    (server_id, layer, nameless),
                )
                conn.execute(
                    "DELETE FROM heat_hours WHERE server_id = ? AND layer = ? AND hour <= ?", (server_id, layer, hour - KEEP_HOURS)
                )
            conn.execute("DELETE FROM heat_done WHERE server_id = ? AND hour <= ?", (server_id, hour - KEEP_HOURS))
        conn.commit()
        self._forgot = hour

    def _nameless(self, now: float) -> int:
        """La primera hora de la que aún se guarda quién."""
        return math.floor((now - float(self.spec.events_retention_days) * 86400.0) / HOUR)

    # -- qué falta ------------------------------------------------------------------

    def _first(self, conn: sqlite3.Connection, server_id: str, now: float) -> int | None:
        """La primera hora con datos que contar."""
        at = [
            conn.execute(
                "SELECT min(at) FROM server_events INDEXED BY idx_server_events_at WHERE server_id = ?", (server_id,)
            ).fetchone()[0],
            *(
                conn.execute("SELECT min(at) FROM player_positions WHERE server_id = ? AND steam64 = ?", (server_id, steam)).fetchone()[0]
                for (steam,) in conn.execute(PLAYERS, {"server": server_id})
            ),
        ]
        known = [value for value in at if value is not None and value <= now]
        return max(int(min(known) // HOUR), int(now // HOUR) - KEEP_HOURS + 1) if known else None

    def _done(self, conn: sqlite3.Connection, server_id: str) -> set[int]:
        return {hour for (hour,) in conn.execute("SELECT hour FROM heat_done WHERE server_id = ?", (server_id,))}

    def _pending(self, conn: sqlite3.Connection, server_id: str, now: float) -> list[int]:
        """Las horas sin contar más nuevas que caben en una tanda, de la última a la primera."""
        first = self._first(conn, server_id, now)
        if first is None:
            return []
        current = int(now // HOUR)
        done = self._done(conn, server_id)
        if now - self._counted.get(server_id, -math.inf) < EVERY:
            done.update(range(current - OPEN_HOURS + 1, current + 1))
        hours = [hour for hour in range(current, first - 1, -1) if hour not in done]
        return [hour for hour in hours if hour > hours[0] - BATCH]

    # -- contar -----------------------------------------------------------------------

    def _count(self, conn: sqlite3.Connection, server_id: str, hours: list[int], now: float) -> dict[int, dict[str, Mark]]:
        """Lo que dejó cada jugador en esas horas: hora → jugador → marca."""
        first, last = hours[-1], hours[0] + 1
        since, until = (first - BEFORE) * HOUR, (last + AFTER) * HOUR
        world_size = self.world_size(server_id) or STRIDE * FINE
        lines: defaultdict[str, list[tuple[float, int, Event]]] = defaultdict(list)
        seen: set[tuple[float, str]] = set()
        for row in conn.execute(
            "SELECT id, at, category, payload FROM server_events INDEXED BY idx_server_events_at "
            "WHERE server_id = ? AND at >= ? AND at < ? ORDER BY at, id",
            (server_id, since, until),
        ):
            uid, line = self._line(row, seen)
            if uid:
                lines[uid].append(line)
        live = {steam64_to_uid(str(steam)): steam for (steam,) in conn.execute(PLAYERS, {"server": server_id}).fetchall()}
        hourly: defaultdict[int, dict[str, Mark]] = defaultdict(dict)
        wanted = set(hours)
        for uid in sorted(lines.keys() | live.keys()):
            own, points = lines.pop(uid, []), []
            if uid in live:
                points = [tuple(row) for row in conn.execute(SPOTS, (server_id, live[uid], since, until))]
            if not own and not points:
                continue
            before = [row for query in LAST_WORDS for row in conn.execute(query, (server_id, uid, since))]
            before.sort(key=itemgetter("at", "id"))
            own = [line for who, line in (self._line(row, seen) for row in before) if who] + own
            if uid in live:
                points = [tuple(row) for row in conn.execute(LAST_SPOT, (server_id, live[uid], since))] + points
            try:
                marks = Track(own, points, world_size, now).marks(first, last)
            except Exception:  # noqa: BLE001 - uno raro no deja sin mapa a los demás
                logger.exception("Mapa de calor: no se pudo contar a un jugador de %s", server_id)
                continue
            for hour, mark in marks.items():
                if hour in wanted:
                    hourly[hour][uid] = mark
        return hourly

    @staticmethod
    def _line(row: sqlite3.Row, seen: set[tuple[float, str]]) -> tuple[str, tuple[float, int, Event]]:
        """De quién es una fila y lo que `Track` necesita de ella. Sin jugador, es una copia de otra o no es de nadie."""
        payload = _loads(row["payload"])
        uid, raw, at = str(payload.get("uid") or ""), payload.get("raw"), float(row["at"])
        if uid == "Unknown":  # Lo que escribe el juego cuando no sabe quién es: no es una persona, son muchas.
            uid = ""
        if isinstance(raw, str) and raw:
            uid = "" if (at, raw) in seen else uid
            seen.add((at, raw))
        kind = str(payload.get("kind") or "other")
        event: Event = {
            "t": _num(payload.get("t"), at),
            "kind": kind,
            "category": str(payload.get("category") or row["category"] or "other"),
            "text": str(payload.get("text") or ""),
            "pos": PlayerHistory._pos_list(payload.get("pos")),
        }
        if kind in ("killed", "hit") and (attack := PlayerHistory._parse_attack(raw)) and attack["uid"] != uid:
            far = attack["distance"]
            event["attack"] = {"pos": attack["pos"], "distance": float(far) if far.replace(".", "", 1).isdigit() else None}
        elif kind == "died" and (blow := LAST_BLOW.match(event["text"])) and blow["name"] != payload.get("name"):
            event["attack"] = {"pos": None, "distance": float(blow["far"]) if blow["far"] else None}
        return uid, (event["t"], int(row["id"]), event)

    # -- guardar ----------------------------------------------------------------------

    def _save(self, conn: sqlite3.Connection, server_id: str, hours: list[int], marks: dict[int, dict[str, Mark]], now: float) -> None:
        nameless = self._nameless(now)
        rows = [
            (server_id, layer, hour, n, None if hour < nameless else who, data)
            for hour in hours
            for layer, (n, who, data) in _pack(marks.get(hour, {})).items()
        ]
        open_from = int(now // HOUR) - OPEN_HOURS + 1
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "DELETE FROM heat_hours WHERE server_id = ? AND layer = ? AND hour = ?",
            [(server_id, layer, hour) for hour in hours for layer in (*CELLS, *LISTS)],
        )
        conn.executemany("INSERT INTO heat_hours (server_id, layer, hour, n, who, data) VALUES (?, ?, ?, ?, ?, ?)", rows)
        conn.executemany(
            "INSERT OR REPLACE INTO heat_done (server_id, hour, rules) VALUES (?, ?, ?)",
            [(server_id, hour, RULES) for hour in hours if hour < open_from],
        )
        conn.commit()
        if hours[0] >= open_from:
            self._counted[server_id] = now
        self._saves[server_id] += 1

    def _read(self, conn: sqlite3.Connection, server_id: str, layer: str, hours: Iterable[int]) -> Iterator[Any]:
        """Lo guardado de una capa, hora a hora, como lo pide `heat_view`."""
        for row in conn.execute(
            "SELECT n, who, data FROM heat_hours "
            "WHERE server_id = ? AND layer = ? AND hour IN (SELECT value FROM json_each(?)) ORDER BY hour",
            (server_id, layer, json.dumps(list(hours))),
        ):
            n, who = int(row["n"]), array("Q", bytes(row["who"] or bytes(8 * int(row["n"]))))
            data = zlib.decompress(row["data"])
            if layer in LISTS:
                yield [[whose, *item] for whose, item in zip(who, json.loads(data), strict=True)]
            else:
                numbers = array("I", data)
                middle = n + (len(numbers) - n) // 2
                yield who, numbers[:n], numbers[n:middle], numbers[middle:]

    # -- contestar ----------------------------------------------------------------------

    def _photo(self, server_id: str) -> dict[str, Any]:
        return self.store.photo(server_id) or {}

    def world_size(self, server_id: str) -> float | None:
        return PlayerHistory._world_size(self._photo(server_id).get("map"))

    def flags(self, server_id: str, world_size: float) -> list[Flag]:
        """Las banderas puestas, según la última foto. Llegan como `[x, altura, z]`."""
        out = []
        for group in PlayerHistory._state_list(self._photo(server_id), "groups"):
            spot = PlayerHistory._pos_list((group.get("flag_position") or [])[::2])
            if spot and on_map(spot, world_size):
                out.append(Flag(spot[0], spot[1], str(group.get("id") or ""), str(group.get("name") or "")))
        return out

    def answer(self, server_id: str, ask: Ask) -> bytes:
        """La respuesta de `GET …/heat`, en JSON."""
        now = float(self._clock())
        size = self.world_size(server_id)
        flags = self.flags(server_id, size or STRIDE * FINE)
        key = (server_id, ask, size, tuple(flags), int(now // HOUR), self._saves[server_id])
        with self._answers_lock:
            if key in self._answers:
                self._answers.move_to_end(key)
                return self._answers[key]
        with closing(audit.connect(self.db_path)) as conn:
            doc = self._tell(conn, server_id, ask, now, size, flags)
        body = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
        with self._answers_lock:
            self._answers[key] = body
            while sum(map(len, self._answers.values())) > ANSWERS:
                self._answers.popitem(last=False)
        return body

    def _tell(
        self, conn: sqlite3.Connection, server_id: str, ask: Ask, now: float, size: float | None, flags: list[Flag]
    ) -> dict[str, Any]:
        current = int(now // HOUR)
        period = 24 * ask.days
        done = self._done(conn, server_id)
        first = min([hour for hour in (self._first(conn, server_id, now), min(done, default=None)) if hour is not None], default=None)
        last = current
        if server_id in self._counted and first is not None:
            last = int(self._counted[server_id] // HOUR)
            done.update(range(max(first, last - OPEN_HOURS + 1), last + 1))
        span = range(current - period * (2 if ask.compare else 1) + 1, last + 1)
        due = [hour for hour in span if first is not None and hour >= first]
        earlier = range(current - 2 * period + 1, current - period + 1)
        comparable = first is not None and first <= earlier[0] and done.issuperset(earlier)
        ask = replace(ask, compare=ask.compare and comparable)
        doc = {
            "server_id": server_id,
            "view": ask.view,
            "days": ask.days,
            "from": ask.start,
            "to": ask.end,
            "compare": ask.compare,
            "bases": ask.bases,
            "since": (current - period + 1) * HOUR,
            "until": now,
            "counted_at": self._counted.get(server_id),
            "first": None if first is None else first * HOUR,
            "comparable": comparable,
            "progress": {"done": sum(hour in done for hour in due), "of": len(due)},
            "world_size": size,
            "hours": self._by_hour(conn, server_id, ask, current, done),
        }
        if size is None:
            return doc
        picture = Picture(ask, partial(self._read, conn, server_id), now, size, flags)
        return {**doc, "summary": picture.summary(), "picture": picture.tell()}

    def _by_hour(self, conn: sqlite3.Connection, server_id: str, ask: Ask, current: int, done: set[int]) -> list[float]:
        """Cuánta gente distinta hay de media en cada hora del reloj, de los días que ya están contados."""
        period = 24 * ask.days
        people = dict(
            conn.execute(
                "SELECT hour, n FROM heat_hours WHERE server_id = ? AND layer = 'time' AND hour > ? AND hour <= ?",
                (server_id, current - period, current),
            ).fetchall()
        )
        counted: defaultdict[int, list[int]] = defaultdict(list)
        for hour in range(current - period + 1, current + 1):
            if hour in done:
                counted[ask.clock(hour)].append(people.get(hour, 0))
        return [round(sum(counted[clock]) / len(counted[clock]), 1) if counted[clock] else 0.0 for clock in range(24)]


def _pack(marks: dict[str, Mark]) -> dict[str, tuple[int, bytes, bytes]]:
    """Una hora de todos los jugadores: capa → (cuántos trozos, de quién es cada uno, lo que hay). Las vacías no salen."""
    ids = {uid: int.from_bytes(blake2b(uid.encode(), digest_size=8).digest(), "little") or 1 for uid in marks}
    out: dict[str, tuple[int, bytes, bytes]] = {}
    for layer in CELLS:
        own = [(ids[uid], held) for uid, mark in marks.items() if (held := getattr(mark, layer))]
        if own:
            numbers = array("I", [len(held) for _who, held in own])
            for _who, held in own:
                numbers.extend(held.keys())
            for _who, held in own:
                numbers.extend(held.values())
            out[layer] = len(own), array("Q", [who for who, _held in own]).tobytes(), zlib.compress(numbers.tobytes())
    for layer in LISTS:
        rows = sorted((item[0], ids[uid], item) for uid, mark in marks.items() for item in getattr(mark, layer))
        if rows:
            text = json.dumps([item for _t, _who, item in rows], separators=(",", ":")).encode()
            out[layer] = len(rows), array("Q", [who for _t, who, _item in rows]).tobytes(), zlib.compress(text)
    return out
