# testkit

Shared support for `client_gui/tests`. A spec imports a tool by its own file (`@testkit/<folder>/<tool>`), never through an index
file and never another spec. `setup/` is loaded by the vitest config before every spec.

## Running

    cd client_gui
    npx vitest run tests/shared/apiRecovery.spec.ts tests/shared/apiTokenRefresh.spec.ts   # named spec files, full paths
    npm run test:rules                                                                       # the test tree rules
    npm test                                                                                 # everything (CI)

Every spec file is limited to 400 lines, 30 test declarations and 30 seconds (`FILE-TIME` per file, `OVER-LIMIT` files).

## Tools

| Tool | File | What it does |
| --- | --- | --- |
| `mountApp` | `mount/mountApp.ts` | Mounts a component with the app's texts, a new Pinia store and the document; optional in-memory router, stubs, locale. Unmounted after the test |
| `exposed` | `mount/exposed.ts` | The members a component opened with `defineExpose`; any other name fails |
| `commonStubs` | `mount/commonStubs.ts` | Stand-ins for Vue Flow handles and overlays, and teleports |
| `apiFake` | `network/apiFake.ts` | Answers XHR and fetch: `on('GET /path/:id', reply...)`, `ok`, `hold`, `requests`, `sequence`, `unmatched` |
| `httpErrors` | `network/httpErrors.ts` | Named error replies: `httpError`, `unauthorized`, `forbidden`, `notFound`, `conflict`, `serverError`, `badGateway`, `serviceUnavailable`, `gatewayTimeout`, `networkError` |
| `signedIn` | `network/signedIn.ts` | Signs a person in (tokens) and answers `GET /auth/me` with their permissions |
| `resizeObserverFake` | `browser/resizeObserverFake.ts` | `ResizeObserver` that the test triggers with `resize(target, size)` |
| `eventSourceFake` | `browser/eventSourceFake.ts` | `EventSource` connections: `latest().open()`, `.emit(data)`, `.fail()` |
| `webSocketFake` | `browser/webSocketFake.ts` | `WebSocket` connections: `latest().open()`, `.receive(data)`, `.sent` |
| `broadcastChannelFake` | `browser/broadcastChannelFake.ts` | `BroadcastChannel`: `posted()`, `receive(name, data)` |
| `clipboardFake` | `browser/clipboardFake.ts` | `navigator.clipboard`: `writes`, `text`, `rejectNext()` |
| `webLocksFake` | `browser/webLocksFake.ts` | `navigator.locks` in memory: `held()`, `waiting()`, `requested` |
| `windowOpenCapture` | `browser/windowOpenCapture.ts` | Records `window.open` calls and the windows they answered (`location`, `closed`, `opener`); `{ blocked: true }` answers null |
| `locationFake` | `browser/locationFake.ts` | `window.location` in memory; `navigations` lists the moves, nothing navigates |
| `downloadCapture` | `browser/downloadCapture.ts` | Records anchor-click downloads and gives `URL.createObjectURL` an in-memory version |
| `elementSize` | `browser/elementSize.ts` | Gives an element (or all elements) a size and position |
| `consoleCapture` | `browser/consoleCapture.ts` | Records `console` output instead of printing it |
| `cryptoFake` | `browser/cryptoFake.ts` | Predictable `crypto.randomUUID` and `getRandomValues` |
| `fixedRandom` | `browser/fixedRandom.ts` | `Math.random` answers the given values |
| `xterm` | `modules/xterm.ts` | Stand-in for `@xterm/xterm` and `@xterm/addon-fit` (the config maps both names to it); `terminals` lists the created ones |
| `fakeClock` | `time/fakeClock.ts` | Fake timers and time: `advance(ms)`, `setNow`, `pending`, `restore` |
| `settle` | `time/settle.ts` | Waits for pending promises and the view update |
| `waitUntil` | `time/waitUntil.ts` | Waits until a condition holds; counted in event-loop turns |
| `deferred` | `time/deferred.ts` | A promise the test resolves or rejects later |
| `testTreeRules` | `rules/testTreeRules.ts` | The judgments of the tree rules T1 to T9 (architecture specs only) |
| `sourceFiles` | `rules/sourceFiles.ts` | Lists and reads files; `scanCode` blanks comments, strings and the text of templates but keeps the code inside `${ }` (architecture specs only) |
| `fakeTree` | `rules/fakeTree.ts` | A small tests/src tree in a temporary folder, removed after the test (architecture specs only) |
| `capabilities` | `seed/shared/permissions/capabilities.ts` | Permission answers: `grantSystemAdmin`, `grantProject`, `setCurrentUserWithCaps`, `wireBlock`, ... |

## Setup (not importable tools)

| File | What it does |
| --- | --- |
| `setup/network.ts` | Installs `apiFake` before each test; a request without a reply fails the test; nothing reaches a real server |
| `setup/browserState.ts` | Empties storage and document, deletes the access token, unmounts, restores the real clock |
| `setup/fileTimeReporter.ts` | Prints `FILE-TIME <path> <seconds>` per file; over 30 seconds prints `OVER-LIMIT <path>` and fails the run |

## Rules for spec files

- Import only `@/`, `@shared/`, `@testkit/` (not `rules`), `vitest`, `@vue/test-utils`, `vue`, `pinia`, `vue-router`, `vue-i18n`. Architecture specs may also import `@testkit/rules/` and `node:fs`, `node:fs/promises`, `node:path`, `node:os`.
- No `vi.mock`, `vi.spyOn`, `vi.stubGlobal`, fake timers by hand, `vi.waitFor`, real timers, `wrapper.vm`, assigning to any property of `window`, `globalThis`, `navigator`, `location` and the like (`navigator.clipboard = x`, `window.location.href = y`), skip/only/todo or snapshots. `vi.fn()` and storage seeding are allowed.
- Titles are English, unique in the file, without internal ids (for a template title with `${ }` the fixed text is checked); `it.fails` titles start with `product bug: `.
- At most 400 lines, 30 test declarations and 30 seconds per file; the name is `<what>.spec.ts` (letters and digits, no number tags), and a spec sits in the folder of the source it tests.
- A tool that is missing from this list is added under `testkit/seed/<src path>/` by the card that owns that source path.
