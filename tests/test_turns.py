"""Lo que escribe a petición de alguien va en un hilo aparte y de uno en uno (`sgpanel/turns.py`).

Si el disco se para, espera quien ha pedido algo que escribe; a los demás se les contesta. Que ninguna
ruta escriba desde el bucle de eventos lo vigila `writes_on_the_loop` (conftest) en todas las pruebas.
"""

from __future__ import annotations

import asyncio
import inspect
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from sgpanel import sessions
from sgpanel.app import create_app
from sgpanel.turns import run_in_turn

from .central_helpers import TOKEN_A, bearer, central_client, make_central_config, principal, snapshot_payload
from .conftest import ROOT
from .test_authcore import MEMBER, NOW, OWNER, build_app, open_steam_session, seed_user, steam_config
from .test_session_check import CSRF, Call


@pytest.mark.parametrize(
    "method, path, slow, status",
    [("POST", "/logout", "close", 303), ("GET", "/api/me/sessions", "history", 200), ("GET", "/api/sessions", "history", 200)],
)
def test_mientras_una_peticion_espera_al_disco_se_contesta_a_los_demas(tmp_path: Path, monkeypatch, method, path, slow, status):
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    seed_user(cfg.db_path, OWNER, "Dueño")
    waiting, _ = open_steam_session(cfg.db_path, OWNER, now=NOW)
    staying, _ = open_steam_session(cfg.db_path, MEMBER, now=NOW)
    started, disk = threading.Event(), threading.Event()
    real = getattr(sessions, slow)

    def on_a_stopped_disk(*args, **kwargs):
        started.set()
        disk.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(sessions, slow, on_a_stopped_disk)

    async def main() -> None:
        async with app.router.lifespan_context(app):
            held = Call(app, method, path, token=waiting, csrf=CSRF)
            try:
                assert await asyncio.to_thread(started.wait, 10)
                for other in ("/", "/login", "/api/me", "/api/state"):
                    call = Call(app, "GET", other, token=staying)
                    assert await call.reply() == 200, other
                    await call.finish()
                assert not held.task.done()
            finally:
                disk.set()
            assert await held.reply() == status
            await held.finish()

    asyncio.run(main())


def test_dos_acciones_a_la_vez_van_una_detras_de_otra():
    """Entre lo que una comprueba y lo que escribe no se cuela otra: dos clics seguidos no son dos órdenes."""
    orders: list[str] = []
    both_inside = threading.Barrier(2)

    def order() -> str:
        if orders:
            return "ya hay una"
        try:
            both_inside.wait(0.3)
        except threading.BrokenBarrierError:
            pass  # está sola, como debe ser
        orders.append("orden")
        return "creada"

    async def main() -> list[str]:
        return await asyncio.gather(run_in_turn(order), run_in_turn(order))

    assert asyncio.run(main()) == ["creada", "ya hay una"]


@pytest.mark.parametrize("config", [make_central_config, steam_config])
def test_ninguna_accion_va_a_los_hilos_sueltos(tmp_path: Path, config):
    """Un `def` en un router corriente correría en 40 hilos a la vez: las acciones van en `ActionRoute`."""
    app = create_app(config(tmp_path), queued_poll_interval=None, incidents_interval=0)
    actions = [r for r in app.routes if isinstance(r, APIRoute) and r.methods - {"GET", "HEAD"}]
    assert len(actions) > 10
    assert [r.path for r in actions if not inspect.iscoroutinefunction(r.endpoint)] == []


def test_lo_guardado_se_lee_mientras_otro_escribe(tmp_path: Path):
    """Quien guarda la foto de un agente tiene su cerrojo hasta que el disco contesta: las lecturas no lo esperan."""
    with central_client(make_central_config(tmp_path), principal(owner=True)) as client:
        sent = client.post("/agent/v1/snapshot", json=snapshot_payload("nexo-1"), headers=bearer(TOKEN_A))
        assert sent.status_code == 200
        central = client.app.state.central
        with ThreadPoolExecutor(1) as reader, central.store._lock, central.history._lock:
            for name in ("state", "map", "group-history"):
                path = f"/api/servers/nexo-1/{name}"
                assert reader.submit(client.get, path).result(10).status_code == 200, path


def test_escribir_desde_el_bucle_se_ve(tmp_path: Path, writes_on_the_loop):
    """La vigilancia de `conftest` funciona: aquí hay una ruta que escribe donde no debe."""
    module: dict = {}
    source = "async def route(conn):\n    conn.execute('CREATE TABLE t (x)')\n"
    exec(compile(source, str(ROOT / "sgpanel" / "bad_route.py"), "exec"), module)
    conn = sqlite3.connect(str(tmp_path / "t.db"))
    try:
        asyncio.run(module["route"](conn))
    finally:
        conn.close()
    assert writes_on_the_loop == ["bad_route.py, route: CREATE TABLE t (x)"]
    writes_on_the_loop.clear()
