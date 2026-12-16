import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { logout } from '@/core/auth/logout'
import * as ops from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { getRequest } from '@shared/api'
import { AUTH_SESSION_ENDED_EVENT, announceAuthSessionEnded } from '@shared/authSessionSignal'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { unauthorized } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { DELETE_ROUTE, deleteLog, endSession, flowA, startSession } from '@testkit/seed/features/flowAttachments/operationsFixtures'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const LIST_ROUTE = 'GET /api/v1/flows/:flow/attachments'

beforeEach(() => {
  startSession()
})
afterEach(endSession)

const afterUndoTime = async (clock: FakeClock) => {
  await clock.advance(UNDO_MS)
  await settle()
}

describe('session end', () => {
  it('drops unsent deletes and moves the generation when the session-end signal arrives', async () => {
    const clock = fakeClock()
    attachmentServer()
    ops.startFlowAttachmentOperations()
    ops.stageDelete(flowA, [flowFile('a')])
    const before = ops.sessionGeneration()
    const stateBefore = ops.getFlowState(flowA)
    announceAuthSessionEnded()
    expect(ops.sessionGeneration()).toBe(before + 1)
    expect(ops.getFlowState(flowA)).not.toBe(stateBefore)
    expect(ops.pendingFiles(flowA)).toEqual([])
    await afterUndoTime(clock)
    expect(deleteLog()).toEqual([])
  })

  it('changes nothing when an answer arrives after the session ended', async () => {
    const clock = fakeClock()
    attachmentServer([flowFile('a'), flowFile('b')])
    ops.startFlowAttachmentOperations()
    await ops.refresh(flowA)
    const late = apiFake.hold()
    apiFake.on(DELETE_ROUTE, late.reply, apiFake.ok({}))
    ops.stageDelete(flowA, [flowFile('a'), flowFile('b')])
    await afterUndoTime(clock)
    const old = ops.getFlowState(flowA)
    window.dispatchEvent(new CustomEvent(AUTH_SESSION_ENDED_EVENT))
    late.release(apiFake.ok({}))
    await clock.advance(0)
    await settle()
    expect(deleteLog()).toHaveLength(1)
    expect(old.files.map((file) => file.key)).toEqual(['a', 'b'])
    expect(ops.getFlowState(flowA).files).toEqual([])
  })

  it('does not fill the new session with a list read that was answered late by the old one', async () => {
    attachmentServer()
    const read = apiFake.hold()
    apiFake.on(LIST_ROUTE, read.reply)
    ops.startFlowAttachmentOperations()
    const work = ops.refresh(flowA)
    announceAuthSessionEnded()
    read.release(apiFake.ok({ attachments: [flowFile('z')] }))
    await work
    expect(ops.getFlowState(flowA).files).toEqual([])
  })

  it('treats another person signing in as a new session', async () => {
    const clock = fakeClock()
    attachmentServer()
    ops.startFlowAttachmentOperations()
    ops.stageDelete(flowA, [flowFile('a')])
    startSession('lee')
    await nextTick()
    await afterUndoTime(clock)
    expect(deleteLog()).toEqual([])
  })

  it('stops the work before the server logout call when the person signs out', async () => {
    const clock = fakeClock()
    attachmentServer()
    locationFake()
    const order: string[] = []
    apiFake.on('POST /auth/logout', () => {
      order.push('server logout')
      return apiFake.ok({})
    })
    ops.startFlowAttachmentOperations()
    ops.stageDelete(flowA, [flowFile('a')])
    window.addEventListener(AUTH_SESSION_ENDED_EVENT, () => order.push('ended'), { once: true })
    await logout()
    expect(order).toEqual(['ended', 'server logout'])
    expect(ops.pendingFiles(flowA)).toEqual([])
    await afterUndoTime(clock)
    expect(deleteLog()).toEqual([])
  })

  it('sends the session-end signal when a refused token refresh clears the shared token', async () => {
    attachmentServer()
    locationFake('http://localhost/app/designer')
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1' })
    apiFake.on('GET /api/v1/items', unauthorized())
    apiFake.on('POST /auth/refresh', unauthorized('Refresh token revoked'))
    ops.startFlowAttachmentOperations()
    ops.stageDelete(flowA, [flowFile('a')])
    const before = ops.sessionGeneration()
    await expect(getRequest('/api/v1/items')).rejects.toMatchObject({ response: { status: 401 } })
    expect(ops.sessionGeneration()).toBe(before + 1)
    expect(ops.pendingFiles(flowA)).toEqual([])
  })

  it('sends the session-end signal when another tab signs out of a shared login', async () => {
    attachmentServer()
    signedIn({ accessToken: 'old-access', refreshToken: 'refresh-1', refreshStorage: 'local' })
    ops.startFlowAttachmentOperations()
    ops.stageDelete(flowA, [flowFile('a')])
    const before = ops.sessionGeneration()
    const otherTab = new BroadcastChannel('fg_auth')
    otherTab.postMessage({ type: 'logout' })
    await waitUntil(() => expect(ops.sessionGeneration()).toBe(before + 1))
    otherTab.close()
    expect(ops.pendingFiles(flowA)).toEqual([])
    expect(localStorage.getItem('fg_refresh_token')).toBeNull()
  })

  it('installs nothing on import, starts once and removes its listener on dispose', () => {
    const generation = ops.sessionGeneration()
    announceAuthSessionEnded()
    expect(ops.sessionGeneration()).toBe(generation)
    const dispose = ops.startFlowAttachmentOperations()
    ops.startFlowAttachmentOperations()
    announceAuthSessionEnded()
    expect(ops.sessionGeneration()).toBe(generation + 1)
    dispose()
    const afterDispose = ops.sessionGeneration()
    announceAuthSessionEnded()
    expect(ops.sessionGeneration()).toBe(afterDispose)
  })
})
