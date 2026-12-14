"""Alerta anti stream sniping: coincidencia aproximada de nicks (PLAN-FINAL §4.B).

Cuando un jugador **conectado** del servidor tiene un nick (actual o pasado, de
Steam, DayZ o CFTools) que se parece al de una cuenta **presente en el chat** de
un canal seguido, se abre la incidencia `stream_sniping_suspect` (severidad
`warning`) en el servidor donde juega ese jugador.

**Es un indicio, no una prueba.** Solo pilla al sniper descuidado: quien mire sin
sesión iniciada o con otra cuenta es invisible. De ahí la severidad `warning`,
la lista de exclusión (bots y nombres comunes como «Survivor») y la clave diaria
con `reopen=False` (un admin que la cierra no la ve resucitar ese día).

Rendimiento (PLAN-FINAL §4.B): no es un producto cruzado. La igualdad
normalizada se acepta directamente (score 1.0); para el resto se filtran
candidatos por un índice invertido de bigramas contados **con multiplicidad**
(cota `(t - 0,5)(la+lb) - 1`, que ningún par que alcance el umbral incumple),
por ventana de longitudes (`2·min/(la+lb) >= t`) y por `quick_ratio` de
`SequenceMatcher`; solo los que pasan llegan a `ratio()`.
"""

from __future__ import annotations

import math
import sqlite3
from collections import Counter
from difflib import SequenceMatcher
from itertools import chain
from typing import Any, Callable, Iterable

from .. import audit, incidents
from ..config import Config
from .chatty import (
    ChattyStore,
    day_suffix,
    name_score,
    normalize_exact,
    normalize_loose,
)
from .config import ChattyConfig

#: Regla de la bandeja de incidencias.
RULE = "stream_sniping_suspect"

#: Etiqueta humana del origen del nick (va al título).
SOURCE_LABELS: dict[str, str] = {
    "steam_current": "nombre de Steam",
    "steam_past": "nombre anterior de Steam",
    "dayz": "nombre de DayZ",
    "cftools": "nombre de CFTools",
}

#: Tope de pares que se copian a la evidencia.
MAX_EVIDENCE_MATCHES = 10


class _Matcher:
    """Índice de bigramas sobre los nombres de los jugadores, reutilizable."""

    def __init__(self, threshold: float) -> None:
        self.threshold = float(threshold)
        self.entries: list[tuple[str, str, str, str]] = []  # steam64, norm, name, source
        self.index: dict[str, set[int]] = {}
        self.exact: dict[str, set[int]] = {}
        self.lengths: list[int] = []
        self.counters: list[dict[str, int]] = []
        self.bigram_counts: list[dict[str, int]] = []
        self.repeats: list[bool] = []
        # Bigramas mínimos por longitud del nombre (None = la ventana de
        # longitudes ya lo descarta), por longitud del needle. Solo dependen de
        # las dos longitudes, así que se calculan una vez y no por candidato.
        self._needs: dict[int, tuple[dict[int, int | None], int]] = {}

    def add(self, steam64: str, norm: str, name: str, source: str) -> None:
        if len(norm) < 2:
            return
        position = len(self.entries)
        self._needs.clear()
        self.entries.append((steam64, norm, name, source))
        self.lengths.append(len(norm))
        counter: dict[str, int] = {}
        for char in norm:
            counter[char] = counter.get(char, 0) + 1
        self.counters.append(counter)
        bigrams: dict[str, int] = {}
        for index in range(len(norm) - 1):
            bigram = norm[index : index + 2]
            bigrams[bigram] = bigrams.get(bigram, 0) + 1
        self.bigram_counts.append(bigrams)
        # ¿Algún bigrama repetido? Solo entonces el conteo con multiplicidad
        # puede superar al de bigramas distintos.
        self.repeats.append(len(bigrams) != len(norm) - 1)
        self.exact.setdefault(norm, set()).add(position)
        for bigram in bigrams:
            self.index.setdefault(bigram, set()).add(position)

    def _window_ok(self, left: int, right: int) -> bool:
        total = left + right
        if total <= 0:
            return False
        return 2.0 * min(left, right) / total >= self.threshold

    def _needs_for(self, left: int) -> tuple[dict[int, int | None], int]:
        """Bigramas comunes mínimos por longitud del nombre, para un needle de `left`.

        `None` si la ventana de longitudes descarta el par. Devuelve también el
        mínimo de los que no son `None` (prefiltro barato del bucle).
        """
        cached = self._needs.get(left)
        if cached is not None:
            return cached
        needs: dict[int, int | None] = {}
        for right in set(self.lengths):
            if not self._window_ok(left, right):
                needs[right] = None
            else:
                needs[right] = max(1, math.floor((self.threshold - 0.5) * (left + right) - 1))
        valid = [need for need in needs.values() if need is not None]
        result = (needs, min(valid) if valid else 0)
        self._needs[left] = result
        return result

    def _quick_bound(self, needle: str, needle_counter: dict[str, int], position: int) -> float:
        """Cota superior del ratio por multiconjunto de caracteres (`quick_ratio`).

        Es la misma cota que usa `SequenceMatcher.quick_ratio` pero sin construir
        el objeto: en un ciclo con 20 000 presentes eso ahorra decenas de miles
        de `__chain_b`.
        """
        other = self.counters[position]
        common = 0
        small, big = (needle_counter, other) if len(needle_counter) <= len(other) else (other, needle_counter)
        for char, count in small.items():
            found = big.get(char, 0)
            common += count if count < found else found
        return 2.0 * common / (len(needle) + self.lengths[position])

    def best(self, needle: str) -> list[tuple[float, tuple[str, str, str, str]]]:
        """Candidatos que llegan al umbral, con su puntuación (mejor primero).

        Orden: primero la **igualdad normalizada** (score 1.0, sin prefiltro),
        después los candidatos del índice de bigramas con estos filtros, de más
        barato a más caro: bigramas comunes con multiplicidad, ventana de
        longitudes, cota de `quick_ratio` y por último `ratio()`.

        La cota de bigramas es demostrable: si `ratio >= t` con `M` caracteres
        casados y `B` bloques, los bigramas comunes son `M - B`, y como los
        bloques no son adyacentes (`la + lb - 2M >= 2(B - 1)`), queda
        `M - B >= (t - 0,5)(la + lb) - 1`. Se cuenta **con multiplicidad**
        (un nick repetitivo como `lalalalala` comparte 9 bigramas aunque solo
        tenga 2 distintos) para que ningún par que alcance el umbral se caiga.
        """
        if len(needle) < 2:
            return []
        needle_counter: dict[str, int] = {}
        for char in needle:
            needle_counter[char] = needle_counter.get(char, 0) + 1
        needle_bigrams: dict[str, int] = {}
        for index in range(len(needle) - 1):
            bigram = needle[index : index + 2]
            needle_bigrams[bigram] = needle_bigrams.get(bigram, 0) + 1
        # Bigramas distintos compartidos por posición (el recuento va en C).
        shared = Counter(chain.from_iterable(self.index.get(bigram, ()) for bigram in needle_bigrams))
        scored: list[tuple[float, tuple[str, str, str, str]]] = []
        exact_positions = self.exact.get(needle, set())
        for position in exact_positions:
            scored.append((1.0, self.entries[position]))
        # Con un needle sin bigramas repetidos el conteo con multiplicidad es
        # igual al de bigramas distintos: no hace falta calcularlo.
        needle_repeats = len(needle_bigrams) != len(needle) - 1
        left = len(needle)
        needs, min_need = self._needs_for(left)
        lengths = self.lengths
        if needle_repeats:
            # Un candidato que también repite bigramas puede llegar con
            # multiplicidad aunque los distintos no lleguen: no se prefiltra.
            candidates: Iterable[tuple[int, int]] = shared.items()
        else:
            candidates = [item for item in shared.items() if item[1] >= min_need]
        for position, shared_count in candidates:
            need = needs[lengths[position]]
            if need is None:  # la ventana de longitudes ya lo descarta
                continue
            if position in exact_positions:
                continue
            entry = self.entries[position]
            other = entry[1]
            if shared_count < need:
                # Los bigramas distintos no llegan; con multiplicidad sí puede
                # (nombres repetitivos como `lalalalala`), pero solo si ambos
                # lados repiten bigramas.
                if not (needle_repeats and self.repeats[position]):
                    continue
                common = 0
                for bigram, count in needle_bigrams.items():
                    found = self.bigram_counts[position].get(bigram, 0)
                    if found:
                        common += count if count < found else found
                if common < need:
                    continue
            if self._quick_bound(needle, needle_counter, position) < self.threshold:
                continue
            score = SequenceMatcher(None, needle, other, autojunk=False).ratio()
            if score >= self.threshold:
                scored.append((float(score), entry))
        scored.sort(key=lambda item: (-item[0], item[1][0]))
        return scored


def viewer_names(viewer: dict[str, Any]) -> list[str]:
    """Los nombres normalizados de una cuenta presente (login y display)."""
    login = str(viewer.get("user_login") or "")
    display = str(viewer.get("user_name") or "")
    out: list[str] = []
    norm = normalize_loose(login)
    if norm:
        out.append(norm)
    # El display casi siempre repite el login: no se normaliza dos veces.
    if display and display.casefold() != login.casefold():
        other = normalize_loose(display)
        if other and other not in out:
            out.append(other)
    return out


def build_matcher(
    player_names: dict[str, list[tuple[str, str, str]]],
    *,
    threshold: float,
    min_name_length: int,
    ignore_names: Iterable[str] = (),
) -> _Matcher:
    """Índice de los nombres de los jugadores (se reutiliza en todos los canales)."""
    ignored = {normalize_loose(item) for item in ignore_names if str(item).strip()}
    matcher = _Matcher(threshold)
    for steam64, names in player_names.items():
        for norm, name, source in names:
            if len(norm) < max(1, int(min_name_length)):
                continue
            if norm in ignored:
                continue
            matcher.add(str(steam64), norm, name, source)
    return matcher


def find_matches(
    player_names: dict[str, list[tuple[str, str, str]]],
    viewers: Iterable[dict[str, Any]],
    *,
    threshold: float,
    min_name_length: int,
    ignore_names: Iterable[str] = (),
    matcher: _Matcher | None = None,
) -> list[dict[str, Any]]:
    """Coincidencias aproximadas entre jugadores y presentes de un canal.

    `player_names`: `steam64 -> [(norm, name, source)]`. Devuelve una entrada por
    `(steam64, viewer_login)` con la mejor puntuación y hasta
    `MAX_EVIDENCE_MATCHES` pares de nombre. `matcher` permite reutilizar el índice
    entre canales con los mismos jugadores (lo hace `evaluate_alert`).
    """
    if matcher is None:
        matcher = build_matcher(
            player_names,
            threshold=threshold,
            min_name_length=min_name_length,
            ignore_names=ignore_names,
        )
    if not matcher.entries:
        return []
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for viewer in viewers:
        login = str(viewer.get("user_login") or "").strip().lower()
        if not login:
            continue
        for needle in viewer_names(viewer):
            if len(needle) < max(1, int(min_name_length)):
                continue
            for score, entry in matcher.best(needle):
                steam64, _norm, name, source = entry
                key = (steam64, login)
                current = found.get(key)
                pair = {"player_name": name, "name_source": source, "score": score, "name_norm": _norm}
                if current is None or score > float(current["score"]):
                    found[key] = {
                        "steam64": steam64,
                        "viewer_login": login,
                        "viewer_name": str(viewer.get("user_name") or ""),
                        "viewer_since": float(viewer.get("first_seen") or 0.0),
                        "player_name": name,
                        "name_source": source,
                        "score": float(score),
                        "matches": [pair],
                    }
                elif all(
                    item["player_name"] != name or item["name_source"] != source
                    for item in current["matches"]
                ):
                    if len(current["matches"]) < MAX_EVIDENCE_MATCHES:
                        current["matches"].append(pair)
    return list(found.values())


def build_player_names(
    store: ChattyStore,
    steam64s: Iterable[str],
    *,
    steam_profiles: dict[str, dict[str, str]] | None = None,
    dayz: dict[str, str] | None = None,
) -> dict[str, list[tuple[str, str, str]]]:
    """Los cuatro orígenes del plan, normalizados, por jugador.

    `steam_current` (perfil de Steam, o el DayZ de la foto si no hay perfil),
    `steam_past` y `dayz` y `cftools` del histórico. Nunca se llama a la red.
    """
    ids = [str(item) for item in steam64s if str(item)]
    history = store.names_map(ids)
    profiles = steam_profiles or {}
    dayz_names = dayz or {}
    out: dict[str, list[tuple[str, str, str]]] = {}
    for steam64 in ids:
        seen: set[tuple[str, str]] = set()
        entries: list[tuple[str, str, str]] = []

        def add(name: str, source: str) -> None:
            cleaned = str(name or "").strip()
            if not cleaned:
                return
            norm = normalize_loose(cleaned)
            if not norm or (norm, source) in seen:
                return
            seen.add((norm, source))
            entries.append((norm, cleaned, source))

        profile_name = str((profiles.get(steam64) or {}).get("name") or "")
        add(profile_name, "steam_current")
        # El nombre de DayZ de la foto es su propio origen: es el que más se
        # repite entre plataformas (PLAN-BASE §0.2).
        add(str(dayz_names.get(steam64) or ""), "dayz")
        current_norm = normalize_exact(profile_name)
        for item in history.get(steam64, []):
            source = str(item.get("source") or "")
            if source == "steam":
                if normalize_exact(str(item.get("name") or "")) == current_norm:
                    continue
                add(str(item.get("name") or ""), "steam_past")
            elif source == "dayz":
                add(str(item.get("name") or ""), "dayz")
            elif source == "cftools":
                add(str(item.get("name") or ""), "cftools")
        if entries:
            out[steam64] = entries
    return out


def evidence_title(
    *, player_name: str, name_source: str, viewer_login: str, channel_login: str, score: float
) -> str:
    """Título de la incidencia: dice el parecido, nunca un Steam64 ajeno."""
    label = SOURCE_LABELS.get(str(name_source), "nombre")
    percent = int(round(float(score) * 100))
    if float(score) >= 0.999:
        similar = "es idéntico a"
    else:
        similar = f"es parecido al {percent} % a"
    return (
        f"Posible stream sniping: el {label} de {player_name} {similar} "
        f"«{viewer_login}», presente en el chat de {channel_login}"
    )


def evaluate_alert(
    cfg: Config,
    spec: ChattyConfig,
    store: ChattyStore,
    *,
    now: float,
    online: dict[str, str],
    central_store: Any = None,
    steam_profiles: dict[str, dict[str, str]] | None = None,
    dayz: dict[str, str] | None = None,
    live_of: Callable[[int], bool | None] | None = None,
    mode_of: Callable[[int], str] | None = None,
    close_after: float | None = None,
) -> dict[str, Any]:
    """Un ciclo de la regla. Devuelve el resumen (abiertas, tocadas, cerradas).

    `online` es `steam64 -> server_id` de los jugadores conectados; `live_of`
    dice si el canal está en directo (None = desconocido, no excluye). La
    incidencia se asocia al servidor donde juega el jugador con
    `central_store.set_incident_server` (`audit.create_incident` no escribe
    `server_id` y la bandeja filtra por él).
    """
    moment = float(now)
    window = float(
        spec.alert_close_after_seconds if close_after is None else close_after
    )
    ignore_viewers = {str(item).strip().lower() for item in spec.ignore_viewers}
    summary: dict[str, Any] = {
        "at": moment,
        "opened": 0,
        "updated": 0,
        "closed": 0,
        "matches": 0,
        "channels": 0,
    }
    keep: set[str] = set()
    pending_matches: list[dict[str, Any]] = []
    presence_by_channel: dict[int, list[dict[str, Any]]] = {}
    for row in store.open_presences():
        presence_by_channel.setdefault(int(row["channel_id"]), []).append(row)

    candidates = {
        str(steam64): str(server_id)
        for steam64, server_id in (online or {}).items()
        if str(steam64).strip()
    }
    # El índice de nicks se construye **una vez** por ciclo (200 jugadores × 4
    # nombres) y se reutiliza en todos los canales; el streamer se descarta
    # canal a canal, que es lo único que cambia.
    names = (
        build_player_names(store, candidates, steam_profiles=steam_profiles, dayz=dayz)
        if candidates
        else {}
    )
    matcher = build_matcher(
        names,
        threshold=float(spec.match_threshold),
        min_name_length=int(spec.min_name_length),
        ignore_names=spec.ignore_names,
    )

    for channel in store.enabled_channels_light():
        channel_id = int(channel["id"])
        if live_of is not None and live_of(channel_id) is False:
            continue
        viewers = [
            row
            for row in presence_by_channel.get(channel_id, [])
            if str(row["user_login"]) != str(channel["login"])
            and str(row["user_login"]) not in ignore_viewers
        ]
        if not viewers:
            continue
        players = {
            steam64: server_id
            for steam64, server_id in candidates.items()
            if steam64 != str(channel["streamer_steam64"])
        }
        if not players:
            continue
        found = [
            match
            for match in find_matches(
                names,
                viewers,
                threshold=float(spec.match_threshold),
                min_name_length=int(spec.min_name_length),
                ignore_names=spec.ignore_names,
                matcher=matcher,
            )
            if match["steam64"] in players
        ]
        if not found:
            continue
        summary["channels"] += 1
        # Un aviso por jugador, canal y día: si varias cuentas presentes se
        # parecen a sus nicks, se agregan en la misma incidencia (la clave del
        # plan no lleva al espectador); la mejor coincidencia manda en el título.
        grouped: dict[str, list[dict[str, Any]]] = {}
        for match in found:
            grouped.setdefault(str(match["steam64"]), []).append(match)
        for steam64, group in grouped.items():
            server_id = players.get(steam64, "")
            key = incidents.entity_key(
                "player", steam64, suffix=f"{channel['login']}:{day_suffix(moment)}"
            )
            keep.add(key)
            summary["matches"] += len(group)
            best = max(group, key=lambda item: float(item["score"]))
            mode = "irc" if mode_of is None else str(mode_of(channel_id) or "irc")
            evidence = {
                "channel": str(channel["login"]),
                "viewer_login": str(best["viewer_login"]),
                "viewer_name": str(best.get("viewer_name") or ""),
                "viewer_since": best["viewer_since"],
                "presence_mode": mode,
                "live": None if live_of is None else live_of(channel_id),
                "player_name": str(best["player_name"]),
                "name_source": str(best["name_source"]),
                "match_rule": "approx",
                "score": float(best["score"]),
                "server_id": server_id,
                "matches": [
                    {
                        "viewer_login": str(item["viewer_login"]),
                        "player_name": str(item["player_name"]),
                        "name_source": str(item["name_source"]),
                        "score": float(item["score"]),
                    }
                    for item in sorted(group, key=lambda match: -float(match["score"]))[
                        :MAX_EVIDENCE_MATCHES
                    ]
                ],
            }
            title = evidence_title(
                player_name=str(best["player_name"]),
                name_source=str(best["name_source"]),
                viewer_login=str(best["viewer_login"]),
                channel_login=str(channel["login"]),
                score=float(best["score"]),
            )
            try:
                opened = incidents._open_or_touch_incident(  # noqa: SLF001 - pieza compartida
                    cfg.db_path,
                    rule=RULE,
                    kind="player",
                    key=key,
                    title=title,
                    evidence=evidence,
                    now=moment,
                    reopen=False,
                    first_event_at=float(best["viewer_since"] or moment),
                    last_event_at=moment,
                )
            except (sqlite3.Error, KeyError):
                continue
            summary["opened" if opened else "updated"] += 1
            if server_id and central_store is not None:
                central_store.set_incident_server(
                    key, server_id, accounts=[steam64], now=moment
                )
            active = audit.find_active_incident(cfg.db_path, RULE, key)
            for match in group:
                pending_matches.append(
                    {
                        "channel_id": channel_id,
                        "steam64": steam64,
                        "viewer_login": str(match["viewer_login"]),
                        "player_name": str(match["player_name"]),
                        "name_source": str(match["name_source"]),
                        "score": float(match["score"]),
                        "at": moment,
                        "server_id": server_id,
                        "incident_id": None if active is None else int(active["id"]),
                    }
                )

    if pending_matches:
        # Una sola transacción para todas las coincidencias del ciclo.
        store.upsert_matches(pending_matches)

    # Cierre automático: la condición lleva `close_after` segundos sin cumplirse.
    for incident in audit.active_incidents(cfg.db_path, RULE):
        key = str(incident["entity_key"])
        if key in keep:
            continue
        last = incident.get("last_event_at") or incident.get("updated_at") or incident.get("opened_at")
        try:
            last_at = float(last)
        except (TypeError, ValueError):
            last_at = moment
        if moment - last_at < window:
            continue
        incidents._close_incident(  # noqa: SLF001 - misma pieza que las demás reglas
            cfg.db_path,
            incident,
            moment,
            note="el espectador ya no está o el jugador se desconectó",
        )
        summary["closed"] += 1
    return summary


def present_now(store: ChattyStore, viewer_login: str, channel_id: int | None = None) -> bool:
    """¿Esa cuenta tiene una presencia abierta (en ese canal o en cualquiera)?"""
    for row in store.open_presence_rows(channel_id):
        if str(row["user_login"]) == str(viewer_login):
            return True
    return False
