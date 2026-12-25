"""Mapa de calor: lo que un jugador deja en cada hora (`heat_tracks`), regla a regla."""

from __future__ import annotations

import math
from typing import Any

import pytest

from sgpanel.central.heat_tracks import FINE, Mark, cell_of

from .heat_helpers import HOUR, hit, lived, odd_game, pickup, seconds, still, track
from .history_helpers import ANA, BERTO, connected, died, disconnected, killed, listed, log, spawned, take, who


def cells(*spots: tuple[float, float], n: int = 1, side: float = 64.0) -> dict[int, int]:
    return {cell_of(x, z, side): n for x, z in spots}


# -- el tiempo ------------------------------------------------------------------


def test_time_between_two_positions_goes_in_a_straight_line() -> None:
    marks = lived(listed(60, 32, 96), listed(360, 672, 1376), disconnected(360, x=672, z=1376))
    assert marks[0].time == cells(*((32 + 64 * n, 96 + 128 * n) for n in range(10)))


@pytest.mark.parametrize(
    ("meters", "gap", "known"),
    [(5000, 330, 330), (5000, 331, 300), (150, 3600, 3600), (151, 3600, 300), (150, 3601, 300)],
    ids=["seguido", "hueco", "mismo sitio", "otro sitio", "mismo sitio, demasiado"],
)
def test_a_long_gap_only_counts_its_edges(meters: int, gap: int, known: int) -> None:
    there = {"x": 2000 + meters, "z": 2000}
    assert seconds(lived(listed(0, 2000, 2000), disconnected(gap, **there), last=2)) == known


def test_coming_back_to_the_same_place_is_not_having_been_there_all_night() -> None:
    """El servidor se reinicia sin apuntar que salió, y al volver entra donde se quedó. Detrás de la última, otros 150 s."""
    assert seconds(lived(listed(HOUR, 5000, 5000), listed(10 * HOUR, 5010, 5000), last=12)) == 150 + 150 + 150


def test_before_the_first_position_and_after_the_last_he_was_there_a_while() -> None:
    came = {**connected(0), "pos": None}
    assert seconds(lived(came, listed(600, 5000, 5000))) == 150 + 150
    assert seconds(lived({**came, "t": 540}, listed(600, 5000, 5000), disconnected(660, x=5000, z=5000))) == 60 + 60
    again = lived(connected(540, x=5000, z=5000), listed(600, 5000, 5000), connected(660, x=9000, z=9000))
    assert again[0].time == {cell_of(5000, 5000): 4, cell_of(9000, 9000): 5}  # Salió antes de volver a entrar, aunque no conste.


@pytest.mark.parametrize(
    "back",
    [connected(9 * HOUR, x=5000, z=5000), listed(9 * HOUR, 5000, 5000), listed(9 * HOUR, 9000, 9000), spawned(9 * HOUR, 9000, 9000)],
    ids=["entra", "sigue", "lejos", "es otro"],
)
def test_what_happens_hours_later_does_not_change_how_long_he_stayed(back: dict[str, Any]) -> None:
    """Se deja de saber de él sin que conste que saliera. Lo que haga al volver puede no estar entre lo leído."""
    alone = lived(listed(600, 5000, 5000), last=12)[0].time
    assert 30 * sum(alone.values()) == 150
    assert lived(listed(600, 5000, 5000), back, last=12)[0].time == alone


def test_a_jump_is_nowhere_and_nobody_is_there_before_being_born() -> None:
    before = [{**line, "pos": None} for line in (connected(0), died(480, 0, 0), spawned(510, 0, 0))]
    assert seconds(lived(*before, listed(570, 5000, 5000), disconnected(630, x=5000, z=5000))) == 120
    jump = lived(listed(600, 2000, 2000), listed(660, 12000, 12000), disconnected(690, x=12000, z=12000))
    assert jump[0].time == cells((12000, 12000))
    corpse = [log(900 + 300 * n, who(ANA, 5000, 5000, dead=True), known=False) for n in range(6)]
    dead = [listed(600, 5000, 5000), died(630, 5000, 5000), *corpse]
    again = lived(*dead, take(4 * HOUR, 5000, 5000), disconnected(4 * HOUR + 60, x=5000, z=5000), last=6)
    assert {hour: 30 * sum(mark.time.values()) for hour, mark in again.items() if mark.time} == {0: 30, 4: 60}


def test_a_position_out_of_the_map_does_not_exist() -> None:
    assert seconds(lived(listed(0, 5000, 5000), listed(60, 20000, 5000), listed(90, 0, 0), disconnected(120, x=5000, z=5000))) == 120


# -- los primeros minutos ----------------------------------------------------------


def test_the_first_half_hour_is_also_counted_apart() -> None:
    life = lived(listed(0, 9000, 9000), spawned(300, 1000, 1000), *still(360, 2700, 1000, 1000))
    assert life[0].young == cells((1000, 1000), n=60) and life[0].time[cell_of(1000, 1000)] == (2760 + 150) // 30


@pytest.mark.parametrize("then", [died(900, 1000, 1000), spawned(900, 9000, 9000)], ids=["muere", "empieza otro"])
def test_the_first_minutes_end_with_him(then: dict[str, Any]) -> None:
    marks = lived(spawned(0, 1000, 1000), *still(60, 780, 1000, 1000), then)
    assert 30 * marks[0].young[cell_of(1000, 1000)] in (840, 900) and seconds(lived(*still(0, 900, 1000, 1000)), "young") == 0


# -- los caminos ------------------------------------------------------------------


def test_a_path_is_every_cell_he_crosses_once() -> None:
    corner = [(16, 48 + 32 * n) for n in range(5)] + [(48 + 32 * n, 176 - 32 * n) for n in range(4)]
    there = [listed(0, 16, 48), listed(60, 16, 176), listed(120, 144, 80)]
    assert lived(*there[:2])[0].path == cells(*corner[:5], side=FINE)
    assert lived(listed(0, 16, 16), listed(60, 144, 144))[0].path == cells(*((16 + 32 * n, 16 + 32 * n) for n in range(5)), side=FINE)
    assert lived(*there[:2], {**there[0], "t": 120})[0].path == cells(*corner[:5], side=FINE)  # Ida y vuelta.
    turned = lived(*there)[0].path
    assert set(turned.values()) == {1} and len(turned) > 8 and turned.keys() >= cells(*corner[:5], (144, 80), side=FINE).keys()
    assert all(z <= 176 for z in (32 * (cell // 4096) for cell in turned))


def test_a_guess_a_jump_or_moving_around_where_he_stays_is_not_a_path() -> None:
    assert not lived(listed(0, 1000, 1000), listed(130, 1128, 1000))[0].path  # Más de dos minutos sin saber por dónde fue.
    assert not lived(listed(0, 1000, 1000), listed(60, 12000, 12000))[0].path
    assert not lived(listed(0, 1000, 1000), listed(100, 1040, 1000), listed(200, 1000, 1000))[0].path


def test_a_path_goes_in_the_hour_it_ends() -> None:
    marks = lived(listed(3590, 1000, 1000), listed(3650, 1200, 1000), last=2)
    assert not marks[0].path and marks[1].path


def test_what_happens_on_the_hour_belongs_to_the_one_that_starts() -> None:
    life = [spawned(HOUR - 1800, 9000, 9000), listed(HOUR - 60, 9000, 9100)]
    own = track(*life, pickup(HOUR, 9000, 9000), hit(HOUR, 9000, 9000, steam64=ANA, by=BERTO), died(HOUR, 9000, 9000), now=2 * HOUR)
    before, after = own.marks(0, 1), own.marks(1, 2)
    assert set(before) == {0} and set(after) == {1} and {**before, **after} == own.marks(0, 2)
    assert not before[0].loot and not before[0].hits and not before[0].deaths and not before[0].births
    assert after[1].loot and after[1].hits and after[1].deaths and after[1].births


# -- cosas, golpes y muertes ---------------------------------------------------------


def test_loot_and_hits_from_players_are_counted_where_they_happen() -> None:
    marks = lived(pickup(10, 1000, 1000), pickup(11, 1000, 1000), take(12, 1000, 1000))
    assert marks[0].loot == cells((1000, 1000), n=2) and not marks[0].hits
    marks = lived(hit(10, 2000, 2000), hit(11, 2000, 2000), hit(12, 2000, 2000, by=None))
    assert marks[0].hits == cells((2000, 2000), n=2) and not marks[0].loot
    assert not lived(hit(10, 2000, 2000, by=BERTO))[0].hits  # Su propia granada.


def test_a_death_is_one_even_with_two_lines_and_says_who_from_where_and_how_far() -> None:
    marks = lived(killed(100, ANA, BERTO, at=(5000, 6000), by=(5040, 6020)), died(101, 5000, 6000))
    assert marks[0].deaths == [(100, 5000, 6000, 5040, 6020, 1, 45)]
    near = {**killed(100, ANA, BERTO, at=(5000, 6000), by=(5030, 6040))}
    near["raw"] = near["raw"].replace(" from 45.2 meters", "")  # Sin metros, los que hay entre los dos.
    assert lived(near)[0].deaths == [(100, 5000, 6000, 5030, 6040, 1, 50)]
    assert lived(died(100, 5000, 6000))[0].deaths == [(100, 5000, 6000, None, None, 0, None)]


# -- los viajes --------------------------------------------------------------------


def trip(marks: dict[int, Mark]) -> list[tuple[int, ...]]:
    return [found for hour in sorted(marks) for found in marks[hour].trips]


@pytest.mark.parametrize("late", [0, 15, 29])
def test_a_trip_goes_from_one_stop_to_the_next(late: int) -> None:
    """Parado de :00 a :03 y otra vez desde las :09. Quien acaba de entrar tiene 5 de las 6 muestras de ese rato, y vale."""
    here = [connected(HOUR + late, x=2000, z=4000), *still(HOUR + 60, 120, 2000, 4000), *still(HOUR + 420, 300, 2000, 2000)]
    assert lived(*here, last=2)[1].trips == [(HOUR + 180, HOUR + 540, 2016, 4000, 2016, 2016)]


def test_a_stop_is_almost_three_minutes_in_sight() -> None:
    """Con cuatro muestras de las seis no se sabe si se paró, ni al salir ni al llegar."""
    assert not trip(lived(connected(45, x=2000, z=2000), *still(60, 120, 2000, 2000), *still(420, 300, 4000, 2000)))
    here = [*still(0, 180, 2000, 2000), disconnected(200, x=2000, z=2000), connected(405, x=4000, z=2000)]
    assert not trip(lived(*here, listed(500, 4000, 2000), disconnected(530, x=4000, z=2000)))


@pytest.mark.parametrize(("meters", "trips"), [(576, 0), (640, 1)])
def test_a_trip_is_at_least_600_metres(meters: int, trips: int) -> None:
    here = [*still(0, 180, 2016, 2016), *still(360, 360, 2016 + meters, 2016)]
    assert len(trip(lived(*here))) == trips


@pytest.mark.parametrize(("arrives", "trips"), [(7200, 1), (7380, 0)])
def test_a_trip_takes_two_hours_at_most(arrives: int, trips: int) -> None:
    """Entre medias va de un lado a otro sin pararse."""
    way = [listed(HOUR + 240 + 60 * n, 2600 + 600 * (n % 2), 2016) for n in range((arrives - 240) // 60)]
    own = track(*still(HOUR, 180, 2016, 2016), *way, *still(HOUR + arrives, 240, 6000, 2016), now=4 * HOUR)
    whole = own.marks(0, 4)
    assert len(whole[3].trips) == trips and len(trip(whole)) == trips
    assert {hour: mark for n in range(4) for hour, mark in own.marks(n, n + 1).items()} == whole  # Se cuente junto o por horas.


@pytest.mark.parametrize(
    ("break_", "trips"),
    [
        ([], 1),
        ([died(200, 2016, 2016), spawned(210, 2016, 2016)], 0),
        ([disconnected(200, x=2016, z=2016), connected(260, x=2016, z=2016)], 1),
        ([disconnected(200, x=2016, z=2016), connected(1101, x=2016, z=2016)], 0),
        ([listed(210, 13000, 13000), listed(240, 4000, 2016)], 0),
    ],
    ids=["seguido", "muere", "sale un minuto", "sale un cuarto de hora", "salta"],
)
def test_what_breaks_a_trip(break_: list[dict[str, Any]], trips: int) -> None:
    after = max([360, *(line["t"] + 60 for line in break_)])
    after += -after % 180
    here = [*still(0, 180, 2016, 2016), *break_, *still(after, 360, 4000, 2016)]
    assert len([found for found in trip(lived(*here)) if found[4] == 4000 and found[2] == 2016]) == trips


def test_a_death_in_the_first_window_still_breaks_the_trip() -> None:
    here = [connected(15, x=2000, z=2000), *still(60, 60, 2000, 2000), died(150, 2000, 2000), spawned(160, 2000, 2000)]
    assert not trip(lived(*here, *still(420, 300, 4000, 2000)))
    # Ni si muere al poco de llegar. Lo que pasó antes de salir no quita nada.
    dies = [died(450, 4000, 2000), spawned(460, 4000, 2000)]
    assert not trip(lived(*still(0, 180, 2000, 2000), *still(360, 60, 4000, 2000), *dies, *still(480, 300, 4000, 2000)))
    assert trip(lived(died(60, 2000, 2000), spawned(90, 2000, 2000), *still(120, 240, 2000, 2000), *still(540, 300, 4000, 2000)))


# -- las apariciones ----------------------------------------------------------------


def test_a_birth_is_told_when_its_first_half_hour_ends() -> None:
    life = [spawned(3000, 12000, 3000), listed(3300, 12200, 3000), listed(4700, 12300, 3400), listed(6000, 13000, 3000)]
    marks = lived(*life, last=3)
    assert marks[1].births == [(3000, 12000, 3000, 12300, 3400, 1700, 0)] and not marks[0].births
    assert lived(*life, died(6300, 13000, 3000), last=3)[1].births == marks[1].births  # Muere, pero ya no era nuevo.
    assert lived(*life[:2], died(3500, 12250, 3000), last=3)[0].births == [(3000, 12000, 3000, 12250, 3000, 500, 1)]
    # Una sola posición no lleva a ninguna parte.
    assert not lived(listed(60, 9000, 9000), spawned(3000, 12000, 3000), last=3).get(1, Mark()).births


def test_a_life_ends_where_the_next_one_starts_even_without_a_death() -> None:
    other = [spawned(600, 1000, 1000), listed(1700, 1200, 1000), listed(3000, 1300, 1000)]
    marks = lived(spawned(0, 12000, 3000), listed(300, 12200, 3000), *other)
    assert marks[0].births == [(0, 12000, 3000, 12200, 3000, 300, 0), (600, 1000, 1000, 1200, 1000, 1100, 0)]


def test_that_there_was_another_one_days_later_changes_nothing() -> None:
    """Se va a los ocho minutos y no consta que muriera. Al volver es otro, y eso solo se sabe si se lee todo junto."""
    life = [spawned(3000, 12000, 3000), listed(3300, 12200, 3000), disconnected(3480, x=12300, z=3000)]
    alone = lived(*life, last=30)
    assert alone[1].births == [(3000, 12000, 3000, 12300, 3000, 480, 0)] and not alone[0].births
    both = lived(*life, spawned(80000, 1000, 1000), listed(82000, 1200, 1000), last=30)
    assert (both[0].births, both[1].births) == (alone[0].births, alone[1].births)


# -- a trozos -----------------------------------------------------------------------


def test_in_pieces_or_all_at_once_it_is_the_same() -> None:
    lines, live = odd_game(1, 0, 40 * HOUR, players=2)
    for steam in {line["steam64"] for line in lines}:
        own = track(*(line for line in lines if line["steam64"] == steam), live=tuple(live.get(steam, ())))
        whole = own.marks(0, 40)
        assert whole and sum(math.fsum(mark.time.values()) for mark in whole.values())
        for cut in (1, 13, 29):
            assert {**own.marks(0, cut), **own.marks(cut, 40)} == whole
