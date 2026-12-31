"""A module about to be renamed whose Flows hold message media: the rename request, the media and where it is kept."""
from __future__ import annotations

from testkit import seed
from testkit.seed import workspace_conversation as chats
from testkit.seed import workspace_project as workflows

OLD, NEW = "old", "fresh"
MEDIA = ["images", "texts", "audio"]
MEDIA_FOLDER = {"images": "message_images", "texts": "message_texts", "audio": "message_audio"}


def rename(client, project, new=NEW, module=OLD):
    return client.patch(f"/api/v1/projects/{project['project_id']}/modules/{module}", json={"name": new})


def group_number(flow):
    return flow["group_id"].rsplit(".", 1)[-1]


def renamed(flow):
    return flow["group_id"].replace(f".{OLD}.", f".{NEW}.")


def chat_flow(project, admin_user):
    flow = seed.flows.create_flow(project, module=OLD)
    return flow, seed.conversations.create_conversation(flow, admin_user, title="Planning chat")


def flow_media(storage_root, project, kind, flow_id, place="records"):
    folder = {"records": MEDIA_FOLDER[kind], "work": f"_{MEDIA_FOLDER[kind]}"}[place]
    return storage_root / place / folder / project["project_id"] / flow_id


def media_url(kind, flow_id, media_id):
    return f"/api/v1/flows/{flow_id}/message-{kind}/{media_id}/content"


def send_all_three(conversation, admin_user, text="pasted\r\ntext\n"):
    """One image, pasted text and audio of the Flow: ``{kind: (id, stored bytes)}``."""
    picture, sound = chats.png_bytes(2, 3), bytes(range(256))
    return {
        "images": (chats.upload_image(conversation, admin_user, picture)["image_id"], picture),
        "texts": (chats.upload_text(conversation, admin_user, text)["text_id"], text.encode("utf-8")),
        "audio": (chats.add_audio(conversation, admin_user, data=sound)["audio_id"], sound),
    }


def assert_served(client, flow_id, sent):
    for kind, (media_id, data) in sent.items():
        response = client.get(media_url(kind, flow_id, media_id))
        assert response.status_code == 200, (kind, response.text)
        assert response.content == data, kind


def worktree_git_cannot_move(project, flow, storage_root):
    workflows.enable_git(project)
    (storage_root / "src" / project["project_name"] / "branches" / "main").mkdir(parents=True)
    worktree = storage_root / "src" / project["project_name"] / "flows" / OLD / group_number(flow) / "flow"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
