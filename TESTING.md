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

Run from the repository root. There are three commands, and each takes `--db`:

```text
python tools/test_run.py server/tests/flow/graph                       # named files or folders
python tools/test_run.py --changed=flowgate/flow/graph/run/stop.py     # the test folders that cover those server paths
python tools/test_run.py --all                                         # every test file, split by file across workers
python tools/test_run.py --all --shard=1/4                             # the first of four parts of --all
python tools/test_run.py server/tests/infra/db/test_connection.py --db=postgres   # the same selection on that database (or --db=mysql)
```

- `--db=postgres` needs `FLOWGATE_PG_TEST_DSN`; `--db=mysql` needs `FLOWGATE_MYSQL_TEST_DSN`.
  In commands FlowGate starts, use `PG_TEST_DSN` and `MYSQL_TEST_DSN`: it withholds every `FLOWGATE_*` variable.
- The database of a run is a new installation: the revisions the server applies at its start make it. Tests that
  need the migration files of the previous method apply them through `testkit.seed.migrations`.
- `FLOWGATE_TEST_DB_BACKEND` picks what runs the product's queries. Empty: the test's own SQLite backend, or the
  product's SQLAlchemy backend on PostgreSQL and MySQL. `sqlalchemy`: the product's backend on every database.
  Any other value is an error. `--db-backend=<name>` sets it for one run.
- `server/tests/infra/db/test_sqlalchemy_mysql.py` needs `--db=mysql` and makes only its own `fgt_` table in the
  database the address names.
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

`.github/workflows/ci.yml` runs the server tests in four jobs, `Server tests (1/4)` to `Server tests (4/4)`. Each runs
`python -m compileall`, then its part of the suite (`python tools/test_run.py --all --shard=1/4` to `--shard=4/4`).
The job `Server checks` passes only when all four pass.
For the client (job `Client checks`) it runs the production build and then the whole vitest suite (`npm test`); a spec
file that takes more than 30 seconds fails the run (section 6).

## 6. Client

The client is `client_gui/`. Its tests are in `client_gui/tests/` and run with vitest (jsdom). Run from `client_gui/`:

```text
npm run typecheck                                       # vue-tsc -b
npx vitest run tests/shared/apiRecovery.spec.ts ...     # named spec files, full paths (while developing)
npm run test:rules                                      # the test tree rules only
npm test                                                # the whole suite; CI runs this
npm run test:related -- <changed files>                 # specs related to changed files
```

### 6.1 Folders

| Folder under `tests/` | What it holds |
| --- | --- |
| `app/`, `components/`, `core/`, `features/`, `login/`, `shared/` | Specs of the same folders of `client_gui/src` |
| `architecture/` | Structure checks: the test tree rules (`testTree*.spec.ts`) and checks that read source files |
| `testkit/` | Shared tools. It holds no specs. List and one-line descriptions: `tests/testkit/README.md` |
| `setup/` | Files vitest loads before every spec (network, browser state, file time report). It holds no specs |

- No other folder or file sits directly under `tests/`. A spec sits in the folder of the source it mainly tests, to any depth:
  `src/features/designer/center/run/` is tested in `tests/features/designer/center/run/`. Every folder under the six source
  folders has a folder of the same path in `src`. Browser checks outside vitest are not under `tests/`.
- A spec file that grows past a limit is split into a folder named like the source file it tests (`FlowAttachmentWindow.vue`
  -> `FlowAttachmentWindow/deleteQueue.spec.ts`). The folder holds specs only and has no subfolder; the original spec is
  removed. When the spec is not named like a source file, split it into several differently named specs in the same folder.

### 6.2 File rules

- Name: `<what>.spec.ts`, one letter followed by letters and digits only. No number tag (three or more digits in a row, a
  letter followed by two or more digits such as `F135` or `v02`) and no `part` word. Test titles are one English sentence
  "<situation> <expected result>"; no Korean text, no internal ids, no repeated title in a file. Korean screen texts inside
  assertions stay as they are.
- A file has at most 400 lines, 30 test declarations (an `it.each` or a loop counts as one) and 30 seconds, counting setup
  and teardown. Aim for 15–20 seconds per file to leave headroom for CI variability. The test time limit is never raised in a spec.
- A spec imports only `@/`, `@shared/`, `@testkit/` (not `rules`), `vitest`, `@vue/test-utils`, `vue`, `pinia`, `vue-router`
  and `vue-i18n`; never another spec, a relative path or `preview/`.
- Forbidden in a spec, without exception: `vi.mock`, `vi.doMock`, `vi.unmock`, `vi.hoisted`; `wrapper.vm`; real timers,
  `Date.now()` loops; fake timers by hand; `vi.waitFor`, `vi.waitUntil`, `expect.poll`; `vi.stubGlobal`, `vi.stubEnv`,
  redefining or assigning browser globals; `vi.spyOn`; skip, only, todo; snapshots. `vi.fn()` for a function the test
  passes in, and putting values into the jsdom storages, are allowed. Cleaning up is done by `setup/`.
- Reading files and Node features belong to `architecture/` only (`node:fs`, `node:fs/promises`, `node:path`, `node:os`,
  `?raw`, `import.meta.glob`, `@testkit/rules`); process execution is forbidden everywhere. Data that needs hashing or
  compression is built in `testkit/seed`.
- Comments and docs are English (section 0).

### 6.3 Writing a spec

- The real Pinia stores and the real api modules run. Server answers come from `apiFake`, which replaces XHR and fetch
  below `@shared/api`, so the connection gate, token refresh, retries and time limits of `shared/api.ts` are the real ones.
  A request without a reply set by the test fails the test and is named in the failure.
- Browser features, time and waiting come from the tools in `testkit/` (`browser`, `time`, `mount`, `network`, `modules`).
  Mount with `mountApp`; open a component's members only through `exposed`; wait with `settle`, `waitUntil` and `fakeClock`.
- Test data of one feature goes in `testkit/seed/<src path>/`. When a tool is missing, compose the existing ones in your own
  `seed` file; do not patch a module in a spec. Keep the existing tools unchanged.
- Check what a request did through `apiFake.requests` (verb, path, query, body, token) and what the person sees through the
  screen. Assert that something is absent only after asserting that the screen has rendered.

### 6.4 Checking your work

Run only the spec files you wrote or changed, each by its full path (vitest matches a path fragment, so a folder or a short
name would also run other specs): `npx vitest run tests/<path>/<name>.spec.ts ...`. Run the files of one folder together, at
most six per run, and run fewer when the printed `FILE-TIME` values add up to more than 60 seconds. Then run
`npm run test:rules` once, and from the repository root the two comment checks:

```text
python tools/korean_comment_baseline.py --check
python tools/internal_comment_baseline.py --check
```

Do not use `npm test`, a folder run or `npm run test:related` while developing; CI runs the whole suite.

### 6.5 Time limit

The vitest run prints `FILE-TIME <path> <seconds>` for every file. A file over 30 seconds is printed as
`OVER-LIMIT <path>` and the run fails; vitest does not stop the file, the other files still run. Split the file instead of
raising the limit.

### 6.6 A product bug found while testing

A product bug is not fixed in a test card. If the old expectation differs from today's behaviour and nothing (commit message,
requirement, code comment) shows today's behaviour is intended, write the test for the expected behaviour and mark it
`it.fails('product bug: <one line>', ...)`, then report it. `it.fails` fails once the bug is fixed, and the card that
fixes it removes the mark. A test that is unstable is not marked: find the cause (real time, order dependence, missing cleanup).
