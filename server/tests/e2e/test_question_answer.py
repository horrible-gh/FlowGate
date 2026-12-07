"""Scenario: an AI card asks a question, a person answers it and the card goes on with the answer."""
import json

from testkit import wait

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
WORK = {"client_key": "tmp_t", "node_type": "document", "doc_type": "T", "label": "Work"}
ANSWER = "Name the new file feature.txt."


def test_answered_question_lets_the_card_finish_with_the_answer(graph_run, ai_card, fake_cli, run_state, until_status,
                                                                start_run, failure_report):
    client, world, keys = graph_run([ROOT, WORK], [("tmp_r", "tmp_t")])
    flow_id, card = world["flow"]["group_id"], keys["tmp_t"]
    ai_card(client, world, card)
    fake_cli.steps([{"kind": "question", "title": "File name", "body": "Which file should the card add?"},
                    {"kind": "card_result", "body": "Done.\n", "files": {"feature.txt": "feature\n"}}])

    start_run(client, flow_id)

    def waiting_for_a_person():
        row = next((r for r in (run_state(client, flow_id) or {}).get("node_runs", []) if r["node_key"] == card), {})
        return row.get("question_state") == "awaiting_human"

    try:
        wait.until(waiting_for_a_person, timeout=40, message="the question did not reach a person")
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None
    asked = json.loads(fake_cli.invocations()[0]["response"])

    answered = client.post(f"/api/v1/q/{asked['doc_id']}/items/{asked['added_item_ids'][0]}/answers",
                           json_body={"body": ANSWER})

    assert answered.status_code == 200, answered.text
    try:
        until_status(client, flow_id, card, "done", timeout=60)
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None
    calls = fake_cli.invocations()
    assert [call["step"]["kind"] for call in calls] == ["question", "card_result"]
    assert ANSWER in calls[1]["prompt"]
