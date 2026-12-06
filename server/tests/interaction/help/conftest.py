"""Fixtures of the interaction/help tests: a Flow and document, the worker token that reads help, callers of each kind."""
import pytest

from testkit import seed
from testkit.fakes.help import break_event_log  # noqa: F401 -- fixture
from testkit.seed import help as help_seed


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def document(flow, admin_user):
    """A note (``N``) of the Flow: the document the worker token is bound to."""
    return seed.documents.create_document(flow, admin_user, type_code="N")


@pytest.fixture
def worker_client(api_client, document, admin_user):
    """An AI worker: the edit token of ``document`` is the bearer."""
    return api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])


@pytest.fixture
def token_client(api_client, flow, admin_user):
    """``token_client("TR", scope="review", **options)`` -> a worker holding the ``scope`` token of a new document of
    that type in the Flow (``options`` go to the token service: ``continuation_locale``, ...)."""
    def make(type_code: str, scope: str = "edit", **options):
        return api_client(token=help_seed.document_token(flow, admin_user, type_code, scope=scope, **options))

    return make


@pytest.fixture
def chat_client(api_client, flow, admin_user):
    """``chat_client(mode="read")`` -> the AI of a new chat of the Flow in that chat mode (``read``/``execute``/``edit``)."""
    def make(mode: str = "read", **options):
        return api_client(token=help_seed.chat_token(flow, admin_user, mode=mode, **options))

    return make


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def stranger_client(api_client):
    """A caller whose bearer is not a token of this server."""
    return api_client(token="not-a-token-of-this-server")
