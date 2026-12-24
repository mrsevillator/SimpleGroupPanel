"""Historia de un jugador contada: ruta estimada, runs, días y pasos.

`GET /api/servers/{server_id}/players/{steam64}/history` da, además de las sesiones:

- `track`, la ruta. Sale de todo lo que dice dónde estaba: cada línea del registro con posición y, donde no hay
  ninguna cerca, la posición en vivo. `cuts` son los puntos de `track` que empiezan tramo (muerte, personaje nuevo, salto)
  y `guesses` aquellos a los que se llega sin datos por el camino: ahí la línea es una suposición.
- `runs`: cada personaje, desde que nace hasta que muere. `days`: los días que jugó, con la hora de quien mira (`tz`).
- `steps`: lo que se pide, contado en orden. Son sitios (`place`), caminos entre ellos (`move`) y ratos fuera (`away`).
  Cada evento cae en uno y solo en uno, así que la lista y el mapa siempre cuentan lo mismo.
"""

from __future__ import annotations

import datetime as dt
import itertools
import random
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from sgpanel import audit

from .central_helpers import central_client, make_central_config, principal
from .chatty_helpers import Clock
from .groups_helpers import GROUP, group_row, member, steam
from .history_helpers import (  # noqa: F401 - `bench` es una fixture
    ANA,
    BERTO,
    Bench,
    bench,
    connected,
    died,
    disconnected,
    here,
    killed,
    kinds,
    listed,
    log,
    spawned,
    take,
)

FLOAT_MAX = -3.4028234663852886e38


def path(body: dict[str, Any]) -> list[tuple[int, int]]:
    return [(x, z) for _t, x, z in body["track"]]


def shape(body: dict[str, Any]) -> list[Any]:
    """Los pasos en corto: las etiquetas de cada sitio, y `move` o el motivo de cada `away`."""
    return [
        step["tags"] if step["kind"] == "place" else step.get("why", step["kind"])
        for step in body["steps"]
    ]


def places(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for step in body["steps"] if step["kind"] == "place"]


def moves(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for step in body["steps"] if step["kind"] == "move"]


def stay(t0: float, seconds: int, x: float, z: float, every: int = 60) -> list[dict[str, Any]]:
    """Trasteando sin salir de un corro de 20 m. La primera línea es de cuando llega y la última, de cuando se va."""
    return [take(t0 + s, x + (s // every % 3) * 10, z) for s in range(0, seconds + 1, every)]


def walk(
    t0: float, start: tuple[float, float], end: tuple[float, float], *, speed: float = 4.0, every: int = 25
) -> list[dict[str, Any]]:
    """Líneas por el camino, sin la salida ni la llegada."""
    (x0, z0), (x1, z1) = start, end
    seconds = ((x1 - x0) ** 2 + (z1 - z0) ** 2) ** 0.5 / speed
    return [
        take(t0 + s, x0 + (x1 - x0) * s / seconds, z0 + (z1 - z0) * s / seconds)
        for s in range(every, int(seconds), every)
    ]


# -- la ruta -----------------------------------------------------------------


def test_the_log_draws_the_route_without_live_positions(bench: Bench) -> None:
    """Un servidor cuyo mod no publica las posiciones tenía miles de eventos y ni un punto de ruta."""
    t0 = bench.clock() - 3600
    bench.photo(
        source="rcon",
        events=[
            connected(t0, x=1000, z=1000),
            take(t0 + 60, 1200, 1000),
            take(t0 + 90, 1200, 1100),
            disconnected(t0 + 150, x=1400, z=1100),
        ],
    )
    body = bench.history()
    assert body["track"] == [[t0, 1000, 1000], [t0 + 60, 1200, 1000], [t0 + 90, 1200, 1100], [t0 + 150, 1400, 1100]]
    assert body["cuts"] == [0] and body["guesses"] == []
    assert body["track_since"] == t0


def test_the_player_list_draws_the_route_and_is_not_an_event(bench: Bench) -> None:
    t0 = bench.clock() - 3600
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            listed(t0 + 300, 1500, 1000),
            listed(t0 + 600, 2000, 1000),
            disconnected(t0 + 900, x=2500, z=1000),
        ]
    )
    body = bench.history()
    assert path(body) == [(1000, 1000), (1500, 1000), (2000, 1000), (2500, 1000)]
    assert body["guesses"] == [1, 2, 3], "entre dos listas pasan 5 minutos: por dónde fue es una suposición"
    assert kinds(body) == ["connected", "disconnected"]
    assert sum(step["events"] for step in body["steps"]) == 2 == body["days"][0]["events"]


def test_a_line_nobody_understands_is_still_an_event(bench: Bench) -> None:
    """Solo sobran las líneas que no dicen nada más que dónde está."""
    t0 = bench.clock() - 3600
    odd = log(t0 + 30, 'Player "Ana" (id=' + connected(t0)["uid"] + " pos=<1000, 1000, 300>) did a barrel roll", known=False)
    bench.photo(events=[connected(t0, x=1000, z=1000), odd])
    assert kinds(bench.history()) == ["connected", "other"]


@pytest.mark.parametrize(
    ("x", "z"), [(FLOAT_MAX, FLOAT_MAX), (99999.0, 1000.0), (1000.0, -50.0), (0.0, 0.0)],
)
def test_an_impossible_position_is_no_place(bench: Bench, x: float, z: float) -> None:
    """Al desconectar, algunos servidores escriben -3.4e38: el mapa entero se encuadraba ahí."""
    t0 = bench.clock() - 3600
    bench.photo(
        events=[connected(t0, x=1000, z=1000), take(t0 + 60, 1100, 1000), disconnected(t0 + 120, x=x, z=z)]
    )
    body = bench.history()
    assert path(body) == [(1000, 1000), (1100, 1000)]
    last = body["events"][-1]
    assert last["kind"] == "disconnected" and last["pos"] is None
    assert body["steps"][-1]["pos"] == [1100, 1000], "se queda en la última conocida"


def test_the_live_position_is_late_and_makes_no_zigzag(bench: Bench) -> None:
    """La posición en vivo llega con hasta 10 s de retraso: en coche son 200 m hacia atrás."""
    start = bench.clock()
    for n in range(20):
        t = start + 30 * n
        bench.photo(here(ANA, 1000 + 20 * (30 * n - 10), 2000), events=[take(t, 1000 + 600 * n, 2000)])
        bench.clock.advance(30)
    body = bench.history()
    xs = [x for x, _z in path(body)]
    assert xs == sorted(xs) and xs[0] == 1000 and xs[-1] == 1000 + 600 * 19
    assert body["cuts"] == [0]


def test_live_positions_fill_in_where_the_log_is_silent(bench: Bench) -> None:
    start = bench.clock()
    first, last = take(start, 1000, 2000), take(start + 600, 2800, 2000)
    for n in range(101):
        events = [first] if n == 0 else [last] if n == 100 else []
        bench.photo(here(ANA, 1000 + 3 * 6 * n, 2000), events=events)
        bench.clock.advance(6)
    body = bench.history()
    assert len(body["track"]) >= 18 and body["guesses"] == []
    xs = [x for x, _z in path(body)]
    assert xs == sorted(xs)


@pytest.mark.parametrize("case", ["respawn", "elsewhere", "teleport"])
def test_the_route_breaks_where_nobody_walked(bench: Bench, case: str) -> None:
    t0 = bench.clock() - 9000
    before = [connected(t0, x=1000, z=1000), take(t0 + 60, 1200, 1000)]
    after = {
        "respawn": [died(t0 + 90, 1300, 1000), spawned(t0 + 110, 9000, 9000), take(t0 + 140, 9100, 9000)],
        "elsewhere": [
            disconnected(t0 + 90, x=1300, z=1000),
            connected(t0 + 7290, x=9000, z=9000),
            take(t0 + 7320, 9100, 9000),
        ],
        "teleport": [take(t0 + 90, 1300, 1000), take(t0 + 100, 9000, 9000), take(t0 + 130, 9100, 9000)],
    }[case]
    bench.photo(events=[*before, *after])
    body = bench.history(since=t0)
    assert path(body) == [(1000, 1000), (1200, 1000), (1300, 1000), (9000, 9000), (9100, 9000)]
    assert body["cuts"] == [0, 3] and body["guesses"] == []


def test_the_route_goes_on_after_coming_back_to_the_same_spot(bench: Bench) -> None:
    """Un reinicio del servidor saca a todos: quien vuelve sigue donde estaba, a pocos metros."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            disconnected(t0 + 60, x=1300, z=1000),
            connected(t0 + 5000, x=1330, z=1000),
            take(t0 + 5060, 1600, 1000),
        ]
    )
    assert bench.history(since=t0)["cuts"] == [0]


def test_coming_back_far_away_is_a_jump_even_when_seen_before_the_door(bench: Bench) -> None:
    """La posición en vivo puede llegar antes que la línea de conexión, si los relojes no van a la par."""
    start = bench.clock()
    bench.photo(events=[connected(start - 5000, x=1000, z=1000), disconnected(start - 4940, x=1000, z=1000)])
    bench.photo(here(ANA, 9000, 9000))
    bench.clock.advance(25)
    bench.photo(here(ANA, 9010, 9000), events=[connected(start + 20, x=9010, z=9000)])
    body = bench.history(since=start - 5000)
    assert body["guesses"] == [], "estuvo una hora fuera: no fue andando"
    assert [path(body)[index] for index in body["cuts"]] == [(1000, 1000), (9000, 9000)]


def test_a_car_is_not_a_teleport(bench: Bench) -> None:
    """A 35 m/s, con la posición en vivo 10 s por detrás del registro, sigue siendo un viaje."""
    start = bench.clock()
    for second in (0, 20, 40, 60):
        late = here(ANA, 1000 + 35 * (second - 10), 2000)
        exact = [take(start + second, 1000 + 35 * second, 2000)] if second in (20, 60) else []
        bench.photo(late, events=exact)
        bench.clock.advance(20)
    body = bench.history(since=start)
    assert path(body) == [(650, 2000), (1700, 2000), (2050, 2000), (3100, 2000)]
    assert body["cuts"] == [0]


def test_a_corpse_draws_nothing(bench: Bench) -> None:
    """Hasta que reaparece, la posición en vivo es la del cuerpo."""
    start = bench.clock()
    bench.photo(events=[connected(start, x=1000, z=1000), died(start + 30, 1200, 1000)])
    for _ in range(12):
        bench.clock.advance(30)
        bench.photo(here(ANA, 1206, 1003))
    bench.photo(events=[spawned(bench.clock(), 9000, 9000)])
    body = bench.history(since=start)
    assert path(body) == [(1000, 1000), (1200, 1000), (9000, 9000)]
    assert len(body["runs"]) == 2


def test_a_long_rest_takes_few_points_and_keeps_the_moment_of_leaving(bench: Bench) -> None:
    t0 = bench.clock() - 3600
    still = [take(t0 + s, 1000 + (s // 10 % 2) * 2, 1000) for s in range(0, 1251, 10)]
    bench.photo(events=[*still, take(t0 + 1260, 1060, 1000), take(t0 + 1270, 1120, 1000)])
    track = bench.history()["track"]
    resting = [t - t0 for t, x, _z in track if x < 1010]
    assert len(resting) <= 7, resting
    assert max(b - a for a, b in itertools.pairwise(resting)) <= 330, "un hueco mayor parecería falta de datos"
    assert resting[-1] == 1250, "sin este punto parecería que se fue andando poco a poco desde el principio"
    assert [t - t0 for t, x, _z in track if x >= 1010] == [1260, 1270]


def live(bench: Bench, rows: list[tuple[str, int, int, int, int]]) -> None:
    conn = audit.connect(bench.central.player_history.db_path)
    conn.executemany("INSERT INTO player_positions (server_id, steam64, at, x, z) VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def test_a_month_of_route_fits_in_one_answer(bench: Bench) -> None:
    """Con 30 días elegidos se dibuja la forma del recorrido, no cada paso; al elegir un día, sale entero."""
    now = int(bench.clock())
    begin, rng, x, z, rows = now - 29 * 86400, random.Random(7), 7000.0, 7000.0, []
    for day in range(29):
        for n in range(700):
            x = min(15000.0, max(100.0, x + rng.uniform(-90, 90)))
            z = min(15000.0, max(100.0, z + rng.uniform(-90, 90)))
            rows.append(("nexo-1", int(ANA), begin + day * 86400 + n * 30, round(x), round(z)))
    live(bench, rows)
    body = bench.history(since=begin)
    track = body["track"]
    assert 500 < len(track) <= 4000
    assert track[0][0] == rows[0][2] and track[-1][0] == rows[-1][2]
    times = [t for t, *_ in track]
    assert times == sorted(set(times))
    assert {tuple(point) for point in track} <= {row[2:] for row in rows}, "resumir no es inventar"
    one = bench.history(since=begin, until=begin + 86399)
    assert len(one["track"]) > 600


def test_a_month_of_short_steps_fits_too(bench: Bench) -> None:
    """De 9 en 9 m, doblar la distancia una vez no quita puntos: hay que seguir doblando."""
    begin = int(bench.clock()) - 29 * 86400
    live(bench, [("nexo-1", int(ANA), begin + day * 86400 + n * 30, 3000 + 9 * n, 500 + 400 * day) for day in range(29) for n in range(700)])
    body = bench.history(since=begin)
    assert 500 < len(body["track"]) <= 4000
    assert {z for _t, _x, z in body["track"]} == {500 + 400 * day for day in range(29)}, "todos los días siguen en la ruta"


# -- runs: de que nace a que muere -------------------------------------------


def test_a_run_goes_from_birth_to_death(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        here(ANA, 9500, 9000),
        events=[
            connected(t0, x=1000, z=1000),
            killed(t0 + 60, BERTO, ANA, by=(1200, 1000)),
            killed(t0 + 100, ANA, BERTO, at=(1300, 1000)),
            spawned(t0 + 120, 9000, 9000),
            take(t0 + 220, 9400, 9000),
        ],
    )
    body = bench.history()
    now, old = body["runs"]
    assert (old["start"], old["end"], old["open"], old["born"]) == (t0, t0 + 100, False, False)
    assert (old["kills"], old["deaths"], old["meters"], old["played"]) == (1, 1, 300, 100)
    assert old["death"]["t"] == t0 + 100 and old["death"]["text"] == 'asesinado por el jugador "Berto" con AKM a 45.2 m'
    assert old["death"]["other"] == {"steam64": BERTO, "name": "Berto"}
    assert (now["start"], now["end"], now["open"], now["born"]) == (t0 + 120, None, True, True)
    assert (now["kills"], now["deaths"], now["death"]) == (0, 0, None)
    # Cada una se pide con su ventana, y entre las dos no falta ni sobra nada.
    assert (old["since"], now["until"]) == (t0, bench.clock())
    assert old["until"] < now["since"] == t0 + 120


def test_without_birth_lines_a_run_starts_after_the_death(bench: Bench) -> None:
    """Sin StorageLogger nadie escribe que ha reaparecido: lo dice lo primero que hace lejos del cuerpo."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            listed(t0 + 90, 1200, 1000),  # el cuerpo
            listed(t0 + 390, 9000, 9000),
            disconnected(t0 + 600, x=9300, z=9000),
        ]
    )
    now, old = bench.history()["runs"]
    assert (old["end"], old["until"]) == (t0 + 60, now["since"] - 0.001)
    assert (now["start"], now["born"], now["open"]) == (t0 + 390, True, True)


def test_dying_and_coming_back_through_the_door_is_a_new_run(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            disconnected(t0 + 70, x=1200, z=1000),
            connected(t0 + 3000, x=9000, z=9000),
            spawned(t0 + 3003, 9000, 9000, "new"),
            take(t0 + 3060, 9100, 9000),
        ]
    )
    body = bench.history(since=t0)
    now, old = body["runs"]
    assert (now["start"], now["born"]) == (t0 + 3000, True), "empieza al entrar, no 3 segundos después"
    asked = bench.history(since=old["since"], until=old["until"])
    assert kinds(asked) == ["connected", "died", "disconnected"], "la salida tras morir es de la que acabó"
    assert kinds(bench.history(since=now["since"])) == ["connected", "spawn", "take"]


def test_coming_back_alive_is_the_same_run(bench: Bench) -> None:
    t0 = bench.clock() - 90_000
    events = []
    for n in range(6):  # un reinicio del servidor cada 4 h, y el jugador en su sitio
        t = t0 + n * 14_400
        events += [connected(t, x=1000, z=1000), take(t + 60, 1010, 1000), disconnected(t + 600, x=1000, z=1000)]
    bench.photo(events=events)
    body = bench.history()
    assert len(body["sessions"]) == 6 and len(body["runs"]) == 1
    run = body["runs"][0]
    assert (run["start"], run["open"], run["end"], run["played"]) == (t0, True, None, 3600)


def test_a_new_character_without_a_known_death_ends_the_previous_run(bench: Bench) -> None:
    """Murió con el agente parado: no consta la muerte, pero el personaje nuevo no puede ser el mismo."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            disconnected(t0 + 600, x=1500, z=1000),
            connected(t0 + 5000, x=9000, z=9000),
            spawned(t0 + 5002, 9000, 9000, "new"),
        ]
    )
    now, old = bench.history()["runs"]
    assert (old["end"], old["open"], old["death"], old["deaths"]) == (t0 + 600, False, None, 0)
    assert (now["start"], now["born"]) == (t0 + 5000, True)


def test_a_new_character_another_day_starts_at_the_door(bench: Bench) -> None:
    """«is connecting» llega antes que «is connected» y ya es de la run nueva, no lo último de la vieja."""
    t0 = bench.clock() - 90_000
    back, uid = t0 + 80_000, connected(t0)["uid"]
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            *stay(t0 + 60, 540, 1000, 1000),
            disconnected(t0 + 620, x=1000, z=1000),
            log(back, f'Player "Ana" (id={uid}) is connecting'),
            connected(back + 30, x=9000, z=9000),
            spawned(back + 31, 9000, 9000, "new"),
            *stay(back + 60, 540, 9000, 9000),
        ]
    )
    body = bench.history(since=t0)
    now, old = body["runs"]
    assert (now["start"], old["end"]) == (back, t0 + 620)
    assert shape(body)[:2] == [["connected", "stop", "disconnected"], "offline"]
    assert shape(body)[2][:3] == ["connected", "spawn", "stop"] and len(body["steps"]) == 3


@pytest.mark.parametrize("delay", [6, 40])
def test_a_new_character_counts_from_its_line_however_soon(bench: Bench, delay: int) -> None:
    """El juego deja reaparecer a los 5 segundos de morir."""
    t0 = bench.clock() - 9000
    birth = t0 + 60 + delay
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            spawned(birth, 9000, 9000),
            *stay(t0 + 300, 600, 9500, 9000),
        ]
    )
    body = bench.history(since=t0)
    assert [run["start"] for run in body["runs"]] == [birth, t0]
    assert shape(body)[:6] == [["connected"], "move", ["death"], "dead", ["spawn"], "move"]
    assert [birth, 9000, 9000] in body["track"]


def test_a_death_told_in_two_lines_ends_one_run(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            killed(t0 + 60, ANA, BERTO, at=(1200, 1000)),
            died(t0 + 61, 1200, 1000),
            spawned(t0 + 80, 9000, 9000),
        ]
    )
    runs = bench.history()["runs"]
    assert len(runs) == 2 and runs[1]["deaths"] == 1
    assert runs[1]["death"]["text"].startswith("asesinado por")


def test_two_deaths_far_apart_are_two_lives(bench: Bench) -> None:
    """Entre las dos reapareció, aunque nadie lo escribiera."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            killed(t0 + 900, ANA, BERTO, at=(9000, 9000)),
        ]
    )
    body = bench.history(since=t0)
    now, old = body["runs"]
    assert (old["start"], old["end"], old["deaths"]) == (t0, t0 + 60, 1)
    assert (now["start"], now["end"], now["deaths"], now["meters"]) == (t0 + 900, t0 + 900, 1, 0)
    assert shape(body) == [["connected"], "move", ["death"], "dead", ["seen", "death"]]


def test_the_second_line_of_a_death_starts_nothing(bench: Bench) -> None:
    """Dos muertes casi seguidas y contadas en dos líneas cada una: la cuarta línea no es un personaje nuevo."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            killed(t0 + 60, ANA, BERTO, at=(1200, 1000)),
            died(t0 + 60, 1200, 1000),
            killed(t0 + 68, ANA, BERTO, at=(9000, 9000)),
            died(t0 + 72, 9000, 9000),
        ]
    )
    (run,) = bench.history()["runs"]
    assert (run["start"], run["end"], run["deaths"]) == (t0, t0 + 60, 1)


def test_a_birth_guessed_and_then_told_is_one_run(bench: Bench) -> None:
    """Lo primero tras morir llega antes que la línea de personaje nuevo: es el mismo."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            take(t0 + 80, 9000, 9000),
            spawned(t0 + 90, 9000, 9000),
            take(t0 + 200, 9200, 9000),
        ]
    )
    now, old = bench.history()["runs"]
    assert (now["start"], now["born"]) == (t0 + 80, True)
    assert old["end"] == t0 + 60


@pytest.mark.parametrize("lines", [1, 2])
def test_dying_twice_in_seconds_is_two_lives(bench: Bench, lines: int) -> None:
    """Reaparece a los 6 segundos y la matan al momento: cada muerte es de su vida, y quien la mató, también."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            spawned(t0 + 66, 9000, 9000),
            *[killed(t0 + 68, ANA, BERTO, at=(9000, 9000)), died(t0 + 68, 9000, 9000)][:lines],
        ]
    )
    now, old = bench.history()["runs"]
    assert (old["end"], old["deaths"]) == (t0 + 60, 1) and "other" not in old["death"]
    assert (now["start"], now["end"], now["deaths"]) == (t0 + 66, t0 + 68, 1)
    assert now["death"]["other"]["name"] == "Berto"


def test_two_new_characters_in_a_row_are_two_lives(bench: Bench) -> None:
    """Reaparecer sin estar muerto, para salir en otro sitio, no deja ninguna línea de muerte."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            spawned(t0 + 2, 1000, 1000, "new"),
            take(t0 + 40, 1400, 1000),
            killed(t0 + 80, BERTO, ANA, by=(1800, 1000)),
            spawned(t0 + 150, 9000, 9000),
            take(t0 + 200, 9300, 9000),
        ]
    )
    body = bench.history(since=t0)
    now, old = body["runs"]
    assert (old["start"], old["open"], old["deaths"], old["kills"], old["meters"]) == (t0, False, 0, 1, 800)
    assert (now["start"], now["born"], now["kills"], now["meters"]) == (t0 + 150, True, 0, 300)
    assert old["end"] == pytest.approx(t0 + 150, abs=0.01) and "offline" not in shape(body), "reaparecer no es irse"


def test_being_born_twice_in_the_same_place_is_two_lives(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            spawned(t0 + 2, 1000, 1000, "new"),
            spawned(t0 + 60, 1010, 1000),
            take(t0 + 90, 1100, 1000),
        ]
    )
    assert [(run["start"], run["born"]) for run in bench.history()["runs"]] == [(t0 + 60, True), (t0, True)]


@pytest.mark.parametrize("busy", [True, False])
def test_respawning_right_after_coming_in_does_not_take_what_was_before(bench: Bench, busy: bool) -> None:
    """Entra, ve dónde está y reaparece antes de 3 minutos: ese rato es del personaje de siempre."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            disconnected(t0 + 600, x=1000, z=1000),
            connected(t0 + 4000, x=1000, z=1000),
            *[take(t0 + 4030, 1300, 1000)][:busy],
            spawned(t0 + 4120, 9000, 9000),
            take(t0 + 4200, 9200, 9000),
        ]
    )
    now, old = bench.history()["runs"]
    assert (old["meters"], old["sessions"], old["played"]) == (300 if busy else 0, 2, 720)
    assert (now["start"], now["meters"]) == (t0 + 4120, 200)
    assert old["end"] == pytest.approx(t0 + 4120, abs=0.01)


def test_a_second_death_whose_first_line_does_not_say_where(bench: Bench) -> None:
    """La otra línea de esa muerte sí lo dice, y está a 11 km del cuerpo: es de otra vida."""
    t0 = bench.clock() - 9000
    uid = connected(t0)["uid"]
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            died(t0 + 60, 1200, 1000),
            log(t0 + 900, f'Player "Ana" (DEAD) (id={uid}) died. Stats> Water: 0'),
            killed(t0 + 901, ANA, BERTO, at=(9000, 9000)),
        ]
    )
    assert [(run["start"], run["deaths"]) for run in bench.history()["runs"]] == [(t0 + 900, 1), (t0, 1)]


def test_dying_and_coming_back_in_the_same_second(bench: Bench) -> None:
    """Se desconecta, matan al cuerpo y vuelve a entrar, todo a la misma hora: la muerte es de la vida que acaba."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            killed(t0 + 60, ANA, BERTO, at=(1200, 1000)),
            connected(t0 + 60, x=9000, z=9000),
            died(t0 + 61, 1200, 1000),
            spawned(t0 + 90, 9000, 9000),
            take(t0 + 120, 9100, 9000),
        ]
    )
    body = bench.history(since=t0)
    check_partition(body)
    now, old = body["runs"]
    assert (old["end"], old["deaths"], now["deaths"], now["open"]) == (t0 + 60, 1, 0, True)
    whole = bench.history(since=old["since"], until=old["until"])
    assert kinds(whole) == ["connected", "killed", "connected", "died"]
    assert places(whole)[-1]["tags"] == ["death"] and places(whole)[-1]["pos"] == [1200, 1000]
    assert (1200, 1000) not in path(bench.history(since=now["since"])), "el cuerpo ya no es suyo"


def test_dying_and_being_born_in_the_same_second(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            *stay(t0 + 30, 540, 1200, 1000),
            died(t0 + 600, 1200, 1000),
            spawned(t0 + 600, 9000, 9000),
            take(t0 + 700, 9100, 9000),
        ]
    )
    now, old = bench.history()["runs"]
    assert (old["end"], old["deaths"]) == (t0 + 600, 1)
    assert (round(now["start"]), now["born"], now["open"], now["deaths"]) == (t0 + 600, True, True, 0)


def test_the_first_thing_known_can_be_a_death(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(events=[died(t0, 1200, 1000), spawned(t0 + 20, 9000, 9000)])
    now, old = bench.history()["runs"]
    assert (old["start"], old["end"], old["born"], old["played"]) == (t0, t0, False, 0)
    assert now["start"] == t0 + 20


# -- días --------------------------------------------------------------------


def test_days_follow_the_clock_of_who_is_looking(bench: Bench) -> None:
    """De 22:00 a 00:30 UTC: en Madrid son dos días, y en Nueva York, una tarde."""
    now = bench.clock()  # 15-01-2027, 08:00 UTC
    t0 = now - 10 * 3600
    bench.photo(events=[connected(t0, x=1000, z=1000), take(t0 + 60, 1100, 1000), disconnected(t0 + 9000, x=1100, z=1000)])
    madrid = bench.history(tz="Europe/Madrid")
    assert madrid["tz"] == "Europe/Madrid"
    assert [(day["day"], day["played"], day["events"], day["open"]) for day in madrid["days"]] == [
        ("2027-01-15", 5400, 1, True),
        ("2027-01-14", 3600, 2, False),
    ]
    today, yesterday = madrid["days"]
    assert (today["since"], today["until"]) == (now - 9 * 3600, now)
    assert yesterday["until"] == today["since"] - 0.001
    assert (yesterday["start"], today["end"]) == (t0, t0 + 9000)
    york = bench.history(tz="America/New_York")["days"]
    assert [(day["day"], day["played"]) for day in york] == [("2027-01-14", 9000)]


def test_what_happens_at_midnight_sharp_is_of_the_new_day(bench: Bench) -> None:
    midnight = bench.clock() // 86400 * 86400
    bench.photo(
        events=[
            connected(midnight - 600, x=1000, z=1000),
            take(midnight - 300, 2000, 1000),
            killed(midnight, ANA, BERTO, at=(3000, 1000)),
        ]
    )
    body = bench.history(last="run")
    assert [(row["events"], row["deaths"]) for row in body["days"]] == [(1, 1), (2, 0)]


def test_midnight_does_not_stop_anybody(bench: Bench) -> None:
    """Sin parar de andar y con una posición cada muchos minutos: ni un día ni un rato suelto inventan una parada."""
    midnight = bench.clock() // 86400 * 86400
    bench.photo(
        source="rcon",
        events=[
            connected(midnight - 300, x=1000, z=1000),
            listed(midnight - 240, 1300, 1000),
            listed(midnight + 240, 3700, 1000),
            disconnected(midnight + 420, x=4600, z=1000),
        ],
    )
    body = bench.history(last="run")
    assert shape(body) == [["connected"], "move", ["disconnected"]] and body["runs"][0]["meters"] == 3600
    assert [row["meters"] for row in body["days"]] == [3300, 300], "entre los dos días, lo que anduvo en la run"
    today, yesterday = body["days"]
    assert shape(bench.history(since=yesterday["since"], until=yesterday["until"])) == [["connected"], "move", ["continues"]]
    assert shape(bench.history(since=today["since"], until=today["until"])) == [["inside"], "move", ["disconnected"]]
    near = bench.history(since=midnight - 180, until=midnight + 300)
    assert shape(near) == [["inside"], "move", ["continues"]] and moves(near)[0]["meters"] == 2400


def test_a_stop_across_midnight_is_a_stop_on_both_days(bench: Bench) -> None:
    """El primer día solo tiene una posición de esa parada; la siguiente ya es del segundo."""
    midnight = bench.clock() // 86400 * 86400
    bench.photo(
        source="rcon",
        events=[
            connected(midnight - 500, x=1000, z=1000),
            listed(midnight - 240, 2000, 1000),
            listed(midnight + 60, 2010, 1000),
            listed(midnight + 360, 2005, 1000),
            disconnected(midnight + 600, x=3000, z=1000),
        ],
    )
    today, yesterday = (
        bench.history(since=row["since"], until=row["until"]) for row in bench.history(last="day")["days"]
    )
    assert shape(yesterday) == [["connected"], "move", ["stop", "continues"]]
    assert shape(today) == [["inside", "stop"], "move", ["disconnected"]]
    assert places(yesterday)[-1]["pos"] == places(today)[0]["pos"]


def test_the_day_the_clock_changes_has_25_hours(tmp_path: Path) -> None:
    zone = ZoneInfo("Europe/Madrid")
    noon = dt.datetime(2026, 10, 25, 12, tzinfo=zone).timestamp()
    clock = Clock(noon + 86400)
    with central_client(make_central_config(tmp_path), principal("map.view"), clock=clock) as client:
        bench = Bench(client, None, clock)
        bench.photo(events=[connected(noon, x=1000, z=1000), disconnected(noon + 60, x=1000, z=1000)])
        (day,) = bench.history(tz="Europe/Madrid")["days"]
    assert day["day"] == "2026-10-25"
    assert day["until"] - day["since"] == pytest.approx(25 * 3600, abs=0.01)


@pytest.mark.parametrize("params", [{}, {"tz": "Marte/Olympus"}, {"tz": "../../etc/passwd"}, {"tz": ""}])
def test_without_a_known_zone_days_are_utc(bench: Bench, params: dict[str, str]) -> None:
    t0 = bench.clock() - 7200
    bench.photo(events=[connected(t0), disconnected(t0 + 60)])
    body = bench.history(**params)
    assert body["tz"] == "UTC" and [day["day"] for day in body["days"]] == ["2027-01-15"]


def test_a_day_without_playing_is_not_a_day(bench: Bench) -> None:
    """Un cambio de grupo mientras está fuera no hace que ese día jugase."""
    t0 = bench.clock()
    bench.photo(events=[connected(t0), disconnected(t0 + 60)])
    bench.clock.advance(2 * 86400)
    bench.photo(groups=[group_row([member(1, "Ana"), member(2, "Berto")])])
    bench.clock.advance(60)
    bench.photo(groups=[group_row([member(2, "Berto")])])
    body = bench.history()
    assert [day["day"] for day in body["days"]] == ["2027-01-15"]


def test_the_last_day_and_the_last_run_can_be_asked_for(bench: Bench) -> None:
    now = bench.clock()
    old, new = now - 2 * 86400, now - 7200
    bench.photo(
        events=[
            connected(old),
            disconnected(old + 60),
            connected(new, x=1000, z=1000),
            died(new + 60, 1200, 1000),
            spawned(new + 80, 9000, 9000),
            take(new + 120, 9100, 9000),
        ]
    )
    day = bench.history(last="day", tz="Europe/Madrid")
    assert kinds(day) == ["connected", "died", "spawn", "take"]
    assert (day["since"], day["until"]) == (day["days"][0]["since"], day["days"][0]["until"])
    run = bench.history(last="run")
    assert kinds(run) == ["spawn", "take"]
    assert (run["since"], run["until"]) == (run["runs"][0]["since"], run["runs"][0]["until"])
    # Lo de siempre: sin decir nada, la última sesión.
    assert bench.history()["since"] == bench.history(last="session")["since"] == new


@pytest.mark.parametrize("params", [{"last": "semana"}, {"last": "day", "since": 1}, {"last": "run", "until": 5}])
def test_a_wrong_last_is_400(bench: Bench, params: dict[str, Any]) -> None:
    response = bench.get(**params)
    assert response.status_code == 400 and response.json()["ok"] is False and response.json()["error"]


def test_nobody_has_seen_the_player(bench: Bench) -> None:
    bench.photo()
    for last in ("session", "day", "run"):
        body = bench.history(last=last)
        assert (body["days"], body["runs"], body["steps"], body["cuts"], body["guesses"]) == ([], [], [], [], [])
        assert (body["since"], body["until"]) == (None, None)


# -- pasos: lo que hizo, en orden --------------------------------------------


def a_morning(t0: float) -> list[dict[str, Any]]:
    """Veinte minutos en su base, 12 en otro sitio, una baja por el camino, muere, reaparece y se va."""
    return [
        connected(t0, x=4500, z=8200),
        *stay(t0 + 60, 1140, 4500, 8200),
        *walk(t0 + 1200, (4510, 8200), (5710, 8200)),
        *stay(t0 + 1500, 720, 5710, 8200),
        *walk(t0 + 2220, (5710, 8200), (5710, 9000)),
        killed(t0 + 2420, BERTO, ANA, at=(5710, 9045), by=(5710, 9000)),
        *walk(t0 + 2420, (5710, 9000), (6310, 9000)),
        died(t0 + 2570, 6310, 9000),
        spawned(t0 + 2590, 12000, 3000),
        *walk(t0 + 2590, (12000, 3000), (12000, 4800), speed=3.0),
        disconnected(t0 + 3190, x=12000, z=4800),
    ]


def test_a_morning_told_in_steps(bench: Bench) -> None:
    t0 = bench.clock() - 4000
    bench.photo(events=a_morning(t0), groups=[group_row([member(1, "Ana")])])
    body = bench.history(last="day")
    assert shape(body) == [
        ["connected", "stop"],
        "move",
        ["stop"],
        "move",
        ["kill"],
        "move",
        ["death"],
        "dead",
        ["spawn"],
        "move",
        ["disconnected"],
    ]
    home, camp, kill, death, birth, end = places(body)
    assert [step["n"] for step in places(body)] == [1, 2, 3, 4, 5, 6]
    assert (home["since"], home["until"]) == (t0, t0 + 1200)
    assert (camp["since"], camp["until"]) == (t0 + 1500, t0 + 2220)
    assert kill["since"] == kill["until"] == t0 + 2420 and kill["kills"] == 1
    assert (death["since"], birth["since"], end["since"]) == (t0 + 2570, t0 + 2590, t0 + 3190)
    assert kill["pos"] == [5710, 9000] and death["pos"] == [6310, 9000] and end["pos"] == [12000, 4800]
    assert home["base"] == {"id": GROUP, "name": "Los Lobos", "own": True}
    assert [step["base"] for step in places(body)[1:]] == [None] * 5
    assert home["counts"] == {"connection": 1, "item": 20} and home["events"] == 21
    assert [step["meters"] for step in moves(body)] == [1200, 800, 600, 1800]
    assert [(step["guessed"], step["jumps"]) for step in moves(body)] == [(0, 0)] * 4
    assert body["days"][0]["meters"] == 4400, "el día suma lo mismo que sus caminos"
    assert [run["meters"] for run in body["runs"]] == [1800, 2600]
    assert body["stop_seconds"] == 180


def check_partition(body: dict[str, Any]) -> None:
    """Los pasos van en orden, no se pisan y entre todos tienen cada evento una sola vez."""
    steps, events = body["steps"], body["events"]
    assert not body["truncated"]
    for step in steps:
        assert step["since"] <= step["until"]
        mine = [event for event in events if step["since"] <= event["t"] <= step["until"]]
        counts: dict[str, int] = {}
        for event in mine:
            counts[event["category"]] = counts.get(event["category"], 0) + 1
        assert step["counts"] == counts and step["events"] == len(mine), step
    for before, after in itertools.pairwise(steps):
        assert before["until"] < after["since"]
        assert "place" in (before["kind"], after["kind"]), "entre dos sitios hay como mucho un camino"
    assert sum(step["events"] for step in steps) == len(events)
    numbered = [step for step in steps if step["kind"] == "place"]
    assert [step["n"] for step in numbered] == list(range(1, len(numbered) + 1))
    assert body["cuts"][:1] == ([0] if body["track"] else [])
    assert not set(body["cuts"]) & set(body["guesses"])
    for index in (*body["cuts"], *body["guesses"]):
        assert 0 <= index < len(body["track"])
    assert [t for t, *_ in body["track"]] == sorted({t for t, *_ in body["track"]})


@pytest.mark.parametrize("seed", range(12))
def test_every_event_is_in_one_step_and_only_one(bench: Bench, seed: int) -> None:
    """Días al azar, con muertes, reconexiones, huecos, saltos y líneas a la misma hora."""
    rng = random.Random(seed)
    now = bench.clock()
    t, events = now - 5 * 86400, []
    for _ in range(rng.randint(3, 9)):
        x, z = rng.uniform(500, 14000), rng.uniform(500, 14000)
        if rng.random() < 0.9:
            events.append(connected(t, x=x, z=z))
        if rng.random() < 0.4:
            events.append(spawned(t + rng.choice([0, 2]), x, z, "new"))
        for _ in range(rng.randint(0, 60)):
            t += rng.choice([0, 1, 5, 30, 60, 400])
            if rng.random() < 0.6:
                x, z = x + rng.uniform(-150, 150), z + rng.uniform(-150, 150)
            if rng.random() < 0.01:
                x, z = rng.uniform(500, 14000), rng.uniform(500, 14000)
            x, z = min(15300, max(10, x)), min(15300, max(10, z))
            dice = rng.random()
            if dice < 0.03:
                events.append(died(t, x, z))
                if rng.random() < 0.7:
                    t += rng.choice([1, 15, 200])
                    x, z = rng.uniform(500, 14000), rng.uniform(500, 14000)
                    events.append(spawned(t, x, z))
            elif dice < 0.06:
                events.append(killed(t, BERTO, ANA, by=(x, z)))
            elif dice < 0.12:
                events.append(listed(t, x, z))
            else:
                events.append(take(t, x, z))
        t += 1
        if rng.random() < 0.8:
            events.append(disconnected(t, x=x, z=z))
        t += rng.choice([30, 120, 3600, 40_000])
    assert t < now
    for start in range(0, len(events), 100):
        bench.photo(events=events[start : start + 100])
    whole = bench.history(since=now - 6 * 86400, tz="Europe/Madrid")
    check_partition(whole)
    total = len(whole["events"])
    for rows in (whole["days"], whole["runs"]):
        seen = 0
        for row in rows:
            body = bench.history(since=row["since"], until=row["until"], tz="Europe/Madrid")
            check_partition(body)
            assert row["events"] == len(body["events"])
            assert row["meters"] == pytest.approx(sum(s["meters"] for s in moves(body)), abs=len(body["steps"]) + 1)
            seen += row["events"]
        assert seen == total, "ni un evento perdido entre dos días o dos runs"
        assert [row["since"] for row in rows] == sorted((row["since"] for row in rows), reverse=True)


def test_a_quick_reconnection_does_not_break_a_stop(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            *stay(t0 + 60, 540, 1000, 1000),
            disconnected(t0 + 601, x=1000, z=1000),
            connected(t0 + 760, x=1000, z=1000),
            *stay(t0 + 780, 600, 1000, 1000),
            disconnected(t0 + 1400, x=1000, z=1000),
        ]
    )
    body = bench.history(last="day")
    assert shape(body) == [["connected", "stop", "disconnected"]]
    assert (body["steps"][0]["since"], body["steps"][0]["until"]) == (t0, t0 + 1400)
    assert body["days"][0]["played"] == 601 + 640


def test_a_few_steps_out_and_back_do_not_break_a_stop(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[*stay(t0, 300, 4500, 8200), take(t0 + 330, 4610, 8200), *stay(t0 + 360, 300, 4500, 8200)]
    )
    (step,) = bench.history(last="day")["steps"]
    assert step["until"] - step["since"] == 660


def test_a_trip_during_a_stop_is_told(bench: Bench) -> None:
    """Aparece a 8 km, mata y vuelve a su base en 20 segundos: es justo lo que hay que ver."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=4500, z=8200),
            *stay(t0, 300, 4500, 8200),
            killed(t0 + 310, BERTO, ANA, at=(13000, 8200), by=(12980, 8200)),
            *stay(t0 + 320, 300, 4500, 8200),
            disconnected(t0 + 620, x=4500, z=8200),
        ]
    )
    body = bench.history(last="day")
    assert shape(body) == [["connected", "stop"], "move", ["kill"], "move", ["stop", "disconnected"]]
    assert [step["jumps"] for step in moves(body)] == [1, 1]
    assert [step["place"] for step in places(body)] == [1, 2, 1]


def test_the_lines_around_the_door_belong_to_that_time(bench: Bench) -> None:
    """«is connecting» llega medio minuto antes de entrar, y alguna línea de objeto, justo después de salir."""
    t0 = bench.clock() - 30_000
    events = []
    for t in (t0, t0 + 18_000):
        name = connected(t)["name"]
        uid = connected(t)["uid"]
        events += [
            log(t - 35, f'Player "{name}" (id={uid}) is connecting'),
            connected(t, x=1000, z=1000),
            *stay(t + 60, 540, 1000, 1000),
            disconnected(t + 620, x=1000, z=1000),
            take(t + 622, 1000, 1000),
        ]
    bench.photo(events=events)
    body = bench.history(since=t0 - 60)
    assert shape(body) == [
        ["connected", "stop", "disconnected"],
        "offline",
        ["connected", "stop", "disconnected"],
    ]
    first, away, last = body["steps"]
    assert (first["since"], first["until"]) == (t0 - 35, t0 + 622)
    assert (last["since"], last["until"]) == (t0 + 17_965, t0 + 18_622)
    assert away["events"] == 0
    check_partition(body)


def test_walking_in_through_the_door(bench: Bench) -> None:
    """Quien entra y echa a andar: «is connecting» y «is connected» son del mismo paso, y el camino empieza después."""
    t0 = bench.clock() - 30_000
    back, uid = t0 + 18_000, connected(t0)["uid"]
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            *stay(t0 + 60, 540, 1000, 1000),
            disconnected(t0 + 620, x=1000, z=1000),
            log(back, f'Player "Ana" (id={uid}) is connecting'),
            connected(back + 30, x=1000, z=1000),
            *walk(back + 30, (1000, 1000), (3000, 1000)),
            disconnected(back + 530, x=3000, z=1000),
            take(back + 532, 3000, 1000),
        ]
    )
    body = bench.history(since=back)
    assert shape(body) == [["connected"], "move", ["disconnected"]]
    door, way, end = body["steps"]
    assert (door["since"], door["until"], door["events"]) == (back, back + 30, 2)
    assert (way["meters"], end["pos"]) == (2000, [3000, 1000])
    check_partition(body)


def test_the_way_starts_where_the_player_left_off(bench: Bench) -> None:
    """Nadie escribe dónde ha entrado: está donde lo dejó, y lo que anda se cuenta desde allí."""
    t0 = bench.clock() - 30_000
    back, uid = t0 + 18_000, connected(t0)["uid"]
    bench.photo(
        events=[
            *stay(t0, 540, 1000, 1000),
            log(back, f'Player "Ana" (id={uid}) is connecting'),
            *walk(back, (1000, 1000), (3000, 1000)),
            *stay(back + 500, 540, 3000, 1000),
        ]
    )
    door, way, _there = bench.history(since=back)["steps"]
    assert (door["until"], door["pos"], way["meters"]) == (back, [1000, 1000], 2000)


def test_going_away_and_back_before_dying_is_a_way(bench: Bench) -> None:
    """Muere donde estaba, pero antes ha salido y ha vuelto: ese paseo también se cuenta."""
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            *stay(t0, 540, 1000, 1000),
            *walk(t0 + 540, (1000, 1000), (1500, 1000)),
            take(t0 + 665, 1500, 1000),
            *walk(t0 + 665, (1500, 1000), (1000, 1000)),
            died(t0 + 790, 1000, 1000),
        ]
    )
    body = bench.history(last="day")
    assert shape(body) == [["seen", "stop"], "move", ["death"]]
    stop, way, death = body["steps"]
    assert stop["place"] == death["place"] and way["meters"] == 1000


def test_each_session_around_a_restart_has_its_door(bench: Bench) -> None:
    """Un reinicio del servidor no corta la estancia; pedidas por separado, cada sesión entra y sale."""
    t0 = bench.clock() - 9000
    again = t0 + 800
    events = []
    for t in (t0, again):
        events += [connected(t, x=1000, z=1000), *stay(t + 60, 540, 1000, 1000), disconnected(t + 620, x=1000, z=1000)]
    bench.photo(events=events)
    for windows in ({"since": t0}, {"since": t0, "until": t0 + 620}, {"since": again}):
        assert shape(bench.history(**windows)) == [["connected", "stop", "disconnected"]], windows


def test_being_away_is_told_and_coming_back_is_the_same_place(bench: Bench) -> None:
    t0 = bench.clock() - 30_000
    events = []
    for t in (t0, t0 + 18_000):
        events += [connected(t, x=1000, z=1000), *stay(t + 60, 540, 1000, 1000), disconnected(t + 620, x=1000, z=1000)]
        events += [] if t != t0 else [connected(t0 + 9000, x=3000, z=1000), disconnected(t0 + 9030, x=3000, z=1000)]
    bench.photo(events=events)
    body = bench.history(since=t0)
    assert shape(body) == [
        ["connected", "stop", "disconnected"],
        "offline",
        ["connected", "disconnected"],
        "offline",
        ["connected", "stop", "disconnected"],
    ]
    first, quick, last = places(body)
    assert first["place"] == last["place"] != quick["place"]
    away = body["steps"][1]
    assert first["until"] < away["since"] < away["until"] < quick["since"]


def test_leaving_is_not_dying_even_if_that_run_ends_in_death(bench: Bench) -> None:
    """Sale, vuelve y entonces le matan: la primera ausencia es de estar fuera; solo la segunda es de estar muerto."""
    t0 = bench.clock() - 30_000
    back = t0 + 18_000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            spawned(t0 + 20, 1000, 1000, "new"),
            *stay(t0 + 60, 540, 1000, 1000),
            disconnected(t0 + 620, x=1000, z=1000),
            connected(back, x=1000, z=1000),
            *walk(back, (1000, 1000), (3000, 1000)),
            died(back + 500, 3000, 1000),
            spawned(back + 540, 9000, 9000),
            *stay(back + 560, 540, 9000, 9000),
        ]
    )
    body = bench.history(since=t0)
    assert shape(body)[:1] == [["connected", "spawn", "stop", "disconnected"]], "entra y, además, con un personaje nuevo"
    assert [step["why"] for step in body["steps"] if step["kind"] == "away"] == ["offline", "dead"]
    assert [step["why"] for step in bench.history(since=t0, until=back + 500)["steps"] if step["kind"] == "away"] == ["offline"]


@pytest.mark.parametrize(("meters", "near"), [(60, True), (150, False)])
def test_a_stop_by_a_flag_says_whose_base_it_is(bench: Bench, meters: int, near: bool) -> None:
    t0 = bench.clock() - 9000
    bench.photo(events=stay(t0, 600, 4500 + meters, 8200), groups=[group_row([member(2, "Berto")])])
    (step,) = places(bench.history(last="day"))
    assert step["base"] == ({"id": GROUP, "name": "Los Lobos", "own": False} if near else None)


def test_the_base_of_a_leader_is_his_own(bench: Bench) -> None:
    """El líder puede no salir en la lista de miembros."""
    t0 = bench.clock() - 9000
    bench.photo(events=stay(t0, 600, 4500, 8200), groups=[group_row([member(2, "Berto")], leader=1)])
    (step,) = places(bench.history(last="day"))
    assert step["base"]["own"] is True


@pytest.mark.parametrize("flag", [[50.0, 50.0], [0.0, 0.0, 0.0], [None, 300.0, None], [], None])
def test_a_flag_without_a_place_is_no_base(bench: Bench, flag: Any) -> None:
    t0 = bench.clock() - 9000
    group = {**group_row([member(1, "Ana")]), "flag_position": flag}
    bench.photo(events=stay(t0, 600, 50, 50), groups=[group])
    (step,) = places(bench.history(last="day"))
    assert step["base"] is None


def test_a_kill_during_a_stop_stays_in_the_stop(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    events = stay(t0, 900, 1000, 1000)
    events.insert(8, killed(t0 + 430, BERTO, ANA, by=(1010, 1010)))
    bench.photo(events=events)
    (step,) = bench.history(last="day")["steps"]
    assert step["tags"] == ["seen", "stop", "lost"] and step["kills"] == 1


def test_two_kills_in_one_fight_are_one_step(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            *walk(t0, (1000, 1000), (2000, 1000)),
            killed(t0 + 250, BERTO, ANA, by=(2000, 1000)),
            killed(t0 + 290, BERTO, ANA, by=(2020, 1000)),
            *walk(t0 + 290, (2020, 1000), (3020, 1000)),
            disconnected(t0 + 540, x=3020, z=1000),
        ]
    )
    body = bench.history(last="day")
    assert shape(body) == [["connected"], "move", ["kill"], "move", ["disconnected"]]
    fight = places(body)[1]
    assert (fight["since"], fight["until"], fight["kills"]) == (t0 + 250, t0 + 290, 2)


def test_a_death_at_a_stop_is_its_own_step(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(events=[*stay(t0, 900, 1000, 1000), died(t0 + 930, 1010, 1000)])
    body = bench.history(last="day")
    assert shape(body) == [["seen", "stop"], ["death"]]
    stop, death = body["steps"]
    assert stop["place"] == death["place"], "el mismo sitio del mapa"
    assert stop["until"] < death["since"] == t0 + 930


def test_a_long_story_only_numbers_the_long_stops(bench: Bench) -> None:
    """Treinta paradas de 4 minutos y dos de 40: numeradas todas, el mapa no se entiende."""
    t0 = bench.clock() - 40_000
    t, x, events = t0, 1000.0, [connected(t0, x=1000, z=1000)]
    for n in range(32):
        rest = 2400 if n in (10, 20) else 240
        events += stay(t, rest, x, 1000, every=30 if rest == 240 else 120)
        events += walk(t + rest, (x, 1000), (x + 400, 1000))
        t, x = t + rest + 100, x + 400
    events.append(disconnected(t, x=x, z=1000))
    for start in range(0, len(events), 200):
        bench.photo(events=events[start : start + 200])
    body = bench.history(since=t0)
    assert body["stop_seconds"] == 300
    stops = [step for step in places(body) if "stop" in step["tags"]]
    assert [step["until"] - step["since"] for step in stops] == [2400, 2400]
    check_partition(body)
    # De cerca salen todas.
    near = bench.history(since=t0, until=t0 + 3000)
    assert near["stop_seconds"] == 180
    assert len([step for step in places(near) if "stop" in step["tags"]]) >= 8


def test_a_guessed_way_says_so(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            take(t0 + 30, 1100, 1000),
            take(t0 + 630, 3100, 1000),
            disconnected(t0 + 660, x=3200, z=1000),
        ]
    )
    (step,) = moves(bench.history(last="day"))
    assert (step["meters"], step["guessed"], step["jumps"]) == (2200, 2000, 0)


def test_a_jump_is_counted_and_not_walked(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(
        events=[
            connected(t0, x=1000, z=1000),
            take(t0 + 30, 1100, 1000),
            take(t0 + 40, 9000, 9000),
            disconnected(t0 + 70, x=9100, z=9000),
        ]
    )
    (step,) = moves(bench.history(last="day"))
    assert (step["meters"], step["jumps"]) == (200, 1)


def test_a_story_without_any_position(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    uid = connected(t0)["uid"]
    bench.photo(
        events=[
            log(t0, f'Player "Ana" (id={uid}) is connected'),
            log(t0 + 1200, f'Player "Ana" (id={uid}) has been disconnected'),
        ]
    )
    body = bench.history(last="day")
    assert body["track"] == [] and body["track_since"] is None
    (step,) = body["steps"]
    assert step["tags"] == ["connected", "disconnected"] and step["pos"] is None and step["place"] is None
    assert step["events"] == 2


def test_a_window_that_starts_and_ends_halfway(bench: Bench) -> None:
    t0 = bench.clock() - 9000
    bench.photo(events=[connected(t0, x=1000, z=1000), *stay(t0 + 60, 3000, 1000, 1000)])
    body = bench.history(since=t0 + 600, until=t0 + 1200)
    (step,) = body["steps"]
    assert step["tags"] == ["inside", "stop", "continues"]
    assert (step["since"], step["until"]) == (t0 + 600, t0 + 1200)


def test_who_is_playing_right_now(bench: Bench) -> None:
    start = bench.clock()
    bench.photo(here(ANA, 1000, 1000), events=[connected(start, x=1000, z=1000)])
    for _ in range(20):
        bench.clock.advance(30)
        bench.photo(here(ANA, 1000, 1000))
    body = bench.history(last="run")
    (step,) = body["steps"]
    assert step["tags"] == ["connected", "stop", "now"]
    assert (step["since"], step["until"]) == (start, bench.clock())
    assert body["days"][0]["open"] is True and body["runs"][0]["open"] is True


def test_a_game_server_whose_clock_is_ahead(bench: Bench) -> None:
    """El registro lleva la hora del servidor de juego, que puede ir unos segundos por delante de la del panel."""
    now = bench.clock()
    bench.photo(here(ANA, 1000, 1000), events=[connected(now + 5, x=1000, z=1000)])
    body = bench.history()
    assert kinds(body) == ["connected"] and shape(body) == [["connected", "now"]]
    for row in (*body["days"], *body["runs"]):
        assert row["played"] == 0
        assert kinds(bench.history(since=row["since"], until=row["until"])) == ["connected"]


def test_a_new_life_a_few_seconds_ahead_has_no_kills_yet(bench: Bench) -> None:
    now = bench.clock()
    bench.photo(
        here(ANA, 9000, 9000),
        events=[
            connected(now - 60, x=1000, z=1000),
            killed(now + 2, BERTO, ANA, by=(1200, 1000)),
            died(now + 3, 1200, 1000),
            spawned(now + 9, 9000, 9000),
        ],
    )
    assert [run["kills"] for run in bench.history()["runs"]] == [0, 1]


def test_not_knowing_where_somebody_is_is_not_standing_still(bench: Bench) -> None:
    """Sin posiciones en vivo, la última puede ser de hace unos minutos: sigue dentro, pero no consta que esté parado."""
    now = bench.clock()
    bench.photo(
        {**here(ANA, 0, 0), "position": None},
        source="rcon",
        events=[connected(now - 600, x=1000, z=1000), listed(now - 540, 1300, 1000), listed(now - 240, 2800, 1000)],
    )
    body = bench.history()
    assert shape(body) == [["connected"], "move", ["now"]]
    seen = places(body)[-1]
    assert (seen["pos"], seen["since"], seen["until"]) == ([2800, 1000], now - 240, now), "la última vez que se le vio"


def test_what_happens_while_away_is_not_lost(bench: Bench) -> None:
    """Lo echan del grupo mientras duerme: no es de ningún sitio, pero se tiene que poder ver."""
    t0 = bench.clock()
    both, alone = group_row([member(2, "Berto"), member(1, "Ana")]), group_row([member(2, "Berto")])
    bench.photo(groups=[both], events=[connected(t0, x=1000, z=1000), disconnected(t0 + 5, x=1000, z=1000)])
    bench.clock.advance(4000)
    bench.photo(groups=[alone])
    bench.clock.advance(4000)
    bench.photo(groups=[alone], events=[connected(bench.clock() - 60, x=1000, z=1000)])
    body = bench.history(last="day")
    check_partition(body)
    away = next(step for step in body["steps"] if step["kind"] == "away")
    assert away["why"] == "offline" and away["counts"] == {"group": 1}


def test_a_step_can_be_asked_for_alone(bench: Bench) -> None:
    """Con miles de eventos la respuesta los recorta; los de un paso concreto se piden enteros."""
    t0 = bench.clock() - 9000
    first = stay(t0, 1200, 1000, 1000, every=1)
    way = walk(t0 + 1200, (1000, 1000), (2000, 1000))
    second = stay(t0 + 1500, 1200, 2000, 1000, every=1)
    events = [*first, *way, *second]
    for start in range(0, len(events), 500):
        bench.photo(events=events[start : start + 500])
    body = bench.history(last="day")
    assert body["truncated"] is True and len(body["events"]) == 2000
    home = body["steps"][0]
    assert home["events"] == 1201, "cuenta todos, también los que no caben"
    alone = bench.history(since=home["since"], until=home["until"])
    assert len(alone["events"]) == 1201 and alone["truncated"] is False


def test_positions_and_steps_belong_to_their_server(bench: Bench) -> None:
    t0 = bench.clock() - 3600
    bench.photo(events=stay(t0, 600, 1000, 1000))
    bench.photo(server_id="nexo-2", events=[connected(t0, steam(1), x=9000, z=9000)])
    assert path(bench.history(server_id="nexo-2")) == [(9000, 9000)]
    assert len(bench.history(server_id="nexo-2")["steps"]) == 1
