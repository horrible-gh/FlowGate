// Graph run transport: the current run read, start, stop and resume requests, the run object
// they answer, a refusal's server code, the store loaders, and the run events as Canvas refresh
// signals. Every request carries this tab's canvas client id.
import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { CANVAS_CLIENT_ID } from '@/features/project/flowCanvasApi'
import { CANVAS_REFRESH_EVENTS } from '@/features/project/flowCanvasEvents'
import { FlowGraphApiError } from '@/features/project/flowGraphApi'
import { fetchCurrentFlowRun, resumeFlowRun, startFlowRun, stopFlowRun, toFlowRun } from '@/features/project/flowRunApi'
import { useProjectStore } from '@/features/project'

const F = 'flowgate.v02.0053'

const RUN = {
  run_id: 'run_a1',
  flow_id: F,
  revision_no: 2,
  status: 'running',
  started_at: '2026-10-11T13:00:00Z',
  started_by: 'u_lee',
  stopped_at: null,
  finished_at: null,
  open_node_keys: ['gn_b'],
  last_event_seq: 4,
  node_runs: [
    { node_key: 'gn_a', status: 'done', opened_at: null, finished_at: null, result_doc_id: `${F}.0002-T`, root_bound: true, dispatch: null },
    { node_key: 'gn_b', status: 'open', opened_at: null, finished_at: null, result_doc_id: null, root_bound: false, dispatch: { token_issued: true } },
  ],
}

function refusal(code: string, status = 409) {
  return httpError(status, { ok: false, error: { code, message: '실행 규칙이 아직 정해지지 않았습니다.', params: { flow_id: F } } })
}

describe('run reads', () => {
  it('reads the current run with its nodes, camelCase', async () => {
    const route = apiFake.on(`GET /api/v1/flows/${F}/runs/current`, apiFake.ok({ ok: true, run: RUN }))
    const run = await fetchCurrentFlowRun(F)
    await settle()
    expect(route.requests[0]!.query).toEqual({})
    expect(route.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(run).toEqual({
      runId: 'run_a1',
      flowId: F,
      revisionNo: 2,
      status: 'running',
      openNodeKeys: ['gn_b'],
      nodeRuns: [
        { nodeKey: 'gn_a', status: 'done', resultDocId: `${F}.0002-T` },
        { nodeKey: 'gn_b', status: 'open', resultDocId: null },
      ],
      lastEventSeq: 4,
      // none pending when the server sends none.
      pendingPropagationCount: 0,
      pendingNodeKeys: [],
      mode: null,
      idleReason: null,
      runningExecutionCount: 0,
      requestedExecutionCount: 0,
      executionLimit: null,
    })
  })

  it('answers null when the Flow has no running or stopped run', async () => {
    apiFake.on(`GET /api/v1/flows/${F}/runs/current`, apiFake.ok({ ok: true, run: null }))
    expect(await fetchCurrentFlowRun(F)).toBeNull()
    expect(toFlowRun({ status: 'running' })).toBeNull()
    expect(toFlowRun(null)).toBeNull()
  })
})

describe('run control', () => {
  it('starts the latest revision, stops and resumes a run', async () => {
    const start = apiFake.on(`POST /api/v1/flows/${F}/runs`, apiFake.ok({ ok: true, run: RUN }))
    const stop = apiFake.on('POST /api/v1/runs/run_a1/stop', apiFake.ok({ ok: true, run: { ...RUN, status: 'stopped', node_runs: undefined } }))
    const resume = apiFake.on('POST /api/v1/runs/run_a1/resume', apiFake.ok({ ok: true, run: { ...RUN, node_runs: undefined } }))

    expect((await startFlowRun(F)).status).toBe('running')
    const stopped = await stopFlowRun('run_a1')
    expect(stopped).toMatchObject({ runId: 'run_a1', status: 'stopped', nodeRuns: null })
    expect((await resumeFlowRun('run_a1')).status).toBe('running')

    await settle()
    expect(start.requests[0]!.body).toEqual({ revision_no: null, mode: 'full' })
    expect(start.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(stop.requests[0]!.body).toEqual({})
    expect(resume.requests[0]!.body).toEqual({})
    expect(apiFake.sequence()).toEqual([
      `POST /api/v1/flows/${F}/runs`,
      'POST /api/v1/runs/run_a1/stop',
      'POST /api/v1/runs/run_a1/resume',
    ])
  })

  it('a refusal rejects with the server code and its params', async () => {
    apiFake.on(`POST /api/v1/flows/${F}/runs`, refusal('run_policy_undecided'))
    const error = await startFlowRun(F).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(FlowGraphApiError)
    expect(error).toMatchObject({ code: 'run_policy_undecided', status: 409, params: { flow_id: F } })

    apiFake.on('POST /api/v1/runs/run_a1/stop', refusal('run_not_running'))
    expect(await stopFlowRun('run_a1').catch((e: unknown) => (e as FlowGraphApiError).code)).toBe('run_not_running')
  })

  it('an answer without a run is a failure, never a run', async () => {
    apiFake.on(`POST /api/v1/flows/${F}/runs`, apiFake.ok({ ok: true }))
    await expect(startFlowRun(F)).rejects.toBeInstanceOf(Error)
  })
})

describe('store loaders and events', () => {
  it('the project store runs the Flow through the same transport', async () => {
    setActivePinia(createPinia())
    const store = useProjectStore()
    apiFake.on(`GET /api/v1/flows/${F}/runs/current`, apiFake.ok({ ok: true, run: null }))
    apiFake.on(`POST /api/v1/flows/${F}/runs`, apiFake.ok({ ok: true, run: RUN }))
    apiFake.on('POST /api/v1/runs/run_a1/stop', apiFake.ok({ ok: true, run: RUN }))
    apiFake.on('POST /api/v1/runs/run_a1/resume', apiFake.ok({ ok: true, run: RUN }))
    expect(await store.loadFlowRun(F)).toBeNull()
    expect((await store.startFlowRun(F)).runId).toBe('run_a1')
    expect((await store.stopFlowRun('run_a1')).runId).toBe('run_a1')
    expect((await store.resumeFlowRun('run_a1')).runId).toBe('run_a1')
    await settle()
    expect(apiFake.requests.filter((r) => r.method === 'POST').map((r) => r.path)).toEqual([
      `/api/v1/flows/${F}/runs`,
      '/api/v1/runs/run_a1/stop',
      '/api/v1/runs/run_a1/resume',
    ])
  })

  it('a run status or node state change reads the Canvas again (the cards’ colour dots)', () => {
    expect(CANVAS_REFRESH_EVENTS).toEqual(['graph_canvas_changed', 'flow_ownership_changed', 'graph_run_status_changed', 'graph_node_state_changed'])
  })
})

it('preserves the Q wait reason from the run response and clears it after answering', () => {
  const raw = { ...RUN, node_runs: [{ node_key: 'gn_b', status: 'open', question: true,
    question_wait: [{ seq: 629, state: 'user_decision', code: 'user_decision_required', message: 'Choose access' }] }] }
  expect(toFlowRun(raw)!.nodeRuns![0].questionWait).toEqual([
    { seq: 629, state: 'user_decision', code: 'user_decision_required', message: 'Choose access' },
  ])
  expect(toFlowRun({ ...raw, node_runs: [{ ...raw.node_runs[0], question: false, question_wait: [] }] })!.nodeRuns![0].questionWait).toEqual([])
})

it('reads the questions a card AI asked from the run response, and leaves them out when not sent', () => {
  const node = { node_key: 'gn_b', status: 'open' }
  const raised = [{ item_id: 7, doc_id: 'p.m.1.0001-R', doc_type: 'R' }, { item_id: 'x', doc_id: 'p.m.1.0001-R' }, null]
  expect(toFlowRun({ ...RUN, node_runs: [{ ...node, raised_questions: raised }] })!.nodeRuns![0].raisedQuestions).toEqual([
    { itemId: 7, docId: 'p.m.1.0001-R', docType: 'R' },
  ])
  expect('raisedQuestions' in toFlowRun({ ...RUN, node_runs: [node] })!.nodeRuns![0]!).toBe(false)
})
