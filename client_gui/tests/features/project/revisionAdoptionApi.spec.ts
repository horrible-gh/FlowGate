import { describe, expect, it } from 'vitest'
import { CANVAS_CLIENT_ID } from '@/features/project/flowCanvasApi'
import { checkFlowRevisionAdoption } from '@/features/project/flowRunApi'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

const ASSESSMENT = 'GET /api/v1/flows/:flow/runs/revision-adoption'

describe('revision adoption transport', () => {
  it('uses the read endpoint and canvas headers for an allowed assessment', async () => {
    apiFake.on(ASSESSMENT, apiFake.ok({ adoptable: true }))
    expect(await checkFlowRevisionAdoption('a/b')).toBeNull()
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/flows/a%2Fb/runs/revision-adoption'])
    expect(apiFake.requests[0]!.query).toEqual({})
    expect(apiFake.requests[0]!.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
  })

  it('keeps refusal code, params, status and message without treating it as a request failure', async () => {
    const error = { code: 'graph_revision_migration_blocked', params: { reason: 'active_attempts' }, status: 409, message: 'Blocked' }
    apiFake.on(ASSESSMENT, apiFake.ok({ adoptable: false, error }))
    expect(await checkFlowRevisionAdoption('f')).toMatchObject(error)
  })

  it('rejects unavailable and malformed assessments for the caller fallback', async () => {
    apiFake.on(ASSESSMENT, httpError(500), apiFake.ok({}))
    await expect(checkFlowRevisionAdoption('f')).rejects.toThrow()
    await expect(checkFlowRevisionAdoption('f')).rejects.toThrow()
  })
})
