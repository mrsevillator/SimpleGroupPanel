"""Historial de los grupos del mod (regla del central, solo backend).

El mod solo escribe el estado actual de los grupos, así que el historial sale
de comparar cada foto buena con la anterior. Se guardan:

- `group_events`: un evento por cambio (alta, baja, miembro, líder, nombre,
  nivel y bandera).
- `group_baselines`: la última foto buena de los grupos de cada servidor.

Las tablas son aditivas: una versión anterior del panel arranca con ellas en la
BD y las ignora. El historial no caduca (ocupa muy poco).
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .. import audit

SCHEMA = """
CREATE TABLE IF NOT EXISTS group_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id   TEXT NOT NULL,
    group_id    TEXT NOT NULL,
    at          REAL NOT NULL,
    not_before  REAL,
    kind        TEXT NOT NULL,
    group_name  TEXT NOT NULL DEFAULT '',
    steam64     TEXT NOT NULL DEFAULT '',
    name        TEXT NOT NULL DEFAULT '',
    data        TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_group_events_server
    ON group_events(server_id, id);
CREATE INDEX IF NOT EXISTS idx_group_events_group
    ON group_events(server_id, group_id, id);

CREATE TABLE IF NOT EXISTS group_baselines (
    server_id TEXT PRIMARY KEY,
    at        REAL NOT NULL,
    saved_at  REAL NOT NULL,
    groups    TEXT NOT NULL DEFAULT '[]'
);
"""

#: Un cambio de una foto a la siguiente con más de este hueco lleva `not_before`.
NOT_BEFORE_GAP_SECONDS = 120.0
#: Antigüedad máxima para ampliar un evento de bandera en vez de crear otro.
FLAG_EXTEND_SECONDS = 600.0
#: Margen sobre el tiempo transcurrido para considerar que subieron la bandera.
FLAG_MARGIN_SECONDS = 600.0
#: Si no cambia nada, como mucho se refresca `at` en disco cada este tiempo.
BASELINE_DISK_SECONDS = 60.0

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_GROUP_ID_CHARS = 200


def init_db(db_path: str | Path) -> None:
    """Crea las tablas del historial (aditivas e idempotentes)."""
    audit.init_db(db_path)
    conn = audit.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def _iso(stamp: float | None) -> str | None:
    """ISO 8601 UTC con `Z` (el formato del contrato)."""
    if stamp is None:
        return None
    return dt.datetime.fromtimestamp(float(stamp), dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(raw: Any, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _member_entries(group: dict[str, Any]) -> list[dict[str, str]]:
    """Miembros del grupo como `{"steam64", "name"}`, en el orden de la foto."""
    members = group.get("members")
    if not isinstance(members, list):
        return []
    out: list[dict[str, str]] = []
    for member in members:
        if not isinstance(member, dict):
            continue
        steam64 = str(member.get("steam64") or "")
        if not steam64:
            continue
        out.append({"steam64": steam64, "name": str(member.get("name") or "")})
    return out


def _member_map(group: dict[str, Any]) -> dict[str, str]:
    return {entry["steam64"]: entry["name"] for entry in _member_entries(group)}


def _leader(group: dict[str, Any]) -> dict[str, str]:
    uid = str(group.get("leader_uid") or "")
    name = str(group.get("leader_name") or "")
    if not name:
        name = _member_map(group).get(uid, "")
    return {"steam64": uid, "name": name}


def _flag_epoch(group: dict[str, Any]) -> float | None:
    """`flag_expires_at` como epoch positivo, o `None` si es 0/null/raro."""
    value = group.get("flag_expires_at")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number > 0 else None


def _flag_iso(group: dict[str, Any]) -> str | None:
    value = _flag_epoch(group)
    return _iso(value) if value is not None else None


def _group_snapshot(group: dict[str, Any]) -> dict[str, Any]:
    return {
        "tier": group.get("tier"),
        "leader": _leader(group),
        "members": _member_entries(group),
        "flag_expires_at": _flag_iso(group),
    }


def _content_signature(groups: list[dict[str, Any]]) -> str:
    """Contenido de `groups` sin lo que cambia sin guardar el fichero.

    Se excluyen `members[].online` y `members_online`; el resto (incluido
    `deployed_count`) es lo que dice si el mod volvió a guardar.
    """
    cleaned: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        row = {key: value for key, value in group.items() if key != "members_online"}
        members = row.get("members")
        if isinstance(members, list):
            member_rows = [
                {key: value for key, value in member.items() if key != "online"}
                if isinstance(member, dict)
                else member
                for member in members
            ]
            row["members"] = sorted(
                member_rows,
                key=lambda item: str(item.get("steam64") or "")
                if isinstance(item, dict)
                else "",
            )
        cleaned.append(row)
    cleaned.sort(key=lambda item: str(item.get("id") or ""))
    return json.dumps(cleaned, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class HistoryStore:
    """Compara fotos de grupos y sirve su historial."""

    def __init__(self, db_path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.db_path = Path(db_path)
        self._clock = clock
        self._lock = threading.Lock()
        init_db(self.db_path)
        self._baselines: dict[str, dict[str, Any]] = self._load_baselines()

    # -- carga y persistencia de la última foto ---------------------------
    def _load_baselines(self) -> dict[str, dict[str, Any]]:
        conn = audit.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT server_id, at, saved_at, groups FROM group_baselines"
            ).fetchall()
        finally:
            conn.close()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            groups = _loads(row["groups"], [])
            out[str(row["server_id"])] = {
                "at": float(row["at"]),
                "saved_at": float(row["saved_at"]),
                "groups": [group for group in groups if isinstance(group, dict)],
                "last_disk_at": float(row["at"]),
            }
        return out

    def _save_baseline(
        self, conn: Any, server_id: str, at: float, saved_at: float, groups: list[dict[str, Any]]
    ) -> None:
        conn.execute(
            "INSERT INTO group_baselines (server_id, at, saved_at, groups) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(server_id) DO UPDATE SET at = excluded.at, "
            "saved_at = excluded.saved_at, groups = excluded.groups",
            (server_id, float(at), float(saved_at), _dumps(groups)),
        )

    # -- escritura --------------------------------------------------------
    def record(self, server_id: str, state: dict[str, Any], now: float) -> None:
        """Compara la foto con la anterior buena y guarda lo que cambió."""
        moment = float(now)
        if not isinstance(state, dict):
            return
        health = state.get("health")
        if not isinstance(health, dict):
            return
        groups_health = health.get("groups")
        if not isinstance(groups_health, dict) or groups_health.get("status") != "ok":
            return
        raw_groups = state.get("groups")
        current: list[dict[str, Any]] = []
        if isinstance(raw_groups, list):
            for row in raw_groups:
                if isinstance(row, dict) and str(row.get("id") or ""):
                    current.append(copy.deepcopy(row))

        server = str(server_id)
        with self._lock:
            previous = self._baselines.get(server)
            conn = audit.connect(self.db_path)
            try:
                if previous is None:
                    for group in current:
                        self._insert_event(
                            conn,
                            server,
                            group_id=str(group.get("id") or ""),
                            at=moment,
                            not_before=None,
                            kind="first_seen",
                            group_name=str(group.get("name") or ""),
                            steam64="",
                            name="",
                            data=_group_snapshot(group),
                        )
                    saved_at = moment
                    content_changed = True
                else:
                    prev_groups = previous["groups"]
                    prev_at = float(previous["at"])
                    prev_saved_at = float(previous["saved_at"])
                    not_before = prev_at if moment - prev_at > NOT_BEFORE_GAP_SECONDS else None
                    content_changed = _content_signature(prev_groups) != _content_signature(
                        current
                    )
                    self._diff_groups(
                        conn,
                        server,
                        prev_groups,
                        current,
                        now=moment,
                        not_before=not_before,
                        prev_saved_at=prev_saved_at,
                    )
                    saved_at = moment if content_changed else prev_saved_at
                conn.commit()
            finally:
                conn.close()

            should_write = (
                previous is None
                or content_changed
                or moment - float(previous["last_disk_at"]) >= BASELINE_DISK_SECONDS
            )
            last_disk_at = (
                float(previous["last_disk_at"]) if previous is not None else moment
            )
            self._baselines[server] = {
                "at": moment,
                "saved_at": saved_at,
                "groups": current,
                "last_disk_at": moment if should_write else last_disk_at,
            }
            if should_write:
                conn = audit.connect(self.db_path)
                try:
                    self._save_baseline(conn, server, moment, saved_at, current)
                    conn.commit()
                finally:
                    conn.close()

    def _insert_event(
        self,
        conn: Any,
        server_id: str,
        *,
        group_id: str,
        at: float,
        not_before: float | None,
        kind: str,
        group_name: str,
        steam64: str,
        name: str,
        data: dict[str, Any],
    ) -> None:
        conn.execute(
            "INSERT INTO group_events "
            "(server_id, group_id, at, not_before, kind, group_name, steam64, name, data) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                server_id,
                group_id,
                float(at),
                None if not_before is None else float(not_before),
                kind,
                group_name,
                steam64,
                name,
                _dumps(data),
            ),
        )

    def _diff_groups(
        self,
        conn: Any,
        server_id: str,
        previous: list[dict[str, Any]],
        current: list[dict[str, Any]],
        *,
        now: float,
        not_before: float | None,
        prev_saved_at: float,
    ) -> None:
        prev_by_id = {str(group.get("id") or ""): group for group in previous}
        cur_by_id = {str(group.get("id") or ""): group for group in current}

        def emit(
            group_id: str,
            kind: str,
            *,
            group_name: str,
            steam64: str = "",
            name: str = "",
            data: dict[str, Any] | None = None,
        ) -> None:
            self._insert_event(
                conn,
                server_id,
                group_id=group_id,
                at=now,
                not_before=not_before,
                kind=kind,
                group_name=group_name,
                steam64=steam64,
                name=name,
                data=data or {},
            )

        for group in current:
            group_id = str(group.get("id") or "")
            name_now = str(group.get("name") or "")
            before = prev_by_id.get(group_id)
            if before is None:
                leader = _leader(group)
                emit(
                    group_id,
                    "created",
                    group_name=name_now,
                    steam64=leader["steam64"],
                    name=leader["name"],
                    data=_group_snapshot(group),
                )
                continue

            prev_members = _member_map(before)
            cur_members = _member_map(group)
            for steam64, member_name in cur_members.items():
                if steam64 not in prev_members:
                    emit(
                        group_id,
                        "joined",
                        group_name=name_now,
                        steam64=steam64,
                        name=member_name,
                    )
            for steam64, member_name in prev_members.items():
                if steam64 not in cur_members:
                    emit(
                        group_id,
                        "left",
                        group_name=name_now,
                        steam64=steam64,
                        name=member_name,
                    )

            old_leader = _leader(before)
            new_leader = _leader(group)
            if new_leader["steam64"] != old_leader["steam64"]:
                emit(
                    group_id,
                    "leader",
                    group_name=name_now,
                    steam64=new_leader["steam64"],
                    name=new_leader["name"],
                    data={"from": old_leader},
                )

            old_name = str(before.get("name") or "")
            if old_name != name_now:
                emit(
                    group_id,
                    "renamed",
                    group_name=name_now,
                    data={"from": old_name, "to": name_now},
                )

            old_tier = before.get("tier")
            new_tier = group.get("tier")
            tier_changed = old_tier != new_tier
            if tier_changed:
                emit(
                    group_id,
                    "tier",
                    group_name=name_now,
                    data={"from": old_tier, "to": new_tier},
                )

            if not tier_changed:
                self._maybe_flag(
                    conn,
                    server_id,
                    group_id,
                    before,
                    group,
                    group_name=name_now,
                    now=now,
                    not_before=not_before,
                    prev_saved_at=prev_saved_at,
                    emit=emit,
                )

        for group in previous:
            group_id = str(group.get("id") or "")
            if group_id in cur_by_id:
                continue
            emit(
                group_id,
                "dissolved",
                group_name=str(group.get("name") or ""),
                data={
                    "tier": group.get("tier"),
                    "leader": _leader(group),
                    "members": _member_entries(group),
                },
            )

    def _maybe_flag(
        self,
        conn: Any,
        server_id: str,
        group_id: str,
        before: dict[str, Any],
        after: dict[str, Any],
        *,
        group_name: str,
        now: float,
        not_before: float | None,
        prev_saved_at: float,
        emit: Callable[..., None],
    ) -> None:
        old_flag = _flag_epoch(before)
        new_flag = _flag_epoch(after)
        if old_flag is None or new_flag is None or new_flag == old_flag:
            return
        delta = new_flag - old_flag
        elapsed = now - prev_saved_at
        if delta > elapsed + FLAG_MARGIN_SECONDS:
            kind = "flag_raised"
        elif delta < -FLAG_MARGIN_SECONDS:
            kind = "flag_lowered"
        else:
            return
        new_iso = _iso(new_flag)
        last = conn.execute(
            "SELECT id, kind, at, data FROM group_events "
            "WHERE server_id = ? AND group_id = ? ORDER BY id DESC LIMIT 1",
            (server_id, group_id),
        ).fetchone()
        if (
            last is not None
            and str(last["kind"]) == kind
            and now - float(last["at"]) < FLAG_EXTEND_SECONDS
        ):
            data = _loads(last["data"], {})
            data["to"] = new_iso
            conn.execute(
                "UPDATE group_events SET data = ? WHERE id = ?",
                (_dumps(data), int(last["id"])),
            )
            return
        emit(
            group_id,
            kind,
            group_name=group_name,
            data={"from": _iso(old_flag), "to": new_iso},
        )

    # -- lectura ----------------------------------------------------------
    def group_events(
        self,
        server_id: str,
        *,
        group_id: str | None = None,
        steam64: str | None = None,
        before: int | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """JSON de `GET /api/servers/{id}/group-history`."""
        size = max(1, min(int(limit), MAX_LIMIT))
        clauses = ["server_id = ?"]
        params: list[Any] = [str(server_id)]
        if group_id:
            clauses.append("group_id = ?")
            params.append(str(group_id))
        if steam64:
            # `data` también lleva nombres, y un nombre puede imitar un Steam64: solo cuenta el campo.
            clauses.append(
                "(steam64 = ? OR (instr(data, ?) > 0 AND EXISTS (SELECT 1 FROM "
                "json_tree(CASE WHEN json_valid(data) THEN data ELSE '{}' END) "
                "WHERE key = 'steam64' AND atom = ?)))"
            )
            params.extend([str(steam64), f'"{steam64}"', str(steam64)])
        if before is not None:
            clauses.append("id < ?")
            params.append(int(before))
        with self._lock:
            conn = audit.connect(self.db_path)
            try:
                first = conn.execute(
                    "SELECT at FROM group_events WHERE server_id = ? ORDER BY id ASC LIMIT 1",
                    (str(server_id),),
                ).fetchone()
                rows = conn.execute(
                    "SELECT id, at, not_before, kind, group_id, group_name, steam64, name, data "
                    f"FROM group_events WHERE {' AND '.join(clauses)} "
                    "ORDER BY id DESC LIMIT ?",
                    (*params, size + 1),
                ).fetchall()
            finally:
                conn.close()
        next_before: int | None = None
        if len(rows) > size:
            rows = rows[:size]
            next_before = int(rows[-1]["id"])
        items = [
            {
                "id": int(row["id"]),
                "at": _iso(row["at"]),
                "not_before": _iso(row["not_before"]) if row["not_before"] is not None else None,
                "kind": str(row["kind"]),
                "group_id": str(row["group_id"]),
                "group_name": str(row["group_name"]),
                "steam64": str(row["steam64"]),
                "name": str(row["name"]),
                "data": _loads(row["data"], {}),
            }
            for row in rows
        ]
        return {
            "server_id": str(server_id),
            "started_at": _iso(first["at"]) if first is not None else None,
            "items": items,
            "next_before": next_before,
        }
