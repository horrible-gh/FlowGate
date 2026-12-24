import { beforeEach, describe, expect, it } from 'vitest'
import GitStationBranches from '@/features/git/GitStationBranches.vue'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { toStationCatalog, toStationHistory } from '@/features/git/stationWire'
import { mountApp } from '@testkit/mount/mountApp'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station's branch list, the small window beside a pressed button and every request it sends.
type Raw = Record<string, unknown>
const GIT = '/api/v1/projects/p/git'
const commit = (sha: string, ...parents: string[]): Raw =>
  ({ sha, parents, subject: `do ${sha}`, author: 'Kim', committed_at: '2026-12-24T10:00:00+09:00', kind: 'commit', landed_by: null, group_id: null })
const branch = (name: string, kind: string, more: Raw = {}): Raw =>
  ({ name, kind, can_be_create_source: kind === 'base' || kind === 'local', can_delete: kind === 'local', ahead_of_base: 0, behind_base: 0, ...more })
const BRANCHES = [
  branch('main', 'base', { delete_blocked_reason: 'branch_is_base', has_remote_counterpart: true }),
  branch('feat/topic', 'local', { ahead_of_base: 2, has_remote_counterpart: true }),
  branch('held', 'local', { can_delete: false, delete_blocked_reason: 'branch_unmerged_commits' }),
  branch('odd', 'local', { can_delete: false, delete_blocked_reason: 'something_new' }),
  branch('old', 'remote_only'),
  branch('fg/flow/v1/9', 'internal_slot', { connected_group_id: 'g9' }),
]
const MERGE = { merge_id: 31, source_branch: 'feat/topic', target_branch: 'main', state: 'conflict' }

const config = (url: string): Reply => apiFake.ok({ ok: true, configured: true, config: { repo_url: url, enabled: true } })
/** The base and a branch of a project whose origin was never read, or is still empty. */
const UNREAD = { base: { remote_tip: null, ahead: null, behind: null }, branches: [branch('main', 'base'), branch('topic', 'local')] }

interface Setup { settings?: Reply; base?: Raw; branches?: Raw[]; merges?: Raw[]; refused?: string[]; real?: boolean }
async function open({ settings = config('https://git.test/p.git'), base = {}, branches = BRANCHES, merges = [], refused = [], real = false }: Setup = {}) {
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({
    capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer', Object.fromEntries(refused.map((action) => [action, { reason: 'role_limit' }]))),
  }))
  apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches, open_branch_merges: merges }))
  apiFake.on('GET /api/v1/projects/:id/git/config', settings)
  apiFake.on('GET /api/v1/projects/:id/git/history', apiFake.ok({
    ok: true,
    base: { branch: 'main', tip: 'm2', remote_tip: 'm1', ahead: 13, behind: 0, ...base },
    refs: [{ name: 'main', kind: 'base', tip: 'm2' }, { name: 'feat/topic', kind: 'local', tip: 't2' }],
    flows: [{ group_id: 'g9', flow_no: 9, title: 'Tools', branch: 'fg/flow/v1/9', state: 'working', archived: false }],
    commits: [commit('t2', 't1'), commit('t1', 'm1'), commit('m2', 'm1'), commit('m1')],
    next_cursor: null,
  }))
  const { wrapper } = await mountApp(GitStationWindow, {
    props: { open: true, projectId: 'p', readOnly: false },
    stubs: real ? { teleport: true } : { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } },
  })
  await settle(3)
  return wrapper
}
type Wrapper = Awaited<ReturnType<typeof open>>

beforeEach(() => resetCapabilities())

const popup = (w: Wrapper) => w.find('[data-test=station-popup]')
const reads = () => apiFake.requests.filter((r) => r.method === 'GET' && r.path === `${GIT}/branches`).length
const sent = (method: string, path: string) => apiFake.requests.filter((r) => r.method === method && r.path === `${GIT}${path}`).map((r) => r.body)
const refuse = (code: string, status = 409, details: Raw = {}): Reply => apiFake.ok({ ok: false, error: { code, details } }, status)
const ops = (w: Wrapper, at = '[data-test=station-detail]') => w.findAll(`${at} [data-op]`).map((button) => button.attributes('data-op'))
async function press(w: Wrapper, selector: string) { await w.find(selector).trigger('click') }
async function submit(w: Wrapper) { await popup(w).trigger('submit'); await settle(3) }
/** Pick a branch in the list and press one of its actions in the right column. */
async function act(w: Wrapper, name: string, op: string) {
  await press(w, `[data-branch="${name}"] .branch-pick`)
  await press(w, `[data-test=station-detail] [data-op=${op}]`)
}
/** Open the menu of a row in the branch list. */
async function menu(w: Wrapper, name: string) { await press(w, `[data-branch="${name}"] .branch-more`) }
const toast = () => document.querySelector('.ui-toast-content')?.textContent?.trim()
/** The history after `base` moved from m2 to m3. */
const movedOn = (more: Raw = {}): Reply => apiFake.ok({
  ok: true, base: { branch: 'main', tip: 'm3', remote_tip: 'm3', ahead: 0, behind: 0 }, refs: [{ name: 'main', kind: 'base', tip: 'm3' }, { name: 'feat/topic', kind: 'local', tip: 't2' }],
  flows: [], commits: [commit('m3', 'm2'), commit('m2', 'm1'), commit('t2', 't1'), commit('t1', 'm1'), commit('m1')], next_cursor: null, ...more,
})

/** The list alone, with what the window hands it. */
async function mountList(props: Raw = {}, merges: Raw[] = []) {
  const catalog = toStationCatalog({ branches: BRANCHES, open_branch_merges: merges })
  const history = toStationHistory({
    base: { branch: 'main', tip: 'm2', remote_tip: 'm1', ahead: 13, behind: 0 }, refs: [], commits: [],
    flows: [{ group_id: 'g9', flow_no: 9, title: 'Tools', branch: 'fg/flow/v1/9', state: 'working' }],
  })
  const { wrapper } = await mountApp(GitStationBranches, {
    props: { ...catalog, history, pick: null, loading: false, error: '', canCreate: true, busy: false, ...props },
  })
  return wrapper
}

describe('Git station branch list', () => {
  it('shows the four groups opened, and folds and opens one', async () => {
    const w = await open()
    expect(w.findAll('.branch-group').map((group) => group.attributes('aria-label'))).toEqual(['베이스', '일반', '원격', 'FlowGate 관리'])
    const flow = () => w.find('[data-branch="fg/flow/v1/9"]')
    expect(flow().find('.branch-flow').text()).toBe('F9')
    expect(flow().find('.branch-name').text()).toBe('Tools')
    await press(w, '[data-group=managed] .branch-group-head')
    expect(flow().exists()).toBe(false)
    await press(w, '[data-group=managed] .branch-group-head')
    expect(flow().exists()).toBe(true)
  })

  it('sets the folder of a branch name apart from its last part', async () => {
    const w = await mountList()
    const name = (branchName: string) => w.find(`[data-branch="${branchName}"] .branch-name`)
    expect([name('feat/topic').find('i').text(), name('feat/topic').text()]).toEqual(['feat/', 'feat/topic'])
    expect([name('held').find('i').text(), name('held').text()]).toEqual(['', 'held'])
  })

  it('shows only counts above zero, none of a remote branch, and the state instead of them', async () => {
    const far = branch('far', 'remote_only', { ahead_of_base: 4, behind_base: 5 })
    const both = branch('both', 'local', { ahead_of_base: 3, behind_base: 1 })
    const { branches } = toStationCatalog({ branches: [...BRANCHES, far, both] })
    const counts = (w: Wrapper, name: string) => w.findAll(`[data-branch="${name}"] small`).map((count) => count.text())
    const w = await mountList({ branches })
    expect(['main', 'feat/topic', 'both', 'held', 'far'].map((name) => counts(w, name))).toEqual([['↑13'], ['↑2'], ['↑3 ↓1'], [], []])
    const merging = await mountList({}, [MERGE])
    expect(['main', 'feat/topic'].map((name) => counts(merging, name))).toEqual([[], []])
    expect(merging.find('[data-branch="feat/topic"] .branch-state').attributes('aria-label')).toBe('합치는 중')
  })

  it('offers the menu on every row with something to do, a Flow among them, from its button and on a right click', async () => {
    const asked: unknown[] = []
    const actionsOf = (pick: { kind: string; name?: string }) => {
      asked.push(pick)
      return pick.name === 'held' ? [] : [{ op: 'open_flow', blocked: null }]
    }
    const w = await mountList({ actionsOf })
    expect(asked).toContainEqual({ kind: 'branch', name: 'old', remote: true })
    const rows = w.findAll('.branch-row').filter((row) => row.find('.branch-more').exists()).map((row) => row.attributes('data-branch'))
    expect(rows).toEqual(['main', 'feat/topic', 'odd', 'old', 'fg/flow/v1/9'])
    const more = w.find('[data-branch="fg/flow/v1/9"] .branch-more')
    await more.trigger('click')
    await w.find('[data-branch="feat/topic"]').trigger('contextmenu', { clientX: 12, clientY: 34 })
    await w.find('[data-branch=held]').trigger('contextmenu')
    expect(w.emitted('choose')?.map(([row]) => (row as { name: string }).name)).toEqual(['fg/flow/v1/9', 'feat/topic'])
    expect(w.emitted('pickMenu')).toEqual([
      [{ kind: 'flow', groupId: 'g9' }, more.element],
      [{ kind: 'branch', name: 'feat/topic', remote: false }, { x: 12, y: 34 }],
    ])
  })

  it('marks the row of a picked Flow, and not for a merge it landed with', async () => {
    const picked = async (pick: Raw) => (await mountList({ pick })).findAll('.is-picked').map((row) => row.attributes('data-branch'))
    expect(await picked({ kind: 'flow', groupId: 'g9' })).toEqual(['fg/flow/v1/9'])
    expect(await picked({ kind: 'flow', groupId: 'g9', sha: 'm1' })).toEqual([])
  })

  it('opens the menu of the list also by a right click on a row or a label of the graph', async () => {
    const w = await open()
    const rows = () => w.findAll('[data-popup=menu] [role=menuitem]').map((row) => row.text())
    await menu(w, 'feat/topic')
    const listed = rows()
    expect(ops(w, '[data-popup=menu]')).toEqual(['merge', 'create', 'delete'])
    for (const place of ['[data-sha=t2]', '[data-sha=t2] .graph-label']) {
      await press(w, '[data-branch=main] .branch-pick')
      expect(popup(w).exists()).toBe(false)
      await w.find(place).trigger('contextmenu', { clientX: 40, clientY: 60 })
      expect(rows()).toEqual(listed)
      expect(w.find('[data-test=station-detail] h3').text()).toBe('feat/topic')
    }
    await press(w, '[data-popup=menu] [data-op=delete]')
    expect(popup(w).attributes('data-popup')).toBe('delete')
  })

  it('shows only the buttons the permissions allow', async () => {
    const buttons = (w: Wrapper) => ['station-new', 'station-push', 'station-fetch', 'station-abort'].filter((name) => w.find(`[data-test=${name}]`).exists())
    const noEdit = await open({ merges: [MERGE], refused: ['project.settings.edit'] })
    expect(buttons(noEdit)).toEqual(['station-push', 'station-fetch', 'station-abort'])
    await press(noEdit, '[data-branch="feat/topic"] .branch-pick')
    expect(ops(noEdit)).toEqual(['merge'])
    noEdit.unmount()
    resetCapabilities()
    const noMerge = await open({ merges: [MERGE], refused: ['project.git.merge', 'project.git.write'] })
    expect(buttons(noMerge)).toEqual(['station-new'])
    expect(noMerge.find('[data-test=station-band]').exists()).toBe(true)
    await press(noMerge, '[data-branch="feat/topic"] .branch-pick')
    expect(ops(noMerge)).toEqual(['create'])
  })
})

describe('Git station actions', () => {
  it('creates a branch from the picked one and reads everything again', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches', apiFake.ok({}))
    const w = await open()
    await press(w, '[data-branch="feat/topic"] .branch-pick')
    await press(w, '[data-test=station-new]')
    expect(w.findAll('[data-test=branch-source] option').map((option) => option.text())).toEqual(['main (베이스)', 'feat/topic', 'held', 'odd'])
    expect(w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled).toBe(true)
    await w.find('[data-test=branch-name]').setValue(' next ')
    const before = reads()
    await submit(w)
    expect(sent('POST', '/branches')).toEqual([{ name: 'next', source_branch: 'feat/topic' }])
    expect(popup(w).exists()).toBe(false)
    expect(reads()).toBe(before + 1)
    expect(w.emitted('changed')).toHaveLength(1)
    expect(toast()).toBe('next 만듦')
  })

  it('merges without a push unless it is asked for, and marks both branches meanwhile', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, status: 'merged' }))
    const w = await open()
    await act(w, 'feat/topic', 'merge')
    expect(w.find<HTMLSelectElement>('[data-test=merge-source]').element.value).toBe('feat/topic')
    expect(w.find<HTMLSelectElement>('[data-test=merge-target]').element.value).toBe('main')
    expect(w.find('[data-test=merge-count]').text()).toBe('커밋 2개')
    expect(w.find('[data-sha=t2] [data-end=merge_from]').exists()).toBe(true)
    expect(w.find('[data-sha=m2] [data-end=merge_into]').exists()).toBe(true)
    expect(w.find('[data-test=merge-backlog]').exists()).toBe(false)
    await submit(w)
    expect(toast()).toBe('feat/topic → main')
    expect(w.find('[data-end]').exists()).toBe(false)
    await act(w, 'feat/topic', 'merge')
    await w.find('[data-test=merge-push]').setValue(true)
    expect(w.find('[data-test=merge-backlog]').text()).toContain('13')
    await submit(w)
    expect(toast()).toBe('feat/topic → main · 푸시 완료')
    const ends = { source_branch: 'feat/topic', target_branch: 'main' }
    expect(sent('POST', '/branches/merge')).toEqual([{ ...ends, push: false }, { ...ends, push: true }])
  })

  it('says why a merge cannot run, in the color of a warning, and does not send it', async () => {
    const w = await open({ base: { behind: 2 }, merges: [{ ...MERGE, source_branch: 'held', target_branch: 'odd' }] })
    const said = () => [w.find('[data-test=popup-stop]').text(), w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled]
    await act(w, 'main', 'merge')
    expect(said()).toEqual(['브랜치를 고르세요', true])
    await w.find('[data-test=merge-source]').setValue('feat/topic')
    expect(said()).toEqual(['베이스를 먼저 받아오세요', true])
    expect(w.find('[data-test=popup-stop]').classes()).not.toContain('is-error')
    await submit(w)
    await press(w, '[data-test=merge-swap]')
    expect(said()).toEqual(['', false])
    await w.find('[data-test=merge-target]').setValue('odd')
    expect(said()).toEqual(['이 브랜치는 합치기 진행 중', true])
    expect(sent('POST', '/branches/merge')).toEqual([])
    await menu(w, 'held')
    expect(w.find('[data-popup=menu] [data-op=merge] small').text()).toBe('합치기 진행 중')
  })

  it('merges into a base that is only behind, or has no remote to fetch from', async () => {
    const stop = (w: Wrapper) => w.find('[data-test=popup-stop]').text()
    const behind = await open({ base: { ahead: 0, behind: 2 } })
    await act(behind, 'feat/topic', 'merge')
    expect(stop(behind)).toBe('')
    behind.unmount()
    const local = await open({ base: { behind: 2 }, settings: config('') })
    await act(local, 'feat/topic', 'merge')
    expect(stop(local)).toBe('')
  })

  it('swaps the two branches of a merge, and picks the merge commit once the base has it', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, status: 'merged' }))
    const w = await open()
    await act(w, 'feat/topic', 'merge')
    const ends = () => ['merge-source', 'merge-target'].map((name) => w.find<HTMLSelectElement>(`[data-test=${name}]`).element.value)
    await press(w, '[data-test=merge-swap]')
    expect(ends()).toEqual(['main', 'feat/topic'])
    expect(w.find('[data-test=merge-count]').text()).toBe('커밋 1개')
    await press(w, '[data-test=merge-swap]')
    expect(ends()).toEqual(['feat/topic', 'main'])
    apiFake.on('GET /api/v1/projects/:id/git/history', movedOn())
    await submit(w)
    expect(w.find('.graph-row.is-picked').attributes('data-sha')).toBe('m3')
  })

  it('shows a merge that stopped on a conflict above the graph and gives it up after asking', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, ...MERGE, status: 'conflict', state: undefined }, 202))
    apiFake.on('POST /api/v1/projects/:id/git/merge/:merge/abort', apiFake.ok({ ok: true }))
    const w = await open()
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
    await act(w, 'feat/topic', 'merge')
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: BRANCHES, open_branch_merges: [MERGE] }))
    await submit(w)
    expect(w.find('[data-test=station-band]').text()).toContain('feat/topic → main')
    expect(w.find('[data-test=station-band] b').text()).toBe('합치기 충돌')
    expect(toast()).toBeUndefined()
    expect(w.find('[data-branch="feat/topic"] .branch-state').attributes('aria-label')).toBe('합치는 중')
    expect(w.find('[data-test=station-abort]').classes()).toEqual(['station-act'])
    await press(w, '[data-test=station-abort]')
    expect(w.find('[data-test=popup-submit]').classes()).toEqual(['is-sure'])
    expect(sent('POST', '/merge/31/abort')).toEqual([])
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: BRANCHES, open_branch_merges: [] }))
    await submit(w)
    expect(sent('POST', '/merge/31/abort')).toHaveLength(1)
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
    expect(toast()).toBe('합치기 그만둠')
  })

  it('counts the conflicts that are left in the band', async () => {
    const w = await open({ merges: [{ ...MERGE, file_count: 3, resolved_count: 1 }] })
    expect(w.find('[data-test=station-band] b').text()).toBe('합치기 충돌 2')
  })

  it('has no band for a merge whose conflict is being resolved elsewhere', async () => {
    const w = await open({ merges: [{ ...MERGE, state: 'ai_resolving' }] })
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
    expect(w.find('[data-test=station-abort]').exists()).toBe(false)
    expect(w.find('[data-branch="feat/topic"] .branch-state').attributes('aria-label')).toBe('합치는 중')
  })

  it('deletes after asking once more, and says the remote one stays', async () => {
    apiFake.on('DELETE /api/v1/projects/p/git/branches/feat/topic', apiFake.ok({ ok: true }))
    const w = await open()
    await press(w, '[data-branch="feat/topic"] .branch-pick')
    await press(w, '[data-test=detail-more]')
    await press(w, '[data-popup=menu] [data-op=delete]')
    expect(sent('DELETE', '/branches/feat/topic')).toHaveLength(0)
    expect(w.find('[data-test=popup-head]').text()).toBe('브랜치 지우기')
    expect(w.find('footer [data-test=popup-stop]').text()).toBe('원격에는 남습니다')
    expect(w.find('[data-test=popup-stop]').classes()).not.toContain('is-error')
    expect(w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled).toBe(false)
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: BRANCHES.filter((row) => row.name !== 'feat/topic') }))
    await submit(w)
    expect(sent('DELETE', '/branches/feat/topic')).toHaveLength(1)
    expect(w.find('[data-test=station-detail]').text()).toContain('main')
    expect(toast()).toBe('feat/topic 지움')
  })

  it('turns delete off in the menu with the reason of the server, also one it does not know', async () => {
    const w = await open()
    const reason = async (name: string) => {
      await menu(w, name)
      expect(w.find<HTMLButtonElement>('[data-popup=menu] [data-op=delete]').element.disabled).toBe(true)
      return w.find('[data-popup=menu] [data-op=delete] small').text()
    }
    expect(await reason('held')).toBe('합치지 않은 커밋 있음')
    expect(await reason('odd')).toBe('지울 수 없음')
  })

  it('has the menu of the base in the order of the design, with a line before what goes to origin', async () => {
    const w = await open()
    await menu(w, 'main')
    expect(ops(w, '[data-popup=menu]')).toEqual(['merge', 'create', 'fetch', 'push'])
    expect(w.findAll('[data-popup=menu] [role=menuitem]').map((row) => row.text())).toEqual(['여기로 합치기', '여기서 새 브랜치', '받아오기', '푸시'])
    expect(w.findAll('[data-popup=menu] > *').map((part) => part.element.tagName)).toEqual(['BUTTON', 'BUTTON', 'HR', 'BUTTON', 'BUTTON'])
    await press(w, '[data-popup=menu] [data-op=push]')
    expect(popup(w).attributes('data-popup')).toBe('push')
  })

  it('copies the number of a commit from its menu', async () => {
    const clipboard = clipboardFake()
    const w = await open()
    await w.find('[data-sha=m1]').trigger('contextmenu', { clientX: 40, clientY: 60 })
    expect(ops(w, '[data-popup=menu]')).toEqual(['copy'])
    await press(w, '[data-popup=menu] [data-op=copy]')
    await settle(3)
    expect(clipboard.writes).toEqual(['m1'])
    expect(popup(w).exists()).toBe(false)
    expect(toast()).toBe('m1 복사')
  })

  it('pushes the base after showing which commits go, and not while origin is ahead', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/push', refuse('push_rejected'))
    const w = await open()
    expect(w.find('[data-test=station-push]').text()).toBe('푸시13')
    expect(w.find('[data-test=station-base]').attributes('title')).toBe('main')
    await press(w, '[data-test=station-push]')
    expect(popup(w).text()).toContain('main → 원격')
    expect(w.findAll('[data-test=push-list] li').map((row) => row.text())).toEqual(['do m2'])
    expect(w.find('[data-test=popup-submit]').text()).toBe('커밋 13개 푸시')
    expect(sent('POST', '/push')).toEqual([])
    const before = reads()
    await submit(w)
    expect(sent('POST', '/push')).toEqual([{}])
    expect(w.find('[data-test=popup-error]').text()).not.toBe('')
    expect(reads()).toBe(before + 1)
    expect(w.emitted('changed')).toHaveLength(1)
    w.unmount()
    const behind = await open({ base: { behind: 2 } })
    expect(behind.find<HTMLButtonElement>('[data-test=station-push]').element.disabled).toBe(true)
    expect(behind.find('[data-test=station-push]').attributes('title')).toBe('받아올 커밋 있음')
    expect(behind.find('[data-test=station-fetch]').text()).toBe('받아오기2')
  })

  it('fetches at once, says how many commits came, and nothing when none did', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/fetch', apiFake.ok({ ok: true, result: { fetched: true, advanced: true, base_branch: 'main', ahead_count: 0, behind_count: 0 } }))
    const w = await open({ base: { ahead: 0 } })
    expect(w.find('[data-test=station-fetch]').text()).toBe('받아오기')
    expect(w.find('[data-test=station-push]').text()).toBe('푸시')
    expect(w.find<HTMLButtonElement>('[data-test=station-push]').element.disabled).toBe(true)
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(sent('POST', '/fetch')).toHaveLength(1)
    expect(toast()).toBeUndefined()
    apiFake.on('GET /api/v1/projects/:id/git/history', movedOn())
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(toast()).toBe('커밋 1개 받아옴')
    expect(popup(w).exists()).toBe(false)
  })

  it('shows both numbers when both sides have new commits and the base could not move', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/fetch', apiFake.ok({ ok: true, result: { fetched: true, advanced: false, base_branch: 'main', ahead_count: 13, behind_count: 4 } }))
    const w = await open()
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(popup(w).text()).toContain('↑ 13')
    expect(popup(w).text()).toContain('↓ 4')
    expect(popup(w).text()).toContain('받아올 수 없음')
  })

  it('imports a remote branch at once and shows a refusal beside the button', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/import', refuse('git_busy', 409, { queued: true }))
    const w = await open()
    await act(w, 'old', 'import')
    await settle(3)
    expect(sent('POST', '/branches/import')).toEqual([{ name: 'old' }])
    expect(popup(w).attributes('data-popup')).toBe('refused')
    expect(popup(w).text()).toContain('대기 중')
  })

  it('keeps what was picked while a branch was being imported or made', async () => {
    const [imported, made] = [apiFake.hold(), apiFake.hold()]
    apiFake.on('POST /api/v1/projects/:id/git/branches/import', imported.reply)
    apiFake.on('POST /api/v1/projects/:id/git/branches', made.reply)
    const w = await open()
    const picked = () => w.find('[data-test=station-detail] h3').text()
    const local = [...BRANCHES.filter((row) => row.name !== 'old'), branch('old', 'local')]
    await act(w, 'old', 'import')
    await press(w, '[data-branch="feat/topic"] .branch-pick')
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: local, open_branch_merges: [] }))
    imported.release(apiFake.ok({}))
    await settle(5)
    expect(w.find('[data-group=local] [data-branch=old]').exists()).toBe(true)
    expect(picked()).toBe('feat/topic')
    await press(w, '[data-test=station-new]')
    await w.find('[data-test=branch-name]').setValue('next')
    await submit(w)
    await press(w, '[data-branch=held] .branch-pick')
    apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: [...local, branch('next', 'local')], open_branch_merges: [] }))
    made.release(apiFake.ok({}))
    await settle(5)
    expect(w.find('[data-branch=next]').exists()).toBe(true)
    expect(picked()).toBe('held')
  })

  it('has no fetch and no push without a remote', async () => {
    const w = await open({ ...UNREAD, settings: config('') })
    expect(w.find('[data-test=station-fetch]').exists()).toBe(false)
    expect(w.find('[data-test=station-push]').exists()).toBe(false)
    expect(w.find('[data-test=station-no-remote]').text()).toBe('원격 없음')
    expect(w.find('[data-test=station-base]').exists()).toBe(false)
    await menu(w, 'main')
    expect(w.findAll('[data-popup=menu] small').map((reason) => reason.text())).toEqual(['원격 없음', '원격 없음'])
    await act(w, 'topic', 'merge')
    expect(w.find('[data-test=merge-push]').exists()).toBe(false)
  })

  it('has none of them once the address is removed, though branches of origin are left', async () => {
    const w = await open({ settings: config('') })
    expect(w.find('[data-test=station-fetch]').exists()).toBe(false)
    expect(w.find('[data-test=station-push]').exists()).toBe(false)
    await act(w, 'feat/topic', 'merge')
    expect(w.find('[data-test=merge-push]').exists()).toBe(false)
  })

  it('keeps the settings it has read when a later read fails', async () => {
    const w = await open({ settings: config('') })
    apiFake.on('GET /api/v1/projects/:id/git/config', apiFake.ok({ ok: false, error: { code: 'git_error' } }, 500))
    const before = reads()
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    expect(reads()).toBe(before + 1)
    expect(w.find('[data-test=station-fetch]').exists()).toBe(false)
    expect(toast()).toBe('새로고침 완료')
  })

  it('has fetch, push and the push of a merge with a configured remote that was never read', async () => {
    const w = await open(UNREAD)
    expect(w.find<HTMLButtonElement>('[data-test=station-fetch]').element.disabled).toBe(false)
    expect(w.find<HTMLButtonElement>('[data-test=station-push]').element.disabled).toBe(false)
    await act(w, 'topic', 'merge')
    expect(w.find('[data-test=merge-push]').exists()).toBe(true)
  })

  it('goes by the branches of origin when the settings cannot be read', async () => {
    const w = await open({ settings: apiFake.ok({ ok: false, error: { code: 'git_error' } }, 500) })
    expect(w.find('[data-test=station-fetch]').exists()).toBe(true)
    expect(w.find('[data-test=station-push]').exists()).toBe(true)
  })

  it('closes only the small window on Escape', async () => {
    const w = await open({ real: true })
    await press(w, '[data-test=station-new]')
    await w.find('[data-test=branch-name]').trigger('keydown', { key: 'Escape' })
    expect(popup(w).exists()).toBe(false)
    expect(w.emitted('close')).toBeUndefined()
    await w.find('[data-test=station-new]').trigger('keydown', { key: 'Escape' })
    expect(w.emitted('close')).toHaveLength(1)
  })
})
