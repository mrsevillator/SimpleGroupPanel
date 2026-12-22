"""Zonas de botín en el mapa: qué bloque sale según el catálogo y cuándo se sueltan las imágenes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .app_js import run

CATALOG = {
    "world_size": 15360,
    "tiers": [
        {"id": "tier1", "label": "Tier 1", "color": "#22c55e"},
        {"id": "bunker", "label": '<img src=x onerror="alert(1)">', "color": "#c084fc"},
    ],
}

BODY = """
  const seen = () => ({
    layers: [...lootTierLayers.keys()], hidden: $("#loot-tier-controls").hidden, html: $("#loot-tier-layers").innerHTML,
    note: $("#loot-tier-note").innerHTML, loaded: [...lootTierLayers.values()].filter((layer) => layer.bitmap).length,
  });
  const closed = [];
  const out = [];
  for (const [step, map] of data) {
    if (step === "load") lootTierLayers.get(map).bitmap = { close: () => closed.push(map) };
    else if (step === "server") server = { id: map };
    else syncLootTierLayers(map);
    out.push({ ...seen(), closed: [...closed] });
  }
  return out;
"""


def world(size: int = 15360, catalog: dict[str, Any] | None = CATALOG) -> dict[str, Any]:
    return {"world_size": size, "loot_tiers": catalog, "players": [], "flags": []}


def test_the_block_only_shows_with_a_catalog(tmp_path: Path) -> None:
    without, loading, with_catalog = run(tmp_path, BODY, [["map", world(catalog=None)], ["map", None], ["map", world()]])
    assert without["hidden"] and loading["hidden"] and not without["layers"]
    assert not with_catalog["hidden"] and with_catalog["layers"] == ["tier1", "bunker"] and with_catalog["note"] == ""
    assert "<img" not in with_catalog["html"] and "&lt;img" in with_catalog["html"]


def test_a_catalog_of_another_world_offers_nothing_and_says_why(tmp_path: Path) -> None:
    (out,) = run(tmp_path, BODY, [["map", world(12800)]])
    assert not out["hidden"] and out["layers"] == [] and "tamaño distinto" in out["note"]


def test_a_refresh_keeps_the_images_and_a_change_drops_them(tmp_path: Path) -> None:
    steps = run(
        tmp_path,
        BODY,
        [
            ["map", world()],
            ["load", "tier1"],
            ["map", world()],  # Un refresco igual.
            ["map", world(catalog=CATALOG | {"tiers": CATALOG["tiers"][:1]})],  # Otro catálogo.
            ["load", "tier1"],
            ["server", "nexo-2"],  # Otro servidor con el mismo mapa.
            ["map", world(catalog=CATALOG | {"tiers": CATALOG["tiers"][:1]})],
        ],
    )
    assert [step["loaded"] for step in steps] == [0, 1, 1, 0, 1, 1, 0]
    assert steps[2]["closed"] == [] and steps[3]["closed"] == ["tier1"] and steps[-1]["closed"] == ["tier1", "tier1"]
