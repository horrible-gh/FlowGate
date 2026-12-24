import { describe, expect, it } from 'vitest'
import { buildGraph, pickedSha, type StationGraph } from '@/features/git/stationGraph'
import { joinHistory, toStationHistory, type StationHistory } from '@/features/git/stationWire'

// The fold, the order, the lines and the page edge of the Git station graph.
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
const history = (more: Raw = {}): StationHistory => toStationHistory({
  ok: true,
  base: { branch: 'main', tip: 'b4', remote_tip: 'b2', ahead: 6, behind: 0 },
  refs: [
    { name: 'main', kind: 'base', tip: 'b4', group_id: null },
    { name: 'test/login', kind: 'local', tip: 'l2', group_id: null },
    { name: 'fix/old', kind: 'local', tip: 'g1', group_id: null },
    { name: 'fg/flow/v1/17', kind: 'flow', tip: 't', group_id: 'g17' },
    { name: 'main', kind: 'remote', tip: 'b2', group_id: null },
  ],
  flows: [flow(17, 'conflict'), flow(9, 'merged'), flow(13, 'merged')],
  commits: COMMITS,
  next_cursor: null,
  ...more,
})
const shas = (graph: StationGraph) => graph.rows.map((row) => row.commit.sha)
const rowOf = (graph: StationGraph, sha: string) => graph.rows.find((row) => row.commit.sha === sha)!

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

describe('Git station graph, folded by Flow', () => {
  it('shows the base line and what has not landed, with every line whole', () => {
    const graph = buildGraph(history(), 'flow', new Set())
    expect(shas(graph)).toEqual(['u1', 'l2', 'l1', 'b4', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['u1>b4', 'l2>l1', 'l1>b3', 'b4>b3', 'b3>b2', 'b2>b1'])
    expect(graph.rows.filter((row) => row.lane === 0).map((row) => row.commit.sha)).toEqual(['b4', 'b3', 'b2', 'b1'])
    expect(graph.rows.filter((row) => row.expandable).map((row) => row.commit.sha)).toEqual(['b4', 'b2'])
  })

  it('opens a merge in place without its internal merges and leads its lines to the next shown ancestor', () => {
    const graph = buildGraph(history(), 'flow', new Set(['b4']))
    expect(shas(graph)).toEqual(['u1', 'l2', 'l1', 'b4', 'f2', 'f1', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['u1>b4', 'l2>l1', 'l1>b3', 'b4>b3', 'b4>f2', 'f2>f1', 'f1>b2', 'b3>b2', 'b2>b1'])
    expect(graph.rows.filter((row) => row.child).map((row) => row.commit.sha)).toEqual(['f2', 'f1'])
  })

  it('keeps an opened commit below a branch that goes on from it', () => {
    const at = COMMITS.findIndex((row) => row.sha === 'f1m')
    const commits = [...COMMITS.slice(0, at), commit('n1', ['f1']), ...COMMITS.slice(at)]
    const graph = buildGraph(history({ commits }), 'flow', new Set(['b4']))
    expect(shas(graph)).toEqual(['u1', 'l2', 'l1', 'b4', 'f2', 'n1', 'f1', 'b3', 'b2', 'b1'])
    expect(links(graph)).toContain('n1>f1')
    expect(links(graph).filter((link) => link.endsWith('broken'))).toEqual([])
    const closed = buildGraph(history({ commits }), 'flow', new Set())
    expect(links(closed)).toContain('n1>b2')
  })

  it('finds the row of a folded, a hidden and an unknown commit', () => {
    const graph = buildGraph(history(), 'flow', new Set())
    expect(graph.rowOf('f1')).toBe(shas(graph).indexOf('b4'))
    expect(graph.rowOf('t')).toBe(shas(graph).indexOf('u1'))
    expect(graph.rowOf('nowhere')).toBe(-1)
    const open = buildGraph(history(), 'flow', new Set(['b4']))
    expect(open.rowOf('f2m')).toBe(shas(open).indexOf('f2'))
  })

  it('puts branch labels and Flow states on their rows and marks what is not on origin', () => {
    const graph = buildGraph(history(), 'flow', new Set())
    expect(rowOf(graph, 'u1').labels).toMatchObject([{ text: 'F17', state: 'conflict' }])
    expect(rowOf(graph, 'b4').labels.map((label) => label.text)).toEqual(['main'])
    expect(rowOf(graph, 'b2').labels.map((label) => label.text)).toEqual(['fix/old', 'origin/main'])
    expect(rowOf(graph, 'b4')).toMatchObject({ state: 'merged', flow: { flowNo: 9 } })
    expect(graph.rows.filter((row) => row.unpushed).map((row) => row.commit.sha)).toEqual(['b4', 'b3'])
  })

  it('keeps an earlier merge merged while its Flow works on elsewhere', () => {
    const refs = [{ name: 'fg/flow/v1/9', kind: 'flow', tip: 'u1', group_id: 'g9' }]
    const graph = buildGraph(history({ refs, flows: [flow(9, 'working')] }), 'flow', new Set())
    expect(rowOf(graph, 'b4').state).toBe('merged')
    expect(rowOf(graph, 'u1').labels).toMatchObject([{ text: 'F9', state: 'working' }])
  })
})

describe('Git station graph, every commit', () => {
  it('shows all commits with their own parents', () => {
    const graph = buildGraph(history(), 'all', new Set())
    expect(shas(graph)).toEqual(COMMITS.map((row) => row.sha))
    const parents = COMMITS.flatMap((row) => (row.parents as string[]).map((parent) => `${row.sha}>${parent}`))
    expect(links(graph).sort()).toEqual(parents.sort())
    expect(graph.rows.some((row) => row.expandable)).toBe(false)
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
    expect(rowOf(graph, 'b4')).toMatchObject({ expandable: true, expanded: true, unread: 'f2m' })
    expect(links(graph)).toEqual(['u1>b4', 'l2>l1', 'l1>below', 'b4>below', 'b4>below'])
    const joined = joinHistory(first, history({ commits: COMMITS.slice(at - 1) }))
    expect(joined.commits.map((row) => row.sha)).toEqual(COMMITS.map((row) => row.sha))
    expect(joined.nextCursor).toBeNull()
    expect(shas(buildGraph(joined, 'flow', new Set(['b4'])))).toEqual(['u1', 'l2', 'l1', 'b4', 'f2', 'f1', 'b3', 'b2', 'b1'])
  })

  it('shows what there is before the base has been read', () => {
    const graph = buildGraph(history({ commits: COMMITS.slice(0, 3) }), 'flow', new Set())
    expect(shas(graph)).toEqual(['u1', 'l2'])
    expect(links(graph)).toEqual(['u1>below', 'l2>below'])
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
})
