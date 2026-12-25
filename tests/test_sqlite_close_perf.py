"""Lecturas del panel mientras un escritor largo hace checkpoints del WAL.

En Chatty se midió en el runner de Windows de CI que cerrar una conexión SQLite
mientras otra conexión hace el checkpoint del WAL espera a que ese checkpoint
acabe (de 3 a 23 s en ese disco). El resto del panel usaba `audit.connect`, que
abría y cerraba una conexión por llamada; ahora `audit.connect` devuelve una
conexión de un pool por fichero de BD y su `close()` la devuelve al pool (los
`close()` reales se cuentan aquí sobre las conexiones de debajo). Estos tests
ponen un lector de la vista contra los escritores largos del panel (la purga de
`server_events`, la purga de la auditoría y las fotos con muchos eventos) y miden
cuánto tarda cada lectura y cuánto de eso se va en `close()`.

El disco del CI se para a ratos (hasta 3,9 s medidos). Leer de la BD no lo nota;
abrir, crear o cerrar un fichero, sí. Si una lectura se pasa del límite, lo primero
es mirar si vuelve a tocar alguno.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from sgpanel import audit
from sgpanel.central import config as central_config
from sgpanel.central.store import Store

from .central_helpers import make_central_config

T0 = 1_800_000_000.0
ROWS = 300_000
#: Igual que en `test_chatty_perf`: por encima de 2 s una lectura está bloqueada.
READ_LIMIT_S = 2.0
#: Eventos de la foto larga, la última: guardarla lleva de 5 a 11 s en el CI. Así, una
#: lectura que la espere pasa del límite; con solo fotos de décimas, no se vería.
LONG_PHOTO = 300_000


class _TimedConnection(sqlite3.Connection):
    """Conexión que apunta cuánto tarda su `close()`."""

    closes: list[float] = []

    def close(self) -> None:  # noqa: D401
        start = time.perf_counter()
        super().close()
        type(self).closes.append(time.perf_counter() - start)


@pytest.fixture
def timed_connect(monkeypatch):
    """Cronometra los `close()` reales de las conexiones de debajo del pool.

    `audit.connect` ya no abre y cierra una conexión por llamada: las reutiliza
    (pool por fichero de BD). Los `close()` que se miden son los de las
    conexiones de debajo, que tras el arreglo son pocos: los del tope del pool y
    los del apagado entre tests. Las abre `audit._open_raw`, la de verdad: aquí
    solo se le cambia la clase.
    """

    closes: list[float] = []

    class Timed(_TimedConnection):
        pass

    Timed.closes = closes

    monkeypatch.setattr(sqlite3, "connect", partial(sqlite3.connect, factory=Timed))
    audit.close_pool()  # sin conexiones guardadas de otros tests
    return closes


def _store(tmp_path: Path) -> tuple[Store, object]:
    cfg = make_central_config(tmp_path)
    spec = central_config.load(cfg)
    return Store(cfg.db_path, spec, clock=lambda: T0), cfg


def _fill_server_events(db_path: Path, total: int, *, received_at: float) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executemany(
            "INSERT INTO server_events (server_id, cursor, at, category, payload, received_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                (
                    "nexo-1" if index % 2 else "nexo-2",
                    f"c{index}",
                    received_at - (total - index),
                    "kill" if index % 3 else "build",
                    json.dumps({"t": received_at, "n": index, "text": "evento de relleno " * 4}),
                    received_at,
                )
                for index in range(total)
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _fill_audit(db_path: Path, total: int, *, at: float) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executemany(
            "INSERT INTO audit (at, action, actor, target, result, detail) VALUES (?, ?, ?, ?, ?, ?)",
            ((at + index * 1e-3, "kick", "admin", f"7656119{index:010d}", "ok", "x" * 80)
             for index in range(total)),
        )
        conn.commit()
    finally:
        conn.close()


def _race(read, write) -> tuple[list[float], float]:
    """Corre `read` en bucle mientras `write` trabaja; devuelve latencias y duración."""
    stop = threading.Event()
    latencies: list[float] = []
    errors: list[BaseException] = []

    def reader() -> None:
        try:
            while not stop.is_set():
                start = time.perf_counter()
                read()
                latencies.append(time.perf_counter() - start)
        except BaseException as exc:  # pragma: no cover - se informa abajo
            errors.append(exc)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    # Que el lector esté en marcha antes de escribir.
    while not latencies and not errors:
        time.sleep(0.001)
    try:
        start = time.perf_counter()
        write()
        elapsed = time.perf_counter() - start
        # Unas lecturas más tras el escritor: el último checkpoint puede caer al final.
        time.sleep(0.3)
    finally:
        stop.set()
        thread.join(timeout=30)
    assert not errors, errors
    assert latencies, "el lector no llegó a medir nada"
    return latencies, elapsed


def _report(label: str, latencies: list[float], closes: list[float], elapsed: float) -> str:
    ordered = sorted(latencies)
    closes_sorted = sorted(closes)
    worst_close = f"{closes_sorted[-1] * 1000:.0f} ms" if closes_sorted else "sin cierres reales"
    return (
        f"\n{label}: escritor {elapsed * 1000:.0f} ms; {len(latencies)} lecturas, "
        f"peor {ordered[-1] * 1000:.0f} ms, mediana {ordered[len(ordered) // 2] * 1000:.0f} ms; "
        f"close() peor {worst_close} "
        f"(>100 ms: {sum(1 for c in closes if c > 0.1)} de {len(closes)})"
    )


def _assert_no_real_closes(closes: list[float], label: str) -> None:
    """Ninguna conexión de debajo se cierra durante la carrera.

    Si alguien quitara el pool, `close()` volvería a cerrar la conexión de cada
    llamada: el disco rápido de un portátil no lo notaría (solo se vería en la
    latencia), pero este conteo sí.
    """
    assert not closes, (
        f"{label}: {len(closes)} close() reales de conexiones de debajo durante la carrera "
        f"(peor {max(closes) * 1000:.0f} ms): la lectura está cerrando conexiones"
    )


def test_lectura_de_eventos_durante_la_purga_de_server_events(tmp_path: Path, timed_connect, capsys, monkeypatch):
    # Trozos diez veces mayores que los de verdad: aquí interesa el escritor más pesado.
    monkeypatch.setattr("sgpanel.central.store.PURGE_ROWS", 20_000)
    store, _cfg = _store(tmp_path)
    _fill_server_events(store.db_path, ROWS, received_at=T0 - 40 * 86400)
    before = len(timed_connect)
    latencies, elapsed = _race(
        lambda: store.events("nexo-1", limit=50),
        lambda: store.purge_events(T0),
    )
    assert store.server_events_count("nexo-1") == 0
    message = _report("purga de server_events", latencies, timed_connect, elapsed)
    with capsys.disabled():
        print(message)
    assert max(latencies) < READ_LIMIT_S, message
    _assert_no_real_closes(timed_connect[before:], "purga de server_events")


def test_lectura_de_auditoria_durante_su_purga(tmp_path: Path, timed_connect, capsys):
    _store_obj, cfg = _store(tmp_path)
    _fill_audit(cfg.db_path, ROWS, at=T0 - 400 * 86400)
    purged: list[int] = []
    before = len(timed_connect)
    latencies, elapsed = _race(
        lambda: audit.recent(cfg.db_path, limit=50),
        lambda: purged.append(audit.purge_older_than(cfg.db_path, 90, T0)),
    )
    assert purged == [ROWS]
    message = _report("purga de la auditoría", latencies, timed_connect, elapsed)
    with capsys.disabled():
        print(message)
    assert max(latencies) < READ_LIMIT_S, message
    _assert_no_real_closes(timed_connect[before:], "purga de la auditoría")


def test_lectura_de_eventos_durante_fotos_con_muchos_eventos(tmp_path: Path, timed_connect, capsys):
    store, _cfg = _store(tmp_path)
    _fill_server_events(store.db_path, 50_000, received_at=T0)
    took: list[float] = []

    def write() -> None:
        for batch, size in enumerate([5_000] * 20 + [LONG_PHOTO]):
            items = [
                {
                    "cursor": f"b{batch}-{index}",
                    # Cada uno a su hora: a la misma, se comparan todos con todos y tarda minutos.
                    "t": T0 + batch + index * 1e-4,
                    "category": "kill",
                    "text": "evento de una foto " * 4,
                }
                for index in range(size)
            ]
            start = time.perf_counter()
            store.apply_snapshot(
                {
                    "server_id": "nexo-1",
                    "agent_id": "agent-a",
                    "seq": batch + 1,
                    "state": {},
                    "map": {},
                    "events": {"items": items, "cursor": f"b{batch}"},
                }
            )
            took.append(time.perf_counter() - start)

    before = len(timed_connect)
    latencies, elapsed = _race(lambda: store.events("nexo-1", limit=50), write)
    label = f"fotos con 20 x 5000 eventos y una de {LONG_PHOTO} ({took[-1] * 1000:.0f} ms)"
    message = _report(label, latencies, timed_connect, elapsed)
    with capsys.disabled():
        print(message)
    assert took[-1] > READ_LIMIT_S, (
        f"la foto larga tardó {took[-1] * 1000:.0f} ms: por debajo de {READ_LIMIT_S * 1000:.0f} ms "
        "esta prueba no ve un bloqueo; sube LONG_PHOTO"
    )
    assert max(latencies) < READ_LIMIT_S, message
    _assert_no_real_closes(timed_connect[before:], label)
