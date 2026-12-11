import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import * as ops from '@/features/flowAttachments/operations'
import { pagehideDeleteUrl } from '@/features/flowAttachments/pagehide'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { announceAuthSessionEnded } from '@shared/authSessionSignal'
import { apiBaseUrl } from '@testkit/browser/apiBaseUrl'
import { apiFake } from '@testkit/network/apiFake'
import { fetchCapture, type FetchCapture } from '@testkit/network/fetchCapture'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { attachmentServer, attachmentsPath, flowFile, type AttachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { DELETE_ROUTE, archiveWatchFake, deleteLog, endSession, startSession } from '@testkit/seed/features/flowAttachments/operationsFixtures'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const LIST_ROUTE = 'GET /api/v1/flows/:flow/attachments'
const scopeA = { projectId: 'p', flowId: 'flow /한글' }
const scopeB = { projectId: 'q', flowId: 'B' }
const file = (key: string) => flowFile(key, { filename: key, display_name: key, doc_id: 'd', content_sha256: 'hash +/&=' })
const hide = () => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }))
const show = (persisted = true) => window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted }))
const signIn = (accessToken = 'initial-token') => signedIn({ accessToken })

let clock: FakeClock
let capture: FetchCapture
let server: AttachmentServer
let archive: ReturnType<typeof archiveWatchFake>
const start = () => ops.startFlowAttachmentOperations({ subscribe: archive.subscribe, readArchived: archive.readArchived })

beforeEach(() => {
  clock = fakeClock()
  startSession()
  apiBaseUrl('/flowgate')
  capture = fetchCapture()
  server = attachmentServer([file('a'), file('b')])
  archive = archiveWatchFake()
  start()
})
afterEach(endSession)

describe('deletes on page hide', () => {
  it('drains every group and Flow at once, using the current token and the snapshot hash and sending no body', async () => {
    signIn()
    const wait = apiFake.hold()
    apiFake.on(DELETE_ROUTE, wait.reply)
    ops.stageDelete(scopeA, [file('a /한글'), file('b')])
    ops.stageDelete(scopeB, [file('c')])
    signIn('refreshed-token')
    hide()
    // Before any request is answered.
    expect(capture.calls).toHaveLength(3)
    expect(ops.pendingFiles(scopeA)).toEqual([])
    expect(ops.getFlowState(scopeA).deleting.size).toBe(2)
    const [first] = capture.calls
    expect(first!.url).toBe(`${window.location.origin}/flowgate/api/v1/flows/flow%20%2F%ED%95%9C%EA%B8%80/attachments/a%20%2F%ED%95%9C%EA%B8%80?expected_sha256=hash%20%2B%2F%26%3D`)
    expect(first!.init).toEqual({ method: 'DELETE', keepalive: true, headers: { Authorization: 'Bearer refreshed-token' } })
    expect(first!.init).not.toHaveProperty('body')
    hide()
    await clock.advance(6000)
    await settle()
    expect(capture.calls).toHaveLength(3)
    // Every delete request came from the page hide; the delete queue sent none of its own.
    expect(deleteLog()).toHaveLength(3)
    wait.release(apiFake.ok({}))
    await settle()
    expect(ops.getFlowState(scopeA).deleting.size).toBe(0)
  })

  it.each(['/flowgate///', 'https://api.example.test//flowgate//'])('normalizes the configured base %s', (base) => {
    apiBaseUrl(base)
    const url = new URL(pagehideDeleteUrl('f', flowFile('x')))
    expect(url.origin).toBe(base.startsWith('https') ? 'https://api.example.test' : window.location.origin)
    expect(url.pathname).toBe('/flowgate/api/v1/flows/f/attachments/x')
    expect(url.searchParams.get('expected_sha256')).toBe(flowFile('x').content_sha256)
  })

  it('does not send again a group the timer owns or the files of it that are still waiting', async () => {
    signIn()
    const wait = apiFake.hold()
    apiFake.on(DELETE_ROUTE, wait.reply, apiFake.ok({}))
    ops.stageDelete(scopeA, [file('a'), file('b')])
    await clock.advance(UNDO_MS)
    await settle()
    expect(deleteLog()).toHaveLength(1)
    hide()
    expect(capture.calls).toHaveLength(0)
    wait.release(apiFake.ok({}))
    await settle()
    expect(deleteLog()).toHaveLength(2)
  })

  it('claims the group only once when the page hides at the edge of the undo time', async () => {
    signIn()
    ops.stageDelete(scopeA, [file('a')])
    await clock.advance(UNDO_MS - 1)
    hide()
    await clock.advance(1)
    await settle()
    expect(capture.calls).toHaveLength(1)
    expect(deleteLog()).toHaveLength(1)
  })

  it.each(['no token', 'logout', 'logout flag', 'different user', 'no user', 'read only'])('does not send when %s', (reason) => {
    if (reason !== 'no token') signIn()
    ops.stageDelete(scopeA, [file('a')])
    if (reason === 'logout flag') sessionStorage.setItem('fg_logout_in_progress', '1')
    if (reason === 'logout') {
      announceAuthSessionEnded()
      ops.stageDelete(scopeA, [file('after-logout')])
    }
    if (reason === 'different user') startSession('lee')
    if (reason === 'no user') setCurrentUser(null)
    if (reason === 'read only') ops.setReadOnly(scopeA, true)
    hide()
    expect(capture.calls).toHaveLength(0)
    expect(ops.pendingFiles(scopeA)).toEqual([])
  })

  it('leaves a file that was taken back out of the page hide snapshot', () => {
    signIn()
    ops.stageDelete(scopeA, [file('a'), file('b')])
    ops.undoItem(scopeA, 'a')
    hide()
    expect(capture.calls).toHaveLength(1)
    expect(capture.calls[0]!.url).toContain('/attachments/b?')
  })
})

describe('coming back from the back-forward cache', () => {
  it('reads the list and the permission again without scheduling a group that was already sent', async () => {
    signIn()
    const wait = apiFake.hold()
    apiFake.on(DELETE_ROUTE, wait.reply)
    ops.stageDelete(scopeA, [file('a')])
    hide()
    show()
    expect(archive.readArchived).toHaveBeenCalledWith(scopeA.flowId)
    // The list request reaches the network a few promise turns after the restore: the API client's request interceptors run first.
    await settle()
    expect(server.list.requests.map((request) => request.path)).toContain(attachmentsPath(scopeA.flowId))
    wait.release(apiFake.ok({}))
    await settle()
    expect(ops.getFlowState(scopeA).files.map((entry) => entry.key)).toEqual(['b'])
    const revision = ops.getFlowState(scopeA).revision
    hide()
    show()
    await clock.advance(6000)
    await settle()
    expect(capture.calls).toHaveLength(1)
    expect(deleteLog()).toHaveLength(1)
    expect(ops.getFlowState(scopeA).revision).toBe(revision)
    expect(ops.pendingFiles(scopeA)).toEqual([])
  })

  it('applies a read-only permission on restore even after the queue has drained', async () => {
    signIn()
    ops.stageDelete(scopeA, [file('a')])
    hide()
    await settle()
    archive.readArchived.mockResolvedValue(true)
    show()
    await settle()
    expect(ops.getFlowState(scopeA).readOnly).toBe(true)
  })

  it('does not let a late list answer after restore bring back a row that was deleted', async () => {
    signIn()
    attachmentServer([file('a')])
    await ops.refresh(scopeA)
    const deletion = apiFake.hold()
    apiFake.on(DELETE_ROUTE, deletion.reply)
    const listing = apiFake.hold()
    apiFake.on(LIST_ROUTE, listing.reply)
    const state = ops.getFlowState(scopeA)
    ops.stageDelete(scopeA, [file('a')])
    hide()
    show()
    deletion.release(apiFake.ok({}))
    await settle()
    listing.release(apiFake.ok({ attachments: [file('a')] }))
    await settle()
    expect(state.files).toEqual([])
    expect(state.loading).toBe(false)
  })

  it('installs once, removes its listeners, and never sends on a visibility change', async () => {
    signIn()
    const dispose = start()
    start()
    ops.stageDelete(scopeA, [file('a')])
    window.dispatchEvent(new Event('visibilitychange'))
    show(false)
    await settle()
    expect(capture.calls).toHaveLength(0)
    expect(server.list.requests).toHaveLength(0)
    hide()
    await settle()
    expect(capture.calls).toHaveLength(1)
    dispose()
    start()
    dispose()
    ops.stageDelete(scopeA, [file('b')])
    hide()
    show()
    await settle()
    expect(capture.calls).toHaveLength(1)
    expect(server.list.requests).toHaveLength(0)
  })
})

describe('answers to a delete sent on page hide', () => {
  it.each([401, 403, 404, 409])('keeps the failure and puts the row back for HTTP %s', async (status) => {
    signIn()
    attachmentServer([file('a')])
    await ops.refresh(scopeA)
    apiFake.on(DELETE_ROUTE, httpError(status, { error: { message: `error-${status}` } }))
    const state = ops.getFlowState(scopeA)
    ops.stageDelete(scopeA, [file('a')])
    hide()
    await settle()
    expect(state.errors).toMatchObject([{ kind: 'delete', text: `error-${status}` }])
    expect(state.files).toHaveLength(1)
    expect(state.deleting.size).toBe(0)
    show()
    await settle()
    expect(capture.calls).toHaveLength(1)
    expect(state.errors).toMatchObject([{ kind: 'delete', text: `error-${status}` }])
  })

  it.each(['reject', 'throw'])('records a transport %s without stopping the other immediate requests', async (mode) => {
    signIn()
    if (mode === 'throw') capture.throwOnce(new Error('offline'))
    else apiFake.on(DELETE_ROUTE, networkError(), apiFake.ok({}))
    ops.stageDelete(scopeA, [file('a'), file('b')])
    hide()
    expect(capture.calls).toHaveLength(2)
    await settle()
    expect(ops.getFlowState(scopeA).errors).toMatchObject([{ kind: 'delete', text: null, targets: ['a'] }])
    expect(ops.getFlowState(scopeA).deleting.size).toBe(0)
  })

  it('puts back the failed file from its snapshot even when the cached list does not have it', async () => {
    signIn()
    apiFake.on(DELETE_ROUTE, networkError())
    ops.stageDelete(scopeA, [file('a')])
    hide()
    await settle()
    expect(ops.getFlowState(scopeA).files.map((entry) => entry.key)).toEqual(['a'])
  })

  it('ignores the results of an old session after sign-out', async () => {
    signIn()
    attachmentServer([file('a')])
    await ops.refresh(scopeA)
    const wait = apiFake.hold()
    apiFake.on(DELETE_ROUTE, wait.reply)
    const old = ops.getFlowState(scopeA)
    ops.stageDelete(scopeA, [file('a')])
    hide()
    announceAuthSessionEnded()
    await ops.refresh(scopeA)
    const fresh = ops.getFlowState(scopeA)
    wait.release(apiFake.ok({}))
    await settle()
    expect(fresh.files).toHaveLength(1)
    expect(old.files).toHaveLength(1)
  })
})
