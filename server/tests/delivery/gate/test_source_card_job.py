"""The job that makes the card of source changes no card made: one job for each card, the same one when asked again."""
import pytest

from flowgate.delivery.gate.jobs import store as jobs

START, WORK, PULL, MORE_WORK = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)


@pytest.fixture
def ask(flow):
    def ask(start_head, end_head, card, *, origin="chat", origin_id="run-1"):
        request = {"group_id": flow["group_id"], "origin": origin, "origin_id": origin_id, "start_head": start_head,
                   "end_head": end_head, "card": card}
        return jobs.create_or_get_job(jobs.SOURCE_CARD_CREATE, flow["project_id"], request, group_id=flow["group_id"],
                                      payload=request, wake=False)
    return ask


def test_each_card_of_one_chat_run_has_its_own_job_and_asking_again_returns_it(ask):
    cards = [(START, WORK, "chat_work"), (WORK, PULL, "base_pull"), (PULL, MORE_WORK, "chat_work")]

    made = [ask(*card) for card in cards]
    again = [ask(*card) for card in cards]

    assert [result.outcome for result in made] == [jobs.CREATED] * 3
    assert len({result.job["job_id"] for result in made}) == 3
    assert [(result.outcome, result.job["job_id"]) for result in again] == [
        (jobs.EXISTING, result.job["job_id"]) for result in made]


def test_two_pulls_of_one_chat_run_have_two_jobs(ask):
    first, second = ask(START, WORK, "base_pull"), ask(WORK, PULL, "base_pull")

    assert (first.outcome, second.outcome) == (jobs.CREATED, jobs.CREATED)
    assert first.job["job_id"] != second.job["job_id"]


def test_the_same_commits_pulled_again_after_a_rewind_have_a_new_job(ask):
    earlier = ask(START, PULL, "base_pull", origin="base_pull", origin_id="log-1")
    later = ask(START, PULL, "base_pull", origin="base_pull", origin_id="log-2")

    assert (earlier.outcome, later.outcome) == (jobs.CREATED, jobs.CREATED)
    assert earlier.job["job_id"] != later.job["job_id"]


@pytest.mark.parametrize("end_head, card", [
    pytest.param(PULL, "chat_work", id="another-end"),
    pytest.param(WORK, "base_pull", id="another-card"),
])
def test_the_same_key_with_another_meaning_is_refused(ask, end_head, card):
    assert ask(START, WORK, "chat_work").outcome == jobs.CREATED

    refused = ask(START, end_head, card)

    assert (refused.outcome, refused.code) == (jobs.REJECTED, "request_key_conflict")


def test_a_request_without_its_start_is_a_program_error(ask):
    with pytest.raises(jobs.JobProgramError) as error:
        ask(None, WORK, "chat_work")
    assert (error.value.code, error.value.details["missing"]) == ("request_key_required", ["start_head"])
