"""Dobles compartidos por los tests de Chatty (sin red, sin reloj real).

- `FakeHttp`: mapa de URL a respuesta, con cola de llamadas para comprobar que
  el `device_code` y los tokens no salen en ninguna respuesta.
- `FakeIrc`: conexión de IRC en memoria (entrada por cola, salida en lista).
- `Clock`: reloj que se mueve a mano.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from typing import Any, Callable, Iterable

from sgpanel.central.chatty_twitch import HttpResult


class Clock:
    """Reloj inyectable: `clock()` lee y `advance()` mueve."""

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.value = float(start)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> float:
        self.value += float(seconds)
        return self.value


class FakeHttp:
    """Transporte HTTP de Twitch con rutas registradas a mano.

    `add(method, fragmento_de_url, status=200, body={...})`: casa con la URL que
    **contiene** ese fragmento, así vale con o sin query string.
    """

    def __init__(self) -> None:
        self.routes: list[tuple[str, str, list[tuple[int, Any]]]] = []
        self.calls: list[dict[str, Any]] = []

    def add(
        self,
        method: str,
        fragment: str,
        status: int = 200,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Añade una respuesta; si se repite la ruta, se consumen en orden."""
        for entry_method, entry_fragment, responses in self.routes:
            if entry_method == method and entry_fragment == fragment:
                responses.append(
                    (status, {"body": body, "headers": headers or {}})
                )
                return
        self.routes.append(
            (method, fragment, [(status, {"body": body, "headers": headers or {}})])
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        form: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> HttpResult:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "form": dict(form or {}),
            }
        )
        for entry_method, fragment, responses in self.routes:
            if entry_method == method and fragment in url and responses:
                status, payload = responses[0] if len(responses) == 1 else responses.pop(0)
                body = payload["body"]
                raw = (
                    body
                    if isinstance(body, bytes)
                    else json.dumps(body if body is not None else {}, ensure_ascii=False).encode("utf-8")
                )
                return HttpResult(status=status, body=raw, headers=payload["headers"])
        return HttpResult(status=404, body=b'{"message":"no route"}', headers={})

    def urls(self) -> list[str]:
        return [call["url"] for call in self.calls]

    def forms(self) -> list[dict[str, str]]:
        return [call["form"] for call in self.calls]


class PausingHttp(FakeHttp):
    """`FakeHttp` con una ruta que se queda esperando a que el test la suelte.

    Sirve para reproducir carreras de verdad: se arranca la llamada en un hilo,
    se espera a `wait_started()` y se hace lo que toque (borrar la cuenta, dejar
    de seguir el canal) antes de `release()`. Solo la **primera** petición que
    case con el fragmento se para.
    """

    def __init__(self) -> None:
        super().__init__()
        self._pause_fragment = ""
        self._paused = threading.Event()
        self._started = threading.Event()
        self._gate = threading.Event()

    def pause(self, fragment: str) -> None:
        """Deja en pausa la próxima petición que contenga `fragment`."""
        self._pause_fragment = str(fragment)
        self._paused.clear()
        self._started.clear()
        self._gate.clear()

    def wait_started(self, timeout: float = 5.0) -> bool:
        """¿Llegó ya la petición pausada? (bloquea hasta `timeout`)."""
        return self._started.wait(timeout)

    def release(self) -> None:
        self._gate.set()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        form: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> HttpResult:
        fragment = self._pause_fragment
        if fragment and fragment in url and not self._paused.is_set():
            self._paused.set()
            self._started.set()
            self._gate.wait(10.0)
        return super().request(method, url, headers=headers, form=form, timeout=timeout)


class FakeIrc:
    """Conexión de IRC en memoria: líneas por una cola y lo enviado en `sent`."""

    def __init__(self) -> None:
        self.inbox: deque[str] = deque()
        self.sent: list[str] = []
        self.connected = False
        self.closed = False
        self.fail_connect = 0

    def connect(self) -> None:
        if self.fail_connect:
            self.fail_connect -= 1
            raise OSError("sin red en los tests")
        self.connected = True

    def send(self, line: str) -> None:
        if not self.connected:
            raise OSError("IRC cerrado")
        self.sent.append(str(line))

    def read(self, timeout: float = 0.5) -> str | None:
        if not self.inbox:
            return None
        return self.inbox.popleft()

    def close(self) -> None:
        self.connected = False
        self.closed = True

    def feed(self, *lines: str) -> None:
        for line in lines:
            self.inbox.append(str(line))

    def sent_lines(self) -> list[str]:
        return list(self.sent)


def irc_factory(instances: list[FakeIrc] | None = None) -> Callable[..., FakeIrc]:
    """Fábrica de `FakeIrc`: cada conexión nueva es un doble que se apunta."""
    store = instances if instances is not None else []

    def factory(*_args: Any, **_kwargs: Any) -> FakeIrc:
        conn = FakeIrc()
        store.append(conn)
        return conn

    factory.instances = store  # type: ignore[attr-defined]
    return factory


def privmsg(
    channel: str,
    login: str,
    text: str,
    *,
    msg_id: str = "",
    display: str = "",
    user_id: str = "",
) -> str:
    """Línea PRIVMSG con los tags que usa el parser (Twitch manda `@` delante)."""
    tags = [f"login={login}", f"display-name={display or login}"]
    if msg_id:
        tags.append(f"id={msg_id}")
    if user_id:
        tags.append(f"user-id={user_id}")
    return f"@{';'.join(tags)} :{login}!{login}@{login}.tmi.twitch.tv PRIVMSG #{channel} :{text}"


def notice(channel: str, login: str, msg_id: str, **params: str) -> str:
    extra = ";".join(f"msg-param-{key}={value}" for key, value in params.items())
    tags = f"login={login};display-name={login};msg-id={msg_id}" + (f";{extra}" if extra else "")
    return f"@{tags} :tmi.twitch.tv USERNOTICE #{channel} :hola"


def join(channel: str, login: str) -> str:
    return f":{login}!{login}@{login}.tmi.twitch.tv JOIN #{channel}"


def part(channel: str, login: str) -> str:
    return f":{login}!{login}@{login}.tmi.twitch.tv PART #{channel}"


def names(channel: str, logins: Iterable[str]) -> list[str]:
    payload = " ".join(str(item) for item in logins)
    return [
        f":tmi.twitch.tv 353 justinfan12345 = #{channel} :{payload}",
        f":tmi.twitch.tv 366 justinfan12345 #{channel} :End of /NAMES list",
    ]
