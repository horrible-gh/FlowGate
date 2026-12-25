import { describe, expect, it } from 'vitest'
import { baseLine, buildGraph, commitTitle, fitRow, laneGap, leastRow, pickedSha, rowPick, shortTime, type GraphRow, type StationGraph } from '@/features/git/stationGraph'
import { joinHistory, toStationHistory, type StationHistory } from '@/features/git/stationWire'

// The folded rows, the order, the lines and the page edge of the Git station graph.
type Raw = Record<string, unknown>
const commit = (sha: string, parents: string[], more: Raw = {}): Raw =>
  ({ sha, parents, subject: `do ${sha}`, author: 'Kim', committed_at: '2026-12-24T10:00:00+09:00', kind: 'commit', landed_by: null, group_id: null, ...more })
const flow = (no: number, state: string, more: Raw = {}): Raw =>
  ({ group_id: `g${no}`, flow_no: no, title: `Flow ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false, ...more })
const inner = { kind: 'internal_merge' }

// Base line b4 > b3 > b2 > b1. Flow 9 landed with b4 (f2, f1 and two internal merges), Flow 13 with b2 (g1).
// Not landed: Flow 17 (u1 under an internal merge) on b4, and test/login (l2, l1) on b3.
const COMMITS = [
  commit('t', ['b4', 'u1'], { ...inner, group_id: 'g17' }),
  commit('u1', ['b4'], { group_id: 'g17' }),
  commit('l2', ['l1']),
  commit('l1', ['b3']),
  commit('b4', ['b3', 'f2m'], { kind: 'flow_merge', group_id: 'g9' }),
  commit('f2m', ['f1m', 'f2'], { ...inner, landed_by: 'b4', group_id: 'g9' }),
  commit('f2', ['f1m'], { landed_by: 'b4', group_id: 'g9' }),
  commit('f1m', ['b2', 'f1'], { ...inner, landed_by: 'b4', group_id: 'g9' }),
  commit('f1', ['b2'], { landed_by: 'b4', group_id: 'g9' }),
  commit('b3', ['b2']),
  commit('b2', ['b1', 'g1'], { kind: 'flow_merge', group_id: 'g13' }),
  commit('g1', ['b1'], { landed_by: 'b2', group_id: 'g13' }),
  commit('b1', []),
]
const ref = (name: string, kind: string, tip: string, group: string | null = null): Raw => ({ name, kind, tip, group_id: group })
const REFS = [
  ref('main', 'base', 'b4'),
  ref('test/login', 'local', 'l2'),
  ref('fix/old', 'local', 'g1'),
  ref('fg/flow/v1/17', 'flow', 't', 'g17'),
  ref('main', 'remote', 'b2'),
]
const history = (more: Raw = {}): StationHistory => toStationHistory({
  ok: true,
  base: { branch: 'main', tip: 'b4', remote_tip: 'b2', ahead: 6, behind: 0 },
  refs: REFS,
  flows: [flow(17, 'conflict'), flow(9, 'merged'), flow(13, 'merged')],
  commits: COMMITS,
  next_cursor: null,
  ...more,
})
/** The commits with more of them put before `sha`. */
const before = (sha: string, ...more: Raw[]): Raw[] => COMMITS.flatMap((row) => (row.sha === sha ? [...more, row] : [row]))
const shas = (graph: StationGraph) => graph.rows.map((row) => row.commit.sha)
const rowOf = (graph: StationGraph, sha: string) => graph.rows.find((row) => row.commit.sha === sha)!
const texts = (row: GraphRow) => row.labels.map((label) => label.text)
const closed = (more: Raw = {}) => buildGraph(history(more), 'flow', new Set())

/** Follow every line down from the dot it leaves to the dot it reaches; `broken` when it stops between two rows. */
function links(graph: StationGraph): string[] {
  return graph.rows.flatMap((row, at) => row.lines.filter((line) => line.part === 'out').map((line) => {
    for (const below of graph.rows.slice(at + 1)) {
      if (below.lines.some((item) => item.part === 'in' && item.from === line.to)) return `${row.commit.sha}>${below.commit.sha}`
      if (!below.lines.some((item) => item.part === 'pass' && item.from === line.to)) return `${row.commit.sha}>broken`
    }
    return `${row.commit.sha}>below`
  }))
}

describe('Git station graph, folded', () => {
  it('has one row for each commit of the base line and for each branch beside it, with every line whole', () => {
    const graph = closed()
    expect(shas(graph)).toEqual(['t', 'l2', 'b4', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['t>b4', 'l2>b3', 'b4>b3', 'b3>b2', 'b2>b1'])
    expect(graph.rows.map((row) => row.lane)).toEqual([1, 2, 0, 0, 0, 0])
    expect(graph.lanes).toBe(3)
    expect(graph.rows.filter((row) => row.expandable).map((row) => row.commit.sha)).toEqual(['t', 'l2', 'b4', 'b2'])
    expect(graph.rows.map((row) => row.count)).toEqual([1, 2, 2, null, 1, null])
  })

  it('opens a merge and a branch in place without their internal merges', () => {
    const graph = buildGraph(history(), 'flow', new Set(['b4', 'l2', 't']))
    expect(shas(graph)).toEqual(['t', 'u1', 'l2', 'l1', 'b4', 'f2', 'f1', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['t>u1', 'u1>b4', 'l2>l1', 'l1>b3', 'b4>b3', 'b4>f2', 'f2>f1', 'f1>b2', 'b3>b2', 'b2>b1'])
    expect(graph.rows.filter((row) => row.child).map((row) => row.commit.sha)).toEqual(['u1', 'l1', 'f2', 'f1'])
  })

  it('counts only the own commits of a branch that stands on another one, and leads a line to both', () => {
    const graph = closed({ commits: before('l2', commit('s2', ['s1']), commit('s1', ['l2'])), refs: [...REFS, ref('feat/up', 'local', 's2')] })
    expect(shas(graph)).toEqual(['t', 's2', 'l2', 'b4', 'b3', 'b2', 'b1'])
    expect([rowOf(graph, 's2').count, rowOf(graph, 'l2').count]).toEqual([2, 2])
    expect(links(graph).filter((link) => /^[sl]/.test(link))).toEqual(['s2>b3', 's2>l2', 'l2>b3'])
  })

  it('leads a branch that goes on from a landed commit to the base line', () => {
    const graph = closed({ commits: before('f1m', commit('n1', ['f1'])), refs: [...REFS, ref('next', 'local', 'n1')] })
    expect(links(graph)).toContain('n1>b2')
    expect(rowOf(graph, 'n1').count).toBe(1)
  })

  it('gives two opened branches with a common commit a row of it each', () => {
    const more = { commits: before('l1', commit('m1', ['l1'])), refs: [...REFS, ref('other', 'local', 'm1')] }
    const graph = buildGraph(history(more), 'flow', new Set(['l2', 'm1']))
    expect(shas(graph)).toEqual(['t', 'l2', 'l1', 'm1', 'l1', 'b4', 'b3', 'b2', 'b1'])
    expect(new Set(graph.rows.map((row) => row.key)).size).toBe(graph.rows.length)
    expect(links(graph).filter((link) => link.endsWith('broken'))).toEqual([])
  })

  it('finds the row of a folded, an internal and an unknown commit', () => {
    const graph = closed()
    expect(graph.rowOf('f1')).toBe(shas(graph).indexOf('b4'))
    expect(graph.rowOf('u1')).toBe(shas(graph).indexOf('t'))
    expect(graph.rowOf('nowhere')).toBe(-1)
    const open = buildGraph(history(), 'flow', new Set(['b4']))
    expect(open.rowOf('f2m')).toBe(shas(open).indexOf('b4'))
    expect(open.rowOf('f1')).toBe(shas(open).indexOf('f1'))
  })

  it('puts the labels on their rows, states only on open Flows, and marks what is not on origin', () => {
    const graph = closed({ refs: [...REFS, ref('also', 'local', 'l2')] })
    expect(rowOf(graph, 't')).toMatchObject({ open: true, state: 'conflict', flow: { flowNo: 17 }, labels: [] })
    expect(texts(rowOf(graph, 'l2'))).toEqual(['test/login', 'also'])
    expect(texts(rowOf(graph, 'b4'))).toEqual(['main'])
    expect(texts(rowOf(graph, 'b2'))).toEqual(['fix/old', 'origin'])
    expect(rowOf(graph, 'b4')).toMatchObject({ state: null, flow: { flowNo: 9 } })
    expect(graph.rows.filter((row) => row.unpushed).map((row) => row.commit.sha)).toEqual(['b4', 'b3'])
    expect(graph.rows.some((row) => row.unfetched)).toBe(false)
  })

  it('marks the commits only origin has', () => {
    const graph = closed({
      base: { branch: 'main', tip: 'b4', remote_tip: 'o1', ahead: 0, behind: 1 },
      commits: [commit('o1', ['b4']), ...COMMITS],
      refs: [...REFS.slice(0, -1), ref('main', 'remote', 'o1')],
    })
    expect(graph.rows.filter((row) => row.unfetched).map((row) => row.commit.sha)).toEqual(['o1'])
    expect(graph.rows.some((row) => row.unpushed)).toBe(false)
    expect(rowPick(rowOf(graph, 'o1'))).toEqual({ kind: 'commit', sha: 'o1' })
  })

  it('shows a branch of origin beside the one here only when it has commits of its own', () => {
    const behind = closed({ refs: [...REFS, ref('test/login', 'remote', 'l1')] })
    expect(shas(behind)).toEqual(shas(closed()))
    expect(texts(rowOf(behind, 'l2'))).toEqual(['test/login'])
    const ahead = closed({ commits: before('l2', commit('r1', ['l2'])), refs: [...REFS, ref('test/login', 'remote', 'r1')] })
    expect(rowOf(ahead, 'r1')).toMatchObject({ count: 1, labels: [{ text: 'test/login', kind: 'remote' }] })
  })

  it('keeps an earlier merge of a Flow without a state while the Flow works on elsewhere', () => {
    const graph = closed({ refs: [ref('fg/flow/v1/9', 'flow', 'u1', 'g9')], flows: [flow(9, 'working')] })
    expect(rowOf(graph, 'b4').state).toBeNull()
    expect(rowOf(graph, 'u1')).toMatchObject({ state: 'working', flow: { flowNo: 9 } })
  })

  it('knows whose line each part of a row is', () => {
    const graph = closed()
    expect(graph.rows.map((row) => row.owner)).toEqual(['t', 'l2', '', '', '', ''])
    expect(rowOf(graph, 'b4').lines.map((line) => `${line.part} ${line.owner}`)).toEqual(['in t', 'pass l2', 'out '])
    const open = buildGraph(history(), 'flow', new Set(['b4']))
    expect(rowOf(open, 'f1').owner).toBe('b4')
  })

  it('picks what a row stands for', () => {
    const graph = buildGraph(history(), 'flow', new Set(['b4']))
    const picks = ['t', 'l2', 'b4', 'f2', 'b3'].map((sha) => rowPick(rowOf(graph, sha)))
    expect(picks).toEqual([
      { kind: 'flow', groupId: 'g17' }, { kind: 'branch', name: 'test/login', remote: false }, { kind: 'flow', groupId: 'g9', sha: 'b4' },
      { kind: 'commit', sha: 'f2' }, { kind: 'commit', sha: 'b3' },
    ])
  })
})

describe('Git station graph, every commit', () => {
  it('shows all commits with their own parents', () => {
    const graph = buildGraph(history(), 'all', new Set())
    expect(shas(graph)).toEqual(COMMITS.map((row) => row.sha))
    const parents = COMMITS.flatMap((row) => (row.parents as string[]).map((parent) => `${row.sha}>${parent}`))
    expect(links(graph).sort()).toEqual(parents.sort())
    expect(graph.rows.some((row) => row.expandable || row.count !== null)).toBe(false)
    expect(rowPick(rowOf(graph, 'b4'))).toEqual({ kind: 'commit', sha: 'b4' })
  })
})

describe('Git station graph, page edge', () => {
  it('draws a merge whose side has not been read and fills it in with the next page', () => {
    const at = COMMITS.findIndex((row) => row.sha === 'f2m')
    const first = history({ commits: COMMITS.slice(0, at), next_cursor: 'c1' })
    for (const mode of ['flow', 'all'] as const) {
      expect(links(buildGraph(first, mode, new Set(['b4']))).filter((link) => link.endsWith('broken'))).toEqual([])
    }
    const graph = buildGraph(first, 'flow', new Set(['b4']))
    expect(rowOf(graph, 'b4')).toMatchObject({ expandable: true, expanded: true, unread: 'f2m', count: null })
    expect(links(graph)).toEqual(['t>b4', 'l2>below', 'b4>below', 'b4>below'])
    // The next commit of the base line is known, so this branch is complete.
    expect(rowOf(graph, 'l2')).toMatchObject({ unread: null, count: 2 })
    const joined = joinHistory(first, history({ commits: COMMITS.slice(at - 1) }))
    expect(joined.commits.map((row) => row.sha)).toEqual(COMMITS.map((row) => row.sha))
    expect(joined.nextCursor).toBeNull()
    expect(shas(buildGraph(joined, 'flow', new Set(['b4'])))).toEqual(['t', 'l2', 'b4', 'f2', 'f1', 'b3', 'b2', 'b1'])
  })

  it('leaves the count of a branch open until its commits are read', () => {
    const graph = closed({ commits: COMMITS.slice(0, 3), next_cursor: 'c1' })
    expect(shas(graph)).toEqual(['t', 'l2'])
    expect(links(graph)).toEqual(['t>below', 'l2>below'])
    expect(rowOf(graph, 't')).toMatchObject({ unread: null, count: 1 })
    expect(rowOf(graph, 'l2')).toMatchObject({ unread: 'l1', count: null, expandable: true })
  })
})

describe('Git station graph room', () => {
  it('puts the lanes closer only when they take more than a fifth of the graph, and never too close', () => {
    expect([laneGap(500, 4), laneGap(500, 6), laneGap(500, 7), laneGap(500, 11), laneGap(500, 40)]).toEqual([15, 15, 13.6, 8.2, 6])
    expect([laneGap(0, 11), laneGap(90, 1), laneGap(175, 2), laneGap(1400, 11)]).toEqual([15, 15, 15, 15])
  })

  it('hides the folders, then labels, then the count, before it squeezes the last label', () => {
    const labels = [{ whole: 120, tail: 70 }, { whole: 110, tail: 60 }]
    const parts = { closer: 10, title: 150, labels, more: (drawn: number) => (drawn < 2 ? 32 : 0), side: (count: boolean) => (count ? 130 : 90), acts: 0, under: 5, mark: 0 }
    const drawnIn = (room: number, more = {}) => Object.values(fitRow({ room, ...parts, ...more })).slice(0, 6)
    // The order of the values: whole, labels, count, squeezed, time, title.
    expect(drawnIn(526)).toEqual([true, 2, true, false, true, 104])
    expect(drawnIn(525)).toEqual([false, 2, true, false, true, 104])
    expect(drawnIn(379)).toEqual([false, 1, true, false, true, 104])
    expect(drawnIn(351)).toEqual([false, 1, false, false, true, 90])
    expect(drawnIn(297)).toEqual([false, 1, false, true, true, 90])
    expect(drawnIn(273)).toEqual([false, 1, false, true, false, 90])
    expect(drawnIn(183)).toEqual([false, 1, false, true, false, 60])
    expect(drawnIn(600, { labels: [{ whole: 157, tail: 80 }] })[0]).toBe(false)
    expect(drawnIn(600, { mark: 80 })).toEqual([true, 2, false, false, false, 60])
  })

  it('closes the gaps, then cuts the mark of a merge, then the count of labels, and keeps the least title', () => {
    const labels = [{ whole: 120, tail: 70 }, { whole: 110, tail: 60 }]
    const parts = { closer: 10, title: 150, labels, more: (drawn: number) => (drawn < 2 ? 32 : 0), side: () => 90, acts: 0, under: 5, mark: 80 }
    const lastIn = (room: number, more = {}) => {
      const { title, tight, mark, more: count } = fitRow({ room, ...parts, ...more })
      return [title, tight, mark, count]
    }
    expect(lastIn(242)).toEqual([60, false, null, null])
    expect(lastIn(241)).toEqual([60, true, null, null])
    expect(lastIn(222)).toEqual([60, true, 79, null])
    expect(lastIn(169)).toEqual([60, true, 26, null])
    expect(lastIn(168)).toEqual([60, true, 26, 31])
    expect(lastIn(161)).toEqual([60, true, 26, 24])
    expect(lastIn(137, { mark: 0 })).toEqual([60, true, null, 31])
  })

  it('keeps a place for the icons without the time, and lays them over the end only when nothing else can give way', () => {
    const labels = [{ whole: 120, tail: 70 }, { whole: 110, tail: 60 }]
    const parts = { closer: 10, title: 150, labels, more: (drawn: number) => (drawn < 2 ? 32 : 0), side: () => 90, acts: 59, under: 22, mark: 80 }
    const lastIn = (room: number, more = {}) => {
      const { labels: drawn, tight, mark, more: count, acts } = fitRow({ room, ...parts, ...more })
      return [drawn, tight, mark, count, acts]
    }
    // 60 + 88 + 78 + 68 for the title, the mark and the two labels, and 67 for the icons.
    expect(lastIn(361)).toEqual([2, false, null, null, null])
    expect(lastIn(360)).toEqual([1, false, null, null, null])
    expect(lastIn(225)).toEqual([1, true, 26, 24, null])
    // From here on the two texts get back what was kept for the icons.
    expect(lastIn(224)).toEqual([1, true, 76, null, 59])
    expect(lastIn(161)).toEqual([1, true, 26, 24, 46])
    expect(lastIn(161, { acts: 0 })).toEqual([1, true, 26, 24, null])
  })

  it('gives the label only what is left before the icons that lie over the end, and never more than its own width', () => {
    const labels = [{ whole: 120, tail: 70 }, { whole: 110, tail: 60 }]
    const labelIn = (room: number, count = 32) => {
      const { label, more } = fitRow({ room, closer: 10, title: 150, labels, more: (drawn) => (drawn < 2 ? count : 0), side: () => 90, acts: 59, under: 22, mark: 0 })
      return [label, more]
    }
    // 60 + 51 + 29 for the title, the label and the count, and 64 for the icons, less the 10 of the closer gaps.
    expect([194, 193, 167, 166, 150, 143, 130].map((room) => labelIn(room)[0])).toEqual([null, 70, 70, 69, 53, 46, 46])
    // A long count of the labels left out stays in the row too.
    expect([labelIn(160, 52), labelIn(150, 52)]).toEqual([[48, null], [46, 44]])
  })

  it('never makes a row wider than its room, down to the least that its parts keep', () => {
    const labels = [{ whole: 150, tail: 90 }, { whole: 156, tail: 156 }, { whole: 60, tail: 60 }]
    const more = (drawn: number) => (drawn < 3 ? 52 : 0)
    const closer = 10
    for (const [mark, acts, under] of [[0, 0, 5], [104, 0, 22], [0, 59, 5], [104, 59, 5], [104, 59, 22]]) {
      for (let room = leastRow(labels.length, mark > 0) - closer; room < 700; room += 1) {
        const fit = fitRow({ room, closer, title: 300, labels, more, side: (count) => (count ? 140 : 95), acts, under, mark })
        const wide = (parts: number[]) => parts.filter((part) => part > 0).reduce((sum, part) => sum + (fit.tight ? 5 : 8) + part, 0)
        const names = labels.slice(0, fit.labels).map((label) => fit.label ?? (fit.squeezed ? 46 : fit.whole ? label.whole : label.tail))
        const before = fit.title + wide([...names, fit.mark ?? mark])
        const own = fit.time ? (fit.count ? 140 : 95) : fit.acts === null ? wide([acts]) : 0
        const given = room + (fit.tight ? closer : 0)
        expect(before + wide([fit.more ?? more(fit.labels)]) + own).toBeLessThanOrEqual(given)
        expect(before + wide([fit.acts ?? 0]) - under).toBeLessThanOrEqual(given)
        expect(fit.title).toBeGreaterThanOrEqual(60)
        expect(fit.labels).toBeGreaterThan(0)
        expect(fit.label === null).toBe(fit.acts === null)
        expect(fit.label ?? 46).toBeGreaterThanOrEqual(46)
      }
    }
  })
})

describe('Git station history answer', () => {
  it('leaves unknown values out and refuses an answer without commits', () => {
    const read = history({ flows: [flow(1, 'paused')], refs: [{ name: 'x', kind: 'tag', tip: 'b1' }], base: { branch: 'main', tip: 'b4', remote_tip: null, ahead: null, behind: null } })
    expect(read.flows[0].state).toBeNull()
    expect(read.refs).toEqual([])
    expect(buildGraph(read, 'flow', new Set()).rows.some((row) => row.unpushed)).toBe(false)
    expect(() => toStationHistory({ ok: true })).toThrow('invalid_history_response')
  })

  it('names the commit a pick stands on', () => {
    expect(pickedSha(history(), { kind: 'branch', name: 'main', remote: false })).toBe('b4')
    expect(pickedSha(history(), { kind: 'branch', name: 'main', remote: true })).toBe('b2')
    expect(pickedSha(history(), { kind: 'flow', groupId: 'g17' })).toBe('t')
    expect(pickedSha(history(), { kind: 'flow', groupId: 'g9', sha: 'b4' })).toBe('b4')
  })

  it('calls a merge by its Flow or its branch', () => {
    const merges = [
      commit('m3', ['m2', 'x'], { kind: 'branch_merge', subject: "Merge branch 'fix/ci-425' into main" }),
      commit('m2', ['m1', 'y'], { kind: 'flow_merge', group_id: 'g9' }),
      commit('m1', []),
    ]
    const read = history({ commits: merges })
    expect(read.commits.map((row) => commitTitle(read, row, (name) => `merged ${name}`))).toEqual(['merged fix/ci-425', 'F9 Flow 9', 'do m1'])
  })

  it('names the commits of the base alone, as far as they are read', () => {
    const line = (commits: Raw[]) => baseLine(history({ commits })).map((row) => row.sha)
    expect(line(COMMITS)).toEqual(['b4', 'b3', 'b2', 'b1'])
    expect(line(COMMITS.slice(0, 10))).toEqual(['b4', 'b3'])
    expect(line(COMMITS.slice(0, 4))).toEqual([])
  })

  it('writes a time as month, day, hour and minute', () => {
    expect(shortTime('2026-12-24T05:07:00')).toBe('12-24 05:07')
    expect(shortTime(null)).toBe('')
  })
})
