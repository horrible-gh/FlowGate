"""Work base changes that contend for the row lock of the Flow: ``PATCH /api/v1/groups/{group_id}/work-base``.

Both changes read ``main`` and ask to move away from it. The first one takes the group row lock and holds it until the
second one asks for the same lock (``work_base_row_lock``); the second one then waits inside the lock, reads what the first
one saved and is refused. The change that took the lock first stays the stored work base.
"""
import threading

import pytest

from testkit.seed import flow_workflow_locks

WAIT_SECONDS = 30


def change(caller, flow, ref, answers, key):
    answers[key] = caller.patch(f"/api/v1/groups/{flow['group_id']}/work-base",
                                json={"work_base_ref": ref, "expected_work_base_ref": "main"})


def run_contending(api_client, admin_user, flow, contention, first_ref, second_ref):
    """The first change holds the lock; the second one starts once the first holds it. Returns both answers."""
    answers: dict = {}
    first = threading.Thread(target=change, args=(api_client(admin_user), flow, first_ref, answers, "first"))
    second = threading.Thread(target=change, args=(api_client(admin_user), flow, second_ref, answers, "second"))
    first.start()
    assert contention.first_inside.wait(WAIT_SECONDS), "the first change never reached the save under the row lock"
    second.start()
    first.join(WAIT_SECONDS)
    second.join(WAIT_SECONDS)
    assert not first.is_alive() and not second.is_alive()
    return answers


@pytest.mark.parametrize("second_ref", ["side", "feature/v0.2.0"], ids=["other-branch", "same-branch"])
def test_change_that_waits_for_the_row_lock_is_refused_and_the_first_change_stays(
        api_client, admin_user, git_flow, checkout, work_base_row_lock, second_ref):
    flow_workflow_locks.add_branch(checkout, "side")

    answers = run_contending(api_client, admin_user, git_flow, work_base_row_lock, "feature/v0.2.0", second_ref)

    first, second = answers["first"], answers["second"]
    assert first.status_code == 200, first.text
    assert (first.json()["work_base_ref"], first.json()["effective_work_base_ref"]) == ("feature/v0.2.0", "feature/v0.2.0")
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "group_work_base_changed"
    viewed = api_client(admin_user).get(f"/api/v1/groups/{git_flow['group_id']}/work-base").json()
    assert viewed["work_base_ref"] == "feature/v0.2.0"


def test_change_that_waits_for_the_row_lock_reads_the_saved_value_after_the_first_change_committed(
        api_client, admin_user, git_flow, checkout, work_base_row_lock):
    flow_workflow_locks.add_branch(checkout, "side")

    run_contending(api_client, admin_user, git_flow, work_base_row_lock, "feature/v0.2.0", "side")

    assert work_base_row_lock.order == ["first-asks", "first-locked", "second-asks", "second-locked"]
    assert work_base_row_lock.second_saw == "feature/v0.2.0"
