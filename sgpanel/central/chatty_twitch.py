"""Cuentas de Twitch del panel: device flow desde la web y tokens cifrados.

PLAN-FINAL §4.A. El Client ID de la app **pública** de Twitch (sin client
secret) sale de la variable de entorno que nombra `[central.chatty]
client_id_env` (`SGPANEL_TWITCH_CLIENT_ID`) o, si está vacía, de
`DEFAULT_TWITCH_CLIENT_ID`. Los tokens se guardan cifrados con
`cryptography.fernet.Fernet` y la clave de `key_env` (`SGPANEL_CHATTY_KEY`) o,
si falta, la de `chatty.key` junto a la base (se genera si no existe). Si no hay
Client ID, las cuentas están desactivadas (`capabilities.accounts = false`) y
Chatty sigue en IRC anónimo.

Flujo (Device Code Grant Flow, sin URL de retorno pública):

1. `POST https://id.twitch.tv/oauth2/device` -> `device_code, user_code,
   verification_uri, interval, expires_in`.
2. Sondeo de `POST https://id.twitch.tv/oauth2/token` con
   `grant_type=urn:ietf:params:oauth:grant-type:device_code`, como mucho una vez
   por `interval` y sin hilo propio (lo pide la vista con un POST, porque el
   canje que termina bien persiste la cuenta).
3. Al aceptar: `access_token, refresh_token, expires_in, scope`; después
   `GET https://id.twitch.tv/oauth2/validate` da `user_id, login, scopes`.
4. Refresco con `grant_type=refresh_token` (sin secret en cliente público). El
   refresh token es **de un solo uso**: el nuevo se guarda cifrado en la misma
   transacción.
5. Revocación al borrar la cuenta (mejor esfuerzo).

**Nada de esto sale nunca en una respuesta HTTP, en la auditoría, en el log ni
en una herramienta de NexoBot:** el `device_code` se queda en memoria del
servidor y los tokens solo se leen aquí para llamar a Twitch.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .. import audit
from .chatty import ChattyStore
from .config import CHATTY_SCOPES, DEFAULT_TWITCH_CLIENT_ID, ChattyConfig

logger = logging.getLogger("sgpanel.chatty")

DEVICE_URL = "https://id.twitch.tv/oauth2/device"
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
VALIDATE_URL = "https://id.twitch.tv/oauth2/validate"
REVOKE_URL = "https://id.twitch.tv/oauth2/revoke"
HELIX_URL = "https://api.twitch.tv/helix"

#: Se refresca el token de acceso este margen antes de que caduque.
REFRESH_MARGIN_SECONDS = 120.0

#: Reintentos de la escritura del token rotado: SQLite puede estar ocupado un
#: instante (`audit.connect` con `timeout`) justo después de que Twitch consuma
#: el refresh token de un solo uso. El par nuevo nunca puede perderse.
STORE_REFRESH_ATTEMPTS = 3
STORE_REFRESH_BACKOFF_SECONDS = 0.05

#: Flujos de device code vivos a la vez (PLAN-FINAL §4.A).
MAX_LIVE_FLOWS = 5

#: Tope de páginas de `moderation/channels` (100 por página): 100 canales.
MAX_MODERATED_PAGES = 20

#: Tope de bytes de una respuesta de Twitch que se acepta.
MAX_HTTP_BYTES = 4 * 1024 * 1024

#: Intervalo de validación de tokens (requisito de Twitch: cada hora).
VALIDATE_INTERVAL_SECONDS = 3600.0


@dataclass(frozen=True)
class Chatters:
    """Resultado de Get Chatters: las filas y si se recorrieron **todas** páginas.

    Con más de `MAX_MODERATED_PAGES` páginas la lista es parcial: la ausencia de
    una cuenta no dice nada y el servicio no puede cerrar presencias con ella.
    """

    rows: list[dict[str, Any]]
    complete: bool


def normalize_scopes(value: Any) -> str:
    """`scope` de Twitch (texto o array) -> el formato separado por espacios.

    `/oauth2/validate` devuelve `scopes` como array y el refresco `scope` a
    veces como array y a veces como texto: se guarda siempre igual que la
    validación, que es lo que leen `capabilities`, `token_for_irc` y Get
    Chatters.
    """
    if isinstance(value, (list, tuple, set)):
        return " ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


class TwitchError(Exception):
    """Fallo de Twitch con su código HTTP y su `message` (`authorization_pending`…).

    El texto es el de Twitch, que no lleva tokens; nunca se construye con el
    `device_code` ni con un token.
    """

    def __init__(self, status: int, code: str = "", detail: str = "") -> None:
        self.status = int(status)
        self.code = str(code or "")
        self.detail = str(detail or "")
        super().__init__(f"Twitch respondió {self.status}" + (f": {self.code}" if self.code else ""))


class SecretKeyError(ValueError):
    """`SGPANEL_CHATTY_KEY` no es una clave Fernet válida (sin enseñar el valor)."""


@dataclass(frozen=True)
class HttpResult:
    """Respuesta mínima de un transporte HTTP (real o falso en tests)."""

    status: int
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)

    def json(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            return {}
        return doc if isinstance(doc, dict) else {}

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """No sigue ningún 3xx: un token no se reenvía a otro origen."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


class UrllibTwitchHttp:
    """Transporte real: `urllib` con TLS verificado, sin redirecciones ni proxy."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            _NoRedirect(),
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        form: Mapping[str, str] | None = None,
        timeout: float = 20.0,
    ) -> HttpResult:
        data = None
        send_headers = {"User-Agent": "sgpanel-chatty"}
        send_headers.update(dict(headers or {}))
        if form is not None:
            data = urllib.parse.urlencode(dict(form)).encode("utf-8")
            send_headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(url, data=data, headers=send_headers, method=method)
        try:
            with self._opener.open(request, timeout=timeout) as response:
                body = response.read(MAX_HTTP_BYTES + 1)
                status = int(response.status)
                head = {str(key): str(value) for key, value in response.headers.items()}
        except urllib.error.HTTPError as exc:
            body = exc.read(MAX_HTTP_BYTES + 1) if exc.fp is not None else b""
            status = int(exc.code)
            head = {str(key): str(value) for key, value in (exc.headers or {}).items()}
        except (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException) as exc:
            raise TwitchError(0, "", f"no se pudo conectar con Twitch ({type(exc).__name__})") from None
        if len(body) > MAX_HTTP_BYTES:
            raise TwitchError(status, "", "respuesta demasiado grande")
        return HttpResult(status=status, body=body, headers=head)


# -- cifrado ----------------------------------------------------------------


class SecretBox:
    """Cifra y descifra los tokens con Fernet (la clave nunca se registra)."""

    def __init__(self, key: str) -> None:
        from cryptography.fernet import Fernet

        try:
            self._fernet = Fernet(str(key).strip().encode("ascii"))
        except (ValueError, TypeError, UnicodeEncodeError) as exc:
            raise SecretKeyError(
                "SGPANEL_CHATTY_KEY no es una clave Fernet válida "
                "(genérala con `python -c \"from cryptography.fernet import Fernet; "
                "print(Fernet.generate_key().decode())\"`)"
            ) from exc

    def encrypt(self, text: str) -> bytes:
        return self._fernet.encrypt(str(text).encode("utf-8"))

    def decrypt(self, blob: Any) -> str:
        from cryptography.fernet import InvalidToken

        if blob is None:
            return ""
        data = bytes(blob) if not isinstance(blob, str) else blob.encode("utf-8")
        try:
            return self._fernet.decrypt(data).decode("utf-8")
        except InvalidToken as exc:
            raise SecretKeyError(
                "un token guardado no se puede descifrar con SGPANEL_CHATTY_KEY"
            ) from exc


#: Fichero donde se genera la clave Fernet si no hay variable de entorno.
CHATTY_KEY_FILE = "chatty.key"


def _read_key_file(path: Path) -> str:
    """Contenido de `chatty.key`, sin contenido vacío; nunca refleja el valor."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SecretKeyError(
            f"no se pudo leer el fichero de clave de Chatty {path} ({type(exc).__name__})"
        ) from None
    try:
        key = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        key = ""
    if not key:
        raise SecretKeyError(
            f"el fichero de clave de Chatty {path} no contiene una clave Fernet válida"
        )
    return key


def _write_key_file(path: Path, key: str) -> bool:
    """Crea `chatty.key` completo de una vez (modo 0600) sin pisar nunca uno existente.

    Se escribe en un `.tmp` y se publica con `os.link`, que falla si el destino
    ya existe: si otro proceso lo creó entre medias, gana el suyo (devuelve
    False) y sus tokens siguen descifrándose. `os.replace` lo habría pisado.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write((key + "\n").encode("ascii"))
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                return False
            return True
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except OSError as exc:
        raise SecretKeyError(
            f"no se pudo crear el fichero de clave de Chatty {path} ({type(exc).__name__})"
        ) from None


def load_secret_box(
    config: ChattyConfig,
    env: Mapping[str, str],
    db_path: str | Path | None = None,
    *,
    generate: bool = True,
) -> SecretBox | None:
    """El `SecretBox` del proceso, o None si no hay clave (cuentas desactivadas).

    La variable de `key_env` manda si tiene valor; una variable con valor
    inválido es `SecretKeyError` y **nunca** cae al fichero. Sin variable se usa
    `chatty.key` junto a la base: si existe se lee (inválido = error sin
    sobrescribir); si no existe y `generate`, se genera sin pisar nunca otro.
    """
    raw = env.get(config.key_env, "")
    key = str(raw or "").strip()
    if key:
        return SecretBox(key)
    if db_path is None:
        return None
    path = Path(db_path).parent / CHATTY_KEY_FILE
    if path.exists():
        file_key = _read_key_file(path)
        try:
            return SecretBox(file_key)
        except SecretKeyError:
            raise SecretKeyError(
                f"el fichero de clave de Chatty {path} no contiene una clave Fernet válida"
            ) from None
    if not generate:
        return None
    from cryptography.fernet import Fernet

    generated = Fernet.generate_key().decode("ascii")
    if not _write_key_file(path, generated):
        # Otro proceso lo creó a la vez: se usa el suyo.
        return SecretBox(_read_key_file(path))
    logger.warning(
        "Chatty: generada clave de Chatty en %s; guárdala en copia de seguridad junto a la base",
        path,
    )
    return SecretBox(generated)


# -- cliente de Twitch ------------------------------------------------------


class TwitchClient:
    """Las llamadas de Twitch que usa Chatty (OAuth y Helix), con transporte inyectable."""

    def __init__(
        self,
        client_id: str,
        *,
        http: Any | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.client_id = str(client_id or "")
        self.http = http if http is not None else UrllibTwitchHttp()
        self.timeout = float(timeout)

    # -- utilidades ------------------------------------------------------
    @staticmethod
    def _error(result: HttpResult) -> TwitchError:
        detail = ""
        code = ""
        try:
            doc = result.json()
        except Exception:  # noqa: BLE001 - un cuerpo raro no cambia el error
            doc = {}
        if isinstance(doc, dict):
            code = str(doc.get("message") or doc.get("error") or "")
            detail = str(doc.get("error_description") or "")
        return TwitchError(result.status, code, detail)

    def _json(self, result: HttpResult) -> dict[str, Any]:
        if result.status < 200 or result.status >= 300:
            raise self._error(result)
        return result.json()

    def _helix(self, path: str, token: str, params: Iterable[tuple[str, str]]) -> dict[str, Any]:
        query = urllib.parse.urlencode(list(params), doseq=True)
        url = f"{HELIX_URL}{path}" + (f"?{query}" if query else "")
        result = self.http.request(
            "GET",
            url,
            headers={"Client-Id": self.client_id, "Authorization": f"Bearer {token}"},
            timeout=self.timeout,
        )
        return self._json(result)

    # -- OAuth -----------------------------------------------------------
    def device_start(self) -> dict[str, Any]:
        """`POST /oauth2/device`: `device_code, user_code, verification_uri…`."""
        result = self.http.request(
            "POST",
            DEVICE_URL,
            form={"client_id": self.client_id, "scopes": " ".join(CHATTY_SCOPES)},
            timeout=self.timeout,
        )
        doc = self._json(result)
        for key in ("device_code", "user_code", "verification_uri"):
            if not isinstance(doc.get(key), str) or not doc.get(key):
                raise TwitchError(result.status, "", f"respuesta de device sin `{key}`")
        return doc

    def device_poll(self, device_code: str) -> dict[str, Any]:
        """Un sondeo del device flow. `authorization_pending` llega como `TwitchError`."""
        result = self.http.request(
            "POST",
            TOKEN_URL,
            form={
                "client_id": self.client_id,
                "scopes": " ".join(CHATTY_SCOPES),
                "device_code": str(device_code),
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
            timeout=self.timeout,
        )
        return self._json(result)

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        """`grant_type=refresh_token`; devuelve los tokens nuevos (rotados)."""
        result = self.http.request(
            "POST",
            TOKEN_URL,
            form={
                "grant_type": "refresh_token",
                "refresh_token": str(refresh_token),
                "client_id": self.client_id,
            },
            timeout=self.timeout,
        )
        return self._json(result)

    def validate(self, access_token: str) -> dict[str, Any]:
        """`GET /oauth2/validate` -> `client_id, login, scopes, user_id, expires_in`."""
        result = self.http.request(
            "GET",
            VALIDATE_URL,
            headers={"Authorization": f"OAuth {access_token}"},
            timeout=self.timeout,
        )
        return self._json(result)

    def revoke(self, token: str) -> None:
        """`POST /oauth2/revoke` (mejor esfuerzo: un fallo no impide el borrado)."""
        self.http.request(
            "POST",
            REVOKE_URL,
            form={"client_id": self.client_id, "token": str(token)},
            timeout=self.timeout,
        )

    # -- Helix -----------------------------------------------------------
    def get_users(
        self, token: str, *, login: str = "", user_id: str = ""
    ) -> list[dict[str, Any]]:
        params: list[tuple[str, str]] = []
        if login:
            params.append(("login", str(login).lower()))
        if user_id:
            params.append(("id", str(user_id)))
        doc = self._helix("/users", token, params)
        data = doc.get("data")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def get_streams(self, token: str, logins: Iterable[str]) -> list[dict[str, Any]]:
        params = [("user_login", str(item).lower()) for item in logins if str(item)]
        if not params:
            return []
        doc = self._helix("/streams", token, params)
        data = doc.get("data")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def get_chatters(
        self, token: str, *, broadcaster_id: str, moderator_id: str
    ) -> Chatters:
        """Todas las páginas de `chat/chatters` (o las que quepan en el tope).

        `complete` es False si se agotaron las `MAX_MODERATED_PAGES` páginas y
        Twitch seguía dando cursor: la lista es parcial y sus ausencias no
        valen para cerrar presencias.
        """
        out: list[dict[str, Any]] = []
        after = ""
        complete = True
        for _ in range(MAX_MODERATED_PAGES):
            params = [
                ("broadcaster_id", str(broadcaster_id)),
                ("moderator_id", str(moderator_id)),
                ("first", "1000"),
            ]
            if after:
                params.append(("after", after))
            doc = self._helix("/chat/chatters", token, params)
            data = doc.get("data")
            if isinstance(data, list):
                out.extend(item for item in data if isinstance(item, dict))
            pagination = doc.get("pagination")
            cursor = ""
            if isinstance(pagination, dict):
                cursor = str(pagination.get("cursor") or "")
            if not cursor:
                complete = True
                break
            after = cursor
            complete = False
        return Chatters(rows=out, complete=complete)

    def get_moderated_channels(self, token: str, user_id: str) -> list[str]:
        """Ids de los canales donde esa cuenta es moderadora (paginado)."""
        out: list[str] = []
        after = ""
        for _ in range(MAX_MODERATED_PAGES):
            params = [("user_id", str(user_id)), ("first", "100")]
            if after:
                params.append(("after", after))
            doc = self._helix("/moderation/channels", token, params)
            data = doc.get("data")
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        broadcaster = str(item.get("broadcaster_id") or "")
                        if broadcaster:
                            out.append(broadcaster)
            pagination = doc.get("pagination")
            cursor = ""
            if isinstance(pagination, dict):
                cursor = str(pagination.get("cursor") or "")
            if not cursor:
                break
            after = cursor
        return out


# -- cuentas ----------------------------------------------------------------


class ChattyAccounts:
    """Cuentas de Twitch guardadas (cifradas) y flujos de device code vivos."""

    def __init__(
        self,
        db_path: str | Path,
        config: ChattyConfig,
        store: ChattyStore | None = None,
        *,
        env: Mapping[str, str] | None = None,
        http: Any | None = None,
        clock: Callable[[], float] | None = None,
        default_client_id: str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.config = config
        self.store = store
        self._env = env
        self._http = http
        self._clock = clock if clock is not None else time.time
        self._default_client_id = (
            DEFAULT_TWITCH_CLIENT_ID if default_client_id is None else str(default_client_id)
        )
        self._lock = threading.RLock()
        self._flows: dict[str, dict[str, Any]] = {}
        # Un lock por cuenta: el refresco y el borrado de la misma fila no
        # pueden pisarse (el refresh token es de un solo uso).
        self._account_locks: dict[int, threading.RLock] = {}
        # Generación de credenciales: el hilo de IRC la compara con la que
        # registró su conexión para reconectar cuando cambie la **identidad**
        # con la que se conecta (alta o borrado de cuenta, otra cuenta, scopes
        # de chat nuevos), no en cada rotación rutinaria del access token.
        self._generation = 0
        # Par (access, refresh) rotado que no se pudo escribir todavía, por
        # cuenta. El refresh token de Twitch es de un solo uso: si SQLite falla
        # justo después de rotarlo, el nuevo vive aquí hasta que se pueda
        # persistir (nunca se vuelve a pedir con el viejo).
        self._pending_refresh: dict[int, dict[str, Any]] = {}
        self._box_error = ""
        self._box: SecretBox | None = None
        self._client: TwitchClient | None = None
        self._build()

    # -- configuración ---------------------------------------------------
    def _env_map(self) -> Mapping[str, str]:
        return self._env if self._env is not None else os.environ

    def _resolve_client_id(self, env: Mapping[str, str]) -> str:
        """Variable de `client_id_env` si tiene valor; si no, el defecto inyectable."""
        value = str(env.get(self.config.client_id_env, "") or "").strip()
        if value:
            return value
        return str(self._default_client_id or "").strip()

    def _build(self) -> None:
        env = self._env_map()
        client_id = self._resolve_client_id(env)
        self._client = None
        try:
            # La clave solo se genera si va a servir: Chatty activado y con Client ID.
            self._box = load_secret_box(
                self.config, env, self.db_path, generate=bool(self.config.enabled and client_id)
            )
            self._box_error = ""
        except SecretKeyError as exc:
            # Nunca el valor: solo que la variable o el fichero no sirven.
            self._box = None
            self._box_error = str(exc)
        if client_id and self._box is not None:
            self._client = TwitchClient(client_id, http=self._http)

    @property
    def enabled(self) -> bool:
        """Las cuentas solo funcionan con Client ID **y** clave Fernet válida."""
        return self._client is not None and self._box is not None

    @property
    def client(self) -> TwitchClient | None:
        """El cliente de Twitch (None si faltan variables)."""
        return self._client

    # -- serialización y generación --------------------------------------
    def _lock_for(self, account_id: int) -> threading.RLock:
        """Lock reentrante por `account_id` (serializa refresco y borrado)."""
        with self._lock:
            lock = self._account_locks.get(int(account_id))
            if lock is None:
                lock = threading.RLock()
                self._account_locks[int(account_id)] = lock
            return lock

    @property
    def generation(self) -> int:
        """Contador de cambios de **identidad** para IRC (alta, borrado, cuenta).

        El hilo de IRC compara este número con el que registró al conectar: si
        ha cambiado, la conexión usa credenciales de otra generación y hay que
        reconectar (para enviar `PASS` al autorizar o dejar de usarlas al
        borrar la cuenta). Un refresco rutinario del access token **no** sube
        este número: la sesión ya autenticada sigue viva y el token nuevo se
        usa en la próxima reconexión natural (REVIEW-R2, P1).
        """
        with self._lock:
            return self._generation

    def _irc_identity(self) -> tuple[int, str] | None:
        """Cuenta que elegiría `token_for_irc`, sin hablar con Twitch.

        La primera fila `ok` con `chat:read`, en el mismo orden que
        `token_for_irc`: si cambia, IRC tiene que volver a registrarse.
        """
        for row in self.account_rows():
            if str(row["status"]) != "ok":
                continue
            if "chat:read" not in str(row["scopes"] or "").split():
                continue
            return int(row["id"]), str(row["login"])
        return None

    def _bump(self) -> None:
        """Marca un cambio de identidad para que IRC reconecte."""
        with self._lock:
            self._generation += 1

    @property
    def box(self) -> SecretBox | None:
        return self._box

    def reconfigure(
        self, *, env: Mapping[str, str] | None = None, http: Any | None = None
    ) -> None:
        """Reconstruye el cliente con otras variables o transporte (tests).

        Nunca registra valores: solo se vuelve a leer si están las dos.
        """
        if env is not None:
            self._env = env
        if http is not None:
            self._http = http
        self._build()

    def missing_env(self) -> list[str]:
        """Qué variable falta (solo nombres; la UI lo explica, nunca el valor)."""
        env = self._env_map()
        missing: list[str] = []
        if not self._resolve_client_id(env):
            missing.append(self.config.client_id_env)
        if self._box is None:
            missing.append(self.config.key_env)
        return missing

    def capabilities(self) -> dict[str, bool]:
        """Booleanos para la UI: cuentas, IRC autenticado, Get Chatters y directo."""
        rows = self.account_rows() if self.enabled else []
        ok = [row for row in rows if str(row["status"]) == "ok"]
        scopes = {str(row["login"]): set(str(row["scopes"] or "").split()) for row in ok}
        return {
            "accounts": bool(self.enabled),
            "irc_auth": any("chat:read" in item for item in scopes.values()),
            "helix_chatters": any(
                {"moderator:read:chatters", "user:read:moderated_channels"} <= item
                for item in scopes.values()
            ),
            "live": bool(ok),
        }

    # -- filas -----------------------------------------------------------
    def account_rows(self) -> list[dict[str, Any]]:
        """Filas internas (con los blobs cifrados) en orden de alta."""
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM chatty_accounts ORDER BY added_at, id"
            ).fetchall()
        finally:
            conn.close()
        return [dict(row) for row in rows]

    def account_row(self, account_id: int) -> dict[str, Any] | None:
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM chatty_accounts WHERE id = ?", (int(account_id),)
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row is not None else None

    def _channel_ids(self, account_id: int) -> list[int]:
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT id FROM chatty_channels WHERE account_id = ? AND enabled = 1 "
                "ORDER BY id",
                (int(account_id),),
            ).fetchall()
        finally:
            conn.close()
        return [int(row["id"]) for row in rows]

    @staticmethod
    def _public(row: dict[str, Any]) -> dict[str, Any]:
        """Forma del contrato **sin** tokens ni blobs."""
        return {
            "id": int(row["id"]),
            "login": str(row["login"]),
            "display_name": str(row["display_name"] or ""),
            "scopes": [item for item in str(row["scopes"] or "").split() if item],
            "status": str(row["status"]),
            "error": str(row["error"] or ""),
            "expires_at": float(row["expires_at"] or 0.0),
            "validated_at": None if row["validated_at"] is None else float(row["validated_at"]),
            "channel_ids": [],
        }

    def accounts(self) -> list[dict[str, Any]]:
        """Cuentas para `GET /api/chatty/accounts` (nunca tokens)."""
        out = []
        for row in self.account_rows():
            item = self._public(row)
            item["channel_ids"] = self._channel_ids(int(row["id"]))
            out.append(item)
        return out

    # -- tokens ----------------------------------------------------------
    def _now(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    def _write_tokens(
        self,
        *,
        user_id: str,
        login: str,
        display_name: str,
        scopes: str,
        access: str,
        refresh: str,
        expires_at: float,
        validated_at: float | None,
        status: str = "ok",
        error: str = "",
        added_by: str = "",
        now: float,
    ) -> int:
        box = self._box
        if box is None:
            raise SecretKeyError("no hay clave para cifrar los tokens")
        access_enc = box.encrypt(access)
        refresh_enc = box.encrypt(refresh)
        conn = audit.connect(self.db_path)
        try:
            conn.execute(
                "INSERT INTO chatty_accounts "
                "(user_id, login, display_name, scopes, access_enc, refresh_enc, expires_at, "
                " validated_at, status, error, added_by, added_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET login = excluded.login, "
                "display_name = excluded.display_name, scopes = excluded.scopes, "
                "access_enc = excluded.access_enc, refresh_enc = excluded.refresh_enc, "
                "expires_at = excluded.expires_at, validated_at = excluded.validated_at, "
                "status = excluded.status, error = excluded.error",
                (
                    str(user_id),
                    str(login),
                    str(display_name or ""),
                    str(scopes or ""),
                    access_enc,
                    refresh_enc,
                    float(expires_at),
                    None if validated_at is None else float(validated_at),
                    str(status),
                    str(error or ""),
                    str(added_by or ""),
                    float(now),
                ),
            )
            row = conn.execute(
                "SELECT id FROM chatty_accounts WHERE user_id = ?", (str(user_id),)
            ).fetchone()
            conn.commit()
        finally:
            conn.close()
        # Alta o cambio de tokens: la cuenta que usa IRC puede ser otra.
        self._bump()
        return int(row["id"]) if row is not None else 0

    def _refresh_row(self, row: dict[str, Any], now: float) -> dict[str, Any] | None:
        """Refresca el token de una cuenta y persiste el **nuevo** refresh token.

        Todo el ciclo va bajo el lock de la cuenta y la escritura es
        condicional (`WHERE id = ? AND refresh_enc = ?`, la credencial con la
        que empezó el refresco):

        - si la cuenta se borró mientras se esperaba a Twitch, no se recrea;
        - un 400/401 tardío no invalida una fila que otro refresco ya renovó;
        - si otro refresco ya dejó un token vigente, se usa ese y no se pide otro;
        - si SQLite falla justo después de rotar, se reintenta la escritura y, si
          sigue fallando, el par nuevo se conserva en memoria y se guarda en el
          siguiente intento: el de un solo uso nunca se pierde ni se marca la
          cuenta `invalid` por un fallo local (REVIEW-R2, P1).
        """
        box = self._box
        client = self._client
        if box is None or client is None:
            return None
        account_id = int(row.get("id") or 0)
        if not account_id:
            return None
        with self._lock_for(account_id):
            current = self.account_row(account_id)
            if current is None:
                # La cuenta se borró mientras se esperaba: no se resucita.
                self._pending_refresh.pop(account_id, None)
                return None
            pending = self._pending_refresh.get(account_id)
            if pending is not None:
                if bytes(pending["refresh_enc"] or b"") != bytes(current["refresh_enc"] or b""):
                    # La fila cambió desde la rotación: el par en memoria ya no
                    # es el vigente y no puede pisar la escritura de otro.
                    self._pending_refresh.pop(account_id, None)
                else:
                    written = self._persist_refresh(pending["kwargs"])
                    if written is None:
                        # SQLite sigue caído: se usa el par nuevo en memoria y
                        # no se vuelve a pedir un token con el viejo.
                        return dict(pending["row"])
                    self._pending_refresh.pop(account_id, None)
                    return self.account_row(account_id) if written else None
            started = current["refresh_enc"]
            if (
                bytes(started or b"") != bytes(row.get("refresh_enc") or b"")
                and str(current["status"]) == "ok"
                and float(current["expires_at"] or 0.0) - REFRESH_MARGIN_SECONDS > now
            ):
                # Otro refresco ya renovó esta cuenta: su token vale.
                return current
            try:
                refresh_token = box.decrypt(started)
            except SecretKeyError as exc:
                self._mark_invalid(account_id, str(exc), refresh_enc=started)
                return None
            if not refresh_token:
                self._mark_invalid(
                    account_id, "la cuenta no tiene refresh token", refresh_enc=started
                )
                return None
            try:
                doc = client.refresh(refresh_token)
            except TwitchError as exc:
                if exc.status in (400, 401):
                    self._mark_invalid(
                        account_id, "el refresh token ya no vale", refresh_enc=started
                    )
                return None
            access = str(doc.get("access_token") or "")
            new_refresh = str(doc.get("refresh_token") or "") or refresh_token
            if not access:
                self._mark_invalid(
                    account_id,
                    "Twitch no devolvió token de acceso",
                    refresh_enc=started,
                )
                return None
            expires_in = doc.get("expires_in")
            seconds = float(expires_in) if isinstance(expires_in, (int, float)) else 0.0
            # Twitch puede devolver `scope` como array: se guarda en el mismo
            # formato separado por espacios que la validación del token.
            scopes = normalize_scopes(doc.get("scope")) or " ".join(CHATTY_SCOPES)
            kwargs: dict[str, Any] = {
                "account_id": account_id,
                "refresh_enc": started,
                "login": str(current["login"]),
                "display_name": str(current["display_name"] or ""),
                "scopes": scopes,
                "access": access,
                "refresh": new_refresh,
                "expires_at": now + max(0.0, seconds),
                "validated_at": now,
            }
            written = self._persist_refresh(kwargs)
            if written is None:
                # SQLite no deja escribir el par rotado: se queda en memoria
                # (con la fila tal como quedaría) y se guarda en el siguiente
                # intento. Nunca se marca `invalid` por un fallo local.
                memo = dict(current)
                memo.update(
                    {
                        "login": kwargs["login"],
                        "display_name": kwargs["display_name"],
                        "scopes": scopes,
                        "access_enc": box.encrypt(access),
                        "refresh_enc": box.encrypt(new_refresh),
                        "expires_at": kwargs["expires_at"],
                        "validated_at": now,
                        "status": "ok",
                        "error": "",
                    }
                )
                self._pending_refresh[account_id] = {
                    "refresh_enc": started,
                    "kwargs": kwargs,
                    "row": memo,
                }
                return memo
            self._pending_refresh.pop(account_id, None)
            if not written:
                return None
            return self.account_row(account_id)

    def _persist_refresh(self, kwargs: dict[str, Any]) -> bool | None:
        """Escribe el token rotado reintentando ante un SQLite ocupado.

        `None` si todos los intentos fallaron por un error de SQLite (el par
        rotado sigue en memoria); `True`/`False` es lo que diga la escritura
        condicional de `_store_refresh` (fila escrita o fila que cambió).
        """
        for attempt in range(STORE_REFRESH_ATTEMPTS):
            try:
                return bool(self._store_refresh(**kwargs))
            except sqlite3.Error as exc:
                logger.warning(
                    "Chatty: no se pudo guardar el token rotado (%s) en el intento %d/%d",
                    type(exc).__name__,
                    attempt + 1,
                    STORE_REFRESH_ATTEMPTS,
                )
                if attempt + 1 < STORE_REFRESH_ATTEMPTS:
                    time.sleep(STORE_REFRESH_BACKOFF_SECONDS * float(attempt + 1))
        return None

    def _store_refresh(
        self,
        *,
        account_id: int,
        refresh_enc: Any,
        login: str,
        display_name: str,
        scopes: str,
        access: str,
        refresh: str,
        expires_at: float,
        validated_at: float | None,
    ) -> bool:
        """Persiste el token rotado **solo** si la fila sigue siendo la misma.

        `False` si la fila cambió (otro refresco) o se borró: en ese caso no se
        escribe nada y, en particular, no se vuelve a insertar la cuenta.

        No sube la generación de IRC: rotar el access token no cambia con qué
        identidad está registrada la sesión viva (REVIEW-R2, P1).
        """
        box = self._box
        if box is None:
            return False
        conn = audit.connect(self.db_path)
        try:
            cursor = conn.execute(
                "UPDATE chatty_accounts SET login = ?, display_name = ?, scopes = ?, "
                "access_enc = ?, refresh_enc = ?, expires_at = ?, validated_at = ?, "
                "status = 'ok', error = '' "
                "WHERE id = ? AND refresh_enc = ?",
                (
                    str(login),
                    str(display_name or ""),
                    str(scopes or ""),
                    box.encrypt(access),
                    box.encrypt(refresh),
                    float(expires_at),
                    None if validated_at is None else float(validated_at),
                    int(account_id),
                    bytes(refresh_enc or b""),
                ),
            )
            changed = int(cursor.rowcount or 0)
            conn.commit()
        finally:
            conn.close()
        return bool(changed)

    def refresh_account(
        self, account_id: int, now: float | None = None
    ) -> dict[str, Any] | None:
        """Refresca la cuenta y devuelve su fila nueva (None si no se pudo).

        Es la pieza que usa el sondeo ante un 401 de Helix y el refresco
        programado: el refresh token rotado se guarda en la misma transacción.
        """
        row = self.account_row(account_id)
        if row is None:
            return None
        return self._refresh_row(row, self._now(now))

    def _mark_invalid(
        self, account_id: int, error: str, *, refresh_enc: Any = None
    ) -> None:
        """Marca la cuenta como inválida, **solo** si sigue siendo esa fila.

        Con `refresh_enc` la escritura es condicional: un 400 tardío de un
        refresco no invalida una cuenta que otro refresco ya renovó. La
        generación de IRC solo sube si la cuenta que usaría IRC ya es otra
        (una cuenta que solo sirve para Helix no corta el chat al invalidarse).
        """
        try:
            before = self._irc_identity()
        except sqlite3.Error:
            before = None
        conn = audit.connect(self.db_path)
        try:
            if refresh_enc is None:
                cursor = conn.execute(
                    "UPDATE chatty_accounts SET status = 'invalid', error = ? WHERE id = ?",
                    (str(error or "token no válido"), int(account_id)),
                )
            else:
                cursor = conn.execute(
                    "UPDATE chatty_accounts SET status = 'invalid', error = ? "
                    "WHERE id = ? AND refresh_enc = ?",
                    (
                        str(error or "token no válido"),
                        int(account_id),
                        bytes(refresh_enc or b""),
                    ),
                )
            changed = int(cursor.rowcount or 0)
            conn.commit()
        finally:
            conn.close()
        if not changed:
            return
        try:
            after = self._irc_identity()
        except sqlite3.Error:
            after = None
        if before is None or after != before:
            # La cuenta que elige IRC puede haber cambiado.
            self._bump()

    def access_token(
        self, row: dict[str, Any] | None, now: float | None = None
    ) -> str | None:
        """Token de acceso utilizable, refrescando si toca. None si no se puede."""
        if row is None or self._box is None or self._client is None:
            return None
        moment = self._now(now)
        if str(row["status"]) != "ok":
            return None
        expires = float(row["expires_at"] or 0.0)
        if expires - REFRESH_MARGIN_SECONDS <= moment:
            fresh = self._refresh_row(row, moment)
            if fresh is None:
                return None
            row.update(fresh)
        try:
            return self._box.decrypt(row["access_enc"])
        except SecretKeyError as exc:
            self._mark_invalid(
                int(row["id"]), str(exc), refresh_enc=row.get("refresh_enc")
            )
            return None

    def token_for_helix(self, now: float | None = None) -> tuple[dict[str, Any], str] | None:
        """La cuenta `ok` más antigua y su token (para Get Streams y Get Users)."""
        for row in self.account_rows():
            token = self.access_token(row, now)
            if token:
                return row, token
        return None

    def token_for_irc(self) -> tuple[str, str] | None:
        """`(login, token)` de la cuenta `ok` más antigua con `chat:read`."""
        for row in self.account_rows():
            if str(row["status"]) != "ok":
                continue
            if "chat:read" not in str(row["scopes"] or "").split():
                continue
            token = self.access_token(row)
            if token:
                return str(row["login"]), token
        return None

    # -- validación ------------------------------------------------------
    def validate_all(self, now: float | None = None) -> int:
        """Valida cada cuenta (obligatorio al arrancar y cada hora en Twitch).

        Renueva `validated_at` y `expires_at`, refresca si el token de acceso
        caducó y marca `invalid` lo que Twitch ya no acepta.
        """
        moment = self._now(now)
        client = self._client
        box = self._box
        if client is None or box is None:
            return 0
        checked = 0
        for row in self.account_rows():
            account_id = int(row["id"])
            token = self.access_token(row, moment)
            if not token:
                continue
            try:
                doc = client.validate(token)
            except TwitchError as exc:
                if exc.status in (400, 401):
                    self._mark_invalid(
                        account_id, "Twitch ya no acepta el token", refresh_enc=row["refresh_enc"]
                    )
                continue
            expires_in = doc.get("expires_in")
            seconds = float(expires_in) if isinstance(expires_in, (int, float)) else 0.0
            scopes = doc.get("scopes")
            scope_text = (
                normalize_scopes(scopes) if scopes is not None else str(row["scopes"] or "")
            )
            conn = audit.connect(self.db_path)
            try:
                # Condicional a la fila que se validó: no pisa un refresco
                # concurrente (que ya guardó tokens y scopes nuevos).
                cursor = conn.execute(
                    "UPDATE chatty_accounts SET validated_at = ?, expires_at = ?, "
                    "scopes = ?, status = 'ok', error = '' "
                    "WHERE id = ? AND refresh_enc = ?",
                    (
                        moment,
                        moment + max(0.0, seconds),
                        scope_text,
                        account_id,
                        row["refresh_enc"],
                    ),
                )
                changed = int(cursor.rowcount or 0)
                conn.commit()
            finally:
                conn.close()
            if changed and scope_text != str(row["scopes"] or ""):
                # Scopes distintos cambian qué cuenta usa IRC o Get Chatters.
                self._bump()
            checked += 1
        return checked

    # -- device flow -----------------------------------------------------
    def start_flow(self, *, author: str, now: float | None = None) -> dict[str, Any]:
        """Arranca un device flow. El `device_code` se queda en memoria."""
        client = self._client
        if client is None:
            raise TwitchError(503, "accounts_disabled", "las cuentas de Twitch están desactivadas")
        moment = self._now(now)
        with self._lock:
            alive = {
                key: value
                for key, value in self._flows.items()
                if float(value["expires_at"]) > moment
            }
            if len(alive) >= MAX_LIVE_FLOWS:
                raise TwitchError(
                    429, "too_many_flows", f"ya hay {MAX_LIVE_FLOWS} flujos de cuenta vivos"
                )
            self._flows = alive
        doc = client.device_start()
        expires_in = doc.get("expires_in")
        seconds = float(expires_in) if isinstance(expires_in, (int, float)) else 1800.0
        interval = doc.get("interval")
        interval_s = float(interval) if isinstance(interval, (int, float)) and interval > 0 else 5.0
        flow_id = uuid.uuid4().hex
        with self._lock:
            self._flows[flow_id] = {
                "device_code": str(doc["device_code"]),
                "author": str(author or ""),
                "interval": interval_s,
                "next_poll": moment,
                "expires_at": moment + seconds,
            }
        return {
            "flow_id": flow_id,
            "user_code": str(doc["user_code"]),
            # Twitch devuelve `verification_uri`; se acepta también la variante
            # `verification_url` de algunos ejemplos antiguos.
            "verification_uri": str(
                doc.get("verification_uri") or doc.get("verification_url") or ""
            ),
            "expires_in": int(seconds),
            "interval": int(max(1, round(interval_s))),
        }

    def poll_flow(
        self, flow_id: str, *, author: str, now: float | None = None
    ) -> dict[str, Any] | None:
        """Estado del flujo; sondea Twitch como mucho una vez por `interval`.

        `None` = flujo desconocido o de otro autor (la ruta devuelve 404).
        """
        client = self._client
        box = self._box
        if client is None or box is None:
            raise TwitchError(503, "accounts_disabled", "las cuentas de Twitch están desactivadas")
        moment = self._now(now)
        with self._lock:
            flow = self._flows.get(str(flow_id))
            if flow is None or str(flow.get("author") or "") != str(author or ""):
                return None
            if moment >= float(flow["expires_at"]):
                self._flows.pop(str(flow_id), None)
                return {"status": "expired"}
            if moment < float(flow["next_poll"]):
                return {"status": "pending"}
            flow["next_poll"] = moment + float(flow["interval"])
        try:
            tokens = client.device_poll(str(flow["device_code"]))
        except TwitchError as exc:
            code = exc.code.lower()
            if code in ("authorization_pending", ""):
                if code == "" and exc.status not in (400, 428):
                    return {"status": "error", "error": "Twitch no respondió al sondeo"}
                return {"status": "pending"}
            if code == "slow_down":
                with self._lock:
                    live = self._flows.get(str(flow_id))
                    if live is not None:
                        live["interval"] = float(live["interval"]) + 5.0
                        live["next_poll"] = moment + float(live["interval"])
                return {"status": "pending"}
            if code in ("expired_token", "expired"):
                with self._lock:
                    self._flows.pop(str(flow_id), None)
                return {"status": "expired"}
            if code in ("access_denied", "denied"):
                with self._lock:
                    self._flows.pop(str(flow_id), None)
                return {"status": "denied"}
            return {"status": "error", "error": "Twitch rechazó el flujo del dispositivo"}
        access = str(tokens.get("access_token") or "")
        refresh = str(tokens.get("refresh_token") or "")
        if not access or not refresh:
            return {"status": "error", "error": "Twitch no devolvió los tokens"}
        expires_in = tokens.get("expires_in")
        seconds = float(expires_in) if isinstance(expires_in, (int, float)) else 0.0
        try:
            info = client.validate(access)
        except TwitchError:
            return {"status": "error", "error": "Twitch no validó el token de la cuenta"}
        user_id = str(info.get("user_id") or "")
        login = str(info.get("login") or "")
        if not user_id or not login:
            return {"status": "error", "error": "Twitch no devolvió la cuenta"}
        scopes_raw = info.get("scopes")
        scopes = (
            " ".join(str(item) for item in scopes_raw)
            if isinstance(scopes_raw, list)
            else str(tokens.get("scope") or " ".join(CHATTY_SCOPES))
        )
        account_id = self._write_tokens(
            user_id=user_id,
            login=login,
            display_name=str(info.get("login") or login),
            scopes=scopes,
            access=access,
            refresh=refresh,
            expires_at=moment + max(0.0, seconds),
            validated_at=moment,
            status="ok",
            error="",
            added_by=str(author or ""),
            now=moment,
        )
        with self._lock:
            self._flows.pop(str(flow_id), None)
        row = self.account_row(account_id)
        account = self._public(row) if row is not None else None
        if account is not None:
            account["channel_ids"] = self._channel_ids(account_id)
        return {"status": "ok", "account": account}

    def live_flows(self) -> int:
        with self._lock:
            return len(self._flows)

    # -- borrado ---------------------------------------------------------
    def delete_account(self, account_id: int, *, now: float | None = None) -> list[int]:
        """Desasocia sus canales, revoca el token (mejor esfuerzo) y borra.

        Devuelve los ids de los canales que se quedaron sin cuenta: la ruta los
        pasa a IRC y les deja el evento `capture_degraded reason=account_removed`.
        """
        moment = self._now(now)
        with self._lock_for(int(account_id)):
            row = self.account_row(account_id)
            if row is None:
                return []
            channels = self._channel_ids(account_id)
            conn = audit.connect(self.db_path)
            try:
                conn.execute(
                    "UPDATE chatty_channels SET account_id = NULL, account_role = '', "
                    "account_checked_at = ? WHERE account_id = ?",
                    (moment, int(account_id)),
                )
                conn.execute("DELETE FROM chatty_accounts WHERE id = ?", (int(account_id),))
                conn.commit()
            finally:
                conn.close()
            # Un refresco en curso ya no puede escribir esta fila (mismo lock y
            # `WHERE id`): la cuenta no reaparece.
            self._bump()
        # La revocación es red: se hace fuera del lock de la cuenta.
        client = self._client
        box = self._box
        if client is not None and box is not None:
            for column in ("access_enc", "refresh_enc"):
                try:
                    token = box.decrypt(row[column])
                except SecretKeyError:
                    continue
                if not token:
                    continue
                try:
                    client.revoke(token)
                except TwitchError:
                    # Mejor esfuerzo: el borrado local ya está hecho.
                    pass
                break
        return channels

    # -- moderador -------------------------------------------------------
    def channel_role(
        self, channel: dict[str, Any], *, now: float | None = None, strict: bool = False
    ) -> tuple[str, str]:
        """`('broadcaster'|'moderator'|'', broadcaster_id)` de la cuenta del canal.

        Es la comprobación de PLAN-FINAL §4.A: Get Users para el `broadcaster_id`
        y, si la cuenta no es el streamer, Get Moderated Channels paginado.

        Sin `strict` un fallo de Twitch devuelve `('', id)` (nunca se inventa un
        rol). Con `strict` el `TwitchError` se propaga: la comprobación periódica
        distingue así «ya no es moderadora» (rol vacío de verdad) de un fallo
        transitorio (red, 5xx), que no puede bajar el canal a IRC.
        """
        account = channel.get("account")
        if not isinstance(account, dict):
            return "", ""
        row = self.account_row(int(account.get("id") or 0))
        if row is None:
            return "", ""
        token = self.access_token(row, now)
        client = self._client
        if not token or client is None:
            return "", ""
        broadcaster_id = str(channel.get("broadcaster_id") or "")
        if not broadcaster_id and self.store is not None:
            raw = self.store.channel_row(int(channel.get("id") or 0))
            broadcaster_id = str((raw or {}).get("broadcaster_id") or "")
        try:
            if not broadcaster_id:
                users = client.get_users(token, login=str(channel.get("login") or ""))
                broadcaster_id = str(users[0].get("id") or "") if users else ""
            if not broadcaster_id:
                return "", ""
            if self.store is not None:
                self.store.update_channel(
                    int(channel.get("id") or 0), broadcaster_id=broadcaster_id
                )
            if str(row["user_id"]) == broadcaster_id:
                return "broadcaster", broadcaster_id
            moderated = client.get_moderated_channels(token, str(row["user_id"]))
        except TwitchError:
            if strict:
                raise
            return "", broadcaster_id
        return ("moderator" if broadcaster_id in moderated else ""), broadcaster_id


def env_capabilities(accounts: ChattyAccounts | None) -> dict[str, bool]:
    """`capabilities` con la forma del contrato aunque no haya cuentas."""
    if accounts is None:
        return {
            "accounts": False,
            "irc_auth": False,
            "helix_chatters": False,
            "live": False,
        }
    return accounts.capabilities()
