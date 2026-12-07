"""The settings locks behind the environment variables, the system PATH and the commands: serialized writers and
the refusals when a lock is unavailable."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from testkit import wait
from testkit.seed import workspace_project as numbered


def race(calls):
    """Run every call at the same moment on its own thread; returns each result or the exception it raised."""
    barrier = threading.Barrier(len(calls))

    def run(call):
        barrier.wait(timeout=10)
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 - the test inspects every outcome
            return exc

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


def names(env_vars, name):
    return [row for row in env_vars.list_env_vars() if row["name"] == name]


def test_concurrent_creates_of_one_name_store_exactly_one_variable(store):
    from flowgate.workspace.project.repository import env_vars

    outcomes = race([lambda number=number: env_vars.create_unique({"name": "RACE_NAME", "value": str(number)})
                     for number in range(6)])

    created = [outcome for outcome in outcomes if isinstance(outcome, dict)]
    refused = [outcome for outcome in outcomes if isinstance(outcome, env_vars.NameTakenError)]
    assert len(created) == 1 and len(refused) == 5
    assert [row["var_id"] for row in names(env_vars, "RACE_NAME")] == [created[0]["var_id"]]


def test_concurrent_renames_onto_one_name_let_one_variable_take_it(store):
    from flowgate.workspace.project.repository import env_vars

    rows = [env_vars.create({"name": f"SOURCE_{number}", "value": "x"}) for number in range(4)]

    outcomes = race([lambda row=row: env_vars.update_unique(row["var_id"], {"name": "TARGET_NAME"}) for row in rows])

    winners = [outcome for outcome in outcomes if isinstance(outcome, dict)]
    refused = [outcome for outcome in outcomes if isinstance(outcome, env_vars.NameTakenError)]
    assert len(winners) == 1 and len(refused) == 3
    assert [row["var_id"] for row in names(env_vars, "TARGET_NAME")] == [winners[0]["var_id"]]


def test_name_held_by_a_user_row_is_taken_for_a_system_row(store):
    from flowgate.workspace.project.repository import env_vars

    env_vars.create({"kind": "user", "name": "SHARED_NAME", "value": "mine"})

    with pytest.raises(env_vars.NameTakenError) as refused:
        env_vars.create_unique({"kind": "system", "name": "SHARED_NAME", "value": "theirs"})

    assert refused.value.name == "SHARED_NAME"
    assert [row["value"] for row in names(env_vars, "SHARED_NAME")] == ["mine"]


def test_second_writer_waits_for_the_lock_and_then_sees_the_first_writers_row(store):
    from flowgate.workspace.project.repository import env_vars

    holding, release, outcome = threading.Event(), threading.Event(), {}

    def holder():
        with env_vars.settings_locked(store, env_vars.LOCK_ENV_VARIABLES):
            env_vars.create({"name": "HELD_NAME", "value": "first"})
            holding.set()
            release.wait(timeout=10)

    def contender():
        try:
            outcome["result"] = env_vars.create_unique({"name": "HELD_NAME", "value": "second"})
        except Exception as exc:  # noqa: BLE001 - the test inspects the outcome
            outcome["result"] = exc

    first, second = threading.Thread(target=holder), threading.Thread(target=contender)
    first.start()
    assert holding.wait(timeout=5)
    second.start()

    wait.never(lambda: "result" in outcome, duration=0.5, message="the second writer did not wait for the lock")
    release.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert isinstance(outcome["result"], env_vars.NameTakenError)
    assert [row["value"] for row in names(env_vars, "HELD_NAME")] == ["first"]


@pytest.mark.parametrize("write", ["create", "update"])
def test_write_is_refused_and_stores_nothing_when_the_lock_row_is_missing(store, write):
    from flowgate.workspace.project.repository import env_vars

    existing = env_vars.create({"name": "KEPT_NAME", "value": "kept"})
    numbered.drop_settings_lock(env_vars.LOCK_ENV_VARIABLES)

    with pytest.raises(RuntimeError, match="system_settings_lock row is missing"):
        if write == "create":
            env_vars.create_unique({"name": "NEW_NAME", "value": "new"})
        else:
            env_vars.update_unique(existing["var_id"], {"name": "RENAMED_NAME"})

    assert names(env_vars, "NEW_NAME") == [] and names(env_vars, "RENAMED_NAME") == []
    assert [row["value"] for row in names(env_vars, "KEPT_NAME")] == ["kept"]


def test_store_without_transactions_cannot_hold_the_lock():
    from flowgate.workspace.project.repository import env_vars

    with pytest.raises(RuntimeError, match="transactional store"):
        with env_vars.settings_locked(object(), env_vars.LOCK_ENV_VARIABLES):
            pytest.fail("the block must not run without a lock")


def hold_lock_and_write(store, lock_id, write):
    """Start a writer that takes ``lock_id``, runs ``write`` and keeps the lock until ``release`` is set."""
    holding, release = threading.Event(), threading.Event()

    def holder():
        from flowgate.workspace.project.repository import env_vars

        with env_vars.settings_locked(store, lock_id):
            write()
            holding.set()
            release.wait(timeout=10)

    thread = threading.Thread(target=holder)
    thread.start()
    assert holding.wait(timeout=5)
    return thread, release


def path_rows(system_paths):
    return [(row["dir"], row["position"]) for row in system_paths.list_paths()]


def test_concurrent_adds_of_one_directory_store_exactly_one_system_path(store):
    from flowgate.workspace.project.repository import system_paths

    outcomes = race([lambda: system_paths.add("/opt/shared/bin") for _ in range(6)])

    created = [outcome for outcome in outcomes if isinstance(outcome, dict)]
    refused = [outcome for outcome in outcomes if isinstance(outcome, system_paths.DirTakenError)]
    assert len(created) == 1 and len(refused) == 5
    assert path_rows(system_paths) == [("/opt/shared/bin", 0)]


def test_concurrent_adds_of_different_directories_never_share_a_position(store):
    from flowgate.workspace.project.repository import system_paths

    outcomes = race([lambda number=number: system_paths.add(f"/opt/tool{number}/bin") for number in range(5)])

    assert all(isinstance(outcome, dict) for outcome in outcomes)
    assert sorted(position for _dir, position in path_rows(system_paths)) == [0, 1, 2, 3, 4]
    assert len({dir_ for dir_, _position in path_rows(system_paths)}) == 5


def test_reorder_waits_for_an_add_and_is_refused_without_changing_the_order(store):
    from flowgate.workspace.project.repository import env_vars, system_paths

    first, second = system_paths.add("/opt/first/bin"), system_paths.add("/opt/second/bin")
    outcome = {}

    def contender():
        try:
            outcome["result"] = system_paths.reorder([second["path_id"], first["path_id"]])
        except Exception as exc:  # noqa: BLE001 - the test inspects the outcome
            outcome["result"] = exc

    holder, release = hold_lock_and_write(store, env_vars.LOCK_SYSTEM_PATHS,
                                          lambda: system_paths.add("/opt/third/bin"))
    waiting = threading.Thread(target=contender)
    waiting.start()

    wait.never(lambda: "result" in outcome, duration=0.5, message="the reorder did not wait for the lock")
    release.set()
    holder.join(timeout=10)
    waiting.join(timeout=10)

    assert isinstance(outcome["result"], system_paths.OrderMismatchError)
    assert path_rows(system_paths) == [("/opt/first/bin", 0), ("/opt/second/bin", 1), ("/opt/third/bin", 2)]


def test_concurrent_deletes_of_one_system_path_remove_it_once(store):
    from flowgate.workspace.project.repository import system_paths

    created = system_paths.add("/opt/once/bin")

    outcomes = race([lambda: system_paths.delete(created["path_id"]) for _ in range(4)])

    assert sorted(outcomes) == [False, False, False, True]
    assert system_paths.list_paths() == []


@pytest.mark.parametrize("write", ["add", "delete", "reorder"])
def test_system_path_write_is_refused_and_changes_nothing_when_the_lock_row_is_missing(store, write):
    from flowgate.workspace.project.repository import env_vars, system_paths

    kept = system_paths.add("/opt/kept/bin")
    numbered.drop_settings_lock(env_vars.LOCK_SYSTEM_PATHS)

    with pytest.raises(RuntimeError, match="system_settings_lock row is missing"):
        if write == "add":
            system_paths.add("/opt/new/bin")
        elif write == "delete":
            system_paths.delete(kept["path_id"])
        else:
            system_paths.reorder([kept["path_id"]])

    assert path_rows(system_paths) == [("/opt/kept/bin", 0)]


def command_names(commands):
    return [row["name"] for row in commands.list_commands(include_system=True)]


def test_command_create_waits_for_the_lock_and_is_refused_when_the_first_writer_took_the_name(store, client):
    from flowgate.flow.workflow.repository import commands
    from flowgate.workspace.project.repository import env_vars

    outcome = {}

    def contender():
        outcome["response"] = client.post("/api/v1/commands", json={"name": "deploy", "template": "echo second"})

    holder, release = hold_lock_and_write(store, env_vars.LOCK_COMMANDS, lambda: commands.create(
        {"kind": "system", "name": "deploy", "template": "echo first"}))
    waiting = threading.Thread(target=contender)
    waiting.start()

    wait.never(lambda: "response" in outcome, duration=0.5, message="the create did not wait for the commands lock")
    release.set()
    holder.join(timeout=10)
    waiting.join(timeout=10)

    assert outcome["response"].status_code == 409
    assert command_names(commands) == ["deploy"]
    assert [row["template"] for row in commands.list_commands(include_system=True)] == ["echo first"]


def test_command_rename_waits_for_the_lock_and_is_refused_when_the_first_writer_took_the_name(store, client):
    from flowgate.flow.workflow.repository import commands
    from flowgate.workspace.project.repository import env_vars

    renamed = commands.create({"kind": "system", "name": "build", "template": "echo build"})
    outcome = {}

    def contender():
        outcome["response"] = client.put(f"/api/v1/commands/{renamed['command_id']}", json={"name": "deploy"})

    holder, release = hold_lock_and_write(store, env_vars.LOCK_COMMANDS, lambda: commands.create(
        {"kind": "system", "name": "deploy", "template": "echo first"}))
    waiting = threading.Thread(target=contender)
    waiting.start()

    wait.never(lambda: "response" in outcome, duration=0.5, message="the rename did not wait for the commands lock")
    release.set()
    holder.join(timeout=10)
    waiting.join(timeout=10)

    assert outcome["response"].status_code == 409
    assert sorted(command_names(commands)) == ["build", "deploy"]
    assert commands.get_by_id(renamed["command_id"])["name"] == "build"


@pytest.mark.parametrize("write", ["create", "rename"])
def test_command_write_is_refused_and_stores_nothing_when_the_lock_row_is_missing(store, client, write):
    from flowgate.flow.workflow.repository import commands
    from flowgate.workspace.project.repository import env_vars

    kept = commands.create({"kind": "system", "name": "kept", "template": "echo kept"})
    numbered.drop_settings_lock(env_vars.LOCK_COMMANDS)

    if write == "create":
        response = client.post("/api/v1/commands", json={"name": "fresh", "template": "echo fresh"})
    else:
        response = client.put(f"/api/v1/commands/{kept['command_id']}", json={"name": "fresh"})

    assert response.status_code == 400 and "system_settings_lock row is missing" in response.text
    assert command_names(commands) == ["kept"]


@pytest.mark.parametrize("route", ["env_create", "env_update", "path_create"])
def test_settings_routes_answer_400_and_store_nothing_when_their_lock_row_is_missing(store, client, route):
    from flowgate.workspace.project.repository import env_vars, system_paths

    kept = env_vars.create({"name": "KEPT_NAME", "value": "kept"})
    numbered.drop_settings_lock(env_vars.LOCK_SYSTEM_PATHS if route == "path_create" else env_vars.LOCK_ENV_VARIABLES)

    if route == "env_create":
        response = client.post("/api/v1/env-vars", json={"name": "NEW_NAME", "value": "new"})
    elif route == "env_update":
        response = client.put(f"/api/v1/env-vars/{kept['var_id']}", json={"name": "RENAMED_NAME"})
    else:
        response = client.post("/api/v1/system-paths", json={"dir": "/opt/new/bin"})

    assert response.status_code == 400 and "system_settings_lock row is missing" in response.text
    assert [row["name"] for row in env_vars.list_env_vars()] == ["KEPT_NAME"]
    assert system_paths.list_paths() == []
