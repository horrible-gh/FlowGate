import { beforeEach, describe, expect, it } from 'vitest'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { commit, MERGED, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station window's graph, its right column and the window itself.
const HISTORY = '/api/v1/projects/p/git/history'
const page = (commits: Raw[], more: Raw = {}): Reply => apiFake.ok({
  ok: true,
  base: { branch: 'main', tip: commits[0]?.sha ?? null, remote_tip: 'b1', ahead: 13, behind: 2 },
  refs: [
    { name: 'main', kind: 'base', tip: commits[0]?.sha, group_id: null, compared_to: 'origin/main', ahead: 13, behind: 2 },
    { name: 'old', kind: 'local', tip: 'c250', group_id: null, compared_to: 'main', ahead: 3, behind: 4 },
  ],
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
const branch = (name: string, kind: string): Raw => ({ name, kind, can_be_create_source: true, ahead_of_base: 3, behind_base: 4 })

beforeEach(() => resetCapabilities())

async function open(replies: Reply[], options: { real?: boolean; locale?: 'ko' | 'en' | 'ja'; branches?: Raw[] } = {}) {
  apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches: options.branches ?? [branch('main', 'base'), branch('old', 'local')], open_branch_merges: [] }))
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
    expect(w.find('.graph-row .graph-commits').text()).toBe('커밋 1')
    expect(w.find('.graph-row').text()).toContain('F9 Tools')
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
    expect(seen).toEqual([{ flowId: 'g9', flowName: 'Tools', projectId: 'p' }])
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

  describe('with an ordinary branch whose last commit is on a later page', () => {
    const refs = [['main', 'base', 'c400'], ['old', 'local', 'c350'], ['new', 'local', 'n1']].map(([name, kind, tip]) => ({ name, kind, tip, group_id: null }))
    const first = page(line(400, 300), { refs, next_cursor: 'c1' })
    const rows = [branch('main', 'base'), branch('old', 'local'), branch('new', 'local')]
    const order = (w: Wrapper) => w.findAll('[data-group=local] .branch-row').map((row) => row.attributes('data-branch'))
    beforeEach(() => elementSize(HTMLElement.prototype, { height: 340 }))

    it.each([1100, 360])('reads on until it is there, and no further, for the order of the list (%i px)', async (width) => {
      viewportSize(width, 740)
      const second = [commit('n1', ['c250'], { committed_at: '2026-12-25T10:00:00+09:00' }), ...line(299, 200)]
      const w = await open([first, page(second, { refs, next_cursor: 'c2' }), page(line(199, 0), { refs })], { branches: rows })
      await settle(5)
      expect(cursors()).toEqual([null, 'c1'])
      expect(order(w)).toEqual(['new', 'old'])
    })

    it('stops at a page that fails, and goes on with the retry', async () => {
      const w = await open([first, serverError()], { branches: rows })
      await settle(5)
      expect(cursors()).toEqual([null, 'c1'])
      expect(order(w)).toEqual(['old', 'new'])
      apiFake.on('GET /api/v1/projects/:id/git/history', page([commit('n1', ['c250'], { committed_at: '2026-12-25T10:00:00+09:00' }), ...line(299, 0)], { refs }))
      await w.find('[data-test=graph-retry]').trigger('click')
      await settle(5)
      expect(cursors()).toEqual([null, 'c1', 'c1'])
      expect(order(w)).toEqual(['new', 'old'])
    })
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

  it('has its texts in Japanese', async () => {
    const w = await open([page(MERGED)], { locale: 'ja' })
    expect(w.text()).toContain('Git ステーション')
    expect(w.findAll('[data-mode]').map((button) => button.text())).toEqual(['Flow 別', '全コミット'])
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

  it('comes back into a screen that has become smaller, and is left alone while it still fits or fills it', async () => {
    viewportSize(1400, 900)
    const w = await open([page(MERGED)], { real: true })
    const place = () => {
      const { style } = w.find<HTMLElement>('.ui-modeless-panel').element
      return [style.left, style.top, style.width, style.height].map((value) => Number.parseInt(value, 10))
    }
    const narrow = async (width: number, height: number) => {
      viewportSize(width, height)
      window.dispatchEvent(new Event('resize'))
      await settle()
    }
    const first = place()
    expect(first.slice(2)).toEqual([1100, 700])
    await narrow(1350, 880)
    expect(place()).toEqual(first)
    await narrow(1150, 740)
    expect(place()).toEqual([50, 40, 1100, 700])
    await narrow(800, 500)
    expect(place()).toEqual([0, 0, 800, 500])
    await w.find('[data-test=station-fill]').trigger('click')
    await narrow(700, 450)
    await w.find('[data-test=station-fill]').trigger('click')
    expect(place()).toEqual([0, 0, 700, 450])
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
