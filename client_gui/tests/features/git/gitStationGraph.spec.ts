import { describe, expect, it } from 'vitest'
import GitStationGraph from '@/features/git/GitStationGraph.vue'
import type { PickAction, StationOp } from '@/features/git/stationBranches'
import type { StationPick } from '@/features/git/stationGraph'
import { toStationHistory, toStationMerge } from '@/features/git/stationWire'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { commit, flow, MERGED, ref, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { settle } from '@testkit/time/settle'

// The rows of the Git station's graph: what each one draws in the room it has, and what it offers.
const TWO = [commit('c1', ['c0']), commit('c0', [])]
const TWO_BASE = { base: { branch: 'main', tip: 'c1', remote_tip: 'b1', ahead: 13, behind: 2 } }
/** Nine labels on one commit: a Flow in conflict and an ordinary branch in an open merge among them. */
const CROWD = {
  refs: [ref('main', 'base'), ref('one'), ref('two'), ref('topic'), ref('fg/flow/v1/3', 'flow', 'g3'), ref('fg/flow/v1/4', 'flow', 'g4'), ref('fg/flow/v1/5', 'flow', 'g5'), ref('plain'), ref('far', 'remote')],
  flows: [flow(3, 'working'), flow(4, 'conflict'), flow(5, 'working')],
}
const TOPIC_MERGE = { merge_id: 7, source_branch: 'topic', target_branch: 'elsewhere', state: 'conflict' }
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
/** Commits t1, t2 and so on beside the base, each the end of a branch. */
const beside = (count: number): [Raw[], Raw] => {
  const all = Array.from({ length: count }, (_, i) => i + 1)
  return [
    [...all.map((no) => commit(`t${no}`, ['b1'])), ...MERGED],
    { refs: [ref('main', 'base', null, 'b2'), ...all.map((no) => ref(`feature/name-${no}`, 'local', null, `t${no}`))] },
  ]
}

/** The graph alone, with what the window would hand in. */
async function graphOf(commits: Raw[], more: Raw = {}, props: Raw = {}, width = 1100, locale: 'ko' | 'en' | 'ja' = 'ko') {
  elementSize(HTMLElement.prototype, { width, height: 340 })
  const history = toStationHistory({ base: { branch: 'main', tip: 'b2', remote_tip: null, ahead: null, behind: null }, refs: [], flows: [], commits, next_cursor: null, ...more })
  const { wrapper: w } = await mountApp(GitStationGraph, { locale, props: { history, pick: null, merges: [], ends: null, refreshing: false, loadingMore: false, error: '', ...props } })
  await settle()
  return { w, emitted: (name: string) => w.emitted(name) }
}
type Graph = Awaited<ReturnType<typeof graphOf>>['w']
const shown = (w: Graph) => w.findAll('.graph-row').map((row) => row.attributes('data-sha'))
const laneSpaces = (w: Graph) => [...new Set(w.findAll('.graph-lines').map((lines) => Number(lines.attributes('width'))))]
const titleLeast = (w: Graph, sha: string) => Number.parseInt(w.find<HTMLElement>(`[data-sha=${sha}] .graph-title`).element.style.minWidth, 10)
/** Two icons, the most that a row has. */
const TWO_ICONS = { actionsOf: (): PickAction[] => [{ op: 'merge', blocked: null }, { op: 'create', blocked: null }] }
/**
 * A merge being set up beside that many branches, with icons on every row; its base has a second label and is not pushed.
 * `names` are the labels of the commit to merge, the first one is picked.
 */
const merging = (branches: number, width: number, locale: 'ko' | 'en' | 'ja', names = ['feature/name-1']) => {
  const [commits, { refs }] = beside(branches)
  const base = { branch: 'main', tip: 'b2', remote_tip: 'b1', ahead: 1, behind: 0 }
  const all = [...(refs as Raw[]).filter(({ tip }) => tip !== 't1'), ...names.map((name) => ref(name, 'local', null, 't1')), ref('release', 'local', null, 'b2')]
  return graphOf(commits, { base, refs: all }, { ends: { source: names[0], target: 'main' }, ...TWO_ICONS }, width, locale)
}
type Row = ReturnType<Graph['find']>
/**
 * The parts of a row and what each takes in a graph of that width: at most the width it was given, else its own, a text
 * by the guess the graph makes where it cannot measure. In a row too long the title gives way, then a squeezed label.
 */
function partsOf(row: Row, width: number): { part: Element; wide: number }[] {
  const has = (name: string) => row.classes(name)
  const text = (value: string) => [...value].reduce((sum, letter) => sum + (letter < '\u1100' ? 7.5 : 11), 0)
  const least = (part: Element) => Number.parseFloat((part as HTMLElement).style.minWidth || '46')
  const own = (part: Element): number => {
    if (part.matches('.graph-lines')) return Number(part.getAttribute('width'))
    if (part.matches('.graph-title')) return Math.max(least(part), text(part.textContent!))
    if (part.matches('.graph-label')) return Math.min(156, Math.max(least(part), 31 + text(part.textContent!)))
    if (part.matches('.graph-side')) {
      const count = part.querySelector('.graph-commits')
      return Math.max(part.querySelector('.graph-time') ? 82 + (count ? 8 + text(count.textContent!) : 0) : 0, part.querySelectorAll('.graph-act').length * 31 - 3)
    }
    if (part.matches('.graph-end')) return 16 + text(part.textContent!)
    return part.matches('.graph-open') ? 20 : part.matches('.graph-up') ? 12 : text(part.textContent!)
  }
  const parts = [...row.element.children].filter((part) => !(has('is-over') && part.matches('.graph-side')))
    .map((part) => ({ part, wide: Math.min(own(part), Number.parseFloat((part as HTMLElement).style.maxWidth || 'Infinity')) }))
  let lack = widthOf(row, parts) - width
  for (const name of ['.graph-title', ...(has('is-squeezed') ? ['.graph-label'] : [])]) {
    for (const item of parts.filter(({ part }) => part.matches(name))) {
      const cut = Math.max(0, Math.min(lack, item.wide - least(item.part)))
      item.wide -= cut
      lack -= cut
    }
  }
  return parts
}
/** Some parts of a row with the gaps between them and its two ends. */
const widthOf = (row: Row, parts: { wide: number }[]): number =>
  parts.reduce((sum, { wide }) => sum + wide, 22 + (row.classes('is-tight') ? 5 : 8) * (parts.length - 1))
/** The least that a row takes in a graph of that width. */
const leastWidth = (row: Row, width: number): number => widthOf(row, partsOf(row, width))
/** Where the last label of a row ends and where the box of its icons begins, those that lie over the end of the row. */
function labelAndIcons(row: Row, width: number): [number, number] {
  const upToLabel = partsOf(row, width).filter(({ part }) => part.matches('.graph-lines, .graph-open, .graph-title, .graph-end, .graph-label'))
  const { maxWidth } = row.find<HTMLElement>('.graph-acts').element.style
  return [widthOf(row, upToLabel) - 4, width - Number.parseFloat(maxWidth)]
}
/** The width each icon over the end of a row is left with: the box holds its padding of 5px and 4px, and 3px between two icons. */
function iconWidth(row: Row): number {
  const count = row.findAll('.graph-acts .graph-act').length
  const inner = Number.parseFloat(row.find<HTMLElement>('.graph-acts').element.style.maxWidth) - 9
  return Math.min(28, (inner - 3 * (count - 1)) / count)
}

describe('Git station graph rows', () => {
  it('counts the labels left out, with a conflict and an open merge among them, and names them', async () => {
    const { w } = await graphOf(TWO, { ...TWO_BASE, ...CROWD }, { merges: toStationMerge(TOPIC_MERGE) })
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

  it('gives up its parts one after another in a narrower graph, and never its last label or the states', async () => {
    const seen = async (width: number) => {
      const { w } = await graphOf(TWO, { ...TWO_BASE, ...CROWD }, { merges: toStationMerge(TOPIC_MERGE) }, width)
      const row = w.find('[data-sha=c1]')
      const labels = row.findAll('.graph-label').length
      expect(row.find('.graph-more').text()).toBe(`외 ${9 - labels}개`)
      expect(row.findAll('.graph-more [role=img]')).toHaveLength(2)
      const result = [labels, row.classes('is-squeezed'), row.find('.graph-time').exists(), titleLeast(w, 'c1')]
      w.unmount()
      return result
    }
    expect(await seen(1400)).toEqual([3, false, true, 104])
    expect(await seen(500)).toEqual([1, false, true, 104])
    expect(await seen(440)).toEqual([1, false, true, 90])
    expect(await seen(430)).toEqual([1, true, true, 90])
    expect(await seen(350)).toEqual([1, true, false, 90])
    expect(await seen(310)).toEqual([1, true, false, 60])
  })

  it('marks the two rows of a merge being set up in the place of their count and time', async () => {
    const { w } = await graphOf(TWO, { ...TWO_BASE, refs: [ref('main', 'base'), ref('old', 'local', null, 'c0')] }, { ends: { source: 'old', target: 'main' } }, 330)
    expect(w.findAll('.graph-row').map((row) => row.find('[data-end]').attributes('data-end'))).toEqual(['merge_into', 'merge_from'])
    expect(w.find('[data-sha=c1]').classes()).toContain('is-merge_into')
    expect(w.find('[data-sha=c1] .graph-up').exists()).toBe(true)
    expect(w.findAll('.graph-time, .graph-commits, .graph-more, .graph-side')).toHaveLength(0)
    expect(w.findAll('.graph-label').map((label) => label.text())).toEqual(['main', 'old'])
    expect(['c1', 'c0'].map((sha) => titleLeast(w, sha))).toEqual([60, 60])
  })

  it('marks both branches of a merge in one row, each before its own label', async () => {
    const refs = [ref('main', 'base'), ref('stg')]
    for (const [source, target] of [['main', 'stg'], ['stg', 'main']]) {
      const { w } = await graphOf(TWO, { ...TWO_BASE, refs }, { ends: { source, target } })
      const row = w.find('[data-sha=c1]')
      const parts = row.findAll('.graph-end, .graph-label').map((part) => part.attributes('data-end') ?? part.text())
      const markOf = (name: string) => (name === source ? 'merge_from' : 'merge_into')
      expect(parts).toEqual([markOf('main'), 'main', markOf('stg'), 'stg'])
      expect(w.findAll('[data-sha=c0] .graph-end')).toHaveLength(0)
      w.unmount()
    }
  })

  it('keeps two marks inside a narrow row and names the branch whose label is left out', async () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const width of [345, 430, 508]) {
        const { w } = await graphOf(TWO, { ...TWO_BASE, refs: [ref('main', 'base'), ref('stg')] }, { ends: { source: 'main', target: 'stg' }, ...TWO_ICONS }, width, locale)
        const row = w.find('[data-sha=c1]')
        const marks = row.findAll<HTMLElement>('.graph-end')
        expect(marks.map((mark) => mark.attributes('data-end')).sort()).toEqual(['merge_from', 'merge_into'])
        expect(row.find('[data-end=merge_into]').attributes('title')).toContain('· stg')
        for (const mark of marks) expect(Number.parseFloat(mark.element.style.maxWidth || '26')).toBeGreaterThanOrEqual(26)
        expect(leastWidth(row, width)).toBeLessThanOrEqual(width)
        w.unmount()
      }
    }
  })

  it('keeps the least title and a label beside a long mark in a narrow graph, and cuts the mark instead', async () => {
    const seen = async (locale: 'en' | 'ja') => {
      const { w } = await merging(3, 345, locale)
      const [end, more] = ['.graph-end', '.graph-more'].map((part) => w.find<HTMLElement>(`[data-sha=b2] ${part}`))
      const result = [laneSpaces(w), titleLeast(w, 't1'), titleLeast(w, 'b2'), end.text(), end.attributes('title'), end.element.style.maxWidth, more.text(), more.element.style.maxWidth]
      expect(w.findAll('[data-sha=b2] .graph-label')).toHaveLength(1)
      w.unmount()
      return result
    }
    expect(await seen('ja')).toEqual([[66], 60, 60, '受け取るブランチ', '受け取るブランチ', '39.5px', '他 1 件', ''])
    expect(await seen('en')).toEqual([[66], 60, 60, 'Receiving branch', 'Receiving branch', '39px', '1 more', ''])
  })

  it('keeps a place for the icons in every row of eleven lanes in the first window, also where the time is hidden', async () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      const { w } = await merging(10, 508, locale)
      const ends = w.findAll('.graph-row').filter((row) => row.find('[data-end]').exists())
      expect(ends.map((row) => row.attributes('data-sha'))).toEqual(['t1', 'b2'])
      for (const row of ends) {
        expect(row.find('.graph-time').exists()).toBe(false)
        expect(row.findAll('.graph-side .graph-act')).toHaveLength(2)
        expect(leastWidth(row, 508)).toBeLessThanOrEqual(508)
      }
      expect(w.findAll('.is-over')).toHaveLength(0)
      w.unmount()
    }
  })

  it('lays the icons over the end of a row only in a narrow graph, and never over a label', async () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const branches of [3, 10, 19]) {
        const { w } = await merging(branches, 345, locale)
        const over = w.findAll('.is-over')
        expect(over.map((row) => row.attributes('data-sha'))).toContain('b2')
        for (const row of over) {
          const [label, icons] = labelAndIcons(row, 345)
          expect(icons).toBeGreaterThanOrEqual(label)
        }
        w.unmount()
      }
    }
  })

  it('ends the label of the branch to merge before the icons, also where its commit has a second one', async () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const branches of [3, 10, 19]) {
        const { w } = await merging(branches, 345, locale, ['hotfix/session', 'test/graph'])
        const row = w.find('.is-over[data-sha=t1]')
        expect(row.findAll('.graph-label').map((label) => label.text())).toEqual(['session'])
        const [label, icons] = labelAndIcons(row, 345)
        expect(icons).toBeGreaterThanOrEqual(label)
        const { minWidth, maxWidth } = row.find<HTMLElement>('.graph-title').element.style
        expect([minWidth, maxWidth]).toEqual(['60px', '60px'])
        expect(leastWidth(row, 345)).toBeLessThanOrEqual(345)
        const before = row.html()
        await row.trigger('mouseenter')
        await row.trigger('mouseover')
        expect(row.html()).toBe(before)
        w.unmount()
      }
    }
  })

  it('leaves the icons over the end of a row their full width with any number of lanes', async () => {
    for (const branches of [3, 11, 12, 19]) {
      const { w } = await merging(branches, 345, 'ja')
      expect(w.findAll('.is-over').map(iconWidth).every((wide) => wide === 28)).toBe(true)
      w.unmount()
    }
  })

  it('gives the lanes a fifth of the graph at most and cuts off the rest, so that a wider graph leaves its titles more', async () => {
    const rest: number[] = []
    for (const [width, most] of [[360, 72], [508, 101], [700, 140], [1100, 220]]) {
      const { w } = await graphOf(...beside(40), {}, width)
      expect(laneSpaces(w)).toEqual([most])
      rest.push(width - most)
      w.unmount()
    }
    expect(rest).toEqual([...rest].sort((a, b) => a - b))
  })

  it('never lets a row leave a graph of 350px, in any language and with any number of lanes', async () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const [branches, width] of [[3, 345], [3, 350], [10, 345], [10, 350], [19, 345], [19, 350]]) {
        const { w } = await merging(branches, width, locale)
        expect(shown(w)).toContain('b2')
        expect(laneSpaces(w)).toHaveLength(1)
        for (const row of w.findAll('.graph-row')) {
          expect(leastWidth(row, width)).toBeLessThanOrEqual(width)
          expect(titleLeast(w, row.attributes('data-sha')!)).toBeGreaterThanOrEqual(60)
          expect(row.findAll('.graph-label').length).toBe(row.attributes('data-sha') === 'b1' ? 0 : 1)
        }
        w.unmount()
      }
    }
  })

  it('begins every title at one place, also with many branches in a narrow column', async () => {
    const { w } = await graphOf(...beside(5), {}, 272)
    expect(shown(w)).toEqual(['t1', 't2', 't3', 't4', 't5', 'b2', 'b1'])
    expect(laneSpaces(w)).toEqual([53])
    expect(w.findAll('.graph-open')).toHaveLength(7)
  })

  it('draws eleven lanes closer together, and keeps a title and the end of a branch name readable', async () => {
    const { w } = await graphOf(...beside(10), {}, 500)
    expect(laneSpaces(w)).toEqual([99])
    for (const circle of w.findAll('circle')) expect(Number(circle.attributes('r'))).toBeLessThanOrEqual(4.1)
    for (const sha of shown(w)) expect(titleLeast(w, sha!)).toBeGreaterThanOrEqual(90)
    expect(w.findAll('.graph-label').map((label) => label.text())).toEqual([...Array.from({ length: 10 }, (_, i) => `name-${i + 1}`), 'main'])
    expect(w.find('[data-sha=t1] .graph-label').attributes('title')).toBe('일반 · feature/name-1')
    expect(w.findAll('.graph-time')).toHaveLength(12)
  })

  it('keeps the lanes apart while there is room for them, and measures again when the width changes', async () => {
    const observer = resizeObserverFake()
    const { w: few } = await graphOf(...beside(3), {}, 500)
    expect(laneSpaces(few)).toEqual([66])
    few.unmount()
    const { w } = await graphOf(...beside(10), {}, 500)
    const { element } = w.find('[data-test=graph-scroll]')
    elementSize(element, { width: 900, height: 340 })
    observer.resize(element, { width: 900, height: 340 })
    await settle()
    expect(laneSpaces(w)).toEqual([171])
    expect(w.find('[data-sha=t1] .graph-label').text()).toBe('feature/name-1')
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

  it('offers the icons of what can be done now by the names of the menu, and tells of a copy', async () => {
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
    const names = w.findAll('[data-sha=u1] [data-op]').map((button) => [button.attributes('title'), button.attributes('aria-label')])
    expect(names).toEqual([['F17 디자이너에서 열기', 'F17 디자이너에서 열기'], ['커밋 번호 복사', '커밋 번호 복사']])
    await merge.trigger('click')
    expect(emitted('pick')).toEqual([[branch]])
    expect(emitted('pickAct')).toEqual([['merge', branch, merge.element]])
    await w.find('[data-sha=b1] [data-op=copy]').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['b1'])
    expect(emitted('copied')).toEqual([['b1']])
    expect(w.find('[data-sha=b1] [data-op=copy] [data-icon]').attributes('data-icon')).toBe('copy')
    clipboard.rejectNext()
    await w.find('[data-sha=b1] [data-op=copy]').trigger('click')
    await settle()
    expect(emitted('copied')).toHaveLength(1)
    expect(w.find('[data-sha=b1] [data-op=copy] [data-icon]').attributes('data-icon')).toBe('x')
    expect(emitted('pick')?.slice(0, 2)).toEqual([[branch], [{ kind: 'commit', sha: 'b1' }]])
    expect(emitted('pickAct')).toHaveLength(1)
  })

  it('calls the two views by short names', async () => {
    const names = async (locale: 'ko' | 'en' | 'ja') => {
      const { w } = await graphOf(TWO, TWO_BASE, {}, 508, locale)
      const found = w.findAll('.graph-modes button').map((button) => button.text())
      w.unmount()
      return found
    }
    expect([await names('ko'), await names('en'), await names('ja')]).toEqual([['Flow로 접기', '모든 커밋'], ['By Flow', 'All commits'], ['Flow 別', '全コミット']])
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
})
