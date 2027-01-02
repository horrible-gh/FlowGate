# testkit

Shared test support for `server/tests`. Tests import `testkit` and the server only, never another
test file. `tests/conftest.py` registers `testkit` by its location; no test folder is on the import path.

## Running

    python tools/test_run.py server/tests/flow/graph            # named files or folders
    python tools/test_run.py --changed=flowgate/flow/graph/x.py  # the folder covering a server path
    python tools/test_run.py --all                              # everything, split by file
    python tools/test_run.py --all --shard=1/4                  # the first of four parts of --all
    python tools/test_run.py <any of these> --db=postgres|mysql  # the same files on that database

`FLOWGATE_TEST_DB_BACKEND=sqlalchemy` (or `--db-backend=sqlalchemy`) runs the `store` queries on the product's backend (empty: `testkit.db.SqliteBackend` on SQLite, the product's on a server database). With no choice made, the `infra/db` tests of a SQLite run take both in turn.

Every file is limited to 120 seconds (`FILE-TIME` per file, `OVER-LIMIT` files). Run tests through this tool: it puts the server root on the import path (plain `pytest` does not).

## Fixtures

| Fixture | Scope | What it gives |
| --- | --- | --- |
| `store` | test | Real `FlowGateStore` on this test's copy of the installed database; `get_store()` returns it |
| `db_path` | test | Path of that copy (SQLite runs only; the test is skipped under `--db=postgres\|mysql`) |
| `store_on` | test | Factory for tests that compare backends: `with store_on("sqlalchemy") as store` is a new copy on that backend with its own storage folder |
| `sqlite_template` / `server_database` | session | The installed original: SQLite file / scratch database on the `--db` server |
| `app` | session | The assembled app (`routers.main.app`) |
| `api_client` | test | Factory: `api_client()` anonymous, `api_client(user)` signed in, `api_client(token=raw)` worker token |
| `admin_user` / `client` | test | A system admin / an `ApiClient` signed in as that admin |
| `storage_root` | test | Empty storage folder; `FLOWGATE_STORAGE_DIR` points at it |
| `git_remote` | test | Factory: `git_remote("main")` -> real bare repo + clone: `.url`, `.bare`, `.seed`, `.git(...)`, `.branches()` |
| `git_repositories` | session | Originals behind `git_remote` (shapes: `main`, `release-branches`, `feature-branch`) |
| `clock` | test | `FakeClock` behind `now_iso`: `clock.now()`, `clock.advance(minutes=5)`, `clock.set(moment)` |
| `event_sink` | test | Real publisher subscriber: `.subscribe(user_id)`, `.drain()`, `.types()` |
| `ai_executor` | test | Replaces the provider CLI/API executors: `.answer(...)`, `.hold()` / `.release()` (keeps a run live), `.calls`, `.prompts`, `.installed()` |

`ApiClient` paths omit the context prefix (`client.get("/api/v1/projects")`); methods `get`, `post`, `put`, `patch`,
`delete`, `request`, `login(user)`, `logout()`. Server errors come back as 500.

## Builders (`from testkit import seed`; real service calls, they need `store`)

| Builder | Returns |
| --- | --- |
| `seed.users.create_user(username=None, role_id=..., password=...)` | user dict with `password` |
| `seed.users.create_admin()` | system admin user dict |
| `seed.projects.create_project(owner, name=None)` | project dict |
| `seed.flows.create_flow(project, title=None, module=...)` | Flow (group) dict |
| `seed.cards.add_cards(flow, user, labels)` | saved first draft with those cards |
| `seed.documents.create_document(flow, owner, type_code="N")` | document dict |
| `seed.conversations.create_conversation(flow, owner, title=None)` | conversation (CH) create response |
| `seed.tokens.issue_worker_token(document, user, ai_run_id=None)` | worker edit token (`raw_token`, `token_id`) |
| `seed.providers.register_provider(name=None, kind="custom")` | enabled system CLI provider view row (`id`, `name`); runs reach `ai_executor` only |
| `seed.images.flat(color)` / `colorful()` / `transparent()` / `animated()` | bytes of an uncompressed test image: a page of a few colors / every color step / see-through parts / a two-frame GIF (needs no `store`; import it from `testkit.seed`) |
| `seed.workspace_document_requests.create_request(flow, data=..., filename=..., note=None, requested_by=None, node_key=None, target=None, run_id=None)` | stored attachment-request row staged for the Flow |
| `seed.workspace_document_requests.drop_staged_file(row)` / `tamper_staged_file(row, data)` / `link_staged_dir(row, elsewhere)` | damage the staged copy of a pending request from outside the server |
| `seed.workspace_document_requests.close_flow(flow, "archived"\|"deleted")` | archive or soft-delete the Flow row |
| `seed.ai_invoke_activity.graph_run(flow, status)` | a Graph run of the Flow stored with any status (`stopping`, legacy `stopped` / `completed` included), holding its Flow |

## Other helpers

- `testkit.questions`: question service steps for the question package tests (`ask`, `person_answers`, `claim`,
  `responder_answers`, `fail`, `escalate`, `container_status`, `responder`).
- `testkit.seed.mention_golden`: `golden_world` (the literal world of one worker mention case, with its run-to-run values masked) and `fixed_mentions`, which compares whole mention texts with the stored lengths and hashes of `ai/prompt/fixed_mentions.json` and prints the new line of each case that differs; its stand-ins are `card_rollout` and `task_names` in `testkit.fakes.ai_prompt`.
- `testkit.core_writes`: the writes of a module made with SQLAlchemy Core, spelled as SQL text (`writes(tree)`), for the table checks of `architecture`.
- `testkit.fakes.command_queue`: `command_controller` runs the command queue's controller thread for one test, as on a started server, so a queued command is admitted and run (card_commands, delivery/verify, interaction/chat and workspace/document tests use it). `scripted_command_queue` instead ends each test-line command with a scripted row (`ends(...)`) or holds it until its waiter cancels (`holds_until_cancelled()`), for the ends a real run cannot reach in a test (time limit, wait limit, cancel); other lines go to the real queue (ai/evaluation check-run tests use it).
- `testkit.fakes.database_server`: `BusyPostgres(refusals)` and `MysqlTables(tables, path)` answer the administration statements of `testkit.db.ServerDatabase` without a server, for the tests of dropping a scratch database and of restoring changed tables.
- `testkit.ai_lifecycle.drain()`: `store` calls it when the test ends; it waits for the AI runs and for the short background work named in `WORK_THREADS`, so none of it uses the database of the next test.
- `testkit.fakes.workspace_document_url`: `web` fixture, a fake web for URL import: `web.serve(url, text, status=, content_type=, headers=, broken=)`, `web.resolve(host, address)`, `web.requested`.
- `testkit.command_result_view`: `expect(case, body, names)` compares a whole `command-result` answer with `flow/graph/expected_command_results/<case>.json`; `pytest --record-expected` writes those files instead (and prints them packed, for a Self-check copy that is thrown away). `testkit.seed.flow_graph_command_result`: runs whose cards have fixed node keys and the records and events a command tells. `testkit.fakes.flow_graph_command_result`: `command_clock` (run events and AI launch records, 1 ms per call) and `unreadable(name)` (one side read of the answer fails).
- `testkit.seed.flow_graph_release`: run states a Graph run cannot be driven into by the tests (`ran`, `started`, `set_status`, `merging`, `attempt`), written into the run rows.
- `testkit.fakes.flow_workflow_requirement`: `failing_requirement_card` fixture, `.refuse(status, code)` / `.crash()` make the requirement card of a Flow create fail; `.flow_ids` lists the Flows it was placed on.
- `testkit.fakes.workspace_document_root`: `failing_document_insert(error)` makes the database registration of a created workflow root (R/B) raise.
- `testkit.fakes.workspace_document_requests`: `failing_copy(error)` makes the next attachment-request approvals fail while copying; `broken_bulk_lookup()` makes a bulk approval's same-name lookup raise.
- `testkit.fakes.ai_provider_probe`: `unreadable_own_rows` fixture, reading a user's own AI row raises (`.reads` lists the asked ids); `testkit.seed.ai_provider_probe.clear_own_target_agent(user, provider_id)` drops the target Agent of a user's saved remote row.
- `testkit.fakes.account_settings`: `unreadable_designer_view` fixture, reading a user's Designer view row raises; `testkit.seed.account_settings.store_right_tabs(user, order=, floating=)` writes the right-hand tab values of that row as given, valid or not.
- `testkit.seed.flow_workflow_ownership`: `own_branch(flow, branch)` records a ledger branch for a Flow, `set_project_base_branch(project, branch)` / `disable_git(project)` change the stored Git config (work base ownership tests).
- `testkit.seed.infra_db_items`: a small table and plain statements on it for the `infra/db` tests (`add`, `add_isolated`, `add_counted`, `names`, `plain_savepoint`, `elsewhere(call)` on another connection); the `items` fixture of that folder creates it. `testkit.fakes.infra_db`: `record_transactions(store)` lists the statements each transaction sends, `affected_with(result, cursor_rowcount)` is the store's row count for a scripted driver answer, `overtake(store, table, rival)` lets another connection write first, `refuse_in_driver(store, statement, *args)` raises the driver's own error, `no_free_slot(store)` takes every query slot of the SQLAlchemy backend. For the Agent job queue: `lose_transaction(store, fragment, times=)` ends the transaction as a deadlock victim (PostgreSQL raises the error itself), `as_server_store(store)` makes a SQLite store answer as a server database, `record_writes(store, fragment)` lists the parameters of the writes, `cross_wait_stamps(store, operation)` drives two threads into a real deadlock. `testkit.seed.infra_db_mysql.scratch_rows()` is one table of its own on a MySQL server.
- `testkit.seed.migrations`: `open_scratch(kind, folder)` gives an empty database of its own; `.install()` makes it a new installation, `.apply_old_files(folder=None)` a database of the previous method (SQLite and PostgreSQL), also one that has only the files of a folder and takes the rest later; `.take_over()` then brings that database to the newest version, as the first start with revisions does.
- `testkit.wait.until(predicate, timeout=5)` / `wait.never(predicate, duration=0.2)` instead of sleeping;
  `testkit.git.run(args, cwd)` runs git, returns stdout and fails on a non-zero exit.
- `testkit.plugin.limits.session_prep()` keeps once-per-session preparation out of the file time; `testkit.ports.connect()`
  makes the start-up port registrations (`store` calls it); `testkit.rules` holds the tree rules.

## Rules for test files

- No `monkeypatch.setattr`, `mock` or assignment on server modules; add a stand-in to `testkit/fakes`.
- No `time.sleep`, `sqlite3.connect` (under any import name) or SQL row writes; use `wait`, `store` and `seed`.
- At most 400 lines and 30 tests per file; no numbers or `_part` in names; no `__init__.py`; no tier or area markers.
- A route is covered when a test requests it on `client` / `api_client()` / `*_client` and asserts on the response.
- Known gaps (no test folder, uncovered route) are in `architecture/allowlist/<package>.txt`; a list only shrinks: an entry that git `HEAD` (or `FLOWGATE_ALLOWLIST_BASE`) does not have fails.
