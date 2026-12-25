"""Ruta del mapa de calor de un servidor en el central."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from ..deps import Principal, require_perm
from ..turns import compute_in_turn
from .heat_view import DAYS, VIEWS, Ask
from .player_route import zone_of
from .routes import _server_or_404

router = APIRouter()


@router.get("/api/servers/{server_id}/heat")
async def api_heat(
    server_id: str,
    request: Request,
    view: str = "zones",
    days: int = 7,
    start: int = 0,
    end: int = 24,
    tz: str | None = None,
    compare: bool = False,
    bases: bool = False,
    frames: bool = False,
    principal: Principal = Depends(require_perm("map.view")),
) -> Response:
    """Una vista del mapa de calor con su lista y sus números. `start` y `end` son horas del reloj en `tz`: de 22 a 4 pasa por medianoche.

    `frames`: una respuesta como esa por cada hora del día, para reproducirlo.
    """
    server = _server_or_404(request, server_id)
    if view not in VIEWS:
        return _invalid(f"view debe ser {', '.join(VIEWS)}")
    if days not in DAYS:
        return _invalid("days debe ser 1, 7 o 30")
    if not (0 <= start <= 23 and 0 <= end <= 24) or start == end:
        return _invalid("start va de 0 a 23 y end de 0 a 24, y no pueden ser la misma hora")
    ask = Ask(view, days, zone_of(tz)[1], start, end, bases=bases, compare=compare and view != "paths")
    heat = request.app.state.central.heat
    bodies = []
    for part in ask.day() if frames else [ask]:  # Cada imagen es un turno: entre una y otra pasan los demás.
        body = await compute_in_turn(request, heat.answer, server.id, part)
        if body is None:
            return Response(status_code=499)
        bodies.append(body)
    return Response(b'{"frames":[%s]}' % b",".join(bodies) if frames else bodies[0], media_type="application/json")


def _invalid(message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message}, status_code=400)
