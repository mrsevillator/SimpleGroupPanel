"""Nombres y Steam64 de las entradas de CFTools (BRIEF v2.2).

CFTools devuelve sus listas solo con ``user.cftools_id``; el central aprende la
pareja ``cftools_id <-> steam64`` y el nombre por tres vías —``lookup``,
``GSM/list`` y ``v2 player``— y lo guarda en ``cftools_identities`` para que
sobreviva a un reinicio. Todo va contra el CFTools falso
(``tests/cftools_fake.py``): ningún test habla con la API real.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Iterator

from starlette.testclient import TestClient

from sgpanel import users
from sgpanel.central.cftools import CftoolsClient
from sgpanel.central.identities import CftoolsIdentities
from sgpanel.deps import Principal

from .central_helpers import (
    OTHER,
    PLAYER,
    T0,
    central_client,
    make_central_config,
    online_player,
    principal,
    snapshot_payload,
)
from .cftools_fake import (
    CID,
    CID_ABSENT,
    CID_OTHER,
    FakeCftools,
    ban_entry,
    fake_cftools,
    gsm_session,
    whitelist_entry,
)

APP_ID = "app-id-de-prueba"
SECRET = "secreto-de-prueba-9f3a"

SID = "00000000-0000-4000-8000-000000000001"
SID2 = "00000000-0000-4000-8000-000000000002"
BANLIST = "00000000-0000-4000-8000-0000000000b1"

ENV = {
    "SGPANEL_CFTOOLS_APPLICATIONID": APP_ID,
    "SGPANEL_CFTOOLS_SECRET": SECRET,
}

WHITELIST_URL = "/api/servers/nexo-1/whitelist"


def _cfg(tmp_path: Path):
    """Dos servidores con CFTools configurado: `v2 player` prueba los dos."""
    return make_central_config(
        tmp_path,
        servers=[
            {
                "id": "nexo-1",
                "name": "Nexo Chernarus",
                "map": "chernarusplus",
                "cftools_server_api_id": SID,
            },
            {
                "id": "nexo-2",
                "name": "Nexo Livonia",
                "map": "livonia",
                "cftools_server_api_id": SID2,
            },
        ],
        central={
            "cftools": {"enabled": True, "banlist_id": BANLIST},
            "command_wait_seconds": 5,
        },
    )


def _ticker(value: list[float]):
    def clock() -> float:
        return float(value[0])

    return clock


@contextlib.contextmanager
def names_app(
    cfg,
    who: Principal | None,
    fake: FakeCftools,
    *,
    clock: Any = None,
    inline: bool = True,
) -> Iterator[TestClient]:
    """App central con el cliente en el falso y la tanda de nombres en línea.

    ``inline=True`` ejecuta el plan en el hilo del test (determinista, sin
    esperas); ``inline=False`` deja el `spawn` que trae `central_client`, que no
    hace nada: así se comprueba qué se sirve solo desde la tabla.
    """
    with central_client(cfg, who, clock=clock) as client:
        central = client.app.state.central
        central.cftools = CftoolsClient(
            central.spec.cftools,
            base_url=fake.url,
            env=ENV,
            clock=clock,
            identities=central.identities,
        )
        if inline:
            client.app.state.cftools_name_spawn = lambda job: job()
        yield client


def _ids_asked(fake: FakeCftools) -> set[str]:
    """`cftools_id` distintos que se pidieron a `v2 player`."""
    return {
        str(call["query"].get("cftools_id") or "")
        for call in fake.calls
        if call["method"] == "GET" and call["path"].endswith("/player")
    }


def _gsm_calls(fake: FakeCftools) -> int:
    return len(
        [
            call
            for call in fake.calls
            if call["method"] == "GET" and call["path"].endswith("/GSM/list")
        ]
    )


# -- 1. GSM/list -> tabla -> whitelist --------------------------------------


def test_gsm_list_fills_the_table_and_the_whitelist_shows_name_and_steam64(
    tmp_path: Path,
):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        fake.whitelist = [whitelist_entry(CID)]
        fake.gsm = {SID: [gsm_session(CID, PLAYER, player_name="Nexo")]}
        with names_app(cfg, principal("whitelist.manage"), fake) as client:
            response = client.get(WHITELIST_URL)

    assert response.status_code == 200, response.text
    entry = response.json()["entries"][0]
    assert entry["steam64"] == PLAYER
    assert entry["name"] == "Nexo"
    assert entry["name_source"] == "cftools"
    # `cftools_id` sigue ahí: no se ha quitado ni renombrado ningún campo.
    assert entry["cftools_id"] == CID
    # La tabla quedó escrita con la procedencia de cada dato.
    row = CftoolsIdentities(cfg.db_path).row_of(CID)
    assert row["steam64"] == PLAYER
    assert row["name"] == "Nexo"
    assert row["name_source"] == "gsm"
    # Con el nombre ya aprendido, `v2 player` no se llega a pedir.
    assert _ids_asked(fake) == set()
    # Y el GSM se pidió una vez por servidor configurado.
    assert _gsm_calls(fake) == 2


# -- 2. v2 player: nombre, y 404 en todos -> miss_until de 24 h --------------


def test_v2_player_fills_the_name_of_an_entry_without_steam64(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        fake.whitelist = [whitelist_entry(CID)]
        fake.player_known = {CID}
        with names_app(cfg, principal("whitelist.manage"), fake) as client:
            body = client.get(WHITELIST_URL).json()

    entry = body["entries"][0]
    assert entry["steam64"] is None
    # El falso da `name_history = ["Alfa", "Beta"]`: el último es el más reciente.
    assert entry["name"] == "Beta"
    assert entry["name_source"] == "cftools"
    # Se probó el primer servidor y, al encontrarlo, no se siguió con el otro.
    assert len(fake.calls_to("GET", f"/v2/server/{SID}/player")) == 1
    assert fake.calls_to("GET", f"/v2/server/{SID2}/player") == []


def test_a_404_in_every_server_waits_24_hours(tmp_path: Path):
    cfg = _cfg(tmp_path)
    now = [T0]
    with fake_cftools() as fake:
        fake.whitelist = [whitelist_entry(CID_ABSENT)]
        fake.player_known = set()  # 404 en los dos servidores
        with names_app(
            cfg, principal("whitelist.manage"), fake, clock=_ticker(now)
        ) as client:
            client.get(WHITELIST_URL)
            after_first = len(fake.calls_to("GET", "/v2/server"))
            # La marca de 24 h se apunta en esa misma pasada.
            marked = CftoolsIdentities(cfg.db_path).row_of(CID_ABSENT)
            now[0] += 23 * 3600
            client.get(WHITELIST_URL)
            after_23h = len(fake.calls_to("GET", "/v2/server"))
            now[0] += 2 * 3600
            client.get(WHITELIST_URL)
            after_25h = len(fake.calls_to("GET", "/v2/server"))

    # Un 404 en cada servidor configurado: dos consultas, ni una más.
    assert after_first == 2
    assert after_23h == 2  # dentro de las 24 h no se repite
    assert after_25h == 4  # pasadas las 24 h, se vuelve a probar
    assert marked["miss_until"] == T0 + 24 * 3600
    assert marked["name"] is None


# -- 3. topes: 20 cuentas por pasada y GSM cada 5 min ------------------------


def test_at_most_20_accounts_per_pass_and_one_gsm_per_server_every_5_minutes(
    tmp_path: Path,
):
    cfg = _cfg(tmp_path)
    now = [T0]
    cftools_ids = [f"{0xABC000 + index:024x}" for index in range(25)]
    with fake_cftools() as fake:
        fake.whitelist = [whitelist_entry(cid) for cid in cftools_ids]
        fake.player_known = set()  # 404: así no se repiten en la siguiente pasada
        fake.gsm = {}
        with names_app(
            cfg, principal("whitelist.manage"), fake, clock=_ticker(now)
        ) as client:
            client.get(WHITELIST_URL)
            first_ids = _ids_asked(fake)
            first_gsm = _gsm_calls(fake)
            now[0] += 60  # la caché de la lista (60 s) no tapa la segunda lectura
            client.get(WHITELIST_URL)
            second_ids = _ids_asked(fake)
            second_gsm = _gsm_calls(fake)
            now[0] += 301  # ya pasaron los 5 min del GSM/list
            client.get(WHITELIST_URL)
            third_gsm = _gsm_calls(fake)

    assert len(first_ids) == 20  # la primera pasada no pasa de 20
    assert first_gsm == 2  # una por servidor configurado
    assert len(second_ids) == 25  # las 5 que faltaban entran en la siguiente
    assert second_gsm == 2  # el GSM no se repite antes de 5 min
    assert third_gsm == 4  # pasados los 5 min, una vez más por servidor


# -- 4. prioridad del nombre y `name_source` ---------------------------------


def test_the_steam_name_wins_and_name_source_says_where_it_came_from(
    tmp_path: Path,
):
    cfg = _cfg(tmp_path)
    users.init(cfg.db_path)
    users.record_login(cfg.db_path, PLAYER, "SteamAlfa", T0)
    with fake_cftools() as fake:
        fake.whitelist = [whitelist_entry(CID), whitelist_entry(CID_OTHER)]
        fake.gsm = {
            SID: [
                gsm_session(CID, PLAYER, player_name="NexoUno"),
                gsm_session(CID_OTHER, OTHER, player_name="NexoDos"),
            ]
        }
        with names_app(cfg, principal("whitelist.manage"), fake) as client:
            client.app.state.central.store.apply_snapshot(
                snapshot_payload(
                    "nexo-1", players=[online_player(OTHER, name="DayzDos")]
                )
            )
            body = client.get(WHITELIST_URL).json()

    by_id = {entry["cftools_id"]: entry for entry in body["entries"]}
    # El nombre de Steam que ya tenía el panel gana al de CFTools.
    assert by_id[CID]["steam64"] == PLAYER
    assert by_id[CID]["name"] == "SteamAlfa"
    assert by_id[CID]["name_source"] == "steam"
    # Sin perfil de Steam, el nombre DayZ de la foto también gana a CFTools.
    assert by_id[CID_OTHER]["steam64"] == OTHER
    assert by_id[CID_OTHER]["name"] == "DayzDos"
    assert by_id[CID_OTHER]["name_source"] == "dayz"
    # Y el nombre de CFTools sigue guardado por si algún día no hay otro.
    assert CftoolsIdentities(cfg.db_path).name_of(CID) == "NexoUno"


# -- 5. la tabla sobrevive a un `Central` nuevo ------------------------------


def test_the_table_survives_a_new_central_on_the_same_database(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        fake.whitelist = [whitelist_entry(CID)]
        fake.gsm = {SID: [gsm_session(CID, PLAYER, player_name="Nexo")]}
        with names_app(cfg, principal("whitelist.manage"), fake) as client:
            first = client.get(WHITELIST_URL).json()
    assert first["entries"][0]["steam64"] == PLAYER

    with fake_cftools() as second_fake:
        second_fake.whitelist = [whitelist_entry(CID)]
        second_fake.player_known = set()
        # `inline=False`: la tanda no corre; todo sale de la tabla persistente.
        with names_app(
            cfg, principal("whitelist.manage"), second_fake, inline=False
        ) as client:
            body = client.get(WHITELIST_URL).json()

    entry = body["entries"][0]
    assert entry["steam64"] == PLAYER
    assert entry["name"] == "Nexo"
    assert entry["name_source"] == "cftools"
    assert _gsm_calls(second_fake) == 0


# -- 6. un 429 no rompe la lista ---------------------------------------------


def test_a_429_from_cftools_does_not_break_the_list(tmp_path: Path):
    cfg = _cfg(tmp_path)
    now = [T0]
    with fake_cftools() as fake:
        fake.fail_once("gsm", 429, {"error": "rate-limited"}, {"Retry-After": "60"})
        fake.whitelist = [whitelist_entry(CID)]
        fake.player_known = set()
        with names_app(
            cfg, principal("whitelist.manage"), fake, clock=_ticker(now)
        ) as client:
            first = client.get(WHITELIST_URL)
            second = client.get(WHITELIST_URL)

    assert first.status_code == 200, first.text
    # Sale con lo que hay en la tabla: todavía no hay nada aprendido.
    entry = first.json()["entries"][0]
    assert entry["steam64"] is None and entry["name"] is None
    assert entry["name_source"] is None
    assert second.status_code == 200
    # El 429 corta el GSM de la pasada y no se reintenta: ni el otro servidor
    # ni una segunda consulta mientras dure la espera de 5 min.
    assert _gsm_calls(fake) == 1


def test_a_lookup_also_learns_the_pair(tmp_path: Path):
    """Primera fuente del BRIEF: un `lookup` correcto graba `cftools_id`/Steam64."""
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake, names_app(
        cfg, principal("players.view"), fake, inline=False
    ) as client:
        response = client.get(f"/api/cftools/{PLAYER}")

    assert response.status_code == 200, response.text
    row = CftoolsIdentities(cfg.db_path).row_of(CID)
    assert row["steam64"] == PLAYER
    # El lookup no da nombre: eso lo traen `GSM/list` y `v2 player`.
    assert row["name"] is None


# -- 7. la lista maestra de baneos -------------------------------------------


def test_the_master_ban_list_also_gets_the_name(tmp_path: Path):
    cfg = _cfg(tmp_path)
    with fake_cftools() as fake:
        fake.bans_broken = False
        fake.bans = [ban_entry("ban1", CID)]
        fake.gsm = {SID: [gsm_session(CID, PLAYER, player_name="Nexo")]}
        with names_app(cfg, principal("players.ban"), fake) as client:
            body = client.get("/api/cftools/banlist").json()

    assert body["unknown"] is False
    ban = body["bans"][0]
    assert ban["ban_id"] == "ban1"
    assert ban["cftools_id"] == CID
    assert ban["steam64"] == PLAYER
    assert ban["name"] == "Nexo"
    assert ban["name_source"] == "cftools"
