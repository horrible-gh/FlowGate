import { beforeEach, describe, expect, it } from 'vitest'
import GitStationGraph from '@/features/git/GitStationGraph.vue'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import type { PickAction, StationOp } from '@/features/git/stationBranches'
import type { StationPick } from '@/features/git/stationGraph'
import { toStationHistory } from '@/features/git/stationWire'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { elementSize } from '@testkit/browser/elementSize'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station window's graph, its right column and the window itself.
const HISTORY = '/api/v1/projects/p/git/history'
type Raw = Record<string, unknown>
const commit = (sha: string, parents: string[], more: Raw = {}): Raw =>
  ({ sha, parents, subject: `do ${sha}`, author: 'Kim', committed_at: '2026-12-24T10:00:00+09:00', kind: 'commit', landed_by: null, group_id: null, ...more })
const MERGED = [
  commit('b2', ['b1', 'f1'], { kind: 'flow_merge', group_id: 'g9' }),
  commit('f1', ['b1'], { landed_by: 'b2', group_id: 'g9' }),
  commit('b1', []),
]
const page = (commits: Raw[], more: Raw = {}): Reply => apiFake.ok({
  ok: true,
  base: { branch: 'main', tip: commits[0]?.sha ?? null, remote_tip: 'b1', ahead: 13, behind: 2 },
  refs: [{ name: 'main', kind: 'base', tip: commits[0]?.sha, group_id: null }, { name: 'old', kind: 'local', tip: 'c250', group_id: null }],
  flows: [{ group_id: 'g9', flow_no: 9, title: 'Tools', branch: 'fg/flow/v1/9', state: 'merged', archived: false }],
  commits,
  next_cursor: null,
  ...more,
})
/** Commits c<from> down to c<to> in one line. */
const line = (from: number, to: number): Raw[] => Array.from({ length: from - to + 1 }, (_, i) => commit(`c${from - i}`, from - i > 0 ? [`c${from - i - 1}`] : []))
/** The base of a history that begins at c300, the same on every page of it. */
const LINE_BASE = { base: { branch: 'main', tip: 'c300', remote_tip: 'b1', ahead: 13, behind: 2 }, refs: [{ name: 'main', kind: 'base', tip: 'c300', group_id: null }] }
const moved = (): Reply => apiFake.ok({ ok: false, error: { code: 'history_moved' } }, 409)
const ref = (name: string, kind = 'local', group: string | null = null, tip = 'c1'): Raw => ({ name, kind, tip, group_id: group })
const flow = (no: number, state: string): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Flow ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false })
/** One commit with nine labels: a Flow in conflict and an ordinary branch in an open merge among them. */
const CROWDED = page([commit('c1', ['c0']), commit('c0', [])], {
  refs: [ref('main', 'base'), ref('one'), ref('two'), ref('topic'), ref('fg/flow/v1/3', 'flow', 'g3'), ref('fg/flow/v1/4', 'flow', 'g4'), ref('fg/flow/v1/5', 'flow', 'g5'), ref('plain'), ref('far', 'remote')],
  flows: [flow(3, 'working'), flow(4, 'conflict'), flow(5, 'working')],
})
const TOPIC_MERGE = { merge_id: 7, source_branch: 'topic', target_branch: 'elsewhere', state: 'conflict' }
const TIME = /^\d{2}-\d{2} \d{2}:\d{2}$/
/** A Flow at work and fix/ci (t3, t2, t1) beside a base that merged fix/old. */
const BRANCHED = [
  commit('u1', ['b2'], { group_id: 'g17' }),
  commit('t3', ['t2']), commit('t2', ['t1']), commit('t1', ['b2']),
  commit('m1', ['b2', 'x1'], { kind: 'branch_merge', subject: "Merge branch 'fix/old' into main" }),
  commit('x1', ['b2'], { landed_by: 'm1' }),
  ...MERGED,
]
const BRANCHED_REFS = {
  base: { branch: 'main', tip: 'm1', remote_tip: 'm1', ahead: 0, behind: 0 },
  refs: [ref('main', 'base', null, 'm1'), ref('fix/ci', 'local', null, 't3'), ref('fg/flow/v1/17', 'flow', 'g17', 'u1')],
  flows: [flow(17, 'working'), flow(9, 'merged')],
}
const branch = (name: string, kind: string): Raw => ({ name, kind, can_be_create_source: true, ahead_of_base: 3, behind_base: 4 })

beforeEach(() => resetCapabilities())

async function open(replies: Reply[], options: { real?: boolean; locale?: 'ko' | 'en' | 'ja'; merges?: Raw[] } = {}) {
  apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: [branch('main', 'base'), branch('old', 'local')], open_branch_merges: options.merges ?? [] }))
  // Permissions of a second project are asked for with the whole list.
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer') }))
  apiFake.on('GET /api/v1/projects/:id/git/config', apiFake.ok({ ok: true, configured: true, config: { repo_url: 'https://git.test/p.git', enabled: true } }))
  apiFake.on('GET /api/v1/projects/:id/git/history', ...replies)
  const { wrapper } = await mountApp(GitStationWindow, {
    props: { open: true, projectId: 'p', readOnly: false },
    stubs: options.real ? { teleport: true } : { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } },
    locale: options.locale,
  })
  await settle(3)
  return wrapper
}
/** The graph alone, with what the window would hand in. */
async function graphOf(commits: Raw[], more: Raw = {}, props: Raw = {}, width = 1100) {
  elementSize(HTMLElement.prototype, { width, height: 340 })
  const history = toStationHistory({ base: { branch: 'main', tip: 'b2', remote_tip: null, ahead: null, behind: null }, refs: [], flows: [], commits, next_cursor: null, ...more })
  const { wrapper: w } = await mountApp(GitStationGraph, { props: { history, pick: null, merges: [], ends: null, refreshing: false, loadingMore: false, error: '', ...props } })
  await settle()
  return { w, emitted: (name: string) => w.emitted(name) }
}
type Wrapper = Awaited<ReturnType<typeof open>>
const shown = (w: Wrapper) => w.findAll('.graph-row').map((row) => row.attributes('data-sha'))
const cursors = () => apiFake.requests.filter((request) => request.path === HISTORY).map((request) => request.query.cursor ?? null)

describe('Git station graph', () => {
  it('folds a Flow into its merge row, opens it and shows every commit on request', async () => {
    const w = await open([page(MERGED)])
    expect(shown(w)).toEqual(['b2', 'b1'])
    expect(w.find('.graph-row .graph-commits').text()).toBe('커밋 1')
    expect(w.find('.graph-row').text()).toContain('F9 Tools')
    expect(w.find('.graph-row [role=img]').attributes('aria-label')).toBe('병합됨')
    expect(w.find('[data-test=station-push] b').text()).toBe('13')
    expect(w.find('[data-test=station-fetch] b').text()).toBe('2')
    await w.find('[aria-expanded=false].graph-open').trigger('click')
    expect(shown(w)).toEqual(['b2', 'f1', 'b1'])
    await w.find('[data-mode=all]').trigger('click')
    expect(shown(w)).toEqual(['b2', 'f1', 'b1'])
    expect(w.findAll('.graph-open')).toHaveLength(0)
  })

  it('shows the picked branch, commit and Flow', async () => {
    const w = await open([page(MERGED)])
    const detail = () => w.find('[data-test=station-detail]')
    expect(detail().text()).toContain('main')
    expect(detail().text()).toContain('↑ 13')
    await w.find('[data-sha=b1]').trigger('click')
    expect(detail().text()).toContain('do b1')
    await w.find('[data-sha=b2]').trigger('click')
    expect(detail().text()).toContain('F9 Tools')
    expect(detail().text()).toContain('병합됨')
  })

  it('opens the picked Flow in the Designer', async () => {
    const w = await open([page(MERGED)])
    await w.find('[data-sha=b2]').trigger('click')
    const seen: unknown[] = []
    window.addEventListener('fg:open_flow', (event) => seen.push((event as CustomEvent).detail), { once: true })
    await w.find('[data-test=station-detail] [data-op=open_flow]').trigger('click')
    expect(seen).toEqual([{ flowId: 'g9', flowName: 'Tools' }])
  })

  it('draws only the rows near the view and reads the next page near the end', async () => {
    elementSize(HTMLElement.prototype, { height: 340 })
    const w = await open([page(line(300, 200), { next_cursor: 'c1' }), page(line(199, 0), LINE_BASE)])
    expect(shown(w).length).toBeLessThan(40)
    expect(cursors()).toEqual([null])
    const scroller = w.find('[data-test=graph-scroll]')
    scroller.element.scrollTop = 34 * 80
    await scroller.trigger('scroll')
    await settle(3)
    expect(cursors()).toEqual([null, 'c1'])
    expect(shown(w)).toContain('c220')
    expect(shown(w)).not.toContain('c300')
  })

  it('reads on to a picked branch and goes to it', async () => {
    elementSize(HTMLElement.prototype, { height: 340 })
    const w = await open([page(line(400, 300), { next_cursor: 'c1' }), page(line(299, 200), { next_cursor: 'c2' }), page(line(199, 0))])
    await w.find('[data-branch=old] .branch-pick').trigger('click')
    await settle(3)
    expect(cursors()).toEqual([null, 'c1'])
    expect(w.find('.graph-row.is-picked').attributes('data-sha')).toBe('c250')
    expect(w.find('[data-test=station-detail]').text()).toContain('↑ 3')
  })

  it('starts over when a branch moved between two pages, and stops when that never ends', async () => {
    const w = await open([page(MERGED.slice(0, 2), { next_cursor: 'c1' }), moved(), page(MERGED)])
    expect(cursors()).toEqual([null, 'c1', null])
    expect(shown(w)).toEqual(['b2', 'b1'])
    apiFake.on('GET /api/v1/projects/:id/git/history', (request) => (request.query.cursor ? moved() : page(MERGED.slice(0, 2), { next_cursor: 'c1' })))
    await w.find('[data-test=graph-refresh]').trigger('click')
    await settle(20)
    expect(w.find('[role=alert]').exists()).toBe(true)
    expect(cursors().length).toBeLessThan(14)
    // Reading again leaves the expired cursor behind: it goes from the first page, and may start over again.
    const before = cursors().length
    apiFake.on(
      'GET /api/v1/projects/:id/git/history',
      page(MERGED.slice(0, 2), { next_cursor: 'c1' }),
      moved(),
      page([commit('b3', ['b2']), ...MERGED.slice(0, 2)], { next_cursor: 'c2' }),
      page(MERGED.slice(2), { base: { branch: 'main', tip: 'b3', remote_tip: 'b1', ahead: 14, behind: 2 } }),
    )
    await w.find('[data-test=graph-retry]').trigger('click')
    await settle(20)
    expect(cursors().slice(before)).toEqual([null, 'c1', null, 'c2'])
    expect(shown(w)).toEqual(['b3', 'b2', 'b1'])
    expect(w.find('[role=alert]').exists()).toBe(false)
  })

  it('keeps the branches when the history fails and reads it again on request', async () => {
    const w = await open([serverError()])
    expect(w.findAll('.branch-row')).toHaveLength(2)
    expect(w.find('[role=alert]').text()).toContain('처리하지 못했습니다')
    apiFake.on('GET /api/v1/projects/:id/git/history', page(MERGED))
    await w.find('[data-test=graph-retry]').trigger('click')
    await settle(3)
    expect(shown(w)).toEqual(['b2', 'b1'])
    expect(w.find('[role=alert]').exists()).toBe(false)
  })

  it('drops a late history after switching projects', async () => {
    const held = apiFake.hold()
    const w = await open([held.reply])
    apiFake.on('GET /api/v1/projects/other/git/history', page([commit('new', [])]))
    await w.setProps({ projectId: 'other' })
    await settle(3)
    held.release(page([commit('late', [])]))
    await settle(3)
    expect(shown(w)).toEqual(['new'])
  })

  it('counts the labels left out, with a conflict and an open merge among them, and names them', async () => {
    const w = await open([CROWDED], { merges: [TOPIC_MERGE] })
    const row = w.find('[data-sha=c1]')
    const more = row.find('.graph-more')
    expect(row.findAll('.graph-label').map((label) => label.text())).toEqual(['main', 'one', 'two'])
    expect(more.text()).toBe('외 6개')
    const icons = more.findAll('[role=img]')
    expect(icons.map((icon) => icon.attributes('aria-label'))).toEqual(['충돌', '합치는 중'])
    expect(icons.map((icon) => icon.attributes('title'))).toEqual(['충돌', '합치는 중'])
    expect(icons.map((icon) => icon.find('svg').attributes('data-icon'))).toEqual(['conflict', 'merging'])
    expect(more.attributes('title')?.split('\n')).toEqual(['topic', 'fg/flow/v1/3', 'fg/flow/v1/4', 'fg/flow/v1/5', 'plain', 'far'])
  })

  it('draws fewer labels, then a shorter title, in a narrower graph and keeps the states and the time', async () => {
    const seen = async (width: number) => {
      elementSize(HTMLElement.prototype, { width, height: 340 })
      const w = await open([CROWDED], { merges: [TOPIC_MERGE] })
      expect(w.findAll('.graph-row')).toHaveLength(2)
      for (const row of w.findAll('.graph-row')) expect(row.find('.graph-time').text()).toMatch(TIME)
      const row = w.find('[data-sha=c1]')
      const labels = row.findAll('.graph-label').length
      expect(row.find('.graph-more').text()).toBe(labels ? `외 ${9 - labels}개` : '브랜치 9개')
      expect(row.findAll('.graph-more [role=img]')).toHaveLength(2)
      const result = { labels, tight: row.classes('is-tight') }
      w.unmount()
      return result
    }
    expect(await seen(1400)).toEqual({ labels: 3, tight: false })
    expect(await seen(500)).toEqual({ labels: 1, tight: false })
    expect(await seen(420)).toEqual({ labels: 0, tight: false })
    expect(await seen(330)).toEqual({ labels: 0, tight: true })
  })

  it('marks the two rows of a merge being set up and keeps their time in a phone-wide graph', async () => {
    elementSize(HTMLElement.prototype, { width: 330, height: 340 })
    const w = await open([page([commit('c1', ['c0']), commit('c0', [])], { refs: [ref('main', 'base'), { ...ref('old'), tip: 'c0' }] })])
    await w.find('[data-branch=old] .branch-pick').trigger('click')
    await w.find('[data-test=station-detail] [data-op=merge]').trigger('click')
    expect(w.findAll('.graph-row').map((row) => row.find('[data-end]').attributes('data-end'))).toEqual(['merge_into', 'merge_from'])
    expect(w.find('[data-sha=c1]').classes()).toContain('is-merge_into')
    expect(w.find('[data-sha=c1] .graph-up').exists()).toBe(true)
    for (const row of w.findAll('.graph-row')) {
      expect(row.find('.graph-time').text()).toMatch(TIME)
      expect(row.find('.graph-more').text()).toBe('브랜치 1개')
    }
  })

  it('begins every title at one place, also with many branches in a narrow column', async () => {
    const { w } = await graphOf([...[1, 2, 3, 4, 5].map((no) => commit(`t${no}`, ['b1'])), ...MERGED], { refs: [ref('main', 'base', null, 'b2'), ...[1, 2, 3, 4, 5].map((no) => ref(`x/${no}`, 'local', null, `t${no}`))] }, {}, 272)
    expect(shown(w)).toEqual(['t1', 't2', 't3', 't4', 't5', 'b2', 'b1'])
    expect(new Set(w.findAll('.graph-lines').map((lines) => lines.attributes('width')))).toEqual(new Set(['96']))
    expect(w.findAll('.graph-open')).toHaveLength(7)
    for (const row of w.findAll('.graph-row')) expect(row.find('.graph-time').text()).toMatch(TIME)
  })

  it('folds a branch into one row: title, label, count and time, without an author', async () => {
    const { w } = await graphOf(BRANCHED, BRANCHED_REFS)
    expect(shown(w)).toEqual(['u1', 't3', 'm1', 'b2', 'b1'])
    const parts = (sha: string) => w.findAll(`[data-sha=${sha}] > *`).map((part) => part.classes()[0])
    expect(parts('t3')).toEqual(['graph-lines', 'graph-open', 'graph-title', 'graph-label', 'graph-gap', 'graph-side'])
    expect(parts('u1')).toEqual(['graph-lines', 'graph-open', 'graph-title', 'graph-state', 'graph-gap', 'graph-side'])
    expect(w.find('[data-sha=t3] .graph-title').text()).toBe('do t3')
    expect(w.find('[data-sha=t3] .graph-commits').text()).toBe('커밋 3')
    expect(w.find('[data-sha=t3] .graph-label').attributes('title')).toBe('일반 · fix/ci')
    expect(w.find('[data-sha=t3] .graph-label [data-icon]').attributes('data-icon')).toBe('git')
    expect(w.find('[data-sha=u1] .graph-title').text()).toBe('F17 Flow 17')
    expect(w.find('[data-sha=u1] .graph-state').attributes('aria-label')).toBe('작업 중')
    expect(w.find('[data-sha=m1] .graph-title').text()).toBe('fix/old 병합')
    expect(w.findAll('[data-sha=m1] .graph-state, [data-sha=b2] .graph-state')).toHaveLength(0)
    expect(w.text()).not.toContain('Kim')
    await w.find('[data-sha=t3] .graph-open').trigger('click')
    expect(shown(w)).toEqual(['u1', 't3', 't2', 't1', 'm1', 'b2', 'b1'])
    await w.find('[data-mode=all]').trigger('click')
    expect(w.find('[data-sha=m1] .graph-title').text()).toBe("Merge branch 'fix/old' into main")
  })

  it('offers the icons of what can be done now, and copies in place', async () => {
    const clipboard = clipboardFake()
    const asked: unknown[] = []
    const action = (op: StationOp, blocked: string | null = null): PickAction => ({ op, blocked })
    const { w, emitted } = await graphOf(BRANCHED, BRANCHED_REFS, {
      actionsOf: (pick: StationPick) => {
        asked.push(pick)
        return pick.kind === 'branch' ? [action('merge'), action('create', 'busy'), action('delete'), action('fetch'), action('push')] : [action('open_flow'), action('copy')]
      },
    })
    const ops = (sha: string) => w.findAll(`[data-sha=${sha}] [data-op]`).map((button) => button.attributes('data-op'))
    const branch = { kind: 'branch', name: 'fix/ci', remote: false }
    expect(ops('t3')).toEqual(['merge'])
    expect(ops('u1')).toEqual(['open_flow', 'copy'])
    expect(asked).toContainEqual(branch)
    const merge = w.find('[data-sha=t3] [data-op=merge]')
    expect([merge.attributes('title'), merge.attributes('aria-label')]).toEqual(['합치기', '합치기'])
    await merge.trigger('click')
    expect(emitted('pick')).toEqual([[branch]])
    expect(emitted('pickAct')).toEqual([['merge', branch, merge.element]])
    await w.find('[data-sha=b1] [data-op=copy]').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['b1'])
    expect(w.find('[data-sha=b1] [data-op=copy] [data-icon]').attributes('data-icon')).toBe('ok')
    expect(emitted('pick')).toEqual([[branch], [{ kind: 'commit', sha: 'b1' }]])
    expect(emitted('pickAct')).toHaveLength(1)
  })

  it('picks a row or a label and opens its menu at the pointer on a right click', async () => {
    const { w, emitted } = await graphOf(BRANCHED, BRANCHED_REFS)
    await w.find('[data-sha=u1]').trigger('contextmenu', { clientX: 40, clientY: 50 })
    await w.find('[data-sha=m1] .graph-label').trigger('contextmenu', { clientX: 60, clientY: 70 })
    const flowPick = { kind: 'flow', groupId: 'g17' }
    const base = { kind: 'branch', name: 'main', remote: false }
    expect(emitted('pick')).toEqual([[flowPick], [base]])
    expect(emitted('pickMenu')).toEqual([[flowPick, { x: 40, y: 50 }], [base, { x: 60, y: 70 }]])
    await w.find('[data-sha=t3] .graph-label').trigger('click')
    expect(emitted('pick')).toHaveLength(3)
    expect(emitted('pickMenu')).toHaveLength(2)
  })

  it('leaves only the line of the picked branch strong, and all of them for the base', async () => {
    const { w } = await graphOf(BRANCHED, BRANCHED_REFS, { pick: { kind: 'branch', name: 'fix/ci', remote: false } })
    expect(w.find('.graph-rows').classes()).toContain('is-dim')
    expect(w.findAll('[data-sha=t3] .is-own').length).toBeGreaterThan(1)
    expect(w.findAll('[data-sha=u1] .is-own')).toHaveLength(0)
    await w.setProps({ pick: { kind: 'branch', name: 'main', remote: false } })
    expect(w.find('.graph-rows').classes()).not.toContain('is-dim')
    expect(w.findAll('.is-own')).toHaveLength(0)
  })

  it('marks a commit that was not fetched and flashes a new one once', async () => {
    const { w } = await graphOf([commit('o1', ['b2']), ...MERGED], {
      base: { branch: 'main', tip: 'b2', remote_tip: 'o1', ahead: 0, behind: 1 },
      refs: [ref('main', 'base', null, 'b2'), ref('main', 'remote', null, 'o1')],
    }, { fresh: 'f1' })
    const mark = w.find('[data-sha=o1] .graph-up')
    expect([mark.text(), mark.attributes('title')]).toEqual(['↓', '아직 안 받아옴'])
    expect(w.find('[data-sha=o1] .graph-label').text()).toBe('origin')
    expect(w.findAll('.graph-up')).toHaveLength(1)
    expect(w.findAll('.is-fresh').map((row) => row.attributes('data-sha'))).toEqual(['b2'])
    await w.find('.is-fresh').trigger('animationend')
    expect(w.find('.is-fresh').exists()).toBe(false)
  })

  it('has its texts in Japanese', async () => {
    const w = await open([page(MERGED)], { locale: 'ja' })
    expect(w.text()).toContain('Git ステーション')
    expect(w.find('[data-mode=all]').text()).toBe('すべてのコミット')
  })
})

describe('Git station window', () => {
  it('opens no larger than the screen and goes to the full screen and back', async () => {
    viewportSize(900, 600)
    const w = await open([page(MERGED)], { real: true })
    const panel = () => w.find<HTMLElement>('.ui-modeless-panel')
    const before = panel().attributes('style')
    expect(Number.parseInt(panel().element.style.width, 10)).toBeLessThanOrEqual(900)
    expect(Number.parseInt(panel().element.style.height, 10)).toBeLessThanOrEqual(600)
    await w.find('[data-test=station-fill]').trigger('click')
    expect(panel().classes()).toContain('is-fullscreen')
    await w.find('[data-test=station-fill]').trigger('click')
    expect(panel().classes()).not.toContain('is-fullscreen')
    expect(panel().attributes('style')).toBe(before)
    await w.find('[data-test=station-fill]').trigger('click')
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    await settle(3)
    expect(panel().classes()).not.toContain('is-fullscreen')
  })

  it('opens the side columns by their buttons', async () => {
    const w = await open([page(MERGED)])
    const side = () => w.find('.station-columns').attributes('data-side')
    expect(side()).toBeUndefined()
    await w.find('[data-test=station-left]').trigger('click')
    expect(side()).toBe('left')
    await w.find('[data-test=station-right]').trigger('click')
    expect(side()).toBe('right')
    await w.find('[data-test=station-right]').trigger('click')
    expect(side()).toBeUndefined()
  })
})
