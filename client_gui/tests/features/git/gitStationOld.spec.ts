import { beforeEach, describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { apiFake } from '@testkit/network/apiFake'
import { commit, ref, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { branch, historyOf, openStation, press, type StationScreen, type StationSetup } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The older branches of the Git station graph: the line below the rows that unfolds them.
beforeEach(() => resetCapabilities())

const ROW = 34
/** Commits c<from> down to c<to> in one line. */
const line = (from: number, to: number): Raw[] => Array.from({ length: from - to + 1 }, (_, i) => commit(`c${from - i}`, from - i > 0 ? [`c${from - i - 1}`] : []))
const REFS = [ref('main', 'base', null, 'c40'), ref('new', 'local', null, 'n1'), ref('past', 'local', null, 'p1', { old: true }), ref('older', 'local', null, 'q1', { old: true })]
const page = (commits: Raw[], more: Raw = {}) => apiFake.ok(historyOf({ base: { tip: 'c40', remote_tip: null, ahead: null, behind: null }, refs: REFS, flows: [], commits, ...more }))
const HEAD = [commit('n1', ['c39']), ...line(40, 20)]
const TAIL = [commit('p1', ['c18']), ...line(19, 10), commit('q1', ['c5']), ...line(9, 0)]
const BRANCHES = [branch('main', 'base'), branch('new', 'local'), branch('past', 'local'), branch('older', 'local')]

async function open(histories = [page([...HEAD, ...TAIL])], setup: StationSetup = {}) {
  elementSize(HTMLElement.prototype, { width: 1100, height: 340 })
  return openStation({ branches: BRANCHES, histories, ...setup })
}
const toggle = (w: StationScreen) => w.find('[data-test=graph-old]')
const top = (w: StationScreen) => w.find('[data-test=graph-scroll]').element.scrollTop / ROW
const row = (w: StationScreen, sha: string) => w.find(`.graph-row[data-sha=${sha}]`)
const cursors = () => apiFake.requests.filter((r) => r.path.endsWith('/git/history')).map(({ query }) => query.cursor ?? null)
async function unfold(w: StationScreen) { await press(w, '[data-test=graph-old]'); await settle(3) }

describe('Git station older branches', () => {
  it('has one line for them below the rows, which unfolds them at the first one and folds them again', async () => {
    const w = await open()
    expect([toggle(w).text(), toggle(w).attributes('aria-expanded')]).toEqual(['▸예전 브랜치 2', 'false'])
    expect(w.find('[data-test=graph-scroll] [data-test=graph-old]').exists()).toBe(false)
    expect(row(w, 'n1').exists()).toBe(true)
    await unfold(w)
    expect([toggle(w).text(), toggle(w).attributes('aria-expanded')]).toEqual(['▾예전 브랜치 2', 'true'])
    // n1 and c40 to c20 stand above p1.
    expect([row(w, 'p1').exists(), top(w)]).toEqual([true, 22])
    await unfold(w)
    expect([toggle(w).attributes('aria-expanded'), row(w, 'p1').exists()]).toEqual(['false', false])
  })

  it('reads on until the first of them is there', async () => {
    const w = await open([page(HEAD, { next_cursor: 'c1' }), page(TAIL)], {})
    elementSize(HTMLElement.prototype, { width: 1100, height: 34 })
    expect(toggle(w).find('b').text()).toBe('2')
    await unfold(w)
    expect(cursors()).toEqual([null, 'c1'])
    expect([row(w, 'p1').exists(), top(w)]).toEqual([true, 22])
  })

  it('unfolds them for one that is picked in the list, and goes to its row', async () => {
    const w = await open()
    await press(w, '[data-branch=older] .branch-pick')
    await settle(3)
    expect(toggle(w).attributes('aria-expanded')).toBe('true')
    expect(row(w, 'q1').classes()).toContain('is-picked')
    await unfold(w)
    await press(w, '[data-branch=new] .branch-pick')
    await settle(3)
    expect(toggle(w).attributes('aria-expanded')).toBe('false')
  })

  it('has no line without any', async () => {
    const w = await open([page([...HEAD, ...TAIL], { refs: REFS.slice(0, 2) })])
    expect(toggle(w).exists()).toBe(false)
  })

  it.each([['en', '▸Older branches 2'], ['ja', '▸以前のブランチ 2']] as const)('has its name in other languages (%s)', async (locale, text) => {
    expect(toggle(await open(undefined, { locale })).text()).toBe(text)
  })
})
