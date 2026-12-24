import { beforeEach, describe, expect, it } from 'vitest'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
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
const moved = (): Reply => apiFake.ok({ ok: false, error: { code: 'history_moved' } }, 409)
const ref = (name: string, kind = 'local', group: string | null = null): Raw => ({ name, kind, tip: 'c1', group_id: group })
const flow = (no: number, state: string): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Flow ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false })
/** One commit with nine labels: two Flows at work, one in conflict and an ordinary branch in an open merge among them. */
const CROWDED = page([commit('c1', ['c0']), commit('c0', [])], {
  refs: [ref('main', 'base'), ref('one'), ref('two'), ref('topic'), ref('fg/flow/v1/3', 'flow', 'g3'), ref('fg/flow/v1/4', 'flow', 'g4'), ref('fg/flow/v1/5', 'flow', 'g5'), ref('plain'), ref('far', 'remote')],
  flows: [flow(3, 'working'), flow(4, 'conflict'), flow(5, 'working')],
})
const TOPIC_MERGE = { merge_id: 7, source_branch: 'topic', target_branch: 'elsewhere', state: 'conflict' }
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
type Wrapper = Awaited<ReturnType<typeof open>>
const shown = (w: Wrapper) => w.findAll('.graph-row').map((row) => row.attributes('data-sha'))
const cursors = () => apiFake.requests.filter((request) => request.path === HISTORY).map((request) => request.query.cursor ?? null)

describe('Git station graph', () => {
  it('folds a Flow into its merge row, opens it and shows every commit on request', async () => {
    const w = await open([page(MERGED)])
    expect(shown(w)).toEqual(['b2', 'b1'])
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

  it('shows the picked branch, commit and Flow, copies the commit and opens the Flow in the Designer', async () => {
    const clipboard = clipboardFake()
    const w = await open([page(MERGED)])
    const detail = () => w.find('[data-test=station-detail]')
    expect(detail().text()).toContain('main')
    expect(detail().text()).toContain('↑ 13')
    await w.find('[data-sha=b1]').trigger('click')
    expect(detail().text()).toContain('do b1')
    await detail().find('button').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['b1'])
    await w.find('[data-sha=b2]').trigger('click')
    expect(detail().text()).toContain('F9 Tools')
    expect(detail().text()).toContain('병합됨')
    const seen: unknown[] = []
    window.addEventListener('fg:open_flow', (event) => seen.push((event as CustomEvent).detail), { once: true })
    await w.find('[data-test=open-flow]').trigger('click')
    expect(seen).toEqual([{ flowId: 'g9', flowName: 'Tools' }])
  })

  it('draws only the rows near the view and reads the next page near the end', async () => {
    elementSize(HTMLElement.prototype, { height: 340 })
    const w = await open([page(line(300, 200), { next_cursor: 'c1' }), page(line(199, 0))])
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

  it('shows each state of the labels left out once beside their count, with its name', async () => {
    const w = await open([CROWDED], { merges: [TOPIC_MERGE] })
    const row = w.find('[data-sha=c1]')
    const more = row.find('.graph-more')
    expect(row.findAll('.graph-label').map((label) => label.text())).toEqual(['main', 'one', 'two'])
    expect(more.text()).toBe('+6')
    const icons = more.findAll('[role=img]')
    expect(icons.map((icon) => icon.attributes('aria-label'))).toEqual(['충돌', '합치는 중', '작업 중'])
    expect(icons.map((icon) => icon.attributes('title'))).toEqual(['충돌', '합치는 중', '작업 중'])
    expect(icons.map((icon) => icon.find('svg').attributes('data-icon'))).toEqual(['conflict', 'merging', 'working'])
    expect(more.attributes('title')?.split('\n')).toEqual([
      'topic · 합치는 중', 'fg/flow/v1/3 · 작업 중', 'fg/flow/v1/4 · 충돌', 'fg/flow/v1/5 · 작업 중', 'plain', 'far',
    ])
  })

  it('draws fewer labels, then no author, in a narrower graph and keeps the states and the time', async () => {
    const seen = async (width: number) => {
      elementSize(HTMLElement.prototype, { width, height: 340 })
      const w = await open([CROWDED], { merges: [TOPIC_MERGE] })
      expect(w.findAll('.graph-row')).toHaveLength(2)
      for (const row of w.findAll('.graph-row')) expect(row.find('.graph-time').text()).toMatch(/\d{2}:\d{2}$/)
      const row = w.find('[data-sha=c1]')
      const labels = row.findAll('.graph-label').length
      expect(row.find('.graph-more').text()).toBe(`+${9 - labels}`)
      expect(row.findAll('.graph-more [role=img]')).toHaveLength(3)
      const result = { labels, author: row.find('.graph-author').exists(), tight: row.classes('is-tight') }
      w.unmount()
      return result
    }
    expect(await seen(1400)).toEqual({ labels: 3, author: true, tight: false })
    expect(await seen(500)).toEqual({ labels: 1, author: true, tight: false })
    expect(await seen(330)).toEqual({ labels: 0, author: false, tight: false })
    expect(await seen(240)).toEqual({ labels: 0, author: false, tight: true })
  })

  it('keeps the time on the rows of a merge being set up in a phone-wide graph', async () => {
    elementSize(HTMLElement.prototype, { width: 330, height: 340 })
    const w = await open([page([commit('c1', ['c0']), commit('c0', [])], { refs: [ref('main', 'base'), { ...ref('old'), tip: 'c0' }] })])
    await w.find('[data-branch=old] .branch-pick').trigger('click')
    await w.find('[data-test=station-detail] [data-op=merge]').trigger('click')
    expect(w.findAll('.graph-row').map((row) => row.find('[data-end]').attributes('data-end'))).toEqual(['merge_into', 'merge_from'])
    expect(w.find('[data-sha=c1] .graph-up').exists()).toBe(true)
    for (const row of w.findAll('.graph-row')) {
      expect(row.find('.graph-time').text()).toMatch(/\d{2}:\d{2}$/)
      expect(row.find('.graph-more').text()).toBe('+1')
    }
  })

  it('draws every part of the fullest six-lane row in the narrowest middle column, with a time that can take two lines', async () => {
    elementSize(HTMLElement.prototype, { width: 272, height: 340 })
    const states = ['working', 'merged', 'waiting', 'merging', 'failed', 'conflict']
    const history = page([
      ...[1, 2, 3, 4, 5].map((no) => commit(`t${no}`, ['c0'])),
      commit('c1', ['c0', 'f1'], { kind: 'flow_merge', group_id: 'g9' }),
      commit('f1', ['c0'], { landed_by: 'c1', group_id: 'g9' }),
      commit('c0', []),
    ], {
      base: { branch: 'main', tip: 'c1', remote_tip: 'c0', ahead: 2, behind: 0 },
      refs: [ref('main', 'base'), { ...ref('old'), tip: 'c0' }, ...states.map((_, at) => ref(`fg/flow/v1/${at + 1}`, 'flow', `g${at + 1}`))],
      flows: [flow(9, 'merged'), ...states.map((state, at) => flow(at + 1, state))],
    })
    const w = await open([history])
    await w.find('[data-branch=old] .branch-pick').trigger('click')
    await w.find('[data-test=station-detail] [data-op=merge]').trigger('click')
    const row = w.find('[data-sha=c1]')
    expect(row.classes()).toContain('is-tight')
    expect(row.find('.graph-lines').attributes('width')).toBe('88')
    expect(row.find('[data-end]').attributes('data-end')).toBe('merge_into')
    expect(row.find('.graph-more').text()).toBe('+7')
    expect(row.findAll('.graph-more [role=img]')).toHaveLength(6)
    expect(row.findAll('[role=img]')).toHaveLength(8)
    expect(row.find('.graph-up').exists()).toBe(true)
    expect(row.find('.graph-time').text().split(' ')).toEqual([expect.stringMatching(/^12\D+24\D*$/), expect.stringMatching(/^\d{2}:\d{2}$/)])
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
