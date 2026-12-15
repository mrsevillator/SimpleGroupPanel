"""Búsqueda, filtros y paginación de los eventos del servidor (BRIEF v2.2).

Cubre el contrato de `GET /api/servers/{id}/server-events` con los parámetros
nuevos (`q`, `steam64`, `categories`, `until`, `before`) y deja comprobado que
sin ellos la respuesta sigue siendo la de 1.x. La medida de rendimiento usa
100 000 eventos insertados directamente en la tabla (sin pasar por el agente)
y se hace contra `Store.events`, que es lo que sirve la ruta.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from sgpanel import audit
from sgpanel.central import config as central_config
from sgpanel.central.store import Store
from sgpanel.sources.serverlog import CATEGORIES

from .central_helpers import (
    OTHER,
    PLAYER,
    T0,
    TOKEN_A,
    central_client,
    make_central_config,
    principal,
    snapshot_payload,
)

SERVER = "nexo-1"


# -- utilidades ------------------------------------------------------------


def item(
    cursor: str,
    t: float,
    *,
    category: str = "connection",
    steam64: str = "",
    uid: str = "",
    name: str = "",
    text: str = "",
    raw: str = "",
    kind: str = "connected",
) -> dict:
    """Un evento con la forma que publica el agente (`ServerEvent.as_dict`)."""
    return {
        "cursor": cursor,
        "t": t,
        "kind": kind,
        "category": category,
        "steam64": steam64,
        "uid": uid,
        "name": name,
        "pos": None,
        "text": text,
        "raw": raw,
    }


def send(client, items: list[dict], *, server_id: str = SERVER) -> None:
    """Publica los eventos en una foto del agente de ese servidor."""
    body = snapshot_payload(server_id)
    body["events"] = {"after": None, "items": items, "cursor": None}
    response = client.post(
        "/agent/v1/snapshot", json=body, headers={"Authorization": f"Bearer {TOKEN_A}"}
    )
    assert response.status_code == 200, response.text


def fetch(client, **params):
    query = {key: value for key, value in params.items() if value is not None}
    return client.get(f"/api/servers/{SERVER}/server-events", params=query)


def pagina_de_antes(
    db_path: Path,
    server_id: str = SERVER,
    *,
    since: float | None = None,
    limit: int = 200,
    category: str | None = None,
) -> list[dict]:
    """La consulta exacta de `Store.events` antes del BRIEF v2.2 (paridad)."""
    clauses = ["server_id = ?"]
    params: list[object] = [server_id]
    if since is not None:
        clauses.append("at >= ?")
        params.append(float(since))
    if category:
        clauses.append("category = ?")
        params.append(str(category))
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT payload FROM server_events "
            f"WHERE {' AND '.join(clauses)} ORDER BY at DESC, id DESC LIMIT ?",
            (*params, max(0, int(limit))),
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(row["payload"]) for row in rows]


def cursors(events: list[dict]) -> list[str]:
    return [event["cursor"] for event in events]


def _seed() -> list[dict]:
    """Un juego con categorías, horas y empates de `at` variados."""
    items = []
    for index, category in enumerate(CATEGORIES):
        items.append(
            item(
                f"e{index}",
                T0 + index * 10.0,
                category=category,
                steam64=PLAYER if index % 2 == 0 else OTHER,
                name=f"Jugador{index}",
                text=f"evento {index}",
                raw=f"00:00:{index:02d} | evento {index}",
            )
        )
    return items


# -- 1. sin parámetros nuevos, la página es la de antes --------------------


def test_sin_parametros_nuevos_la_pagina_es_la_de_antes(tmp_path: Path):
    """El mismo caso de `tests/test_central_store.py` más la paridad de la 1.x."""
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("map.view")) as client:
        send(
            client,
            [
                item("e1", T0, category="connection", raw="uno", text="se conectó"),
                item("e2", T0 + 1, category="death", raw="dos", text="murió"),
            ],
        )
        response = fetch(client)
        assert response.status_code == 200
        payload = response.json()

        # Lo que afirmaba `test_events_are_deduplicated_by_cursor`.
        assert cursors(payload["events"]) == ["e2", "e1"]
        assert payload["categories"] == {
            "connection": 1,
            "disconnection": 0,
            "death": 1,
            "hit": 0,
            "build": 0,
            "item": 0,
            "interaction": 0,
            "other": 0,
        }
        # Los dos campos nuevos, sin filtros no hay más páginas.
        assert payload["matched"] == 2
        assert payload["next_before"] is None

        # Paridad con la consulta de 1.x, combinando los parámetros de siempre.
        send(client, _seed())
        for since, limit, category in (
            (None, 200, None),
            (None, 3, None),
            (T0 + 20.0, 200, None),
            (None, 200, "item"),
            (None, 1, "death"),
            (None, 0, None),
        ):
            params = {"since": since, "limit": limit, "category": category}
            body = fetch(client, **params).json()
            assert body["events"] == pagina_de_antes(
                cfg.db_path, since=since, limit=limit, category=category
            ), params


# -- 2. `q` ----------------------------------------------------------------


def test_q_busca_por_nombre_steam64_y_texto_sin_mayusculas(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    items = [
        item("nombre", T0 + 1, name="CazadorNocturno", uid="uid-aaa", text="se conectó"),
        item("steam", T0 + 2, steam64=PLAYER, uid="uid-bbb", name="Pepe", text="murió"),
        item("texto", T0 + 3, name="Ana", uid="uid-ccc", text="sacó Rifle del suelo"),
        item(
            "raw",
            T0 + 4,
            name="Otra",
            uid="uid-rawmarker",
            text="murió desangrado",
            raw="00:00:04 | Player rawmarker ...",
        ),
    ]
    with central_client(cfg, principal("map.view")) as client:
        send(client, items)

        assert cursors(fetch(client, q="cazadornocturno").json()["events"]) == ["nombre"]
        assert cursors(fetch(client, q="CAZADORNOCTURNO").json()["events"]) == ["nombre"]
        assert cursors(fetch(client, q=PLAYER).json()["events"]) == ["steam"]
        assert cursors(fetch(client, q="RIFLE").json()["events"]) == ["texto"]
        # `raw` y `uid` no se buscan: el contrato los excluye.
        assert fetch(client, q="rawmarker").json()["matched"] == 0
        assert fetch(client, q="uid-bbb").json()["matched"] == 0
        # Una búsqueda sin resultados no rompe: página vacía y `matched` a cero.
        body = fetch(client, q="no-existe-esto").json()
        assert body["events"] == []
        assert body["matched"] == 0
        assert body["next_before"] is None


# -- 3. `steam64`, `categories`, `since` + `until` -------------------------


def test_steam64_categories_y_rango_de_horas(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    items = [
        item("a", T0 + 0, category="connection", steam64=PLAYER, text="se conectó"),
        item("b", T0 + 10, category="item", steam64=PLAYER, text="cogió Rifle"),
        item("c", T0 + 20, category="death", steam64=OTHER, text="murió"),
        item("d", T0 + 30, category="item", steam64=OTHER, text="tiró Rifle"),
        item("e", T0 + 40, category="connection", steam64=OTHER, text="se desconectó"),
    ]
    with central_client(cfg, principal("map.view")) as client:
        send(client, items)

        body = fetch(client, steam64=PLAYER).json()
        assert cursors(body["events"]) == ["b", "a"]
        assert body["matched"] == 2

        body = fetch(client, categories="connection,item").json()
        assert cursors(body["events"]) == ["e", "d", "b", "a"]
        assert body["matched"] == 4

        body = fetch(client, since=T0 + 10, until=T0 + 30).json()
        assert cursors(body["events"]) == ["d", "c", "b"]
        assert body["matched"] == 3

        # Filtros combinados: solo lo que cumple todos.
        body = fetch(client, categories="item", since=T0 + 15, until=T0 + 35).json()
        assert cursors(body["events"]) == ["d"]
        assert body["matched"] == 1

        # `categories` vacío no filtra (igual que `category` vacío en la 1.x).
        assert fetch(client, categories=",").json()["matched"] == 5


# -- 4. paginación con `before` -------------------------------------------


def test_before_recorre_todas_las_paginas_una_sola_vez(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    # Siete eventos: tres comparten `at` (empate que `id` tiene que desempatar).
    times = [T0, T0 + 1, T0 + 2, T0 + 5, T0 + 5, T0 + 5, T0 + 9]
    items = [item(f"p{index}", t, text=f"evento {index}") for index, t in enumerate(times)]
    with central_client(cfg, principal("map.view")) as client:
        send(client, items)
        completo = cursors(fetch(client).json()["events"])
        assert len(completo) == 7

        recorrido: list[str] = []
        before = None
        paginas = 0
        while True:
            body = fetch(client, limit=3, before=before).json()
            recorrido.extend(cursors(body["events"]))
            paginas += 1
            before = body["next_before"]
            if before is None:
                break
            assert paginas <= 7

        assert paginas == 3
        assert recorrido == completo
        assert len(set(recorrido)) == 7

        # Paginar con una categoría: el recuento sigue cuadrando.
        first = fetch(client, categories="connection", limit=1).json()
        assert first["matched"] == 7
        assert first["next_before"] is not None


# -- 5. `matched` ----------------------------------------------------------


def test_matched_cuenta_todos_los_que_cumplen_el_filtro(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    items = [
        item(f"m{index}", T0 + index, category="item" if index % 2 else "connection", text=f"alfa {index}")
        for index in range(10)
    ]
    with central_client(cfg, principal("map.view")) as client:
        send(client, items)

        body = fetch(client, q="alfa", limit=2).json()
        assert len(body["events"]) == 2
        assert body["matched"] == 10  # todos, no solo la página
        assert body["next_before"] is not None

        # La página siguiente mantiene el total y no repite eventos.
        siguiente = fetch(client, q="alfa", limit=2, before=body["next_before"]).json()
        assert siguiente["matched"] == 10
        assert cursors(siguiente["events"]) == ["m7", "m6"]

        # `matched` también cuenta con los filtros de categoría.
        assert fetch(client, q="alfa", categories="item", limit=1).json()["matched"] == 5

        # `limit` mayor que el tope (5000) se recorta, no da error.
        assert len(fetch(client, limit=10_000).json()["events"]) == 10


# -- 6. los 400 -----------------------------------------------------------


def test_parametros_invalidos_devuelven_400(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("map.view")) as client:
        send(client, [item("x", T0, text="hola")])

        casos = {
            "q de 101 caracteres": {"q": "x" * 101},
            "steam64 corto": {"steam64": "123"},
            "steam64 con letras": {"steam64": "76561190000000abc"},
            "categoría desconocida": {"categories": "connection,nope"},
            "categoría desconocida sola": {"category": "nope"},
            "category y categories": {"category": "death", "categories": "death"},
            "before inválido": {"before": "basura"},
            "before de otra versión": {"before": "djI6MTIzOjQ"},
        }
        for nombre, params in casos.items():
            response = fetch(client, **params)
            assert response.status_code == 400, nombre
            body = response.json()
            assert body["ok"] is False, nombre
            assert body["error"], nombre

        # El límite es de 100 ya recortado: 100 pasa, 101 no.
        assert fetch(client, q="x" * 100).status_code == 200
        # `limit` negativo sigue siendo 400 como en la 1.x.
        assert fetch(client, limit=-1).status_code == 400


# -- 7. permiso ------------------------------------------------------------


def test_sin_map_view_devuelve_403(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    with central_client(cfg, principal("players.view")) as client:
        response = fetch(client, q="hola")
        assert response.status_code == 403
        assert response.json() == {"detail": "permiso requerido: map.view"}


# -- 8. rendimiento --------------------------------------------------------


def _fill(db_path: Path, total: int) -> int:
    """Inserta `total` eventos variados y devuelve cuántos contienen «pepe»."""
    nombres = ("Pepe", "Ana", "Bela", "Ivan", "Zoe")
    rows = []
    esperado = 0
    conn = audit.connect(db_path)
    try:
        for index in range(total):
            name = f"{nombres[index % len(nombres)]}{index % 97}"
            text = (
                f"cogió Rifle del suelo pepe-{index}"
                if index % 8 == 0
                else f"se conectó al servidor {index}"
            )
            payload = item(
                f"c{index}",
                T0 + index // 3,
                category=CATEGORIES[index % len(CATEGORIES)],
                steam64=f"76561190000{index % 100000:05d}",
                uid=f"uid{index}",
                name=name,
                text=text,
                raw=f"00:00:{index % 60:02d} | Player {name}",
            )
            if "pepe" in " ".join((name, payload["steam64"], text)).lower():
                esperado += 1
            rows.append(
                (
                    SERVER,
                    payload["cursor"],
                    payload["t"],
                    payload["category"],
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    T0,
                )
            )
        conn.executemany(
            "INSERT INTO server_events "
            "(server_id, cursor, at, category, payload, received_at) VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return esperado


def test_busqueda_con_q_en_100000_eventos_bajo_un_segundo(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    spec = central_config.load(cfg)
    store = Store(cfg.db_path, spec)
    esperado = _fill(cfg.db_path, 100_000)
    assert store.server_events_count(SERVER) == 100_000
    assert esperado > 0

    mejor = None
    body = None
    for _ in range(3):
        start = time.perf_counter()
        body = store.events(SERVER, q="pepe", limit=200)
        marca = time.perf_counter() - start
        mejor = marca if mejor is None else min(mejor, marca)

    assert body is not None
    assert len(body["events"]) == 200
    assert body["matched"] == esperado
    assert body["next_before"] is not None
    assert mejor < 1.0, f"la búsqueda con q tardó {mejor * 1000:.0f} ms (tope 1000 ms)"
    print(f"\nq + página de 200 sobre 100 000 eventos: {mejor * 1000:.0f} ms")


def test_tope_de_la_pagina_es_de_5000(tmp_path: Path):
    cfg = make_central_config(tmp_path)
    spec = central_config.load(cfg)
    store = Store(cfg.db_path, spec)
    _fill(cfg.db_path, 5100)

    body = store.events(SERVER, limit=10_000)
    assert len(body["events"]) == 5000
    assert body["next_before"] is not None
    siguiente = store.events(SERVER, limit=10_000, before=body["next_before"])
    assert len(siguiente["events"]) == 100
    assert siguiente["next_before"] is None
