"""Mapa de calor: contar en segundo plano, guardar y contestar (`heat`, `heat_routes`), regla a regla."""

from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sgpanel import audit
from sgpanel.app import create_app
from sgpanel.central import heat, heat_routes
from sgpanel.central.heat_tracks import cell_of
from sgpanel.central.heat_view import VIEWS
from sgpanel.identity import steam64_to_uid

from .central_helpers import central_client, make_central_config, principal
from .heat_helpers import (  # noqa: F401 - `maps` es una fixture
    HOUR,
    NOW,
    SERVER,
    WORLD,
    count,
    hit,
    maps,
    odd_game,
    pickup,
    rows,
    still,
    stint,
    store,
    store_live,
    told,
)
from .history_helpers import ANA, BERTO, EVA, connected, died, disconnected, killed, listed, log, who

DAY = 86400
THIS_HOUR = int(NOW // HOUR)


def dump(maps: heat.HeatMaps) -> dict[tuple[Any, ...], tuple[Any, ...]]:
    return {row[:3]: row[3:] for row in rows(maps, "SELECT server_id, layer, hour, n, who, data FROM heat_hours")}


def forget_events(maps: heat.HeatMaps) -> None:
    conn = audit.connect(maps.db_path)
    conn.execute("DELETE FROM server_events")
    conn.commit()
    conn.close()


# -- contar por tandas ----------------------------------------------------------------------


def test_it_counts_from_the_newest_day_back_whoever_it_belongs_to(maps: heat.HeatMaps) -> None:
    store(maps, *still(NOW - 3 * DAY, 300, 5000, 5000))
    store(maps, *still(NOW - 600, 300, 5000, 5000), *still(NOW - 1.5 * DAY, 300, 5000, 5000), server="nexo-2")
    order = []
    while maps.step():
        done = rows(maps, "SELECT server_id, max(hour), min(hour) FROM heat_done GROUP BY server_id ORDER BY server_id")
        order.append({server: (THIS_HOUR - new, THIS_HOUR - old) for server, new, old in done})
    # Las tres últimas horas se cuentan, pero aún no se dan por cerradas.
    assert order == [
        {"nexo-2": (3, 23)},
        {"nexo-1": (3, 23), "nexo-2": (3, 23)},
        {"nexo-1": (3, 47), "nexo-2": (3, 23)},
        {"nexo-1": (3, 47), "nexo-2": (3, 36)},
        {"nexo-1": (3, 71), "nexo-2": (3, 36)},
        {"nexo-1": (3, 72), "nexo-2": (3, 36)},
    ]


@pytest.mark.parametrize("seed", [0, 1, 11, 12])
def test_whatever_the_batches_and_the_restarts_it_counts_the_same(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    lines, live = odd_game(seed, NOW - 3 * DAY, NOW)
    counted = []
    for batch, restarts in ((24, False), (3, True), (11, True)):
        monkeypatch.setattr(heat, "BATCH", batch)
        one = create_app(make_central_config(tmp_path / str(batch))).state.central.heat
        store(one, *lines)
        for steam, spots in live.items():
            store_live(one, *spots, steam64=steam)
        working = True
        while working:
            if restarts:
                one = heat.HeatMaps(one.db_path, one.spec, one.store)
            one._clock, one.world_size = (lambda: NOW), (lambda _server: WORLD)
            working = one.step()
            if restarts and working:  # Quien arranca de nuevo vuelve a contar las horas abiertas: que no sea lo único que haga.
                while one.step():
                    pass
                working = False
        counted.append(dump(one))
    assert len(counted[0]) > 200 and counted[0] == counted[1] == counted[2]


def test_what_a_restart_leaves_half_done_goes_on(maps: heat.HeatMaps) -> None:
    store(maps, *stint(NOW - 2 * DAY, 300, 5000, 5000), *stint(NOW - 600, 300, 5000, 5000))
    assert maps.step()
    again = heat.HeatMaps(maps.db_path, maps.spec, maps.store, clock=lambda: NOW)
    again.world_size = maps.world_size
    assert told(again, days=7)["summary"]["seconds"] == 300
    count(again)
    assert told(again, days=7)["summary"]["seconds"] == 600


def test_the_last_three_hours_are_counted_again_every_five_minutes(maps: heat.HeatMaps) -> None:
    now = [NOW]
    maps._clock = lambda: now[0]
    store(maps, connected(NOW - 300, x=5000, z=5000), listed(NOW - 240, 5000, 5000), disconnected(NOW - 180, x=5000, z=5000))
    count(maps)
    assert told(maps)["summary"]["seconds"] == 120 and told(maps)["counted_at"] == NOW
    store(maps, connected(NOW + 10, x=5000, z=5000), disconnected(NOW + 70, x=5000, z=5000))
    now[0] += 299
    assert not maps.step() and told(maps)["summary"]["seconds"] == 120
    now[0] += 1
    assert maps.step() and told(maps)["summary"]["seconds"] == 180 and told(maps)["counted_at"] == NOW + 300


def test_a_late_line_counts_again_every_hour_that_reads_it(maps: heat.HeatMaps) -> None:
    """El viaje acaba dos horas después de la línea que llega tarde: también hay que contar esa hora."""
    start = NOW - 12 * HOUR
    store(maps, *still(start + 2 * HOUR + 360, 240, 4000, 2000))
    count(maps)
    store(maps, *still(start + 1740, 300, 2000, 2000))
    count(maps)
    assert told(maps, "paths")["picture"]["trips"] == 1


@pytest.mark.parametrize("back", [2, 9])
def test_a_late_line_also_changes_the_hour_before(maps: heat.HeatMaps, back: int) -> None:
    """Dice dónde estaba el rato de antes, que cae en otra hora. Con dos horas, esa ya está cerrada y la suya no."""
    start = NOW - back * HOUR
    store(maps, {**connected(start - 120), "pos": None})
    count(maps)
    assert told(maps)["summary"]["seconds"] == 0
    store(maps, listed(start, 5000, 5000), disconnected(start + 60, x=5000, z=5000))
    maps._clock = lambda: NOW + 300
    count(maps)
    assert told(maps)["summary"]["seconds"] == 180


def test_the_list_of_a_corpse_does_not_hide_that_he_died(maps: heat.HeatMaps, monkeypatch: pytest.MonkeyPatch) -> None:
    """Muere, se queda media hora mirando y se va. Al volver nace otro, se cuente en una tanda o en muchas."""
    dead = NOW - 20 * HOUR
    corpse = [log(dead + 300 * n, who(ANA, 5000, 6000, dead=True), known=False) for n in range(1, 7)]
    store(maps, killed(dead, ANA, BERTO), died(dead, 5000, 6000), *corpse, disconnected(dead + 1900, x=5000, z=6000))
    store(maps, connected(NOW - 9 * HOUR, x=9000, z=2000), *still(NOW - 9 * HOUR + 60, 2400, 9000, 2000))
    monkeypatch.setattr(heat, "BATCH", 5)
    count(maps)
    assert told(maps, "spawns")["picture"]["births"] == 1


def test_nobody_is_there_later_than_now(maps: heat.HeatMaps) -> None:
    store(maps, connected(NOW - 60, x=5000, z=5000), listed(NOW - 30, 5000, 5000))
    count(maps)
    assert told(maps)["summary"]["seconds"] == 60


# -- quién es quién ------------------------------------------------------------------------------


def test_the_log_and_the_live_positions_are_of_the_same_person(maps: heat.HeatMaps) -> None:
    store(maps, connected(NOW - 600, x=5000, z=5000), disconnected(NOW - 300, x=5000, z=5000), *still(NOW - 600, 240, 9000, 9000, BERTO))
    store_live(maps, *((NOW - 600 + 30 * n, 5000, 5000) for n in range(10)))
    store_live(maps, *((NOW - 600 + 30 * n, 12000, 5000) for n in range(10)), steam64=EVA)
    count(maps)
    body = told(maps)
    assert body["summary"]["players"] == 3 and [place["players"] for place in body["picture"]["places"]] == [1, 1, 1]


def test_two_servers_with_the_same_people_do_not_mix(maps: heat.HeatMaps) -> None:
    for server, x, seconds in (("nexo-1", 5000, 300), ("nexo-2", 9000, 600)):
        store(maps, *stint(NOW - 1000, seconds, x, 5000), pickup(NOW - 990, x, 5000), server=server)
        store_live(maps, (NOW - 970, x, 5000), server=server)
    store(maps, died(NOW - 100, 9000, 5000), server="nexo-2")
    count(maps)
    for server, x, seconds, deaths in (("nexo-1", 5000, 300, 0), ("nexo-2", 9000, 600, 1)):
        body = told(maps, server=server)
        assert (body["summary"]["seconds"] // 60, body["summary"]["deaths"]) == (seconds // 60, deaths)
        assert [abs(place["x"] - x) < 300 for place in body["picture"]["places"]] == [True]
        assert len(told(maps, "loot", server=server)["picture"]["places"]) == 1


def test_the_same_line_twice_counts_once(maps: heat.HeatMaps) -> None:
    """El agente repite lo último al volver a conectar, con otro cursor."""
    lines = [pickup(NOW - 600, 5000, 5000), hit(NOW - 500, 5000, 5000)]
    store(maps, *lines, *lines)
    count(maps)
    assert told(maps, "loot")["picture"]["places"][0]["objects"] == 1 and told(maps, "fights")["picture"]["places"][0]["hits"] == 1


def test_unknown_is_nobody(maps: heat.HeatMaps) -> None:
    line = 'Player "Quien sea" (id=Unknown pos=<{}.0, 2000.0, 10.0>)'
    store(maps, *(log(NOW - 600 + n, line.format(2000 + n), known=False) for n in range(0, 300, 30)), *still(NOW - 600, 300, 5000, 5000))
    count(maps)
    assert (told(maps)["summary"]["players"], told(maps)["summary"]["seconds"]) == (1, 450)


def test_a_mortal_blow_without_its_killed_by(maps: heat.HeatMaps) -> None:
    """De «hit by Player … (DEAD)» y «died», el agente manda una línea: «murió por el jugador "Ana" con AKM a 40 m»."""
    line = {**died(NOW - 600, 4000, 4000, BERTO), "text": 'murió por el jugador "Ana" con AKM a 40 m'}
    alone = {**died(NOW - 300, 4000, 4000, EVA), "text": 'murió por el jugador "Eva" con M67'}  # La suya.
    store(maps, line, alone, died(NOW - 200, 4000, 4000, ANA))
    count(maps)
    body = told(maps, "fights")
    assert (body["summary"]["deaths"], body["summary"]["killed"], body["summary"]["meters"]) == (3, 1, 40)
    assert body["picture"]["kills"] == [{"t": NOW - 600, "x": 4000, "z": 4000, "from": None, "meters": 40}]


def test_one_odd_player_does_not_stop_the_rest(maps: heat.HeatMaps, monkeypatch: pytest.MonkeyPatch) -> None:
    class Fussy(heat.Track):
        def __init__(self, lines: list[Any], *rest: Any) -> None:
            if any(event["text"] == "raro" for _t, _row, event in lines):
                raise ValueError("algo que nadie esperaba")
            super().__init__(lines, *rest)

    monkeypatch.setattr(heat, "Track", Fussy)
    store(maps, *still(NOW - 600, 300, 5000, 5000), *still(NOW - 600, 300, 5000, 5000, EVA))
    store(maps, *({**line, "text": "raro"} for line in still(NOW - 600, 300, 5000, 5000, BERTO)))
    count(maps)
    assert told(maps)["summary"]["players"] == 2


def test_nonsense_in_the_log_does_not_stop_anything(maps: heat.HeatMaps) -> None:
    """Tipos cambiados, JSON roto, posiciones imposibles y horas de 1970 y del futuro."""
    r = random.Random(7)
    people = [steam64_to_uid(76561190000000001 + n) for n in range(12)]
    kinds = ["spawn", "respawned", "connected", "disconnected", "killed", "died", "hit", "pickup", "other", "", None, 7]
    categories = ["hit", "death", "item", "other", None]
    odd = [None, "", "x", -1, 0, 1e308, math.nan, math.inf, [], {}, [1], ["a", "b"], True, "7", 10**30]

    def one(n: int) -> tuple[float, str]:
        uid, at = r.choice(people), NOW - r.uniform(-7200, 2 * DAY)
        x, z = r.uniform(-50, 15500), r.uniform(-50, 15500)
        verb, far = r.choice(["killed", "hit"]), r.choice(["12.5", "abc", "", "1e9", "-3"])
        other = f'Player "B" (id={r.choice(people)} pos=<{x:.1f}, 9, 9>) with M4 from {far} meters'
        by = f'Player "A" (id={uid} pos=<{x:.1f}, {z:.1f}, 9>) {verb} by {other}'
        good = {"uid": uid, "kind": r.choice(kinds), "category": r.choice(categories), "t": at, "text": "", "pos": [x, z]}
        doc = {key: value if r.random() < 0.8 else r.choice(odd) for key, value in good.items() if r.random() < 0.95}
        text = json.dumps({**doc, "raw": r.choice([by, f"línea {n}", "", None, 5])})
        return r.choice([at] * 20 + [0.0, -5.0, NOW + 1e6]), r.choice([text] * 12 + [text[:-3], "", "null", "[]", "3"])

    store(maps, *map(one, range(1500)))
    count(maps)
    for view in VIEWS:
        body = told(maps, view, 7, compare=view != "paths")
        assert body["progress"]["done"] == body["progress"]["of"] and body["picture"]["grid"]["cells"]


# -- guardar ------------------------------------------------------------------------------------------


def test_new_rules_do_not_mix_with_the_old_ones(maps: heat.HeatMaps, monkeypatch: pytest.MonkeyPatch) -> None:
    """Las horas que ya no tienen eventos no se pueden contar otra vez: se tiran, y no se enseñan con las otras."""
    store(maps, *still(NOW - 9 * DAY, 600, 5000, 5000))
    count(maps)
    assert told(maps, days=30)["summary"]["seconds"]
    forget_events(maps)
    monkeypatch.setattr(heat, "RULES", heat.RULES + 1)
    again = heat.HeatMaps(maps.db_path, maps.spec, maps.store, clock=lambda: NOW)
    again.world_size = maps.world_size
    assert told(again, days=30)["summary"]["seconds"] == 0 and told(again, days=30)["first"] is None


def test_past_the_retention_it_is_known_how_much_but_not_who(tmp_path: Path) -> None:
    maps = create_app(make_central_config(tmp_path, central={"events_retention_days": 7})).state.central.heat
    now = [NOW]
    maps._clock, maps.world_size = (lambda: now[0]), (lambda _server: WORLD)
    store(maps, *stint(NOW - 8 * DAY, 600, 5000, 5000), *stint(NOW - 600, 300, 5000, 5000))
    count(maps)
    nameless = {(hour < THIS_HOUR - 7 * 24, who is None) for hour, who in rows(maps, "SELECT hour, who FROM heat_hours")}
    assert nameless == {(True, True), (False, False)}  # Ni se llega a guardar al contar una hora ya vieja.
    assert told(maps, days=7)["summary"]["players"] == 1 and told(maps, days=30)["summary"]["players"] is None
    forget_events(maps)  # Como hace el panel al cabo de esos días.
    now[0] += 8 * DAY
    count(maps)
    body = told(maps, days=30)
    assert (body["summary"]["seconds"], body["summary"]["players"], body["first"]) == (900, None, NOW - 8 * DAY)
    # A los 61 días no queda nada, tampoco de un servidor que ya no está en el panel.
    maps.spec = SimpleNamespace(servers=(), events_retention_days=7)
    now[0] += 62 * DAY
    count(maps)
    assert not dump(maps) and not rows(maps, "SELECT hour FROM heat_done")


def test_an_older_database_gets_its_tables(tmp_path: Path) -> None:
    maps = create_app(make_central_config(tmp_path)).state.central.heat
    conn = audit.connect(maps.db_path)
    conn.executescript("DROP TABLE heat_hours; DROP TABLE heat_done;")
    conn.close()
    again = heat.HeatMaps(maps.db_path, maps.spec, maps.store, clock=lambda: NOW)
    store(again, *still(NOW - 600, 300, 5000, 5000))
    count(again)
    assert dump(again)


def test_the_panel_counts_on_its_own_while_it_runs(tmp_path: Path) -> None:
    cfg = make_central_config(tmp_path)
    store(create_app(cfg).state.central.heat, *still(time.time() - 600, 300, 5000, 5000))
    with central_client(cfg, principal("map.view")) as client:
        maps = client.app.state.central.heat
        thread, end = maps._thread, time.monotonic() + 10
        while not rows(maps, "SELECT hour FROM heat_hours") and time.monotonic() < end:
            time.sleep(0.02)
        assert dump(maps) and thread.is_alive()
    assert not thread.is_alive()


def test_the_thread_goes_on_after_a_failure(maps: heat.HeatMaps, monkeypatch: pytest.MonkeyPatch) -> None:
    """La base ocupada, o lo que sea: se apunta, se espera y se vuelve a intentar."""
    waits, turns = [], iter([RuntimeError("base ocupada"), True, False])

    def step() -> bool:
        turn = next(turns)
        if isinstance(turn, Exception):
            raise turn
        return turn

    monkeypatch.setattr(maps, "step", step)
    monkeypatch.setattr(maps, "_stop", SimpleNamespace(wait=lambda rest: waits.append(rest) or len(waits) > 3))
    maps._run()
    assert waits == [5.0, heat.IDLE, 1.0, heat.IDLE]


# -- contestar -----------------------------------------------------------------------------------------


def test_progress_goes_from_the_first_hour_with_data(maps: heat.HeatMaps) -> None:
    nothing = told(maps, days=30)
    assert (nothing["first"], nothing["progress"], nothing["counted_at"]) == (None, {"done": 0, "of": 0}, None)
    store(maps, *still(NOW - 600, 300, 5000, 5000), *still(NOW - 30 * HOUR, 300, 5000, 5000))
    assert told(maps, days=7)["progress"] == {"done": 0, "of": 31} and told(maps)["progress"] == {"done": 0, "of": 24}
    assert maps.step() and told(maps, days=7)["progress"] == {"done": 24, "of": 31}
    count(maps)
    assert told(maps, days=7)["progress"] == {"done": 31, "of": 31} and told(maps)["first"] == NOW - 30 * HOUR


def test_the_hour_that_has_just_started_is_not_missing(maps: heat.HeatMaps) -> None:
    """Si no, en cada hora en punto el panel diría unos minutos que aún está contando."""
    store(maps, *still(NOW - 30 * HOUR, 300, 5000, 5000))
    count(maps)
    assert told(maps)["progress"] == {"done": 24, "of": 24}
    maps._clock = lambda: NOW + HOUR + 10
    assert told(maps)["progress"] == {"done": 23, "of": 23}
    count(maps)
    assert told(maps)["progress"] == {"done": 24, "of": 24}


def test_the_first_hour_is_the_first_with_data(maps: heat.HeatMaps) -> None:
    store(maps, *still(NOW - 600, 300, 5000, 5000))
    count(maps)
    assert told(maps)["first"] == NOW - HOUR and told(maps)["progress"] == {"done": 2, "of": 2}


def test_lines_from_the_future_are_not_the_first(maps: heat.HeatMaps) -> None:
    """Un registro con la zona horaria mal puesta va horas por delante."""
    store(maps, *still(NOW + 2 * HOUR, 300, 5000, 5000))
    count(maps)
    assert told(maps)["first"] is None


def test_days_that_are_not_counted_yet_cannot_be_compared(maps: heat.HeatMaps) -> None:
    store(maps, *(listed(NOW - 1800 * n, 5000, 5000) for n in range(3 * 48)))
    assert not told(maps)["comparable"]
    assert maps.step() and told(maps)["progress"] == {"done": 24, "of": 24}
    body = told(maps, compare=True)  # Ayer hay datos, pero aún no se han contado: como si no se hubiera pedido.
    assert (body["comparable"], body["compare"], body["picture"]["before"], "changes" in body["picture"]) == (False, False, None, False)
    assert maps.step() and told(maps, compare=True)["compare"] and not told(maps, days=7)["comparable"]
    count(maps)
    assert told(maps, compare=True)["progress"] == {"done": 48, "of": 48} and told(maps)["progress"] == {"done": 24, "of": 24}


@pytest.mark.parametrize(("back", "whole"), [(47, True), (46, False)])
def test_yesterday_has_to_be_whole_to_compare(maps: heat.HeatMaps, back: int, whole: bool) -> None:
    store(maps, *still(NOW - back * HOUR, 120, 5000, 5000))
    count(maps)
    assert told(maps, compare=True)["comparable"] is whole


def test_people_by_hour_is_the_average_of_the_days_already_counted(maps: heat.HeatMaps) -> None:
    for back, people in ((1, (ANA, BERTO, EVA)), (2, (ANA,)), (3, ())):
        for steam in people:
            store(maps, *still(NOW - back * DAY - HOUR, 120, 5000, 5000, steam))
    store(maps, *still(NOW - 3 * DAY - 5 * HOUR, 120, 5000, 5000))
    count(maps)
    hours = told(maps, days=7)["hours"]
    # A las 9 hubo 3, 1, nadie y, hoy, nadie. A las 5, uno en uno de cuatro días.
    assert (hours[9], hours[5], hours[12]) == (1.0, 0.2, 0.0) and told(maps, days=7, start=18, end=23)["hours"] == hours


def test_people_by_hour_does_not_look_past_the_days_asked_for(maps: heat.HeatMaps) -> None:
    maps._clock = lambda: NOW + 1800  # Son las 10 y media: de ayer entra desde las 11.
    for start in (NOW - 24 * HOUR, NOW - 24 * HOUR + 1000, NOW - 23 * HOUR, NOW + 600):
        store(maps, *still(start, 120, 5000, 5000, EVA if start == NOW - 24 * HOUR else ANA))
    count(maps)
    assert told(maps)["hours"] == [float(clock in (10, 11)) for clock in range(24)]


def test_loot_changes_are_told_in_the_same_unit_as_the_list(maps: heat.HeatMaps) -> None:
    """Las mismas diez cosas, ayer de una celda y hoy de diez del mismo pueblo: las dos veces es «una vez»."""
    store(maps, *still(NOW - 47.9 * HOUR, 60, 9000, 9000, EVA))  # Para que ayer esté entero.
    store(maps, *(pickup(NOW - 30 * HOUR + n, 5000, 5000) for n in range(10)))
    store(maps, *(pickup(NOW - 5 * HOUR + n, 4800 + 70 * (n % 5), 4960 + 70 * (n // 5)) for n in range(10)))
    store(maps, pickup(NOW - 5 * HOUR, 12000, 5000), pickup(NOW - 4 * HOUR, 12000, 5000))
    count(maps)
    picture = told(maps, "loot", compare=True)["picture"]
    assert [(place["visits"], place["objects"]) for place in picture["places"]] == [(2, 2), (1, 10)]
    assert [(place["now"], place["before"]) for place in picture["changes"]] == [(2, 0)]


def test_who_dies_on_arrival_also_played(maps: heat.HeatMaps) -> None:
    store(maps, connected(NOW - 595, x=5000, z=5000), died(NOW - 580, 5000, 5000))
    count(maps)
    assert (told(maps)["summary"]["players"], told(maps)["summary"]["deaths"]) == (1, 1)


def test_the_map_and_the_flags_are_those_of_the_last_photo(maps: heat.HeatMaps) -> None:
    """Mientras el agente no manda el mapa no hay dibujo. Cuando llega, sale sin contar otra vez, y lo mismo una bandera."""
    photo: dict[str, Any] = {}
    maps.store = SimpleNamespace(photo=lambda _server: photo)
    del maps.world_size
    store(maps, *still(NOW - 600, 300, 5000, 9000))
    count(maps)
    body = told(maps)
    assert body["world_size"] is None and body["hours"][9] and not {"summary", "picture"} & body.keys()
    photo.update(map={"world_size": WORLD}, state={"groups": []})
    assert [place["base"] for place in told(maps)["picture"]["places"]] == [None]
    photo["state"] = {"groups": [{"id": "g1", "name": "Los Lobos", "flag_position": [5010.0, 300.0, 9010.0]}]}
    assert told(maps)["picture"]["places"] == []
    assert told(maps, bases=True)["picture"]["places"][0]["base"] == {"id": "g1", "name": "Los Lobos"}
    assert not maps.step()


def test_the_same_question_is_not_worked_out_twice(maps: heat.HeatMaps, monkeypatch: pytest.MonkeyPatch) -> None:
    store(maps, *still(NOW - 600, 300, 5000, 5000))
    count(maps)
    first = told(maps)
    monkeypatch.setattr(maps, "_tell", lambda *_: pytest.fail("ya estaba"))
    maps._clock = lambda: NOW + 240
    assert told(maps) == first


# -- la ruta ----------------------------------------------------------------------------------------------


URL = f"/api/servers/{SERVER}/heat"


def test_the_route_answers_what_is_asked(tmp_path: Path) -> None:
    with central_client(make_central_config(tmp_path), principal("map.view")) as client:
        maps = client.app.state.central.heat
        maps._clock, maps.world_size = (lambda: NOW), (lambda _server: WORLD)
        store(maps, *still(NOW - 600, 300, 5000, 5000), listed(NOW - 47.9 * HOUR, 9000, 9000, EVA))  # Ayer, entero.
        count(maps)
        body = client.get(URL).json()
        assert (body["server_id"], body["view"], body["days"], body["from"], body["to"]) == (SERVER, "zones", 7, 0, 24)
        assert body["since"] == NOW - 7 * DAY + HOUR and body["until"] == NOW and body["picture"]["places"][0]["seconds"] == 450
        assert body["picture"]["grid"]["cells"][-1] and body["picture"]["grid"]["cols"] == 240 and cell_of(5000, 5000) > 0
        night = client.get(URL, params={"view": "loot", "days": 1, "start": 22, "end": 4, "tz": "Europe/Madrid", "bases": 1}).json()
        assert (night["from"], night["to"], night["bases"], night["picture"]["places"]) == (22, 4, True, [])
        both = [client.get(URL, params={"view": view, "days": 1, "compare": 1}).json()["compare"] for view in ("zones", "paths")]
        assert both == [True, False]
        frames = client.get(URL, params={"frames": 1, "days": 1}).json()["frames"]
        assert [(frame["from"], frame["to"]) for frame in frames][-2:] == [(22, 24), (23, 1)] and len(frames) == 24
        # Son las 10 menos algo en UTC: cae en las imágenes de 8 a 10 y de 9 a 11.
        assert [n for n, frame in enumerate(frames) if frame["summary"]["players"]] == [8, 9]


@pytest.mark.parametrize("wrong", [{"view": "otra"}, {"days": 2}, {"start": 24}, {"end": 25}, {"start": -1}, {"start": 5, "end": 5}])
def test_what_makes_no_sense_is_refused(tmp_path: Path, wrong: dict[str, Any]) -> None:
    with central_client(make_central_config(tmp_path), principal("map.view")) as client:
        answer = client.get(URL, params=wrong)
        assert answer.status_code == 400 and answer.json()["ok"] is False and answer.json()["error"]


def test_it_asks_for_the_permission_of_the_map(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        assert client.get(URL).status_code == 403
    with central_client(cfg, principal("map.view")) as client:
        assert client.get(URL.replace(SERVER, "otro")).status_code == 404

        async def gone(*_: Any) -> None:
            return None

        monkeypatch.setattr(heat_routes, "compute_in_turn", gone)  # Quien preguntó ya se ha ido.
        assert client.get(URL).status_code == 499
