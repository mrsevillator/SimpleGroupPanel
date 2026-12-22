"""Datos de `/api/map` (SPEC V1.6 §2): banderas de grupos y jugadores del `.ADM`.

Transformación de ejes (la spec es explícita):

- `groups.json` `m_FlagPosition = [x, altura, z]` -> aquí `x, z`.
- `.ADM` `pos=<x, z, altura>` -> aquí `x, z` (la altura es el tercer valor).

`online` es `None` cuando no se puede saber (RCon caído o Steam64 desconocido);
el mapa nunca falla por RCon: como mucho pierde la columna `online`.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

from .. import identity
from ..config import Config
from ..sources.adm import AdmEvent, to_epoch, zone_for
from ..sources.groups import Group, GroupsState

# Extensiones de imagen admitidas -> Content-Type de `/api/map/image`.
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

#: Tamaño conocido de cada mundo, en metros de lado (BRIEF §3). El nombre es el
#: que escribe el latido de StorageLogger en `status.json` (`world`), sin
#: distinguir mayúsculas ni el prefijo de misión (`dayzOffline.chernarusplus`).
WORLD_SIZES: dict[str, int] = {
    "chernarusplus": 15360,
    "enoch": 12800,
    "namalsk": 12800,
    # Livonia es la misión de Enoch: mismo terreno, otro nombre de misión.
    "livonia": 12800,
    "the_moon": 10240,
    "themoon": 10240,
}

#: Tamaño con el que nació el panel (Chernarus): sin dato mejor, es el que se usa.
DEFAULT_WORLD_SIZE = 15360


def world_size_for(world: str) -> int | None:
    """Tamaño del mundo según la tabla, o `None` si no se conoce.

    Tolera `dayzOffline.<mundo>`, espacios y mayúsculas: el latido escribe el
    nombre tal cual se lo da el motor.
    """
    name = (world or "").strip().lower()
    if not name:
        return None
    name = name.rsplit(".", 1)[-1].strip()
    return WORLD_SIZES.get(name)


def resolve_world_size(cfg: Config, world: str = "") -> tuple[int, str]:
    """`(world_size, aviso)` con la prioridad del BRIEF §3.

    - Si el `panel.toml` fija `[map] world_size`, manda la config (sin aviso).
    - Si no, el del mundo que dice el latido, si está en `WORLD_SIZES`.
    - Si no está (o no hay latido), se queda `DEFAULT_WORLD_SIZE` y el aviso
      dice qué configurar. Sin mundo conocido no se inventa un nombre.
    """
    if cfg.map.world_size_set:
        return int(cfg.map.world_size), ""
    size = world_size_for(world)
    if size is not None:
        return size, ""
    name = (world or "").strip()
    if name:
        return DEFAULT_WORLD_SIZE, f"configura [map] world_size para el mundo {name}"
    return DEFAULT_WORLD_SIZE, ""


def image_target(cfg: Config) -> tuple[Path, str] | None:
    """(ruta, content-type) de la imagen configurada, o None si no se puede servir."""
    raw = cfg.map.image
    if raw is None:
        return None
    path = Path(raw)
    media_type = IMAGE_TYPES.get(path.suffix.lower())
    if media_type is None or not path.is_file():
        return None
    return path, media_type


def _coordinate(value: Any, world_size: float) -> float | None:
    """Coordenada dentro de `[0, world_size]` o None (NaN/inf también se descartan)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number > world_size:
        return None
    return number


def _number(value: Any) -> float | None:
    """Número finito de verdad (un booleano no es un número), o None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _world_size(health: Any, world_size: Any = None) -> float | None:
    """Tamaño del mundo: el explícito o, si no, `health.map.world_size`."""
    size = _number(world_size)
    if size is not None and size > 0:
        return size
    if isinstance(health, dict):
        map_health = health.get("map")
        if isinstance(map_health, dict):
            size = _number(map_health.get("world_size"))
            if size is not None and size > 0:
                return size
    return None


def _online_from_state(health: Any) -> bool:
    """¿La lista de conectados de la foto es fiable?

    `online_source` `slplayers`/`rcon` manda; un agente viejo sin la clave
    solo se fía si `rcon.ok` es `True`. `heartbeat`, vacía o rota: no.
    """
    if not isinstance(health, dict):
        return False
    source = health.get("online_source")
    if source in ("slplayers", "rcon"):
        return True
    if "online_source" in health:
        return False
    rcon = health.get("rcon")
    return isinstance(rcon, dict) and rcon.get("ok") is True


def live_position(player: Any, health: Any, world_size: float | None = None) -> list[float] | None:
    """`[x, z, altura]` del mod si es la posición en vivo de un conectado; si no, `None`."""
    try:
        if not isinstance(health, dict) or health.get("online_source") != "slplayers":
            return None
        if not isinstance(player, dict) or player.get("online") is not True:
            return None
        position = player.get("position")
        if not isinstance(position, list) or len(position) != 3:
            return None
        values: list[float] = []
        for item in position:
            number = _number(item)
            if number is None:
                return None
            values.append(number)
        last_event = player.get("last_event")
        last = last_event.get("position") if isinstance(last_event, dict) else None
        if position == last:
            return None
        x, altura, z = values
        if world_size is not None:
            size = _number(world_size)
            if size is None or not (0 <= x <= size and 0 <= z <= size):
                return None
        return [x, z, altura]
    except Exception:  # noqa: BLE001 - nunca lanza, le llegue lo que le llegue
        return None


def _guid_for(steam: str) -> str | None:
    try:
        return identity.steam64_to_guid(steam)
    except identity.IdentityError:
        return None


def _known_members(groups: list[Group]) -> dict[str, tuple[str, Group, Any]]:
    """UID DayZ -> (Steam64, grupo, miembro). La primera aparición gana."""
    known: dict[str, tuple[str, Group, Any]] = {}
    for group in groups:
        for member in group.members:
            try:
                uid = identity.steam64_to_uid(member.uid)
            except identity.IdentityError:
                continue
            known.setdefault(uid, (member.uid, group, member))
    return known


def build_map(
    cfg: Config,
    groups_state: GroupsState,
    latest: dict[str, AdmEvent],
    online_guids: set[str] | None,
    *,
    now: float | None = None,
    world: str = "",
) -> dict[str, Any]:
    """JSON de `/api/map`.

    `online_guids` = GUIDs BattlEye online (minúsculas); `None` significa que no
    se pudo preguntar a RCon y todo lo que dependa de ello queda en `null`.
    `world` es el del latido (`status.json`): sin `[map] world_size` en la
    config, el tamaño sale de `WORLD_SIZES` (BRIEF §3).
    """
    stamp = time.time() if now is None else now
    world_size = resolve_world_size(cfg, world)[0]
    # La hora de `AdmEvent.at` es hora de pared del `.ADM` (local del servidor):
    # se convierte con la zona configurada, igual que el resto del panel
    # (`sources/adm.py:to_epoch`). Antes se hacía `at.timestamp()` (zona de la
    # máquina) y `age_seconds` salía con el desfase del huso.
    zone = zone_for(cfg)
    groups = groups_state.groups if groups_state.readable else []
    online = {guid.lower() for guid in online_guids} if online_guids is not None else None

    flags: list[dict[str, Any]] = []
    for group in groups:
        position = group.flag_position
        if not position or len(position) < 3:
            continue
        x = _coordinate(position[0], world_size)
        z = _coordinate(position[2], world_size)  # [x, altura, z]
        if x is None or z is None:
            continue
        if online is None:
            online_members: int | None = None
        else:
            online_members = 0
            for member in group.members:
                guid = _guid_for(member.uid)
                if guid is not None and guid in online:
                    online_members += 1
        flags.append(
            {
                "group_id": group.id,
                "name": group.name,
                "tier": group.tier,
                "x": x,
                "z": z,
                "members": len(group.members),
                "online_members": online_members,
            }
        )

    known = _known_members(groups)
    players: list[dict[str, Any]] = []
    for uid, event in latest.items():
        position = event.position
        if not position or len(position) < 2:
            continue
        x = _coordinate(position[0], world_size)
        z = _coordinate(position[1], world_size)  # <x, z, altura>
        if x is None or z is None:
            continue
        steam, group, member = known.get(uid, (None, None, None))
        if online is None or steam is None:
            is_online: bool | None = None
        else:
            guid = _guid_for(steam)
            is_online = guid in online if guid is not None else None
        players.append(
            {
                "uid": uid,
                "steam64": steam,
                "name": event.name or (member.name if member is not None else ""),
                "x": x,
                "z": z,
                "event": event.kind,
                "age_seconds": round(max(0.0, stamp - to_epoch(event.at, zone)), 1),
                "online": is_online,
                "group_id": group.id if group is not None else None,
            }
        )
    players.sort(key=lambda item: ((item["name"] or "").lower(), item["uid"]))

    return {
        "ok": True,
        "world_size": world_size,
        "has_image": image_target(cfg) is not None,
        "flags": flags,
        "players": players,
    }


def _uid_for_steam(steam: str) -> str:
    """UID del motor a partir del Steam64; vacío si no se puede calcular."""
    if not steam:
        return ""
    try:
        return identity.steam64_to_uid(steam)
    except identity.IdentityError:
        return ""


def attach_live_positions(
    players: Any,
    health: Any,
    world_size: Any = None,
    *,
    fresh: bool = True,
) -> None:
    """Pone `live_position` (`[x, z, altura]` o `None`) en cada fila de `state.players`."""
    size = _world_size(health, world_size)
    for player in players if isinstance(players, list) else []:
        if isinstance(player, dict):
            player["live_position"] = live_position(player, health, size) if fresh else None


def merge_players(
    map_doc: Any,
    state: Any,
    *,
    now: float,
    received_at: float,
    fresh: bool = True,
) -> list[dict[str, Any]]:
    """Filas de `map.players` con la posición en vivo y la conexión del estado.

    `now - received_at` es lo que ha tardado en llegar la foto: se suma a la
    edad que traía cada fila y es la edad de las posiciones en vivo. Una foto
    vieja (`fresh=False`) conserva la última posición en vivo conocida, pero
    ya no la marca en vivo ni confirma conexiones.
    """
    doc: dict[str, Any] = map_doc if isinstance(map_doc, dict) else {}
    body: dict[str, Any] = state if isinstance(state, dict) else {}
    health = body.get("health")
    size = _world_size(health, doc.get("world_size"))
    try:
        offset = max(0.0, float(now) - float(received_at))
    except (TypeError, ValueError):
        offset = 0.0
    reliable = bool(fresh) and _online_from_state(health)
    age_live = round(offset, 1)

    rows: list[dict[str, Any]] = []
    by_uid: dict[str, int] = {}
    by_steam: dict[str, int] = {}

    def remember(index: int) -> None:
        row = rows[index]
        if row["uid"]:
            by_uid.setdefault(row["uid"], index)
        if row["steam64"]:
            by_steam.setdefault(row["steam64"], index)

    raw_rows = doc.get("players")
    for item in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(item, dict):
            continue
        uid = _text(item.get("uid"))
        steam = _text(item.get("steam64")) or None
        if not uid:
            uid = _uid_for_steam(steam or "")
        if not uid and not steam:
            continue
        x = _number(item.get("x"))
        z = _number(item.get("z"))
        if x is None or z is None:
            continue
        if size is not None and not (0 <= x <= size and 0 <= z <= size):
            continue
        if (uid and uid in by_uid) or (steam and steam in by_steam):
            continue
        age = _number(item.get("age_seconds"))
        name = item.get("name") if isinstance(item.get("name"), str) else ""
        event = item.get("event") if isinstance(item.get("event"), str) else None
        group = _text(item.get("group_id")) or None
        online = item.get("online") if isinstance(item.get("online"), bool) else None
        rows.append(
            {
                "uid": uid,
                "steam64": steam,
                "name": name,
                "x": x,
                "z": z,
                "event": event,
                "age_seconds": round(max(0.0, age or 0.0) + offset, 1),
                "online": online if reliable else None,
                "live": False,
                "group_id": group,
            }
        )
        remember(len(rows) - 1)

    matched: set[int] = set()
    raw_players = body.get("players")
    for item in raw_players if isinstance(raw_players, list) else []:
        if not isinstance(item, dict):
            continue
        uid = _text(item.get("uid"))
        steam = _text(item.get("steam64"))
        if not uid:
            uid = _uid_for_steam(steam)
        if not uid and not steam:
            continue
        live = live_position(item, health, size)
        index: int | None = None
        if uid and uid in by_uid:
            index = by_uid[uid]
        elif steam and steam in by_steam:
            index = by_steam[steam]
        if index is not None and index in matched:
            continue  # ya casa con otro conectado: no se duplica
        state_name = item.get("name") if isinstance(item.get("name"), str) else ""
        state_group = _text(item.get("group_id")) or None
        state_online = item.get("online") is True
        if index is not None:
            matched.add(index)
            row = rows[index]
            if not row["steam64"] and steam:
                row["steam64"] = steam
            if not row["uid"] and uid:
                row["uid"] = uid
            if not row["name"] and state_name:
                row["name"] = state_name
            if not row["group_id"] and state_group:
                row["group_id"] = state_group
            if uid:
                by_uid.setdefault(uid, index)
            if row["steam64"]:
                by_steam.setdefault(row["steam64"], index)
            if live is not None:
                row["x"], row["z"] = live[0], live[1]
                row["live"] = bool(fresh)
                row["age_seconds"] = age_live
                row["online"] = state_online if (fresh and reliable) else None
            else:
                row["online"] = state_online if reliable else None
            continue
        if live is None:
            continue
        rows.append(
            {
                "uid": uid,
                "steam64": steam or None,
                "name": state_name,
                "x": live[0],
                "z": live[1],
                "event": None,
                "age_seconds": age_live,
                "online": state_online if (fresh and reliable) else None,
                "live": bool(fresh),
                "group_id": state_group,
            }
        )
        matched.add(len(rows) - 1)
        remember(len(rows) - 1)

    rows.sort(key=lambda item: ((item["name"] or "").lower(), item["uid"]))
    return rows
