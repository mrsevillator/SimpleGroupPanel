"""Mapa de calor: de las horas contadas a una imagen, su lista y sus números (`heat_view`), regla a regla."""

from __future__ import annotations

import datetime as dt
import math
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from typing import Any

import pytest

from sgpanel.central.heat_tracks import FINE, cell_of
from sgpanel.central.heat_view import Ask, Flag, Picture
from sgpanel.central.player_route import zone_of

from .heat_helpers import HOUR, NOW, WORLD

THIS_HOUR = int(NOW // HOUR)
LISTS = ("trips", "births", "deaths")
BASE = Flag(5000, 5000, "g1", "Los Lobos")


class Book:
    """Horas contadas a mano, como las lee `Picture`."""

    def __init__(self) -> None:
        self.pages: defaultdict[tuple[str, int], list[tuple[int, Any]]] = defaultdict(list)

    def put(self, layer: str, who: int, x: float, z: float, n: int = 1, back: int = 0) -> Book:
        """`n` de alguien en una celda, hace `back` horas."""
        side = FINE if layer == "path" else 64.0
        self.pages[layer, THIS_HOUR - back].append((who, {cell_of(x, z, side): n}))
        return self

    def row(self, layer: str, who: int, *row: Any, back: int = 0) -> Book:
        self.pages[layer, THIS_HOUR - back].append((who, row))
        return self

    def read(self, layer: str, hours: Iterable[int]) -> Iterator[Any]:
        for hour in sorted(hours):
            if held := self.pages.get((layer, hour)):
                if layer in LISTS:
                    yield [[who, *row] for who, row in held]
                else:
                    ids, sizes = array("Q", [who for who, _ in held]), array("I", [len(cells) for _, cells in held])
                    pairs = [pair for _, cells in held for pair in cells.items()]
                    yield ids, sizes, array("I", [cell for cell, _ in pairs]), array("I", [n for _, n in pairs])


def ask(view: str = "zones", days: int = 1, start: int = 0, end: int = 24, zone: str = "UTC", **more: bool) -> Ask:
    return Ask(view, days, zone_of(zone)[1], start, end, **more)


def picture(book: Book, view: str = "zones", *flags: Flag, **more: Any) -> Picture:
    return Picture(ask(view, **more), book.read, NOW, WORLD, list(flags))


def grid_of(told: dict[str, Any]) -> dict[tuple[int, int], int]:
    """(columna, fila) → cuánto, deshaciendo los saltos."""
    out, at, cells = {}, 0, told["cells"]
    for skip, n in zip(cells[::2], cells[1::2], strict=True):
        at += skip
        out[at % told["cols"], at // told["cols"]] = n
        at += 1
    return out


# -- las horas ----------------------------------------------------------------------


def test_the_period_ends_with_this_hour_and_the_one_before_it_is_as_long() -> None:
    now, before = ask(days=7).hours(NOW), ask(days=7).hours(NOW, back=1)
    assert (now[-1], len(now), before[-1], len(before)) == (THIS_HOUR, 168, now[0] - 1, 168)


def test_only_the_hours_of_the_day_that_are_asked_for() -> None:
    clocks = lambda one: sorted({dt.datetime.fromtimestamp(hour * HOUR, one.zone).hour for hour in one.hours(NOW)})  # noqa: E731
    assert clocks(ask(start=18, end=23)) == [18, 19, 20, 21, 22]
    assert clocks(ask(start=22, end=4)) == [0, 1, 2, 3, 22, 23]
    assert clocks(ask(start=22, end=4, zone="Europe/Madrid")) == [0, 1, 2, 3, 22, 23]
    assert ask(start=11, end=12, zone="Europe/Madrid").hours(NOW) == [THIS_HOUR]


def test_the_night_the_clocks_change_has_that_hour_twice_or_never() -> None:
    twice, never = dt.datetime(2025, 10, 26, 12, tzinfo=dt.UTC).timestamp(), dt.datetime(2026, 3, 29, 12, tzinfo=dt.UTC).timestamp()
    assert [len(ask(start=2, end=3, zone="Europe/Madrid").hours(now)) for now in (twice, never)] == [2, 0]


def test_playing_the_day_is_twenty_four_pictures_of_two_hours() -> None:
    frames = ask("loot", 7, 18, 23, bases=True, compare=True).day()
    assert [(one.start, one.end) for one in frames] == [*((n, n + 2) for n in range(23)), (23, 1)]
    assert {(one.view, one.days, one.bases, one.compare) for one in frames} == {("loot", 7, True, False)}


# -- la rejilla -----------------------------------------------------------------------


def test_the_grid_skips_the_empty_cells_and_goes_by_rows_from_the_south_west() -> None:
    book = Book().put("time", 1, 10, 10, 2).put("time", 2, 10, 10, 3).put("time", 1, 330, 10).put("time", 1, 10, 70, 4)
    book.put("time", 1, WORLD, 10).put("time", 1, 10, WORLD).put("time", 1, 99999, 10)  # En el borde ya no es el mapa.
    grid = picture(book).tell()["grid"]
    assert grid == {"size": 64, "cols": 240, "unit": 30, "cells": [0, 5, 4, 1, 234, 4]}


def test_what_is_seen_spreads_the_same_to_every_side_and_ends_at_the_edge() -> None:
    soft = picture(Book()).soft(Counter({cell_of(6432, 3232): 1, cell_of(10, 10): 1, cell_of(15350, 15350): 1}))
    around = [[soft[50 + r][100 + c] for c in range(-5, 6)] for r in range(-5, 6)]
    assert around == [row[::-1] for row in around] == around[::-1] == [list(column) for column in zip(*around, strict=True)]
    assert around[5][5] == max(map(max, soft)) == 25 and sum(map(sum, around)) == 625 and around[5][0] == around[0][5] == 0
    corner = [[9, 9, 9, 6, 3, 0], [9, 9, 9, 6, 3, 0]]
    assert [soft[0][:6], soft[1][:6]] == corner == [soft[-1][:-7:-1], soft[-2][:-7:-1]]


def test_what_a_cell_is_worth_depends_on_the_view() -> None:
    book = Book().put("loot", 1, 1000, 1000, 40).put("loot", 2, 1000, 1000).put("loot", 1, 1000, 1000, 5, back=1)
    book.put("path", 1, 1000, 1000).put("hits", 1, 1000, 1000, 6).row("deaths", 1, NOW, 1000, 1000, None, None, 1, 40)
    book.row("deaths", 1, NOW, 1000, 1000, None, None, 0, None).put("young", 1, 1000, 1000, 7)
    told = {view: picture(book, view).tell()["grid"] for view in ("paths", "fights", "loot", "spawns")}
    assert {view: (grid["size"], grid["unit"], list(grid_of(grid).values())) for view, grid in told.items()} == {
        "paths": (32, 1, [1]), "fights": (64, 1, [7]), "loot": (64, 1, [3]), "spawns": (64, 30, [7]),
    }


# -- las bases -------------------------------------------------------------------------


def test_bases_only_count_when_asked_where_people_live_in_them() -> None:
    book = Book().row("deaths", 1, NOW, 5000, 5000, None, None, 1, 40)
    for layer in ("time", "young", "loot", "path", "hits"):
        book.put(layer, 1, 5000, 5000, 9).put(layer, 2, 5160, 5000)  # La segunda, a más de 100 m de la bandera.
    counted = {view: len(grid_of(picture(book, view, BASE).tell()["grid"])) for view in ("zones", "spawns", "loot", "paths", "fights")}
    assert counted == {"zones": 1, "spawns": 1, "loot": 1, "paths": 2, "fights": 2}
    assert len(grid_of(picture(book, "zones", BASE, bases=True).tell()["grid"])) == 2
    assert [place["players"] for place in picture(book, "zones", BASE).tell()["places"]] == [1]
    assert picture(book, "zones", BASE).summary() == picture(book, "zones").summary()


def test_a_base_is_what_is_around_its_flag() -> None:
    book = Book()
    for n in range(49):
        book.put("time", 1, 5024 + 64 * (n % 7 - 3), 9120 + 64 * (n // 7 - 3))
    left = grid_of(picture(book, "zones", Flag(5024, 9120, "g1", "Los Lobos")).tell()["grid"])
    assert {(c, r) for c in range(75, 82) for r in range(139, 146)} - left.keys() == {(c, r) for c in (77, 78, 79) for r in (141, 142, 143)}


@pytest.mark.parametrize(("away", "base"), [(140, {"id": "g1", "name": "Los Lobos"}), (200, None)])
def test_a_place_next_to_a_flag_says_whose_it_is(away: int, base: dict[str, str] | None) -> None:
    x, z = 32 + 64 * 40, 32 + 64 * 90
    for flag in (Flag(x + away, z, "g1", "Los Lobos"), Flag(x, z - away, "g1", "Los Lobos")):
        flags = [Flag(200, 200, "g0", "Los de lejos"), flag, Flag(x + 900, z, "g2", "Los de al lado")]
        assert [place["base"] for place in picture(Book().put("time", 1, x, z, 5), "zones", *flags).tell()["places"]] == [base]


# -- los sitios --------------------------------------------------------------------------


def test_a_place_adds_up_what_is_around_it() -> None:
    book = Book().put("time", 1, 5000, 5000, 10).put("time", 1, 5000, 5000, 10, back=1)
    book.put("time", 2, 5300, 5000, 5).put("time", 3, 5700, 5000)
    place = picture(book).tell()["places"][0]
    assert (place["seconds"], place["visits"], place["players"]) == (30 * 25, 3, 2)
    assert math.dist((place["x"], place["z"]), (5000, 5000)) < 300


def test_places_are_eight_far_from_each_other_and_in_order() -> None:
    book = Book()
    for n in range(12):
        book.put("time", 1, 1000 + 1000 * n, 1000 + 400 * (n % 2), 1 + n)
    places = picture(book).tell()["places"]
    assert len(places) == 8 and [place["seconds"] for place in places] == [30 * n for n in range(12, 4, -1)]
    assert all(math.dist((a["x"], a["z"]), (b["x"], b["z"])) >= 850 for a in places for b in places if a is not b)


def test_loot_is_ranked_by_how_many_times_and_not_by_how_many_things() -> None:
    book = Book().put("loot", 1, 2000, 2000, 90)
    for who in (1, 2, 3):
        book.put("loot", who, 9000, 9000)
    places = picture(book, "loot").tell()["places"]
    assert [(place["visits"], place["objects"], place["players"]) for place in places] == [(3, 3, 3), (1, 90, 1)]


def test_when_it_is_no_longer_known_who_it_was_nobody_is_counted() -> None:
    book = Book().put("time", 0, 5000, 5000).put("time", 7, 5000, 5000).put("time", 7, 9000, 9000)
    assert [place["players"] for place in picture(book).tell()["places"]] == [None, 1] and picture(book).summary()["players"] is None


# -- los combates --------------------------------------------------------------------------


def test_fights_go_by_deaths_and_then_by_hits() -> None:
    book = Book().put("hits", 1, 2000, 2000, 50).put("hits", 1, 6000, 8000, 3).put("time", 5, 6000, 8000, 120)
    for who in (1, 2, 2):
        book.row("deaths", who, NOW, 6000, 8000, 6100, 8000, 1, 100)
    book.row("deaths", 3, NOW, 9000, 9000, None, None, 1, None).row("deaths", 4, NOW, 12000, 12000, None, None, 0, None)
    told = picture(book, "fights").tell()
    places = [(place["kills"], place["hits"], place["players"], place["seconds"]) for place in told["places"]]
    assert places == [(3, 3, 2, 3600), (1, 0, 1, 0), (0, 50, 0, 0)]
    assert [(kill["from"], kill["meters"]) for kill in told["kills"]] == [([6100, 8000], 100)] * 3 + [(None, None)]


def test_there_are_eight_fights_if_there_are_eight() -> None:
    """Ocho sitios con golpes a 700 m de una muerte no le quitan el suyo a otro que está lejos y tiene menos."""
    dead = [(2000 + 1500 * n, 2000) for n in range(7)]
    book = Book().put("hits", 1, 1300, 2000, 10).put("hits", 1, 12000, 12000, 9)
    for x, z in dead:
        book.row("deaths", 1, NOW, x, z, None, None, 1, 10).put("hits", 1, x, z + 700, 10)
    places = picture(book, "fights").tell()["places"]
    assert len(places) == 8 and min(math.dist((place["x"], place["z"]), (12000, 12000)) for place in places) < 100


# -- los viajes -----------------------------------------------------------------------------


def test_trips_between_the_same_two_places_go_together() -> None:
    book = Book()
    for who, spread, minutes in ((1, 0, 10), (1, 60, 20), (2, 120, 30)):
        book.row("trips", who, NOW - 60 * minutes, NOW, 2000 + spread, 2000, 8000, 8000 + spread)
    book.row("trips", 3, NOW - 600, NOW, 8000, 8000, 2000, 2000)
    book.row("trips", 4, NOW - 600, NOW, 2000, 2000, 2400, 2000)  # No sale del sitio.
    told = picture(book, "paths", Flag(8000, 8060, "g1", "Los Lobos")).tell()
    links = [(link["a"], link["b"], link["times"], link["players"], link["seconds"]) for link in told["links"]]
    assert told["trips"] == 5 and links == [(1, 2, 3, 2, 1200), (2, 1, 1, 1, 600)]
    assert all(abs(link["meters"] - math.dist((2060, 2000), (8000, 8060))) < 100 for link in told["links"])
    assert [(stop["n"], stop["base"]) for stop in told["stops"]] == [(1, None), (2, {"id": "g1", "name": "Los Lobos"})]


def test_a_stop_is_in_the_middle_of_its_trips_and_a_lonely_one_has_none() -> None:
    book = Book().row("trips", 1, NOW - 600, NOW, 13000, 1000, 13000, 9000)
    for _ in range(150):
        book.row("trips", 1, NOW - 600, NOW, 2000, 4000, 9000, 2000)
    told = picture(book, "paths").tell()
    assert (told["trips"], [link["times"] for link in told["links"]]) == (151, [150])
    assert [(stop["x"], stop["z"]) for stop in told["stops"]] == [(2016, 4000), (8992, 2016)]


def test_births_say_where_they_go_and_how_many_die() -> None:
    book = Book()
    for who, died in ((1, 0), (2, 1), (3, 0)):
        book.row("births", who, NOW - 1800, 13000, 2000, 9000, 4000, 1800, died).put("young", who, 13000, 2000, 10)
    told = picture(book, "spawns").tell()
    assert (told["births"], told["died"], [link["times"] for link in told["links"]], told["places"][0]["seconds"]) == (3, 1, [3], 900)


def test_where_they_appear_and_where_they_go_are_not_mixed() -> None:
    """Unos acaban a 300 m de donde nacen otros: son dos sitios, no uno a medio camino."""
    book = Book().row("births", 1, NOW - 1800, 13000, 2000, 9000, 4000, 1800, 0)
    book.row("births", 2, NOW - 1800, 5000, 9000, 13300, 2000, 1800, 0)
    told = picture(book, "spawns").tell()
    assert len(told["links"]) == 2 and len(told["stops"]) == 4


# -- comparar --------------------------------------------------------------------------------


def test_changes_go_from_the_most_changed_to_the_least_in_the_unit_of_the_list() -> None:
    book = Book().put("time", 1, 2000, 2000, 10).put("time", 1, 2000, 2000, 90, back=24).put("time", 1, 9000, 9000, 40)
    book.put("time", 1, 12000, 2000, 20).put("time", 1, 12000, 2000, 20, back=24)
    book.put("time", 1, 2000, 12000, 100).put("time", 1, 2000, 12000, 80, back=24)
    told = picture(book, compare=True).tell()
    assert [(place["now"], place["before"]) for place in told["changes"]] == [(300, 2700), (1200, 0), (3000, 2400)]
    assert sorted(grid_of(told["before"]).values()) == [20, 80, 90]
    assert picture(book).tell()["before"] is None and "changes" not in picture(book).tell()


def test_the_days_before_are_compared_at_the_same_hours() -> None:
    """Ahora son las 10: se piden las 9, y lo de hace 26 horas fue a las 8."""
    book = Book().put("time", 1, 2000, 2000, 10, back=1).put("time", 1, 2000, 2000, 6, back=25).put("time", 1, 2000, 2000, 99, back=26)
    assert [(place["now"], place["before"]) for place in picture(book, compare=True, start=9, end=10).tell()["changes"]] == [(300, 180)]


# -- los números ------------------------------------------------------------------------------


def test_the_summary_does_not_depend_on_the_view() -> None:
    book = Book().put("time", 1, 10, 10, 60).put("time", 2, 74, 10, 60).put("path", 1, 300, 330)
    for who, by, far in ((3, 1, 300), (4, 1, 20), (3, 1, None), (3, 1, 40), (1, 0, None)):
        book.row("deaths", who, NOW, 5000, 5000, None, None, by, far)
    for view in ("zones", "loot", "paths"):
        assert picture(book, view).summary() == {
            "players": 4, "seconds": 3600, "deaths": 5, "killed": 4, "meters": 40,
            "walked": {"size": 64, "cols": 240, "cells": [0, 2, 1202, 1]},
        }


def test_with_nothing_there_is_nothing() -> None:
    empty = picture(Book()).summary()
    assert (empty["players"], empty["seconds"], empty["deaths"], empty["meters"], empty["walked"]["cells"]) == (0, 0, 0, None, [])
    lists = {"zones": "places", "paths": "links stops", "fights": "places kills", "loot": "places", "spawns": "places links stops"}
    for view, names in lists.items():
        told = picture(Book(), view, BASE, compare=view != "paths").tell()
        assert told["grid"]["cells"] == [] and all(told[name] == [] for name in names.split()) and told.get("changes", []) == []
