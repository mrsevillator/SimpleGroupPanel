"""Tabla de Grupos: la búsqueda y el nivel filtran juntos, y el contador dice cuántos se ven."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from .app_js import run


def group(gid: str, name: str, tier: Any, leader: tuple[str, str], *members: tuple[str, str]) -> dict[str, Any]:
    return {
        "id": gid,
        "name": name,
        "tier": tier,
        "leader_uid": leader[0],
        "leader_name": leader[1],
        "members": [{"steam64": steam, "name": who, "online": False} for steam, who in members],
        "member_count": len(members),
        "members_online": 0,
        "deployed_count": 0,
        "deploy_limit": 8,
        "garden_plot_count": 0,
        "vehicles": 0,
        "flag_position": [1, 2, 3],
    }


ANA, BERTO, FARO = ("76561190000000001", "Ana Águila"), ("76561190000000002", "Berto"), ("76561190000000003", "Faro")
HUGO, SIN_NOMBRE = ("76561190000000004", "Hugo"), ("76561190000000005", "")
GROUPS = [
    group("aguilas", "Los Águilas", 3, ANA, ANA, HUGO),
    group("norte", "Los del Norte", 2, BERTO, BERTO, HUGO),
    group("sur", "Sur <b>Extremo</b>", 2, BERTO, SIN_NOMBRE),
    # El líder no figura entre los miembros.
    group("fuego", "Fuego Lento", 1, FARO, HUGO),
]

BODY = """
  state.data = { groups: data.groups, health: {} };
  $("#group-query").value = data.text;
  $("#groups-tier").value = data.tier;
  renderGroups();
  const html = $("#groups-body").innerHTML;
  return {
    ids: [...html.matchAll(/<tr data-group="([^"]+)"/g)].map((m) => m[1]),
    matches: [...html.matchAll(/Coincide con ([^<]+)</g)].map((m) => m[1]),
    html, count: $("#groups-count").innerHTML, clear: !$("#groups-clear").disabled,
    tiers: [...$("#groups-tier").innerHTML.matchAll(/value="([^"]*)"/g)].map((m) => m[1]), tier: $("#groups-tier").value,
  };
"""


def table(tmp_path: Path, text: str = "", tier: str = "", groups: list[dict[str, Any]] | None = GROUPS) -> dict[str, Any]:
    return run(tmp_path, BODY, {"groups": groups, "text": text, "tier": tier})


def test_without_filters_every_group_shows(tmp_path: Path) -> None:
    out = table(tmp_path)
    assert out["ids"] == ["aguilas", "norte", "sur", "fuego"]
    assert (out["count"], out["clear"], out["matches"]) == ("4", False, [])
    assert out["tiers"] == ["", "1", "2", "3"], "los niveles que hay, en orden"
    assert "Sur &lt;b&gt;Extremo&lt;/b&gt;" in out["html"]


@pytest.mark.parametrize(
    ("text", "tier", "ids", "matches"),
    [
        ("", "2", ["norte", "sur"], []),
        ("hugo", "", ["aguilas", "norte", "fuego"], ["Hugo"] * 3),
        ("hugo", "2", ["norte"], ["Hugo"]),
        ("  AGUILA ", "", ["aguilas"], []),
        # Un miembro sin nombre se encuentra por su Steam64.
        (SIN_NOMBRE[0], "", ["sur"], [SIN_NOMBRE[0]]),
        # El líder se busca aunque no esté entre los miembros; su nombre ya sale en la fila.
        ("faro", "", ["fuego"], []),
        (FARO[0], "1", ["fuego"], []),
    ],
)
def test_text_and_tier_filter_together(tmp_path: Path, text: str, tier: str, ids: list[str], matches: list[str]) -> None:
    out = table(tmp_path, text, tier)
    assert out["ids"] == ids and out["matches"] == matches
    assert out["count"] == f"{len(ids)} de 4" and out["clear"]


def test_nothing_left_says_what_to_change(tmp_path: Path) -> None:
    only_text, both = table(tmp_path, "nadie"), table(tmp_path, "faro", "3")
    assert only_text["count"] == both["count"] == "0 de 4"
    assert "Ningún grupo coincide con la búsqueda." in only_text["html"]
    assert "Ningún grupo coincide con los filtros." in both["html"]
    # Sin grupos no se echa la culpa al filtro.
    assert "Sin grupos registrados." in table(tmp_path, "faro", "3", [])["html"]
    assert "Cargando grupos…" in table(tmp_path, "faro", "3", None)["html"]


def test_the_chosen_tier_survives_when_no_group_has_it(tmp_path: Path) -> None:
    out = table(tmp_path, "", "3", [item for item in GROUPS if item["tier"] != 3])
    assert (out["tier"], out["tiers"], out["ids"], out["count"]) == ("3", ["", "1", "2", "3"], [], "0 de 3")


def test_a_group_without_a_tier_does_not_break_the_list(tmp_path: Path) -> None:
    groups = [*GROUPS, group("raro", "Raro", None, ANA, ANA)]
    assert table(tmp_path, groups=groups)["tiers"] == ["", "1", "2", "3"]
    assert "raro" not in table(tmp_path, "", "1", groups)["ids"]
