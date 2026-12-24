import { describe, expect, it } from 'vitest'
import { toVueFlowEdges, toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { isEdgeProgressed, progressedEdgeIds } from '@/features/designer/center/graph/edgeProgress'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { mixedGraph, node } from '@testkit/seed/features/designer/center/canvasGraphs'
import { SUBFLOW_KEY, mainGraph } from '@testkit/seed/features/designer/center/subflowFlow'

describe('edge progress from the actual node states', () => {
  it('is progressed only when the source is done and the target has been reached', () => {
    const exec = (id: string, source: string, target: string) => ({ id, source, target, edgeClass: 'execution' })
    const graph: FlowGraph = {
      flowId: 'f',
      nodes: [node('a', 'done'), node('b', 'in_progress'), node('c', 'draft'), node('d', 'review'), node('e', null), node('f', 'blocked'), node('g', 'done')],
      edges: [
        exec('a>b', 'a', 'b'),
        exec('a>c', 'a', 'c'),
        exec('b>d', 'b', 'd'),
        exec('a>e', 'a', 'e'),
        exec('a>f', 'a', 'f'),
        exec('a>g', 'a', 'g'),
        exec('a>x', 'a', 'missing'),
      ],
    }
    expect([...progressedEdgeIds(graph)].sort()).toEqual(['a>b', 'a>f', 'a>g'])
    expect(isEdgeProgressed(graph, 'a>b')).toBe(true)
    expect(isEdgeProgressed(graph, 'a>c')).toBe(false)
    expect(isEdgeProgressed(graph, 'nope')).toBe(false)
  })

  it.each([
    ['running', 'in_progress'], ['merging', 'in_progress'], ['intervention', 'blocked'], ['conflict', 'blocked'],
  ])('keeps the line into a %s subflow progressed, read by its arrow as %s', (state, read) => {
    const graph: FlowGraph = {
      ...mainGraph({ cards: 2, done: 1, state }),
      edges: [{ id: 'a>s', source: 'gn_a', target: SUBFLOW_KEY, edgeClass: 'execution', editable: true }],
    }
    const source = { ...graph, nodes: graph.nodes.map((n) => (n.id === 'gn_a' ? { ...n, state: 'done' } : n)) }
    expect(toVueFlowNodes(source, null).find((n) => n.id === SUBFLOW_KEY)!.data.state).toBe(read)
    expect(toVueFlowEdges(source).map((e) => e.data)).toEqual([{ edgeClass: 'execution', progressed: true, deletable: false, editable: true }])
  })

  it('progresses a line out of a requirement once its target is reached, while the requirement still runs', () => {
    // The workflow root stays in_progress until the whole workflow ends, so its own state never reads done.
    const req = (id: string, state: string | null) => node(id, state, { kind: 'requirement' })
    const exec = (id: string, source: string, target: string) => ({ id, source, target, edgeClass: 'execution' })
    const graph: FlowGraph = {
      flowId: 'f',
      nodes: [req('r', 'in_progress'), req('r2', 'review'), node('b', 'in_progress'), node('c', 'draft'), node('d', 'done'), node('e', null), node('t', 'in_progress')],
      edges: [
        exec('r>b', 'r', 'b'),
        exec('r>c', 'r', 'c'),
        exec('r2>d', 'r2', 'd'),
        exec('r>e', 'r', 'e'),
        exec('t>d', 't', 'd'),
        { id: 'ref:triggered_by:r>d', source: 'r', target: 'd', edgeClass: 'reference' },
      ],
    }
    expect([...progressedEdgeIds(graph)].sort()).toEqual(['r2>d', 'r>b'])
    // A line not yet reached, a reference relation and a non-requirement source that is not done keep the pending line.
    expect(isEdgeProgressed(graph, 'r>c')).toBe(false)
    expect(isEdgeProgressed(graph, 'r>e')).toBe(false)
    expect(isEdgeProgressed(graph, 't>d')).toBe(false)
    expect(isEdgeProgressed(graph, 'ref:triggered_by:r>d')).toBe(false)
    expect(toVueFlowEdges(graph).find((e) => e.id === 'r>b')?.data).toEqual({ edgeClass: 'execution', progressed: true, deletable: false })
  })

  it('never marks a reference relation or an unclassified edge progressed, and draws no reference relation at all', () => {
    const graph: FlowGraph = {
      flowId: 'f',
      nodes: [node('r', 'done'), node('t', 'done'), node('u', 'in_progress'), node('v', 'review'), node('w', 'blocked')],
      edges: [
        { id: 'ref:triggered_by:r>t', source: 'r', target: 't', edgeClass: 'reference' },
        { id: 'ref:target:r>t', source: 'r', target: 't', edgeClass: 'reference' },
        { id: 'ref:triggered_by:r>u', source: 'r', target: 'u', edgeClass: 'reference' },
        { id: 'ref:target:t>v', source: 't', target: 'v', edgeClass: 'reference' },
        { id: 'ref:target:t>w', source: 't', target: 'w', edgeClass: 'reference' },
        { id: 'plain:r>t', source: 'r', target: 't' },
        { id: 'null:r>t', source: 'r', target: 't', edgeClass: null },
        { id: 'seq:r>t', source: 'r', target: 't', edgeClass: 'execution' },
      ],
    }
    expect([...progressedEdgeIds(graph)]).toEqual(['seq:r>t'])
    expect(isEdgeProgressed(graph, 'ref:triggered_by:r>t')).toBe(false)
    expect(isEdgeProgressed(graph, 'ref:target:r>t')).toBe(false)
    // Document relations are not drawn at all; an unclassified edge is still drawn, but never progressed.
    expect(toVueFlowEdges(graph).map((e) => [e.id, e.data])).toEqual([
      ['plain:r>t', { edgeClass: null, progressed: false, deletable: false }],
      ['null:r>t', { edgeClass: null, progressed: false, deletable: false }],
      ['seq:r>t', { edgeClass: 'execution', progressed: true, deletable: false }],
    ])
  })

  it('marks Vue Flow edges progressed, selected and deletable only when allowed, and names a problem on its node', () => {
    const edges = toVueFlowEdges(mixedGraph(), new Map([['ge_ab', '합류 규칙 미정']]), 'ge_ab')
    expect(edges.map((e) => [e.id, e.data])).toEqual([
      ['seq:doc:r>doc:t', { edgeClass: 'execution', progressed: true, deletable: false }],
      ['ge_ab', { edgeClass: 'execution', progressed: false, deletable: true, editable: true, issue: true, issueText: '합류 규칙 미정', selected: true }],
    ])
    expect(toVueFlowNodes(mixedGraph(), null, new Map([['gn_b', '분기 규칙 미정']])).map((n) => [n.data.issue ?? false, n.data.issueText ?? null])).toEqual([
      [false, null], [false, null], [false, null], [true, '분기 규칙 미정'],
    ])
    // An editable draft edge the work already went through is selectable but never deletable.
    const done = { ...mixedGraph(), nodes: mixedGraph().nodes.map((n) => (n.id.startsWith('gn_') ? { ...n, state: 'done' } : n)) }
    expect(toVueFlowEdges(done, new Map(), 'ge_ab').find((e) => e.id === 'ge_ab')?.data).toEqual({
      edgeClass: 'execution', progressed: true, deletable: false, editable: true, selected: true,
    })
  })
})
