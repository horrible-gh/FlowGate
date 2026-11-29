import { flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { createConversationSession, type ConversationSession } from '@/features/conversation/conversationSession'
import { runBelongsToChat } from '@/features/conversation/runAssessment'
import { runLookupFailure, runMembershipFailure } from '@/features/conversation/runRestoreDiagnostics'
import type { AiRunState } from '@/features/conversation/types'
import { createFakeSource, turn } from './fakeConversationSource'

const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
const scope = { projectId: 'p', groupId: 'p.m.0001' }
const normal: AiRunState = { runId: 'r1', docRef: A, groupId: scope.groupId,
  status: 'finished', endReason: 'exited', outcome: 'complete', exitCode: 0 }
const sessions: ConversationSession[] = []
afterEach(() => { for (const session of sessions.splice(0)) session.dispose(); vi.restoreAllMocks() })

async function fixture() {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const { source, data } = createFakeSource({ chats: [{ id: A, title: 'A', updatedAt: null }] })
  const session = createConversationSession({ source })
  sessions.push(session)
  await session.setScope(scope)
  await flushPromises()
  source.listRuns.mockResolvedValue({ items: [{ runId: 'r1', docRef: A }], total: 1, hasMore: false })
  warn.mockClear()
  return { session, source, data, warn }
}

const mismatches: Array<[Partial<AiRunState>, string[]]> = [
  [{ docRef: B }, ['docRef']], [{ docRef: null }, ['docRef']],
  [{ runId: 'foreign' }, ['runId']], [{ actionScope: 'new' }, ['actionScope']],
  [{ groupId: 'p.m.9999' }, ['groupId']],
  [{ runId: 'foreign', docRef: B, actionScope: 'new', groupId: 'p.m.9999' }, ['runId', 'docRef', 'actionScope', 'groupId']],
]

describe('F107-17 restoration diagnostics', () => {
  it.each([false, true])('restores completed exact-CH detail without scope (saved body=%s)', async (savedBody) => {
    const { session, source, data, warn } = await fixture()
    source.fetchRun.mockResolvedValue(normal)
    if (savedBody) data.turns[A] = [turn(1, 'ai', 'saved answer', null, { sourceRunId: 'r1' })]
    await session.selectChat(A)
    expect(source.fetchRun).toHaveBeenCalledWith('r1')
    expect(session.state.activities.filter(a => a.kind === 'status').map(a => a.code)).toEqual(savedBody ? [] : ['run_no_reply'])
    if (savedBody) expect(session.state.turns[0]?.body).toBe('saved answer')
    expect(warn).not.toHaveBeenCalled()
    expect(source.startChatRun).not.toHaveBeenCalled()
  })

  it.each(mismatches)('rejects and identifies mismatched detail %j', async (wrong, fields) => {
    const { session, source, warn } = await fixture()
    source.fetchRun.mockResolvedValue({ ...normal, ...wrong })
    await session.selectChat(A)
    expect(warn.mock.calls.filter(([message]) => message === '[conversation] run history restore failures')).toHaveLength(1)
    expect(warn).toHaveBeenCalledWith('[conversation] run history restore failures', {
      chatId: A, failures: [{ runId: 'r1', reason: 'membership_mismatch', fields }],
    })
    expect(session.state.activities.some(a => a.kind === 'status' && a.code === 'run_no_reply')).toBe(false)
    expect(session.state.runId).toBeNull()
  })

  it.each([403, 404, null])('classifies lookup status %s separately and recovers', async (status) => {
    const { session, source, warn } = await fixture()
    source.fetchRun.mockRejectedValue(new ConversationRequestError('secret response body', status, 'secret-code'))
    await session.selectChat(A)
    expect(warn.mock.calls.filter(([message]) => message === '[conversation] run history restore failures')).toHaveLength(1)
    expect(warn).toHaveBeenCalledWith('[conversation] run history restore failures', { chatId: A, failures: [
      status == null ? { runId: 'r1', reason: 'request_error', kind: 'no_response' } : { runId: 'r1', reason: 'http_error', status },
    ] })
    expect(JSON.stringify(warn.mock.calls)).not.toContain('secret')
    expect(session.state.activities.some(a => a.kind === 'status' && a.code === 'run_no_reply')).toBe(false)
    warn.mockClear()
    source.fetchRun.mockResolvedValue(normal)
    await session.catchUp()
    expect(warn).not.toHaveBeenCalled()
    expect(session.state.activities.some(a => a.kind === 'status' && a.code === 'run_no_reply')).toBe(true)
  })

  it('does not log a stale detail exception after leaving the chat', async () => {
    const { session, source, warn } = await fixture()
    let reject!: (error: Error) => void
    source.fetchRun.mockImplementation(() => new Promise<AiRunState>((_resolve, fail) => { reject = fail }))
    const pending = session.selectChat(A)
    await flushPromises()
    session.dispose()
    reject(new Error('secret stale failure'))
    await pending
    expect(warn).not.toHaveBeenCalled()
  })

  it('keeps diagnostic fields consistent with the existing membership boundary', () => {
    for (const [wrong, fields] of mismatches) {
      expect(runBelongsToChat({ ...normal, ...wrong }, 'r1', A)).toBe(false)
      expect(runMembershipFailure({ ...normal, ...wrong }, 'r1', A)).toEqual({ runId: 'r1', reason: 'membership_mismatch', fields })
    }
    const running: AiRunState = { ...normal, status: 'running', docRef: null }
    expect(runBelongsToChat(running, 'r1', A, A)).toBe(true)
    expect(runMembershipFailure(running, 'r1', A, A)).toMatchObject({ fields: [] })
    expect(runBelongsToChat({ ...normal, docRef: null }, 'r1', A, A)).toBe(false)
    expect(runMembershipFailure({ ...normal, docRef: null }, 'r1', A, A)).toMatchObject({ fields: ['docRef'] })
    expect(runBelongsToChat(normal, 'r1', A)).toBe(true)
    expect(runMembershipFailure(normal, 'r1', A)).toMatchObject({ fields: [] })
  })

  it.each([
    [new TypeError('secret URL'), 'type_error'], [new Error('secret body'), 'error'],
    [{ message: 'secret', response: { headers: { Authorization: 'secret' } } }, 'unknown'],
  ])('uses fixed exception categories without copying exception data', (error, kind) => {
    expect(runLookupFailure('r1', error)).toEqual({ runId: 'r1', reason: 'request_error', kind })
  })
})
