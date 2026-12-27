"""The test case window of a Flow: one list of the cases of all its test cards, and changes that reach the cards that
have not ended only."""
import pytest

from flowgate.delivery.verify.repository import flow_case_store, scenario_store
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import (  # noqa: F401 -- fixtures
    card_flow, card_project, chat_runs, chat_session, outsider, viewer)
from testkit.seed import cards, flow_case_cards, tokens

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
CODE = {"check_method": "code", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}


@pytest.fixture
def flow_id(card_flow):  # noqa: F811
    return card_flow["group_id"]


@pytest.fixture
def nodes(card_flow, admin_user):  # noqa: F811
    """Three test cards, the numbers going up."""
    return cards.add_cards(card_flow, admin_user, ["First", "Second", "Third"], node_type="document", doc_type="TS")


@pytest.fixture
def client(api_client, admin_user):
    return api_client(admin_user)


@pytest.fixture
def register(flow_id, admin_user):
    def make(node, title, label="TC-001", **fields):
        scenario, _ = service.ensure_scenario(flow_id, node["node_key"], by=admin_user["user_id"])
        return service.register_cases(scenario, [{"case_label": label, "title": title, **MANUAL, **fields}], by="ai")[0]
    return make


@pytest.fixture
def lines(client, flow_id):
    """``lines()``: the list as ``{title: line}``."""
    def read():
        shown = client.get(f"/api/v1/flows/{flow_id}/test-cases").json()["cases"]
        assert len({line["title"] for line in shown}) == len(shown)
        return {line["title"]: line for line in shown}
    return read


@pytest.fixture
def change(client, flow_id):
    """``change(key, **fields)``: the answer of a change made on the line as it is now."""
    def send(key, **fields):
        now = client.get(f"/api/v1/flows/{flow_id}/test-cases/{key}").json()["case"]
        return client.patch(f"/api/v1/flows/{flow_id}/test-cases/{key}",
                            json={"expected_revision": now["revision"], **fields})
    return send


def _seq(case):
    return scenario_store.get_scenario(case["scenario_id"])["change_seq"]


def test_the_same_title_is_one_line_with_the_content_of_the_newest_card(client, flow_id, nodes, register, lines):
    old = register(nodes[0], "Sign  in ")
    new = register(nodes[1], " Sign in", "E-7", **{**CODE, "timeout_sec": 90})
    removed = register(nodes[2], "Gone")
    service.remove_case(removed, by="tester")

    listed = client.get(f"/api/v1/flows/{flow_id}/test-cases")

    assert listed.status_code == 200 and listed.json()["flow_id"] == flow_id and listed.json()["groups"] == []
    [line] = listed.json()["cases"]
    assert (line["check_method"], line["timeout_sec"], line["group_id"]) == ("code", 90, None)
    assert [(card["case_id"], card["case_label"], card["card_title"], card["ended"]) for card in line["cards"]] == [
        (new["case_id"], "E-7", "Second", False), (old["case_id"], "TC-001", "First", False)]
    assert line["cards"][0]["card_no"] > line["cards"][1]["card_no"]
    whole = client.get(f"/api/v1/flows/{flow_id}/test-cases/{old['case_id']}")
    assert whole.status_code == 200 and whole.json()["case"]["run_command"] == CODE["run_command"]
    assert isinstance(whole.json()["case"]["revision"], int)
    assert flow_case_store.list_flow_cases(flow_id) == []        # reading stores nothing


def test_the_cases_of_a_deleted_card_leave_the_list(card_flow, nodes, register, lines, admin_user):  # noqa: F811
    register(nodes[0], "Kept")
    register(nodes[1], "Deleted with its card")

    flow_case_cards.delete_card(card_flow, admin_user, nodes[1]["node_key"])

    assert list(lines()) == ["Kept"]


def test_a_change_reaches_the_open_cards_and_leaves_the_ended_one(card_flow, nodes, register, lines,  # noqa: F811
                                                                 change):
    ended = register(nodes[1], "Sign in", expected="from the ended card")
    open_case = register(nodes[0], "Sign in", "E-1", expected="old", input="own input")
    flow_case_cards.end_card(card_flow, nodes[1]["node_key"])
    seq = _seq(ended), _seq(open_case)

    changed = change(ended["case_id"], title="Log in", expected="two lists")

    assert changed.status_code == 200, changed.text
    case = changed.json()["case"]
    assert (case["title"], case["expected"], [card["ended"] for card in case["cards"]]) == (
        "Log in", "two lists", [True, False])
    kept, now = scenario_store.get_case(ended["case_id"]), scenario_store.get_case(open_case["case_id"])
    assert kept == {**ended, "flow_case_id": case["key"]} and _seq(ended) == seq[0]
    assert (now["title"], now["expected"], now["input"], now["definition_version"]) == (
        "Log in", "two lists", "own input", 2)
    assert _seq(open_case) == seq[1] + 1 and now["flow_case_id"] == case["key"]
    assert lines()["Log in"]["key"] == case["key"]


def test_a_card_inside_a_subflow_is_in_the_list(card_flow, admin_user, register, lines):  # noqa: F811
    node = flow_case_cards.card_in_subflow(card_flow, admin_user)
    case = register(node, "Sign in")

    [card] = lines()["Sign in"]["cards"]

    assert (card["case_id"], card["card_title"]) == (case["case_id"], "Inside")


def test_a_discarded_card_is_listed_and_takes_no_change(client, flow_id, nodes, register, change):
    discarded, open_case = register(nodes[1], "Sign in"), register(nodes[0], "Sign in")
    done = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[1]['node_key']}/discard", json={})
    assert done.status_code == 200, done.text

    changed = change(open_case["case_id"], expected="two lists").json()["case"]

    assert (changed["expected"], len(changed["cards"])) == ("two lists", 2)
    assert scenario_store.get_case(discarded["case_id"]) == {**discarded, "flow_case_id": changed["key"]}
    assert scenario_store.get_case(open_case["case_id"])["expected"] == "two lists"


def test_the_key_from_before_the_first_change_still_finds_the_line(client, flow_id, nodes, register, change):
    case = register(nodes[0], "Sign in")
    key = change(case["case_id"], title="Log in").json()["case"]["key"]
    service.remove_case(scenario_store.get_case(case["case_id"]), by="tester")

    again = client.get(f"/api/v1/flows/{flow_id}/test-cases/{case['case_id']}").json()["case"]

    assert key != case["case_id"] and (again["key"], again["cards"]) == (key, [])


def test_a_later_change_in_the_card_wins_and_the_title_of_the_window_stays(nodes, register, change, lines, client,
                                                                          flow_id):
    case = register(nodes[0], "Sign in")
    assert change(case["case_id"], title="Log in", expected="from the window").status_code == 200

    service.update_case(scenario_store.get_case(case["case_id"]), {
        "title": "Renamed in the card", "expected": "from the card", "expected_definition_version": 2}, by="ai")

    now = client.get(f"/api/v1/flows/{flow_id}/test-cases/{case['case_id']}").json()["case"]
    assert (now["title"], now["expected"]) == ("Log in", "from the card")


def test_a_new_card_with_the_title_an_ended_card_kept_joins_the_renamed_line(card_flow, nodes, register,  # noqa: F811
                                                                            change, lines):
    old = register(nodes[0], "Sign in")
    flow_case_cards.end_card(card_flow, nodes[0]["node_key"])
    assert change(old["case_id"], title="Log in").status_code == 200

    new = register(nodes[1], "Sign in")

    assert [card["case_id"] for card in lines()["Log in"]["cards"]] == [new["case_id"], old["case_id"]]


def test_lines_renamed_to_one_title_in_a_card_become_one_at_the_next_change(client, flow_id, nodes, register, lines):
    first, second = register(nodes[0], "One"), register(nodes[1], "Two")
    group = client.post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": "Login"}).json()["group"]
    for case in (first, second):
        assert client.post(f"/api/v1/flows/{flow_id}/test-case-groups/assign",
                           json={"keys": [case["case_id"]], "group_id": group["group_id"]}).status_code == 200
    keys = [line["key"] for line in lines().values()]
    service.update_case(scenario_store.get_case(second["case_id"]), {"title": "One"}, by="ai")
    assert len(lines()["One"]["cards"]) == 2

    moved = client.post(f"/api/v1/flows/{flow_id}/test-case-groups/assign", json={"keys": keys, "group_id": None})

    assert moved.status_code == 200 and lines()["One"]["group_id"] is None
    assert {scenario_store.get_case(case["case_id"])["flow_case_id"] for case in (first, second)} == {
        lines()["One"]["key"]}
    assert {client.get(f"/api/v1/flows/{flow_id}/test-cases/{key}").json()["case"]["key"] for key in keys} == {
        lines()["One"]["key"]}


def test_cards_given_one_title_are_one_line_under_the_title_of_the_window(client, flow_id, nodes, register, change,
                                                                         lines):
    first, second = register(nodes[0], "A"), register(nodes[1], "B")
    assert change(second["case_id"], expected="two lists").status_code == 200
    renamed = change(first["case_id"], title="C").json()["case"]["key"]

    service.update_case(scenario_store.get_case(first["case_id"]), {"title": " B "}, by="ai")

    [line] = lines().values()
    assert (line["title"], {card["case_id"] for card in line["cards"]}) == (
        "C", {first["case_id"], second["case_id"]})
    for key in (renamed, first["case_id"], second["case_id"]):
        assert client.get(f"/api/v1/flows/{flow_id}/test-cases/{key}").json()["case"]["title"] == "C"
    taken = client.post(f"/api/v1/flows/{flow_id}/test-cases", json={"title": "B", **MANUAL})
    assert (taken.status_code, taken.json()["error"]) == (409, "flow_case_title_taken")


@pytest.mark.parametrize("copied", [False, True])
def test_the_key_of_a_removed_case_finds_the_line_after_it_is_renamed(client, flow_id, nodes, register, change, lines,
                                                                     copied):
    first = register(nodes[0], "Before" if copied else "Sign in")
    if copied:                               # its Flow case is made for the copy only, and has the title of that time
        put = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[2]['node_key']}/test-cases",
                          json={"keys": [first["case_id"]]}).json()["added"]
        service.remove_case(scenario_store.get_case(put[0]), by="tester")
        service.update_case(scenario_store.get_case(first["case_id"]), {"title": "Sign in"}, by="ai")
    second = register(nodes[1], "Sign in")
    [line] = lines().values()
    assert copied or line["key"] == first["case_id"]
    service.remove_case(scenario_store.get_case(first["case_id"]), by="tester")
    removed = scenario_store.get_case(first["case_id"])

    assert change(line["key"], title="Log in").status_code == 200

    for key in (line["key"], first["case_id"], second["case_id"]):
        again = client.get(f"/api/v1/flows/{flow_id}/test-cases/{key}")
        assert again.status_code == 200, again.text
        assert [card["case_id"] for card in again.json()["case"]["cards"]] == [second["case_id"]]
    now = scenario_store.get_case(first["case_id"])
    assert {**now, "flow_case_id": None} == {**removed, "flow_case_id": None}


def test_a_case_only_put_in_a_card_leaves_the_list_with_its_cards(client, flow_id, nodes, register, lines):
    cases = {title: register(nodes[0], title, label) for title, label in (("Copied", "TC-001"), ("Grouped", "TC-002"))}
    group = client.post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": "Login"}).json()["group"]
    assert client.post(f"/api/v1/flows/{flow_id}/test-case-groups/assign", json={
        "keys": [cases["Grouped"]["case_id"]], "group_id": group["group_id"]}).status_code == 200
    put = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[1]['node_key']}/test-cases",
                      json={"keys": [case["case_id"] for case in cases.values()]})
    assert put.status_code == 200 and len(lines()["Copied"]["cards"]) == 2, put.text
    key = lines()["Copied"]["key"]

    for case_id in (*put.json()["added"], *(case["case_id"] for case in cases.values())):
        service.remove_case(scenario_store.get_case(case_id), by="tester")

    assert {title: line["cards"] for title, line in lines().items()} == {"Grouped": []}
    assert client.get(f"/api/v1/flows/{flow_id}/test-cases/{key}").status_code == 404
    assert client.delete(f"/api/v1/flows/{flow_id}/test-case-groups/{group['group_id']}").status_code == 200
    assert lines()["Grouped"]["group_id"] is None


def test_a_line_of_two_flow_cases_is_in_no_group_after_its_group_is_deleted(client, flow_id, nodes, register, lines):
    first, second = register(nodes[0], "One"), register(nodes[1], "Two")
    for case, name in ((first, "Shown"), (second, "Hidden")):
        group = client.post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": name}).json()["group"]
        assert client.post(f"/api/v1/flows/{flow_id}/test-case-groups/assign", json={
            "keys": [case["case_id"]], "group_id": group["group_id"]}).status_code == 200
    service.update_case(scenario_store.get_case(second["case_id"]), {"title": "One"}, by="ai")
    [line] = lines().values()

    deleted = client.delete(f"/api/v1/flows/{flow_id}/test-case-groups/{line['group_id']}")

    assert deleted.status_code == 200 and lines()["One"]["group_id"] is None
    assert len(client.get(f"/api/v1/flows/{flow_id}/test-cases").json()["groups"]) == 1


def test_only_a_change_of_what_is_there_now_is_taken(client, flow_id, nodes, register, change):
    case = register(nodes[0], "Sign in")
    other = register(nodes[0], "Other", "TC-002")
    seen = client.get(f"/api/v1/flows/{flow_id}/test-cases/{case['case_id']}").json()["case"]["revision"]
    same = change(case["case_id"], title="Sign in", expected="a list", run_command="")
    assert same.status_code == 200 and flow_case_store.list_flow_cases(flow_id) == []
    service.update_case(case, {"expected": "changed", "expected_definition_version": 1}, by="ai")

    late = client.patch(f"/api/v1/flows/{flow_id}/test-cases/{case['case_id']}",
                        json={"expected": "mine", "expected_revision": seen})

    assert late.status_code == 409 and late.json()["error"] == "flow_case_conflict"
    for body, status, code in (
            ({"title": " Other "}, 409, "flow_case_title_taken"), ({"title": " "}, 422, "invalid_case"),
            ({"check_method": "by eye"}, 422, "invalid_case"), ({"input": ["a"]}, 422, "invalid_case")):
        refused = change(case["case_id"], **body)
        assert (refused.status_code, refused.json()["error"]) == (status, code), refused.text
    assert flow_case_store.list_flow_cases(flow_id) == []
    assert scenario_store.get_case(other["case_id"])["flow_case_id"] is None


def test_a_case_is_added_put_in_cards_and_deleted_only_while_no_card_has_it(client, flow_id, nodes, register, lines):
    group = client.post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": "Login"}).json()["group"]
    added = client.post(f"/api/v1/flows/{flow_id}/test-cases",
                        json={"title": " Sign  in", **MANUAL, "group_id": group["group_id"]})
    assert added.status_code == 201, added.text
    line = added.json()["case"]
    assert (line["title"], line["group_id"], line["cards"], line["case_procedure"]) == (
        "Sign in", group["group_id"], [], "open the page")
    twice = client.post(f"/api/v1/flows/{flow_id}/test-cases", json={"title": "Sign in", **MANUAL})
    assert (twice.status_code, twice.json()["error"]) == (409, "flow_case_title_taken")
    service.remove_case(register(nodes[0], "Removed", "TC-004"), by="tester")
    held = register(nodes[0], "Held", "TC-002")

    put = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[0]['node_key']}/test-cases",
                      json={"keys": [line["key"], held["case_id"]]})
    fresh = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[1]['node_key']}/test-cases",
                        json={"keys": [line["key"]]})

    assert put.status_code == 200 and put.json()["skipped"] == [held["case_id"]], put.text
    made, = put.json()["added"]
    case = scenario_store.get_case(made)
    assert (case["case_label"], case["title"], case["expected"], case["flow_case_id"]) == (
        "TC-005", "Sign in", "a list", line["key"])
    assert fresh.status_code == 200 and scenario_store.get_case(fresh.json()["added"][0])["case_label"] == "TC-001"
    assert scenario_store.list_runs(made) == []
    used = client.delete(f"/api/v1/flows/{flow_id}/test-cases/{line['key']}")
    assert (used.status_code, used.json()["error"]) == (409, "flow_case_in_use")
    for case_id in (made, fresh.json()["added"][0]):
        service.remove_case(scenario_store.get_case(case_id), by="tester")
    assert client.delete(f"/api/v1/flows/{flow_id}/test-cases/{line['key']}").json() == {"ok": True}
    assert list(lines()) == ["Held"]
    gone = client.get(f"/api/v1/flows/{flow_id}/test-cases/{line['key']}")
    assert (gone.status_code, gone.json()["error"]) == (404, "flow_case_not_found")


def test_an_ended_card_takes_no_case_and_nothing_is_stored(client, card_flow, flow_id, nodes, register):  # noqa: F811
    case = register(nodes[0], "Sign in")
    flow_case_cards.end_card(card_flow, nodes[1]["node_key"])

    refused = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[1]['node_key']}/test-cases",
                          json={"keys": [case["case_id"]]})
    unknown = client.post(f"/api/v1/flows/{flow_id}/nodes/{nodes[2]['node_key']}/test-cases",
                          json={"keys": [case["case_id"], "tfc_none"]})

    assert (refused.status_code, refused.json()["error"]) == (409, "card_ended")
    assert (unknown.status_code, unknown.json()["error"]) == (404, "flow_case_not_found")
    assert [scenario_store.get_scenario_for_card(flow_id, node["node_key"]) for node in nodes[1:]] == [None, None]


def test_groups_are_made_renamed_and_deleted_and_their_cases_stay(client, flow_id, nodes, register, lines):
    case = register(nodes[0], "Sign in")
    made = client.post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": " Log  in "})
    assert made.status_code == 201 and made.json()["group"]["name"] == "Log in", made.text
    group_id = made.json()["group"]["group_id"]
    assert client.post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": "Lists"}).status_code == 201
    for body, status, code in (({"name": "Lists"}, 409, "flow_case_group_name_taken"), ({}, 422, "invalid_case")):
        refused = client.patch(f"/api/v1/flows/{flow_id}/test-case-groups/{group_id}", json=body)
        assert (refused.status_code, refused.json()["error"]) == (status, code), refused.text
    renamed = client.patch(f"/api/v1/flows/{flow_id}/test-case-groups/{group_id}", json={"name": "Accounts"})
    assert renamed.json() == {"ok": True, "group": {"group_id": group_id, "name": "Accounts"}}
    nowhere = client.post(f"/api/v1/flows/{flow_id}/test-case-groups/assign",
                          json={"keys": [case["case_id"]], "group_id": "tfg_none"})
    assert (nowhere.status_code, nowhere.json()["error"]) == (404, "flow_case_group_not_found")

    put = client.post(f"/api/v1/flows/{flow_id}/test-case-groups/assign",
                      json={"keys": [case["case_id"]], "group_id": group_id})
    assert put.status_code == 200 and lines()["Sign in"]["group_id"] == group_id, put.text
    after = scenario_store.get_case(case["case_id"])
    assert after == {**case, "flow_case_id": lines()["Sign in"]["key"]}

    assert client.delete(f"/api/v1/flows/{flow_id}/test-case-groups/{group_id}").json() == {"ok": True}
    assert lines()["Sign in"]["group_id"] is None


def test_who_may_read_and_change_the_flow_cases(api_client, flow_id, nodes, register, admin_user,  # noqa: F811
                                               outsider, viewer, chat_session):  # noqa: F811
    case = register(nodes[0], "Sign in")
    anchor = documents.get_by_id(scenario_store.get_scenario(case["scenario_id"])["anchor_doc_id"])
    card_ai = tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"]
    path, new = f"/api/v1/flows/{flow_id}/test-cases", {"title": "New", **MANUAL}

    assert api_client(outsider).get(path).status_code == 403
    assert api_client(token=card_ai).get(path).status_code == 403
    assert api_client(token=card_ai).post(path, json=new).status_code == 403
    reader = api_client(viewer)
    assert (reader.get(path).status_code, reader.post(path, json=new).status_code) == (200, 403)
    reading = api_client(token=chat_session("read_only")["raw"])
    assert (reading.get(path).status_code, reading.post(path, json=new).status_code) == (200, 403)
    group = api_client(admin_user).post(f"/api/v1/flows/{flow_id}/test-case-groups", json={"name": "G"}).json()["group"]
    added = api_client(token=chat_session("execute")["raw"]).post(path, json={**new, "group_id": group["group_id"]})
    assert added.status_code == 201, added.text
