import { describe, expect, it } from 'vitest'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import {
  FLOWGATE_EDGE_TYPE,
  FLOWGATE_NODE_TYPE,
  toVueFlowEdges,
  toVueFlowNodes,
} from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

function deepFreeze<T>(value: T): T {
  if (value && typeof value === 'object') {
    Object.values(value).forEach(deepFreeze)
    Object.freeze(value)
  }
  return value
}

const GRAPH: FlowGraph = deepFreeze({
  flowId: 'f',
  nodes: [
    { id: 'f:a', kind: 'requirement', title: '요구사항 A', state: 'done', x: 0, y: 10 },
    { id: 'f:b', kind: 'task', title: '작업 B', x: 300, y: -40 },
    { id: 'f:c', kind: 'brand-new-kind', title: '새 종류', state: 'weird', x: 300, y: 200 },
  ],
  edges: [
    { id: 'f:e1', source: 'f:a', target: 'f:b' },
    { id: 'f:e2', source: 'f:a', target: 'f:c' },
    { id: 'f:dangling', source: 'f:a', target: 'f:missing' },
    { id: 'f:self', source: 'f:b', target: 'f:b' },
  ],
})

describe('toVueFlowNodes', () => {
  it('keeps the node count, ids and positions and carries kind, title and state as data', () => {
    const nodes = toVueFlowNodes(GRAPH, null)
    expect(nodes.map((n) => n.id)).toEqual(['f:a', 'f:b', 'f:c'])
    expect(nodes.map((n) => n.position)).toEqual([
      { x: 0, y: 10 },
      { x: 300, y: -40 },
      { x: 300, y: 200 },
    ])
    expect(nodes[0].data).toEqual({ kind: 'requirement', title: '요구사항 A', state: 'done', selected: false, documents: [] })
    expect(nodes[1].data!.state).toBeNull()
    // Unknown kind and state keys pass through untouched; the card decides how to show them.
    expect(nodes[2].data).toMatchObject({ kind: 'brand-new-kind', state: 'weird' })
  })

  it('marks only the selected node as selected', () => {
    expect(toVueFlowNodes(GRAPH, 'f:b').map((n) => n.data!.selected)).toEqual([false, true, false])
    expect(toVueFlowNodes(GRAPH, null).some((n) => n.data!.selected)).toBe(false)
    expect(toVueFlowNodes(GRAPH, 'f:gone').some((n) => n.data!.selected)).toBe(false)
  })

  it('makes every node read-only for the library and uses the custom node type', () => {
    for (const node of toVueFlowNodes(GRAPH, 'f:a')) {
      expect(node.type).toBe(FLOWGATE_NODE_TYPE)
      expect(node).toMatchObject({ draggable: false, connectable: false, selectable: false, focusable: false, deletable: false })
    }
  })
})

describe('toVueFlowEdges', () => {
  it('keeps id, source and target, uses the custom edge type and is read-only', () => {
    consoleCapture()
    const edges = toVueFlowEdges(GRAPH)
    expect(edges.map((e) => [e.id, e.source, e.target])).toEqual([
      ['f:e1', 'f:a', 'f:b'],
      ['f:e2', 'f:a', 'f:c'],
    ])
    for (const edge of edges) {
      expect(edge.type).toBe(FLOWGATE_EDGE_TYPE)
      expect(edge).toMatchObject({ updatable: false, selectable: false, focusable: false, deletable: false })
    }
  })

  it('skips dangling and self edges with a development warning', () => {
    const logs = consoleCapture()
    const ids = toVueFlowEdges(GRAPH).map((e) => e.id)
    expect(ids).not.toContain('f:dangling')
    expect(ids).not.toContain('f:self')
    expect(logs.messages('warn')).toHaveLength(2)
  })
})

describe('mapping is one way', () => {
  it('never modifies the input graph even when the mapped output is changed', () => {
    consoleCapture()
    const before = JSON.stringify(GRAPH)
    const nodes = toVueFlowNodes(GRAPH, 'f:a')
    toVueFlowEdges(GRAPH)
    nodes[0].position.x = 999
    expect(JSON.stringify(GRAPH)).toBe(before)
  })
})

describe('question reasons on the card', () => {
  it('carries question reasons to the card and hides them once the question is answered', () => {
    const reason = { seq: 629, state: 'user_decision', code: 'user_decision_required', message: 'Choose access' }
    const graph: FlowGraph = { ...GRAPH, nodes: [{ ...GRAPH.nodes[1], nodeRun: { status: 'open', question: true, questionWait: [reason] } }] }
    expect(toVueFlowNodes(graph, null)[0].data).toMatchObject({ question: true, questionWait: [reason] })
    const answered: FlowGraph = { ...graph, nodes: [{ ...graph.nodes[0], nodeRun: { status: 'open', question: false, questionWait: [] } }] }
    expect(toVueFlowNodes(answered, null)[0].data!.questionWait).toBeUndefined()
  })

  it('shows the human handoff reason on the question badge in the selected language', async () => {
    installInspectorFeatureMessages()
    const { wrapper } = await mountApp(FlowNodeCard, {
      props: {
        id: 'b',
        data: {
          kind: 'task', title: 'B', state: null, selected: false, question: true,
          questionWait: [{ seq: 629, state: 'user_decision', code: 'user_decision_required', message: '권한 선택 필요' }],
        },
      },
      stubs: commonStubs,
    })
    const badge = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(badge.attributes('title')).toContain('사용자 판단 대기')
    expect(badge.attributes('title')).toContain('권한 선택 필요')
    expect(badge.attributes('aria-label')).toContain('Q629')
  })
})
