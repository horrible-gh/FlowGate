# testkit

Shared test support for `server/tests`. Tests import `testkit` and the server only, never another
test file. `tests/conftest.py` registers `testkit` by its location; no test folder is on the import path.

## Running

    python tools/test_run.py server/tests/flow/graph            # named files or folders
    python tools/test_run.py --changed=flowgate/flow/graph/x.py  # the folder covering a server path
    python tools/test_run.py --all [--db=postgres|mysql]        # everything, split by file

Every file is limited to 120 seconds; the output lists `FILE-TIME` per file and `OVER-LIMIT` files. Run tests through this tool: it puts the server root on the import path (plain `pytest` does not).

## Fixtures

| Fixture | Scope | What it gives |
| --- | --- | --- |
| `store` | test | Real `FlowGateStore` on this test's copy of the migrated database; `get_store()` returns it |
| `db_path` | test | Path of that copy (SQLite runs only; the test is skipped under `--db=postgres\|mysql`) |
| `sqlite_template` / `server_database` | session | The migrated original: SQLite file / scratch database on the `--db` server |
| `app` | session | The assembled app (`routers.main.app`) |
| `api_client` | test | Factory: `api_client()` anonymous, `api_client(user)` signed in |
| `admin_user` / `client` | test | A system admin / an `ApiClient` signed in as that admin |
| `storage_root` | test | Empty storage folder; `FLOWGATE_STORAGE_DIR` points at it |
| `git_remote` | test | Factory: `git_remote("main")` -> real bare repo + clone: `.url`, `.bare`, `.seed`, `.git(...)`, `.branches()` |
| `git_repositories` | session | Originals behind `git_remote` (shapes: `main`, `release-branches`, `feature-branch`) |
| `clock` | test | `FakeClock` behind `now_iso`: `clock.now()`, `clock.advance(minutes=5)`, `clock.set(moment)` |
| `event_sink` | test | Real publisher subscriber: `.subscribe(user_id)`, `.drain()`, `.types()` |
| `ai_executor` | test | Replaces the provider CLI/API executors: `.answer(...)`, `.calls`, `.prompts`, `.installed()` |

`ApiClient` paths omit the context prefix: `client.get("/api/v1/projects")`. Methods: `get`, `post`,
`put`, `patch`, `delete`, `request`, `login(user)`, `logout()`. Server errors come back as 500.

## Builders (`from testkit import seed`)

Builders call the real service functions and need the `store` fixture.

| Builder | Returns |
| --- | --- |
| `seed.users.create_user(username=None, role_id=..., password=...)` | user dict with `password` |
| `seed.users.create_admin()` | system admin user dict |
| `seed.projects.create_project(owner, name=None)` | project dict |
| `seed.flows.create_flow(project, title=None, module=...)` | Flow (group) dict |
| `seed.cards.add_cards(flow, user, labels)` | saved first draft with those cards |
| `seed.documents.create_document(flow, owner, type_code="N")` | document dict |

## Other helpers

- `testkit.wait.until(predicate, timeout=5)` / `wait.never(predicate, duration=0.2)` instead of sleeping.
- `testkit.git.run(args, cwd)` runs git and returns stdout; it fails on a non-zero exit.
- `testkit.plugin.limits.session_prep()` keeps once-per-session preparation out of the file time (the per-test hang watch stays on).
- `testkit.ports.connect()` makes the start-up port registrations (`store` calls it); `testkit.rules` holds the tree rules.

## Rules for test files

- No `monkeypatch.setattr`, `mock` or assignment on server modules; add a stand-in to `testkit/fakes`.
- No `time.sleep`, `sqlite3.connect` (under any import name) or SQL row writes; use `wait`, `store` and `seed`.
- At most 400 lines and 30 tests per file; no numbers or `_part` in names; no `__init__.py`; no tier or area markers.
- A route is covered when a test requests it on `client` / `api_client()` / `*_client` and asserts on the response.
- Known gaps (no test folder, uncovered route) are in `architecture/allowlist/<package>.txt`; a list only shrinks: an entry that git `HEAD` (or `FLOWGATE_ALLOWLIST_BASE`) does not have fails.
