import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'
import {
  CANVAS_CARD_STEP_COALESCE_MS,
  CANVAS_CARD_STEP_EVENTS,
  CANVAS_REFRESH_EVENTS,
  subscribeFlowCanvasChanges,
} from '@/features/project/flowCanvasEvents'
import { toFlowRun } from '@/features/project/flowRunApi'
import { useProjectStore } from '@/features/project'

const F = 'flowgate.v02.0056'
const T = `${F}.0004-T`
const TR = `${F}.0005-TR`

const RUN = {
  run_id: 'run_s1',
  flow_id: F,
  revision_no: 3,
  status: 'stopped',
  open_node_keys: [],
  last_event_seq: 9,
  pending_propagation_count: 2,
  pending_node_keys: ['gn_a', 'gn_b'],
  node_runs: [
    { node_key: 'gn_a', status: 'done', result_doc_id: `${F}.0002-NR`, awaiting_approval: false, stage: 'result' },
    { node_key: 'gn_t', status: 'review', result_doc_id: TR, awaiting_approval: true, stage: 'result', instruction_doc_id: T },
    { node_key: 'gn_w', status: 'open', result_doc_id: null, awaiting_approval: false, stage: 'instruction' },
  ],
}

const docFrame = (type: string, groupId: string, docId: string | null = null) => ({
  event_type: type,
  payload: {},
  project: 'flowgate',
  group_id: groupId,
  doc_id: docId,
})

describe('the run fields for pending propagation, approval wait and step', () => {
  it('the pending propagation and each node approval wait and step, camelCase', () => {
    const run = toFlowRun(RUN)!
    expect(run.pendingPropagationCount).toBe(2)
    expect(run.pendingNodeKeys).toEqual(['gn_a', 'gn_b'])
    expect(run.nodeRuns).toEqual([
      { nodeKey: 'gn_a', status: 'done', resultDocId: `${F}.0002-NR`, awaitingApproval: false, stage: 'result' },
      { nodeKey: 'gn_t', status: 'review', resultDocId: TR, awaitingApproval: true, stage: 'result' },
      { nodeKey: 'gn_w', status: 'open', resultDocId: null, awaitingApproval: false, stage: 'instruction' },
    ])
  })

  it('a run without them has none pending and leaves the node fields out', () => {
    const run = toFlowRun({ run_id: 'r', status: 'running', node_runs: [{ node_key: 'gn_a', status: 'open' }] })!
    expect(run.pendingPropagationCount).toBe(0)
    expect(run.pendingNodeKeys).toEqual([])
    expect(run.nodeRuns).toEqual([{ nodeKey: 'gn_a', status: 'open', resultDocId: null }])
    expect(toFlowRun({ ...RUN, pending_propagation_count: -3 })!.pendingPropagationCount).toBe(0)
  })

  it('the Canvas node run carries awaiting approval, stage and instruction doc when sent', () => {
    const canvas = toFlowCanvas({
      flow_id: F,
      ownership: { state: 'graph' },
      nodes: [
        { node_key: 'gn_t', kind: 'task', node_run: { status: 'review', opened_at: null, finished_at: null, result_doc_id: TR, awaiting_approval: true, stage: 'result', instruction_doc_id: T } },
        { node_key: 'gn_old', kind: 'task', node_run: { status: 'open', opened_at: null, finished_at: null, result_doc_id: null } },
      ],
      edges: [],
    })
    expect(canvas.nodes[0].nodeRun).toEqual({ dispatchErrorCode: null, status: 'review', openedAt: null, finishedAt: null, resultDocId: TR, awaitingApproval: true, stage: 'result', instructionDocId: T })
    expect(canvas.nodes[1].nodeRun).toEqual({ dispatchErrorCode: null, status: 'open', openedAt: null, finishedAt: null, resultDocId: null })
  })
})

describe('the flow run has no general-card approval request', () => {
  it('the API and project store do not expose approval', async () => {
    expect(await import('@/features/project/flowRunApi')).not.toHaveProperty('approveFlowRunNode')
    expect(useProjectStore(createPinia())).not.toHaveProperty('approveFlowRunNode')
    await settle()
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toEqual([])
  })
})

describe('card step frames read the flow canvas again once per burst', () => {
  let clock: FakeClock
  let eventSource: EventSourceFake

  beforeEach(() => {
    clock = fakeClock()
    eventSource = eventSourceFake()
    sessionStorage.setItem('fg_access_token', 'jwt-1')
  })

  it('the step events are their own list; the Canvas refresh list is unchanged', () => {
    expect(CANVAS_CARD_STEP_EVENTS).toEqual(['document_explorer_refresh', 'doc_review_status_changed', 'ai_invoke_started', 'ai_invoke_finished'])
    expect(CANVAS_REFRESH_EVENTS).toEqual(['graph_canvas_changed', 'flow_ownership_changed', 'graph_run_status_changed', 'graph_node_state_changed'])
  })

  it('a burst of a Flow’s step frames is one change of that Flow after the window; another Flow’s is its own', async () => {
    const changed: string[] = []
    const stop = subscribeFlowCanvasChanges('flowgate', { changed: (flowId) => changed.push(flowId), resync: () => {} })
    const es = eventSource.connections[0]
    es.open()
    es.emit(docFrame('document_explorer_refresh', F, T), { event: 'document_explorer_refresh' })
    es.emit(docFrame('doc_review_status_changed', F, T), { event: 'doc_review_status_changed' })
    es.emit(docFrame('ai_invoke_started', F, TR), { event: 'ai_invoke_started' })
    es.emit(docFrame('ai_invoke_finished', 'flowgate.v02.0057'), { event: 'ai_invoke_finished' })
    expect(changed).toEqual([])
    await clock.advance(CANVAS_CARD_STEP_COALESCE_MS)
    await settle()
    expect(changed.sort()).toEqual([F, 'flowgate.v02.0057'])
    // A run event is told at once, as before.
    es.emit(docFrame('graph_run_status_changed', F), { event: 'graph_run_status_changed' })
    expect(changed.filter((flowId) => flowId === F)).toHaveLength(2)
    stop()
  })

  it('unsubscribing drops a waiting step change', async () => {
    const changed: string[] = []
    const stop = subscribeFlowCanvasChanges('flowgate', { changed: (flowId) => changed.push(flowId), resync: () => {} })
    const es = eventSource.connections[0]
    es.open()
    es.emit(docFrame('ai_invoke_finished', F), { event: 'ai_invoke_finished' })
    stop()
    await clock.advance(CANVAS_CARD_STEP_COALESCE_MS * 2)
    await settle()
    expect(changed).toEqual([])
  })
})
