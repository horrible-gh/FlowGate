"""The AI provider of a workflow step: saved by ``PATCH /api/v1/workflow/sequence``, shown by ``GET /api/v1/workflow/{doc_id}/sequence``
and ``GET /api/v1/workflow/sequence?doc_id=``, carried by the report step the server adds, kept when an edit leaves the keys out,
cleared by an explicit null and handed to the worker by ``POST /api/v1/workflow/sequence-edit-request``."""
import pytest

from flowgate.flow.workflow.decision import service
from testkit import seed

PROVIDER = "plan-provider"
NAME = "Plan Provider"
STEP = {"type": "T", "label": "Build", "provider_id": PROVIDER, "provider_display_name": NAME}


def edit(client, doc, items, **extra):
    return client.patch("/api/v1/workflow/sequence", json={"doc_id": doc["doc_id"], "items": items, **extra})


def rows(client, doc):
    return client.get(f"/api/v1/workflow/{doc['doc_id']}/sequence").json()["sequence"]


def providers(client, doc):
    return [(row["type"], row["provider_id"], row["provider_display_name"]) for row in rows(client, doc)]


# ── saved and read back ──

def test_a_provider_that_is_not_registered_is_saved_with_the_name_it_had_and_marked_unregistered(client, decided):
    response = edit(client, decided, [STEP])

    assert response.status_code == 200, response.text
    step = rows(client, decided)[0]
    assert (step["provider_id"], step["provider_display_name"], step["provider_registered"]) == (PROVIDER, NAME, False)


def test_a_registered_provider_shows_its_current_name_instead_of_the_saved_one(client, decided):
    registered = seed.providers.register_provider(name="Current Name")

    edit(client, decided, [{**STEP, "provider_id": registered["id"], "provider_display_name": "Old Snapshot"}])

    step = rows(client, decided)[0]
    assert (step["provider_id"], step["provider_display_name"], step["provider_registered"]) == (
        registered["id"], "Current Name", True)


def test_a_step_without_a_provider_has_all_three_fields_empty(client, decided):
    step = rows(client, decided)[0]

    assert (step["provider_id"], step["provider_display_name"], step["provider_registered"]) == (None, None, None)


def test_the_query_form_of_the_sequence_read_carries_the_provider_fields_too(client, decided):
    edit(client, decided, [STEP])

    response = client.get(f"/api/v1/workflow/sequence?doc_id={decided['doc_id']}")

    assert response.status_code == 200, response.text
    step = response.json()["items"][0]
    assert {"note", "source_doc_id", "source_revision_no", "provider_id", "provider_display_name",
            "provider_registered"} <= set(step)
    assert (step["provider_id"], step["provider_registered"]) == (PROVIDER, False)


def test_the_report_step_the_server_adds_takes_the_provider_of_its_instruction(client, decided):
    edit(client, decided, [STEP])

    assert providers(client, decided) == [("T", PROVIDER, NAME), ("TR", PROVIDER, NAME)]


def test_the_server_assembled_test_report_never_gets_a_provider(client, decided):
    edit(client, decided, [{**STEP, "type": "TS", "label": "Scenario"}])

    assert providers(client, decided) == [("TS", PROVIDER, NAME), ("TSR", None, None)]


# ── an edit that leaves the keys out, or clears them ──

def test_an_edit_that_leaves_the_provider_keys_out_keeps_what_the_step_had(client, decided):
    edit(client, decided, [STEP])

    response = edit(client, decided, [{"type": "T", "label": "Build", "note": "only the note changed"}])

    assert response.status_code == 200, response.text
    assert providers(client, decided) == [("T", PROVIDER, NAME), ("TR", PROVIDER, NAME)]
    assert rows(client, decided)[0]["note"] == "only the note changed"


def test_an_explicit_null_provider_clears_it_on_the_step_and_its_report(client, decided):
    edit(client, decided, [STEP])

    response = edit(client, decided, [{"type": "T", "label": "Build", "provider_id": None}])

    assert response.status_code == 200, response.text
    assert providers(client, decided) == [("T", None, None), ("TR", None, None)]


def test_two_steps_with_the_same_type_and_label_get_no_guessed_provider_back(client, decided):
    edit(client, decided, [STEP, {**STEP, "provider_id": "other-provider", "provider_display_name": "Other"}])

    edit(client, decided, [{"type": "T", "label": "Build"}, {"type": "T", "label": "Build"}])

    assert providers(client, decided) == [("T", None, None), ("TR", None, None), ("T", None, None), ("TR", None, None)]


def test_a_step_that_names_its_row_gets_that_rows_provider_back(client, decided):
    edit(client, decided, [STEP, {"type": "T", "label": "Test", "provider_id": "other-provider", "provider_display_name": "Other"}])
    second = [row for row in rows(client, decided) if row["label"] == "Test"][0]

    edit(client, decided, [{"type": "T", "label": "Test", "item_id": second["id"]}])

    assert providers(client, decided) == [("T", "other-provider", "Other"), ("TR", "other-provider", "Other")]


# ── what is refused ──

@pytest.mark.parametrize("payload,detail", [
    ({"provider_id": "bad id", "provider_display_name": "Bad"}, "provider_id_format_invalid"),
    ({"provider_id": None, "provider_display_name": "Orphan"}, "provider_display_name requires provider_id"),
    ({"provider_id": "valid", "provider_display_name": "x" * 192}, "provider_display_name_too_long"),
])
def test_a_malformed_provider_is_refused_at_the_index_of_its_row_and_nothing_is_saved(client, decided, payload, detail):
    response = edit(client, decided, [{"type": "T", "label": "valid"}, {"type": "T", "label": "bad", **payload}])

    assert response.status_code == 422, response.text
    assert response.json() == {"error": "invalid_sequence_item", "detail": detail, "item_index": 1}
    assert providers(client, decided) == [("T", None, None), ("TR", None, None)]


def test_a_provider_id_is_cleaned_of_control_characters_and_blanks(client, decided):
    edit(client, decided, [{**STEP, "provider_id": "  plan-provider\t", "provider_display_name": "  Plan Provider \n"}])

    assert providers(client, decided)[0] == ("T", PROVIDER, NAME)


# ── what the worker is handed ──

def test_the_sequence_edit_request_hands_the_worker_the_stored_provider(client, decided):
    edit(client, decided, [STEP])

    response = client.post("/api/v1/workflow/sequence-edit-request", json={"doc_id": decided["doc_id"]},
                           headers={"x-locale": "en"})

    assert response.status_code == 201, response.text
    mention = response.json()["mention"]
    assert PROVIDER in mention and NAME in mention and '"provider_id"' in mention


# ── the shared provider view ──

def test_the_provider_view_tells_registered_from_unregistered_from_unreadable():
    view = {"readable": True, "providers": {PROVIDER: {"id": PROVIDER, "name": "Current Name"}}}

    active = service.resolve_row_provider(PROVIDER, "Old Snapshot", view)
    gone = service.resolve_row_provider(PROVIDER, "Old Snapshot", {"readable": True, "providers": {}})
    unreadable = service.resolve_row_provider(PROVIDER, "Old Snapshot", {"readable": False, "providers": {}})
    nameless = service.resolve_row_provider(PROVIDER, None, {"readable": True, "providers": {}})
    none = service.resolve_row_provider(None, "Orphan", view)

    assert (active["provider_registered"], active["provider_display_name"]) == (True, "Current Name")
    assert (gone["provider_registered"], gone["provider_display_name"]) == (False, "Old Snapshot")
    assert (unreadable["provider_registered"], unreadable["provider_display_name"]) == (None, "Old Snapshot")
    assert nameless["provider_display_name"] == PROVIDER
    assert none == {"provider_id": None, "provider_display_name": None, "provider_registered": None}
