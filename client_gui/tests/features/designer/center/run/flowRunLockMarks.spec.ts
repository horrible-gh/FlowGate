// Running, paused and stopping runs lock the structure; done, open and review nodes and their incoming lines are
// protected; a line into a node the work is going through is running. A draft view keeps the cards' integration and
// Hold from the run read; a run status not confirmed yet is not idle, and a Graph's load never lifts a lock.
import { describe, expect, it } from 'vitest'
import { discardDeleteLock, flowRunMarks, isRunLocked } from '@/features/designer/center/run/flowRunLock'
import { toVueFlowEdges, toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'

const F = 'p.ui.0001'

describe('flowRunLock lock, protected and running lines', () => {
  const node = (id: string, status: string | null, extra: Record<string, unknown> = {}) => ({
    id, kind: 'task', title: id, state: null, x: 0, y: 0, movable: true, structureEditable: true,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: id, assignee: null },
    nodeRun: status === null ? null : { status, openedAt: null, finishedAt: null, resultDocId: null, ...extra },
  })
  const graph = {
    flowId: F,
    nodes: [node('a', 'done'), node('b', 'open'), node('c', 'pending'), node('d', 'pending', { integrationStatus: 'pending' }), node('e', null)],
    edges: [
      { id: 'ab', source: 'a', target: 'b', edgeClass: 'execution', editable: true },
      { id: 'bc', source: 'b', target: 'c', edgeClass: 'execution', editable: true },
      { id: 'cd', source: 'c', target: 'd', edgeClass: 'execution', editable: true },
      { id: 'ce', source: 'c', target: 'e', edgeClass: 'execution', editable: true },
    ],
  } as unknown as FlowGraph

  it('running / paused / stopping lock; idle does not', () => {
    for (const status of ['running', 'paused', 'stopping']) expect(isRunLocked({ status })).toBe(true)
    expect(isRunLocked({ status: 'idle' })).toBe(false)
    expect(isRunLocked(null)).toBe(false)
  })

  it('deleting a discarded card waits for a stopping run and an unread status, not for a running or paused run', () => {
    const lockIn = (status: string, known = true) => {
      const run = { runId: 'r', status, openNodeKeys: [] } as FlowRunInfo
      return discardDeleteLock(flowRunMarks(graph, run, known).lock, graph, run)
    }
    expect(['idle', 'running', 'paused', 'stopping'].map((status) => lockIn(status))).toEqual([null, null, null, 'run'])
    expect(lockIn('idle', false)).toBe('unknown')
  })

  it('done / open / review nodes are protected; the run read adds what the Canvas read lacks', () => {
    const marks = flowRunMarks(graph, { runId: 'r', status: 'idle', openNodeKeys: [], nodeRuns: [{ nodeKey: 'e', status: 'review' }] })
    expect([...marks.protectedNodeIds].sort()).toEqual(['a', 'b', 'e'])
    expect(marks.lock).toBeNull()
  })

  it('lines into protected nodes are never removable; lines into working nodes run', () => {
    const marks = flowRunMarks(graph, null)
    const edges = Object.fromEntries(toVueFlowEdges(graph, new Map(), null, marks).map((edge) => [edge.id, edge.data]))
    expect(edges.ab).toMatchObject({ protected: true, deletable: false, running: true })
    expect(edges.bc).toMatchObject({ deletable: true })
    expect(edges.bc.protected).toBeUndefined()
    expect(edges.cd).toMatchObject({ running: true, deletable: true })
    expect(edges.ce.running).toBeUndefined()
  })

  it('a locked run makes no line removable', () => {
    const marks = flowRunMarks(graph, { runId: 'r', status: 'running', openNodeKeys: [] })
    const edges = toVueFlowEdges(graph, new Map(), null, marks)
    expect(edges.every((edge) => edge.data.deletable === false)).toBe(true)
  })
})

describe('flowRunLock a draft view keeps the cards\' integration and Hold', () => {
  const draftNode = (id: string, nodeRun: Record<string, unknown> | null = null) => ({
    id, kind: 'task', title: id, state: null, x: 0, y: 0, movable: true, structureEditable: true,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: id, assignee: null },
    nodeRun: nodeRun === null ? null : { status: 'pending', openedAt: null, finishedAt: null, resultDocId: null, ...nodeRun },
  })
  // A draft view: no node run on its nodes. `gn_a` is a node of the run, `gn_new` was added to the draft, `tmp_x` is not
  // saved yet.
  const draft = {
    flowId: F,
    viewMode: 'draft',
    nodes: [draftNode('gn_a'), draftNode('gn_new'), draftNode('tmp_x')],
    edges: [],
  } as unknown as FlowGraph
  const idle: FlowRunInfo = {
    runId: 'r',
    status: 'idle',
    idleReason: 'merge_conflict',
    openNodeKeys: [],
    nodeRuns: [
      { nodeKey: 'gn_a', status: 'done', integrationStatus: 'conflict', hold: true },
      { nodeKey: 'gn_gone', status: 'done', integrationStatus: 'failed', hold: true },
    ],
  }
  const dataOf = (graph: FlowGraph, run: FlowRunInfo | null) =>
    Object.fromEntries(toVueFlowNodes(graph, null, new Map(), { marks: flowRunMarks(graph, run) }).map((node) => [node.id, node.data]))

  it('a node of the run shows the run read\'s integration (the merge conflict button) and Hold', () => {
    expect(dataOf(draft, idle).gn_a).toMatchObject({ integration: 'conflict', hold: true })
  })

  it('a node added to the draft is no node of the run and shows neither', () => {
    const data = dataOf(draft, idle)
    expect(data.gn_new.integration).toBeUndefined()
    expect(data.gn_new.hold).toBeUndefined()
    expect(data.tmp_x.integration).toBeUndefined()
    expect([...flowRunMarks(draft, idle).nodeRuns.keys()]).toEqual(['gn_a'])
  })

  it('the run read wins over the Canvas node run; without it the Canvas node run shows', () => {
    const revision = { ...draft, viewMode: 'revision', nodes: [draftNode('gn_a', { integrationStatus: 'conflict', hold: true })] } as unknown as FlowGraph
    expect(dataOf(revision, null).gn_a).toMatchObject({ integration: 'conflict', hold: true })
    const settled: FlowRunInfo = { ...idle, nodeRuns: [{ nodeKey: 'gn_a', status: 'done', integrationStatus: 'integrated', hold: false }] }
    expect(dataOf(revision, settled).gn_a.integration).toBeUndefined()
    expect(dataOf(revision, settled).gn_a.hold).toBeUndefined()
  })

  it('a locked or unconfirmed run locks with no Graph; an unconfirmed one never reads as idle', () => {
    expect(flowRunMarks(null, { runId: 'r', status: 'running', openNodeKeys: [] }).lock).toBe('run')
    expect(flowRunMarks(draft, null, false).lock).toBe('unknown')
    expect(flowRunMarks(draft, { runId: 'r', status: 'paused', openNodeKeys: [] }, false).lock).toBe('run')
    expect(flowRunMarks(draft, { runId: 'r', status: 'idle', openNodeKeys: [] }, true).lock).toBeNull()
  })
})
