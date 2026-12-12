"""Scenario: the review AI sends a card result back with a finding; the card AI reworks it and the second review passes."""
ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
WORK = {"client_key": "tmp_t", "node_type": "document", "doc_type": "T", "label": "Work"}
FINDING = "Add a test for the feature file."


def test_review_with_findings_is_followed_by_a_rework_and_a_passing_review(graph_run, ai_card, fake_cli, until_status,
                                                                          start_run, failure_report):
    client, world, keys = graph_run([ROOT, WORK], [("tmp_r", "tmp_t")])
    flow_id, card = world["flow"]["group_id"], keys["tmp_t"]
    ai_card(client, world, card, review_count=2)
    fake_cli.steps([
        {"kind": "card_result", "body": "First version.\n", "files": {"feature.txt": "one\n"}},
        {"kind": "review", "verdict": "issues", "findings": [{"locus": "feature.txt", "note": FINDING}]},
        {"kind": "card_result", "body": "Second version.\n", "files": {"feature.txt": "two\n"}},
        {"kind": "review", "verdict": "pass", "comment": "Fixed."},
    ])

    start_run(client, flow_id)
    try:
        until_status(client, flow_id, card, "done", timeout=60)
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None

    calls = fake_cli.invocations()
    assert [call["step"]["kind"] for call in calls] == ["card_result", "review", "card_result", "review"], calls
    assert all(call["status"] in (200, 201) for call in calls), calls
    assert FINDING in calls[2]["prompt"]
