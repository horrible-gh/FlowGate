"""F172-11: the writer of a one-stage test card reads the TS authoring guide with its ``test_run`` token."""
import pytest

from flowgate.delivery.verify.runs import scenario_save

GUIDE = "/api/v1/help/items/authoring_guide"
ONE_STAGE = {"run_id": "run-1", "node_key": "n1", "stage": "result", "attempt_id": "att-1"}


def one_stage(monkeypatch, result):
    monkeypatch.setattr(scenario_save, "one_stage_attempt", lambda token: result)


def names_of(client) -> list:
    return [item["name"] for item in client.get("/api/v1/help").json()["items"]]


def test_one_stage_writer_reads_the_ts_guide_and_it_is_the_edit_token_guide(token_client, monkeypatch):
    one_stage(monkeypatch, ONE_STAGE)
    client = token_client("TS", scope="test_run")

    listed = client.get(GUIDE)
    guide = client.get(f"{GUIDE}/TS")

    assert "authoring_guide" in names_of(client)
    assert listed.status_code == 200 and [c["name"] for c in listed.json()["children"]] == ["TS"]
    assert guide.status_code == 200, guide.text
    body = guide.json()["content"]["body"]
    assert body.strip()
    assert body == token_client("TS", scope="edit").get(f"{GUIDE}/TS").json()["content"]["body"]


def test_two_stage_or_unmapped_test_run_token_does_not_see_the_guide(token_client, monkeypatch):
    one_stage(monkeypatch, None)
    client = token_client("TS", scope="test_run")

    assert "authoring_guide" not in names_of(client)
    assert client.get(GUIDE).status_code == 403
    assert client.get(f"{GUIDE}/TS").status_code in (403, 404)


def test_undecidable_attempt_opens_the_guide_to_the_test_run_ts_token(token_client, monkeypatch):
    def broken(token):
        raise RuntimeError("graph store unavailable")

    monkeypatch.setattr(scenario_save, "one_stage_attempt", broken)
    client = token_client("TS", scope="test_run")

    assert client.get(f"{GUIDE}/TS").status_code == 200


@pytest.mark.parametrize("type_code,scope", [("N", "test_run"), ("TR", "test_run"), ("TS", "review")])
def test_other_document_types_and_scopes_are_not_opened(token_client, monkeypatch, type_code, scope):
    one_stage(monkeypatch, ONE_STAGE)
    client = token_client(type_code, scope=scope)

    assert client.get(f"{GUIDE}/TS").status_code in (403, 404)


def test_test_run_ts_token_gets_no_other_authoring_item(token_client, monkeypatch):
    one_stage(monkeypatch, ONE_STAGE)
    client = token_client("TS", scope="test_run")

    assert client.get("/api/v1/help/items/design_template").status_code == 403
    assert client.get("/api/v1/help/items/submit/test_commands").status_code == 404
    assert client.get("/api/v1/help/items/submit/changed_files").status_code == 404
    assert client.get(f"{GUIDE}/TR").status_code == 404


@pytest.mark.parametrize("type_code", ["TS", "N", "TR"])
def test_authoring_tokens_keep_their_guide(token_client, monkeypatch, type_code):
    def never(token):
        raise AssertionError("an authoring token is not judged by its attempt")

    monkeypatch.setattr(scenario_save, "one_stage_attempt", never)
    client = token_client(type_code)

    assert client.get(f"{GUIDE}/{type_code}").status_code == 200
