"""Red social «Nexo» (fases 1 y 2) del modo central (Panel 2.0).

Persistido en la base del central (`cfg.db_path`), con una tabla por concepto:

- `social_profiles`: perfil social de cada cuenta (handle único, nombre visible,
  foto propia, bio, silencio temporal);
- `social_posts`: posts de texto con contadores precalculados, borrado lógico
  (`deleted_at`) y ocultación por moderación (`hidden_at` / `hidden_by`),
  menciones guardadas y cita opcional (`quote_of`);
- `social_comments`: comentarios planos de los posts, con borrado lógico y
  ocultación;
- `social_media`: fotos como BLOB (PNG, JPEG o WebP; el tipo se detecta por los
  bytes mágicos, como `tasks.sniff_image`);
- `social_post_media`: qué fotos van en cada post y en qué orden;
- `social_likes`, `social_follows`, `social_reposts`: likes, seguimientos y
  reposts sin cita idempotentes;
- `social_hashtags`: etiquetas normalizadas de cada post;
- `social_alerts`: avisos de menciones, comentarios, citas, reposts y
  seguidores, sin duplicados por sucesos;
- `social_reports`: denuncias de posts y comentarios, con una sola denuncia
  abierta por persona y objetivo (índice único parcial).

Este módulo no sabe de HTTP: la autorización, el CSRF, el límite de ritmo
HTTP y la auditoría viven en `sgpanel/central/social_routes.py`.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .. import audit
from .store import decode_before, encode_before
from .tasks import sniff_image

# -- límites del contrato -----------------------------------------------------

MAX_BODY_CHARS = 2000
MAX_MEDIA = 6
MAX_MEDIA_BYTES = 4 * 1024 * 1024
#: Longitud máxima en base64 de una foto de 4 MiB (`ceil(n / 3) * 4`).
MAX_MEDIA_B64_CHARS = 4 * ((MAX_MEDIA_BYTES + 2) // 3)
MAX_ALT_CHARS = 300
MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_AVATAR_B64_CHARS = 4 * ((MAX_AVATAR_BYTES + 2) // 3)
MAX_BIO_CHARS = 300
MAX_DISPLAY_NAME_CHARS = 40
MIN_HANDLE_CHARS = 3
MAX_HANDLE_CHARS = 20
HANDLE_RE = re.compile(r"[a-z0-9_]{3,20}")
HANDLE_CHANGE_SECONDS = 30 * 86400.0

#: Cuerpo máximo de `POST /api/social/posts`: 6 fotos de 4 MiB en base64 más
#: el texto y el JSON. Lo aplica `NetGate` solo en esa ruta (ver `app.py`).
MAX_POST_BODY_BYTES = 36 * 1024 * 1024

#: Paginación de los feeds.
FEED_PAGE_SIZE = 20

#: Fase 2: comentarios, menciones, hashtags, reposts y avisos.
MAX_COMMENT_BODY_CHARS = 1000
COMMENT_PAGE_SIZE = 50
TAG_PAGE_SIZE = 20
MAX_MENTIONS = 10
MAX_HASHTAGS = 10
MAX_TAG_CHARS = 50
MAX_EXCERPT_CHARS = 140
MAX_HANDLE_QUERY_CHARS = 20
HANDLES_AUTOCOMPLETE_LIMIT = 8
ALERTS_PAGE_SIZE = 30
MAX_ALERTS_READ_IDS = 1000
ALERT_RETENTION_SECONDS = 90 * 86400
ALERT_CLEANUP_INTERVAL_SECONDS = 3600.0

#: Menciones `@handle` y hashtags `#etiqueta` en el texto (Unicode).
MENTION_RE = re.compile(r"(?<![\w])@([A-Za-z0-9_]{3,20})(?![\w])")
HASHTAG_RE = re.compile(r"(?<![\w#])#(\w{1,50})(?!\w)")
TAG_RE = re.compile(r"\w{1,50}")

#: Límite de ritmo por cuenta (en memoria, como `TaskStore.allow_write`).
POSTS_PER_HOUR = 10
LIKES_PER_HOUR = 60
COMMENTS_PER_HOUR = 60
RATE_WINDOW_SECONDS = 3600.0

#: Denuncias, silencios y moderación.
MAX_REPORT_REASON_CHARS = 500
MAX_RESOLUTION_CHARS = 300
MAX_MUTE_HOURS = 24 * 365
MAX_MUTE_REASON_CHARS = 300

#: Caché de «ha jugado» (segundos).
PARTICIPATION_TTL_SECONDS = 300.0

DEFAULT_DISPLAY_NAME = "Jugador"

#: Fase 3: cuenta oficial «Nexo» (fila reservada de `social_profiles`).
OFFICIAL_ACCOUNT = "nexo"
OFFICIAL_HANDLE = "nexo"
OFFICIAL_DISPLAY_NAME = "Nexo"

#: Fase 3: feed «Para ti».
FORYOU_PINNED_WINDOW_SECONDS = 3 * 86400
FORYOU_RECOMMENDED_WINDOW_SECONDS = 7 * 86400
FORYOU_AFFINITY_WINDOW_SECONDS = 30 * 86400
FORYOU_CANDIDATE_LIMIT = 1000
FORYOU_MAX_PER_AUTHOR = 2
#: Desvío máximo de reloj admitido en el `t0` de un cursor de «Para ti».
FORYOU_CLOCK_SKEW_SECONDS = 300
#: Versión del cursor propio de «Para ti» (`fy1:p:<t0>:<página>` mientras
#: duran fijados y recomendados, `fy1:a:<t0>:<created_at>:<id>` en los
#: anteriores), en base64url sin relleno.
FORYOU_CURSOR_VERSION = "fy1"
SEEN_RETENTION_SECONDS = 30 * 86400
SEEN_CLEANUP_INTERVAL_SECONDS = 3600.0

#: Mayor entero que SQLite guarda en una columna INTEGER (64 bits con signo).
MAX_RECORD_ID = 2**63 - 1

#: Marcador de «no tocar» en `update_profile`.
_UNSET: Any = object()

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_profiles (
    steam64           TEXT PRIMARY KEY,
    handle            TEXT NOT NULL COLLATE NOCASE UNIQUE,
    display_name      TEXT NOT NULL DEFAULT '',
    avatar_media_id   INTEGER,
    bio               TEXT NOT NULL DEFAULT '',
    handle_changed_at INTEGER,
    muted_until       INTEGER,
    created_at        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS social_posts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    author        TEXT NOT NULL,
    body          TEXT NOT NULL DEFAULT '',
    quote_of      INTEGER DEFAULT NULL,
    created_at    INTEGER NOT NULL,
    edited_at     INTEGER,
    hidden_at     INTEGER,
    hidden_by     TEXT,
    deleted_at    INTEGER,
    like_count    INTEGER NOT NULL DEFAULT 0,
    repost_count  INTEGER NOT NULL DEFAULT 0,
    comment_count INTEGER NOT NULL DEFAULT 0,
    quote_count   INTEGER NOT NULL DEFAULT 0,
    mentions      TEXT DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_posts_author
    ON social_posts(author, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_social_posts_created
    ON social_posts(created_at DESC);

CREATE TABLE IF NOT EXISTS social_media (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    owner      TEXT NOT NULL,
    mime       TEXT NOT NULL,
    bytes      BLOB NOT NULL,
    width      INTEGER,
    height     INTEGER,
    alt        TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_media_owner ON social_media(owner);

CREATE TABLE IF NOT EXISTS social_post_media (
    post_id  INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (post_id, media_id)
);
CREATE INDEX IF NOT EXISTS idx_social_post_media_post
    ON social_post_media(post_id, position);
CREATE INDEX IF NOT EXISTS idx_social_post_media_media
    ON social_post_media(media_id);

CREATE TABLE IF NOT EXISTS social_likes (
    post_id    INTEGER NOT NULL,
    steam64    TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (post_id, steam64)
);
CREATE INDEX IF NOT EXISTS idx_social_likes_steam ON social_likes(steam64);

CREATE TABLE IF NOT EXISTS social_follows (
    follower   TEXT NOT NULL,
    followee   TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (follower, followee)
);
CREATE INDEX IF NOT EXISTS idx_social_follows_followee
    ON social_follows(followee);

CREATE TABLE IF NOT EXISTS social_comments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL,
    author     TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    mentions   TEXT DEFAULT NULL,
    created_at INTEGER NOT NULL,
    hidden_at  INTEGER,
    hidden_by  TEXT,
    deleted_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_social_comments_post
    ON social_comments(post_id, created_at, id);

CREATE TABLE IF NOT EXISTS social_reposts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL,
    steam64    TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (post_id, steam64)
);
CREATE INDEX IF NOT EXISTS idx_social_reposts_steam
    ON social_reposts(steam64, created_at);

CREATE TABLE IF NOT EXISTS social_hashtags (
    post_id    INTEGER NOT NULL,
    tag        TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (post_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_social_hashtags_tag
    ON social_hashtags(tag, created_at DESC, post_id DESC);

CREATE TABLE IF NOT EXISTS social_alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    steam64    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    actor      TEXT NOT NULL,
    post_id    INTEGER,
    comment_id INTEGER,
    created_at INTEGER NOT NULL,
    read_at    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_social_alerts_recipient
    ON social_alerts(steam64, read_at, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_alerts_unique
    ON social_alerts(
        steam64, kind, actor, COALESCE(post_id, 0), COALESCE(comment_id, 0)
    );

CREATE TABLE IF NOT EXISTS social_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id     INTEGER NOT NULL,
    comment_id  INTEGER,
    reporter    TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    resolved_by TEXT,
    resolved_at INTEGER,
    resolution  TEXT
);
CREATE INDEX IF NOT EXISTS idx_social_reports_state
    ON social_reports(resolved_at, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_social_reports_open
    ON social_reports(post_id, COALESCE(comment_id, 0), reporter)
    WHERE resolved_at IS NULL;

-- Fase 3: posts de la cuenta oficial ya servidos como fijados en «Para ti».
CREATE TABLE IF NOT EXISTS social_seen (
    steam64  TEXT NOT NULL,
    post_id  INTEGER NOT NULL,
    seen_at  INTEGER NOT NULL,
    PRIMARY KEY (steam64, post_id)
);
CREATE INDEX IF NOT EXISTS idx_social_seen_at ON social_seen(seen_at);
"""


# -- errores ------------------------------------------------------------------


class SocialError(ValueError):
    """Error controlado de la red social; las rutas usan `status_code`."""

    status_code = 422


class SocialValidationError(SocialError):
    """Validación del contrato (422)."""

    status_code = 422


class HandleTaken(SocialError):
    """El handle ya lo usa otra cuenta (409)."""

    status_code = 409


class HandleChangeTooSoon(SocialError):
    """El handle solo se cambia una vez cada 30 días (429)."""

    status_code = 429


class HandleReserved(SocialError):
    """El handle está reservado para la cuenta oficial (409)."""

    status_code = 409


class RateLimited(SocialError):
    """Límite de ritmo por cuenta superado (429)."""

    status_code = 429


class ReportExists(SocialError):
    """Ya hay una denuncia abierta de esa persona para ese post (409)."""

    status_code = 409


class ReportAlreadyResolved(SocialError):
    """La denuncia ya estaba resuelta (409)."""

    status_code = 409


def init_db(db_path: str | Path) -> None:
    """Crea las tablas de la red social. Idempotente.

    En una base de la fase 1 añade (antes de ejecutar `SCHEMA`, para que los
    índices nuevos puedan crearse) `social_posts.mentions`,
    `social_posts.quote_count` y `social_reports.comment_id`, y sustituye el
    índice abierto de denuncias por el que incluye el comentario. Las tablas
    nuevas las crea `SCHEMA` con `IF NOT EXISTS`. En la fase 3 reserva el
    handle `nexo` (renombrando a un jugador que lo tuviera) y crea la fila de
    la cuenta oficial. Abrir dos veces no falla.
    """
    audit.init_db(db_path)
    conn = audit.connect(db_path)
    try:
        post_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(social_posts)")
        }
        if post_columns:
            if "mentions" not in post_columns:
                conn.execute(
                    "ALTER TABLE social_posts ADD COLUMN mentions TEXT DEFAULT NULL"
                )
            if "quote_count" not in post_columns:
                conn.execute(
                    "ALTER TABLE social_posts ADD COLUMN "
                    "quote_count INTEGER NOT NULL DEFAULT 0"
                )
        report_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(social_reports)")
        }
        if report_columns and "comment_id" not in report_columns:
            conn.execute("ALTER TABLE social_reports ADD COLUMN comment_id INTEGER")
        old_index = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' "
            "AND name = 'idx_social_reports_open'"
        ).fetchone()
        if old_index is not None and "comment_id" not in str(old_index["sql"] or ""):
            conn.execute("DROP INDEX idx_social_reports_open")
        conn.executescript(SCHEMA)
        conflicts = conn.execute(
            "SELECT steam64, display_name FROM social_profiles "
            "WHERE handle = ? COLLATE NOCASE AND steam64 <> ?",
            (OFFICIAL_HANDLE, OFFICIAL_ACCOUNT),
        ).fetchall()
        for row in conflicts:
            new_handle = _free_handle_in(conn, str(row["display_name"] or ""))
            conn.execute(
                "UPDATE social_profiles SET handle = ?, handle_changed_at = NULL "
                "WHERE steam64 = ?",
                (new_handle, str(row["steam64"])),
            )
        conn.execute(
            "INSERT OR IGNORE INTO social_profiles "
            "(steam64, handle, display_name, bio, created_at) "
            "VALUES (?, ?, ?, '', ?)",
            (
                OFFICIAL_ACCOUNT,
                OFFICIAL_HANDLE,
                OFFICIAL_DISPLAY_NAME,
                int(time.time()),
            ),
        )
        conn.commit()
    finally:
        conn.close()


# -- cursor de «Para ti» --------------------------------------------------------

#: Solo el alfabeto de base64url sin relleno.
_FORYOU_CURSOR_TEXT_RE = re.compile(r"[A-Za-z0-9_-]+")
#: Campos numéricos sin signo, sin espacios y sin signos de más.
_FORYOU_CURSOR_NUMBER_RE = re.compile(r"[0-9]+")


def _encode_foryou_cursor(raw: str) -> str:
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def encode_foryou_page_cursor(t0: int, page: int) -> str:
    """Cursor opaco de «Para ti» con `t0` y número de página (fijados y recomendados)."""
    return _encode_foryou_cursor(
        f"{FORYOU_CURSOR_VERSION}:p:{int(t0)}:{int(page)}"
    )


def encode_foryou_after_cursor(t0: int, created_at: int, post_id: int) -> str:
    """Cursor opaco de «Para ti» con `t0` y posición `(created_at, id)` de los anteriores."""
    return _encode_foryou_cursor(
        f"{FORYOU_CURSOR_VERSION}:a:{int(t0)}:{int(created_at)}:{int(post_id)}"
    )


def decode_foryou_cursor(cursor: str) -> tuple[str, int, int, int]:
    """`encode_foryou_*` al revés; `ValueError` ante cualquier cursor raro.

    Devuelve `("page", t0, página, 0)` o `("after", t0, created_at, id)`.
    """
    text = str(cursor or "").strip()
    if not text or _FORYOU_CURSOR_TEXT_RE.fullmatch(text) is None:
        raise ValueError("cursor que no es base64url")
    try:
        raw = base64.b64decode(
            text + "=" * (-len(text) % 4), altchars=b"-_", validate=True
        ).decode("utf-8")
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error) as exc:
        raise ValueError("cursor que no es base64url") from exc
    fields = raw.split(":")
    if not fields or fields[0] != FORYOU_CURSOR_VERSION:
        raise ValueError("cursor de otra versión")
    if len(fields) == 4 and fields[1] == "p":
        kind = "page"
    elif len(fields) == 5 and fields[1] == "a":
        kind = "after"
    else:
        raise ValueError("cursor incompleto o con campos de más")
    numbers = fields[2:]
    if any(_FORYOU_CURSOR_NUMBER_RE.fullmatch(part) is None for part in numbers):
        raise ValueError("cursor ilegible")
    values = [int(part) for part in numbers]
    if kind == "page":
        return "page", values[0], values[1], 0
    t0, created_at, post_id = values
    if post_id > MAX_RECORD_ID:
        raise ValueError("cursor fuera de rango")
    return "after", t0, created_at, post_id


# -- validación ---------------------------------------------------------------


def validate_body(value: Any, *, has_media: bool = False) -> str:
    """Texto del post: 0–2000 caracteres; no vacío si no hay fotos."""
    if value is None:
        body = ""
    elif not isinstance(value, str):
        raise SocialValidationError("el texto debe ser texto")
    else:
        body = value.strip()
    if len(body) > MAX_BODY_CHARS:
        raise SocialValidationError(f"el texto supera {MAX_BODY_CHARS} caracteres")
    if not body and not has_media:
        raise SocialValidationError("el post está vacío")
    return body


def validate_display_name(value: Any) -> str:
    """Nombre visible: 1–40 caracteres tras `strip`."""
    if not isinstance(value, str):
        raise SocialValidationError("el nombre visible es obligatorio")
    name = value.strip()
    if not name:
        raise SocialValidationError("el nombre visible no puede estar vacío")
    if len(name) > MAX_DISPLAY_NAME_CHARS:
        raise SocialValidationError(
            f"el nombre visible supera {MAX_DISPLAY_NAME_CHARS} caracteres"
        )
    return name


def validate_bio(value: Any) -> str:
    """Bio: 0–300 caracteres tras `strip`."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SocialValidationError("la bio debe ser texto")
    bio = value.strip()
    if len(bio) > MAX_BIO_CHARS:
        raise SocialValidationError(f"la bio supera {MAX_BIO_CHARS} caracteres")
    return bio


def validate_handle(value: Any) -> str:
    """Handle: 3–20 caracteres `[a-z0-9_]` (en minúsculas)."""
    if not isinstance(value, str):
        raise SocialValidationError(
            f"el usuario debe tener de {MIN_HANDLE_CHARS} a {MAX_HANDLE_CHARS} "
            "caracteres [a-z0-9_]"
        )
    handle = value.strip()
    if HANDLE_RE.fullmatch(handle) is None:
        raise SocialValidationError(
            f"el usuario debe tener de {MIN_HANDLE_CHARS} a {MAX_HANDLE_CHARS} "
            "caracteres [a-z0-9_]"
        )
    return handle


def _decode_base64(encoded: Any, *, max_b64: int, max_bytes: int, label: str) -> bytes:
    if not isinstance(encoded, str):
        raise SocialValidationError(f"{label} inválida")
    if len(encoded) > max_b64:
        limit_mib = max_bytes // (1024 * 1024)
        raise SocialValidationError(f"{label} demasiado grande (máximo {limit_mib} MiB)")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise SocialValidationError(f"{label} no es base64 válido") from None
    if len(data) > max_bytes:
        limit_mib = max_bytes // (1024 * 1024)
        raise SocialValidationError(f"{label} demasiado grande (máximo {limit_mib} MiB)")
    return data


def validate_media(raw: Any) -> list[dict[str, Any]]:
    """Valida las fotos de un post (hasta 6, 4 MiB, PNG/JPEG/WebP por bytes)."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise SocialValidationError("media debe ser una lista")
    if len(raw) > MAX_MEDIA:
        raise SocialValidationError(f"como mucho {MAX_MEDIA} fotos por post")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("data"), str):
            raise SocialValidationError("foto inválida")
        data = _decode_base64(
            item["data"],
            max_b64=MAX_MEDIA_B64_CHARS,
            max_bytes=MAX_MEDIA_BYTES,
            label="foto",
        )
        mime = sniff_image(data)
        if mime is None:
            raise SocialValidationError("la foto no es una imagen PNG, JPEG o WebP")
        alt_value = item.get("alt")
        if alt_value is None:
            alt = ""
        elif not isinstance(alt_value, str):
            raise SocialValidationError("el texto alternativo debe ser texto")
        else:
            alt = alt_value.strip()
        if len(alt) > MAX_ALT_CHARS:
            raise SocialValidationError(
                f"el texto alternativo supera {MAX_ALT_CHARS} caracteres"
            )
        width, height = image_size(data, mime)
        out.append(
            {
                "data": data,
                "mime": mime,
                "alt": alt,
                "width": width,
                "height": height,
            }
        )
    return out


def _checked_media(media: Any) -> list[dict[str, Any]]:
    """Acepta fotos ya validadas (bytes) o el JSON crudo del cliente."""
    if media is None:
        return []
    if isinstance(media, list) and media and all(
        isinstance(item, dict)
        and isinstance(item.get("data"), (bytes, bytearray))
        and isinstance(item.get("mime"), str)
        for item in media
    ):
        if len(media) > MAX_MEDIA:
            raise SocialValidationError(f"como mucho {MAX_MEDIA} fotos por post")
        clean: list[dict[str, Any]] = []
        for item in media:
            data = bytes(item["data"])
            mime = str(item["mime"])
            if len(data) > MAX_MEDIA_BYTES:
                raise SocialValidationError("foto demasiado grande (máximo 4 MiB)")
            if sniff_image(data) != mime:
                raise SocialValidationError(
                    "la foto no es una imagen PNG, JPEG o WebP"
                )
            alt = str(item.get("alt") or "").strip()
            if len(alt) > MAX_ALT_CHARS:
                raise SocialValidationError(
                    f"el texto alternativo supera {MAX_ALT_CHARS} caracteres"
                )
            width, height = item.get("width"), item.get("height")
            if not isinstance(width, int) or isinstance(width, bool):
                width = None
            if not isinstance(height, int) or isinstance(height, bool):
                height = None
            clean.append(
                {
                    "data": data,
                    "mime": mime,
                    "alt": alt,
                    "width": width,
                    "height": height,
                }
            )
        return clean
    return validate_media(media)


def validate_avatar(value: Any) -> tuple[bytes, str]:
    """Foto de perfil desde base64: PNG/JPEG/WebP de hasta 2 MiB."""
    data = _decode_base64(
        value,
        max_b64=MAX_AVATAR_B64_CHARS,
        max_bytes=MAX_AVATAR_BYTES,
        label="foto de perfil",
    )
    mime = sniff_image(data)
    if mime is None:
        raise SocialValidationError("la foto de perfil no es una imagen PNG, JPEG o WebP")
    return data, mime


def validate_report_reason(value: Any) -> str:
    """Motivo de denuncia: texto no vacío de hasta 500 caracteres."""
    if not isinstance(value, str):
        raise SocialValidationError("la denuncia necesita un motivo")
    reason = value.strip()
    if not reason:
        raise SocialValidationError("la denuncia necesita un motivo")
    if len(reason) > MAX_REPORT_REASON_CHARS:
        raise SocialValidationError(
            f"el motivo supera {MAX_REPORT_REASON_CHARS} caracteres"
        )
    return reason


def validate_resolution(value: Any) -> str:
    """Resolución de una denuncia: texto no vacío de hasta 300 caracteres."""
    if not isinstance(value, str):
        raise SocialValidationError("la resolución es obligatoria")
    resolution = value.strip()
    if not resolution:
        raise SocialValidationError("la resolución es obligatoria")
    if len(resolution) > MAX_RESOLUTION_CHARS:
        raise SocialValidationError(
            f"la resolución supera {MAX_RESOLUTION_CHARS} caracteres"
        )
    return resolution


def validate_hours(value: Any) -> float:
    """Horas de silencio: número > 0 y <= 1 año."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SocialValidationError("hours debe ser un número de horas")
    hours = float(value)
    if not (hours > 0) or hours > MAX_MUTE_HOURS:
        raise SocialValidationError(
            f"hours debe estar entre 1 y {MAX_MUTE_HOURS} horas"
        )
    return hours


def validate_mute_reason(value: Any) -> str:
    """Motivo del silencio: texto no vacío de hasta 300 caracteres."""
    if not isinstance(value, str):
        raise SocialValidationError("el silencio necesita un motivo")
    reason = value.strip()
    if not reason:
        raise SocialValidationError("el silencio necesita un motivo")
    if len(reason) > MAX_MUTE_REASON_CHARS:
        raise SocialValidationError(
            f"el motivo supera {MAX_MUTE_REASON_CHARS} caracteres"
        )
    return reason


def validate_comment_body(value: Any) -> str:
    """Texto de comentario: 1–1000 caracteres tras `strip`, sin fotos."""
    if not isinstance(value, str):
        raise SocialValidationError("el comentario debe ser texto")
    body = value.strip()
    if not body:
        raise SocialValidationError("el comentario está vacío")
    if len(body) > MAX_COMMENT_BODY_CHARS:
        raise SocialValidationError(
            f"el comentario supera {MAX_COMMENT_BODY_CHARS} caracteres"
        )
    return body


def validate_tag(value: Any) -> str:
    """Etiqueta de `/api/social/tags/{tag}`: válida y normalizada."""
    if (
        not isinstance(value, str)
        or TAG_RE.fullmatch(value) is None
        or not any(ch.isalpha() for ch in value)
    ):
        raise SocialValidationError("etiqueta inválida")
    return value.casefold()


def _truncate_excerpt(text: str) -> str:
    """Texto de un aviso: como mucho 140 caracteres, con «…» si se corta."""
    value = str(text or "")
    if len(value) <= MAX_EXCERPT_CHARS:
        return value
    return value[: MAX_EXCERPT_CHARS - 1] + "…"


def extract_hashtags(body: str) -> list[str]:
    """Hashtags del texto: normalizados con `casefold`, distintos y máx. 10."""
    out: list[str] = []
    seen: set[str] = set()
    for match in HASHTAG_RE.finditer(str(body or "")):
        raw = match.group(1)
        if not any(ch.isalpha() for ch in raw):
            continue
        tag = raw.casefold()
        if tag in seen:
            continue
        if len(out) >= MAX_HASHTAGS:
            break
        seen.add(tag)
        out.append(tag)
    return out


def _mention_candidates(body: str) -> list[str]:
    """Handles escritos en el texto, en orden de aparición y sin repetir."""
    out: list[str] = []
    seen: set[str] = set()
    for match in MENTION_RE.finditer(str(body or "")):
        handle = match.group(1).lower()
        if handle in seen:
            continue
        seen.add(handle)
        out.append(handle)
    return out


def _stored_mentions(raw: Any) -> list[dict[str, str]]:
    """Lista guardada en la columna `mentions` (JSON) ya saneada."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        written = str(item.get("written") or "")
        steam64 = str(item.get("steam64") or "")
        if written and steam64:
            out.append({"written": written, "steam64": steam64})
    return out


def _mentions_json(
    mentions: Sequence[dict[str, str]],
    profiles: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """`mentions` del contrato: handle escrito y perfil actual de cada persona."""
    out: list[dict[str, str]] = []
    for item in mentions:
        written = item["written"]
        profile = profiles.get(item["steam64"])
        out.append(
            {
                "handle": written,
                "current_handle": str(profile["handle"]) if profile else written,
                "display_name": str(profile["display_name"]) if profile else "",
            }
        )
    return out


def _escape_like(value: str) -> str:
    """Escapa `%`, `_` y el propio escape (`!`) para un `LIKE ... ESCAPE '!'`."""
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _fold_name(value: str) -> str:
    """Forma comparable de un nombre: NFKD, sin marcas, `casefold`, solo alfanuméricos.

    Conserva las letras de cualquier escritura («Ñoño» -> «nono», «Lucía» ->
    «lucia», «Иван» -> «иван»). Es la misma forma para la consulta y para los
    nombres, así los acentos se ignoran sin borrar letras.
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    stripped = "".join(
        ch for ch in text if unicodedata.category(ch) != "Mn"
    )
    return "".join(ch for ch in stripped.casefold() if ch.isalnum())


def _query_fold(raw: str) -> str:
    """`_fold_name(raw)` si `q` no trae signos literales (como `_` o `%`); si no, `""`.

    Así las consultas con signos conservan el `LIKE` escapado de siempre.
    """
    if raw and all(ch.isalnum() or ch.isspace() for ch in raw):
        return _fold_name(raw)
    return ""


def image_size(data: bytes, mime: str) -> tuple[int | None, int | None]:
    """Anchura y altura leídas de las cabeceras (mejor esfuerzo; `None` si no)."""
    try:
        if mime == "image/png":
            if len(data) >= 24 and data[12:16] == b"IHDR":
                width = int.from_bytes(data[16:20], "big")
                height = int.from_bytes(data[20:24], "big")
                if width > 0 and height > 0:
                    return width, height
        elif mime == "image/jpeg":
            index = 2
            while index + 4 <= len(data):
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                if marker == 0xFF:
                    index += 1
                    continue
                if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                    index += 2
                    continue
                length = int.from_bytes(data[index + 2 : index + 4], "big")
                if length < 2:
                    break
                if marker in (
                    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
                ):
                    if index + 9 <= len(data):
                        height = int.from_bytes(data[index + 5 : index + 7], "big")
                        width = int.from_bytes(data[index + 7 : index + 9], "big")
                        if width > 0 and height > 0:
                            return width, height
                    break
                index += 2 + length
        elif mime == "image/webp" and len(data) >= 25:
            chunk = data[12:16]
            if chunk == b"VP8X" and len(data) >= 30:
                width = 1 + int.from_bytes(data[24:27], "little")
                height = 1 + int.from_bytes(data[27:30], "little")
                return width, height
            if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
                width = int.from_bytes(data[26:28], "little") & 0x3FFF
                height = int.from_bytes(data[28:30], "little") & 0x3FFF
                if width > 0 and height > 0:
                    return width, height
            if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
                bits = int.from_bytes(data[21:25], "little")
                width = (bits & 0x3FFF) + 1
                height = ((bits >> 14) & 0x3FFF) + 1
                return width, height
    except Exception:  # noqa: BLE001 - una cabecera rara no tumba la subida
        pass
    return None, None


def _record_id(value: Any) -> int | None:
    """Id de fila SQLite: entero en `1..MAX_RECORD_ID`; si no, `None`."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > MAX_RECORD_ID:
        return None
    return value


def clean_default_display_name(value: Any) -> str:
    """Nombre por defecto limpio: recortado a 40 o «Jugador»."""
    text = str(value or "").strip()
    if not text:
        return DEFAULT_DISPLAY_NAME
    return text[:MAX_DISPLAY_NAME_CHARS]


def handle_base(name: str) -> str:
    """Base de handle a partir de un nombre: `[a-z0-9_]`, 3–20 caracteres."""
    folded = unicodedata.normalize("NFKD", str(name or ""))
    ascii_text = folded.encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[^a-z0-9_]+", "_", ascii_text)
    base = re.sub(r"_+", "_", base).strip("_")
    if len(base) > MAX_HANDLE_CHARS:
        base = base[:MAX_HANDLE_CHARS]
    if not base:
        base = "jugador"
    while len(base) < MIN_HANDLE_CHARS:
        base += "1"
    if base == OFFICIAL_HANDLE:
        base = "nexo_1"
    return base


def _free_handle_in(conn: Any, name: str) -> str:
    """Handle libre para `name`, sin dar nunca el reservado `nexo`."""
    base = handle_base(name)
    candidate = base
    suffix_number = 2
    while candidate.lower() == OFFICIAL_HANDLE or conn.execute(
        "SELECT 1 FROM social_profiles WHERE handle = ? COLLATE NOCASE",
        (candidate,),
    ).fetchone() is not None:
        suffix = f"_{suffix_number}"
        candidate = base[: MAX_HANDLE_CHARS - len(suffix)] + suffix
        suffix_number += 1
        if suffix_number > 100_000:  # improbable: evita un bucle infinito
            raise SocialValidationError("no se pudo generar un usuario libre")
    return candidate


def _profile_row(row: Any) -> dict[str, Any]:
    return {
        "steam64": str(row["steam64"]),
        "handle": str(row["handle"]),
        "display_name": str(row["display_name"] or ""),
        "avatar_media_id": (
            None if row["avatar_media_id"] is None else int(row["avatar_media_id"])
        ),
        "bio": str(row["bio"] or ""),
        "handle_changed_at": (
            None if row["handle_changed_at"] is None else int(row["handle_changed_at"])
        ),
        "muted_until": (
            None if row["muted_until"] is None else int(row["muted_until"])
        ),
        "created_at": int(row["created_at"]),
    }


def _profile_json(
    row: dict[str, Any],
    *,
    steam_avatars: dict[str, str] | None = None,
    stats: dict[str, Any] | None = None,
    admin_accounts: Iterable[str] | None = None,
) -> dict[str, Any]:
    steam64 = row["steam64"]
    avatar_id = row.get("avatar_media_id")
    admins = admin_accounts or ()
    out: dict[str, Any] = {
        "steam64": steam64,
        "handle": row["handle"],
        "display_name": row["display_name"],
        "bio": row["bio"],
        "avatar_url": f"/api/social/media/{avatar_id}" if avatar_id else None,
        "steam_avatar_url": (steam_avatars or {}).get(steam64) or None,
        "created_at": row["created_at"],
        "handle_changed_at": row["handle_changed_at"],
        "muted_until": row["muted_until"],
        "official": str(steam64) == OFFICIAL_ACCOUNT,
        "admin": str(steam64) != OFFICIAL_ACCOUNT and str(steam64) in admins,
    }
    if stats is not None:
        out.update(stats)
    return out


#: Alias público del serializador de perfiles para las rutas.
profile_json = _profile_json


def _author_json(
    profile: dict[str, Any] | None,
    steam64: str,
    steam_avatars: dict[str, str] | None,
    admin_accounts: Iterable[str] | None = None,
) -> dict[str, Any]:
    avatar_id = profile.get("avatar_media_id") if profile else None
    admins = admin_accounts or ()
    return {
        "steam64": steam64,
        "handle": str(profile["handle"]) if profile else "",
        "display_name": str(profile["display_name"]) if profile else steam64,
        "avatar_url": f"/api/social/media/{avatar_id}" if avatar_id else None,
        "steam_avatar_url": (steam_avatars or {}).get(steam64) or None,
        "official": str(steam64) == OFFICIAL_ACCOUNT,
        "admin": str(steam64) != OFFICIAL_ACCOUNT and str(steam64) in admins,
    }


_REPORT_SELECT = """
SELECT r.id, r.post_id, r.comment_id, r.reporter, r.reason, r.created_at,
       r.resolved_by, r.resolved_at, r.resolution,
       p.author AS post_author, p.body AS post_body,
       p.created_at AS post_created_at, p.hidden_at AS post_hidden_at,
       p.deleted_at AS post_deleted_at,
       a.handle AS post_handle, a.display_name AS post_display_name,
       c.id AS comment_row_id, c.author AS comment_author,
       c.body AS comment_body, c.created_at AS comment_created_at,
       c.hidden_at AS comment_hidden_at, c.deleted_at AS comment_deleted_at,
       ca.handle AS comment_handle, ca.display_name AS comment_display_name
FROM social_reports r
JOIN social_posts p ON p.id = r.post_id
LEFT JOIN social_profiles a ON a.steam64 = p.author
LEFT JOIN social_comments c ON c.id = r.comment_id
LEFT JOIN social_profiles ca ON ca.steam64 = c.author
"""


def _report_json(
    row: Any, admin_accounts: Iterable[str] | None = None
) -> dict[str, Any]:
    admins = admin_accounts or ()
    author = str(row["post_author"])
    comment_id = None if row["comment_id"] is None else int(row["comment_id"])
    comment_json = None
    if comment_id is not None and row["comment_row_id"] is not None:
        comment_author = str(row["comment_author"])
        comment_json = {
            "id": int(row["comment_row_id"]),
            "author": {
                "steam64": comment_author,
                "handle": str(row["comment_handle"] or ""),
                "display_name": str(row["comment_display_name"] or comment_author),
                "official": comment_author == OFFICIAL_ACCOUNT,
                "admin": comment_author != OFFICIAL_ACCOUNT
                and comment_author in admins,
            },
            "body": str(row["comment_body"] or ""),
            "created_at": int(row["comment_created_at"]),
            "hidden": row["comment_hidden_at"] is not None,
            "deleted": row["comment_deleted_at"] is not None,
        }
    return {
        "id": int(row["id"]),
        "post_id": int(row["post_id"]),
        "comment_id": comment_id,
        "kind": "comment" if comment_id is not None else "post",
        "reporter": str(row["reporter"]),
        "reason": str(row["reason"]),
        "created_at": int(row["created_at"]),
        "resolved_by": None if row["resolved_by"] is None else str(row["resolved_by"]),
        "resolved_at": None if row["resolved_at"] is None else int(row["resolved_at"]),
        "resolution": None if row["resolution"] is None else str(row["resolution"]),
        "post": {
            "id": int(row["post_id"]),
            "author": {
                "steam64": author,
                "handle": str(row["post_handle"] or ""),
                "display_name": str(row["post_display_name"] or author),
                "official": author == OFFICIAL_ACCOUNT,
                "admin": author != OFFICIAL_ACCOUNT and author in admins,
            },
            "body": str(row["post_body"] or ""),
            "created_at": int(row["post_created_at"]),
            "hidden": row["post_hidden_at"] is not None,
            "deleted": row["post_deleted_at"] is not None,
        },
        "comment": comment_json,
    }


class SocialStore:
    """Perfiles, posts, fotos, likes, follows, denuncias y moderación."""

    def __init__(
        self, db_path: str | Path, *, clock: Callable[[], float] | None = None
    ) -> None:
        self.db_path = Path(db_path)
        self._clock = clock if clock is not None else time.time
        self._lock = threading.Lock()
        self._writes: dict[tuple[str, str], deque[float]] = {}
        self._played_cache: dict[str, tuple[bool, float]] = {}
        self._alerts_cleanup_at: float | None = None
        self._seen_cleanup_at: float | None = None
        init_db(self.db_path)

    def _stamp(self, at: float | None = None) -> int:
        return int(float(self._clock() if at is None else at))

    # -- límite de ritmo --------------------------------------------------

    def _allow(self, bucket: str, account: str, limit: int, now: float | None) -> bool:
        moment = float(self._clock() if now is None else now)
        key = (bucket, str(account))
        with self._lock:
            window = self._writes.setdefault(key, deque())
            while window and moment - window[0] >= RATE_WINDOW_SECONDS:
                window.popleft()
            if len(window) >= limit:
                return False
            window.append(moment)
            return True

    def allow_post(self, account: str, now: float | None = None) -> bool:
        """¿Puede publicar ahora? 10 posts por hora y cuenta."""
        return self._allow("post", account, POSTS_PER_HOUR, now)

    def allow_like(self, account: str, now: float | None = None) -> bool:
        """¿Puede dar like o seguir ahora? 60 en total por hora y cuenta."""
        return self._allow("like", account, LIKES_PER_HOUR, now)

    def allow_comment(self, account: str, now: float | None = None) -> bool:
        """¿Puede comentar ahora? 60 comentarios por hora y cuenta."""
        return self._allow("comment", account, COMMENTS_PER_HOUR, now)

    # -- avisos ------------------------------------------------------------

    def _maybe_cleanup_alerts(self, conn: Any, moment: float) -> None:
        """Borra avisos de más de 90 días, como mucho una vez por hora."""
        with self._lock:
            last = self._alerts_cleanup_at
            if last is not None and moment - last < ALERT_CLEANUP_INTERVAL_SECONDS:
                return
            self._alerts_cleanup_at = moment
        conn.execute(
            "DELETE FROM social_alerts WHERE created_at < ?",
            (int(moment - ALERT_RETENTION_SECONDS),),
        )

    def _maybe_cleanup_seen(self, conn: Any, moment: float) -> None:
        """Borra marcas de `social_seen` de más de 30 días, una vez por hora."""
        with self._lock:
            last = self._seen_cleanup_at
            if last is not None and moment - last < SEEN_CLEANUP_INTERVAL_SECONDS:
                return
            self._seen_cleanup_at = moment
        conn.execute(
            "DELETE FROM social_seen WHERE seen_at < ?",
            (int(moment - SEEN_RETENTION_SECONDS),),
        )

    def _insert_alert(
        self,
        conn: Any,
        *,
        steam64: str,
        kind: str,
        actor: str,
        post_id: int | None,
        comment_id: int | None,
        moment: int,
    ) -> None:
        """Un aviso por suceso y persona; nunca a uno mismo."""
        target = str(steam64 or "")
        source = str(actor or "")
        if not target or target == source:
            return
        conn.execute(
            "INSERT OR IGNORE INTO social_alerts "
            "(steam64, kind, actor, post_id, comment_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (target, kind, source, post_id, comment_id, int(moment)),
        )

    # -- menciones y hashtags ----------------------------------------------

    def _resolve_mentions(self, conn: Any, body: str) -> list[dict[str, str]]:
        """Handles del texto que existen en `social_profiles` (máximo 10)."""
        candidates = _mention_candidates(body)
        if not candidates:
            return []
        placeholders = ", ".join("?" * len(candidates))
        rows = conn.execute(
            f"SELECT steam64, handle FROM social_profiles "
            f"WHERE handle IN ({placeholders})",
            tuple(candidates),
        ).fetchall()
        by_handle = {str(row["handle"]).lower(): str(row["steam64"]) for row in rows}
        out: list[dict[str, str]] = []
        for handle in candidates:
            steam64 = by_handle.get(handle)
            if steam64 is None:
                continue
            out.append({"written": handle, "steam64": steam64})
            if len(out) >= MAX_MENTIONS:
                break
        return out

    @staticmethod
    def _store_hashtags(conn: Any, post_id: int, tags: Sequence[str], stamp: int) -> None:
        for tag in tags:
            conn.execute(
                "INSERT OR IGNORE INTO social_hashtags (post_id, tag, created_at) "
                "VALUES (?, ?, ?)",
                (int(post_id), str(tag), int(stamp)),
            )

    @staticmethod
    def _refresh_comment_count(conn: Any, post_id: int) -> None:
        conn.execute(
            "UPDATE social_posts SET comment_count = ("
            "SELECT COUNT(*) FROM social_comments "
            "WHERE post_id = ? AND deleted_at IS NULL AND hidden_at IS NULL"
            ") WHERE id = ?",
            (int(post_id), int(post_id)),
        )

    @staticmethod
    def _refresh_quote_count(conn: Any, post_id: int) -> None:
        conn.execute(
            "UPDATE social_posts SET quote_count = ("
            "SELECT COUNT(*) FROM social_posts "
            "WHERE quote_of = ? AND deleted_at IS NULL AND hidden_at IS NULL"
            ") WHERE id = ?",
            (int(post_id), int(post_id)),
        )

    # -- «ha jugado» y valores por defecto --------------------------------

    def has_played(
        self,
        steam64: str,
        now: float | None = None,
        snapshot_ids: Iterable[str] = (),
    ) -> bool:
        """¿Ese Steam64 aparece en una foto, en CFTools o en el registro de nombres?

        La respuesta se cachea unos minutos (`PARTICIPATION_TTL_SECONDS`).
        """
        key = str(steam64 or "").strip()
        if not key:
            return False
        moment = float(self._clock() if now is None else now)
        with self._lock:
            cached = self._played_cache.get(key)
            if cached is not None and moment < cached[1]:
                return cached[0]
        result = key in {str(item) for item in snapshot_ids if str(item)}
        if not result:
            conn = audit.connect(self.db_path)
            try:
                if conn.execute(
                    "SELECT 1 FROM cftools_identities WHERE steam64 = ? LIMIT 1",
                    (key,),
                ).fetchone() is not None:
                    result = True
                elif conn.execute(
                    "SELECT 1 FROM player_name_history "
                    "WHERE steam64 = ? AND source IN ('dayz', 'cftools') LIMIT 1",
                    (key,),
                ).fetchone() is not None:
                    result = True
            except sqlite3.OperationalError:
                pass  # tablas que aún no existen en una BD mínima
            finally:
                conn.close()
        with self._lock:
            self._played_cache[key] = (result, moment + PARTICIPATION_TTL_SECONDS)
        return result

    def last_played_name(self, steam64: str) -> str:
        """Último nick de juego guardado en el registro de nombres, o `""`."""
        key = str(steam64 or "").strip()
        if not key:
            return ""
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT name FROM player_name_history "
                "WHERE steam64 = ? AND source IN ('dayz', 'cftools') "
                "ORDER BY last_seen DESC, name ASC LIMIT 1",
                (key,),
            ).fetchone()
        except sqlite3.OperationalError:
            return ""
        finally:
            conn.close()
        return str(row["name"] or "").strip() if row is not None else ""

    def cftools_name(self, steam64: str) -> str:
        """Último nombre no vacío de `cftools_identities` por `fetched_at`, o `""`."""
        key = str(steam64 or "").strip()
        if not key:
            return ""
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT name FROM cftools_identities "
                "WHERE steam64 = ? AND name IS NOT NULL AND TRIM(name) <> '' "
                "ORDER BY fetched_at DESC, name ASC LIMIT 1",
                (key,),
            ).fetchone()
        except sqlite3.OperationalError:
            return ""
        finally:
            conn.close()
        return str(row["name"] or "").strip() if row is not None else ""

    # -- perfiles ---------------------------------------------------------

    def _free_handle(self, conn: Any, name: str) -> str:
        return _free_handle_in(conn, name)

    def get_profile(self, steam64: str) -> dict[str, Any] | None:
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?", (str(steam64),)
            ).fetchone()
        finally:
            conn.close()
        return _profile_row(row) if row is not None else None

    def official_profile(self) -> dict[str, Any]:
        """Perfil de la cuenta oficial «Nexo» (lo crea `init_db`; se asegura aquí)."""
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?",
                (OFFICIAL_ACCOUNT,),
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT OR IGNORE INTO social_profiles "
                    "(steam64, handle, display_name, bio, created_at) "
                    "VALUES (?, ?, ?, '', ?)",
                    (
                        OFFICIAL_ACCOUNT,
                        OFFICIAL_HANDLE,
                        OFFICIAL_DISPLAY_NAME,
                        self._stamp(),
                    ),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM social_profiles WHERE steam64 = ?",
                    (OFFICIAL_ACCOUNT,),
                ).fetchone()
        finally:
            conn.close()
        assert row is not None
        return _profile_row(row)

    def badge_accounts(self) -> frozenset[str]:
        """Steam64 con `social.badge` y usuario no deshabilitado (una consulta)."""
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT g.steam64 FROM grants g "
                "LEFT JOIN users u ON u.steam64 = g.steam64 "
                "WHERE g.perm = 'social.badge' AND COALESCE(u.disabled, 0) = 0"
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        finally:
            conn.close()
        return frozenset(str(row["steam64"]) for row in rows)

    def get_profile_by_handle(self, handle: str) -> dict[str, Any] | None:
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE handle = ? COLLATE NOCASE",
                (str(handle or "").strip(),),
            ).fetchone()
        finally:
            conn.close()
        return _profile_row(row) if row is not None else None

    def ensure_profile(
        self,
        steam64: str,
        *,
        default_display_name: str = "",
        at: float | None = None,
    ) -> dict[str, Any]:
        """Devuelve el perfil de la cuenta y lo crea si falta (creación perezosa)."""
        profile, _ = self.ensure_profile_with_created(
            steam64, default_display_name=default_display_name, at=at
        )
        return profile

    def ensure_profile_with_created(
        self,
        steam64: str,
        *,
        default_display_name: str = "",
        at: float | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Como `ensure_profile`, pero `(perfil, creado)` de la misma transacción.

        Si dos peticiones coinciden, solo la que inserta recibe `True`; la otra
        ve la fila ya creada y recibe `False`.
        """
        key = str(steam64)
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?", (key,)
            ).fetchone()
            created = row is None
            if created:
                display_name = clean_default_display_name(default_display_name)
                handle = self._free_handle(conn, display_name)
                conn.execute(
                    "INSERT INTO social_profiles "
                    "(steam64, handle, display_name, bio, created_at) "
                    "VALUES (?, ?, ?, '', ?)",
                    (key, handle, display_name, stamp),
                )
                row = conn.execute(
                    "SELECT * FROM social_profiles WHERE steam64 = ?", (key,)
                ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        assert row is not None
        return _profile_row(row), created

    def update_profile(
        self,
        steam64: str,
        *,
        handle: Any = _UNSET,
        display_name: Any = _UNSET,
        bio: Any = _UNSET,
        avatar: tuple[bytes, str] | None = None,
        avatar_clear: bool = False,
        at: float | None = None,
    ) -> dict[str, Any] | None:
        """Edita el perfil; `None` si no existía (las rutas lo crean antes)."""
        key = str(steam64)
        stamp = self._stamp(at)
        if avatar is not None and avatar_clear:
            raise SocialValidationError("elige una foto nueva o quitarla, no las dos")
        clean_handle = _UNSET if handle is _UNSET else validate_handle(handle)
        clean_display = (
            _UNSET if display_name is _UNSET else validate_display_name(display_name)
        )
        clean_bio = _UNSET if bio is _UNSET else validate_bio(bio)
        if avatar is not None:
            data, mime = avatar
            if len(data) > MAX_AVATAR_BYTES:
                raise SocialValidationError(
                    "foto de perfil demasiado grande (máximo 2 MiB)"
                )
            if sniff_image(data) != mime:
                raise SocialValidationError(
                    "la foto de perfil no es una imagen PNG, JPEG o WebP"
                )
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?", (key,)
            ).fetchone()
            if row is None:
                conn.rollback()
                return None
            changes: dict[str, Any] = {}
            if clean_handle is not _UNSET and clean_handle != str(row["handle"]):
                if key == OFFICIAL_ACCOUNT:
                    raise HandleReserved(
                        "el nombre de usuario de la cuenta oficial no se puede cambiar"
                    )
                if clean_handle.lower() == OFFICIAL_HANDLE:
                    raise HandleReserved("ese nombre de usuario está reservado")
                changed_at = row["handle_changed_at"]
                if (
                    changed_at is not None
                    and float(stamp) - float(changed_at) < HANDLE_CHANGE_SECONDS
                ):
                    raise HandleChangeTooSoon(
                        "solo puedes cambiar el usuario una vez cada 30 días"
                    )
                clash = conn.execute(
                    "SELECT 1 FROM social_profiles "
                    "WHERE handle = ? COLLATE NOCASE AND steam64 <> ?",
                    (clean_handle, key),
                ).fetchone()
                if clash is not None:
                    raise HandleTaken("ese usuario ya está en uso")
                changes["handle"] = clean_handle
                changes["handle_changed_at"] = stamp
            if clean_display is not _UNSET:
                changes["display_name"] = clean_display
            if clean_bio is not _UNSET:
                changes["bio"] = clean_bio
            old_avatar = row["avatar_media_id"]
            if avatar_clear:
                changes["avatar_media_id"] = None
            elif avatar is not None:
                data, mime = avatar
                cursor = conn.execute(
                    "INSERT INTO social_media "
                    "(owner, mime, bytes, width, height, alt, created_at) "
                    "VALUES (?, ?, ?, NULL, NULL, '', ?)",
                    (key, mime, data, stamp),
                )
                changes["avatar_media_id"] = int(cursor.lastrowid or 0)
            if changes:
                assignments = ", ".join(f"{name} = ?" for name in changes)
                params = list(changes.values()) + [key]
                conn.execute(
                    f"UPDATE social_profiles SET {assignments} WHERE steam64 = ?",
                    params,
                )
            if old_avatar is not None and (
                avatar_clear or (avatar is not None)
            ):
                conn.execute(
                    "DELETE FROM social_media WHERE id = ? AND owner = ?",
                    (int(old_avatar), key),
                )
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?", (key,)
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        assert row is not None
        return _profile_row(row)

    def profile_stats(
        self, steam64: str, viewer_account: str | None = None, *, conn: Any = None
    ) -> dict[str, Any]:
        """Seguidores, seguidos, posts visibles y si el que mira le sigue."""
        own = conn is None
        if own:
            conn = audit.connect(self.db_path)
        try:
            followers = int(
                conn.execute(
                    "SELECT COUNT(*) AS total FROM social_follows WHERE followee = ?",
                    (str(steam64),),
                ).fetchone()["total"]
                or 0
            )
            following = int(
                conn.execute(
                    "SELECT COUNT(*) AS total FROM social_follows WHERE follower = ?",
                    (str(steam64),),
                ).fetchone()["total"]
                or 0
            )
            posts_count = int(
                conn.execute(
                    "SELECT COUNT(*) AS total FROM social_posts "
                    "WHERE author = ? AND deleted_at IS NULL AND hidden_at IS NULL",
                    (str(steam64),),
                ).fetchone()["total"]
                or 0
            )
            followed_by_me = False
            if viewer_account and str(viewer_account) != str(steam64):
                followed_by_me = (
                    conn.execute(
                        "SELECT 1 FROM social_follows "
                        "WHERE follower = ? AND followee = ?",
                        (str(viewer_account), str(steam64)),
                    ).fetchone()
                    is not None
                )
        finally:
            if own:
                conn.close()
        return {
            "followers": followers,
            "following": following,
            "posts_count": posts_count,
            "followed_by_me": followed_by_me,
        }

    # -- posts ------------------------------------------------------------

    def _posts_json(
        self,
        conn: Any,
        rows: Sequence[Any],
        viewer: tuple[str, bool] | None,
        steam_avatars: dict[str, str] | None,
        *,
        repost_events: dict[int, tuple[str, int]] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        post_ids = [int(row["id"]) for row in rows]
        quote_ids = sorted(
            {int(row["quote_of"]) for row in rows if row["quote_of"] is not None}
        )
        quoted_rows: dict[int, Any] = {}
        if quote_ids:
            quote_placeholders = ", ".join("?" * len(quote_ids))
            for item in conn.execute(
                f"SELECT * FROM social_posts WHERE id IN ({quote_placeholders})",
                tuple(quote_ids),
            ).fetchall():
                quoted_rows[int(item["id"])] = item
        mentions_by_post: dict[int, list[dict[str, str]]] = {
            int(row["id"]): _stored_mentions(row["mentions"]) for row in rows
        }
        author_ids = {str(row["author"]) for row in rows}
        author_ids.update(str(item["author"]) for item in quoted_rows.values())
        author_ids.update(
            str(event[0])
            for event in (repost_events or {}).values()
            if event and event[0]
        )
        author_ids.update(
            mention["steam64"]
            for items in mentions_by_post.values()
            for mention in items
        )
        profiles: dict[str, dict[str, Any]] = {}
        if author_ids:
            sorted_authors = sorted(author_ids)
            author_placeholders = ", ".join("?" * len(sorted_authors))
            author_rows = conn.execute(
                f"SELECT * FROM social_profiles WHERE steam64 IN ({author_placeholders})",
                tuple(sorted_authors),
            ).fetchall()
            profiles = {
                str(item["steam64"]): _profile_row(item) for item in author_rows
            }

        all_post_ids = sorted(set(post_ids) | set(quoted_rows))
        media_placeholders = ", ".join("?" * len(all_post_ids))
        media_rows = conn.execute(
            "SELECT pm.post_id, pm.position, m.id, m.width, m.height, m.alt "
            "FROM social_post_media pm JOIN social_media m ON m.id = pm.media_id "
            f"WHERE pm.post_id IN ({media_placeholders}) "
            "ORDER BY pm.post_id ASC, pm.position ASC",
            tuple(all_post_ids),
        ).fetchall()
        media_by_post: dict[int, list[dict[str, Any]]] = {}
        for item in media_rows:
            media_by_post.setdefault(int(item["post_id"]), []).append(
                {
                    "id": int(item["id"]),
                    "url": f"/api/social/media/{int(item['id'])}",
                    "width": None if item["width"] is None else int(item["width"]),
                    "height": None if item["height"] is None else int(item["height"]),
                    "alt": str(item["alt"] or ""),
                }
            )

        post_placeholders = ", ".join("?" * len(post_ids))
        viewer_account = str(viewer[0]) if viewer is not None else None
        can_moderate = bool(viewer[1]) if viewer is not None else False
        liked: set[int] = set()
        reposted_by_me: set[int] = set()
        if viewer_account:
            like_rows = conn.execute(
                f"SELECT post_id FROM social_likes WHERE steam64 = ? "
                f"AND post_id IN ({post_placeholders})",
                (viewer_account, *post_ids),
            ).fetchall()
            liked = {int(item["post_id"]) for item in like_rows}
            repost_rows = conn.execute(
                f"SELECT post_id FROM social_reposts WHERE steam64 = ? "
                f"AND post_id IN ({post_placeholders})",
                (viewer_account, *post_ids),
            ).fetchall()
            reposted_by_me = {int(item["post_id"]) for item in repost_rows}

        hashtags_by_post: dict[int, list[str]] = {}
        for item in conn.execute(
            f"SELECT post_id, tag FROM social_hashtags "
            f"WHERE post_id IN ({post_placeholders}) ORDER BY post_id ASC, tag ASC",
            tuple(post_ids),
        ).fetchall():
            hashtags_by_post.setdefault(int(item["post_id"]), []).append(
                str(item["tag"])
            )

        out: list[dict[str, Any]] = []
        for row in rows:
            author = str(row["author"])
            post_id = int(row["id"])
            quote: dict[str, Any] | None = None
            if row["quote_of"] is not None:
                quoted_id = int(row["quote_of"])
                quoted = quoted_rows.get(quoted_id)
                quote_visible = False
                if quoted is not None and quoted["deleted_at"] is None:
                    if quoted["hidden_at"] is None or can_moderate:
                        quote_visible = True
                    elif (
                        viewer_account is not None
                        and viewer_account == str(quoted["author"])
                    ):
                        quote_visible = True
                if quote_visible and quoted is not None:
                    quoted_author = str(quoted["author"])
                    quote = {
                        "id": quoted_id,
                        "author": _author_json(
                            profiles.get(quoted_author),
                            quoted_author,
                            steam_avatars,
                            admin_accounts,
                        ),
                        "body": str(quoted["body"] or ""),
                        "media": media_by_post.get(quoted_id, []),
                        "created_at": int(quoted["created_at"]),
                        "edited_at": (
                            None
                            if quoted["edited_at"] is None
                            else int(quoted["edited_at"])
                        ),
                        "quote_of": (
                            None
                            if quoted["quote_of"] is None
                            else int(quoted["quote_of"])
                        ),
                        "unavailable": False,
                    }
                else:
                    quote = {"id": quoted_id, "unavailable": True}
            repost_event = (repost_events or {}).get(post_id)
            if repost_event is not None:
                repost_actor = str(repost_event[0])
                reposted_by = _author_json(
                    profiles.get(repost_actor),
                    repost_actor,
                    steam_avatars,
                    admin_accounts,
                )
                reposted_at = int(repost_event[1])
            else:
                reposted_by = None
                reposted_at = None
            out.append(
                {
                    "id": post_id,
                    "author": _author_json(
                        profiles.get(author), author, steam_avatars, admin_accounts
                    ),
                    "body": str(row["body"] or ""),
                    "media": media_by_post.get(post_id, []),
                    "created_at": int(row["created_at"]),
                    "edited_at": (
                        None if row["edited_at"] is None else int(row["edited_at"])
                    ),
                    "like_count": int(row["like_count"]),
                    "liked_by_me": post_id in liked,
                    "repost_count": int(row["repost_count"]),
                    "reposted_by_me": post_id in reposted_by_me,
                    "quote_count": int(row["quote_count"]),
                    "comment_count": int(row["comment_count"]),
                    "can_delete": bool(
                        can_moderate
                        or (viewer_account is not None and viewer_account == author)
                    ),
                    "can_moderate": can_moderate,
                    "hidden": row["hidden_at"] is not None,
                    "quote": quote,
                    "mentions": _mentions_json(
                        mentions_by_post.get(post_id, []), profiles
                    ),
                    "hashtags": hashtags_by_post.get(post_id, []),
                    "reposted_by": reposted_by,
                    "reposted_at": reposted_at,
                }
            )
        return out

    def post_row(self, post_id: int) -> dict[str, Any] | None:
        """Fila mínima del post (autor, texto, estado) para autorizar escrituras."""
        rid = _record_id(post_id)
        if rid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT id, author, body, created_at, edited_at, hidden_at, "
                "hidden_by, deleted_at, like_count FROM social_posts WHERE id = ?",
                (rid,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "author": str(row["author"]),
            "body": str(row["body"] or ""),
            "created_at": int(row["created_at"]),
            "edited_at": None if row["edited_at"] is None else int(row["edited_at"]),
            "hidden_at": None if row["hidden_at"] is None else int(row["hidden_at"]),
            "hidden_by": None if row["hidden_by"] is None else str(row["hidden_by"]),
            "deleted_at": (
                None if row["deleted_at"] is None else int(row["deleted_at"])
            ),
            "like_count": int(row["like_count"]),
        }

    def get_post(
        self,
        post_id: int,
        viewer: tuple[str, bool] | None = None,
        *,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        """Post visible para `viewer` (oculto solo su autor y moderadores)."""
        rid = _record_id(post_id)
        if rid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM social_posts WHERE id = ?", (rid,)
            ).fetchone()
            if row is None or row["deleted_at"] is not None:
                return None
            if row["hidden_at"] is not None:
                viewer_account = str(viewer[0]) if viewer is not None else None
                can_moderate = bool(viewer[1]) if viewer is not None else False
                if not can_moderate and viewer_account != str(row["author"]):
                    return None
            return self._posts_json(
                conn,
                [row],
                viewer,
                steam_avatars,
                admin_accounts=admin_accounts,
            )[0]
        finally:
            conn.close()

    def create_post(
        self,
        author: str,
        *,
        body: Any,
        media: Any = None,
        quote_of: int | None = None,
        at: float | None = None,
        viewer: tuple[str, bool] | None = None,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Crea un post con su texto, fotos, menciones, hashtags y cita opcional."""
        clean_media = _checked_media(media)
        clean_body = validate_body(body, has_media=bool(clean_media))
        stamp = self._stamp(at)
        quote_rid: int | None = None
        if quote_of is not None:
            quote_rid = _record_id(quote_of)
            if quote_rid is None:
                raise SocialValidationError("post citado no encontrado")
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            quote_target = None
            if quote_rid is not None:
                quote_target = conn.execute(
                    "SELECT id, author, deleted_at FROM social_posts WHERE id = ?",
                    (quote_rid,),
                ).fetchone()
                if quote_target is None or quote_target["deleted_at"] is not None:
                    raise SocialValidationError("post citado no encontrado")
            mentions = self._resolve_mentions(conn, clean_body)
            hashtags = extract_hashtags(clean_body)
            cursor = conn.execute(
                "INSERT INTO social_posts "
                "(author, body, quote_of, created_at, mentions) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    str(author),
                    clean_body,
                    quote_rid,
                    stamp,
                    json.dumps(mentions) if mentions else None,
                ),
            )
            post_id = int(cursor.lastrowid or 0)
            for position, item in enumerate(clean_media):
                data = bytes(item["data"])
                mime = str(item["mime"])
                if sniff_image(data) != mime:
                    raise SocialValidationError(
                        "la foto no es una imagen PNG, JPEG o WebP"
                    )
                if len(data) > MAX_MEDIA_BYTES:
                    raise SocialValidationError(
                        "foto demasiado grande (máximo 4 MiB)"
                    )
                media_cursor = conn.execute(
                    "INSERT INTO social_media "
                    "(owner, mime, bytes, width, height, alt, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(author),
                        mime,
                        data,
                        item.get("width"),
                        item.get("height"),
                        str(item.get("alt") or ""),
                        stamp,
                    ),
                )
                media_id = int(media_cursor.lastrowid or 0)
                conn.execute(
                    "INSERT INTO social_post_media (post_id, media_id, position) "
                    "VALUES (?, ?, ?)",
                    (post_id, media_id, position),
                )
            self._store_hashtags(conn, post_id, hashtags, stamp)
            actor = str(author)
            alerted: set[str] = set()
            targets: list[tuple[str, str]] = []
            if quote_target is not None and quote_rid is not None:
                quote_author = str(quote_target["author"])
                alerted.add(quote_author)
                targets.append((quote_author, "quote"))
                self._refresh_quote_count(conn, quote_rid)
            for mention in mentions:
                target = mention["steam64"]
                if target == actor or target in alerted:
                    continue
                alerted.add(target)
                targets.append((target, "mention"))
            targets = [(target, kind) for target, kind in targets if target != actor]
            if targets:
                self._maybe_cleanup_alerts(conn, stamp)
                for target, kind in targets:
                    self._insert_alert(
                        conn,
                        steam64=target,
                        kind=kind,
                        actor=actor,
                        post_id=post_id,
                        comment_id=None,
                        moment=stamp,
                    )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        look = viewer if viewer is not None else (str(author), False)
        created = self.get_post(
            post_id,
            look,
            steam_avatars=steam_avatars,
            admin_accounts=admin_accounts,
        )
        assert created is not None
        return created

    def update_post(
        self,
        post_id: int,
        *,
        body: Any,
        at: float | None = None,
        viewer: tuple[str, bool] | None = None,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        """Cambia solo el texto de un post vivo; `None` si no existe o borrado.

        Recalcula menciones y hashtags; solo avisa a las menciones nuevas.
        """
        rid = _record_id(post_id)
        if rid is None:
            return None
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, author, created_at, deleted_at, quote_of, "
                "(SELECT COUNT(*) FROM social_post_media pm WHERE pm.post_id = social_posts.id) AS media_count "
                "FROM social_posts WHERE id = ?",
                (rid,),
            ).fetchone()
            if row is None or row["deleted_at"] is not None:
                conn.rollback()
                return None
            clean_body = validate_body(body, has_media=int(row["media_count"]) > 0)
            mentions = self._resolve_mentions(conn, clean_body)
            hashtags = extract_hashtags(clean_body)
            conn.execute(
                "UPDATE social_posts SET body = ?, edited_at = ?, mentions = ? "
                "WHERE id = ?",
                (
                    clean_body,
                    stamp,
                    json.dumps(mentions) if mentions else None,
                    rid,
                ),
            )
            conn.execute("DELETE FROM social_hashtags WHERE post_id = ?", (rid,))
            self._store_hashtags(conn, rid, hashtags, int(row["created_at"]))
            author = str(row["author"])
            skip_targets: set[str] = {author}
            if row["quote_of"] is not None:
                quoted = conn.execute(
                    "SELECT author FROM social_posts WHERE id = ?",
                    (int(row["quote_of"]),),
                ).fetchone()
                if quoted is not None:
                    skip_targets.add(str(quoted["author"]))
            targets = [
                mention["steam64"]
                for mention in mentions
                if mention["steam64"] not in skip_targets
            ]
            if targets:
                self._maybe_cleanup_alerts(conn, stamp)
                for target in targets:
                    self._insert_alert(
                        conn,
                        steam64=target,
                        kind="mention",
                        actor=author,
                        post_id=rid,
                        comment_id=None,
                        moment=stamp,
                    )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        look = viewer if viewer is not None else None
        return self.get_post(
            rid,
            look,
            steam_avatars=steam_avatars,
            admin_accounts=admin_accounts,
        )

    def delete_post(self, post_id: int, at: float | None = None) -> bool:
        """Borrado lógico; False si no existe o ya estaba borrado."""
        rid = _record_id(post_id)
        if rid is None:
            return False
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, quote_of FROM social_posts WHERE id = ?",
                (rid,),
            ).fetchone()
            cursor = conn.execute(
                "UPDATE social_posts SET deleted_at = ? "
                "WHERE id = ? AND deleted_at IS NULL",
                (stamp, rid),
            )
            if cursor.rowcount == 1 and row is not None and row["quote_of"] is not None:
                self._refresh_quote_count(conn, int(row["quote_of"]))
            conn.commit()
            return cursor.rowcount == 1
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def set_hidden(
        self, post_id: int, moderator: str, hidden: bool, at: float | None = None
    ) -> bool:
        """Oculta o vuelve a mostrar un post vivo; False si no existe o borrado."""
        rid = _record_id(post_id)
        if rid is None:
            return False
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT quote_of FROM social_posts WHERE id = ?", (rid,)
            ).fetchone()
            if hidden:
                cursor = conn.execute(
                    "UPDATE social_posts SET "
                    "hidden_by = CASE WHEN hidden_at IS NULL THEN ? ELSE hidden_by END, "
                    "hidden_at = COALESCE(hidden_at, ?) "
                    "WHERE id = ? AND deleted_at IS NULL",
                    (str(moderator), stamp, rid),
                )
            else:
                cursor = conn.execute(
                    "UPDATE social_posts SET hidden_at = NULL, hidden_by = NULL "
                    "WHERE id = ? AND deleted_at IS NULL",
                    (rid,),
                )
            if cursor.rowcount == 1 and row is not None and row["quote_of"] is not None:
                self._refresh_quote_count(conn, int(row["quote_of"]))
            conn.commit()
            return cursor.rowcount == 1
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- feeds ------------------------------------------------------------

    @staticmethod
    def _parse_cursor(cursor: str | None) -> tuple[float, int] | None:
        if cursor is None or str(cursor).strip() == "":
            return None
        try:
            return decode_before(str(cursor))
        except ValueError:
            raise SocialValidationError("cursor inválido") from None

    @staticmethod
    def _parse_foryou_cursor(cursor: str | None) -> tuple[str, int, int, int] | None:
        """Cursor de «Para ti» (formato propio `fy1`); 400 si no es válido."""
        if cursor is None or str(cursor).strip() == "":
            return None
        try:
            return decode_foryou_cursor(str(cursor))
        except ValueError:
            raise SocialValidationError("cursor inválido") from None

    def _event_feed(
        self,
        conn: Any,
        *,
        post_scope_sql: str,
        post_scope_params: Sequence[Any],
        repost_scope_sql: str,
        repost_scope_params: Sequence[Any],
        visibility_sql: str,
        visibility_params: Sequence[Any],
        position: tuple[float, int] | None,
        size: int,
        viewer: tuple[str, bool],
        steam_avatars: dict[str, str] | None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Página que mezcla posts (tipo 0) y reposts sin cita (tipo 1).

        Ordena por `(at, id*2+tipo)` de más nuevo a más viejo y, si un post
        llega por varios sucesos, se queda solo con el más nuevo (también
        entre páginas). El cursor guarda `(at, id*2+tipo)`.
        """
        sql = f"""
            WITH events AS (
                SELECT p.id AS post_id, p.created_at AS at,
                       (p.id * 2) AS sort_key,
                       NULL AS rep_actor, NULL AS rep_at
                FROM social_posts p
                WHERE p.deleted_at IS NULL AND ({visibility_sql})
                  AND ({post_scope_sql})
                UNION ALL
                SELECT p.id AS post_id, r.created_at AS at,
                       (r.id * 2 + 1) AS sort_key,
                       r.steam64 AS rep_actor, r.created_at AS rep_at
                FROM social_reposts r
                JOIN social_posts p ON p.id = r.post_id
                WHERE p.deleted_at IS NULL AND ({visibility_sql})
                  AND ({repost_scope_sql})
            ),
            ranked AS (
                SELECT post_id, at, sort_key, rep_actor, rep_at,
                       ROW_NUMBER() OVER (
                           PARTITION BY post_id
                           ORDER BY at DESC, sort_key DESC
                       ) AS rn
                FROM events
            )
            SELECT post_id, at, sort_key, rep_actor, rep_at
            FROM ranked
            WHERE rn = 1
        """
        params: list[Any] = [
            *visibility_params,
            *post_scope_params,
            *visibility_params,
            *repost_scope_params,
        ]
        if position is not None:
            sql += " AND (at < ? OR (at = ? AND sort_key < ?))"
            params.extend([position[0], position[0], position[1]])
        sql += " ORDER BY at DESC, sort_key DESC LIMIT ?"
        params.append(size + 1)
        event_rows = conn.execute(sql, tuple(params)).fetchall()
        more = len(event_rows) > size
        event_rows = event_rows[:size]
        if not event_rows:
            return {"posts": [], "next_cursor": None}
        post_ids = [int(item["post_id"]) for item in event_rows]
        placeholders = ", ".join("?" * len(post_ids))
        rows_by_id = {
            int(item["id"]): item
            for item in conn.execute(
                f"SELECT * FROM social_posts WHERE id IN ({placeholders})",
                tuple(post_ids),
            ).fetchall()
        }
        rows = [rows_by_id[pid] for pid in post_ids if pid in rows_by_id]
        repost_events = {
            int(item["post_id"]): (str(item["rep_actor"]), int(item["rep_at"]))
            for item in event_rows
            if item["rep_actor"] is not None
        }
        posts = self._posts_json(
            conn,
            rows,
            viewer,
            steam_avatars,
            repost_events=repost_events,
            admin_accounts=admin_accounts,
        )
        next_cursor = None
        if more and event_rows:
            last = event_rows[-1]
            next_cursor = encode_before(float(last["at"]), int(last["sort_key"]))
        return {"posts": posts, "next_cursor": next_cursor}

    def feed(
        self,
        tab: str,
        viewer: tuple[str, bool],
        *,
        cursor: str | None = None,
        limit: int = FEED_PAGE_SIZE,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Página de feed: `following`, `recent` o `foryou` («Para ti»)."""
        if tab not in ("following", "recent", "foryou"):
            raise SocialValidationError("tab inválida (following, recent o foryou)")
        foryou_position = (
            self._parse_foryou_cursor(cursor) if tab == "foryou" else None
        )
        position = None if tab == "foryou" else self._parse_cursor(cursor)
        account = str(viewer[0])
        can_moderate = bool(viewer[1])
        size = max(1, int(limit))
        conn = audit.connect(self.db_path)
        try:
            if tab == "foryou":
                return self._foryou_feed(
                    conn,
                    viewer,
                    foryou_position,
                    size,
                    steam_avatars,
                    admin_accounts,
                )
            if tab == "recent":
                clauses = ["p.deleted_at IS NULL"]
                params: list[Any] = []
                if not can_moderate:
                    clauses.append("(p.hidden_at IS NULL OR p.author = ?)")
                    params.append(account)
                if position is not None:
                    at, post_id = position
                    clauses.append(
                        "(p.created_at < ? OR (p.created_at = ? AND p.id < ?))"
                    )
                    params.extend([at, at, post_id])
                rows = conn.execute(
                    "SELECT p.* FROM social_posts p WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
                    (*params, size + 1),
                ).fetchall()
                more = len(rows) > size
                rows = rows[:size]
                posts = self._posts_json(
                    conn,
                    rows,
                    viewer,
                    steam_avatars,
                    admin_accounts=admin_accounts,
                )
                next_cursor = None
                if more and rows:
                    last = rows[-1]
                    next_cursor = encode_before(
                        float(last["created_at"]), int(last["id"])
                    )
                return {"posts": posts, "next_cursor": next_cursor}
            if can_moderate:
                visibility_sql = "1 = 1"
                visibility_params: list[Any] = []
            else:
                visibility_sql = "p.hidden_at IS NULL OR p.author = ?"
                visibility_params = [account]
            return self._event_feed(
                conn,
                post_scope_sql=(
                    "p.author = ? OR p.author IN "
                    "(SELECT followee FROM social_follows WHERE follower = ?)"
                ),
                post_scope_params=[account, account],
                repost_scope_sql=(
                    "r.steam64 = ? OR r.steam64 IN "
                    "(SELECT followee FROM social_follows WHERE follower = ?)"
                ),
                repost_scope_params=[account, account],
                visibility_sql=visibility_sql,
                visibility_params=visibility_params,
                position=position,
                size=size,
                viewer=viewer,
                steam_avatars=steam_avatars,
                admin_accounts=admin_accounts,
            )
        finally:
            conn.close()

    def _foryou_feed(
        self,
        conn: Any,
        viewer: tuple[str, bool],
        position: tuple[str, int, int, int] | None,
        size: int,
        steam_avatars: dict[str, str] | None,
        admin_accounts: Iterable[str] | None,
    ) -> dict[str, Any]:
        """Página de «Para ti»: fijados, recomendados y anteriores (estable por `t0`)."""
        account = str(viewer[0])
        now = self._stamp()
        kind = "page"
        page_no = 0
        after: tuple[int, int] | None = None
        if position is None:
            t0 = now
        else:
            kind, raw_t0, first, second = position
            t0 = int(raw_t0)
            if t0 < 0 or t0 > now + FORYOU_CLOCK_SKEW_SECONDS:
                raise SocialValidationError("cursor inválido")
            if kind == "page":
                page_no = int(first)
            else:
                after = (int(first), int(second))
        pinned_cutoff = t0 - FORYOU_PINNED_WINDOW_SECONDS
        rec_cutoff = t0 - FORYOU_RECOMMENDED_WINDOW_SECONDS

        # 1. Fijados: posts de Nexo de los últimos 3 días que esta cuenta no
        # había visto. Si quien mira es Nexo, no hay fijados.
        pinned_ids: list[int] = []
        if account != OFFICIAL_ACCOUNT:
            for row in conn.execute(
                "SELECT p.id FROM social_posts p "
                "LEFT JOIN social_seen s ON s.steam64 = ? AND s.post_id = p.id "
                "WHERE p.author = ? AND p.created_at > ? AND p.created_at <= ? "
                "AND (p.deleted_at IS NULL OR p.deleted_at > ?) "
                "AND (p.hidden_at IS NULL OR p.hidden_at > ?) "
                "AND (s.seen_at IS NULL OR s.seen_at >= ?) "
                "ORDER BY p.created_at DESC, p.id DESC",
                (account, OFFICIAL_ACCOUNT, pinned_cutoff, t0, t0, t0, t0),
            ).fetchall():
                pinned_ids.append(int(row["id"]))
        pinned_exclusion_sql = ""
        pinned_exclusion_params: list[int] = []
        if pinned_ids:
            pinned_exclusion_sql = (
                " AND p.id NOT IN (" + ", ".join("?" * len(pinned_ids)) + ")"
            )
            pinned_exclusion_params = list(pinned_ids)

        def older_query(below: tuple[int, int], count: int) -> list[dict[str, Any]]:
            """Anteriores (keyset) estrictamente por debajo de `below`.

            Excluye propios, fijados (que no entran en anteriores) y lo borrado
            u oculto por su estado actual, en el propio SQL, sin desplazar nada.
            """
            at, post_id = below
            rows = conn.execute(
                "SELECT p.id, p.author, p.created_at FROM social_posts p "
                "WHERE (p.created_at < ? OR (p.created_at = ? AND p.id < ?)) "
                "AND p.author <> ? AND p.deleted_at IS NULL AND p.hidden_at IS NULL"
                + pinned_exclusion_sql
                + " ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
                (at, at, post_id, account, *pinned_exclusion_params, int(count)),
            ).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "author": str(row["author"]),
                    "created_at": int(row["created_at"]),
                }
                for row in rows
            ]

        older_exhausted = False
        older_buffer: list[dict[str, Any]] = []
        older_pos: tuple[int, int] = (0, 0)

        def older_take(count: int) -> list[dict[str, Any]]:
            """Hasta `count` anteriores en orden, avanzando la posición keyset."""
            nonlocal older_exhausted, older_pos
            taken: list[dict[str, Any]] = []
            while len(taken) < count and not older_exhausted:
                if not older_buffer:
                    need = count - len(taken)
                    batch = older_query(older_pos, need + 1)
                    if not batch:
                        older_exhausted = True
                        break
                    older_buffer.extend(batch)
                    older_pos = (batch[-1]["created_at"], batch[-1]["id"])
                    if len(batch) <= need:
                        older_exhausted = True
                take = min(count - len(taken), len(older_buffer))
                taken.extend(older_buffer[:take])
                del older_buffer[:take]
            return taken

        def older_has_more() -> bool:
            """¿Queda algún anterior por debajo de la posición actual?"""
            nonlocal older_exhausted, older_pos
            if older_buffer:
                return True
            if older_exhausted:
                return False
            batch = older_query(older_pos, 1)
            if not batch:
                older_exhausted = True
                return False
            older_buffer.extend(batch)
            older_pos = (batch[-1]["created_at"], batch[-1]["id"])
            return True

        def finish(
            page_entries: list[tuple[int, bool]], next_cursor: str | None
        ) -> dict[str, Any]:
            pinned_output_ids: set[int] = set()
            posts: list[dict[str, Any]] = []
            if page_entries:
                ids = [pid for pid, _ in page_entries]
                placeholders = ", ".join("?" * len(ids))
                rows_by_id = {
                    int(row["id"]): row
                    for row in conn.execute(
                        f"SELECT * FROM social_posts WHERE id IN ({placeholders})",
                        tuple(ids),
                    ).fetchall()
                }
                visible_rows = []
                for pid, is_pinned in page_entries:
                    row = rows_by_id.get(pid)
                    if (
                        row is None
                        or row["deleted_at"] is not None
                        or row["hidden_at"] is not None
                    ):
                        continue
                    visible_rows.append(row)
                    if is_pinned:
                        pinned_output_ids.add(pid)
                posts = self._posts_json(
                    conn,
                    visible_rows,
                    viewer,
                    steam_avatars,
                    admin_accounts=admin_accounts,
                )
                for post in posts:
                    post["pinned"] = int(post["id"]) in pinned_output_ids
                    post["reposted_by"] = None
                    post["reposted_at"] = None
                for pid in sorted(pinned_output_ids):
                    conn.execute(
                        "INSERT OR IGNORE INTO social_seen (steam64, post_id, seen_at) "
                        "VALUES (?, ?, ?)",
                        (account, pid, t0),
                    )
            # La limpieza mide los 30 días desde la hora actual, nunca desde `t0`.
            self._maybe_cleanup_seen(conn, now)
            conn.commit()
            return {"posts": posts, "next_cursor": next_cursor}

        # 2. Recomendados: preselección de los 1.000 más recientes de 7 días que
        # no sean fijados (se pide uno más para saber si llegó al tope).
        raw_rows = conn.execute(
            "SELECT p.id, p.author, p.created_at FROM social_posts p "
            "WHERE p.created_at > ? AND p.created_at <= ? "
            "AND p.author <> ? "
            "AND (p.deleted_at IS NULL OR p.deleted_at > ?) "
            "AND (p.hidden_at IS NULL OR p.hidden_at > ?)"
            + pinned_exclusion_sql
            + " ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
            (
                rec_cutoff,
                t0,
                account,
                t0,
                t0,
                *pinned_exclusion_params,
                FORYOU_CANDIDATE_LIMIT + 1,
            ),
        ).fetchall()
        capped = len(raw_rows) > FORYOU_CANDIDATE_LIMIT
        candidates = [
            {
                "id": int(row["id"]),
                "author": str(row["author"]),
                "created_at": int(row["created_at"]),
            }
            for row in raw_rows[:FORYOU_CANDIDATE_LIMIT]
        ]
        # Dónde empiezan los anteriores: si la preselección llegó al tope de
        # 1.000, justo debajo de su última fila; si no, en t0 − 7 días. Así
        # ningún post se queda fuera.
        older_start: tuple[int, int]
        if capped and candidates:
            older_start = (
                int(candidates[-1]["created_at"]),
                int(candidates[-1]["id"]),
            )
        else:
            older_start = (rec_cutoff, MAX_RECORD_ID)

        if kind == "after":
            # Cursor de anteriores: keyset directo, sin recalcular fijados ni
            # recomendados. Una posición por encima del comienzo de los
            # anteriores es un cursor manipulado.
            if after is None or after > older_start:
                raise SocialValidationError("cursor inválido")
            fetched = older_query(after, size + 1)
            page_entries = [(item["id"], False) for item in fetched[:size]]
            next_cursor: str | None = None
            if len(fetched) > size and page_entries:
                last = fetched[size - 1]
                next_cursor = encode_foryou_after_cursor(
                    t0, last["created_at"], last["id"]
                )
            return finish(page_entries, next_cursor)

        older_pos = older_start
        candidate_ids = [item["id"] for item in candidates]

        like_counts: dict[int, int] = {}
        repost_counts: dict[int, int] = {}
        comment_counts: dict[int, int] = {}
        tags_by_post: dict[int, set[str]] = {}
        if candidate_ids:
            for start in range(0, len(candidate_ids), 500):
                chunk = candidate_ids[start : start + 500]
                placeholders = ", ".join("?" * len(chunk))
                for row in conn.execute(
                    "SELECT post_id, COUNT(*) AS n FROM social_likes "
                    f"WHERE post_id IN ({placeholders}) AND created_at <= ? "
                    "GROUP BY post_id",
                    (*chunk, t0),
                ).fetchall():
                    like_counts[int(row["post_id"])] = int(row["n"])
                for row in conn.execute(
                    "SELECT post_id, COUNT(*) AS n FROM social_reposts "
                    f"WHERE post_id IN ({placeholders}) AND created_at <= ? "
                    "GROUP BY post_id",
                    (*chunk, t0),
                ).fetchall():
                    repost_counts[int(row["post_id"])] = int(row["n"])
                for row in conn.execute(
                    "SELECT post_id, COUNT(*) AS n FROM social_comments "
                    f"WHERE post_id IN ({placeholders}) AND created_at <= ? "
                    "AND (deleted_at IS NULL OR deleted_at > ?) "
                    "AND (hidden_at IS NULL OR hidden_at > ?) "
                    "GROUP BY post_id",
                    (*chunk, t0, t0, t0),
                ).fetchall():
                    comment_counts[int(row["post_id"])] = int(row["n"])
                for row in conn.execute(
                    f"SELECT post_id, tag FROM social_hashtags "
                    f"WHERE post_id IN ({placeholders})",
                    tuple(chunk),
                ).fetchall():
                    tags_by_post.setdefault(int(row["post_id"]), set()).add(
                        str(row["tag"])
                    )

        # Afinidad: etiquetas de los posts propios y de los posts que le gustan.
        viewer_tags: set[str] = set()
        affinity_cutoff = t0 - FORYOU_AFFINITY_WINDOW_SECONDS
        for row in conn.execute(
            "SELECT DISTINCT h.tag FROM social_hashtags h "
            "JOIN social_posts p ON p.id = h.post_id "
            "WHERE p.author = ? AND p.created_at > ? AND p.created_at <= ?",
            (account, affinity_cutoff, t0),
        ).fetchall():
            viewer_tags.add(str(row["tag"]))
        for row in conn.execute(
            "SELECT DISTINCT h.tag FROM social_likes l "
            "JOIN social_hashtags h ON h.post_id = l.post_id "
            "WHERE l.steam64 = ? AND l.created_at > ? AND l.created_at <= ?",
            (account, affinity_cutoff, t0),
        ).fetchall():
            viewer_tags.add(str(row["tag"]))

        scored: list[tuple[float, int, int, dict[str, Any]]] = []
        for item in candidates:
            pid = item["id"]
            likes = like_counts.get(pid, 0)
            reposts = repost_counts.get(pid, 0)
            comments = comment_counts.get(pid, 0)
            hours = (t0 - item["created_at"]) / 3600.0
            post_tags = tags_by_post.get(pid) or set()
            if post_tags and viewer_tags:
                affinity = len(post_tags & viewer_tags) / len(post_tags)
            else:
                affinity = 0.0
            base = (likes + 2 * reposts + 1.5 * comments + 1) / ((hours + 2.0) ** 1.5)
            scored.append(
                (base * (1.0 + affinity), item["created_at"], pid, item)
            )
        scored.sort(key=lambda entry: (-entry[0], -entry[1], -entry[2]))
        recommended = [entry[3] for entry in scored]

        # 4. Simulación de páginas mientras duran fijados y recomendados: cada
        # página respeta el tope por autor mientras haya otros autores para
        # llenarla, se completa con los aplazados en su orden y solo entonces
        # pasa a los anteriores, ya por keyset.
        pinned_pos = 0
        rec_remaining = list(recommended)
        page_entries: list[tuple[int, bool]] = []
        next_cursor: str | None = None
        for current_page in range(page_no + 1):
            entries: list[tuple[int, bool]] = []
            while len(entries) < size and pinned_pos < len(pinned_ids):
                entries.append((pinned_ids[pinned_pos], True))
                pinned_pos += 1
            if len(entries) < size and rec_remaining:
                author_counts: dict[str, int] = {}
                deferred: list[dict[str, Any]] = []
                index = 0
                while index < len(rec_remaining) and len(entries) < size:
                    item = rec_remaining[index]
                    index += 1
                    author = item["author"]
                    if author_counts.get(author, 0) < FORYOU_MAX_PER_AUTHOR:
                        entries.append((item["id"], False))
                        author_counts[author] = author_counts.get(author, 0) + 1
                    else:
                        deferred.append(item)
                if len(entries) < size:
                    # No hay posts de otros autores para llenarla: se completa
                    # con los aplazados, en su orden, antes de los anteriores.
                    room = size - len(entries)
                    for item in deferred[:room]:
                        entries.append((item["id"], False))
                    rec_remaining = deferred[room:]
                else:
                    rec_remaining = deferred + rec_remaining[index:]
            used_older = 0
            last_older: dict[str, Any] | None = None
            if len(entries) < size and not rec_remaining:
                for item in older_take(size - len(entries)):
                    entries.append((item["id"], False))
                    last_older = item
                    used_older += 1
            if current_page < page_no:
                # Un número de página mayor que las páginas de fijados y
                # recomendados que existen es un cursor inválido.
                if (
                    used_older > 0
                    or len(entries) < size
                    or not (pinned_pos < len(pinned_ids) or rec_remaining)
                ):
                    raise SocialValidationError("cursor inválido")
                continue
            page_entries = entries
            if pinned_pos < len(pinned_ids) or rec_remaining:
                next_cursor = encode_foryou_page_cursor(t0, page_no + 1)
            elif used_older > 0 and last_older is not None:
                if older_has_more():
                    next_cursor = encode_foryou_after_cursor(
                        t0, last_older["created_at"], last_older["id"]
                    )
            elif entries and older_has_more():
                # La página acabó justo con el último recomendado: el cursor
                # de anteriores es el comienzo de los anteriores.
                next_cursor = encode_foryou_after_cursor(t0, *older_start)
        return finish(page_entries, next_cursor)

    def author_posts(
        self,
        author: str,
        viewer: tuple[str, bool],
        *,
        cursor: str | None = None,
        limit: int = FEED_PAGE_SIZE,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Posts y reposts visibles de un autor, del más nuevo al más viejo."""
        position = self._parse_cursor(cursor)
        account = str(viewer[0])
        can_moderate = bool(viewer[1])
        size = max(1, int(limit))
        if can_moderate or account == str(author):
            visibility_sql = "1 = 1"
            visibility_params: list[Any] = []
        else:
            visibility_sql = "p.hidden_at IS NULL"
            visibility_params = []
        conn = audit.connect(self.db_path)
        try:
            return self._event_feed(
                conn,
                post_scope_sql="p.author = ?",
                post_scope_params=[str(author)],
                repost_scope_sql="r.steam64 = ?",
                repost_scope_params=[str(author)],
                visibility_sql=visibility_sql,
                visibility_params=visibility_params,
                position=position,
                size=size,
                viewer=viewer,
                steam_avatars=steam_avatars,
                admin_accounts=admin_accounts,
            )
        finally:
            conn.close()

    # -- likes y follows --------------------------------------------------

    def set_like(
        self, post_id: int, account: str, liked: bool, at: float | None = None
    ) -> dict[str, Any] | None:
        """Da o quita like de forma idempotente y devuelve el contador actual."""
        rid = _record_id(post_id)
        if rid is None:
            return None
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            if liked:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO social_likes (post_id, steam64, created_at) "
                    "VALUES (?, ?, ?)",
                    (rid, str(account), stamp),
                )
                if cursor.rowcount == 1:
                    conn.execute(
                        "UPDATE social_posts SET like_count = like_count + 1 WHERE id = ?",
                        (rid,),
                    )
            else:
                cursor = conn.execute(
                    "DELETE FROM social_likes WHERE post_id = ? AND steam64 = ?",
                    (rid, str(account)),
                )
                if cursor.rowcount == 1:
                    conn.execute(
                        "UPDATE social_posts SET like_count = MAX(like_count - 1, 0) WHERE id = ?",
                        (rid,),
                    )
            row = conn.execute(
                "SELECT like_count FROM social_posts WHERE id = ?", (rid,)
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        if row is None:
            return None
        return {"liked": bool(liked), "like_count": int(row["like_count"])}

    def set_follow(
        self, follower: str, followee: str, following: bool, at: float | None = None
    ) -> dict[str, Any]:
        """Sigue o deja de seguir de forma idempotente; avisa al seguido."""
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            if following:
                conn.execute(
                    "INSERT OR IGNORE INTO social_follows (follower, followee, created_at) "
                    "VALUES (?, ?, ?)",
                    (str(follower), str(followee), stamp),
                )
                self._maybe_cleanup_alerts(conn, stamp)
                self._insert_alert(
                    conn,
                    steam64=str(followee),
                    kind="follow",
                    actor=str(follower),
                    post_id=None,
                    comment_id=None,
                    moment=stamp,
                )
            else:
                conn.execute(
                    "DELETE FROM social_follows WHERE follower = ? AND followee = ?",
                    (str(follower), str(followee)),
                )
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM social_follows WHERE followee = ?",
                (str(followee),),
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"following": bool(following), "followers": int(row["total"] or 0)}

    def set_repost(
        self, post_id: int, account: str, reposted: bool, at: float | None = None
    ) -> dict[str, Any] | None:
        """Comparte o deja de compartir sin cita; idempotente y con aviso."""
        rid = _record_id(post_id)
        if rid is None:
            return None
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            post = conn.execute(
                "SELECT id, author, deleted_at FROM social_posts WHERE id = ?",
                (rid,),
            ).fetchone()
            if post is None or post["deleted_at"] is not None:
                conn.rollback()
                return None
            changed = False
            if reposted:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO social_reposts "
                    "(post_id, steam64, created_at) VALUES (?, ?, ?)",
                    (rid, str(account), stamp),
                )
                changed = cursor.rowcount == 1
            else:
                cursor = conn.execute(
                    "DELETE FROM social_reposts WHERE post_id = ? AND steam64 = ?",
                    (rid, str(account)),
                )
                changed = cursor.rowcount == 1
            if changed:
                conn.execute(
                    "UPDATE social_posts SET repost_count = ("
                    "SELECT COUNT(*) FROM social_reposts WHERE post_id = ?"
                    ") WHERE id = ?",
                    (rid, rid),
                )
            if reposted:
                self._maybe_cleanup_alerts(conn, stamp)
                self._insert_alert(
                    conn,
                    steam64=str(post["author"]),
                    kind="repost",
                    actor=str(account),
                    post_id=rid,
                    comment_id=None,
                    moment=stamp,
                )
            row = conn.execute(
                "SELECT repost_count FROM social_posts WHERE id = ?", (rid,)
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        if row is None:
            return None
        return {"reposted": bool(reposted), "repost_count": int(row["repost_count"])}

    # -- comentarios ------------------------------------------------------

    @staticmethod
    def _visible_post_row(
        conn: Any, post_id: int, viewer: tuple[str, bool] | None
    ) -> Any:
        """Fila del post si `viewer` puede verlo (ni borrado ni oculto a sus ojos)."""
        row = conn.execute(
            "SELECT * FROM social_posts WHERE id = ?", (int(post_id),)
        ).fetchone()
        if row is None or row["deleted_at"] is not None:
            return None
        if row["hidden_at"] is not None:
            viewer_account = str(viewer[0]) if viewer is not None else None
            can_moderate = bool(viewer[1]) if viewer is not None else False
            if not can_moderate and viewer_account != str(row["author"]):
                return None
        return row

    @staticmethod
    def _comment_is_visible(row: Any, viewer: tuple[str, bool] | None) -> bool:
        if row["deleted_at"] is not None:
            return False
        if row["hidden_at"] is not None:
            viewer_account = str(viewer[0]) if viewer is not None else None
            can_moderate = bool(viewer[1]) if viewer is not None else False
            if not can_moderate and viewer_account != str(row["author"]):
                return False
        return True

    def _comments_json(
        self,
        conn: Any,
        rows: Sequence[Any],
        viewer: tuple[str, bool] | None,
        steam_avatars: dict[str, str] | None,
        admin_accounts: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        mentions_by_comment = {
            int(row["id"]): _stored_mentions(row["mentions"]) for row in rows
        }
        profile_ids = {str(row["author"]) for row in rows}
        profile_ids.update(
            mention["steam64"]
            for items in mentions_by_comment.values()
            for mention in items
        )
        profiles: dict[str, dict[str, Any]] = {}
        if profile_ids:
            sorted_ids = sorted(profile_ids)
            placeholders = ", ".join("?" * len(sorted_ids))
            for item in conn.execute(
                f"SELECT * FROM social_profiles WHERE steam64 IN ({placeholders})",
                tuple(sorted_ids),
            ).fetchall():
                profiles[str(item["steam64"])] = _profile_row(item)
        viewer_account = str(viewer[0]) if viewer is not None else None
        can_moderate = bool(viewer[1]) if viewer is not None else False
        out: list[dict[str, Any]] = []
        for row in rows:
            comment_id = int(row["id"])
            author = str(row["author"])
            out.append(
                {
                    "id": comment_id,
                    "post_id": int(row["post_id"]),
                    "author": _author_json(
                        profiles.get(author), author, steam_avatars, admin_accounts
                    ),
                    "body": str(row["body"] or ""),
                    "mentions": _mentions_json(
                        mentions_by_comment.get(comment_id, []), profiles
                    ),
                    "created_at": int(row["created_at"]),
                    "can_delete": bool(
                        can_moderate
                        or (viewer_account is not None and viewer_account == author)
                    ),
                    "can_moderate": can_moderate,
                    "hidden": row["hidden_at"] is not None,
                }
            )
        return out

    def list_comments(
        self,
        post_id: int,
        viewer: tuple[str, bool] | None,
        *,
        cursor: str | None = None,
        limit: int = COMMENT_PAGE_SIZE,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        """Comentarios visibles de un post, del más viejo al más nuevo.

        `None` si el post no existe o no lo ve quien mira.
        """
        rid = _record_id(post_id)
        if rid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            if self._visible_post_row(conn, rid, viewer) is None:
                return None
            position = self._parse_cursor(cursor)
            viewer_account = str(viewer[0]) if viewer is not None else None
            can_moderate = bool(viewer[1]) if viewer is not None else False
            clauses = ["c.post_id = ?", "c.deleted_at IS NULL"]
            params: list[Any] = [rid]
            if not can_moderate:
                if viewer_account is not None:
                    clauses.append("(c.hidden_at IS NULL OR c.author = ?)")
                    params.append(viewer_account)
                else:
                    clauses.append("c.hidden_at IS NULL")
            if position is not None:
                at, comment_id = position
                clauses.append(
                    "(c.created_at > ? OR (c.created_at = ? AND c.id > ?))"
                )
                params.extend([at, at, comment_id])
            size = max(1, int(limit))
            rows = conn.execute(
                "SELECT c.* FROM social_comments c WHERE "
                + " AND ".join(clauses)
                + " ORDER BY c.created_at ASC, c.id ASC LIMIT ?",
                (*params, size + 1),
            ).fetchall()
            more = len(rows) > size
            rows = rows[:size]
            comments = self._comments_json(
                conn, rows, viewer, steam_avatars, admin_accounts
            )
        finally:
            conn.close()
        next_cursor = None
        if more and rows:
            last = rows[-1]
            next_cursor = encode_before(
                float(last["created_at"]), int(last["id"])
            )
        return {"comments": comments, "next_cursor": next_cursor}

    def get_comment(
        self,
        comment_id: int,
        viewer: tuple[str, bool] | None,
        *,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        """Comentario visible para `viewer` (incluye la visibilidad del post)."""
        cid = _record_id(comment_id)
        if cid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM social_comments WHERE id = ?", (cid,)
            ).fetchone()
            if row is None:
                return None
            if self._visible_post_row(conn, int(row["post_id"]), viewer) is None:
                return None
            if not self._comment_is_visible(row, viewer):
                return None
            return self._comments_json(
                conn, [row], viewer, steam_avatars, admin_accounts
            )[0]
        finally:
            conn.close()

    def comment_row(self, comment_id: int) -> dict[str, Any] | None:
        """Fila mínima del comentario para autorizar escrituras."""
        cid = _record_id(comment_id)
        if cid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT c.id, c.post_id, c.author, c.created_at, c.hidden_at, "
                "c.hidden_by, c.deleted_at, p.deleted_at AS post_deleted_at, "
                "p.hidden_at AS post_hidden_at, p.author AS post_author "
                "FROM social_comments c "
                "LEFT JOIN social_posts p ON p.id = c.post_id WHERE c.id = ?",
                (cid,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "post_id": int(row["post_id"]),
            "author": str(row["author"]),
            "created_at": int(row["created_at"]),
            "hidden_at": (
                None if row["hidden_at"] is None else int(row["hidden_at"])
            ),
            "hidden_by": (
                None if row["hidden_by"] is None else str(row["hidden_by"])
            ),
            "deleted_at": (
                None if row["deleted_at"] is None else int(row["deleted_at"])
            ),
            "post_deleted_at": (
                None
                if row["post_deleted_at"] is None
                else int(row["post_deleted_at"])
            ),
            "post_hidden_at": (
                None
                if row["post_hidden_at"] is None
                else int(row["post_hidden_at"])
            ),
            "post_author": (
                None if row["post_author"] is None else str(row["post_author"])
            ),
        }

    def create_comment(
        self,
        post_id: int,
        author: str,
        *,
        body: Any,
        at: float | None = None,
        viewer: tuple[str, bool] | None = None,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        """Crea un comentario y avisa al autor del post y a las menciones."""
        rid = _record_id(post_id)
        if rid is None:
            return None
        clean_body = validate_comment_body(body)
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            post = conn.execute(
                "SELECT id, author, deleted_at FROM social_posts WHERE id = ?",
                (rid,),
            ).fetchone()
            if post is None or post["deleted_at"] is not None:
                conn.rollback()
                return None
            mentions = self._resolve_mentions(conn, clean_body)
            cursor = conn.execute(
                "INSERT INTO social_comments "
                "(post_id, author, body, mentions, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    rid,
                    str(author),
                    clean_body,
                    json.dumps(mentions) if mentions else None,
                    stamp,
                ),
            )
            comment_id = int(cursor.lastrowid or 0)
            self._refresh_comment_count(conn, rid)
            actor = str(author)
            post_author = str(post["author"])
            targets: list[tuple[str, str]] = []
            alerted: set[str] = {actor}
            if post_author != actor:
                alerted.add(post_author)
                targets.append((post_author, "comment"))
            for mention in mentions:
                target = mention["steam64"]
                if target in alerted:
                    continue
                alerted.add(target)
                targets.append((target, "mention"))
            if targets:
                self._maybe_cleanup_alerts(conn, stamp)
                for target, kind in targets:
                    self._insert_alert(
                        conn,
                        steam64=target,
                        kind=kind,
                        actor=actor,
                        post_id=rid,
                        comment_id=comment_id,
                        moment=stamp,
                    )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        look = viewer if viewer is not None else (str(author), False)
        return self.get_comment(
            comment_id,
            look,
            steam_avatars=steam_avatars,
            admin_accounts=admin_accounts,
        )

    def delete_comment(self, comment_id: int, at: float | None = None) -> bool:
        """Borrado lógico de un comentario; ajusta `comment_count`."""
        cid = _record_id(comment_id)
        if cid is None:
            return False
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT c.id, c.post_id FROM social_comments c "
                "JOIN social_posts p ON p.id = c.post_id "
                "WHERE c.id = ? AND c.deleted_at IS NULL "
                "AND p.deleted_at IS NULL",
                (cid,),
            ).fetchone()
            if row is None:
                conn.rollback()
                return False
            conn.execute(
                "UPDATE social_comments SET deleted_at = ? WHERE id = ?",
                (stamp, cid),
            )
            self._refresh_comment_count(conn, int(row["post_id"]))
            conn.commit()
            return True
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def set_comment_hidden(
        self,
        comment_id: int,
        moderator: str,
        hidden: bool,
        at: float | None = None,
    ) -> bool:
        """Oculta o vuelve a mostrar un comentario vivo; ajusta `comment_count`."""
        cid = _record_id(comment_id)
        if cid is None:
            return False
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT c.id, c.post_id FROM social_comments c "
                "JOIN social_posts p ON p.id = c.post_id "
                "WHERE c.id = ? AND c.deleted_at IS NULL "
                "AND p.deleted_at IS NULL",
                (cid,),
            ).fetchone()
            if row is None:
                conn.rollback()
                return False
            if hidden:
                conn.execute(
                    "UPDATE social_comments SET "
                    "hidden_by = CASE WHEN hidden_at IS NULL THEN ? ELSE hidden_by END, "
                    "hidden_at = COALESCE(hidden_at, ?) WHERE id = ?",
                    (str(moderator), stamp, cid),
                )
            else:
                conn.execute(
                    "UPDATE social_comments SET hidden_at = NULL, hidden_by = NULL "
                    "WHERE id = ?",
                    (cid,),
                )
            self._refresh_comment_count(conn, int(row["post_id"]))
            conn.commit()
            return True
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- hashtags ---------------------------------------------------------

    def tag_posts(
        self,
        tag: str,
        viewer: tuple[str, bool],
        *,
        cursor: str | None = None,
        limit: int = TAG_PAGE_SIZE,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Posts visibles con una etiqueta, del más nuevo al más viejo."""
        normalized = validate_tag(tag)
        position = self._parse_cursor(cursor)
        account = str(viewer[0])
        can_moderate = bool(viewer[1])
        clauses = ["h.tag = ?", "p.deleted_at IS NULL"]
        params: list[Any] = [normalized]
        if not can_moderate:
            clauses.append("(p.hidden_at IS NULL OR p.author = ?)")
            params.append(account)
        if position is not None:
            at, post_id = position
            clauses.append("(p.created_at < ? OR (p.created_at = ? AND p.id < ?))")
            params.extend([at, at, post_id])
        size = max(1, int(limit))
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT p.* FROM social_hashtags h "
                "JOIN social_posts p ON p.id = h.post_id WHERE "
                + " AND ".join(clauses)
                + " ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
                (*params, size + 1),
            ).fetchall()
            more = len(rows) > size
            rows = rows[:size]
            posts = self._posts_json(
                conn,
                rows,
                viewer,
                steam_avatars,
                admin_accounts=admin_accounts,
            )
        finally:
            conn.close()
        next_cursor = None
        if more and rows:
            last = rows[-1]
            next_cursor = encode_before(float(last["created_at"]), int(last["id"]))
        return {"tag": normalized, "posts": posts, "next_cursor": next_cursor}

    # -- avisos -----------------------------------------------------------

    @staticmethod
    def _alert_visibility(account: str, can_moderate: bool) -> tuple[str, list[Any]]:
        """Condición SQL: el aviso no apunta a post/comentario borrado u oculto."""
        moderator = 1 if can_moderate else 0
        clause = (
            "("
            "a.post_id IS NULL OR ("
            "p.id IS NOT NULL AND p.deleted_at IS NULL "
            "AND (p.hidden_at IS NULL OR p.author = ? OR ? = 1)"
            ")"
            ") AND ("
            "a.comment_id IS NULL OR ("
            "c.id IS NOT NULL AND c.deleted_at IS NULL "
            "AND (c.hidden_at IS NULL OR c.author = ? OR ? = 1)"
            ")"
            ")"
        )
        return clause, [account, moderator, account, moderator]

    def _unread_count(self, conn: Any, account: str, can_moderate: bool) -> int:
        clause, params = self._alert_visibility(account, can_moderate)
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM social_alerts a "
            "LEFT JOIN social_posts p ON p.id = a.post_id "
            "LEFT JOIN social_comments c ON c.id = a.comment_id "
            f"WHERE a.steam64 = ? AND a.read_at IS NULL AND {clause}",
            (account, *params),
        ).fetchone()
        return int(row["total"] or 0)

    def unread_alerts(self, viewer: tuple[str, bool]) -> int:
        """Número de avisos sin leer y visibles de quien mira."""
        account = str(viewer[0])
        can_moderate = bool(viewer[1])
        conn = audit.connect(self.db_path)
        try:
            return self._unread_count(conn, account, can_moderate)
        finally:
            conn.close()

    def alerts(
        self,
        viewer: tuple[str, bool],
        *,
        cursor: str | None = None,
        limit: int = ALERTS_PAGE_SIZE,
        steam_avatars: dict[str, str] | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Avisos visibles de quien mira, del más nuevo al más viejo."""
        account = str(viewer[0])
        can_moderate = bool(viewer[1])
        position = self._parse_cursor(cursor)
        clause, clause_params = self._alert_visibility(account, can_moderate)
        clauses = ["a.steam64 = ?", clause]
        params: list[Any] = [account, *clause_params]
        if position is not None:
            at, alert_id = position
            clauses.append(
                "(a.created_at < ? OR (a.created_at = ? AND a.id < ?))"
            )
            params.extend([at, at, alert_id])
        size = max(1, int(limit))
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT a.*, p.body AS post_body, c.body AS comment_body "
                "FROM social_alerts a "
                "LEFT JOIN social_posts p ON p.id = a.post_id "
                "LEFT JOIN social_comments c ON c.id = a.comment_id "
                "WHERE " + " AND ".join(clauses) + " "
                "ORDER BY a.created_at DESC, a.id DESC LIMIT ?",
                (*params, size + 1),
            ).fetchall()
            more = len(rows) > size
            rows = rows[:size]
            unread = self._unread_count(conn, account, can_moderate)
            actor_ids = sorted({str(row["actor"]) for row in rows})
            profiles: dict[str, dict[str, Any]] = {}
            if actor_ids:
                placeholders = ", ".join("?" * len(actor_ids))
                for item in conn.execute(
                    f"SELECT * FROM social_profiles WHERE steam64 IN ({placeholders})",
                    tuple(actor_ids),
                ).fetchall():
                    profiles[str(item["steam64"])] = _profile_row(item)
        finally:
            conn.close()
        items: list[dict[str, Any]] = []
        for row in rows:
            kind = str(row["kind"])
            if kind == "follow":
                excerpt = ""
            elif row["comment_id"] is not None:
                excerpt = _truncate_excerpt(str(row["comment_body"] or ""))
            else:
                excerpt = _truncate_excerpt(str(row["post_body"] or ""))
            actor = str(row["actor"])
            items.append(
                {
                    "id": int(row["id"]),
                    "kind": kind,
                    "actor": _author_json(
                        profiles.get(actor), actor, steam_avatars, admin_accounts
                    ),
                    "post_id": (
                        None if row["post_id"] is None else int(row["post_id"])
                    ),
                    "comment_id": (
                        None
                        if row["comment_id"] is None
                        else int(row["comment_id"])
                    ),
                    "excerpt": excerpt,
                    "created_at": int(row["created_at"]),
                    "read": row["read_at"] is not None,
                }
            )
        next_cursor = None
        if more and rows:
            last = rows[-1]
            next_cursor = encode_before(
                float(last["created_at"]), int(last["id"])
            )
        return {"items": items, "unread": unread, "next_cursor": next_cursor}

    def mark_alerts_read(
        self,
        viewer: tuple[str, bool],
        *,
        ids: Any = None,
        all_alerts: bool = False,
        at: float | None = None,
    ) -> int:
        """Marca avisos propios como leídos; devuelve los que quedan sin leer."""
        account = str(viewer[0])
        can_moderate = bool(viewer[1])
        stamp = self._stamp(at)
        clean_ids: list[int] = []
        if not all_alerts:
            if not isinstance(ids, list):
                raise SocialValidationError("ids debe ser una lista")
            for item in ids:
                if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                    raise SocialValidationError("ids inválidos")
                clean_ids.append(item)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            if all_alerts:
                conn.execute(
                    "UPDATE social_alerts SET read_at = ? "
                    "WHERE steam64 = ? AND read_at IS NULL",
                    (stamp, account),
                )
            elif clean_ids:
                placeholders = ", ".join("?" * len(clean_ids))
                conn.execute(
                    f"UPDATE social_alerts SET read_at = ? "
                    f"WHERE steam64 = ? AND read_at IS NULL "
                    f"AND id IN ({placeholders})",
                    (stamp, account, *clean_ids),
                )
            unread = self._unread_count(conn, account, can_moderate)
            conn.commit()
            return unread
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- autocompletado de menciones --------------------------------------

    def search_handles(
        self,
        q: Any,
        *,
        steam_avatars: dict[str, str] | None = None,
        limit: int = HANDLES_AUTOCOMPLETE_LIMIT,
        admin_accounts: Iterable[str] | None = None,
        dayz_names: dict[str, str] | None = None,
        steam_profiles: dict[str, dict[str, str]] | None = None,
    ) -> list[dict[str, Any]]:
        """Hasta 8: perfiles y jugadores sin perfil (orden por rangos, §2a).

        Los perfiles casan por handle o nombre visible; los jugadores sin
        perfil (`player_name_history`, `cftools_identities` y los nombres DayZ
        de las últimas fotos) casan por sus nombres con `_fold_name`. Todo el
        filtrado va en SQL con `LIKE` + `LIMIT`; los nombres visibles se
        resuelven en lote con la misma conexión.
        """
        if q is None:
            raw = ""
        elif not isinstance(q, str):
            raise SocialValidationError("q debe ser texto")
        else:
            raw = q.strip()
        if raw.startswith("@"):
            raw = raw[1:]
        if not raw:
            return []
        if len(raw) > MAX_HANDLE_QUERY_CHARS:
            raise SocialValidationError(
                f"q supera {MAX_HANDLE_QUERY_CHARS} caracteres"
            )
        total_limit = max(1, int(limit))
        raw_lower = raw.lower()
        raw_folded = raw.casefold()
        escaped = _escape_like(raw_lower)
        raw_prefix = escaped + "%"
        raw_contains = "%" + escaped + "%"
        fold_q = _query_fold(raw)
        if fold_q:
            fold_escaped = _escape_like(fold_q)
            fold_prefix = fold_escaped + "%"
            fold_contains = "%" + fold_escaped + "%"
        else:
            fold_prefix = ""
            fold_contains = ""
        dayz_clean: dict[str, str] = {}
        for steam64, name in (dayz_names or {}).items():
            key = str(steam64 or "").strip()
            text = str(name or "").strip()
            if key and text:
                dayz_clean.setdefault(key, text)
        steam_names: dict[str, str] = {}
        for steam64, profile in (steam_profiles or {}).items():
            key = str(steam64 or "").strip()
            if key:
                steam_names[key] = str(
                    (profile or {}).get("name") or ""
                ).strip()
        conn = audit.connect(self.db_path)
        try:
            conn.create_function(
                "sgpanel_fold_name", 1, _fold_name, deterministic=True
            )
            if fold_q:
                profile_rows = conn.execute(
                    "SELECT *, CASE "
                    "WHEN sgpanel_fold_name(handle) LIKE ? ESCAPE '!' THEN 0 "
                    "WHEN sgpanel_fold_name(display_name) LIKE ? ESCAPE '!' THEN 1 "
                    "ELSE 2 END AS match_rank FROM social_profiles "
                    "WHERE sgpanel_fold_name(handle) LIKE ? ESCAPE '!' "
                    "OR sgpanel_fold_name(display_name) LIKE ? ESCAPE '!' "
                    "ORDER BY match_rank ASC, "
                    "CASE WHEN sgpanel_fold_name(handle) LIKE ? ESCAPE '!' "
                    "THEN handle ELSE display_name END COLLATE NOCASE ASC, "
                    "handle COLLATE NOCASE ASC, steam64 ASC "
                    "LIMIT ?",
                    (
                        fold_prefix,
                        fold_prefix,
                        fold_contains,
                        fold_contains,
                        fold_prefix,
                        total_limit,
                    ),
                ).fetchall()
            else:
                profile_rows = conn.execute(
                    "SELECT *, CASE "
                    "WHEN handle LIKE ? ESCAPE '!' THEN 0 "
                    "WHEN display_name LIKE ? ESCAPE '!' THEN 1 "
                    "ELSE 2 END AS match_rank FROM social_profiles "
                    "WHERE handle LIKE ? ESCAPE '!' "
                    "OR display_name LIKE ? ESCAPE '!' "
                    "ORDER BY match_rank ASC, "
                    "CASE WHEN handle LIKE ? ESCAPE '!' "
                    "THEN handle ELSE display_name END COLLATE NOCASE ASC, "
                    "handle COLLATE NOCASE ASC, steam64 ASC "
                    "LIMIT ?",
                    (
                        raw_prefix,
                        raw_prefix,
                        raw_prefix,
                        raw_contains,
                        raw_prefix,
                        total_limit,
                    ),
                ).fetchall()
            matches: dict[str, list[tuple[str, bool]]] = {}
            try:
                if fold_q:
                    name_rows = conn.execute(
                        "SELECT steam64, name FROM player_name_history "
                        "WHERE source IN ('dayz', 'cftools') "
                        "AND sgpanel_fold_name(name) LIKE ? ESCAPE '!' "
                        "AND steam64 <> ? "
                        "AND steam64 NOT IN (SELECT steam64 FROM social_profiles) "
                        "ORDER BY CASE WHEN sgpanel_fold_name(name) LIKE ? ESCAPE '!' "
                        "THEN 0 ELSE 1 END ASC, "
                        "last_seen DESC, name COLLATE NOCASE ASC "
                        "LIMIT ?",
                        (
                            fold_contains,
                            OFFICIAL_ACCOUNT,
                            fold_prefix,
                            total_limit * 8,
                        ),
                    ).fetchall()
                else:
                    name_rows = conn.execute(
                        "SELECT steam64, name FROM player_name_history "
                        "WHERE source IN ('dayz', 'cftools') "
                        "AND LOWER(name) LIKE ? ESCAPE '!' "
                        "AND steam64 <> ? "
                        "AND steam64 NOT IN (SELECT steam64 FROM social_profiles) "
                        "ORDER BY CASE WHEN LOWER(name) LIKE ? ESCAPE '!' "
                        "THEN 0 ELSE 1 END ASC, "
                        "last_seen DESC, name COLLATE NOCASE ASC "
                        "LIMIT ?",
                        (
                            raw_contains,
                            OFFICIAL_ACCOUNT,
                            raw_prefix,
                            total_limit * 8,
                        ),
                    ).fetchall()
            except sqlite3.OperationalError:
                name_rows = []
            for row in name_rows:
                steam64 = str(row["steam64"] or "").strip()
                name = str(row["name"] or "").strip()
                if not steam64 or not name or steam64 == OFFICIAL_ACCOUNT:
                    continue
                if fold_q:
                    is_prefix = _fold_name(name).startswith(fold_q)
                else:
                    is_prefix = name.lower().startswith(raw_lower)
                matches.setdefault(steam64, []).append((name, is_prefix))
            try:
                if fold_q:
                    cftools_rows = conn.execute(
                        "SELECT steam64, name FROM cftools_identities "
                        "WHERE steam64 IS NOT NULL AND TRIM(steam64) <> '' "
                        "AND name IS NOT NULL AND TRIM(name) <> '' "
                        "AND sgpanel_fold_name(name) LIKE ? ESCAPE '!' "
                        "AND steam64 <> ? "
                        "AND steam64 NOT IN (SELECT steam64 FROM social_profiles) "
                        "ORDER BY fetched_at DESC, name COLLATE NOCASE ASC "
                        "LIMIT ?",
                        (
                            fold_contains,
                            OFFICIAL_ACCOUNT,
                            total_limit * 8,
                        ),
                    ).fetchall()
                else:
                    cftools_rows = conn.execute(
                        "SELECT steam64, name FROM cftools_identities "
                        "WHERE steam64 IS NOT NULL AND TRIM(steam64) <> '' "
                        "AND name IS NOT NULL AND TRIM(name) <> '' "
                        "AND LOWER(name) LIKE ? ESCAPE '!' "
                        "AND steam64 <> ? "
                        "AND steam64 NOT IN (SELECT steam64 FROM social_profiles) "
                        "ORDER BY fetched_at DESC, name COLLATE NOCASE ASC "
                        "LIMIT ?",
                        (
                            raw_contains,
                            OFFICIAL_ACCOUNT,
                            total_limit * 8,
                        ),
                    ).fetchall()
            except sqlite3.OperationalError:
                cftools_rows = []
            for row in cftools_rows:
                steam64 = str(row["steam64"] or "").strip()
                name = str(row["name"] or "").strip()
                if not steam64 or not name or steam64 == OFFICIAL_ACCOUNT:
                    continue
                if fold_q:
                    folded = _fold_name(name)
                    if fold_q not in folded:
                        continue
                    is_prefix = folded.startswith(fold_q)
                else:
                    low = name.lower()
                    if raw_lower not in low:
                        continue
                    is_prefix = low.startswith(raw_lower)
                matches.setdefault(steam64, []).append((name, is_prefix))
            dayz_hits: dict[str, tuple[str, bool]] = {}
            for steam64, name in dayz_clean.items():
                if steam64 == OFFICIAL_ACCOUNT:
                    continue
                if fold_q:
                    folded = _fold_name(name)
                    if fold_q not in folded:
                        continue
                    dayz_hits[steam64] = (name, folded.startswith(fold_q))
                else:
                    low = name.lower()
                    if raw_lower not in low:
                        continue
                    dayz_hits[steam64] = (name, low.startswith(raw_lower))
            if dayz_hits:
                keys = sorted(dayz_hits)
                placeholders = ", ".join("?" * len(keys))
                try:
                    existing = {
                        str(row["steam64"])
                        for row in conn.execute(
                            "SELECT steam64 FROM social_profiles "
                            f"WHERE steam64 IN ({placeholders})",
                            keys,
                        ).fetchall()
                    }
                except sqlite3.OperationalError:
                    existing = set()
                for steam64, (name, is_prefix) in dayz_hits.items():
                    if steam64 in existing:
                        continue
                    matches.setdefault(steam64, []).append((name, is_prefix))
            candidate_keys = sorted(matches)
            last_names: dict[str, str] = {}
            cftools_names: dict[str, str] = {}
            if candidate_keys:
                placeholders = ", ".join("?" * len(candidate_keys))
                try:
                    last_rows = conn.execute(
                        "SELECT steam64, name FROM player_name_history "
                        f"WHERE steam64 IN ({placeholders}) "
                        "AND source IN ('dayz', 'cftools') "
                        "ORDER BY steam64 ASC, last_seen DESC, name ASC",
                        candidate_keys,
                    ).fetchall()
                except sqlite3.OperationalError:
                    last_rows = []
                for row in last_rows:
                    key = str(row["steam64"])
                    if key not in last_names:
                        last_names[key] = str(row["name"] or "").strip()
                try:
                    cftools_name_rows = conn.execute(
                        "SELECT steam64, name FROM cftools_identities "
                        f"WHERE steam64 IN ({placeholders}) "
                        "AND name IS NOT NULL AND TRIM(name) <> '' "
                        "ORDER BY steam64 ASC, fetched_at DESC, name ASC",
                        candidate_keys,
                    ).fetchall()
                except sqlite3.OperationalError:
                    cftools_name_rows = []
                for row in cftools_name_rows:
                    key = str(row["steam64"])
                    if key not in cftools_names:
                        cftools_names[key] = str(row["name"] or "").strip()
        finally:
            conn.close()
        ranked: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        for row in profile_rows:
            profile = _profile_row(row)
            steam64 = profile["steam64"]
            author = _author_json(
                profile, steam64, steam_avatars, admin_accounts
            )
            item = {
                "handle": author["handle"],
                "display_name": author["display_name"],
                "avatar_url": author["avatar_url"],
                "steam_avatar_url": author["steam_avatar_url"],
                "official": author["official"],
                "admin": author["admin"],
                "has_profile": True,
            }
            handle_text = str(profile["handle"])
            display_text = str(profile["display_name"])
            if fold_q:
                handle_prefix = _fold_name(handle_text).startswith(fold_q)
                display_prefix = _fold_name(display_text).startswith(fold_q)
            else:
                handle_prefix = handle_text.lower().startswith(raw_lower)
                display_prefix = display_text.casefold().startswith(raw_folded)
            if handle_prefix:
                rank = 0
                sort_name = handle_text
            elif display_prefix:
                rank = 1
                sort_name = display_text
            else:
                rank = 2
                sort_name = display_text
            ranked.append(((rank, sort_name.casefold(), steam64), item))
        for steam64, entries in matches.items():
            matched_name = sorted(
                entries,
                key=lambda entry: (
                    0 if entry[1] else 1,
                    entry[0].casefold(),
                    entry[0],
                ),
            )[0][0]
            any_prefix = any(entry[1] for entry in entries)
            resolved = (
                last_names.get(steam64)
                or dayz_clean.get(steam64)
                or steam_names.get(steam64)
                or cftools_names.get(steam64)
                or ""
            )
            display_name = clean_default_display_name(resolved)
            author = _author_json(None, steam64, steam_avatars, admin_accounts)
            author["display_name"] = display_name
            author["has_profile"] = False
            if matched_name != display_name:
                author["matched_name"] = matched_name
            rank = 1 if any_prefix else 2
            ranked.append(
                ((rank, str(display_name).casefold(), steam64), author)
            )
        ranked.sort(key=lambda entry: entry[0])
        return [item for _, item in ranked[:total_limit]]

    # -- fotos ------------------------------------------------------------

    def get_media(
        self, media_id: int, viewer: tuple[str, bool] | None
    ) -> dict[str, Any] | None:
        """Bytes de una foto si `viewer` puede verla; si no, `None` (404).

        Las fotos de un post oculto o borrado solo las ven su autor y quien
        tenga `social.moderate`. Las fotos de perfil las ve cualquier sesión.
        """
        rid = _record_id(media_id)
        if rid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT id, owner, mime, bytes FROM social_media WHERE id = ?", (rid,)
            ).fetchone()
            if row is None:
                return None
            post = conn.execute(
                "SELECT p.author, p.hidden_at, p.deleted_at FROM social_post_media pm "
                "JOIN social_posts p ON p.id = pm.post_id "
                "WHERE pm.media_id = ? LIMIT 1",
                (rid,),
            ).fetchone()
        finally:
            conn.close()
        if post is not None and (
            post["hidden_at"] is not None or post["deleted_at"] is not None
        ):
            viewer_account = str(viewer[0]) if viewer is not None else None
            can_moderate = bool(viewer[1]) if viewer is not None else False
            is_author = viewer_account is not None and viewer_account == str(post["author"])
            if not (is_author or can_moderate):
                return None
        return {
            "id": int(row["id"]),
            "mime": str(row["mime"]),
            "data": bytes(row["bytes"]),
        }

    # -- denuncias y moderación -------------------------------------------

    def create_report(
        self,
        post_id: int,
        reporter: str,
        reason: Any,
        at: float | None = None,
        *,
        comment_id: int | None = None,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Abre una denuncia; una sola abierta por persona y objetivo.

        En las de comentario, `post_id` es el post del comentario y
        `comment_id` el comentario denunciado.
        """
        rid = _record_id(post_id)
        if rid is None:
            raise SocialValidationError("post no encontrado")
        cid: int | None = None
        if comment_id is not None:
            cid = _record_id(comment_id)
            if cid is None:
                raise SocialValidationError("comentario no encontrado")
        clean_reason = validate_report_reason(reason)
        stamp = self._stamp(at)
        duplicate_message = (
            "ya has denunciado este comentario"
            if cid is not None
            else "ya has denunciado este post"
        )
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT 1 FROM social_reports "
                "WHERE post_id = ? AND COALESCE(comment_id, 0) = ? "
                "AND reporter = ? AND resolved_at IS NULL",
                (rid, cid or 0, str(reporter)),
            ).fetchone()
            if existing is not None:
                raise ReportExists(duplicate_message)
            try:
                cursor = conn.execute(
                    "INSERT INTO social_reports "
                    "(post_id, comment_id, reporter, reason, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (rid, cid, str(reporter), clean_reason, stamp),
                )
            except sqlite3.IntegrityError:
                raise ReportExists(duplicate_message) from None
            report_id = int(cursor.lastrowid or 0)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get_report(report_id, admin_accounts=admin_accounts)

    def get_report(
        self, report_id: int, *, admin_accounts: Iterable[str] | None = None
    ) -> dict[str, Any]:
        rid = _record_id(report_id)
        if rid is None:
            raise SocialValidationError("denuncia no encontrada")
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                _REPORT_SELECT + " WHERE r.id = ?", (rid,)
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise SocialValidationError("denuncia no encontrada")
        return _report_json(row, admin_accounts)

    def report_row(
        self, report_id: int, *, admin_accounts: Iterable[str] | None = None
    ) -> dict[str, Any] | None:
        rid = _record_id(report_id)
        if rid is None:
            return None
        conn = audit.connect(self.db_path)
        try:
            row = conn.execute(
                _REPORT_SELECT + " WHERE r.id = ?", (rid,)
            ).fetchone()
        finally:
            conn.close()
        return _report_json(row, admin_accounts) if row is not None else None

    def list_reports(
        self, state: str = "open", *, admin_accounts: Iterable[str] | None = None
    ) -> list[dict[str, Any]]:
        """Denuncias abiertas o resueltas, de la más nueva a la más vieja."""
        if state not in ("open", "resolved"):
            raise SocialValidationError("state inválida (open o resolved)")
        clause = "WHERE r.resolved_at IS NULL" if state == "open" else "WHERE r.resolved_at IS NOT NULL"
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                _REPORT_SELECT + " " + clause + " ORDER BY r.created_at DESC, r.id DESC"
            ).fetchall()
        finally:
            conn.close()
        return [_report_json(row, admin_accounts) for row in rows]

    def resolve_report(
        self,
        report_id: int,
        resolver: str,
        resolution: Any,
        at: float | None = None,
        *,
        admin_accounts: Iterable[str] | None = None,
    ) -> dict[str, Any] | None:
        """Resuelve una denuncia abierta; `None` si no existe."""
        rid = _record_id(report_id)
        if rid is None:
            return None
        clean_resolution = validate_resolution(resolution)
        stamp = self._stamp(at)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, resolved_at FROM social_reports WHERE id = ?", (rid,)
            ).fetchone()
            if row is None:
                conn.rollback()
                return None
            if row["resolved_at"] is not None:
                raise ReportAlreadyResolved("la denuncia ya está resuelta")
            conn.execute(
                "UPDATE social_reports SET resolved_by = ?, resolved_at = ?, "
                "resolution = ? WHERE id = ? AND resolved_at IS NULL",
                (str(resolver), stamp, clean_resolution, rid),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.report_row(rid, admin_accounts=admin_accounts)

    def mute(
        self,
        steam64: str,
        hours: Any,
        reason: Any,
        at: float | None = None,
    ) -> dict[str, Any] | None:
        """Silencia una cuenta durante `hours`; `None` si no tiene perfil."""
        clean_hours = validate_hours(hours)
        validate_mute_reason(reason)
        moment = float(self._clock() if at is None else at)
        until = int(moment + clean_hours * 3600.0)
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "UPDATE social_profiles SET muted_until = ? WHERE steam64 = ?",
                (until, str(steam64)),
            )
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?", (str(steam64),)
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        if cursor.rowcount != 1 or row is None:
            return None
        return _profile_row(row)

    def unmute(self, steam64: str) -> dict[str, Any] | None:
        """Quita el silencio de una cuenta; `None` si no tiene perfil."""
        conn = audit.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "UPDATE social_profiles SET muted_until = NULL WHERE steam64 = ?",
                (str(steam64),),
            )
            row = conn.execute(
                "SELECT * FROM social_profiles WHERE steam64 = ?", (str(steam64),)
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        if cursor.rowcount != 1 or row is None:
            return None
        return _profile_row(row)
