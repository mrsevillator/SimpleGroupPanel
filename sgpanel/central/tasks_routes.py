"""Rutas de tareas por servidor (kanban) del modo central.

Solo existen en modo central: en standalone y en el agente no se montan.

- Todas cuelgan de `/api/servers/{server_id}/` y resuelven el servidor con
  `_server_or_404`; una tarea o un adjunto de otro servidor es un 404.
- Leer exige `tasks.view`; crear, editar, mover, comentar y adjuntar exigen
  `tasks.edit`. Borrar una tarea o un comentario exige ser su autor o dueño
  (la tarea además exige `tasks.edit`).
- Todo `POST` exige CSRF y lo que crea, edita, mueve o borra deja su evento en
  la auditoría `log_v3`.
- El límite de 20 escrituras por minuto y usuario es sobre crear, editar,
  mover y comentar; la respuesta es 429.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import audit
from ..deps import (
    Principal,
    form_or_json,
    get_config,
    now,
    require_csrf,
    require_perm,
)
from ..routes.orders import actor_text
from .routes import _server_or_404
from .tasks import (
    COLUMNS,
    LABELS,
    TaskStore,
    TaskValidationError,
    validate_attachments,
    validate_body,
    validate_column,
    validate_comment_text,
    validate_label,
    validate_title,
)

router = APIRouter()

VIEW_PERM = "tasks.view"
EDIT_PERM = "tasks.edit"

TASKS_BASE = "/api/servers/{server_id}/tasks"


def _central(request: Request) -> Any:
    return request.app.state.central


def _store(request: Request) -> TaskStore:
    return _central(request).tasks


def _account(principal: Principal) -> str:
    """Id del autor: el Steam64; en modo password, `password`."""
    return principal.steam64 or principal.kind or "password"


def _author_name(principal: Principal, account: str) -> str:
    """Nombre visible que se congela al escribir (como en el chat)."""
    return (principal.name or "").strip() or account


def _viewer(principal: Principal) -> tuple[str, bool, bool]:
    return (_account(principal), bool(principal.owner), principal.has(EDIT_PERM))


def _unprocessable(exc: TaskValidationError) -> HTTPException:
    return HTTPException(422, str(exc))


def _check_rate(request: Request, principal: Principal, moment: float) -> None:
    if not _store(request).allow_write(_account(principal), moment):
        raise HTTPException(429, "demasiadas escrituras (20 por minuto)")


def _audit(
    request: Request,
    principal: Principal,
    server_id: str,
    action: str,
    *,
    target: str = "",
    detail: str = "",
    moment: float | None = None,
) -> None:
    cfg = get_config(request)
    audit.log_v3(
        cfg.db_path,
        action,
        steam64=principal.steam64,
        session_id=principal.session_id,
        ip=principal.ip,
        actor=actor_text(principal),
        target=target,
        result="ok",
        detail=detail,
        server_id=server_id,
        at=now(request) if moment is None else moment,
    )


# -- lectura ------------------------------------------------------------------


@router.get(TASKS_BASE)
async def api_tasks_list(
    server_id: str,
    request: Request,
    principal: Principal = Depends(require_perm(VIEW_PERM)),
) -> JSONResponse:
    """Tablero del servidor: columnas, etiquetas y todas sus tareas ordenadas."""
    server = _server_or_404(request, server_id)
    tasks = _store(request).list_tasks(server.id, _viewer(principal))
    return JSONResponse(
        {
            "columns": [{"id": item_id, "label": label} for item_id, label in COLUMNS],
            "labels": [{"id": item_id, "label": label} for item_id, label in LABELS],
            "tasks": tasks,
        }
    )


# Va antes que `GET …/tasks/{task_id}`: si no, «attachments» entraría por el
# parámetro de la ruta de la tarea.
@router.get(TASKS_BASE + "/attachments/{attachment_id}")
async def api_task_attachment(
    server_id: str,
    attachment_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(VIEW_PERM)),
) -> Response:
    """Bytes del adjunto con su tipo detectado y cabeceras seguras."""
    server = _server_or_404(request, server_id)
    attachment = _store(request).get_attachment(server.id, attachment_id)
    if attachment is None:
        raise HTTPException(404, "adjunto no encontrado")
    return Response(
        content=attachment["data"],
        media_type=attachment["mime"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.get(TASKS_BASE + "/{task_id}")
async def api_task_detail(
    server_id: str,
    task_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(VIEW_PERM)),
) -> JSONResponse:
    """Tarea y sus comentarios, del más antiguo al más nuevo."""
    server = _server_or_404(request, server_id)
    detail = _store(request).task_detail(server.id, task_id, _viewer(principal))
    if detail is None:
        raise HTTPException(404, "tarea no encontrada")
    return JSONResponse(detail)


# -- escritura ----------------------------------------------------------------


@router.post(TASKS_BASE)
async def api_task_create(
    server_id: str,
    request: Request,
    principal: Principal = Depends(require_perm(EDIT_PERM)),
) -> JSONResponse:
    """Crea una tarea (por defecto en `pendiente`, al final de la columna)."""
    require_csrf(request)
    server = _server_or_404(request, server_id)
    body = await form_or_json(request)
    try:
        title = validate_title(body.get("title"))
        description = validate_body(body.get("body"))
        label = validate_label(body.get("label"))
        column = validate_column(body.get("column"), default="pendiente")
    except TaskValidationError as exc:
        raise _unprocessable(exc) from None
    moment = now(request)
    _check_rate(request, principal, moment)
    account = _account(principal)
    task = _store(request).create_task(
        server.id,
        title=title,
        body=description,
        label=label,
        column=column,
        author=account,
        author_name=_author_name(principal, account),
        viewer=_viewer(principal),
        at=moment,
    )
    _audit(
        request,
        principal,
        server.id,
        "task_create",
        target=str(task["id"]),
        detail=f"task_id={task['id']} column={task['column']}",
        moment=moment,
    )
    return JSONResponse(task, status_code=201)


@router.post(TASKS_BASE + "/{task_id}")
async def api_task_update(
    server_id: str,
    task_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(EDIT_PERM)),
) -> JSONResponse:
    """Edita cualquiera de `title`, `body` o `label`."""
    require_csrf(request)
    server = _server_or_404(request, server_id)
    body = await form_or_json(request)
    store = _store(request)
    if store.get_task(server.id, task_id, _viewer(principal)) is None:
        raise HTTPException(404, "tarea no encontrada")
    changes: dict[str, Any] = {}
    try:
        if "title" in body:
            changes["title"] = validate_title(body.get("title"))
        if "body" in body:
            changes["body"] = validate_body(body.get("body"))
        if "label" in body:
            changes["label"] = validate_label(body.get("label"))
    except TaskValidationError as exc:
        raise _unprocessable(exc) from None
    moment = now(request)
    _check_rate(request, principal, moment)
    task = store.update_task(
        server.id,
        task_id,
        changes=changes,
        viewer=_viewer(principal),
        at=moment,
    )
    if task is None:  # borrada entre la comprobación y la escritura
        raise HTTPException(404, "tarea no encontrada")
    _audit(
        request,
        principal,
        server.id,
        "task_edit",
        target=str(task_id),
        detail=f"task_id={task_id}",
        moment=moment,
    )
    return JSONResponse(task)


@router.post(TASKS_BASE + "/{task_id}/move")
async def api_task_move(
    server_id: str,
    task_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(EDIT_PERM)),
) -> JSONResponse:
    """Mueve la tarea a una columna (antes de `before_id` o al final)."""
    require_csrf(request)
    server = _server_or_404(request, server_id)
    body = await form_or_json(request)
    store = _store(request)
    if store.get_task(server.id, task_id, _viewer(principal)) is None:
        raise HTTPException(404, "tarea no encontrada")
    try:
        column = validate_column(body.get("column"))
    except TaskValidationError as exc:
        raise _unprocessable(exc) from None
    before_id = body.get("before_id")
    if before_id is not None and (
        isinstance(before_id, bool) or not isinstance(before_id, int) or before_id < 0
    ):
        raise HTTPException(422, "before_id inválido")
    if before_id is not None:
        before_task = store.get_task(server.id, before_id, _viewer(principal))
        if before_task is None or before_task["column"] != column:
            raise HTTPException(422, "before_id no está en esa columna")
    moment = now(request)
    _check_rate(request, principal, moment)
    try:
        task = store.move_task(
            server.id,
            task_id,
            column=column,
            before_id=before_id,
            viewer=_viewer(principal),
            at=moment,
        )
    except TaskValidationError as exc:
        raise _unprocessable(exc) from None
    if task is None:
        raise HTTPException(404, "tarea no encontrada")
    _audit(
        request,
        principal,
        server.id,
        "task_move",
        target=str(task_id),
        detail=f"task_id={task_id} column={task['column']}",
        moment=moment,
    )
    return JSONResponse(task)


@router.post(TASKS_BASE + "/{task_id}/delete")
async def api_task_delete(
    server_id: str,
    task_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(EDIT_PERM)),
) -> JSONResponse:
    """Borra la tarea (autor o dueño), con sus comentarios y adjuntos."""
    require_csrf(request)
    server = _server_or_404(request, server_id)
    store = _store(request)
    task = store.get_task(server.id, task_id, _viewer(principal))
    if task is None:
        raise HTTPException(404, "tarea no encontrada")
    if not task["can_delete"]:
        raise HTTPException(403, "solo el autor o un dueño puede borrar la tarea")
    if not store.delete_task(server.id, task_id):
        raise HTTPException(404, "tarea no encontrada")
    _audit(
        request,
        principal,
        server.id,
        "task_delete",
        target=str(task_id),
        detail=f"task_id={task_id}",
    )
    return JSONResponse({"ok": True})


@router.post(TASKS_BASE + "/{task_id}/comments")
async def api_task_comment_create(
    server_id: str,
    task_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(EDIT_PERM)),
) -> JSONResponse:
    """Añade un comentario con texto, adjuntos o los dos."""
    require_csrf(request)
    server = _server_or_404(request, server_id)
    body = await form_or_json(request)
    store = _store(request)
    if store.get_task(server.id, task_id, _viewer(principal)) is None:
        raise HTTPException(404, "tarea no encontrada")
    try:
        text = validate_comment_text(body.get("text"))
    except TaskValidationError as exc:
        raise _unprocessable(exc) from None
    raw_attachments = body.get("attachments")
    if not text and (raw_attachments is None or raw_attachments == []):
        raise HTTPException(422, "el comentario está vacío")
    moment = now(request)
    _check_rate(request, principal, moment)
    try:
        attachments = validate_attachments(raw_attachments)
    except TaskValidationError as exc:
        raise _unprocessable(exc) from None
    if not text and not attachments:
        raise HTTPException(422, "el comentario está vacío")
    account = _account(principal)
    comment = store.add_comment(
        server.id,
        task_id,
        author=account,
        author_name=_author_name(principal, account),
        text=text,
        attachments=attachments,
        viewer=_viewer(principal),
        at=moment,
    )
    if comment is None:
        raise HTTPException(404, "tarea no encontrada")
    return JSONResponse(comment, status_code=201)


@router.post(TASKS_BASE + "/{task_id}/comments/{comment_id}/delete")
async def api_task_comment_delete(
    server_id: str,
    task_id: int,
    comment_id: int,
    request: Request,
    principal: Principal = Depends(require_perm(EDIT_PERM)),
) -> JSONResponse:
    """Borra un comentario (autor o dueño, con `tasks.edit`) y sus adjuntos."""
    require_csrf(request)
    server = _server_or_404(request, server_id)
    store = _store(request)
    comment = store.comment_row(server.id, task_id, comment_id)
    if comment is None:
        raise HTTPException(404, "comentario no encontrado")
    account = _account(principal)
    if not (principal.owner or comment["author"] == account):
        raise HTTPException(403, "solo el autor o un dueño puede borrar el comentario")
    if not store.delete_comment(server.id, task_id, comment_id):
        raise HTTPException(404, "comentario no encontrado")
    _audit(
        request,
        principal,
        server.id,
        "task_comment_delete",
        target=str(task_id),
        detail=f"task_id={task_id} comment_id={comment_id}",
    )
    return JSONResponse({"ok": True})
