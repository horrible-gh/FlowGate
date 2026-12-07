"""The card surface of a chat called from the mobile screen does not exist: its AI tool list has no card tool and the
card API answers exactly as an address that was never there. A PC chat reaches the routes' own checks, and the
document routes addressed by doc_id stay open to a mobile chat."""
import pytest

from flowgate.account.identity.tokens import client_device
from flowgate.interaction.chat.session import integration
from flowgate.workspace.document.repository import documents
from testkit.seed import help as help_seed

CARD_API = [
    ("POST", "/api/v2/chat/flows/{flow}/cards"),
    ("POST", "/api/v2/chat/flows/{flow}/runs"),
    ("GET", "/api/v2/chat/flows/{flow}/ai-options"),
    ("GET", "/api/v2/chat/flows/{flow}/nodes/n1/roles"),
    ("PATCH", "/api/v2/chat/flows/{flow}/nodes/n1/roles"),
    ("GET", "/api/v2/chat/flows/{flow}/recovery-basis"),
    ("POST", "/api/v2/chat/flows/{flow}/nodes/n1/retry"),
    ("POST", "/api/v2/chat/flows/{flow}/restart"),
    ("POST", "/api/v2/chat/flows/{flow}/nodes/n1/discard"),
    ("DELETE", "/api/v2/chat/flows/{flow}/nodes/n1/discard"),
    ("GET", "/api/v2/ai/flows/{flow}/canvas"),
    ("GET", "/api/v2/ai/flows/{flow}/runs/current"),
    ("GET", "/api/v2/chat/flows/{flow}/nodes/n1/slots/brief/document"),
    ("POST", "/api/v2/chat/flows/{flow}/nodes/n1/slots/brief/document/revisions"),
    ("GET", "/api/v2/chat/questions"),
    ("POST", "/api/v2/chat/questions/{chat}/items/q1/answers"),
]


@pytest.fixture
def screen_client(api_client, chat, admin_user):
    """``screen_client("mobile")`` -> the AI of ``chat`` called from that screen."""
    def make(device):
        conversation = documents.get_by_id(chat["doc_id"])
        return api_client(token=help_seed.issue(conversation, admin_user, scope="chat", client_device=device))

    return make


def test_mobile_run_is_offered_only_the_cardless_tools(store):
    base = {"action_scope": "chat", "chat_command_access": "edit", "chat_command_capability": True}

    mobile = {tool["name"] for tool in integration.provide_chat_tools({**base, "client_device": "mobile"})}
    desktop = {tool["name"] for tool in integration.provide_chat_tools({**base, "client_device": "desktop"})}

    assert mobile == set(client_device.CARDLESS_TOOLS)
    assert mobile < desktop
    assert {"place_flow_cards", "start_flow_run", "read_flow_canvas"} <= desktop - mobile


@pytest.mark.parametrize("method, path", CARD_API)
def test_card_api_answers_a_mobile_chat_as_an_unknown_address(screen_client, flow, chat, method, path):
    mobile_client = screen_client("mobile")

    response = mobile_client.request(method, path.format(flow=flow["group_id"], chat=chat["doc_id"]))
    unknown = mobile_client.get("/api/v2/chat/no/such/address")

    assert unknown.status_code == 404
    # byte-identical to an address that never existed: no code, no reason, nothing about the screen
    assert (response.status_code, response.content) == (unknown.status_code, unknown.content)


@pytest.mark.parametrize("method, path", CARD_API)
def test_card_api_still_reaches_its_own_checks_for_a_pc_chat(screen_client, flow, chat, method, path):
    desktop_client = screen_client("desktop")

    response = desktop_client.request(method, path.format(flow=flow["group_id"], chat=chat["doc_id"]))
    unknown = desktop_client.get("/api/v2/chat/no/such/address")

    assert (response.status_code, response.content) != (unknown.status_code, unknown.content)


def test_document_read_by_doc_id_is_open_to_a_mobile_chat(screen_client, chat):
    mobile_client = screen_client("mobile")

    response = mobile_client.get(f"/api/v2/chat/documents/{chat['doc_id']}")
    unknown = mobile_client.get("/api/v2/chat/no/such/address")

    assert (response.status_code, response.content) != (unknown.status_code, unknown.content)
