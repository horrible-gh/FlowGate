"""POST /ai-invoke/start: the whole prompt the worker of each scope receives.

``mentions/<name>.txt`` holds the prompt with the values of one run (token, folders, dates, commits) replaced.
"""
import re
from pathlib import Path

import pytest

from testkit import seed, wait
from testkit.fakes.ai_start_request import conflict_commits, scene, start_engine  # noqa: F401  (fixtures)

MENTIONS = Path(__file__).with_name("mentions")
RUN_VALUES = (
    (re.compile(r"fg-probe:[0-9a-f]{10}"), "fg-probe:<probe>"),
    (re.compile(r"trun_\d{8}_"), "trun_<date>_"),
    (re.compile(r'"target_sha":"[0-9a-f]+"'), '"target_sha":"<sha>"'),
)
LOGGER = "flowgate.ai.invoke.routes"
MENTION_LIMIT = 500_000


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user, project_id="mentions")


def recorded(prompt, run):
    """``prompt`` as its file holds it."""
    for value, name in ((run["raw_token"], "<token>"), (run["token_scratch_dir"], "<scratch>"),
                        (run["token_id"], "<token-id>")):
        prompt = prompt.replace(value, name)
    for pattern, name in RUN_VALUES:
        prompt = pattern.sub(name, prompt)
    return prompt + "\n"


REQUESTS = {
    "new": lambda scene: scene.request("new"),
    "edit": lambda scene: scene.request("edit", messages=["Keep the totals in cents."]),
    "workflow_decide": lambda scene: scene.request("workflow_decide"),
    "chat": lambda scene: scene.request("chat"),
    "rework": lambda scene: scene.request("rework", reject_reason="The tax rule is missing."),
    "vr_correction": lambda scene: scene.request("vr_correction"),
    "next_step_message": lambda scene: scene.request(
        "next_step_message", messages=["Start with the API.", "Then the screen."],
        selected_docs=[scene.document["doc_id"]]),
    "design_handoff": lambda scene: scene.request("design_handoff", design_types=["DB", "API"]),
    "review": lambda scene: scene.request("review"),
    "failure_origin_review": lambda scene: scene.request("failure_origin_review"),
    "resolve_conflict": lambda scene: scene.request("resolve_conflict", messages=["Keep both lines."]),
    "workflow_sequence_edit": lambda scene: scene.request("workflow_sequence_edit"),
    "test_run": lambda scene: scene.request("test_run"),
    "resolve_base_dirty": lambda scene: scene.request("resolve_base_dirty"),
    "new_continuous": lambda scene: scene.chain(),
    "new_question_phase": lambda scene: scene.chain(continuation_review_mode=True),
    "workflow_decide_continuous": lambda scene: scene.request(
        "workflow_decide", mode="continuous", continuation_target_seq=-1),
}


@pytest.mark.parametrize("name", REQUESTS)
def test_worker_receives_the_recorded_mention(client, scene, provider, provider_process, name):  # noqa: F811
    runs = []
    provider_process.exits(0, work=lambda run: runs.append(dict(run)))

    response = client.post("/api/v1/ai-invoke/start", json=REQUESTS[name](scene), headers={"X-Locale": "en"})

    assert response.status_code == 200, response.json()
    wait.until(lambda: runs, timeout=10, message="the run did not reach its provider")
    assert recorded(provider_process.prompts[0], runs[0]) == (MENTIONS / f"{name}.txt").read_text(encoding="utf-8")


def test_mention_without_a_locale_is_korean(client, scene, provider, provider_process):  # noqa: F811
    response = client.post("/api/v1/ai-invoke/start", json=scene.request("resolve_base_dirty"))

    assert response.status_code == 200, response.json()
    wait.until(lambda: provider_process.calls, timeout=10)
    title = "## " + "".join(map(chr, (0xAE30, 0xC900, 0x20, 0xBE0C, 0xB79C, 0xCE58)))
    assert provider_process.prompts[0].startswith(title)


def test_conflict_mention_takes_the_commit_list_only_when_it_fits(client, scene, start_engine,  # noqa: F811
                                                                  conflict_commits, caplog):  # noqa: F811
    request = scene.request("resolve_conflict", messages=["Keep both lines."])
    assert client.post("/api/v1/ai-invoke/start", json=request, headers={"X-Locale": "en"}).status_code == 200
    build = start_engine.calls[0]["mention_builder"]

    plain = build("tok-raw", "/scratch")
    conflict_commits.text = "abc1234 Round the totals"
    listed = build("tok-raw", "/scratch")
    conflict_commits.text = "x" * MENTION_LIMIT
    caplog.clear()
    dropped = build("tok-raw", "/scratch")

    assert listed.replace("\n\nabc1234 Round the totals", "", 1) == plain
    assert listed.index("Keep both lines.") < listed.index("abc1234 Round the totals")
    assert dropped == plain
    assert [(record.name, record.levelname, record.getMessage()) for record in caplog.records
            if record.name == LOGGER] == [
        (LOGGER, "WARNING", "resolve_conflict commit list dropped: over limit group=mentions.none.0001 merge="
                            f"{request['merge_id']}")]
