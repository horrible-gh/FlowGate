"""Engine recipe service: normalizing, detection, learning from passed runs, failure classes and repair."""
import pytest

from flowgate.ai.providers import engine_recipe as recipes
from testkit.seed import ai_providers as provider_seed


@pytest.fixture
def doc(document):
    return {"doc_id": document["doc_id"], "project_id": document["project_id"], "group_id": document["group_id"],
            "content": ""}


@pytest.fixture
def passed_run(doc):
    return provider_seed.finished_test_run(doc["doc_id"], status="passed", passed=1)


def tagged(doc, engine):
    return {**doc, "content": f"intro\nengine: {engine}\nbody"}


@pytest.mark.parametrize("raw, engine", [("  PyTest  ", "pytest"), ("Go   Test", "go test"), ("", ""), (None, "")])
def test_an_engine_is_trimmed_lowercased_and_stripped_of_repeated_blanks(raw, engine):
    assert recipes.normalize_engine(raw) == engine


def test_the_seeded_recipes_are_active_and_come_from_the_seed(store):
    pytest_recipe = recipes.list_help("pytest")

    assert len(pytest_recipe) == 1 and pytest_recipe[0]["origin"] == "seed" and "venv" in pytest_recipe[0]["setup"]
    assert {"pytest", "npm"} <= {item["engine"] for item in recipes.list_help()}


def test_help_of_an_unregistered_engine_is_an_empty_list(store):
    assert recipes.list_help("cargo-not-seeded") == []


def test_create_conflict_suppress_and_revive_keep_one_row_per_engine(store):
    created = recipes.create("Deno", "Deno test", "deno cache main.ts", "deno test", "", "tok_x")

    with pytest.raises(recipes.EngineRecipeConflictError):
        recipes.create("deno", "dup", "x", "y", "", "tok_y")
    assert recipes.suppress(created["id"], "tok_x") is True
    assert recipes.suppress(created["id"], "tok_x") is False
    assert not any(item["engine"] == "deno" for item in recipes.list_help())
    revived = recipes.create("deno", "Deno again", "deno cache main.ts", "deno test", "", "tok_z")
    assert revived["id"] == created["id"] and "status" not in revived


@pytest.mark.parametrize("actor, origin", [("tok_a", "worker"), ("seed", "seed"), ("auto-learn", "auto")])
def test_the_origin_of_a_recipe_follows_who_created_it(store, actor, origin):
    assert recipes.create("zig", "Zig", "zig build", "zig test", "", actor)["origin"] == origin


def test_create_is_refused_once_the_list_holds_the_most_recipes(store):
    created = []

    with pytest.raises(recipes.EngineRecipeValidationError, match="full"):
        for number in range(recipes.MAX_RECIPES + 1):
            created.append(recipes.create(f"engine-{number}", "", "setup", "", "", "tok_x"))

    assert 0 < len(created) <= recipes.MAX_RECIPES


def test_patch_is_refused_for_a_suppressed_row_and_changes_only_what_is_given(store):
    created = recipes.create("elixir", "Elixir", "mix deps.get", "mix test", "note", "tok_x")

    patched = recipes.patch(created["id"], {"label": "Elixir 1.16"}, "tok_y")
    recipes.suppress(created["id"], "tok_y")

    assert (patched["label"], patched["setup"], patched["notes"], patched["updated_by"]) == (
        "Elixir 1.16", "mix deps.get", "note", "tok_y")
    assert recipes.patch(created["id"], {"label": "x"}, "tok_y") is None
    assert recipes.patch(999999, {"label": "x"}, "tok_y") is None


def test_a_tag_in_the_document_decides_the_engine_before_the_commands(doc):
    assert recipes.detect_engine(tagged(doc, "Pytest"), [{"cmd": "npm test"}]) == "pytest"


@pytest.mark.parametrize("commands, engine", [
    ([".venv/bin/pytest -q", "npm install"], "pytest"),
    (["npm install", "pytest"], "pytest"),
    (["npx vitest run"], "npm"), (["cargo test"], "cargo"), (["go test ./..."], "go"), (["mvn -q test"], "jvm"),
    (["gradle test"], "jvm"), (["echo hi"], None), ([], None)])
def test_without_a_tag_the_commands_are_scanned_in_priority_order(commands, engine):
    assert recipes.detect_engine({}, [{"cmd": cmd} for cmd in commands]) == engine


def test_a_passed_run_of_an_unknown_engine_creates_an_auto_recipe(store, doc, passed_run):
    recipes.reflect_from_passed_run(tagged(doc, "gotest-new"), passed_run, [
        {"kind": "setup", "cmd": "go mod download"}, {"kind": "setup", "cmd": "go vet ./..."},
        {"kind": "case", "cmd": "go test ./..."}])

    learned = recipes.list_help("gotest-new")[0]
    assert (learned["origin"], learned["setup"], learned["run_example"]) == ("auto", "go mod download && go vet ./...", "go test ./...")
    assert learned["last_success_run_id"] == passed_run["run_id"] and learned["updated_by"] == "auto-learn"


def test_a_passed_run_updates_an_existing_recipe_and_keeps_its_origin(store, doc, passed_run):
    base = recipes.create("rspec", "RSpec", "bundle install", "bundle exec rspec", "", "tok_x")

    recipes.reflect_from_passed_run(tagged(doc, "rspec"), passed_run,
                                    [{"kind": "case", "cmd": "bundle exec rspec spec"}])

    learned = recipes.list_help("rspec")[0]
    assert base["last_success_run_id"] is None
    assert (learned["origin"], learned["run_example"], learned["last_success_run_id"]) == (
        "worker", "bundle exec rspec spec", passed_run["run_id"])
    assert learned["setup"] == "bundle install"


def test_a_passed_run_never_revives_a_suppressed_recipe(store, doc, passed_run):
    made = recipes.create("phpunit", "PHPUnit", "composer install", "phpunit", "", "tok_x")
    recipes.suppress(made["id"], "tok_x")

    recipes.reflect_from_passed_run(tagged(doc, "phpunit"), passed_run, [{"kind": "case", "cmd": "phpunit"}])

    assert recipes.list_help("phpunit") == []


def test_a_passed_run_with_an_oversized_setup_keeps_the_recipe_body_and_records_the_success(store, doc,
                                                                                          passed_run):
    recipes.create("bazel", "Bazel", "bazel fetch", "bazel test", "", "tok_x")

    recipes.reflect_from_passed_run(tagged(doc, "bazel"), passed_run,
                                    [{"kind": "setup", "cmd": "x" * 1100}, {"kind": "case", "cmd": "bazel test //..."}])

    learned = recipes.list_help("bazel")[0]
    assert learned["setup"] == "bazel fetch" and learned["last_success_run_id"] == passed_run["run_id"]


@pytest.mark.parametrize("items", [[], [{"kind": "setup", "cmd": " "}]])
def test_a_passed_run_without_commands_or_engine_learns_nothing(store, doc, passed_run, items):
    before = recipes.list_help()

    recipes.reflect_from_passed_run(doc, passed_run, items)
    recipes.reflect_from_passed_run(tagged(doc, "unlisted"), passed_run, [])

    assert recipes.list_help() == before


@pytest.mark.parametrize("run, items, expected", [
    ({"error": "setup_failed"}, [], recipes.INFRA),
    ({"error": "orphaned_by_restart", "case_passed": 3}, [], recipes.INFRA),
    ({"case_passed": 0, "case_failed": 0}, [], recipes.INFRA),
    ({"case_passed": 1}, [{"kind": "case", "exit_code": 127}], recipes.INFRA),
    ({"case_passed": 1}, [{"kind": "setup", "output_tail": "sh: 1: npm: not found"}], recipes.INFRA),
    ({"case_passed": 1}, [{"kind": "setup", "output_tail": "Permission denied"}], recipes.INFRA),
    ({"case_passed": 1, "case_failed": 1}, [{"kind": "case", "output_tail": "Permission denied"}], recipes.CODE),
    ({"case_passed": 1, "case_failed": 1}, [{"kind": "case", "output_tail": "No module named 'x'"}], recipes.CODE),
    ({"case_passed": 12, "case_failed": 3}, [{"kind": "case", "output_tail": "AssertionError", "exit_code": 1}], recipes.CODE),
    (None, None, recipes.INFRA)])
def test_a_failed_run_is_infrastructure_only_when_the_test_never_got_to_run(run, items, expected):
    assert recipes.classify_failure(run, items) == expected


def test_infra_failures_since_the_last_pass_are_counted_newest_first(store, document):
    provider_seed.finished_test_run(document["doc_id"], status="failed", error="setup_failed")
    provider_seed.finished_test_run(document["doc_id"], status="passed", passed=2)
    provider_seed.finished_test_run(document["doc_id"], status="failed", error="setup_failed")
    provider_seed.finished_test_run(document["doc_id"], status="failed", error="src_root_missing")

    assert recipes.count_infra_attempts(document["doc_id"]) == 2


def test_a_code_failure_ends_the_infra_streak(store, document):
    provider_seed.finished_test_run(document["doc_id"], status="failed", error="setup_failed")
    provider_seed.finished_test_run(document["doc_id"], status="failed", passed=5, failed=2, cases=[
        {"kind": "case", "cmd": "pytest", "output_tail": "AssertionError", "exit_code": 1}])
    provider_seed.finished_test_run(document["doc_id"], status="failed", error="setup_failed")

    assert recipes.count_infra_attempts(document["doc_id"]) == 1


def test_a_document_without_runs_has_no_infra_attempts(store, document):
    assert recipes.count_infra_attempts(document["doc_id"]) == 0


def test_the_block_always_names_the_help_url(store):
    block = recipes.build_engine_recipes_block("http://host:8089/flowgate/api/v1/")

    assert "GET http://host:8089/flowgate/api/v1/test-commands/help" in block and "?engine=" in block


def test_recovery_leaves_a_run_that_was_not_part_of_an_unmanned_chain_alone(store, doc):
    run = provider_seed.finished_test_run(doc["doc_id"], status="failed", error="setup_failed")

    assert recipes.handle_run_failure(doc, run, []) == "skip"
    assert recipes.handle_run_failure({}, run, []) == "skip"


def test_recovery_hands_a_real_failure_of_an_unmanned_chain_to_the_rework_chain(store, doc, document, admin_user):
    provider_seed.chain_test_run_token(document, admin_user)
    run = provider_seed.finished_test_run(doc["doc_id"], status="failed", passed=2, failed=1)

    assert recipes.handle_run_failure(doc, run, [{"kind": "case", "output_tail": "AssertionError"}]) == "code"


def test_recovery_refires_an_infra_failure_of_an_unmanned_chain(store, doc, document, admin_user):
    provider_seed.chain_test_run_token(document, admin_user)
    run = provider_seed.finished_test_run(doc["doc_id"], status="failed", error="setup_failed")

    assert recipes.handle_run_failure(doc, run, [{"kind": "setup", "cmd": "npm ci", "output_tail": "npm: not found"}]) == "repair"


def exhausted_notices(project_id):
    """The given-up repairs of the project: who the stored events name, and how many the notification feed shows."""
    from flowgate.flow.workflow.repository import workflow_events
    from flowgate.workspace.project.dashboard import service as dashboard

    actors = [row["actor_user_id"] for row in workflow_events.list_by_project(project_id)
              if row["event_type"] == "test_run_repair_exhausted"]
    feed = dashboard.get_notification_feed(project_id, None, 50)["recent_activities"]["items"]
    return actors, sum(item["activity_type"] == "test_run_repair_exhausted" for item in feed)


def test_recovery_escalates_to_the_user_once_the_attempt_cap_is_reached(store, doc, document, admin_user):
    provider_seed.chain_test_run_token(document, admin_user)
    for _ in range(recipes.MAX_REPAIR_ATTEMPTS):
        run = provider_seed.finished_test_run(doc["doc_id"], status="failed", error="setup_failed")

    assert recipes.handle_run_failure(doc, run, []) == "escalated"
    assert exhausted_notices(doc["project_id"]) == ([admin_user["user_id"]], 1)


def test_an_escalation_without_a_known_user_is_stored_and_still_reaches_the_notifications(store, doc):
    with store.transaction():
        recipes._emit_escalation(doc, doc["doc_id"], {})

    assert exhausted_notices(doc["project_id"]) == (["u-system"], 1)
