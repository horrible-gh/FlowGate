import { describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import type { AiRunState } from '@/features/conversation/types'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { COMPLETE_RUN, RUN_MISMATCHES } from '@testkit/seed/features/conversation/recoveryScenario'
import { RECOVERY_CHAT_A, recoveryCallsOf, openSession } from '@testkit/seed/features/conversation/recoverySession'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const RESTORE_FAILURES = '[conversation] run history restore failures'

/** What the run detail lookup does; a test changes it after the chat is open. */
interface Lookup {
  detail: AiRunState
  error: Error | null
  hold: Deferred<AiRunState> | null
}

/** Chat A is open and has no run listed; then the server starts listing run r1 for it. */
async function openWithListedRun() {
  const warn = consoleCapture(['warn'])
  const lookup: Lookup = { detail: COMPLETE_RUN, error: null, hold: null }
  let listed = false
  const opened = await openSession(
    { chats: [{ id: RECOVERY_CHAT_A, title: 'A', updatedAt: null }] },
    {
      overrides: {
        listRuns: async () => ({ items: listed ? [{ runId: 'r1', docRef: RECOVERY_CHAT_A }] : [], total: listed ? 1 : 0, hasMore: false }),
        fetchRun: async () => {
          if (lookup.hold) return lookup.hold.promise
          if (lookup.error) throw lookup.error
          return lookup.detail
        },
      },
    },
  )
  listed = true
  const baseline = warn.entries.length
  /** The restore-failure diagnostics written since the chat was open. */
  const failures = () => warn.entries.slice(baseline).filter((entry) => entry.args[0] === RESTORE_FAILURES).map((entry) => entry.args[1])
  return { ...opened, lookup, warn, baseline, failures }
}

const statusCodes = (session: ConversationSession) => session.state.activities.flatMap((a) => (a.kind === 'status' ? [a.code] : []))
const hasNoReplyLine = (session: ConversationSession) => statusCodes(session).includes('run_no_reply')

describe('run restore diagnostics in the session', () => {
  it.each([false, true])('restores a completed exact-chat detail without a scope (saved body=%s)', async (savedBody) => {
    const { session, calls, data, warn, baseline } = await openWithListedRun()
    if (savedBody) data.turns[RECOVERY_CHAT_A] = [conversationTurn(1, 'ai', 'saved answer', null, { sourceRunId: 'r1' })]
    await session.selectChat(RECOVERY_CHAT_A)
    expect(recoveryCallsOf(calls, 'fetchRun').map((call) => call.args)).toContainEqual(['r1'])
    expect(statusCodes(session)).toEqual(savedBody ? [] : ['run_no_reply'])
    if (savedBody) expect(session.state.turns[0]?.body).toBe('saved answer')
    expect(warn.entries).toHaveLength(baseline)
    expect(recoveryCallsOf(calls, 'startChatRun')).toHaveLength(0)
  })

  it.each(RUN_MISMATCHES)('rejects and identifies a mismatched detail %j', async (wrong, fields) => {
    const { session, lookup, failures } = await openWithListedRun()
    lookup.detail = { ...COMPLETE_RUN, ...wrong }
    await session.selectChat(RECOVERY_CHAT_A)
    expect(failures()).toEqual([{ chatId: RECOVERY_CHAT_A, failures: [{ runId: 'r1', reason: 'membership_mismatch', fields }] }])
    expect(hasNoReplyLine(session)).toBe(false)
    expect(session.state.runId).toBeNull()
  })

  it.each([403, 404, null])('classifies lookup status %s separately and recovers', async (status) => {
    const { session, lookup, warn, failures } = await openWithListedRun()
    lookup.error = new ConversationRequestError('secret response body', status, 'secret-code')
    await session.selectChat(RECOVERY_CHAT_A)
    expect(failures()).toEqual([{
      chatId: RECOVERY_CHAT_A,
      failures: [status == null ? { runId: 'r1', reason: 'request_error', kind: 'no_response' } : { runId: 'r1', reason: 'http_error', status }],
    }])
    expect(JSON.stringify(warn.entries)).not.toContain('secret')
    expect(hasNoReplyLine(session)).toBe(false)

    const written = warn.entries.length
    lookup.error = null
    await session.catchUp()
    expect(warn.entries).toHaveLength(written)
    expect(hasNoReplyLine(session)).toBe(true)
  })

  it('does not log a stale detail exception after leaving the chat', async () => {
    const { session, lookup, warn, baseline } = await openWithListedRun()
    const held = deferred<AiRunState>()
    lookup.hold = held
    const pending = session.selectChat(RECOVERY_CHAT_A)
    await settle()
    session.dispose()
    held.reject(new Error('secret stale failure'))
    await pending
    expect(warn.entries).toHaveLength(baseline)
  })
})
