import { describe, expect, it } from 'vitest'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'

const node = (key: string, nodeRun: unknown) => ({
  node_key: key, identity_source: 'graph_node', origin: 'graph_revision', kind: 'task', doc_type: 'TR', title: key, state: 'in_progress',
  position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: false },
  document: null, slot: null, graph_node: { node_type: 'document', label: key, palette_item_id: null, assignee: null, root_bound: false },
  node_run: nodeRun,
})

describe('toFlowCanvas — node_run', () => {
  it('keeps status / opened_at / finished_at / result_doc_id / dispatch error in camelCase', () => {
    const canvas = toFlowCanvas({
      flow_id: 'f',
      ownership: { state: 'graph' },
      nodes: [node('a', { status: 'completed', opened_at: '2026-10-09T01:00:00Z', finished_at: '2026-10-09T02:00:00Z', result_doc_id: 'f.0004-TR', dispatch: { error_code: 'graph_worktree_unavailable' }, attempt: 2 })],
      run: { run_id: 'r1', status: 'running' },
      edges: [],
    })
    expect(canvas.nodes[0].nodeRun).toEqual({ status: 'completed', openedAt: '2026-10-09T01:00:00Z', finishedAt: '2026-10-09T02:00:00Z', resultDocId: 'f.0004-TR', dispatchErrorCode: 'graph_worktree_unavailable' })
    // The top-level run supplies the Canvas with its current run identity.
    expect(canvas.run).toEqual({ runId: 'r1', status: 'running', revisionNo: null })
  })

  it('reads missing / malformed values as null and leaves the field out without a run', () => {
    const canvas = toFlowCanvas({
      flow_id: 'f',
      ownership: { state: 'graph' },
      nodes: [node('a', { status: 7, opened_at: null }), node('b', null), node('c', 'oops')],
      edges: [],
    })
    expect(canvas.nodes[0].nodeRun).toEqual({ status: null, openedAt: null, finishedAt: null, resultDocId: null, dispatchErrorCode: null })
    expect(canvas.nodes[1]).not.toHaveProperty('nodeRun')
    expect(canvas.nodes[2]).not.toHaveProperty('nodeRun')
  })
})
