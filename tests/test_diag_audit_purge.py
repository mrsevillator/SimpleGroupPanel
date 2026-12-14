"""DIAGNÓSTICO TEMPORAL (no se mergea): dónde espera la lectura de la auditoría
durante su purga en el runner de Windows."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from sgpanel import audit

from .test_sqlite_close_perf import ROWS, T0, _fill_audit, _store

EVENTS: list[tuple[float, str, str]] = []
_T0 = [0.0]


def _now() -> float:
    return time.perf_counter() - _T0[0]


class _Traced(sqlite3.Connection):
    def execute(self, sql, *args):  # noqa: D401
        tag = threading.current_thread().name
        if tag == "writer":
            EVENTS.append((_now(), tag, "execute-start " + sql[:40]))
        cur = super().execute(sql, *args)
        if tag == "writer":
            EVENTS.append((_now(), tag, "execute-end"))
        return cur

    def commit(self):  # noqa: D401
        tag = threading.current_thread().name
        if tag == "writer":
            EVENTS.append((_now(), tag, "commit-start"))
        super().commit()
        if tag == "writer":
            EVENTS.append((_now(), tag, "commit-end"))


@pytest.fixture
def traced(monkeypatch):
    def open_raw(db_path):
        if threading.current_thread().name == "reader":
            EVENTS.append((_now(), "reader", "open_raw"))
        conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False, factory=_Traced)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(audit, "_open_raw", open_raw)
    audit.close_pool()
    EVENTS.clear()


def _wal_size(db: Path) -> int:
    wal = Path(str(db) + "-wal")
    return wal.stat().st_size if wal.exists() else 0


def _run(db: Path, write, label: str, variant: str = "") -> str:
    reads: list[tuple] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            t0 = _now()
            if variant != "resolve_cacheado":
                Path(db).resolve()
            t0b = _now()
            conn = audit._read_conn(db)
            t1 = _now()
            cur = conn.execute("SELECT id, at, action FROM audit ORDER BY id DESC LIMIT 50")
            t2 = _now()
            cur.fetchall()
            t3 = _now()
            conn.close()
            t4 = _now()
            reads.append((t0, t1 - t0b, t2 - t1, t3 - t2, t4 - t3, t0b - t0))

    _T0[0] = time.perf_counter()
    th = threading.Thread(target=reader, name="reader", daemon=True)
    th.start()
    while not reads:
        time.sleep(0.001)
    wal_before = _wal_size(db)
    w = threading.Thread(target=write, name="writer")
    EVENTS.append((_now(), "writer", "start"))
    w.start()
    w.join()
    EVENTS.append((_now(), "writer", "end"))
    wal_after = _wal_size(db)
    time.sleep(0.5)
    stop.set()
    th.join(30)
    slow = [r for r in reads if sum(r[1:6]) > 0.2]
    worst = max(reads, key=lambda r: sum(r[1:6]))
    lines = [
        f"\n=== {label}: {len(reads)} lecturas, peor {sum(worst[1:5]) * 1000:.0f} ms "
        f"(préstamo {worst[1] * 1000:.0f} / execute {worst[2] * 1000:.0f} / fetch {worst[3] * 1000:.0f} "
        f"/ devolución {worst[4] * 1000:.0f}; resolve aparte {worst[5] * 1000:.0f}) a t={worst[0]:.3f}; WAL {wal_before} -> {wal_after} B"
    ]
    writer_events = [e for e in EVENTS if e[1] == "writer"]
    if len(writer_events) > 12:
        writer_events = writer_events[:6] + writer_events[-6:]
    for t, _tag, what in writer_events:
        lines.append(f"  writer t={t:.3f} {what}")
    for r in slow[:15]:
        lines.append(
            f"  lenta t={r[0]:.3f} total {sum(r[1:5]) * 1000:.0f} ms: préstamo {r[1] * 1000:.0f} "
            f"execute {r[2] * 1000:.0f} fetch {r[3] * 1000:.0f} devolución {r[4] * 1000:.0f}; resolve aparte {r[5] * 1000:.0f}"
        )
    lines.append(f"  lecturas > 200 ms: {len(slow)}")
    opens = [e[0] for e in EVENTS if e[1] == "reader"]
    lines.append(f"  aperturas del lector: {len(opens)} en t={[round(t, 3) for t in opens[:10]]}")
    EVENTS.clear()
    return "\n".join(lines)


def _prepare(tmp_path: Path) -> Path:
    _s, cfg = _store(tmp_path)
    _fill_audit(cfg.db_path, ROWS, at=T0 - 400 * 86400)
    audit.init_db(cfg.db_path)
    return Path(cfg.db_path)


@pytest.mark.skipif(not os.environ.get("CI"), reason="diagnóstico solo en CI")
@pytest.mark.parametrize("rep", [1, 2])
@pytest.mark.parametrize("variant", ["actual", "resolve_cacheado", "sin_autocheckpoint", "lotes_10k", "lotes_2k"])
def test_diag(tmp_path: Path, traced, capsys, monkeypatch, variant, rep):
    db = _prepare(tmp_path)
    if variant == "resolve_cacheado":
        cache: dict[str, Path] = {}

        class _CachedPath:
            def __init__(self, p):
                self.p = str(p)

            def resolve(self):
                if self.p not in cache:
                    cache[self.p] = Path(self.p).resolve()
                return cache[self.p]

        monkeypatch.setattr(audit, "Path", _CachedPath)
    cutoff = T0 - 90 * 86400

    def write() -> None:
        if variant in ("actual", "resolve_cacheado"):
            audit.purge_older_than(db, 90, T0)
            return
        conn = audit.connect(db)
        try:
            if variant == "sin_autocheckpoint":
                conn.execute("PRAGMA wal_autocheckpoint=0")
                conn.execute("DELETE FROM audit WHERE at < ?", (cutoff,))
                conn.commit()
                conn.execute("PRAGMA wal_autocheckpoint=1000")
                return
            batch = 10_000 if variant == "lotes_10k" else 2_000
            while True:
                cur = conn.execute(
                    f"DELETE FROM audit WHERE id IN (SELECT id FROM audit WHERE at < ? LIMIT {batch})",
                    (cutoff,),
                )
                n = cur.rowcount
                conn.commit()
                if n < batch:
                    return
        finally:
            conn.close()

    message = _run(db, write, f"{variant} #{rep}", variant)
    with capsys.disabled():
        print(message)
