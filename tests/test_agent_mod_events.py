"""Los eventos de grupo del mod, del `.jsonl` del servidor al historial del central.

`mod_events` de la foto (`docs/AGENT-PROTOCOL.md`): el agente los manda solo si el
central los pide, desde el cursor que este le contesta.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from sgpanel import audit
from sgpanel.agent import snapshot as snapshot_module
from sgpanel.agent.config import AgentConfig
from sgpanel.agent.runner import AgentRunner, HttpResponse
from sgpanel.agent.snapshot import SnapshotBuilder
from sgpanel.sources import events as events_source
from sgpanel.sources.events import GROUP_TYPES, EventsTailer

from .agentfake import FakePanel, FakeTransport, json_response
from .central_helpers import TOKEN_A, bearer, central_client, make_central_config, online_player, principal
from .chatty_helpers import Clock
from .conftest import FIXTURES, make_config

NOW = dt.datetime(2026, 12, 10, 12, 0, 0, tzinfo=dt.timezone.utc).timestamp()
AGENT = AgentConfig(
    id="machine-a",
    central_url="https://central.example.org",
    server_id="nexo-1",
    publish_seconds=5,
    token=TOKEN_A,
)
ALL_TYPES = (FIXTURES / "events" / "all-types.jsonl").read_text(encoding="utf-8").splitlines()
GROUP = "grp_167104_167104_96732_000002"
ANA, BETO = "76561190000000001", "76561190000000002"


def line(kind: str, number: int = 0, **fields: Any) -> str:
    stamp = dt.datetime.fromtimestamp(NOW + number, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return json.dumps({"v": 1, "t": stamp, "type": kind, "group": GROUP, "n": number, **fields})


class ModLog:
    """Un servidor con su agente: `write` añade líneas al registro del mod."""

    def __init__(self, tmp_path: Path) -> None:
        self.profile = tmp_path / "profile"
        self.folder = self.profile / "SimpleGroup" / "events"
        self.folder.mkdir(parents=True)
        self.cfg = make_config(tmp_path / "agent", profile_dir=self.profile)
        self.builder = SnapshotBuilder(clock=lambda: NOW)
        self.start()

    def start(self) -> None:
        audit.init_db(self.cfg.db_path)
        self.panel = FakePanel(self.cfg)
        self.panel.events = EventsTailer(self.profile, self.cfg.db_path, now_fn=lambda: NOW)

    def write(self, *lines: str, day: str = "20261210", mode: str = "a") -> Path:
        path = self.folder / f"events-{day}.jsonl"
        with path.open(mode, encoding="utf-8", newline="\n") as handle:
            handle.writelines(text + "\n" for text in lines)
        return path

    def batch(self, after: str = "") -> dict[str, Any]:
        return self.builder.build(self.panel, AGENT, mod_after=after)["mod_events"]


@pytest.fixture
def server(tmp_path: Path) -> ModLog:
    return ModLog(tmp_path)


def numbers(batch: dict[str, Any]) -> list[int]:
    return [item["n"] for item in batch["items"]]


# -- lo que manda el agente ----------------------------------------------------


def test_nothing_is_sent_until_the_central_asks(server: ModLog) -> None:
    server.write(line("member_added", uid=BETO, by=BETO))
    assert "mod_events" not in server.builder.build(server.panel, AGENT)


def test_only_what_happens_to_groups_is_sent_as_the_mod_wrote_it(server: ModLog) -> None:
    server.write(*ALL_TYPES)
    batch = server.batch()
    assert batch["after"] == ""
    assert batch["items"] == [json.loads(text) for text in ALL_TYPES if json.loads(text)["type"] in GROUP_TYPES]
    assert {item["type"] for item in batch["items"]} == set(GROUP_TYPES)


def test_it_goes_on_from_the_cursor_and_a_resend_is_the_same(server: ModLog) -> None:
    server.write(line("group_created", 1), line("build_blocked", 2, uid=BETO))
    first = server.batch()
    assert numbers(first) == [1]
    assert server.batch() == first
    assert server.batch(first["cursor"]) == {"after": first["cursor"], "items": [], "cursor": first["cursor"]}
    # Lo que no es de grupos también mueve el cursor, para no volver a mirarlo.
    server.write(line("build_blocked", 3, uid=BETO))
    idle = server.batch(first["cursor"])
    assert idle["items"] == [] and idle["cursor"] != first["cursor"]
    server.write(line("group_renamed", 4, name="Los Lobos"))
    assert numbers(server.batch(idle["cursor"])) == [4]


def test_a_long_backlog_goes_in_order_over_several_photos(server: ModLog, monkeypatch) -> None:
    monkeypatch.setattr(snapshot_module, "EVENTS_LIMIT", 4)
    server.write(*(line("flag_raised", n) for n in range(6)), day="20261209")
    server.write(*(line("flag_lowered", n) for n in range(6, 9)), day="20261210")
    seen: list[int] = []
    cursor = ""
    for size in (4, 4, 1, 0):
        batch = server.batch(cursor)
        assert len(batch["items"]) == size
        seen += numbers(batch)
        cursor = batch["cursor"]
    assert seen == list(range(9))


def test_an_unfinished_line_waits_for_its_end(server: ModLog) -> None:
    path = server.write(line("group_created", 1))
    text = line("group_renamed", 2, name="Los Lobos")
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text[:30])
    first = server.batch()
    assert numbers(first) == [1]
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text[30:] + "\n")
    assert numbers(server.batch(first["cursor"])) == [2]


def test_the_cursor_outlives_the_database_of_the_agent(server: ModLog) -> None:
    server.write(line("group_created", 1), line("group_renamed", 2, name="Los Lobos"))
    cursor = server.batch()["cursor"]
    server.write(line("flag_raised", 3))
    server.cfg.server.data_dir = server.profile.parent / "agent-new"
    server.start()
    assert numbers(server.batch(cursor)) == [3]


def test_a_log_that_starts_again_is_read_from_the_beginning(server: ModLog) -> None:
    server.write(*(line("flag_raised", n) for n in range(5)))
    cursor = server.batch()["cursor"]
    server.write(line("group_created", 9), mode="w")
    assert numbers(server.batch(cursor)) == [9]


def test_a_log_that_starts_again_and_grows_past_the_last_line_read(server: ModLog) -> None:
    server.write(line("group_created", 1), line("flag_raised", 2, by="x" * 60))
    cursor = server.batch()["cursor"]
    # Más corto que antes, pero ya más largo que el sitio donde empezaba la última línea leída.
    server.write(line("group_created", 3, by="x" * 9), line("flag_raised", 4), mode="w")
    assert numbers(server.batch(cursor)) == [3, 4]


@pytest.mark.parametrize("cursor", ["x", "central:1", "events-20261210.jsonl", "events-20261210.jsonl:-4", ":3"])
def test_an_unknown_cursor_starts_from_the_beginning(server: ModLog, cursor: str) -> None:
    server.write(line("group_created", 1))
    assert numbers(server.batch(cursor)) == [1]


def test_without_the_log_there_is_nothing_to_send(server: ModLog) -> None:
    server.folder.rmdir()
    assert server.batch() == {"after": "", "items": [], "cursor": ""}


def test_a_failure_reading_the_log_does_not_stop_the_photo(server: ModLog, monkeypatch) -> None:
    def broken() -> None:
        raise OSError("disco")

    monkeypatch.setattr(server.panel.events, "poll", broken)
    assert server.batch("events-20261210.jsonl:7") == {
        "after": "events-20261210.jsonl:7", "items": [], "cursor": "events-20261210.jsonl:7",
    }


def test_two_threads_reading_at_once_count_each_line_once(server: ModLog, monkeypatch) -> None:
    """Las incidencias y la foto leen el registro cada una desde su hilo."""
    tailer = server.panel.events
    parse = events_source.parse_event_line

    def slowly(text: str) -> Any:
        time.sleep(0.01)  # da tiempo a que el otro hilo entre a la vez
        return parse(text)

    monkeypatch.setattr(events_source, "parse_event_line", slowly)
    server.write(line("group_created", 1), "{rota", line("flag_raised", 2))
    threads = [threading.Thread(target=tailer.poll, args=(NOW,)) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert numbers(server.batch()) == [1, 2]
    assert tailer.skipped == 1


# -- el cursor va y viene con las respuestas -------------------------------------


def runner(server: ModLog, transport: Any) -> AgentRunner:
    return AgentRunner(
        server.cfg, AGENT, server.panel, transport=transport, clock=lambda: NOW, sleep=lambda _seconds: None
    )


def test_the_agent_follows_the_cursor_of_the_central(server: ModLog) -> None:
    server.write(line("group_created", 1), line("flag_raised", 2))
    end = server.batch()["cursor"]
    answers = [{"mod_events_cursor": ""}, {"mod_events_cursor": end}, {"mod_events_cursor": None}, {}]
    transport = FakeTransport([json_response({"ok": True, "events_cursor": None, **answer}) for answer in answers])
    agent = runner(server, transport)
    for _ in answers:
        assert agent.publish_once() is True
    bodies = [call[2] for call in transport.calls]
    assert "mod_events" not in bodies[0]
    assert (bodies[1]["mod_events"]["after"], numbers(bodies[1]["mod_events"])) == ("", [1, 2])
    assert bodies[2]["mod_events"] == {"after": end, "items": [], "cursor": end}
    # El central ha dejado de pedirlos (null): no se mandan hasta que los vuelva a pedir.
    assert "mod_events" not in bodies[3]


def test_a_previous_central_gets_the_same_photo_as_always(server: ModLog) -> None:
    server.write(line("group_created", 1))
    transport = FakeTransport([json_response({"ok": True, "events_cursor": "central:1"}) for _ in range(3)])
    agent = runner(server, transport)
    for _ in range(3):
        agent.publish_once()
    assert all("mod_events" not in call[2] for call in transport.calls)


# -- de punta a punta -------------------------------------------------------------


class CentralTransport:
    """Transporte del agente contra la app del central, sin red."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def request(self, method, url, *, token, body=None, params=None, timeout=0) -> HttpResponse:
        response = self.client.request(
            method, urlsplit(url).path, json=body, params=params, headers=bearer(token)
        )
        return HttpResponse(response.status_code, response.content)


def test_every_type_of_the_contract_reaches_the_history(server: ModLog, tmp_path: Path) -> None:
    server.write(*ALL_TYPES)
    server.panel.state["players"] = [online_player(ANA, name="Ana"), online_player(BETO, name="Beto")]
    central = make_central_config(tmp_path / "central")
    with central_client(central, principal(owner=True), clock=Clock(NOW)) as client:
        agent = runner(server, CentralTransport(client))
        for _ in range(3):
            assert agent.publish_once() is True
        body = client.get("/api/servers/nexo-1/group-history", params={"group_id": GROUP}).json()
    ana, beto = {"steam64": ANA, "name": "Ana"}, {"steam64": BETO, "name": "Beto"}
    rows = [(item["at"][11:19], item["kind"], item["name"], item["data"]) for item in reversed(body["items"])]
    assert rows == [
        ("11:00:00", "created", "Ana", {
            "by": ana, "how": "placed", "tier": 1, "leader": ana, "members": [ana], "flag_expires_at": None,
        }),
        ("11:00:20", "renamed", "", {"by": ana, "from": "", "to": "Los Lobos"}),
        ("11:02:00", "flag_raised", "", {
            "by": ana, "from": None, "to": "2026-12-17T11:02:00Z", "percent_from": 40, "percent_to": 100,
        }),
        ("11:05:00", "joined", "Beto", {"by": beto}),
        ("11:10:00", "leader", "Beto", {"by": ana, "from": ana, "reason": "transferred"}),
        ("11:20:00", "tier", "", {"by": beto, "from": 1, "to": 2}),
        ("11:30:00", "flag_lowered", "", {
            "by": ana, "from": None, "to": "2026-12-14T20:00:00Z", "percent_from": 100, "percent_to": 60,
        }),
        ("11:40:00", "left", "Ana", {"by": beto, "reason": "kicked"}),
        ("11:50:00", "dissolved", "", {"by": beto, "reason": "leader_destroy", "tier": 2}),
    ]
    assert {item["group_name"] for item in body["items"]} == {"Los Lobos"}
