"""Session-authenticated Flow pasted text endpoints."""
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from flowgate.workspace.conversation.media import text as service
from flowgate.workspace.document.attachments.naming import rfc5987_disposition
from flowgate.workspace.project.repository import groups

router = APIRouter(prefix="/flows/{flow_id}/message-texts", tags=["MessageTexts"], route_class=FlowUploadRoute)


@router.post("")
@of_flow(lambda request: groups.get_by_id(request.path_params["flow_id"]))
def upload(flow_id: str, file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    try:
        return service.upload(flow_id, file, user)
    except service.MessageTextError as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())


@router.get("/{text_id}/content")
def content(flow_id: str, text_id: str, user: dict = Depends(get_current_user)):
    try:
        path = service.content(flow_id, text_id, user)
        return FileResponse(path, media_type="text/plain; charset=utf-8", headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": rfc5987_disposition(f"{text_id}.txt"),
            "Cache-Control": "private, no-store",
        })
    except service.MessageTextError as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())


@router.delete("/{text_id}")
def remove(flow_id: str, text_id: str, user: dict = Depends(get_current_user)):
    try:
        return service.remove(flow_id, text_id, user)
    except service.MessageTextError as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())
