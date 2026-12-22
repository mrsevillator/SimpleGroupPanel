"""Global map: positions, terrain, and loot tier layers.

Route policy (SPEC-V3 §7): `map.view`. The profile's personal map
does not use these routes (§8).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from ..deps import Principal, get_config, get_panel, require_perm
from ..loottiers import LootTiers
from ..sources import groups as groups_source
from ..sources import heartbeat, mapdata

router = APIRouter()


@router.get("/api/map")
async def api_map(request: Request, principal: Principal = Depends(require_perm("map.view"))):
    cfg = get_config(request)
    panel = get_panel(request)
    gstate = groups_source.read_server_groups(cfg)
    adm_state = panel.tailer.poll()
    # Use RCon for online status, with players.json as a fallback (BRIEF §2).
    online_guids = panel.online_guids()
    world = heartbeat.read_heartbeat(cfg.dayz.profile_dir).world
    data = mapdata.build_map(cfg, gstate, adm_state.latest, online_guids, world=world)
    data["loot_tiers"] = cfg.map.loot_tiers.public() if cfg.map.loot_tiers else None
    return JSONResponse(data)


@router.get("/api/map/image")
async def api_map_image(request: Request, principal: Principal = Depends(require_perm("map.view"))):
    cfg = get_config(request)
    target = mapdata.image_target(cfg)
    if target is None:
        raise HTTPException(404, "no hay imagen de mapa configurada")
    path, media_type = target
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise HTTPException(404, f"no se puede leer la imagen del mapa: {exc}") from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300"},
    )


def loot_tier_image(catalog: LootTiers | None, tier_id: str) -> Response:
    path = catalog.image(tier_id) if catalog else None
    if path is None:
        raise HTTPException(404, "no hay una capa de botín con ese id")
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise HTTPException(404, "no se puede leer la capa de botín") from exc
    return Response(content, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/api/map/loot-tiers/{tier_id}")
def api_map_loot_tier(
    tier_id: str, request: Request, principal: Principal = Depends(require_perm("map.view"))
) -> Response:
    return loot_tier_image(get_config(request).map.loot_tiers, tier_id)
