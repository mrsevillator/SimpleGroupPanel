"""Historial de los grupos con el registro de eventos del mod (`docs/SPEC-V2.md` §3).

El mismo cambio llega por dos caminos: la foto de los grupos, que no sabe quién lo
hizo, y el evento del mod, con su autor y su hora. Cualquiera de los dos puede
llegar antes, y en el historial tiene que salir una sola vez.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from .central_helpers import T0, TOKEN_A, bearer, central_client, iso, make_central_config
from .central_helpers import online_player, principal, snapshot_payload
from .chatty_helpers import Clock
from .groups_helpers import GROUP, OTHER_GROUP, group_row, member, steam
from .test_group_history import DAY, HOUR, URL, Bench

ANA, BETO, CARLA = member(1, "Ana"), member(2, "Beto"), member(3, "Carla")
#: El agente manda a todos los jugadores que conoce, estén o no en un grupo.
PEOPLE = [online_player(row["steam64"], name=row["name"]) for row in (ANA, BETO, CARLA)]
TEMP = "#TEMP#0001_1234567_42"


def who(number: int, name: str = "") -> dict[str, str]:
    return {"steam64": steam(number), "name": name}


def told(kind: str, at: float = T0 + 7, *, group: str = GROUP, **fields: Any) -> dict[str, Any]:
    """Una línea del registro del mod. `by` es quien lo hizo; `uid`, a quién le pasó."""
    return {"v": 1, "t": iso(at), "type": kind, "group": group, **fields}


def raised(at: float = T0 + 7, by: str = steam(1), start: int = 40, end: int = 100, days: float = 7):
    fields = {"by": by, "from": start, "to": end, "expires_at": int(at + days * DAY)}
    return told("flag_raised", at, **fields)


def moment(row: dict[str, Any]) -> dt.datetime:
    return dt.datetime.fromisoformat(row["at"].replace("Z", "+00:00"))


class ModBench(Bench):
    """`see` manda también los eventos del mod, desde donde diga el central."""

    cursor: Any = ""
    line = 0

    def batch(self, events: list[Any]) -> dict[str, Any]:
        self.line += len(events)
        end = f"events-20270115.jsonl:{self.line}" if events else self.cursor
        return {"after": self.cursor, "items": list(events), "cursor": end}

    def see(self, *groups: dict[str, Any], events=(), after: float = 10.0, **options: Any) -> None:
        options.setdefault("players", PEOPLE)
        answer = self.snapshot(*groups, mod_events=self.batch(events), **options)
        self.cursor = answer["mod_events_cursor"]
        self.clock.advance(after)

    def items(self, query: str = f"group_id={GROUP}", *, url: str = URL) -> list[dict[str, Any]]:
        """Las filas de una respuesta: la interfaz las vuelve a ordenar por `at` e `id`."""
        rows = super().items(query, url=url)
        assert rows == sorted(rows, key=lambda row: (moment(row), row["id"]), reverse=True)
        return rows

    def changes(self, query: str = f"group_id={GROUP}") -> list[dict[str, Any]]:
        """Los cambios, del más viejo al más nuevo, sin el registro inicial."""
        return [item for item in reversed(self.items(query)) if item["kind"] != "first_seen"]


@pytest.fixture
def bench(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    clock = Clock(T0)
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        yield ModBench(client, cfg, clock)


# -- el mismo cambio por los dos caminos ----------------------------------------

#: cambio -> (fotos de antes, fotos de después, evento, fila que tiene que quedar)
CHANGES: dict[str, tuple[list[Any], list[Any], dict[str, Any], dict[str, Any]]] = {
    "crear": (
        [],
        [group_row([ANA])],
        told("group_created", by=steam(1), how="placed", tier=1),
        {
            "kind": "created", "steam64": steam(1), "name": "Ana", "by": who(1, "Ana"), "how": "placed",
            "tier": 1, "leader": who(1, "Ana"), "members": [who(1, "Ana")],
        },
    ),
    "poner nombre": (
        [group_row([ANA], name=TEMP)],
        [group_row([ANA])],
        told("group_renamed", by=steam(1), name="Los Lobos"),
        {"kind": "renamed", "group_name": "Los Lobos", "by": who(1, "Ana"), "from": "", "to": "Los Lobos"},
    ),
    "entrar": (
        [group_row([ANA])],
        [group_row([ANA, BETO])],
        told("member_added", uid=steam(2), by=steam(2)),
        {"kind": "joined", "steam64": steam(2), "name": "Beto", "by": who(2, "Beto")},
    ),
    "salir": (
        [group_row([ANA, BETO])],
        [group_row([ANA])],
        told("member_removed", uid=steam(2), by=steam(2), reason="left"),
        {"kind": "left", "steam64": steam(2), "name": "Beto", "by": who(2, "Beto"), "reason": "left"},
    ),
    "expulsar": (
        [group_row([ANA, BETO])],
        [group_row([ANA])],
        told("member_removed", uid=steam(2), by=steam(1), reason="kicked"),
        {"kind": "left", "steam64": steam(2), "name": "Beto", "by": who(1, "Ana"), "reason": "kicked"},
    ),
    "expulsar desde el panel": (
        [group_row([ANA, BETO])],
        [group_row([ANA])],
        told("member_removed", uid=steam(2), by="admin", reason="admin"),
        {"kind": "left", "steam64": steam(2), "name": "Beto", "by": "admin", "reason": "admin"},
    ),
    "ceder el liderazgo": (
        [group_row([ANA, BETO])],
        [group_row([ANA, BETO], leader=2)],
        told("leader_changed", uid=steam(2), by=steam(1), **{"from": steam(1)}, reason="transferred"),
        {
            "kind": "leader", "steam64": steam(2), "name": "Beto", "by": who(1, "Ana"),
            "from": who(1, "Ana"), "reason": "transferred",
        },
    ),
    "mejorar": (
        [group_row([ANA], expires=T0 + DAY)],
        [group_row([ANA], expires=T0 + 7 * DAY, tier=2)],
        told("flag_upgraded", by=steam(1), **{"from": 1, "to": 2}),
        {"kind": "tier", "by": who(1, "Ana"), "from": 1, "to": 2},
    ),
    "subir la bandera": (
        [group_row([ANA], expires=T0 + 2 * DAY)],
        [group_row([ANA], expires=T0 + 7 * DAY)],
        raised(),
        {
            "kind": "flag_raised", "by": who(1, "Ana"), "percent_from": 40, "percent_to": 100,
            "to": iso(T0 + 7 + 7 * DAY),
        },
    ),
    "bajar la bandera": (
        [group_row([ANA], expires=T0 + 7 * DAY)],
        [group_row([ANA], expires=T0 + 2 * DAY)],
        told("flag_lowered", by=steam(9), **{"from": 100, "to": 30, "expires_at": int(T0 + 2 * DAY)}),
        {
            "kind": "flag_lowered", "by": who(9), "percent_from": 100, "percent_to": 30,
            "to": iso(T0 + 2 * DAY),
        },
    ),
    "disolver": (
        [group_row([ANA, BETO], tier=3)],
        [],
        told("group_dissolved", by=steam(1), reason="leader_destroy", name="Los Lobos", tier=3),
        {
            "kind": "dissolved", "group_name": "Los Lobos", "by": who(1, "Ana"), "reason": "leader_destroy",
            "tier": 3, "leader": who(1, "Ana"), "members": [who(1, "Ana"), who(2, "Beto")],
        },
    ),
}


@pytest.mark.parametrize("order", ["antes de la foto", "con la foto", "después de la foto"])
@pytest.mark.parametrize("change", CHANGES)
def test_a_change_told_twice_is_one_row_with_its_author(bench: ModBench, change: str, order: str):
    before, after, event, expected = CHANGES[change]
    bench.see(*before)
    if order == "antes de la foto":
        bench.see(*before, events=[event])
        bench.see(*after)
    elif order == "con la foto":
        bench.see(*after, events=[event])
    else:
        bench.see(*after)
        bench.see(*after, events=[event])
    bench.see(*after)
    (item,) = bench.changes()
    # La hora es la del mod, no la de la foto.
    assert (item["at"], item["not_before"]) == (iso(T0 + 7), None)
    row = {**item["data"], **{key: item[key] for key in ("kind", "steam64", "name", "group_name")}}
    assert {key: row.get(key) for key in expected} == expected


def test_what_happens_between_two_photos_is_not_lost(bench: ModBench):
    bench.see(group_row([ANA]))
    bench.see(
        group_row([ANA]),
        events=[
            told("member_added", T0 + 2, uid=steam(2), by=steam(2)),
            told("member_removed", T0 + 6, uid=steam(2), by=steam(1), reason="kicked"),
        ],
    )
    assert [(item["kind"], item["at"]) for item in bench.changes()] == [
        ("joined", iso(T0 + 2)),
        ("left", iso(T0 + 6)),
    ]


def test_the_leader_who_leaves_is_two_facts(bench: ModBench):
    bench.see(group_row([ANA, BETO]))
    bench.see(group_row([BETO]))
    out = {"by": steam(1), "reason": "leader_left", "from": steam(1)}
    bench.see(
        group_row([BETO]),
        events=[
            told("member_removed", uid=steam(1), by=steam(1), reason="left"),
            told("leader_changed", uid=steam(2), **out),
        ],
    )
    left, leader = bench.changes()
    assert (left["kind"], left["steam64"], left["data"]["by"]) == ("left", steam(1), who(1, "Ana"))
    assert (leader["kind"], leader["steam64"], leader["data"]["from"]) == ("leader", steam(2), who(1, "Ana"))


def test_the_last_member_leaving_also_ends_the_group(bench: ModBench):
    bench.see(group_row([ANA]))
    bench.see()
    bench.see(
        events=[
            told("member_removed", uid=steam(1), by=steam(1), reason="last_member"),
            told("group_dissolved", by=steam(1), reason="last_member", name="Los Lobos", tier=1),
        ],
    )
    assert [(item["kind"], item["group_name"]) for item in bench.changes()] == [
        ("left", "Los Lobos"),
        ("dissolved", "Los Lobos"),
    ]


def test_a_change_the_mod_does_not_tell_still_comes_from_the_photos(bench: ModBench):
    bench.see(group_row([ANA]))
    bench.see(group_row([ANA, BETO]), events=[told("member_added", uid=steam(3), by=steam(3))])
    joined = {item["steam64"]: item["data"] for item in bench.changes()}
    assert joined == {steam(2): {}, steam(3): {"by": who(3, "Carla")}}


def test_an_event_from_another_moment_is_another_change(bench: ModBench):
    bench.see(group_row([ANA, BETO]))
    bench.see(group_row([ANA]))
    bench.clock.advance(HOUR)
    again = told("member_removed", bench.clock() - 5, uid=steam(2), by=steam(1), reason="kicked")
    bench.see(group_row([ANA]), events=[again])
    assert [item["data"] for item in bench.changes()] == [{}, {"by": who(1, "Ana"), "reason": "kicked"}]


def test_after_a_gap_the_event_puts_the_exact_time(bench: ModBench):
    bench.see(group_row([ANA, BETO]), after=3 * HOUR)
    bench.see(group_row([ANA]))
    assert bench.changes()[0]["not_before"] == iso(T0)
    left = told("member_removed", T0 + HOUR, uid=steam(2), by=steam(2), reason="left")
    bench.see(group_row([ANA]), events=[left])
    (item,) = bench.changes()
    assert (item["at"], item["not_before"]) == (iso(T0 + HOUR), None)


# -- bandera --------------------------------------------------------------------


@pytest.mark.parametrize("photo_first", [True, False])
def test_a_save_in_the_middle_of_a_raise_does_not_count_twice(bench: ModBench, photo_first: bool):
    low, middle, full = (group_row([ANA], expires=T0 + days * DAY) for days in (2, 4, 7))
    event = raised(T0 + 5)
    bench.see(low)
    for events in ([], [event]) if photo_first else ([event], []):
        bench.see(middle, events=events)
    (item,) = bench.changes()
    # La caducidad es la que dijo el mod, no la del guardado a medias.
    assert item["data"]["to"] == iso(T0 + 5 + 7 * DAY)
    bench.see(full)
    assert bench.changes() == [item]
    assert (item["at"], item["data"]["by"]) == (iso(T0 + 5), who(1, "Ana"))


@pytest.mark.parametrize("photo_first", [True, False])
def test_two_players_raising_are_two_rows(bench: ModBench, photo_first: bool):
    before, after = (group_row([ANA, BETO], expires=T0 + days * DAY) for days in (2, 7))
    both = [raised(T0 + 3, steam(1), 40, 70), raised(T0 + 8, steam(2), 70, 100)]
    bench.see(before)
    for events in ([], both) if photo_first else (both, []):
        bench.see(after, events=events)
    bench.see(after)
    assert [item["data"]["by"]["name"] for item in bench.changes()] == ["Ana", "Beto"]


def test_lowering_and_raising_again_between_photos(bench: ModBench):
    full = group_row([ANA], expires=T0 + 7 * DAY)
    lowered = told("flag_lowered", T0 + 2, by=steam(1), **{"from": 100, "to": 0, "expires_at": int(T0 + DAY)})
    bench.see(full)
    bench.see(full, events=[lowered, raised(T0 + 8, start=0)])
    assert [item["kind"] for item in bench.changes()] == ["flag_lowered", "flag_raised"]


def test_the_new_expiry_of_an_upgraded_flag_is_not_a_raise(bench: ModBench):
    upgraded = told("flag_upgraded", by=steam(1), **{"from": 1, "to": 2})
    bench.see(group_row([ANA], expires=T0 + DAY))
    bench.see(group_row([ANA], expires=T0 + DAY, tier=2), events=[upgraded])
    bench.see(group_row([ANA], expires=T0 + 9 * DAY, tier=2))
    assert [item["kind"] for item in bench.changes()] == ["tier"]


def test_a_flag_that_nobody_moved_is_told_by_the_system(bench: ModBench):
    bench.see(group_row([ANA], expires=T0 + DAY))
    bench.see(group_row([ANA], expires=T0 + 7 * DAY), events=[raised(by="system")])
    assert [item["data"]["by"] for item in bench.changes()] == ["system"]


# -- grupo nuevo ------------------------------------------------------------------


@pytest.mark.parametrize("photo_first", [True, False])
def test_who_joins_a_new_group_before_its_first_photo_is_not_a_founder(bench: ModBench, photo_first: bool):
    events = [
        told("group_created", T0 + 2, by=steam(1), how="claimed", tier=2),
        told("member_added", T0 + 6, uid=steam(2), by=steam(2)),
    ]
    bench.see()
    for told_now in ([], events) if photo_first else (events, []):
        bench.see(group_row([ANA, BETO], tier=2), events=told_now)
    bench.see(group_row([ANA, BETO], tier=2))
    created, joined = bench.changes()
    assert (created["kind"], created["data"]["members"]) == ("created", [who(1, "Ana")])
    assert (joined["kind"], joined["steam64"]) == ("joined", steam(2))


def test_a_photo_between_two_events_of_a_new_group(bench: ModBench):
    created = told("group_created", T0 + 2, by=steam(1), how="placed", tier=1)
    joined = told("member_added", T0 + 6, uid=steam(2), by=steam(2))
    bench.see()
    bench.see(group_row([ANA, BETO]), events=[created])
    bench.see(group_row([ANA, BETO]), events=[joined])
    assert [(item["kind"], item["at"]) for item in bench.changes()] == [
        ("created", iso(T0 + 2)),
        ("joined", iso(T0 + 6)),
    ]


def test_the_final_name_reaches_what_happened_before_and_after_it(bench: ModBench):
    unnamed = group_row([ANA], name=TEMP, expires=T0 + DAY)
    bench.see()
    bench.see(unnamed, events=[told("group_created", T0 + 2, by=steam(1), how="placed", tier=1)])
    named = told("group_renamed", T0 + 12, by=steam(1), name="Los Lobos")
    # El mod todavía no ha guardado el nombre cuando ya se ha subido la bandera.
    bench.see(unnamed, events=[named, raised(T0 + 15)])
    bench.see(group_row([ANA], expires=T0 + 7 * DAY))
    assert [(item["kind"], item["group_name"]) for item in bench.changes()] == [
        ("created", "Los Lobos"),
        ("renamed", "Los Lobos"),
        ("flag_raised", "Los Lobos"),
    ]


def test_the_story_of_a_group_that_no_photo_ever_saw(bench: ModBench):
    bench.see()
    bench.see(
        events=[
            told("group_created", T0 + 1, by=steam(1), how="placed", tier=1),
            told("group_renamed", T0 + 3, by=steam(1), name="Los Lobos"),
            told("group_dissolved", T0 + 8, by="system", reason="flag_deleted", name="Los Lobos", tier=1),
        ],
    )
    created, renamed, dissolved = bench.changes()
    assert (created["name"], created["group_name"]) == ("Ana", "Los Lobos")
    assert renamed["data"] == {"by": who(1, "Ana"), "from": "", "to": "Los Lobos"}
    assert dissolved["data"] == {"by": "system", "reason": "flag_deleted", "tier": 1}


def test_the_end_of_an_unknown_group_keeps_the_name_of_the_event(bench: ModBench):
    bench.see(events=[told("group_dissolved", by="system", reason="orphan", name="Los Lobos", tier=2)])
    (item,) = bench.changes()
    assert (item["group_name"], item["data"]["tier"]) == ("Los Lobos", 2)


# -- lo que sabe cada camino ------------------------------------------------------


def only(*people: dict[str, Any]) -> list[dict[str, Any]]:
    """Los jugadores de una foto, cuando el agente no conoce a los demás."""
    return [player for player in PEOPLE if player["steam64"] in [person["steam64"] for person in people]]


def test_the_founder_does_not_take_the_name_of_the_next_leader(bench: ModBench):
    # Cuando llega la primera foto del grupo, Ana ya se lo ha dejado a Beto.
    group = group_row([BETO])
    bench.see(players=only(BETO))
    bench.see(group, players=only(BETO))
    founded = told("group_created", by=steam(1), how="placed", tier=1)
    bench.see(group, events=[founded], players=only(BETO))
    (created,) = bench.changes()
    assert (created["steam64"], created["name"]) == (steam(1), "")


def test_the_event_keeps_the_names_that_the_photo_knew(bench: ModBench):
    bench.see(group_row([ANA, BETO]))
    bench.see(group_row([BETO]), players=only(BETO))
    bench.see(group_row([BETO]), players=only(BETO))
    left = told("leader_changed", uid=steam(2), by=steam(1), **{"from": steam(1)}, reason="leader_left")
    bench.see(group_row([BETO]), events=[left], players=only(BETO))
    leader = next(item for item in bench.changes() if item["kind"] == "leader")
    assert leader["data"] == {"by": who(1, "Ana"), "from": who(1, "Ana"), "reason": "leader_left"}


def test_the_photo_fills_in_what_the_event_did_not_know(bench: ModBench):
    bench.see(players=[])
    bench.see(events=[told("group_created", by=steam(1), how="claimed", tier=1)], players=[])
    (created,) = bench.changes()
    assert (created["group_name"], created["name"], created["data"]["flag_expires_at"]) == ("", "", None)
    # El líder ya es otro y hay un miembro más: eso no pasó al crearlo.
    bench.see(group_row([ANA, BETO], leader=2, tier=2, expires=T0 + DAY))
    (created,) = bench.changes()
    assert (created["group_name"], created["name"]) == ("Los Lobos", "Ana")
    assert created["data"] == {
        "by": who(1, "Ana"), "how": "claimed", "tier": 1, "leader": who(1, "Ana"), "members": [who(1, "Ana")],
        "flag_expires_at": iso(T0 + DAY),
    }


def test_a_raise_does_not_take_the_place_of_the_lower_that_followed(bench: ModBench):
    for days in (1, 7, 3):
        bench.see(group_row([ANA], expires=T0 + days * DAY))
    now = group_row([ANA], expires=T0 + 3 * DAY)

    def moves() -> list[tuple[str, Any]]:
        return [(item["kind"], item["data"].get("by")) for item in bench.changes()]

    # La bajada todavía está en la memoria del mod: su línea llega después.
    bench.see(now, events=[raised(T0 + 7)])
    assert moves() == [("flag_raised", who(1, "Ana")), ("flag_lowered", None)]
    lowered = told("flag_lowered", T0 + 17, by=steam(2), **{"from": 100, "to": 40}, expires_at=int(T0 + 3 * DAY))
    bench.see(now, events=[lowered])
    assert moves() == [("flag_raised", who(1, "Ana")), ("flag_lowered", who(2, "Beto"))]


def test_a_change_that_repeats_takes_its_own_author(bench: ModBench):
    for people in ([ANA], [ANA, BETO], [ANA], [ANA, BETO]):
        bench.see(group_row(people))
    first = told("member_added", T0 + 7, uid=steam(2), by=steam(2))
    bench.see(group_row([ANA, BETO]), events=[first])
    assert [(item["kind"], "by" in item["data"]) for item in bench.changes()] == [
        ("joined", True), ("left", False), ("joined", False),
    ]


# -- entrega: reenvíos, reinicios y versiones anteriores -------------------------


KICK = told("member_removed", uid=steam(2), by=steam(1), reason="kicked")


def test_a_resent_batch_is_not_stored_twice(bench: ModBench):
    bench.see(group_row([ANA, BETO]))
    batch = bench.batch([KICK, raised(T0 + 8)])
    first = bench.snapshot(group_row([ANA]), mod_events=batch)
    # Se perdió la respuesta: el agente repite desde el cursor que tenía, y con algo más.
    longer = {**batch, "items": [*batch["items"], raised(T0 + 9)], "cursor": "events-20270115.jsonl:3"}
    second = bench.snapshot(group_row([ANA]), mod_events=longer)
    assert second["mod_events_cursor"] == first["mod_events_cursor"] == batch["cursor"]
    assert len(bench.changes()) == 2


def test_a_restart_of_the_central_goes_on_where_it_was(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    clock = Clock(T0)
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        bench = ModBench(client, cfg, clock)
        bench.see(group_row([ANA, BETO]))
        bench.see(group_row([ANA, BETO]), events=[KICK])
        cursor = bench.cursor
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        bench = ModBench(client, cfg, clock)
        assert bench.snapshot(group_row([ANA]))["mod_events_cursor"] == cursor
        assert [item["data"].get("by") for item in bench.changes()] == [who(1, "Ana")]


def test_an_agent_that_knows_nothing_about_this_works_as_always(bench: ModBench):
    assert bench.snapshot(group_row([ANA, BETO]))["mod_events_cursor"] == ""
    bench.clock.advance(10)
    bench.snapshot(group_row([ANA]))
    assert [(item["kind"], item["data"]) for item in bench.changes()] == [("left", {})]


def test_a_failure_with_the_events_does_not_reject_the_photo(bench: ModBench, monkeypatch):
    bench.see(group_row([ANA, BETO]))
    history = bench.central.history
    apply = history._apply_mod_change
    calls: list[int] = []

    def breaks_at_the_second(*args: Any) -> None:
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk I/O error")
        apply(*args)

    monkeypatch.setattr(history, "_apply_mod_change", breaks_at_the_second)
    batch = bench.batch([KICK, raised(T0 + 8)])
    assert bench.snapshot(group_row([ANA]), mod_events=batch)["mod_events_cursor"] is None
    # Nada a medias: lo que hay es lo que dedujo la foto, y el lote entra entero después.
    assert [(item["kind"], item["data"]) for item in bench.changes()] == [("left", {})]
    assert bench.snapshot(group_row([ANA]))["mod_events_cursor"] == ""
    bench.snapshot(group_row([ANA]), mod_events=batch)
    assert [item["data"]["by"]["name"] for item in bench.changes()] == ["Ana", "Ana"]


def test_the_history_of_a_previous_version_gets_the_new_column(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    clock = Clock(T0)
    insert = (
        "INSERT INTO group_events (server_id, group_id, at, not_before, kind, group_name, steam64, name, data) "
        "VALUES ('nexo-1', ?, ?, NULL, 'left', 'Los Lobos', ?, 'Beto', '{}')"
    )
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        ModBench(client, cfg, clock).see(group_row([ANA]))
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("ALTER TABLE group_events DROP COLUMN source")
        conn.execute(insert, (GROUP, T0 + 9, steam(2)))
    with central_client(cfg, principal(owner=True), clock=clock) as client:
        bench = ModBench(client, cfg, clock)
        bench.see(group_row([ANA]), events=[KICK])
        assert [item["data"].get("reason") for item in bench.changes()] == ["kicked"]
        # Y si se vuelve a la versión anterior, sigue pudiendo escribir.
        with sqlite3.connect(cfg.db_path) as conn:
            conn.execute(insert, (GROUP, T0 + HOUR, steam(3)))
        assert len(bench.changes()) == 2


def test_each_server_has_its_own_events(bench: ModBench):
    batch = bench.batch([KICK])
    for server_id in ("nexo-1", "nexo-2"):
        bench.snapshot(group_row([ANA, BETO]), server_id=server_id)
    bench.snapshot(group_row([ANA, BETO]), server_id="nexo-2", mod_events=batch)
    assert bench.changes() == []
    assert bench.snapshot(group_row([ANA, BETO]))["mod_events_cursor"] == ""
    other = bench.items(url=URL.replace("nexo-1", "nexo-2"))
    assert [item["kind"] for item in other] == ["left", "first_seen"]


@pytest.mark.parametrize("skew", [-3 * HOUR, 3 * HOUR])
def test_a_server_with_the_wrong_time_is_corrected(bench: ModBench, skew: float):
    bench.see(group_row([ANA, BETO]))
    event = told("member_removed", T0 + 7 + skew, uid=steam(2), by=steam(1), reason="kicked")
    bench.see(group_row([ANA]), events=[event], sent_at=bench.clock() + skew)
    (item,) = bench.changes()
    assert (item["at"], item["data"]["reason"]) == (iso(T0 + 7), "kicked")


# -- eventos incompletos o mal formados -------------------------------------------

_no_group = told("member_removed", uid=steam(2), by=steam(1), reason="kicked")
del _no_group["group"]
BAD: dict[str, Any] = {
    "no es un objeto": 7,
    "otra versión": {**KICK, "v": 2},
    "versión true": {**KICK, "v": True},
    "sin grupo": _no_group,
    "sin hora": {**KICK, "t": None},
    "tipo desconocido": told("group_teleported", by=steam(1)),
    "sin miembro": told("member_removed", by=steam(1), reason="kicked"),
    "miembro que no es un Steam64": told("member_removed", uid="Beto", by=steam(1)),
    "creado por nadie": told("group_created", how="placed", tier=1),
    "sin nombre": told("group_renamed", by=steam(1)),
    "nombre que no es texto": told("group_renamed", by=steam(1), name=["Lobos"]),
    "nivel true": told("flag_upgraded", by=steam(1), **{"from": True, "to": 2}),
    "sin niveles": told("flag_upgraded", by=steam(1)),
}


@pytest.mark.parametrize("bad", BAD)
def test_a_broken_event_is_skipped_and_the_next_one_is_not(bench: ModBench, bad: str):
    bench.see(group_row([ANA, BETO]))
    bench.see(group_row([ANA, BETO]), events=[BAD[bad], raised()])
    assert [item["kind"] for item in bench.changes()] == ["flag_raised"]
    assert bench.cursor == "events-20270115.jsonl:2"


def test_what_an_event_does_not_say_stays_as_the_photo_told_it(bench: ModBench):
    bench.see(group_row([ANA], expires=T0 + 2 * DAY))
    bench.see(group_row([ANA], expires=T0 + 7 * DAY))
    odd = {"by": {"steam64": steam(1)}, "from": "40", "to": True, "expires_at": 0, "reason": 3}
    bench.see(group_row([ANA], expires=T0 + 7 * DAY), events=[told("flag_raised", **odd)])
    (item,) = bench.changes()
    assert item["at"] == iso(T0 + 7)
    assert item["data"] == {"from": iso(T0 + 2 * DAY), "to": iso(T0 + 7 * DAY)}


@pytest.mark.parametrize(
    "batch",
    [
        {},
        {"after": "", "items": None, "cursor": "events-20270115.jsonl:1"},
        {"after": "", "items": [KICK], "cursor": None},
        {"after": None, "items": [KICK], "cursor": "events-20270115.jsonl:1"},
        {"items": [KICK], "cursor": "events-20270115.jsonl:1"},
        {"after": "events-20270101.jsonl:9", "items": [KICK], "cursor": "events-20270115.jsonl:1"},
    ],
)
def test_a_batch_that_does_not_follow_is_ignored(bench: ModBench, batch: dict[str, Any]):
    bench.see(group_row([ANA, BETO]))
    assert bench.snapshot(group_row([ANA, BETO]), mod_events=batch)["mod_events_cursor"] == ""
    assert bench.changes() == []


@pytest.mark.parametrize("value", [[], "x", 1, True])
def test_mod_events_has_to_be_an_object(bench: ModBench, value: Any):
    body = {**snapshot_payload("nexo-1"), "mod_events": value}
    response = bench.client.post("/agent/v1/snapshot", json=body, headers=bearer(TOKEN_A))
    assert response.status_code == 400


# -- consulta ---------------------------------------------------------------------


def test_a_late_event_takes_its_place_by_date_in_the_pages(bench: ModBench):
    groups = (group_row([ANA]), group_row([CARLA], group_id=OTHER_GROUP))
    bench.see(*groups)
    joins = [told("member_added", T0 + n * HOUR, uid=steam(10 + n), by=steam(10 + n)) for n in (3, 1, 2, 5, 4)]
    bench.clock.advance(6 * HOUR)
    for join in joins:
        bench.see(*groups, events=[join])
    seen: list[str] = []
    before = ""
    while True:
        page = bench.client.get(f"{URL}?group_id={GROUP}&limit=2{before}").json()
        assert len(page["items"]) <= 2
        seen += [item["at"] for item in page["items"] if item["kind"] == "joined"]
        if page["next_before"] is None:
            break
        before = f"&before={page['next_before']}"
    assert seen == [iso(T0 + n * HOUR) for n in (5, 4, 3, 2, 1)]


def test_completing_the_last_row_of_a_page_does_not_hide_the_ones_behind(bench: ModBench):
    everybody = [ANA, BETO, CARLA]
    for groups in ([ANA], [ANA, BETO], everybody):
        bench.see(group_row(groups))
    bench.see(group_row(everybody, leader=2))
    bench.see(group_row(everybody, leader=2, tier=2))
    page = bench.client.get(f"{URL}?limit=2").json()
    assert [item["kind"] for item in page["items"]] == ["tier", "leader"]
    # El mod tardó en guardar al líder nuevo: lo era desde antes de que entrara Carla.
    led = told("leader_changed", T0 + 12, uid=steam(2), by=steam(1), **{"from": steam(1)}, reason="transferred")
    bench.see(group_row(everybody, leader=2, tier=2), events=[led])
    rest = bench.client.get(f"{URL}?before={page['next_before']}").json()
    assert [item["kind"] for item in rest["items"]] == ["joined", "leader", "joined", "first_seen"]


def test_filter_by_player_finds_what_they_did(bench: ModBench):
    bench.see(group_row([ANA, BETO, CARLA]))
    bench.see(group_row([ANA, CARLA]), events=[KICK])
    assert [item["kind"] for item in bench.items(f"steam64={steam(1)}")] == ["left", "first_seen"]
    assert [item["kind"] for item in bench.items(f"steam64={steam(3)}")] == ["first_seen"]


def test_the_state_says_when_an_event_completed_the_history(bench: ModBench):
    def revision() -> int:
        return bench.client.get("/api/servers/nexo-1/state").json()["group_history_rev"]

    bench.see(group_row([ANA, BETO]))
    bench.see(group_row([ANA]))
    before = revision()
    bench.see(group_row([ANA]))
    assert revision() == before
    bench.see(group_row([ANA]), events=[KICK])
    assert revision() != before
