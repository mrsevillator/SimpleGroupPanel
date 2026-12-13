"""Arranque y parada de Chatty en el `lifespan` (test 33 del plan base).

Con `enabled = false` (el defecto) no arranca ningún hilo. Con `enabled = true`
y un IRC falso, los dos hilos arrancan y se paran al cerrar el cliente.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from starlette.testclient import TestClient

from sgpanel.app import create_app

from .central_helpers import NoSteamGet, make_central_config, principal, PrincipalMiddleware
from .chatty_helpers import FakeIrc, irc_factory

CHATTY_THREADS = ("sgpanel-chatty-irc", "sgpanel-chatty-poll")


def _app(tmp_path: Path, *, enabled: bool, factory=None):
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": enabled}})
    app = create_app(cfg, queued_poll_interval=None, incidents_interval=0)
    app.state.steam_get = NoSteamGet()
    app.state.name_spawn = lambda job: job()
    app.state.cftools_name_spawn = lambda job: None
    if factory is not None:
        app.state.chatty_irc_factory = factory
    app.add_middleware(PrincipalMiddleware, who=principal(owner=True))
    return cfg, app


def _chatty_threads() -> list[threading.Thread]:
    return [item for item in threading.enumerate() if item.name in CHATTY_THREADS]


def _wait_for(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_con_enabled_false_no_arranca_ningun_hilo(tmp_path: Path):
    cfg, app = _app(tmp_path, enabled=False)
    with TestClient(app, base_url="https://testserver") as client:
        central = client.app.state.central
        assert central.chatty.running is False
        assert _chatty_threads() == []
        assert client.get("/api/chatty/channels").json() == {"enabled": False, "channels": []}
    assert _chatty_threads() == []


def test_con_enabled_true_arranca_y_para_los_dos_hilos(tmp_path: Path):
    instances: list[FakeIrc] = []
    cfg, app = _app(tmp_path, enabled=True, factory=irc_factory(instances))
    with TestClient(app, base_url="https://testserver") as client:
        central = client.app.state.central
        assert central.chatty.running is True
        assert _wait_for(lambda: len(_chatty_threads()) == 2), _chatty_threads()
        # El hilo de IRC se conecta y se registra (sin red: es el doble).
        assert _wait_for(lambda: bool(instances)), "no se intentó conectar"
        fake = instances[0]
        assert _wait_for(lambda: any(line.startswith("NICK ") for line in fake.sent))
        assert any(line.startswith("CAP REQ") for line in fake.sent)
    assert _chatty_threads() == []
    assert app.state.central.chatty.running is False
