import { beforeEach, describe, expect, it } from 'vitest'
import GitStation from '@/features/git/GitStation.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { commit, flow, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { act, branch, config, historyOf, openStation, popup, press, sent, submit, toast, type StationScreen } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// Choosing the base of the Git station, and what goes on working on the project's base.
beforeEach(() => resetCapabilities())

const HISTORY = 'GET /api/v1/projects/:id/git/history'
const NEXT = 'feature/v2'
const PROJECT = { branch: 'main', tip: 'm2', remote_tip: 'm3', ahead: 0, behind: 1 }
const BRANCHES = [
  branch('main', 'base', { has_remote_counterpart: true }), branch(NEXT, 'local', { ahead_of_base: 2 }), branch('topic', 'local', { ahead_of_base: 1 }),
]
// feature/v2 is v2 - v1 - m2. topic left it at v1. m3 is on origin's main alone. v2 merged the Flow of f1.
const COMMITS = [
  commit('t1', ['v1']),
  commit('m3', ['m2']),
  commit('v2', ['v1', 'f1'], { kind: 'flow_merge', group_id: 'g9' }),
  commit('f1', ['v1'], { landed_by: 'v2', group_id: 'g9' }),
  commit('v1', ['m2']),
  commit('m2', ['m1']),
  commit('m1', []),
]
const REFS = [{ name: 'main', kind: 'local', tip: 'm2' }, { name: NEXT, kind: 'base', tip: 'v2' }, { name: 'topic', kind: 'local', tip: 't1' }, { name: 'main', kind: 'remote', tip: 'm3' }]
/** The history on that branch. */
const on = (name: string, more: Raw = {}): Raw => ({
  ...historyOf(),
  base: name === 'main' ? PROJECT : { branch: name, tip: 'v2', remote_tip: null, ahead: null, behind: null },
  project_base: PROJECT, default_base: NEXT, base_choices: ['main', NEXT], refs: REFS, flows: [flow(9, 'merged')], commits: COMMITS, ...more,
})
const answer = (name: string, more: Raw = {}): Reply => apiFake.ok(on(name, more))
const gone = (): Reply => apiFake.ok({ ok: false, error: { code: 'branch_not_found' } }, 404)
/** Answers by the base that is asked for. */
const byBase = (more: Raw = {}) => apiFake.on(HISTORY, ({ query }) => answer(String(query.base ?? NEXT), more))
/** The base and the cursor of every request for the history. */
const asked = () => apiFake.requests.filter((r) => r.path.endsWith('/git/history')).map(({ query }) => [query.base ?? null, query.cursor ?? null])

async function open(more: Raw = {}, setup: Parameters<typeof openStation>[0] = {}) {
  return openStation({ branches: BRANCHES, histories: [answer(NEXT, more)], ...setup })
}
async function choose(w: StationScreen, name: string) {
  await press(w, '[data-test=station-base-pick]')
  await press(w, `[data-popup=base] [data-base="${name}"]`)
  await settle(3)
}
const baseName = (w: StationScreen) => w.find('button .station-base-text').text()
const picked = (w: StationScreen) => w.find('[data-test=station-detail] h3').text()
const shown = (w: StationScreen) => w.findAll('.graph-row').map((row) => row.attributes('data-sha'))

describe('Git station base', () => {
  it('opens on the first base of the server, with that branch picked', async () => {
    const w = await open()
    expect(asked()).toEqual([[null, null]])
    expect([baseName(w), picked(w)]).toEqual([NEXT, NEXT])
  })

  it('lists the choices with a check at the base, and closes the list again', async () => {
    const w = await open()
    await press(w, '[data-test=station-base-pick]')
    const rows = w.findAll('[data-popup=base] [role=menuitemradio]')
    expect(rows.map((row) => [row.text(), row.attributes('aria-checked'), row.find('[data-icon]').attributes('data-icon')])).toEqual([['main', 'false', 'git'], [NEXT, 'true', 'ok']])
    await press(w, '[data-test=station-base-pick]')
    expect(popup(w).exists()).toBe(false)
    await press(w, '[data-test=station-base-pick]')
    await press(w, '[data-test=station-detail]')
    expect(popup(w).exists()).toBe(false)
    expect(asked()).toHaveLength(1)
  })

  it('reads the history on the chosen base and begins at the top with that branch picked and every row closed', async () => {
    elementSize(HTMLElement.prototype, { width: 1100, height: 340 })
    const w = await open()
    await press(w, '[data-sha=v2] .graph-open')
    expect(shown(w)).toContain('f1')
    const scroller = w.find('[data-test=graph-scroll]').element
    scroller.scrollTop = 60
    byBase()
    await choose(w, 'main')
    expect(asked()).toEqual([[null, null], ['main', null]])
    expect([baseName(w), picked(w), scroller.scrollTop, popup(w).exists()]).toEqual(['main', 'main', 0, false])
    expect(w.findAll('.graph-open[aria-expanded=true]')).toHaveLength(0)
    await choose(w, NEXT)
    expect(shown(w)).not.toContain('f1')
  })

  it.each([['ko', '일반', '기준', '원격'], ['en', 'Ordinary', 'Base', 'Remote'], ['ja', '一般', '基準', 'リモート']] as const)('names only the chosen base as the base on the labels (%s)', async (locale, ordinary, chosen, remote) => {
    const w = await open({}, { locale })
    const titles = () => ['m2', 'v2', 'm3'].map((sha) => w.find(`[data-sha=${sha}] .graph-label`).attributes('title'))
    expect(titles()).toEqual([`${ordinary} · main`, `${chosen} · ${NEXT}`, `${remote} · origin/main`])
    apiFake.on(HISTORY, answer('main', { refs: REFS.map((ref) => (ref.kind === 'remote' ? ref : { ...ref, kind: ref.name === 'main' ? 'base' : 'local' })) }))
    await choose(w, 'main')
    expect(titles()).toEqual([`${chosen} · main`, `${ordinary} · ${NEXT}`, `${remote} · origin/main`])
  })

  it('keeps the chosen base when it is read again and after an action', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches', apiFake.ok({}))
    const w = await open()
    byBase()
    await choose(w, 'main')
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    await press(w, '[data-test=station-new]')
    await w.find('[data-test=branch-name]').setValue('next')
    await submit(w)
    expect(asked().slice(1)).toEqual([['main', null], ['main', null], ['main', null]])
    expect(baseName(w)).toBe('main')
  })

  it('asks for the next page of the same base', async () => {
    const w = await open()
    apiFake.on(HISTORY, ({ query }) => (query.cursor ? answer('main', { commits: COMMITS.slice(5) }) : answer('main', { commits: COMMITS.slice(0, 5), next_cursor: 'c1' })))
    await choose(w, 'main')
    expect(asked().slice(1)).toEqual([['main', null], ['main', 'c1']])
    expect(shown(w)).toContain('m1')
  })

  it('goes back to the first base when the chosen one is gone', async () => {
    const w = await open()
    byBase()
    await choose(w, 'main')
    apiFake.on(HISTORY, ({ query }) => (query.base ? gone() : answer(NEXT)))
    await press(w, '[data-test=graph-refresh]')
    await settle(5)
    expect(asked().slice(2)).toEqual([['main', null], [null, null]])
    expect(baseName(w)).toBe(NEXT)
    expect(w.find('[role=alert]').exists()).toBe(false)
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    expect(asked().at(-1)).toEqual([null, null])
  })

  it('drops a late answer for the base before', async () => {
    const w = await open()
    const held = apiFake.hold()
    apiFake.on(HISTORY, ({ query }) => (query.base === 'main' ? held.reply : answer(NEXT)))
    await choose(w, 'main')
    expect(baseName(w)).toBe(NEXT)
    await choose(w, NEXT)
    held.release(answer('main'))
    await settle(3)
    expect([baseName(w), picked(w)]).toEqual([NEXT, NEXT])
  })

  it('forgets the choice when it is closed', async () => {
    const w = await open()
    byBase()
    await choose(w, 'main')
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    await settle(3)
    expect(asked().at(-1)).toEqual([null, null])
    expect(baseName(w)).toBe(NEXT)
  })

  it('tells which base is chosen, and starts on the one it is given', async () => {
    const w = await open()
    byBase()
    await choose(w, 'main')
    expect(w.findComponent(GitStation).emitted('base')).toEqual([['main']])
    await w.setProps({ open: false })
    await w.setProps({ open: true, startBase: 'main' })
    await settle(3)
    expect(asked().slice(2)).toEqual([['main', null]])
    expect([baseName(w), picked(w)]).toEqual(['main', 'main'])
    await press(w, '[data-test=station-new]')
    expect(w.find<HTMLSelectElement>('[data-test=branch-source]').element.value).toBe('main')
  })

  it('starts on the first base when the one it is given is gone, and tells so', async () => {
    const w = await open()
    await w.setProps({ open: false })
    apiFake.on(HISTORY, ({ query }) => (query.base ? gone() : answer(NEXT)))
    await w.setProps({ open: true, startBase: 'main' })
    await settle(5)
    expect(asked().slice(1)).toEqual([['main', null], [null, null]])
    expect([baseName(w), w.findComponent(GitStation).emitted('base')]).toEqual([NEXT, [[null]]])
  })

  it('starts a new branch and a merge from the chosen base, and marks it in the lists', async () => {
    const w = await open()
    const value = (name: string) => w.find<HTMLSelectElement>(`[data-test=${name}]`).element.value
    await press(w, '[data-test=station-new]')
    expect(value('branch-source')).toBe(NEXT)
    expect(w.findAll('[data-test=branch-source] option').map((option) => option.text())).toEqual(['main', `${NEXT} (기준)`, 'topic'])
    await act(w, 'topic', 'merge')
    expect(value('merge-other')).toBe(NEXT)
    expect(w.findAll('[data-test=merge-other] option').map((option) => option.text())).toEqual(['브랜치 선택', 'main', `${NEXT} (기준)`])
    await act(w, NEXT, 'merge')
    expect(value('merge-other')).toBe('')
  })

  it('sends the same merge from either of its two branches', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, status: 'merged' }))
    const w = await open()
    await act(w, 'topic', 'merge')
    await w.find('[data-way=in] input').setValue()
    await submit(w)
    await act(w, NEXT, 'merge')
    await w.find('[data-test=merge-other]').setValue('topic')
    await w.find('[data-way=out] input').setValue()
    await submit(w)
    const body = { source_branch: NEXT, target_branch: 'topic', push: false }
    expect(sent('POST', '/branches/merge')).toEqual([body, body])
  })

  const [main, next, topic] = BRANCHES
  const shut = { ...main, can_be_create_source: false }
  // A branch that is open in another folder: it can be the base, but nothing can be merged with it.
  const held = branch('x', 'external_worktree')
  it.each([
    ['the base, several others', NEXT, NEXT, BRANCHES, ''],
    ['the base, one other', NEXT, NEXT, [main, next], 'main'],
    ['the base, no other', NEXT, NEXT, [shut, next], ''],
    ['the project base', NEXT, 'main', BRANCHES, NEXT],
    ['another branch', NEXT, 'topic', BRANCHES, NEXT],
    ['a base that cannot be merged: the project base', 'x', 'topic', [...BRANCHES, held], 'main'],
    ['a base that cannot be merged: the only other', 'x', 'main', [main, topic, held], 'topic'],
    ['a base that cannot be merged: several others', 'x', 'main', [...BRANCHES, held], ''],
  ])('starts the other side of a merge: %s', async (_case, base, from, branches, expected) => {
    const w = await openStation({ branches: branches as Raw[], histories: [answer(base)] })
    await act(w, from, 'merge')
    expect(w.find<HTMLSelectElement>('[data-test=merge-other]').element.value).toBe(expected)
  })
})

describe('Git station base and the base of the project', () => {
  it('fetches the base of the project whatever the graph stands on, and shows what came', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/fetch', apiFake.ok({ ok: true, result: { fetched: true, advanced: true, base_branch: 'main', ahead_count: 0, behind_count: 0 } }))
    const w = await open()
    expect(['fetch', 'push'].map((op) => w.find(`[data-test=station-${op}]`).text())).toEqual(['main받아오기1', 'main푸시'])
    expect(w.find('[data-test=station-push]').attributes('title')).toBe('먼저 받아오기')
    apiFake.on(HISTORY, answer(NEXT, { project_base: { ...PROJECT, tip: 'm3', behind: 0 }, refs: REFS.map((ref) => (ref.name === 'main' ? { ...ref, tip: 'm3' } : ref)) }))
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(sent('POST', '/fetch')).toHaveLength(1)
    expect([toast(), picked(w), baseName(w)]).toEqual(['main 커밋 1개 받아옴', 'main', NEXT])
    expect(w.find('.graph-row.is-picked').attributes('data-sha')).toBe('m3')
  })

  it('has the whole name of that base on the two buttons', async () => {
    const w = await open({ project_base: { ...PROJECT, branch: 'release/v1' } })
    expect(['fetch', 'push'].map((op) => w.find(`[data-test=station-${op}] .station-act-name`).text())).toEqual(['release/v1', 'release/v1'])
    expect(w.find('[data-test=station-fetch]').attributes('title')).toBe('release/v1 받아오기')
  })

  it('pushes the base of the project with its own commits', async () => {
    const w = await open({ project_base: { ...PROJECT, remote_tip: 'm1', ahead: 1, behind: 0 } })
    await press(w, '[data-test=station-push]')
    expect(popup(w).text()).toContain('main → 원격')
    expect(w.findAll('[data-test=push-list] li').map((row) => row.text())).toEqual(['do m2'])
    expect(w.find('[data-test=popup-submit]').text()).toBe('커밋 1개 푸시')
  })

  it('has the choice without a remote too', async () => {
    const w = await open({}, { settings: config('') })
    byBase()
    expect(w.find('[data-test=station-no-remote]').exists()).toBe(true)
    await choose(w, 'main')
    expect(baseName(w)).toBe('main')
  })
})
