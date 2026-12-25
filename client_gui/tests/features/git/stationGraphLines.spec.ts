import { describe, expect, it } from 'vitest'
import { buildGraph, pickedSha, type GraphMode, type StationGraph } from '@/features/git/stationGraph'
import { toStationHistory } from '@/features/git/stationWire'
import { commit, flow, links, ref, type Raw } from '@testkit/seed/features/git/stationHistoryData'

// Which branches of the Git station graph have a line, where the line of a Flow leaves, and the older branches.
// main is b3 - b2 - b1 and next is n3 - n2 - n1 - b1. Both sides of n2 are next's: it merged Flow 7 (g1).
// Flow 5 (f2, f1) left next at n1, before next went on. Flow 8 stands on n2 without a commit of its own.
const COMMITS = [
  commit('n3', ['n2']),
  commit('f2', ['f1'], { group_id: 'g5' }),
  commit('n2', ['n1', 'g1'], { kind: 'internal_merge' }),
  commit('g1', ['n1'], { group_id: 'g7' }),
  commit('f1', ['n1'], { group_id: 'g5' }),
  commit('b3', ['b2']),
  commit('n1', ['b1']),
  commit('b2', ['b1']),
  commit('b1', []),
]
const REFS = [
  ref('main', 'base', null, 'b3'), ref('next', 'local', null, 'n3'),
  ref('fg/flow/v1/5', 'flow', 'g5', 'f2'), ref('fg/flow/v1/7', 'flow', 'g7', 'g1'), ref('fg/flow/v1/8', 'flow', 'g8', 'n2'),
]
const FLOWS = [flow(5, 'working', { work_base: 'next' }), flow(7, 'merged', { work_base: 'next', merged: true }), flow(8, 'working', { work_base: 'next' })]
const history = (more: Raw = {}) => toStationHistory({
  base: { branch: 'main', tip: 'b3', remote_tip: null, ahead: null, behind: null }, refs: REFS, flows: FLOWS, commits: COMMITS, next_cursor: null, ...more,
})
const NEXT = { base: { branch: 'next', tip: 'n3', remote_tip: null, ahead: null, behind: null }, project_base: { branch: 'main', tip: 'b3' } }
const graphOf = (more: Raw = {}, withOld = false, mode: GraphMode = 'flow', opened: string[] = []) => buildGraph(history(more), mode, new Set(opened), withOld)
const shas = (graph: StationGraph) => graph.rows.map((row) => row.commit.sha)
const texts = (graph: StationGraph, sha: string) => graph.rows.find((row) => row.commit.sha === sha)?.labels.map((label) => label.text)
const countOf = (graph: StationGraph, sha: string) => graph.rows.find((row) => row.commit.sha === sha)?.count

describe('Git station graph lines', () => {
  it('leads a Flow to the line of its start branch, also when that branch has gone on since', () => {
    const graph = graphOf()
    expect(shas(graph)).toEqual(['f2', 'n3', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['f2>n3', 'n3>b1', 'b3>b2', 'b2>b1'])
    expect([countOf(graph, 'f2'), countOf(graph, 'n3')]).toEqual([2, 3])
  })

  it('keeps that line whole when both rows are opened', () => {
    const graph = graphOf({}, false, 'flow', ['f2', 'n3'])
    expect(shas(graph)).toEqual(['f2', 'f1', 'n3', 'g1', 'n1', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['f2>f1', 'f1>n3', 'n3>g1', 'g1>n1', 'n1>b1', 'b3>b2', 'b2>b1'])
  })

  it('leads a Flow to the base when that is its start branch, or when the start branch has no line', () => {
    const own = graphOf(NEXT)
    expect(shas(own)).toEqual(['n3', 'f2', 'n2', 'b3', 'n1', 'b1'])
    expect(links(own)).toContain('f2>n1')
    const alone = graphOf({ refs: REFS.filter(({ name }) => name !== 'next' && name !== 'fg/flow/v1/8') })
    expect(shas(alone)).toEqual(['f2', 'b3', 'b2', 'b1'])
    expect(links(alone)).toContain('f2>b1')
  })

  it('puts a branch that stands on a moved Flow above it', () => {
    const more = { commits: [COMMITS[0], commit('u1', ['f2']), ...COMMITS.slice(1)], refs: [...REFS, ref('upon', 'local', null, 'u1')] }
    const graph = graphOf(more)
    expect(shas(graph).slice(0, 3)).toEqual(['u1', 'f2', 'n3'])
    expect(links(graph).filter((link) => /broken|below/.test(link))).toEqual([])
    expect(links(graph)).toEqual(expect.arrayContaining(['u1>f2', 'f2>n3']))
  })

  it('has no line and no label for a merged Flow, also where the base lacks it or it is on origin alone', () => {
    const graph = graphOf({ refs: [...REFS, ref('fg/flow/v1/7', 'remote', null, 'g1')] })
    expect(shas(graph)).not.toContain('g1')
    expect(graph.rows.flatMap((row) => row.labels.map((label) => label.name))).not.toContain('fg/flow/v1/7')
    expect(graph.rowOf('g1')).toBe(shas(graph).indexOf('n3'))
  })

  it('has a label on the line of the start branch for a Flow without a commit', () => {
    expect(texts(graphOf(), 'n3')).toEqual(['next', 'F8'])
  })

  // Flow 9 was just started: it ends where next does. Flow 10 was started from Flow 9 and has no commit either.
  it.each(['before', 'after'])('has a label there too for a Flow that ends where its start branch does, listed %s it', (place) => {
    const fresh = [ref('fg/flow/v1/9', 'flow', 'g9', 'n3'), ref('fg/flow/v1/10', 'flow', 'g10', 'n3')]
    const graph = graphOf({
      refs: place === 'before' ? [...fresh, ...REFS] : [...REFS, ...fresh],
      flows: [...FLOWS, flow(9, 'working', { work_base: 'next' }), flow(10, 'working', { work_base: 'fg/flow/v1/9' })],
    })
    expect(shas(graph)).toEqual(['f2', 'n3', 'b3', 'b2', 'b1'])
    expect(links(graph)).toEqual(['f2>n3', 'n3>b1', 'b3>b2', 'b2>b1'])
    expect(graph.rows[1]).toMatchObject({ open: true, flow: null, branch: { name: 'next' }, state: null, count: 3 })
    expect(texts(graph, 'n3')?.sort()).toEqual(['F10', 'F8', 'F9', 'next'])
  })

  it('has a label on the line of the first start branch for a Flow started from one without a commit', () => {
    const graph = graphOf({ refs: [...REFS, ref('fg/flow/v1/9', 'flow', 'g9', 'n2')], flows: [...FLOWS, flow(9, 'working', { work_base: 'fg/flow/v1/8' })] })
    expect(shas(graph)).toEqual(['f2', 'n3', 'b3', 'b2', 'b1'])
    expect(texts(graph, 'n3')).toEqual(['next', 'F8', 'F9'])
  })

  it('tells the base of the project on origin from the chosen one', () => {
    const graph = graphOf({
      ...NEXT, commits: [commit('o1', ['b3']), ...COMMITS],
      refs: [...REFS.map((item) => ({ ...item, kind: item.name === 'main' ? 'local' : item.name === 'next' ? 'base' : item.kind })), ref('main', 'remote', null, 'o1'), ref('next', 'remote', null, 'n1')],
    })
    expect(texts(graph, 'o1')).toEqual(['origin/main'])
    expect(texts(graph, 'n1')).toEqual(['origin'])
  })
})

describe('Git station graph, older branches', () => {
  const old = { old: true }
  // past (p2, p1) and Flow 4 (q1) are older; past is on origin too, with a commit less. in/base is older but in the base.
  const OLD = {
    commits: [...COMMITS.slice(0, 8), commit('q1', ['b1'], { group_id: 'g4' }), commit('p2', ['p1']), commit('p1', ['b1']), COMMITS[8]],
    refs: [
      ...REFS, ref('fg/flow/v1/4', 'flow', 'g4', 'q1', old), ref('past', 'local', null, 'p2', old), ref('past', 'remote', null, 'p1', old), ref('in/base', 'local', null, 'b2', old),
    ],
    flows: [...FLOWS, flow(4, 'working', { work_base: 'past', old: true })],
  }

  it('counts them by their names and leaves them out until they are asked for', () => {
    const graph = graphOf(OLD)
    expect([graph.old, graph.oldRow]).toEqual([2, -1])
    expect(shas(graph)).toEqual(['f2', 'n3', 'b3', 'b2', 'b1'])
    expect(texts(graph, 'b2')).toEqual(['in/base'])
    expect(['p2', 'p1', 'q1', 'b2', 'f1'].map(graph.inOld)).toEqual([true, true, true, false, false])
  })

  it('draws them on request, each Flow from its start branch, and knows the first one', () => {
    const graph = graphOf(OLD, true)
    expect(shas(graph)).toEqual(['f2', 'n3', 'b3', 'b2', 'q1', 'p2', 'b1'])
    expect(links(graph)).toEqual(expect.arrayContaining(['q1>p2', 'p2>b1']))
    expect([graph.old, graph.oldRow, graph.inOld('p2')]).toEqual([2, 4, false])
  })

  it('leaves their commits out of the view of every commit too', () => {
    expect(shas(graphOf(OLD, false, 'all'))).toEqual(COMMITS.map(({ sha }) => sha))
    expect(shas(graphOf(OLD, true, 'all'))).toEqual(OLD.commits.map(({ sha }) => sha))
  })

  it('counts one that is not read yet, unless its numbers say that the base has it', () => {
    const far = (ahead: number | null) => ref('far', 'local', null, 'z9', { ...old, compared_to: 'main', ahead, behind: 3 })
    expect([far(4), far(null), far(0)].map((item) => graphOf({ refs: [...REFS, item] }).old)).toEqual([1, 1, 0])
    expect(graphOf({ refs: [...REFS, far(4)] }).oldTips).toEqual(['z9'])
  })

  it('has none for a merged Flow alone, whose commits stay in the view of every commit', () => {
    const refs = REFS.map((item) => (item.group_id === 'g7' ? { ...item, ...old } : item)).filter(({ name }) => name !== 'next' && name !== 'fg/flow/v1/8')
    const graph = graphOf({ refs }, false, 'all')
    expect([graph.old, shas(graph).includes('g1')]).toEqual([0, true])
  })
})

describe('Git station history answer on a base', () => {
  it('reads the two bases, the choices and the numbers of a ref', () => {
    const read = history({
      ...NEXT, project_base: { branch: 'main', tip: 'b3', remote_tip: 'b1', ahead: 2, behind: 0 }, default_base: 'next', base_choices: ['main', 'next'],
      refs: [ref('topic', 'local', null, 'f2', { compared_to: 'next', ahead: 2, behind: 1, old: true })],
    })
    expect(read.projectBase).toEqual({ branch: 'main', tip: 'b3', remoteTip: 'b1', ahead: 2, behind: 0 })
    expect([read.base.branch, read.defaultBase, read.baseChoices]).toEqual(['next', 'next', ['main', 'next']])
    expect(read.refs[0]).toMatchObject({ comparedTo: 'next', ahead: 2, behind: 1, old: true })
    expect(read.flows.map(({ merged, old }) => [merged, old])).toEqual([[false, false], [true, false], [false, false]])
    expect(pickedSha(read, { kind: 'branch', name: 'topic', remote: false })).toBe('f2')
  })
})
