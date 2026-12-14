"""Apagado del pool de `audit.connect` con trabajo de fondo en marcha (Sol R1, P2-1).

El `lifespan` cancela sus tareas y después vacía el pool. Cancelar
`await asyncio.to_thread(...)` no para el hilo: un barrido o un sondeo que aún
corría volvía a abrir la BD tras el vaciado y, en Windows, `panel.db` quedaba
abierto hasta que salía el proceso. `background.to_thread_waiting` hace que la
cancelación espere al hilo.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from sgpanel import audit, background, incidents, inventory
from sgpanel.app import PURGE_STATE_KEY, create_app
from sgpanel.config import Config


def test_apagado_durante_el_barrido_libera_el_fichero(tmp_path: Path, monkeypatch) -> None:
    """El barrido real queda pausado justo antes de escribir; tras el apagado, `panel.db` se puede borrar."""
    cfg = Config(path=tmp_path / "panel.toml")
    cfg.server.data_dir = tmp_path / "data"
    cfg.dayz.profile_dir = tmp_path
    cfg.auth.mode = "steam"
    cfg.auth.owner_steam64 = ("76561190000000001",)
    first_day = 1_800_000_000.0
    next_day = first_day + 86_400
    next_day_key = str(int(next_day // 86_400))
    original_set_state = audit.set_state

    async def run_lifespan() -> None:
        loop = asyncio.get_running_loop()
        paused = asyncio.Event()
        stop = asyncio.Event()
        finished_write = asyncio.Event()
        allow_write = threading.Event()
        now = first_day

        def delayed_set_state(db, key, value):
            if (key, value) != (PURGE_STATE_KEY, next_day_key):
                return original_set_state(db, key, value)
            loop.call_soon_threadsafe(paused.set)
            try:
                if not allow_write.wait(timeout=10):
                    raise TimeoutError("el test no liberó el barrido")
                return original_set_state(db, key, value)
            finally:
                loop.call_soon_threadsafe(finished_write.set)

        monkeypatch.setattr(audit, "set_state", delayed_set_state)
        app = create_app(
            cfg, clock=lambda: now, queued_poll_interval=None,
            incidents_interval=0, sweep_interval=0.01,
        )

        async def serve() -> None:
            nonlocal now
            async with app.router.lifespan_context(app):
                now = next_day
                await stop.wait()

        service = asyncio.create_task(serve())
        try:
            await asyncio.wait_for(paused.wait(), timeout=10)
            stop.set()
            # El apagado espera al barrido: no acaba mientras la escritura sigue pausada.
            await asyncio.wait({service}, timeout=0.5)
            assert not service.done(), "el apagado no esperó al barrido en curso"
        finally:
            allow_write.set()
            stop.set()
            await asyncio.wait_for(service, timeout=10)
        assert finished_write.is_set(), "el barrido seguía en marcha al acabar el apagado"

    try:
        asyncio.run(run_lifespan())
        if os.name == "nt":
            cfg.db_path.unlink()  # PermissionError [WinError 32] si sigue abierto
        else:
            with closing(sqlite3.connect(cfg.db_path, timeout=0)) as observer:
                assert observer.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
    finally:
        audit.close_pool(cfg.db_path)


# -- background.to_thread_waiting -------------------------------------------


def _blocking_job(started: threading.Event, release: threading.Event, done: list[str], result="ok"):
    def job():
        started.set()
        if not release.wait(timeout=10):
            raise TimeoutError("el test no liberó el hilo")
        done.append("fin")
        if isinstance(result, BaseException):
            raise result
        return result

    return job


async def _wait_thread_event(event: threading.Event) -> None:
    for _ in range(1000):
        if event.is_set():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("el hilo no arrancó")


def test_devuelve_el_resultado_y_propaga_la_excepcion() -> None:
    async def main() -> None:
        assert await background.to_thread_waiting(lambda a, b=0: a + b, 2, b=3) == 5
        with pytest.raises(ValueError):
            await background.to_thread_waiting(_raise_value_error)

    asyncio.run(main())


def _raise_value_error() -> None:
    raise ValueError("roto")


@pytest.mark.parametrize("result", ["ok", ValueError("roto en el hilo")])
@pytest.mark.parametrize("cancels", [1, 3])
def test_la_cancelacion_espera_a_que_acabe_el_hilo(result, cancels: int) -> None:
    """`task.cancel()` + `await task` no vuelve hasta que el hilo termina; luego propaga la cancelación."""

    async def main() -> None:
        started, release, done = threading.Event(), threading.Event(), []
        task = asyncio.create_task(
            background.to_thread_waiting(_blocking_job(started, release, done, result))
        )
        await _wait_thread_event(started)
        for _ in range(cancels):
            task.cancel()
            await asyncio.sleep(0.05)
        assert not task.done(), "la tarea acabó con el hilo aún en marcha"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert done == ["fin"]

    asyncio.run(main())


# -- los sondeos del lifespan ------------------------------------------------


class _BlockingEngine:
    def __init__(self) -> None:
        self.started, self.release, self.done = threading.Event(), threading.Event(), []
        self._job = _blocking_job(self.started, self.release, self.done)

    def evaluate(self) -> None:
        if not self.done:
            self._job()


def test_cancelar_el_sondeo_de_incidencias_espera_al_ciclo_en_curso() -> None:
    async def main() -> None:
        engine = _BlockingEngine()
        task = asyncio.create_task(incidents.evaluate_poller(engine, 0.01))
        await _wait_thread_event(engine.started)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done(), "el sondeo se dio por cancelado con el ciclo aún en marcha"
        engine.release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert engine.done == ["fin"]

    asyncio.run(main())


def test_cancelar_el_sondeo_de_ordenes_espera_al_ciclo_en_curso(monkeypatch) -> None:
    started, release, done = threading.Event(), threading.Event(), []
    job = _blocking_job(started, release, done)
    monkeypatch.setattr(inventory, "poll_queued_orders", lambda _cfg: None if done else job())

    async def main() -> None:
        task = asyncio.create_task(inventory.queued_poller(object(), 0.01))
        await _wait_thread_event(started)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done(), "el sondeo se dio por cancelado con el ciclo aún en marcha"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert done == ["fin"]

    asyncio.run(main())
