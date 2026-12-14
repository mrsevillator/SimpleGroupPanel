"""Pool de conexiones de `audit.connect` (BRIEF: pool de conexiones SQLite).

En el runner de Windows de CI se midió que cerrar una conexión SQLite mientras
otra hace el checkpoint del WAL espera a que el checkpoint acabe (segundos en un
disco lento). `audit.connect` abre y cierra una conexión por llamada, así que una
lectura del panel se quedaba esperando a una purga. El arreglo es un pool por
fichero de BD: `close()` devuelve la conexión al pool en vez de cerrarla.

Cada requisito del BRIEF tiene aquí su test. Las aperturas y los `close()`
**reales** (los de las conexiones de debajo) se cuentan sustituyendo
`audit._open_raw`, la única función que crea conexiones SQLite.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from sgpanel import audit
from sgpanel.central import config as central_config
from sgpanel.central.chatty import ChattyStore

from .central_helpers import make_central_config

T0 = 1_800_000_000.0


def _db(tmp_path: Path, name: str = "panel.db") -> Path:
    path = tmp_path / name
    audit.init_db(path)
    return path


def _instrument(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], list[int]]:
    """Cuenta las aperturas y los `close()` reales de las conexiones de debajo."""

    opens: list[str] = []
    closes: list[int] = []

    class Counted(sqlite3.Connection):
        def close(self) -> None:
            closes.append(1)
            super().close()

    def open_raw(db_path):
        opens.append(str(db_path))
        conn = sqlite3.connect(
            str(db_path), timeout=5.0, check_same_thread=False, factory=Counted
        )
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(audit, "_open_raw", open_raw)
    return opens, closes


# -- 1. reutiliza ------------------------------------------------------------


def test_connect_reutiliza_las_conexiones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tras la primera, `connect()` + `close()` no abre conexiones SQLite nuevas."""
    db = _db(tmp_path)
    openings: list[str] = []
    real_connect = sqlite3.connect

    def counting_connect(*args, **kwargs):
        openings.append(str(args[0]))
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", counting_connect)
    for _ in range(20):
        conn = audit.connect(db)
        assert conn.execute("SELECT 1 AS uno").fetchone()["uno"] == 1
        conn.close()
    assert len(openings) <= 1, f"{len(openings)} aperturas de SQLite para 20 connect()+close()"


# -- 2. close() deshace lo pendiente -----------------------------------------


def test_close_deshace_la_transaccion_abierta(tmp_path: Path) -> None:
    """Lo que quedó sin `commit` (también un `BEGIN IMMEDIATE`) se deshace."""
    db = _db(tmp_path)
    conn = audit.connect(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO kv (key, value) VALUES ('pendiente', 'no')")
    finally:
        conn.close()

    other = audit.connect(db)
    try:
        assert other.execute("SELECT value FROM kv WHERE key = 'pendiente'").fetchone() is None
        # Y puede escribir enseguida: la otra no dejó el bloqueo de escritura.
        other.execute("INSERT INTO kv (key, value) VALUES ('despues', 'si')")
        other.commit()
    finally:
        other.close()
    assert audit.get_state(db, "despues") == "si"


# -- 3. usar tras close() da error -------------------------------------------


def test_usar_tras_close_lanza_programming_error(tmp_path: Path) -> None:
    """El objeto prestado muere en `close()`, aunque la de debajo siga viva."""
    db = _db(tmp_path)
    conn = audit.connect(db)
    conn.execute("SELECT 1").fetchone()
    conn.close()

    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError):
        conn.executemany("SELECT 1", [()])
    with pytest.raises(sqlite3.ProgrammingError):
        conn.commit()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.rollback()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.cursor()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.row_factory = None
    with pytest.raises(sqlite3.ProgrammingError):
        _ = conn.in_transaction

    # La conexión de debajo ya la está usando otro: sigue siendo utilizable.
    again = audit.connect(db)
    try:
        again.execute("INSERT INTO kv (key, value) VALUES ('vivo', 'si')")
        again.commit()
    finally:
        again.close()


def test_dos_prestamos_simultaneos_no_comparten_conexion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """En préstamos a la vez, cada uno con su conexión de debajo."""
    db = _db(tmp_path)
    opens, _closes = _instrument(monkeypatch)
    audit.close_pool()
    borrowed = [audit.connect(db) for _ in range(4)]
    try:
        assert len(opens) == 4, f"{len(opens)} aperturas para 4 préstamos simultáneos"
        for conn in borrowed:
            conn.execute("SELECT 1").fetchone()
    finally:
        for conn in borrowed:
            conn.close()


# -- 4. cada préstamo sale limpio --------------------------------------------


def test_cada_prestamo_sale_limpio(tmp_path: Path) -> None:
    """`row_factory` es `sqlite3.Row` y no hay transacción abierta al prestar."""
    db = _db(tmp_path)
    conn = audit.connect(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.row_factory = None
    finally:
        conn.close()

    again = audit.connect(db)
    try:
        assert again.row_factory is sqlite3.Row
        assert again.in_transaction is False
        row = again.execute("SELECT 1 AS uno").fetchone()
        assert isinstance(row, sqlite3.Row) and row["uno"] == 1
    finally:
        again.close()


# -- 5. hilos ----------------------------------------------------------------


def test_una_conexion_creada_en_un_hilo_se_presta_en_otro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El panel llama desde `asyncio.to_thread`: la conexión cambia de hilo."""
    db = _db(tmp_path)
    opens, _closes = _instrument(monkeypatch)
    audit.close_pool()
    seed = audit.connect(db)  # creada en el hilo del test
    seed.close()
    assert len(opens) == 1

    failures: list[BaseException] = []

    def worker() -> None:
        try:
            conn = audit.connect(db)  # prestada en otro hilo
            try:
                assert conn.execute("SELECT COUNT(*) AS n FROM audit").fetchone()["n"] == 0
            finally:
                conn.close()
        except BaseException as exc:  # pragma: no cover - se informa abajo
            failures.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive(), "el hilo no terminó"
    assert not failures, failures
    assert len(opens) == 1, f"{len(opens)} aperturas: la conexión no se reutilizó entre hilos"


def test_varios_hilos_leen_y_escriben_a_la_vez(tmp_path: Path) -> None:
    """Varios hilos con préstamos simultáneos: ni errores ni bloqueos."""
    db = _db(tmp_path)
    failures: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            for attempt in range(5):
                conn = audit.connect(db)
                try:
                    conn.execute(
                        "INSERT INTO kv (key, value) VALUES (?, ?)",
                        (f"h{index}-{attempt}", str(attempt)),
                    )
                    conn.commit()
                    row = conn.execute(
                        "SELECT COUNT(*) AS n FROM kv WHERE key LIKE ?", (f"h{index}-%",)
                    ).fetchone()
                    assert row["n"] == attempt + 1
                finally:
                    conn.close()
                audit.log(db, "probe", actor=f"h{index}")
        except BaseException as exc:  # pragma: no cover - se informa abajo
            failures.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "algún hilo no terminó"
    assert not failures, failures
    assert audit.get_state(db, "nada", "") == ""  # sigue respondiendo
    conn = audit.connect(db)
    try:
        total = conn.execute("SELECT COUNT(*) AS n FROM kv").fetchone()["n"]
    finally:
        conn.close()
    assert total == 8 * 5


# -- 6. context manager ------------------------------------------------------


def test_el_context_manager_commitea_y_deshace(tmp_path: Path) -> None:
    """`with audit.connect(p) as c:` como `sqlite3`: commit, o rollback."""
    db = _db(tmp_path)
    with audit.connect(db) as conn:
        conn.row_factory = sqlite3.Row  # asignar atributos funciona
        conn.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
    assert audit.get_state(db, "a") == "1"

    with pytest.raises(RuntimeError):
        with audit.connect(db) as conn:
            conn.execute("INSERT INTO kv (key, value) VALUES ('b', '2')")
            raise RuntimeError("boom")
    assert audit.get_state(db, "b", "falta") == "falta"

    # Y el `with` devuelve la conexión al pool: el objeto ya no sirve.
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


# -- 7. límites --------------------------------------------------------------


def test_como_mucho_pool_idle_max_libres_por_fichero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lo que sobra de `POOL_IDLE_MAX` se cierra de verdad."""
    db = _db(tmp_path)
    opens, closes = _instrument(monkeypatch)
    audit.close_pool()
    extra = 3
    borrowed = [audit.connect(db) for _ in range(audit.POOL_IDLE_MAX + extra)]
    assert len(opens) == audit.POOL_IDLE_MAX + extra
    for conn in borrowed:
        conn.close()
    assert len(closes) == extra, f"se cerraron de verdad {len(closes)} de {extra} de más"
    # Las `POOL_IDLE_MAX` guardadas se reutilizan: no hay aperturas nuevas.
    for _ in range(audit.POOL_IDLE_MAX):
        conn = audit.connect(db)
        conn.execute("SELECT 1").fetchone()
        conn.close()
    assert len(opens) == audit.POOL_IDLE_MAX + extra


def test_los_ficheros_con_pool_estan_acotados(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Los tests crean miles de BDs: se cierran las libres del fichero menos usado."""
    opens, closes = _instrument(monkeypatch)
    audit.close_pool()
    extra = 5
    last = None
    for index in range(audit.POOL_FILES_MAX + extra):
        path = tmp_path / f"db{index:03d}.db"
        path.write_bytes(b"")  # BD vacía: SQLite la crea al abrir
        conn = audit.connect(path)
        conn.execute("SELECT 1").fetchone()
        conn.close()
        last = path
    assert len(opens) == audit.POOL_FILES_MAX + extra
    assert len(closes) == extra, f"se cerraron {len(closes)} pools; sobran {extra}"
    # El último fichero sigue con su conexión guardada.
    assert last is not None
    conn = audit.connect(last)
    conn.close()
    assert len(opens) == audit.POOL_FILES_MAX + extra


# -- 8. apagado --------------------------------------------------------------


def test_close_pool_cierra_de_verdad_las_libres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`close_pool(fichero)` y `close_pool()` cierran lo libre, no lo prestado."""
    first = _db(tmp_path, "una.db")
    second = _db(tmp_path, "otra.db")
    third = _db(tmp_path, "tercera.db")
    _opens, closes = _instrument(monkeypatch)
    audit.close_pool()
    closes.clear()

    conn = audit.connect(first)
    conn.close()
    conn = audit.connect(second)
    conn.close()
    conn = audit.connect(third)
    conn.close()
    borrowed = audit.connect(first)  # se lleva la libre de `first`

    audit.close_pool(second)
    assert len(closes) == 1, "no cerró la libre del fichero indicado"
    borrowed.execute("SELECT 1").fetchone()  # la prestada no se toca

    audit.close_pool()
    assert len(closes) == 2, "no cerró todas las libres"
    borrowed.execute("SELECT 1").fetchone()
    borrowed.close()  # ya no hay pool: se cierra de verdad
    assert len(closes) == 3


# -- 9. las conexiones propias no pasan por el pool --------------------------


def test_las_conexiones_propias_no_pasan_por_el_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`sessions` (su `sqlite3.connect`) y `ChattyStore` (su pool) siguen aparte."""
    from sgpanel import sessions

    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    spec = central_config.load(cfg)
    store = ChattyStore(cfg.db_path, spec.chatty, clock=lambda: T0)
    calls: list[str] = []
    real_connect = audit.connect

    def counting_connect(db_path):
        calls.append(str(db_path))
        return real_connect(db_path)

    monkeypatch.setattr(audit, "connect", counting_connect)
    try:
        store.add_channel(login="canal_demo")
        assert len(store.channels()) == 1
        assert calls == [], f"ChattyStore pasó {len(calls)} veces por el pool de `audit`"
        assert store._idle, "ChattyStore debería tener su propia conexión guardada"

        sessions_db = tmp_path / "sessions.db"
        assert sessions.active(sessions_db, T0) == []
        assert calls == [], f"sessions pasó {len(calls)} veces por el pool de `audit`"
    finally:
        store.close()
