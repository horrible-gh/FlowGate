import { reactive } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { createFlowRunControl, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { toGraphError } from '@/features/project/flowGraphApi'
import {
  checkFlowRevisionAdoption,
  fetchCurrentFlowRun,
  resumeFlowRun,
  startFlowRun,
  stopFlowRun,
} from '@/features/project/flowRunApi'

describe('server request identity transport', () => {
  it.each([
    [{ headers: { 'x-request-id': 'header-1' } }, 'header-1'],
    [{ headers: { 'X-Request-ID': 'header-2' } }, 'header-2'],
    [{ headers: { get: (key: string) => (key === 'x-request-id' ? 'axios-id' : null) } }, 'axios-id'],
    [{ headers: { 'x-correlation-id': 'correlation-id' } }, 'correlation-id'],
    [{ data: { error: { request_id: 'envelope-id' } } }, 'envelope-id'],
    [{ data: { request_id: 'body-id' } }, 'body-id'],
    [{ headers: { 'x-canvas-client-id': 'tab-id' } }, null],
    [{ headers: { 'x-request-id': 'Bearer ***' } }, null],
    [{}, null],
  ])('takes the request ID from %j as %s', (response, expected) => {
    expect(toGraphError({ response }, 'fallback').serverRequestId).toBe(expected)
  })

  it('keeps the revision assessment status, code and request ID without double wrapping', async () => {
    apiFake.on('GET /api/v1/flows/f/runs/revision-adoption', apiFake.ok(
      { adoptable: false, error: { code: 'revision_no', message: 'private', status: 409 } },
      200,
      { 'x-request-id': 'assessment-id' },
    ))
    const e = await checkFlowRevisionAdoption('f')
    expect(e).toMatchObject({ status: 409, code: 'revision_no', serverRequestId: 'assessment-id' })
    expect(toGraphError(e, 'fallback')).toBe(e)
  })

  it('transports the API request ID from the real default server adapter into the failure', async () => {
    const clock = fakeClock()
    apiFake.on('POST /api/v1/flows/f/runs', apiFake.ok(
      { error: { code: 'new_code', message: 'private' } },
      503,
      { 'x-request-id': 'real-id' },
    ))
    apiFake.on('GET /api/v1/flows/f/runs/current', apiFake.ok({ run: null }))
    const source = createServerFlowGraphSource({
      loadFlowCanvas: vi.fn(),
      saveFlowCanvasLayout: vi.fn(),
      loadFlowRun: fetchCurrentFlowRun,
      startFlowRun,
      stopFlowRun,
      resumeFlowRun,
    })
    const states = reactive<Record<string, FlowRunState>>({})
    const ctl = createFlowRunControl({ source, projectId: () => 'p', isOpen: () => true, prepare: () => true, refresh: () => {} }, states)
    expect(await ctl.run('f', 'all')).toBe(false)
    await settle()
    expect(states.f.error).toMatchObject({ status: 503, code: 'new_code', serverRequestId: 'real-id', action: 'start', mode: 'all', targetRunId: null })
    // The 503 started the connection recovery; let it finish so the next test starts connected.
    await restoreConnection(clock)
  })
})
