// The Git station window over a project with one branch of each kind, and what the specs press, send and read there.
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { commit, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { PROJECT_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

const GIT = '/api/v1/projects/p/git'
export const branch = (name: string, kind: string, more: Raw = {}): Raw =>
  ({ name, kind, can_be_create_source: kind === 'base' || kind === 'local', can_delete: kind === 'local', ahead_of_base: 0, behind_base: 0, ...more })
export const BRANCHES = [
  branch('main', 'base', { delete_blocked_reason: 'branch_is_base', has_remote_counterpart: true }),
  branch('feat/topic', 'local', { ahead_of_base: 2, has_remote_counterpart: true }),
  branch('held', 'local', { can_delete: false, delete_blocked_reason: 'branch_unmerged_commits' }),
  branch('odd', 'local', { can_delete: false, delete_blocked_reason: 'something_new' }),
  branch('old', 'remote_only'),
  branch('fg/flow/v1/9', 'internal_slot', { connected_group_id: 'g9' }),
]
export const MERGE = { merge_id: 31, source_branch: 'feat/topic', target_branch: 'main', state: 'conflict' }

export const config = (url: string): Reply => apiFake.ok({ ok: true, configured: true, config: { repo_url: url, enabled: true } })

/** The history on main, which is the project's base too; `base` changes both. */
export function historyOf({ base = {}, ...more }: { base?: Raw } & Raw = {}): Raw {
  const main = { branch: 'main', tip: 'm2', remote_tip: 'm1', ahead: 13, behind: 0, ...base }
  return {
    ok: true,
    base: main,
    project_base: main,
    default_base: main.branch,
    base_choices: [main.branch],
    refs: [
      { name: 'main', kind: 'base', tip: 'm2', compared_to: 'origin/main', ahead: main.ahead, behind: main.behind, old: false },
      { name: 'feat/topic', kind: 'local', tip: 't2', compared_to: 'main', ahead: 2, behind: 1, old: false },
    ],
    flows: [{ group_id: 'g9', flow_no: 9, title: 'Tools', branch: 'fg/flow/v1/9', state: 'working', archived: false, work_base: 'main', merged: false, old: false }],
    commits: [commit('t2', ['t1']), commit('t1', ['m1']), commit('m2', ['m1']), commit('m1', [])],
    next_cursor: null,
    ...more,
  }
}

export interface StationSetup { settings?: Reply; base?: Raw; branches?: Raw[]; merges?: Raw[]; refused?: string[]; real?: boolean; histories?: Reply[]; locale?: 'ko' | 'en' | 'ja'; changed?: () => void }
/** Answers what the station of any project reads. */
export function serveStation({ settings = config('https://git.test/p.git'), base = {}, branches = BRANCHES, merges = [], refused = [], histories = [apiFake.ok(historyOf({ base }))] }: StationSetup = {}): void {
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({
    capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer', Object.fromEntries(refused.map((action) => [action, { reason: 'role_limit' }]))),
  }))
  apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches, open_branch_merges: merges }))
  apiFake.on('GET /api/v1/projects/:id/git/config', settings)
  apiFake.on('GET /api/v1/projects/:id/git/history', ...histories)
}
/** Mounts the window over these answers; `real` keeps the shell around it, drawn in <body>: find the station by its component. */
export async function openStation(setup: StationSetup = {}) {
  serveStation(setup)
  const { wrapper } = await mountApp(GitStationWindow, {
    props: { open: true, projectId: 'p', readOnly: false, changed: setup.changed },
    stubs: setup.real ? {} : { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } },
    locale: setup.locale,
  })
  await settle(3)
  return wrapper
}
export type StationScreen = Awaited<ReturnType<typeof openStation>>

export const popup = (w: StationScreen) => w.find('[data-test=station-popup]')
/** How often the branches were read. */
export const reads = () => apiFake.requests.filter((r) => r.method === 'GET' && r.path === `${GIT}/branches`).length
/** The bodies sent to a path of the project's Git. */
export const sent = (method: string, path: string) => apiFake.requests.filter((r) => r.method === method && r.path === `${GIT}${path}`).map((r) => r.body)
export const ops = (w: StationScreen, at = '[data-test=station-detail]') => w.findAll(`${at} [data-op]`).map((button) => button.attributes('data-op'))
export async function press(w: StationScreen, selector: string) { await w.find(selector).trigger('click') }
export async function submit(w: StationScreen) { await popup(w).trigger('submit'); await settle(3) }
/** Pick a branch in the list and press one of its actions in the right column. */
export async function act(w: StationScreen, name: string, op: string) {
  await press(w, `[data-branch="${name}"] .branch-pick`)
  await press(w, `[data-test=station-detail] [data-op=${op}]`)
}
/** Open the menu of a row in the branch list. */
export async function menu(w: StationScreen, name: string) { await press(w, `[data-branch="${name}"] .branch-more`) }
export const toast = () => document.querySelector('.ui-toast-content')?.textContent?.trim()
/** The history after the base moved from m2 to m3. */
export const movedOn = (): Reply => apiFake.ok(historyOf({
  base: { tip: 'm3', remote_tip: 'm3', ahead: 0 }, refs: [{ name: 'main', kind: 'base', tip: 'm3' }, { name: 'feat/topic', kind: 'local', tip: 't2' }],
  flows: [], commits: [commit('m3', ['m2']), commit('m2', ['m1']), commit('t2', ['t1']), commit('t1', ['m1']), commit('m1', [])],
}))
