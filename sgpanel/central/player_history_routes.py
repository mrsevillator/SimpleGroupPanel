"""Ruta de historia de un jugador en el central (sesiones, recorrido y eventos)."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from ..config import STEAM64_RE
from ..deps import Principal, require_perm
from ..turns import compute_in_turn
from .routes import _server_or_404

router = APIRouter()


def _invalid(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message}, status_code=400)


def _epoch(value: str | None, name: str) -> tuple[float | None, str | None]:
    if value is None or not value.strip():
        return None, None
    try:
        number = float(value.strip())
    except ValueError:
        return None, f"{name} debe ser un número en segundos"
    if not math.isfinite(number):
        return None, f"{name} debe ser un número finito"
    return number, None


@router.get("/api/servers/{server_id}/players/{steam64}/history")
async def api_player_history(
    server_id: str,
    steam64: str,
    request: Request,
    since: str | None = None,
    until: str | None = None,
    last: str | None = None,
    tz: str | None = None,
    fresh: bool = False,
    principal: Principal = Depends(require_perm("map.view")),
) -> Response:
    """Sesiones, recorrido y eventos de un jugador (horas en epoch, segundos). `fresh`: sin reutilizar lo ya calculado."""
    server = _server_or_404(request, server_id)
    if not STEAM64_RE.fullmatch(steam64):
        return _invalid("Steam64 inválido")
    since_value, error = _epoch(since, "since")
    if error:
        return _invalid(error)
    until_value, error = _epoch(until, "until")
    if error:
        return _invalid(error)
    last_value = last.strip() if isinstance(last, str) and last.strip() else None
    if last_value is not None and last_value not in ("session", "day", "run"):
        return _invalid("last debe ser session, day o run")
    if last_value is not None and (since_value is not None or until_value is not None):
        return _invalid("last no se puede mezclar con since ni until")
    if since_value is not None and until_value is not None and since_value > until_value:
        return _invalid("since no puede ser mayor que until")
    central = request.app.state.central

    def tell() -> JSONResponse:
        # También el JSON se escribe aquí: con un día entero no es poco.
        return JSONResponse(
            central.player_history.history(
                central,
                server.id,
                steam64,
                since=since_value,
                until=until_value,
                include_incidents=principal.has("incidents.view"),
                last=last_value,
                tz=tz,
                fresh=fresh,
            )
        )

    return await compute_in_turn(request, tell) or Response(status_code=499)
