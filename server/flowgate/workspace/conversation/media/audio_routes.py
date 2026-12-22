"""Session-authenticated audio upload/playback/delete routes."""
from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from flowgate.workspace.conversation.media import audio as service
from flowgate.workspace.project.repository import groups
from flowgate.workspace.voice.routes import guard

router = APIRouter(prefix="/flows/{flow_id}/message-audio", tags=["MessageAudio"], route_class=FlowUploadRoute)


@router.post("")
@of_flow(lambda request: groups.get_by_id(request.path_params["flow_id"]))
@guard
def upload(flow_id: str, file: UploadFile = File(...), service_id: str | None = Form(None, alias="service"),
           model: str | None = Form(None), user=Depends(get_current_user)):
    return service.upload(flow_id, file, user, service_id, model)


@router.get("/{audio_id}/content")
@guard
def content(flow_id: str, audio_id: str, user=Depends(get_current_user)):
    return FileResponse(service.content(flow_id, audio_id, user), media_type="audio/mp4",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.delete("/{audio_id}")
@guard
def remove(flow_id: str, audio_id: str, user=Depends(get_current_user)):
    return service.remove(flow_id, audio_id, user)
