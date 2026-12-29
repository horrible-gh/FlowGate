# Settings Feature

v0.2 Environment Settings (flowgate.v02.0020, approved mockups 11~14; reorganised by flowgate.v02.0076; laid
out after the MirageGlass deck `1jnmunhp` screen ⑩ "Environment Settings" by flowgate.v02.0077).

- Screen (flowgate.v02.0077, mockup ⑩): every settings screen is the settings navigation
  (`components/SettingsNav.vue`: Settings overview, the scopes of the shared menu with their reach, and
  under the scope shown the page's own sub-navigation) beside one content card — head (icon, title,
  one-line description, actions) and a body of sections / setting rows / tables (`settings.css`).
  The 0076 breadcrumb, scope tab row and sub-navigation title are gone. The overview uses the same
  navigation without `SettingsShell`. System's pages are listed under Operations / Execution resources.

- Routes: every `/app/settings` screen is a lazily loaded child of `SettingsLayout`
  (`routing.ts`, listed in `app/router/settingsRoutes.ts`, registered in `app/router/index.ts`). The layout shows a
  neutral loading state while `/auth/me` is still out and mounts no settings view until then.
- Phone: More › Settings (`app/mobile/panes/more/settings`) opens the same screens with a router of its own over the
  same table. Its frame (`components/phoneFrame.ts`) makes `SettingsShell` leave out the navigation and the screens draw
  their wide tables as `components/PhoneList.vue`; `ModalShell phone-full` puts the add / edit windows over the whole
  screen. A new screen with a wide table needs a phone list too.
- Access (`access.ts`): each screen that needs a permission names it (system actions such as `system.user.read`, or
  `project.settings.read` in some visible project for the project screens) and is shown only when the server's
  capabilities (`shared/permissions`, from /auth/me and the project list) allow it; anyone else is replaced onto the
  overview with a "no permission" notice before the view mounts. Nothing reads `is_admin` or a role name
  (flowgate.v02test.0090). The retired
  `/settings/workspaces[/…]` and `/settings/system/security` URLs, and any `/settings/*` path
  without a registered view, are replaced onto the overview (no query/hash kept). This is a
  GUI exposure rule only — the server's permission checks are unchanged.
- Menus (`settingsMenu.ts`): the hub cards, the scope headings of `SettingsNav` and the System
  sub-navigation list a screen only once its route is registered and its `requires` (same rule as the route guard,
  `isSettingsRequirementMet`) is allowed by the server, so nothing is shown as
  "Coming soon" or disabled. Registered today: the overview, My settings › Account / Display / Security / Sessions,
  Manage › Users / Teams / Workspaces, Project (selection — with the all-projects table for a system administrator — +
  General information / Storage paths / Git) and System › General / System Agent / Voice input.
- System › General (`SystemGeneralSettingsView`; flowgate.v02.0076 T#3, D §2.5), administrators only:
  - Storage Root: GET `/api/v1/system/storage-root` (configured_value / effective_value /
    effective_source / env_override), read only — no input, save or move, and `storage_root` is
    never sent. `/system/settings/storage-root` is a different contract and is not used.
  - Flow work folder (v02test.0186 F186-5): the `flow_work_dir` row of GET `/api/v1/system/settings`, saved alone on
    PATCH `/api/v1/system/settings`. The value is the `work` folder itself; a blank stored value means the default
    `${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work`, which the field
    shows. Clearing the field (or ↺) sends a blank value. The field is as wide as the storage folder line and shows a
    long value whole on hover. `storage_root` handling is unchanged.
  - Work folder, Scratch retention and the attachment upload limit are auto-saving lines (`components/AutoSettingRow.vue`,
    v02test.0186 F186-8): no save button, a value is saved when the field is left or Enter is pressed (the Scratch
    unit at once), ↺ shows while the value differs from its default (work folder: the default above, Scratch: 7 day,
    upload limit: 20), and the Autosave indicator in the title reports the saves.
  - Scratch retention and the attachment upload limit from the rows of GET `/api/v1/system/settings`,
    saved separately on PATCH `/api/v1/system/settings`: `scratch_ttl_value` + `scratch_ttl_unit`
    together in one request (strings, never minutes; the server writes the pair in one
    transaction; the line shows the stored pair in its own unit and sends the typed value in the chosen unit as it
    is, 120 minute stays 120 minute; the server's rule applies before sending, so "06" is refused and a stored
    pair it would not accept, e.g. unit week, stays editable with that rule shown until a valid pair or ↺ is saved),
    `attach_upload_max_mb` alone (MB per file, 1~100, default row 20; it replaced `attach_read_max_mb`,
    v02test.0162 F162-4). Its input is corrected when the field is left or on Enter, before it is saved (over
    100 → 100, not a number or 0 and below → 1, no range message) and the server's answer fills the field again.
    `test_image_format` alone (how a new test evidence image is stored: `png256_webp` by default, `webp`, `png256`,
    `original`), saved at once when chosen. The screen shows no explanatory text, range or default; the Restart required tags and the
    environment variable notice stay. The AI repeat limit is not on this screen (v02test.0096 F96-11):
    the max repeat count is a personal setting only (⚙ AI tab, 1~30). The title AI is not on this screen either
    (v02test.0096 F96-13): it is a personal setting only (⚙ AI tab / AI management › Other settings). A save counts only when `updated` and a re-read GET both match;
    invalid input is never sent, a failure is shown on its line and keeps the input (the re-read value only becomes
    the value the line compares with, so the same input can be sent again); a confirmed save shows the stored value,
    also when the server corrected the input back to the value it had before.
  - No unsaved-change question on this screen (v02test.0186 F186-8): every line saves when it is left. The guard
    (`components/useUnsavedLeaveGuard.ts`) stays on System Agent. In the workspace's Settings tab another tab is no
    leaving: the edits stay and the tab is marked; ×, another settings screen, closing the Designer and the taskbar's
    mobile screen button (touch devices) ask.
- System › System Agent (`SystemAgentSettingsView`; flowgate.v02.0076 T#4, D §2.6), administrators
  only, on the single `/api/v1/system/agents` family (`api/v1/agent_routes.py`, the one the old
  `client/src/settings` AgentsView used):
  - Screen (flowgate.v02.0077): counts (Registered remote Agents / Online / Needs attention), filter chips (All /
    Online / Needs attention / Remote / Local) and a name · ID search over the one GET answer, then a table of
    Agent / Status / Capabilities. The state per row (`agentState.ts`) follows the server's order: local →
    Disabled → Unregistered / Enrollment pending → Revoked → Protocol incompatible → Online / Offline; Needs attention = an enabled
    remote Agent that is waiting, refused, offline or has a capability allowed but not reported.
    The capability tags read Available / Allowed but not reported / Reported but not allowed / Not allowed.
  - A row opens the Agent in a drawer above the list (Close, the backdrop and Esc close it; unsaved
    input is asked about first; closing drops the selection, the typed values and a shown token).
    The drawer holds the state notice, Connection / Execution (the GET's fields), Capabilities (Server permission switch ×
    Agent report = Result), Settings (name, local path), Enrollment / Credentials and, in its foot, Delete / Disabled ·
    Enable again / Save. New Agent opens in the same drawer. No form stays open beside the list.
  - `?agent=<id>` (the overview's Inspect) opens that Agent once the list is read; the query is dropped.
  - GET `/system/agents` (the list answer carries each Agent's detail); POST `/system/agents` for a
    local (`connection_mode` null, optional executable path) or remote (`agent_pull`, no path)
    Agent with the ai_cli / ai_api / storage capabilities (settings only — no storage, AI-job or
    personal-Agent control); PATCH `/system/agents/{aid}` with only the changed name / path /
    capabilities, or `enabled` alone for Disabled · Enable again (never `location`).
  - POST `…/enrollments` and `…/credential/revoke` send the route's Empty body `{}`; DELETE only for
    an Agent without registration history (the server answers 409 otherwise).
  - State shown as the GET reports it: enabled, registration / credential / enrollment status,
    online (local = not applicable), last heartbeat, protocol version · compatibility, agent
    version, OS / architecture, configured / reported / effective capabilities. Online is not
    "can run" or "running".
  - Issue token · Revoke credentials · Delete · Disabled are confirmed first with their impact (cancel = no
    request; no second request while one is out). A change is done only when its answer and the
    list re-read agree; a refusal (403 / 409 / 503 …) keeps its message and the re-read list.
  - The enrollment token is held in the view's memory from the 201 answer only, and dropped on
    another Agent, a change, revoke, delete or leaving. Never logged, stored, put in the URL or a
    toast. `/agent/enrollments` and `/agent/heartbeat` (the Agent runtime) are never called.
  - Every request belongs to the epoch it was sent in; leaving the screen, a lost token, another
    person or a lost administrator role ends it. An answer arriving after that is dropped: no
    token kept, no re-read, no notice.
  - The form keeps the confirmed values apart from the typed ones. A re-read moves untouched fields
    to the server's new value (another administrator's change is never sent back) and keeps the
    touched ones; PATCH carries the touched fields only.
  - Unsaved name / path / capability or create input is guarded like System › General, also when
    switching to another Agent or starting New Agent inside the screen. Leave without saving throws
    the typed values away: cancelling New Agent shows the confirmed values again.
- Project (flowgate.v02.0076 T#5, D §2.3 / §2.4), administrators only, read only except the commit message style. Screen
  (flowgate.v02.0077): the picker (by project name) and Reload sit in the navigation; the Project
  Selection panel shows only while no listed project is open, so a section is the only card. General information no
  longer shows the project ID (an internal key, kept in the URL).
  - `ProjectSettingsLayout` is the parent of `/settings/project` and
    `/settings/project/:projectId/{general,paths,git}`. It reads GET `/api/v1/projects?status=all`
    once per entry (`components/useProjectList.ts`); the picker shows active projects by default and
    `Include inactive` adds the rest — a display rule, not a server permission filter. `__SYSTEM__` is dropped
    like every other list consumer does.
  - No project in the URL: a selection hint, no detail GET; a system administrator sees the all-projects table
    in its place (below). A projectId missing from the list:
    Not found, no detail GET (navigation only, not a permission check). `/settings/project/p1`
    without a section is an unknown settings URL (the overview).
  - Only a listed project mounts its section view, keyed by the project, so switching project
    unmounts the old view and its late answers are dropped. Reload repeats the list GET only;
    a selected project gone from the new list clears the selection (notice, back to the picker).
  - In the workspace's Project tab the same screens sit in `components/ProjectTabShell.vue`: the projects as a list
    (name search, Include inactive, Reload) instead of the settings navigation, and Open in Designer beside the
    project's name (it closes no Flow tab; the project's open Flow tab, if any, becomes the active one, asked through
    `core/overlay/taskbarPort.ts`). The dashboard and the Settings tab keep `SettingsShell`. Who may not open the project screens gets
    the project window from the menu (`canOpenProjectSettings` in `access.ts`, used by `app/workspace/tabs.ts`).
  - General information (`ProjectGeneralReadView`): the list row's ID / name / description / active / modules;
    no request, no save.
  - Storage paths (`ProjectPathsReadView`): GET `/api/v1/projects/{id}/storage-root` only —
    configured_value / project_override / effective_value / effective_source / env_override as
    answered, null = Not configured. Never `/system/settings/storage-root`, settings or paths, not even as a
    fallback; no path is worked out on the client.
  - Git (`ProjectGitReadView`): the connection reads GET `/api/v1/projects/{id}/git/config` only. configured=false /
    config=null is Not configured, apart from a failed read. Shows repo_url, provider, enabled, base_branch,
    default_finalize_action, author name / email and whether a secret is registered — the masked
    secret is not kept or shown. `Git settings` (`GitSettingsButton` of `features/git`) opens the connection window,
    which tests, saves and prepares the repository; the values are read again after it. It is there for an
    unconfigured or unreadable project too, and off only when the project row refuses `project.settings.edit`.
    Below it the commit message card (`components/ProjectCommitMessageCard`, `useProjectCommitMessage`): the default
    format or the project's own style, read with GET and saved with PATCH `/api/v1/projects/{id}/settings`
    (`commit_message_mode` / `commit_message_style`, the changed one only). It is apart from the connection: neither
    failure hides the other. The choice is saved at once, the text when its box is left or the card goes away, always to
    the project it was typed for; over 1,000 characters is not sent. A failed save shows the saved value again with a
    toast; a text that could not be sent before leaving is back in the box the next time, also when its save fails only
    after the return. The saves of a project go one after another; one still waiting when the session ends or another
    person signs in is not sent. The answer to an earlier save leaves a later entry alone, even one of the same text; a
    read that a save overtook does not count, and the values are read again after that save. Without
    `project.settings.edit` the values only.
  - 401 / 403 / 500 are shown as errors (Access denied / Failed) with a retry of the same GET — never as an
    empty list, Not configured or success. Requests live in an epoch (`components/useLiveRequests.ts`, the
    System Agent rule): leaving, sign-out, a lost administrator role or a lost token drops the data and
    every answer still out. A lost token is the whole project area's: whichever project view finds it
    (before sending — every GET asks first —, on an answer, or on the 1 s token check of a screen with
    nothing out) ends the list, the picker and every section view together and shows a notice; after
    that Reload / Retry send nothing.
  - Never sent from here: PATCH of any other settings field / paths, storage migrate, Git PUT / DELETE / test-connection /
    provision / reconnect / finalize, legacy `/projects` · `/list/projects` · `/project-settings/pick-folder`.
- Project › Project selection, all-projects table (`components/AllProjectsTable.vue`, D §2.8; formerly
  System › All projects): before a project is chosen, a system administrator (`system.settings.read`, the
  menu rule; on an older server without capabilities, an administrator) sees every project of the same list GET, active and inactive, with an All / Active / Inactive
  display filter that sends nothing; a row opens the first section the person may open in that project.
  Loading / failure / empty / lost-session handling is the selection area's. No Root / Git GET on entry,
  no create / archive / restore / delete. Anyone else keeps the selection hint. The former
  `/settings/system/projects` redirects to `/settings/project`. The server answers this list to any
  signed-in person (`get_current_user` only); showing the table to administrators only does not close
  that existing gap.
- Manage › Users (`SystemUsersView`, `/settings/manage/users`, needs `system.user.read`;
  `/api/v1/system/users…`): moved from System. The former `/settings/system/users` redirects there
  keeping its query and hash (`?create=1`, `#2fa=none`). Unlike Teams / Workspaces it is offered on an
  older server too (administrators), because it uses the existing API. T#3 removed the Workspace tile,
  filter, column, drawer chips and create-time picker; the create body has no `workspace_id`.
  After every change the list is read again; only when that GET succeeds is the change reported
  done. A failed re-read keeps its error above the last list (retry = that GET only, never the
  change), closes the drawer and shows a "not confirmed" warning instead of the success notice.
- My settings (`meApi.ts`, `components/meNav.ts`; flowgate.v02.0076 T#2), open to every signed-in person.
  Screen (flowgate.v02.0077): sections of setting rows; Security / Sessions lists the sessions as a table and
  opens the three password inputs with Change (Cancel closes them and forgets the input).
  - Account / Display (`MeAccountSettingsView`): `/auth/me` username/email read-only, Display language ko/ja/en
    (`preferred_locale`; `@shared/api` sends it as X-Locale). No request of its own. The completed-card
    retention row was removed in v02test.0055 (no v0.2 screen reads the value); `embedded` draws the panel
    without the page frame for the Designer window (`windows/MeAccountWindow.vue`).
  - Security / Sessions (`MeSecuritySettingsView`): GET `/auth/sessions`, DELETE `/auth/sessions/{sid}` for
    other sessions, POST `/auth/sessions/revoke-others` after a confirmation, the current session via
    POST `/auth/logout` (`core/auth/logout.ts`), POST `/auth/password/change`. No TOTP control: no
    self-service API reports the person's TOTP state and `/auth/totp/setup` would replace a secret.
    `embedded` draws the panel without the page frame for the Designer window (`windows/MeSecurityWindow.vue`).
- Designer windows (`SettingsWindows.vue`, exported from `index.ts`): Preferences, My card management and the My settings
  windows (theme / agents / account / security). The App mounts them while the Designer is shown; the Designer opens them and reads their state
  through `core/overlay/settingsWindows.ts` without importing this feature. Leaving the Designer closes them.
- Overview › Needs attention (flowgate.v02.0077, mockup ⑩): for a system administrator the overview reads
  GET `/api/v1/system/agents` once and lists the Agents that need a look, each with Inspect (→ System
  Agent with that Agent open). A non-administrator's overview sends nothing, and an answer that
  arrives after leaving or after the role went is dropped.
- The Workspace and System › Security views and their API adapter functions stay in the source, but no
  route opens them any more.
