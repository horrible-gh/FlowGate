# FlowGate Testing Guidelines

How the server tests are laid out, written and run. The server tests live in `server/tests/`;
the client tests are in `client_gui/` (see the last section).

## 0. Rules for card workers

Comments, docs and commit messages must be in English.

Do not put internal document/task IDs in comments; put them in commit messages.
Keep the reason and constraints when shortening comments. Preserve runtime strings,
CLI help, immutable migrations, archived fixtures and existing Korean comment lines.
Run `python tools/internal_comment_baseline.py --check` after comment changes.
Its content baseline may only shrink; a removed reference does not permit a new one.
The read-only `--dump-baseline --offset N --limit M` command emits baseline rows
for review; concatenate all pages before replacing the baseline. Never add entries
to make a check pass.

Use `python tools/verify_comment_changes.py` to compare modified runtime syntax
with HEAD, including parser diagnostics. `--compare-client-tests` runs Vitest
against a temporary HEAD export and the current tree using installed dependencies.
It reports added failures and test counts; a clean comparison does not mean an
already failing suite passes. Use `--client-test tests/path.spec.ts` to narrow a
follow-up comparison. Test-consumed comment markers must remain unchanged.

Keep Korean UI copy, localization dictionaries, templates, SQL data, and test
expectation strings unchanged. Translate explanatory comments and docstrings,
including inline comments. When a comment quotes an actual UI label, retain the
quoted label exactly so that it remains searchable.

Run `python tools/korean_comment_baseline.py --check` from the repository root.
After translating existing comments, run the same command with `--write` to
remove their baseline entries. An existing baseline may only shrink: additions
are rejected by the writer and must also be rejected in review. Do not replace
or delete the baseline to admit new Korean comments. The scanner uses Python's
standard library and the existing TypeScript/Vue packages in `client_gui`;
prepare those dependencies with `npm ci` in `client_gui` before running it.

The guard compares normalized comment hashes and duplicate counts, not just
line totals. Adding a different comment while removing an old one still fails.
Keep the existing census and its allowlist unchanged.


## 1. Folder structure

The test tree mirrors the server packages two levels deep. A test for `server/flowgate/flow/graph/...`
belongs in `server/tests/flow/graph/`.

| Folder | What it holds |
| --- | --- |
| `tests/<top>/<sub>/` | Tests of the server package `flowgate/<top>/<sub>` (for example `flow/graph`, `flow/workflow`, `flow/workplan`, `delivery/gate`) |
| `tests/card_commands/`, `tests/shared/` | Tests of the packages that are one level deep |
| `tests/boot/` | The assembled app, the server-root modules and the routers |
| `tests/migrations/` | Migration and legacy-data tests |
| `tests/e2e/` | Scenario tests that run a whole flow through the public routes |
| `tests/architecture/` | Rules over the source tree and the test tree (imports, cycles, duplicates, test file rules, route coverage) |
| `tests/testkit/` | Shared support code: fixtures, fakes, data builders, plugins. It holds no tests |

Rules for the tree:

- Only the folders of the table sit directly under `tests/`: the top packages of `server/flowgate` (except
  `app`, which `boot` covers), `boot`, `migrations`, `architecture`, `e2e` and `testkit`. Any other folder
  there, such as an old `modules/` or `regression/` that a merge brings back, fails
  `tests/architecture/test_test_tree_rules.py`. `__pycache__` and hidden folders are not counted.
- Test folders have no `__init__.py`. `testkit` is the only importable test package; `tests/conftest.py`
  registers it by its location.
- `conftest.py` files hold fixtures for their folder only. Shared fixtures belong in `testkit`.
- Structure checks over the source tree (import direction, cycles, duplicated definitions, blocking calls
  on the event loop, process spawning) live in `tests/architecture/`, not in the package folders.

## 2. File rules

`tests/architecture/test_test_tree_rules.py` runs these rules over every allowed top-level folder of the tree
(`testkit` is exempt). The files of a folder outside the allowed ones are not checked one by one: the
folder itself fails the top-level folder check.

- File name: `test_<what is verified>.py`. No card number, Flow number, `_partNN` or prefix.
  Test name: `test_<situation>_<expected result>`.
- One file has at most 400 lines, 30 tests and 120 seconds.
- A file that grows past a limit is split: create a folder named like the file without `test_`
  (`test_run_stop.py` -> `run_stop/test_while_review.py`) and move the tests into it. The original file
  is removed; a folder next to its own original file fails the rules.
- A test file imports the server and `testkit` only, never another test file.
- Call the server through its public entries: HTTP routes, public service functions and ports. Do not
  call functions whose names start with an underscore.
- Do not replace attributes of `flowgate` modules in a test file (`monkeypatch.setattr`, `mock.patch`,
  assignment). Stand-ins are written once in `testkit/fakes`.
- The database is a real SQLite copy with the real `FlowGateStore` (`store` fixture). No fake store, no
  `sqlite3.connect`, no `INSERT` in a test file. Create data with `testkit.seed` builders.
- No `time.sleep`. Use the `clock` fixture or `testkit.wait`.
- No execution-tier markers and no area markers; every file runs the same way.
- Inputs that differ for the same check use one `parametrize`. Tests do not depend on each other's order
  or leftover data.
- A route counts as covered when a test requests it on an HTTP client (`client`, `api_client()`,
  `*_client`) inside a test function and asserts on the response.
- Comments and docstrings are in English and only where they are needed.
- A server bug found while testing is not fixed in a test card. Mark the test
  `pytest.mark.xfail(strict=True, reason="server bug: <one line>")` and report it.

## 3. Using `testkit`

`tests/testkit/README.md` lists every fixture and builder. In short:

```python
from testkit import seed


def test_admin_lists_projects_after_one_is_created(client, admin_user):
    project = seed.projects.create_project(admin_user)

    response = client.get("/api/v1/projects")

    assert response.status_code == 200
    assert project["project_id"]
```

- Fixtures: `store` (real `FlowGateStore` on this test's database copy), `api_client` / `client` /
  `admin_user` (HTTP clients), `clock` (fake clock), `event_sink`, `git_remote`, `storage_root`,
  `ai_executor` (stands in for provider CLIs and APIs).
- Builders: `seed.users`, `seed.projects`, `seed.flows`, `seed.cards`, `seed.documents`,
  `seed.conversations`, `seed.tokens`, `seed.providers`, plus one module per package
  (`seed.ai_source`, `seed.delivery_gate`, ...). They call the real services.
- Stand-ins for the outside world are in `testkit/fakes`; add one there instead of patching in a test.
- Waiting: `testkit.wait.until(predicate, timeout=5)` and `wait.never(predicate, duration=0.2)`.
- Run tests through `tools/test_run.py`. It puts the server root on the import path; plain `pytest` does not.

## 4. Running tests

Run from the repository root. There are four commands:

```text
python tools/test_run.py server/tests/flow/graph                       # named files or folders
python tools/test_run.py --changed=flowgate/flow/graph/run/stop.py     # the test folders that cover those server paths
python tools/test_run.py --all                                         # every test file, split by file across workers
python tools/test_run.py --all --db=postgres                           # everything on that database (or --db=mysql)
```

- `--db=postgres` needs `FLOWGATE_PG_TEST_DSN`; `--db=mysql` needs `FLOWGATE_MYSQL_TEST_DSN`.
- `--plan` prints the selected files and the pytest command without running anything.
- Arguments after `--` go to pytest (`python tools/test_run.py <folder> -- -k stop`).
- `--changed` takes paths relative to `server/`. Include changed test files too: `tests/<path>` selects
  that path, and `tests/testkit/...` selects `tests/architecture`.
- The result lists `FILE-TIME` for every file and `OVER-LIMIT` for files past the limit.

### Time limit

Every test file is limited to **120 seconds**, counting setup, call and teardown. The once-per-session
database and git originals are not counted. A file that reaches the limit is stopped and reported as
failed, and the files that have not run yet still run. The limit is never raised: split the file
(section 2).

### While developing

Run only the tests that correspond to the files you changed: name the test file or folder, or pass the
changed server paths to `--changed`. Run the whole suite only through `--all`; CI does that.

## 5. CI

`.github/workflows/ci.yml` runs `python -m compileall`, then `python tools/test_run.py --all` for the server
and the production build for the client.

## 6. Client

The client is `client_gui/`. Run from that folder:

```text
npm run typecheck                          # vue-tsc -b
npm test                                   # vitest run, the whole suite
npm run test:related -- <changed files>    # specs related to changed files
```

- Tests do not contact a real server: `tests/setup/blockNetwork.ts` blocks XHR and fetch. Mock
  `@shared/api` when a response is needed.
- Mount tests must observe a ready component tree. Before asserting that something is absent, verify
  that the UI has rendered.
