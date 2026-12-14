"""Trabajo síncrono de las tareas de fondo del `lifespan`."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, TypeVar

T = TypeVar("T")


async def to_thread_waiting(func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Como `asyncio.to_thread`, pero una cancelación espera a que el hilo acabe.

    Cancelar `await asyncio.to_thread(...)` solo deja de esperar: el hilo sigue
    corriendo. Al apagar, el `lifespan` cancela sus tareas y después vacía el
    pool de `audit.connect`; un barrido o un sondeo que aún corriera en su hilo
    volvía a abrir la BD tras el vaciado y, en Windows, el fichero quedaba
    abierto hasta que salía el proceso (revisión de Sol R1, P2-1). Aquí la
    cancelación espera a que el hilo termine y después se propaga, así que
    `task.cancel()` seguido de `await task` deja la BD libre.
    """
    future = asyncio.ensure_future(asyncio.to_thread(func, *args, **kwargs))
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # Un hilo no se puede interrumpir: se espera a que acabe, aunque la
        # tarea se vuelva a cancelar mientras tanto.
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
            except Exception:  # noqa: BLE001 - se recoge abajo; manda la cancelación
                break
        if not future.cancelled():
            future.exception()  # recogida: sin «exception was never retrieved»
        raise
