import { beforeEach, describe, expect, it } from 'vitest'
import { fetchRun, fetchRunDetails } from '@/features/conversation/api'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import { dismissForbidden, useForbidden } from '@shared/permissions/forbidden'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { notFound, serverError } from '@testkit/network/httpErrors'
import { openRecoveryChat } from '@testkit/seed/features/conversation/recoveryScenario'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, RECOVERY_SCOPE } from '@testkit/seed/features/conversation/recoverySession'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const BATCH = 'GET /api/v1/ai-invoke/runs/details'
const SINGLE = 'GET /api/v1/ai-invoke/:run'
const RESTORE_FAILURES = '[conversation] run history restore failures'

/** The server's detail of a finished run of chat A. */
const detail = (runId: string, changed: Record<string, unknown> = {}) => ({
  run_id: runId, doc_ref: RECOVERY_CHAT_A, action_scope: 'chat', group_id: RECOVERY_SCOPE.groupId,
  status: 'finished', end_reason: 'exited', outcome: 'complete', exit_code: 0, ...changed,
})
const item = (runId: string, status = 200, body: unknown = detail(runId)) => ({ run_id: runId, status, body })
const batchOf = (...items: unknown[]): Reply => apiFake.ok({ ok: true, items })

// The query record keeps one value per name, so the repeated run_id is read from the address.
const askedIds = (request: RecordedRequest) => new URL(request.url).searchParams.getAll('run_id')
const singleId = (request: RecordedRequest) => request.path.split('/').at(-1)!

/** Chat A is open; then the server lists `runIds` for it. The details are read over HTTP. */
async function openWithRuns(runIds: string[]) {
  const warn = consoleCapture(['warn'])
  let listed: string[] = []
  const opened = await openRecoveryChat({}, {
    overrides: {
      fetchRun,
      fetchRunDetails,
      listRuns: async () => ({ items: listed.map((runId) => ({ runId, docRef: RECOVERY_CHAT_A })), total: listed.length, hasMore: false }),
    },
  })
  listed = runIds
  const single = apiFake.on(SINGLE, (request) => apiFake.ok(detail(singleId(request))))
  const failures = () => warn.entries.filter((entry) => entry.args[0] === RESTORE_FAILURES).map((entry) => entry.args[1])
  return { ...opened, single, failures, singles: () => single.requests.map(singleId) }
}

const resultsOf = (session: ConversationSession) =>
  session.state.activities.flatMap((activity) => (activity.kind === 'status' && activity.runResult ? [activity.runResult] : []))
/** The runs whose end is on the timeline. */
const endedRuns = (session: ConversationSession) => [...new Set(resultsOf(session).map((run) => run.runId))].sort()

beforeEach(() => {
  dismissForbidden()
})

describe('the details of past runs are read in batches', () => {
  it('restores thirty runs with two batch requests and no single one', async () => {
    const runIds = Array.from({ length: 30 }, (_, index) => `r${index + 1}`)
    const { session, singles, failures } = await openWithRuns(runIds)
    const batch = apiFake.on(BATCH, (request) => batchOf(...askedIds(request).map((runId) => item(runId))))
    await session.selectChat(RECOVERY_CHAT_A)
    expect(batch.requests.map(askedIds)).toEqual([runIds.slice(0, 20), runIds.slice(20)])
    expect(singles()).toEqual([])
    expect(endedRuns(session)).toEqual([...runIds].sort())
    expect(failures()).toEqual([])
  })

  it.each([
    ['404', notFound()],
    ['500', serverError()],
  ])('asks every run of a batch singly when the batch answers %s', async (_status, reply) => {
    const { session, singles, failures } = await openWithRuns(['r1', 'r2', 'r3'])
    const batch = apiFake.on(BATCH, reply)
    await session.selectChat(RECOVERY_CHAT_A)
    expect(batch.requests).toHaveLength(1)
    expect(singles()).toEqual(['r1', 'r2', 'r3'])
    expect(endedRuns(session)).toEqual(['r1', 'r2', 'r3'])
    expect(failures()).toEqual([])
  })

  it.each([
    ['is missing', []],
    ['is a 200 with an empty object', [item('r2', 200, {})]],
    ['carries the detail of another run', [item('r2', 200, detail('r9'))]],
    ['has a status the screen does not know', [item('r2', 200, detail('r2', { status: 'archived' }))]],
  ])('asks only the run whose item %s singly', async (_case, items) => {
    const { session, singles, failures } = await openWithRuns(['r1', 'r2', 'r3'])
    apiFake.on(BATCH, batchOf(item('r1'), ...items, item('r3')))
    await session.selectChat(RECOVERY_CHAT_A)
    expect(singles()).toEqual(['r2'])
    expect(endedRuns(session)).toEqual(['r1', 'r2', 'r3'])
    expect(failures()).toEqual([])
  })

  it('raises the no permission box for an item refused with 403 and keeps it as a 403 failure', async () => {
    const { session, singles, failures } = await openWithRuns(['r1', 'r2'])
    apiFake.on(BATCH, batchOf(item('r1'), item('r2', 403, { detail: 'project_access_denied' })))
    await session.selectChat(RECOVERY_CHAT_A)
    expect(useForbidden().event.value).toMatchObject({ path: '/api/v1/ai-invoke/r2', detail: 'project_access_denied' })
    expect(failures()).toEqual([{ chatId: RECOVERY_CHAT_A, failures: [{ runId: 'r2', reason: 'http_error', status: 403 }] }])
    expect(singles()).toEqual([])
    expect(endedRuns(session)).toEqual(['r1'])
  })

  it('asks an item that answered 503 singly', async () => {
    const { session, singles, failures } = await openWithRuns(['r1', 'r2'])
    apiFake.on(BATCH, batchOf(item('r1'), item('r2', 503, { detail: 'Service unavailable' })))
    await session.selectChat(RECOVERY_CHAT_A)
    expect(singles()).toEqual(['r2'])
    expect(endedRuns(session)).toEqual(['r1', 'r2'])
    expect(failures()).toEqual([])
  })
})

const REFUSED = item('r2', 500, { detail: 'Internal error' })

describe('a batch answer that comes late', () => {
  it('is not used after another chat was opened', async () => {
    const { session, singles, failures } = await openWithRuns(['r1', 'r2'])
    const held = apiFake.hold()
    const batch = apiFake.on(BATCH, held.reply)
    const restoring = session.selectChat(RECOVERY_CHAT_A)
    await waitUntil(() => batch.requests.length === 1)
    await session.selectChat(RECOVERY_CHAT_B)
    held.release(batchOf(item('r1'), REFUSED))
    await restoring
    await settle()
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_B)
    expect(endedRuns(session)).toEqual([])
    expect(singles()).toEqual([])
    expect(failures()).toEqual([])
  })

  it.each([
    ['its end', item('r2')],
    ['a refusal', REFUSED],
  ])('is not used for a run that became the current one when it brings %s', async (_case, late) => {
    fakeClock()
    const { session, data, failures } = await openWithRuns(['r1', 'r2'])
    apiFake.on(SINGLE, apiFake.ok(detail('r2', { status: 'running', end_reason: null, outcome: null, exit_code: null })))
    const held = apiFake.hold()
    const batch = apiFake.on(BATCH, held.reply)
    const restoring = session.selectChat(RECOVERY_CHAT_A)
    await waitUntil(() => batch.requests.length === 1)
    data.activeRun = 'r2'
    await session.recover({ run: true })
    await waitUntil(() => session.state.runId === 'r2')
    held.release(batchOf(item('r1'), late))
    await restoring
    await settle()
    expect(session.state.runId).toBe('r2')
    expect(endedRuns(session)).toEqual(['r1'])
    expect(failures()).toEqual([])
  })

  it.each([
    ['an older detail', item('r2', 200, detail('r2', { exit_code: 7 }))],
    ['an older refusal', REFUSED],
  ])('is not used for a run that became the current one and already ended when it brings %s', async (_case, late) => {
    fakeClock()
    const { session, data, failures } = await openWithRuns(['r1', 'r2'])
    const held = apiFake.hold()
    const batch = apiFake.on(BATCH, held.reply)
    const restoring = session.selectChat(RECOVERY_CHAT_A)
    await waitUntil(() => batch.requests.length === 1)
    data.activeRun = 'r2'
    await session.recover({ run: true })
    await waitUntil(() => { expect(endedRuns(session)).toEqual(['r2']) }) // its own read brought the end
    expect(session.state.runId).toBeNull()
    held.release(batchOf(item('r1'), late))
    await restoring
    await settle()
    expect(endedRuns(session)).toEqual(['r1', 'r2'])
    expect(resultsOf(session).find((run) => run.runId === 'r2')?.exitCode).toBe(0)
    expect(failures()).toEqual([])
  })
})
