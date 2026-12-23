"""Comprobar la sesión en cada petición no puede depender de escribir en la base.

Con el disco parado o con otra conexión con el turno de escritura cogido, comprobar la
sesión no debe esperar: el panel tiene que contestar a todos. Y guardar `last_seen` no
puede ser cosa de cada petición: lo guarda un solo hilo, con margen de sobra para los
90 s durante los que una sesión cuenta como «en el panel» (`conflict.LIVE_SEEN_WITHIN_S`).

Sin red y sin `time.sleep`: el reloj se inyecta (`build_app(clock=...)`) y las sesiones se
abren con `open_steam_session(now=...)`. Las peticiones van por ASGI con `Call`, que
devuelve el control cuando el cliente ya tiene la respuesta, aunque la aplicación siga
haciendo cosas después de contestar. Cuentas sintéticas (`7656119000000000x`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from sgpanel import audit, deps, sessions
from sgpanel.auditmodel import Actor
from sgpanel.conflict import LIVE_SEEN_WITHIN_S
from sgpanel.routes import auth_pages

from .test_authcore import (
    ABSOLUTE_S,
    IDLE_S,
    IP,
    MEMBER,
    NOW,
    OWNER,
    audit_rows,
    build_app,
    open_steam_session,
    seed_user,
    session_row,
    steam_client,
    steam_config,
    use_cookie,
)

CSRF = "csrf-de-prueba"


class Call:
    """Una petición al panel por ASGI: `reply()` vuelve cuando el cliente ya tiene toda la respuesta.

    `TestClient` no sirve para esto: no vuelve hasta que la aplicación acaba del todo, y aquí
    importa justo lo que la aplicación hace después de contestar. Con `hold`, el cliente es lento:
    no lee el cuerpo hasta que se active.
    """

    def __init__(
        self,
        app,
        method: str,
        path: str,
        token: str | None = None,
        csrf: str | None = None,
        hold: asyncio.Event | None = None,
        ip: str = IP,
    ) -> None:
        cookies = []
        headers = [(b"host", b"testserver")]
        if token is not None:
            cookies.append(f"{deps.SESSION_COOKIE}={token}")
        if csrf is not None:
            cookies.append(f"{deps.CSRF_COOKIE}={csrf}")
            headers.append((b"x-csrf-token", csrf.encode()))
        if cookies:
            headers.append((b"cookie", "; ".join(cookies).encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
            "scheme": "https", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
            "headers": headers, "client": (ip, 4567), "server": ("testserver", 443),
        }
        self.status: int | None = None
        self.started = asyncio.Event()
        self._hold = hold
        self._asked = False
        self._answered = asyncio.Event()
        self.task = asyncio.create_task(app(scope, self._receive, self._send))

    async def _receive(self):
        if self._asked:
            await asyncio.Event().wait()  # el cliente sigue ahí, sin mandar nada más
        self._asked = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(self, message) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.started.set()
            if self._hold is not None:
                await self._hold.wait()
        elif message["type"] == "http.response.body" and not message.get("more_body", False):
            self._answered.set()

    async def reply(self) -> int | None:
        await asyncio.wait_for(self._answered.wait(), 30)
        return self.status

    async def finish(self) -> None:
        await asyncio.wait_for(self.task, 30)


@contextlib.contextmanager
def writing(db: Path):
    """Otra conexión con el turno de escritura cogido; `ROLLBACK` lo suelta."""
    conn = sqlite3.connect(str(db), timeout=5.0, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()


def warm_pool(db: Path, count: int = 6) -> None:
    """Deja `count` conexiones guardadas, como un panel que lleva un rato en marcha: así la prueba no abre ficheros."""
    borrowed = [audit.connect(db) for _ in range(count)]
    for conn in borrowed:
        conn.execute("SELECT COUNT(*) FROM user_sessions").fetchone()
    for conn in borrowed:
        conn.close()


def _en_la_base(db: Path, sql: str, datos: tuple[object, ...] = ()) -> None:
    """Ejecuta un cambio suelto, como otro proceso que toca la base a la vez."""
    conn = sqlite3.connect(str(db), isolation_level=None)
    try:
        conn.execute(sql, datos)
    finally:
        conn.close()


# -- 1. comprobar la sesión no espera al turno de escritura -----------------


def test_una_consulta_no_espera_al_turno_de_escritura(tmp_path: Path):
    """Con otra conexión escribiendo, el `GET /` contesta; guardar `last_seen` espera fuera."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)

    async def main() -> None:
        async with app.router.lifespan_context(app):
            warm_pool(cfg.db_path)
            with writing(cfg.db_path):
                call = Call(app, "GET", "/", token=token)
                assert await call.reply() == 200
                assert not call.task.done()  # queda guardar `last_seen`
            await call.finish()

    asyncio.run(main())
    assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW, abs=1e-6)


# -- 2. mientras una petición espera, el panel contesta a las demás ---------


def test_mientras_una_peticion_espera_el_panel_contesta_a_las_demas(tmp_path: Path):
    """45 POST esperan su turno para guardar la actividad; a los demás se les contesta igual.

    Son más que los 40 hilos con los que se contesta: si esperasen ahí, no quedaría ninguno libre.
    """
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token_post, sid_post = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)
    token_otra, _sid_otra = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    async def main() -> None:
        async with app.router.lifespan_context(app):
            warm_pool(cfg.db_path)
            with writing(cfg.db_path):
                posts = [
                    Call(app, "POST", "/api/session/touch", token=token_post, csrf=CSRF, ip=f"203.0.113.{n}")
                    for n in range(45)
                ]
                otra = Call(app, "GET", "/", token=token_otra)
                login = Call(app, "GET", "/login")
                assert await otra.reply() == 200
                assert await login.reply() == 200
                assert not any(post.task.done() for post in posts)  # siguen esperando su turno
            assert {await post.reply() for post in posts} == {200}
            for call in (*posts, otra, login):
                await call.finish()

    asyncio.run(main())
    assert float(session_row(cfg.db_path, sid_post)["last_activity"]) == pytest.approx(NOW, abs=1e-6)


# -- 3 y 4. preguntar seguido no abre conexiones ni escribe cada vez --------


def test_preguntar_no_abre_conexiones(tmp_path: Path, monkeypatch):
    """Tres `GET /` seguidos, con el reloj avanzando 20 s, no abren ni una conexión."""
    cfg = steam_config(tmp_path)
    clock = {"t": NOW}
    app = build_app(cfg, clock=lambda: clock["t"])
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, _sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    with steam_client(cfg, app=app) as (_app, client):
        use_cookie(client, token)
        assert client.get("/").status_code == 200  # calienta las conexiones guardadas
        abiertas: list[tuple[object, ...]] = []
        de_verdad = sqlite3.connect

        def contando(*args, **kwargs):
            abiertas.append(args)
            return de_verdad(*args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", contando)
        for paso in range(1, 4):
            clock["t"] = NOW + 20 * paso
            assert client.get("/").status_code == 200
        assert abiertas == []


def test_preguntar_seguido_no_escribe_cada_vez(tmp_path: Path):
    """Cinco `GET /` en cinco segundos no cambian nada de la base."""
    cfg = steam_config(tmp_path)
    clock = {"t": NOW}
    app = build_app(cfg, clock=lambda: clock["t"])
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, _sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    with steam_client(cfg, app=app) as (_app, client):
        use_cookie(client, token)
        assert client.get("/").status_code == 200
        observadora = sqlite3.connect(str(cfg.db_path))
        try:
            antes = observadora.execute("PRAGMA data_version").fetchone()[0]
            for paso in range(1, 6):
                clock["t"] = NOW + paso
                assert client.get("/").status_code == 200
            despues = observadora.execute("PRAGMA data_version").fetchone()[0]
        finally:
            observadora.close()
    assert despues == antes


# -- 5 a 7. `last_seen` no se queda atrás y se corrige ---------------------


def test_last_seen_no_se_queda_atras(tmp_path: Path):
    """Preguntas cada 5 s durante 2 min y luego cada 60 s durante 6 min (pestaña en segundo plano)."""
    cfg = steam_config(tmp_path)
    clock = {"t": NOW}
    app = build_app(cfg, clock=lambda: clock["t"])
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    momentos = [NOW + 5 * paso for paso in range(1, 25)]  # 2 min, cada 5 s
    momentos += [NOW + 120 + 60 * paso for paso in range(1, 7)]  # 6 min, cada 60 s

    async def main() -> None:
        async with app.router.lifespan_context(app):
            for momento in momentos:
                clock["t"] = momento
                fila = session_row(cfg.db_path, sid)
                assert momento - float(fila["last_seen"]) < LIVE_SEEN_WITHIN_S - 10
                call = Call(app, "GET", "/", token=token)
                assert await call.reply() == 200
                await call.finish()

    asyncio.run(main())
    assert float(session_row(cfg.db_path, sid)["last_activity"]) == pytest.approx(NOW, abs=1e-6)


def test_el_margen_de_last_seen_cabe_en_los_90_segundos():
    """Lo que tarda en guardarse `last_seen` más 60 s tiene que caber en la ventana de 90 s."""
    assert sessions.SEEN_EVERY_S > 0
    assert sessions.SEEN_EVERY_S + 60 < LIVE_SEEN_WITHIN_S


def test_un_reloj_que_vuelve_atras_corrige_last_seen(tmp_path: Path):
    """Si el reloj salta al pasado, la siguiente pregunta deja `last_seen` en el reloj nuevo."""
    cfg = steam_config(tmp_path)
    clock = {"t": NOW + 600}
    app = build_app(cfg, clock=lambda: clock["t"])
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    async def pregunta() -> None:
        call = Call(app, "GET", "/", token=token)
        assert await call.reply() == 200
        await call.finish()

    async def main() -> None:
        async with app.router.lifespan_context(app):
            await pregunta()
            assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW + 600, abs=1e-6)
            clock["t"] = NOW + 60
            await pregunta()
            assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW + 60, abs=1e-6)

    asyncio.run(main())


def test_una_peticion_lenta_no_atrasa_last_seen(tmp_path: Path):
    """Una descarga que acaba después de otras peticiones no devuelve `last_seen` a cuando empezó."""
    cfg = steam_config(tmp_path)
    clock = {"t": NOW}
    app = build_app(cfg, clock=lambda: clock["t"])
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)

    async def main() -> None:
        async with app.router.lifespan_context(app):
            lee = asyncio.Event()
            lenta = Call(app, "GET", "/", token=token, hold=lee)
            await asyncio.wait_for(lenta.started.wait(), 30)
            clock["t"] = NOW + 100
            otra = Call(app, "GET", "/", token=token)
            assert await otra.reply() == 200
            await otra.finish()
            lee.set()
            assert await lenta.reply() == 200
            await lenta.finish()

    asyncio.run(main())
    assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW + 100, abs=1e-6)


# -- 8. lo que se cierra no entra en la siguiente petición ------------------


def _cierra_como(cual: str, cfg, sid: str, clock: dict[str, float]) -> None:
    if cual == "sesion_cerrada":
        sessions.close(
            cfg.db_path, sid, "revoked", NOW, Actor(steam64=OWNER, session_id="", ip=IP), audit.writer
        )
    elif cual == "ended_at_de_otro_proceso":
        _en_la_base(
            cfg.db_path,
            "UPDATE user_sessions SET ended_at = ?, end_reason = 'revoked' WHERE session_id = ?",
            (NOW, sid),
        )
    elif cual == "inactividad":
        clock["t"] = NOW + IDLE_S + 1
    elif cual == "tope_absoluto":
        _en_la_base(
            cfg.db_path, "UPDATE user_sessions SET created_at = ? WHERE session_id = ?", (NOW - ABSOLUTE_S - 1, sid)
        )
    elif cual == "deshabilitado":
        _en_la_base(cfg.db_path, "UPDATE users SET disabled = 1 WHERE steam64 = ?", (MEMBER,))
    elif cual == "sin_ficha":
        _en_la_base(cfg.db_path, "DELETE FROM users WHERE steam64 = ?", (MEMBER,))
    elif cual == "fila_borrada":
        _en_la_base(cfg.db_path, "DELETE FROM user_sessions WHERE session_id = ?", (sid,))
    else:
        raise AssertionError(cual)


@pytest.mark.parametrize(
    "cierre",
    [
        "sesion_cerrada",
        "ended_at_de_otro_proceso",
        "inactividad",
        "tope_absoluto",
        "deshabilitado",
        "sin_ficha",
        "fila_borrada",
    ],
)
def test_lo_que_se_cierra_no_entra_en_la_siguiente_peticion(tmp_path: Path, cierre: str):
    """Lo que se cierra por cualquier vía ya no vale en la siguiente petición, ni en la otra."""
    cfg = steam_config(tmp_path)
    clock = {"t": NOW}
    app = build_app(cfg, clock=lambda: clock["t"])
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    with steam_client(cfg, app=app) as (_app, client):
        use_cookie(client, token)
        assert client.get("/api/me").status_code == 200
        _cierra_como(cierre, cfg, sid, clock)
        assert client.get("/api/me").status_code == 401
        assert client.get("/api/me").status_code == 401


# -- 9 y 10. vencidas y actividad a la vez ---------------------------------


def test_vencida_con_peticiones_a_la_vez_se_apunta_una_vez(tmp_path: Path):
    """Ocho peticiones a la vez con la sesión vencida: todas dicen que no y se audita un solo cierre."""
    cfg = steam_config(tmp_path)
    build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    barrera = threading.Barrier(8)
    resultados: list[object] = []

    def pregunta() -> None:
        barrera.wait(30)
        resultados.append(
            sessions.validate(cfg.db_path, token, NOW + IDLE_S + 1, IDLE_S, ABSOLUTE_S, False, audit.writer)
        )

    hilos = [threading.Thread(target=pregunta) for _ in range(8)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=30)
    assert not any(hilo.is_alive() for hilo in hilos)
    assert resultados == [None] * 8
    eventos = [r for r in audit_rows(cfg.db_path, "session_end") if r["target"] == f"session:{sid}"]
    assert len(eventos) == 1


def test_si_la_actividad_llega_antes_que_el_cierre_la_sesion_sigue(tmp_path: Path, monkeypatch):
    """La actividad confirmada justo antes de cerrar una sesión vencida la salva."""
    cfg = steam_config(tmp_path)
    build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - IDLE_S - 200)

    suelta = sqlite3.connect(str(cfg.db_path), timeout=5.0, isolation_level=None)
    suelta.execute("BEGIN IMMEDIATE")
    suelta.execute("UPDATE user_sessions SET last_activity = ? WHERE session_id = ?", (NOW, sid))

    mirada = threading.Event()
    de_verdad = sessions._expiry

    def espia(*args, **kwargs):
        resultado = de_verdad(*args, **kwargs)
        mirada.set()
        return resultado

    monkeypatch.setattr(sessions, "_expiry", espia)
    salida: dict[str, object] = {}

    def valida() -> None:
        salida["sesion"] = sessions.validate(cfg.db_path, token, NOW, IDLE_S, ABSOLUTE_S, False, audit.writer)

    hilo = threading.Thread(target=valida)
    try:
        hilo.start()
        mirada.wait(1)  # hoy no llega: `validate` espera al turno antes de mirar
        suelta.execute("COMMIT")
        hilo.join(timeout=30)
        assert not hilo.is_alive()
    finally:
        if suelta.in_transaction:
            suelta.execute("ROLLBACK")
        suelta.close()

    assert salida.get("sesion") is not None
    assert session_row(cfg.db_path, sid)["ended_at"] is None
    assert [r for r in audit_rows(cfg.db_path, "session_end") if r["target"] == f"session:{sid}"] == []


# -- 11 y 12. si la base no se puede leer o escribir ------------------------


def test_si_la_base_no_se_puede_leer_no_se_entra(tmp_path: Path, monkeypatch):
    """Sin poder leer la base, el panel da 500; al volver la base, 200 otra vez."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, _sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    def roto(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        use_cookie(client, token)
        assert client.get("/").status_code == 200
        with monkeypatch.context() as m:
            m.setattr(sqlite3, "connect", roto)
            m.setattr(audit, "connect", roto)
            assert client.get("/").status_code == 500
        assert client.get("/").status_code == 200


def test_no_poder_guardar_last_seen_no_echa_a_nadie(tmp_path: Path, caplog):
    """Si no se puede guardar `last_seen`, la petición sigue valiendo y queda un aviso."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, _sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)
    _en_la_base(
        cfg.db_path,
        "CREATE TRIGGER no_se_puede BEFORE UPDATE OF last_seen ON user_sessions "
        "BEGIN SELECT RAISE(ABORT, 'disco lleno'); END",
    )

    with caplog.at_level(logging.WARNING):
        with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
            use_cookie(client, token)
            assert client.get("/").status_code == 200
    assert [r for r in caplog.records if r.levelno >= logging.WARNING and "last_seen" in r.getMessage()]


def test_una_peticion_que_falla_tambien_cuenta_como_vista(tmp_path: Path, monkeypatch):
    """Si la ruta falla, quien preguntó sigue estando en el panel: su hora se guarda igual."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)

    def falla(*args, **kwargs):
        raise RuntimeError("la ruta falla")

    monkeypatch.setattr(auth_pages, "render", falla)
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        use_cookie(client, token)
        assert client.get("/").status_code == 500
    assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW, abs=1e-6)


def test_guardar_la_hora_no_toca_una_sesion_cerrada(tmp_path: Path):
    """La hora se guarda después de contestar: si la sesión se cerró entretanto, su fila ya no cambia."""
    cfg = steam_config(tmp_path)
    build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    _token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)
    sessions.close(cfg.db_path, sid, "revoked", NOW - 50, Actor(steam64=OWNER, session_id="", ip=IP), audit.writer)
    sessions.store_seen(cfg.db_path, {sid: NOW})
    assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW - 100, abs=1e-6)


# -- 13. un solo hilo guarda `last_seen` -----------------------------------


def test_un_solo_hilo_guarda_last_seen(tmp_path: Path, monkeypatch):
    """Cinco peticiones a la vez con el turno de escritura cogido: las cinco contestan y guarda un solo hilo."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    sesiones = [open_steam_session(cfg.db_path, MEMBER, now=NOW - 100) for _ in range(5)]

    de_verdad = sessions.store_seen
    cerrojo = threading.Lock()
    dentro: list[int] = []
    maximo = {"a_la_vez": 0}

    def despierta(*args, **kwargs):
        with cerrojo:
            dentro.append(1)
            maximo["a_la_vez"] = max(maximo["a_la_vez"], len(dentro))
        try:
            return de_verdad(*args, **kwargs)
        finally:
            with cerrojo:
                dentro.pop()

    monkeypatch.setattr(sessions, "store_seen", despierta)

    async def main() -> None:
        async with app.router.lifespan_context(app):
            warm_pool(cfg.db_path)
            with writing(cfg.db_path):
                calls = [Call(app, "GET", "/", token=token) for token, _sid in sesiones]
                estados = await asyncio.gather(*(call.reply() for call in calls))
                assert all(estado == 200 for estado in estados)
                limite = time.monotonic() + 10
                while time.monotonic() < limite and sum(not call.task.done() for call in calls) > 1:
                    await asyncio.sleep(0.01)
                assert sum(not call.task.done() for call in calls) <= 1
            await asyncio.gather(*(call.finish() for call in calls))

    asyncio.run(main())
    for _token, sid in sesiones:
        assert float(session_row(cfg.db_path, sid)["last_seen"]) == pytest.approx(NOW, abs=1e-6)
    assert maximo["a_la_vez"] <= 1


# -- 14 y 15. los hilos del disco y la actividad humana --------------------


def test_la_sesion_no_depende_de_los_hilos_del_disco(tmp_path: Path):
    """Con el único hilo de trabajo ocupado esperando órdenes, `GET /` sigue contestando."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, _sid = open_steam_session(cfg.db_path, MEMBER, now=NOW)

    async def main(hilo_unico: ThreadPoolExecutor) -> None:
        async with app.router.lifespan_context(app):
            loop = asyncio.get_running_loop()
            loop.set_default_executor(hilo_unico)
            puerta = threading.Event()
            ocupado = loop.run_in_executor(None, puerta.wait)
            try:
                call = Call(app, "GET", "/", token=token)
                assert await call.reply() == 200
                assert not ocupado.done()
                await call.finish()
            finally:
                puerta.set()
                await ocupado

    hilo_unico = ThreadPoolExecutor(max_workers=1)
    try:
        asyncio.run(main(hilo_unico))
    finally:
        hilo_unico.shutdown(wait=False)


def test_un_post_guarda_la_actividad_antes_de_contestar(tmp_path: Path):
    """Cuando el POST ya ha contestado, la actividad humana ya está en la base."""
    cfg = steam_config(tmp_path)
    app = build_app(cfg)
    seed_user(cfg.db_path, MEMBER, "Miembro")
    token, sid = open_steam_session(cfg.db_path, MEMBER, now=NOW - 100)

    async def main() -> None:
        async with app.router.lifespan_context(app):
            call = Call(app, "POST", "/api/session/touch", token=token, csrf=CSRF)
            assert await call.reply() == 200
            assert float(session_row(cfg.db_path, sid)["last_activity"]) == pytest.approx(NOW, abs=1e-6)
            await call.finish()

    asyncio.run(main())
