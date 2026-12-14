"""El mod falso reescribe `outbox/<id>.json` aunque el panel lo tenga abierto.

En Windows `os.replace` falla con WinError 5 mientras otro handle tiene abierto
el destino. Pasaba en `test_queued_poller_closes_in_the_background`: el mod
reescribía el `queued` con el resultado final mientras el poller del panel lo
leía. Aquí se fuerza esa carrera de forma determinista.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

from sgpanel.sources import adminqueue
from .fakemod import FakeMod

ORDER_ID = "0123456789abcdef0123456789abcdef"


@pytest.mark.skipif(sys.platform != "win32", reason="el bloqueo del rename es de Windows")
def test_reescribe_el_resultado_cuando_el_panel_suelta_el_fichero(profile_copy: Path):
    mod = FakeMod(profile_copy)
    target = mod._write_outbox(ORDER_ID, "queued", "jugador desconectado")
    assert adminqueue.valid_id(ORDER_ID)

    errors: list[BaseException] = []

    def rewrite() -> None:
        try:
            mod._write_outbox(ORDER_ID, "ok", "objeto añadido")
        except BaseException as exc:  # se comprueba en el hilo principal
            errors.append(exc)

    handle = target.open("rb")  # el poller del panel leyendo el `queued`
    try:
        writer = threading.Thread(target=rewrite)
        writer.start()
        writer.join(timeout=0.3)
        # Sin el arreglo, el rename ya ha fallado aquí con PermissionError.
        assert not errors, errors
        assert writer.is_alive()
    finally:
        handle.close()
    writer.join(timeout=5.0)

    assert not writer.is_alive()
    assert not errors, errors
    assert json.loads(target.read_text(encoding="utf-8"))["m_Result"] == "ok"
    assert not target.with_suffix(".tmp").exists()
