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
import time
from contextlib import closing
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


def test_el_context_manager_commitea_y_deshace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`with audit.connect(p) as c:` como `sqlite3`: commit o rollback, sin cerrar."""
    db = _db(tmp_path)
    opens, _closes = _instrument(monkeypatch)
    audit.close_pool()

    with audit.connect(db) as conn:
        conn.row_factory = sqlite3.Row  # asignar atributos funciona
        conn.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
    assert conn.execute("SELECT 1").fetchone()[0] == 1
    conn.close()
    assert audit.get_state(db, "a") == "1"

    with pytest.raises(RuntimeError):
        with audit.connect(db) as conn:
            conn.execute("INSERT INTO kv (key, value) VALUES ('b', '2')")
            raise RuntimeError("boom")
    # `with` no devuelve la conexión al pool: sigue abierta hasta `close()`.
    assert conn.execute("SELECT 1").fetchone()[0] == 1
    conn.close()
    assert audit.get_state(db, "b", "falta") == "falta"
    # Tras `close()`, la conexión volvió al pool y se reutilizó.
    assert len(opens) == 1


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


# -- 10. el préstamo posee lo que entrega (R1 P1-1) --------------------------


def test_los_cursores_del_prestamo_mueren_en_close(tmp_path: Path) -> None:
    """Tras `close()` los cursores que entregó el préstamo ya no sirven.

    Como al cerrar una conexión de verdad: `sqlite3.ProgrammingError`.
    """
    db = _db(tmp_path)
    first = audit.connect(db)
    from_execute = first.execute("SELECT value FROM kv WHERE key = 'viejo'")
    from_executemany = first.executemany("INSERT INTO kv (key, value) VALUES (?, ?)", [("a", "1")])
    from_executescript = first.executescript("")
    from_cursor = first.cursor()
    first.close()

    for cursor in (from_execute, from_executemany, from_executescript, from_cursor):
        with pytest.raises(sqlite3.ProgrammingError):
            cursor.execute("SELECT 1")
        with pytest.raises(sqlite3.ProgrammingError):
            cursor.fetchone()


def test_un_cursor_viejo_no_escribe_en_la_transaccion_siguiente(tmp_path: Path) -> None:
    """Repro R1 P1-1: el cursor devuelto escribe en la transacción del siguiente préstamo."""
    db = _db(tmp_path)
    first = audit.connect(db)
    stale = first.execute("SELECT value FROM kv WHERE key = 'viejo'")
    first.close()

    second = audit.connect(db)
    try:
        second.execute("BEGIN IMMEDIATE")
        second.execute("INSERT INTO kv (key, value) VALUES ('nuevo', '1')")
        with pytest.raises(sqlite3.ProgrammingError):
            stale.execute("INSERT INTO kv (key, value) VALUES ('viejo', '1')")
        second.commit()
    finally:
        second.close()

    with closing(sqlite3.connect(str(db))) as observer:
        committed = observer.execute("SELECT key FROM kv ORDER BY key").fetchall()
    assert committed == [("nuevo",)]


def test_un_metodo_delegado_no_sirve_tras_close(tmp_path: Path) -> None:
    """Un método nativo recogido de `__getattr__` no opera en el préstamo siguiente."""
    db = _db(tmp_path)
    first = audit.connect(db)
    register = first.create_function  # método delegado, ligado a la conexión de debajo
    first.close()

    with pytest.raises(sqlite3.ProgrammingError):
        register("doble", 1, lambda value: value * 2)

    second = audit.connect(db)
    try:
        # La conexión reciclada no quedó con la función del préstamo anterior.
        with pytest.raises(sqlite3.OperationalError):
            second.execute("SELECT doble(2)").fetchone()
    finally:
        second.close()


# -- 11. el préstamo no hereda configuración (R1 P1-2) -----------------------


def test_el_prestamo_no_hereda_el_modo_de_transaccion(tmp_path: Path) -> None:
    """Repro R1 P1-2: con `isolation_level = None` heredado, un `INSERT` se confirma solo."""
    db = _db(tmp_path)
    first = audit.connect(db)
    try:
        first.isolation_level = None  # autocommit
    finally:
        first.close()

    second = audit.connect(db)
    try:
        assert second.isolation_level == "", f"heredó isolation_level={second.isolation_level!r}"
        second.execute("INSERT INTO kv (key, value) VALUES ('sin-commit', '1')")
    finally:
        second.close()  # sin commit: debe deshacerse como al cerrar

    with closing(sqlite3.connect(str(db))) as observer:
        saved = observer.execute("SELECT value FROM kv WHERE key = 'sin-commit'").fetchone()
    assert saved is None


def test_el_prestamo_no_hereda_row_factory_ni_text_factory(tmp_path: Path) -> None:
    """`row_factory` y `text_factory` vuelven a los de apertura al devolver."""
    db = _db(tmp_path)
    first = audit.connect(db)
    try:
        first.row_factory = None
        first.text_factory = bytes
    finally:
        first.close()

    second = audit.connect(db)
    try:
        assert second.row_factory is sqlite3.Row
        assert second.text_factory is str
    finally:
        second.close()


def test_si_la_reposicion_falla_se_cierra_la_conexion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un estado que no se puede reponer descarta la conexión en vez de reciclarla."""
    db = _db(tmp_path)
    closes: list[int] = []
    opened: list[int] = []

    class Stubborn(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._level: str | None = super().isolation_level

        def close(self) -> None:
            closes.append(1)
            super().close()

        @property
        def isolation_level(self):  # type: ignore[override]
            return self._level

        @isolation_level.setter
        def isolation_level(self, value):  # type: ignore[override]
            if value == "":
                raise sqlite3.ProgrammingError("estado no reponible")
            self._level = value

    def open_raw(path):
        opened.append(1)
        conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False, factory=Stubborn)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(audit, "_open_raw", open_raw)
    audit.close_pool()
    first = audit.connect(db)
    first.isolation_level = None
    first.close()
    assert len(closes) == 1, "se recicló una conexión cuyo estado no se pudo reponer"

    again = audit.connect(db)
    try:
        assert again.execute("SELECT 1 AS uno").fetchone()["uno"] == 1
    finally:
        again.close()
    assert len(opened) == 2, "el préstamo siguiente reutilizó una conexión descartada"


# -- 12. `close_pool` con préstamos fuera (R1 P2-2) --------------------------


def test_un_prestamo_anterior_no_vuelve_al_pool_nuevo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El préstamo que sobrevive a `close_pool(p)` se cierra, no entra en el pool nuevo."""
    db = _db(tmp_path)
    _opens, closes = _instrument(monkeypatch)
    audit.close_pool()
    closes.clear()

    first = audit.connect(db)
    raw = first.execute("SELECT 1").connection
    audit.close_pool(db)  # el pool de `db` desaparece con `first` fuera
    second = audit.connect(db)  # pool nuevo
    try:
        first.close()
        assert len(closes) == 1, "el préstamo anterior volvió al pool nuevo"
        third = audit.connect(db)
        try:
            assert third.execute("SELECT 1").connection is not raw
        finally:
            third.close()
    finally:
        second.close()


# -- 13. la expulsión no cierra bajo el lock global (R1 P2-3) ----------------


def test_la_expulsion_de_un_fichero_no_bloquea_los_prestamos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La LRU saca las conexiones del pool con el lock y las cierra sin él."""
    audit.close_pool()
    closing_started = threading.Event()
    allow_close = threading.Event()

    class SlowClose(sqlite3.Connection):
        def close(self) -> None:
            closing_started.set()
            if not allow_close.wait(timeout=10):
                raise TimeoutError("el test no liberó el cierre")
            super().close()

    def open_raw(path):
        conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False, factory=SlowClose)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(audit, "_open_raw", open_raw)
    paths = []
    for index in range(audit.POOL_FILES_MAX):
        path = tmp_path / f"db{index:03d}.db"
        path.write_bytes(b"")
        conn = audit.connect(path)
        conn.execute("SELECT 1").fetchone()
        conn.close()
        paths.append(path)

    overflow = tmp_path / "overflow.db"
    overflow.write_bytes(b"")

    def borrow_overflow() -> None:
        conn = audit.connect(overflow)  # crea el pool y expulsa el menos usado
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()

    opener = threading.Thread(target=borrow_overflow)
    elapsed: list[float] = []

    def borrow_live() -> None:
        start = time.perf_counter()
        conn = audit.connect(paths[1])  # su conexión libre no depende del cierre ajeno
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
        elapsed.append(time.perf_counter() - start)

    reader = threading.Thread(target=borrow_live)
    try:
        opener.start()
        assert closing_started.wait(timeout=10), "no llegó a cerrarse ningún fichero expulsado"
        assert opener.is_alive(), "la expulsión terminó sin esperar al cierre"

        reader.start()
        reader.join(timeout=5)
        assert elapsed, "el préstamo de otro fichero esperó al cierre de la expulsión"
        assert elapsed[0] < 1.0, f"el préstamo tardó {elapsed[0] * 1000:.0f} ms en el cierre ajeno"
    finally:
        allow_close.set()
        opener.join(timeout=10)
        reader.join(timeout=10)


# -- 14. `:memory:` no pasa por el pool (R1 P3) ------------------------------


def test_memory_abre_una_bd_nueva_en_cada_llamada(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`:memory:` no se guarda en el pool: cada `connect` ve una BD en memoria nueva."""
    opens, _closes = _instrument(monkeypatch)
    audit.close_pool()
    first = audit.connect(":memory:")
    try:
        first.execute("CREATE TABLE probe (x)")
        first.execute("INSERT INTO probe VALUES (1)")
        first.commit()
    finally:
        first.close()

    second = audit.connect(":memory:")
    try:
        rows = second.execute("SELECT name FROM sqlite_master").fetchall()
    finally:
        second.close()
    assert [tuple(row) for row in rows] == []
    assert len(opens) == 2, "`connect(':memory:')` reutilizó una conexión (BD compartida)"


# -- 15. El préstamo no toca el disco para resolver la ruta -------------------


def test_prestamos_y_lecturas_no_resuelven_la_ruta_cada_vez(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tras la primera vez, ni `connect` ni las lecturas llaman a `Path.resolve()`.

    En Windows `resolve()` abre el fichero de la BD y, durante el checkpoint del
    WAL de una purga, esa apertura esperó más de 1 s en el runner de CI. Una
    lectura de la vista no debe pagar eso en cada préstamo.
    """
    db = tmp_path / "panel.db"
    audit.init_db(db)
    audit.log(db, "kick", actor="admin", target="76561190000000001")
    audit.recent(db, limit=5)  # primera vez: aquí sí se resuelve
    relative = Path(db.name)
    monkeypatch.chdir(tmp_path)
    audit.recent(relative, limit=5)

    calls: list[str] = []
    real_resolve = Path.resolve

    def counting_resolve(self, *args, **kwargs):
        calls.append(str(self))
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", counting_resolve)
    for _ in range(20):
        conn = audit.connect(db)
        conn.close()
        assert audit.recent(db, limit=5)
        assert audit.recent(str(db), limit=5)
        assert audit.recent(relative, limit=5)
    audit.close_pool(db)
    assert calls == [], f"{len(calls)} llamadas a Path.resolve() en préstamos ya resueltos"


def test_la_ruta_relativa_sigue_al_directorio_de_trabajo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La caché de rutas no confunde dos BDs con el mismo nombre relativo."""
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)
    audit.init_db("panel.db")
    audit.log("panel.db", "kick", actor="admin", target="76561190000000001")
    monkeypatch.chdir(second)
    audit.init_db("panel.db")
    assert audit.recent("panel.db", limit=5) == []
    monkeypatch.chdir(first)
    assert [row["target"] for row in audit.recent("panel.db", limit=5)] == ["76561190000000001"]


# -- 16. `backup` y `with` como `sqlite3` ------------------------------------


def test_backup_de_pool_a_pool_copia_las_filas(tmp_path: Path) -> None:
    """`src.backup(dst)` con dos conexiones del pool copia la BD entera."""
    src_path = _db(tmp_path, "src.db")
    dst_path = _db(tmp_path, "dst.db")
    audit.set_state(src_path, "uno", "1")
    audit.set_state(src_path, "dos", "2")
    progress_calls: list[tuple[int, int, int]] = []

    src = audit.connect(src_path)
    dst = audit.connect(dst_path)
    try:
        src.backup(
            dst,
            pages=1,
            progress=lambda status, remaining, total: progress_calls.append(
                (status, remaining, total)
            ),
        )
    finally:
        src.close()
        dst.close()

    assert progress_calls
    with closing(sqlite3.connect(str(dst_path))) as observer:
        rows = observer.execute("SELECT key, value FROM kv ORDER BY key").fetchall()
    assert rows == [("dos", "2"), ("uno", "1")]


def test_backup_de_pool_a_sqlite3_nativo(tmp_path: Path) -> None:
    """`src.backup(native)` con destino `sqlite3.Connection` nativo funciona."""
    src_path = _db(tmp_path, "src.db")
    dst_path = tmp_path / "dst.db"
    audit.set_state(src_path, "clave", "valor")

    src = audit.connect(src_path)
    try:
        with closing(sqlite3.connect(str(dst_path))) as dst:
            src.backup(dst)
            rows = dst.execute("SELECT key, value FROM kv").fetchall()
    finally:
        src.close()
    assert rows == [("clave", "valor")]


def test_backup_con_prestamo_cerrado_lanza_programming_error(tmp_path: Path) -> None:
    """Ni el origen ni el destino de `backup()` pueden estar cerrados."""
    src_path = _db(tmp_path, "src.db")
    dst_path = _db(tmp_path, "dst.db")

    closed_src = audit.connect(src_path)
    closed_src.close()
    live_dst = audit.connect(dst_path)
    try:
        with pytest.raises(sqlite3.ProgrammingError):
            closed_src.backup(live_dst)
    finally:
        live_dst.close()

    live_src = audit.connect(src_path)
    closed_dst = audit.connect(dst_path)
    closed_dst.close()
    try:
        with pytest.raises(sqlite3.ProgrammingError):
            live_src.backup(closed_dst)
    finally:
        live_src.close()


def test_backup_de_sqlite3_nativo_a_pool_lanza_type_error(tmp_path: Path) -> None:
    """`sqlite3` comprueba el destino en C: nativo -> pool sigue dando `TypeError`."""
    src_path = _db(tmp_path, "src.db")
    dst_path = _db(tmp_path, "dst.db")

    dst = audit.connect(dst_path)
    try:
        with closing(sqlite3.connect(str(src_path))) as src:
            with pytest.raises(TypeError):
                src.backup(dst)
    finally:
        dst.close()


def test_with_sin_excepcion_confirma_y_deja_la_conexion_abierta(tmp_path: Path) -> None:
    """Salir de `with` sin error hace commit pero no cierra la conexión."""
    db = _db(tmp_path)
    conn = audit.connect(db)
    try:
        with conn:
            conn.execute("INSERT INTO kv (key, value) VALUES ('k1', 'v1')")
        assert conn.execute("SELECT value FROM kv WHERE key = 'k1'").fetchone()["value"] == "v1"
        conn.execute("INSERT INTO kv (key, value) VALUES ('k2', 'v2')")
        conn.commit()
    finally:
        conn.close()

    assert audit.get_state(db, "k1") == "v1"
    assert audit.get_state(db, "k2") == "v2"


def test_with_con_excepcion_deshace_propaga_y_deja_la_conexion_abierta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Con error, `with` deshace, propaga y no cierra; `close()` la devuelve al pool."""
    db = _db(tmp_path)
    opens, _closes = _instrument(monkeypatch)
    audit.close_pool()

    conn = audit.connect(db)
    try:
        with pytest.raises(RuntimeError, match="fallo-controlado"):
            with conn:
                conn.execute("INSERT INTO kv (key, value) VALUES ('mal', 'no')")
                raise RuntimeError("fallo-controlado")
        assert conn.execute("SELECT value FROM kv WHERE key = 'mal'").fetchone() is None
        conn.execute("INSERT INTO kv (key, value) VALUES ('bien', 'si')")
        conn.commit()
    finally:
        conn.close()

    assert len(opens) == 1
    assert audit.get_state(db, "mal", "ausente") == "ausente"
    assert audit.get_state(db, "bien") == "si"
    assert len(opens) == 1


# -- 17. ordenaciones grandes ------------------------------------------------


@pytest.mark.parametrize("whose", ["audit", "chatty"])
def test_una_ordenacion_grande_no_usa_ficheros_temporales(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, whose: str
) -> None:
    """Lo que SQLite ordena no pasa por el disco, ocupe lo que ocupe.

    A partir de 2 MB lo ordenaba en un fichero temporal, y con el disco ocupado
    crearlo, escribirlo o borrarlo hacía esperar a la lectura: más de 1 s en el CI.
    """
    cfg = make_central_config(tmp_path, central={"chatty": {"enabled": True}})
    store = ChattyStore(cfg.db_path, central_config.load(cfg).chatty, clock=lambda: T0)
    # Sin directorio temporal no se puede crear el fichero: «unable to open database file».
    for name in ("TMP", "TEMP"):
        monkeypatch.setenv(name, str(tmp_path / "no-existe"))

    with closing(store), closing(audit.connect(cfg.db_path) if whose == "audit" else store._conn()) as conn:
        rows = conn.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 20000) "
            "SELECT i FROM n ORDER BY hex(randomblob(100))"  # unos 4 MB
        ).fetchall()

    assert len(rows) == 20_000
