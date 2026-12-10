import { describe, expect, it } from 'vitest'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { ConversationTurn } from '@/features/conversation/types'
import { consoleCapture } from '@testkit/browser/consoleCapture'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { RECOVERY_CHAT_A, RECOVERY_SCOPE, recoveryCallsOf, openSession } from '@testkit/seed/features/conversation/recoverySession'

const hasStatusCode = (activities: readonly { kind: string; code?: string }[], code: string) => activities.some((a) => a.kind === 'status' && a.code === code)

describe('run history recovery', () => {
  it('pages beyond one hundred runs and fetches no detail for proven replies', async () => {
    const replies: ConversationTurn[] = Array.from({ length: 140 }, (_, i) => conversationTurn(i + 1, 'ai', 'answer', null, { sourceRunId: `r${i}` }))
    const listRuns: ConversationSource['listRuns'] = async (_scope, _limit, cursor) => {
      const start = Number(cursor ?? 0)
      const end = Math.min(start + 20, 140)
      return {
        items: replies.slice(start, end).map((t) => ({
          runId: t.sourceRunId!,
          docRef: RECOVERY_CHAT_A,
          result: { runId: t.sourceRunId!, docRef: RECOVERY_CHAT_A, groupId: RECOVERY_SCOPE.groupId, actionScope: 'chat', status: 'finished' as const, endReason: 'exited', outcome: 'complete', exitCode: 0 },
        })),
        total: null,
        hasMore: end < 140,
        nextCursor: end < 140 ? String(end) : null,
      }
    }
    const { session, calls } = await openSession(
      { chats: [{ id: RECOVERY_CHAT_A, title: 'Long chat', updatedAt: null }], turns: { [RECOVERY_CHAT_A]: replies } },
      { overrides: { listRuns } },
    )
    expect(session.state.turns).toHaveLength(140)
    const detailReads = recoveryCallsOf(calls, 'fetchRun').length

    await session.recover({ history: true })
    expect(recoveryCallsOf(calls, 'listRuns').some((call) => call.args[2] === '120')).toBe(true)
    expect(recoveryCallsOf(calls, 'fetchRun')).toHaveLength(detailReads)
    expect(hasStatusCode(session.state.activities, 'run_history_unconfirmed')).toBe(false)
  })

  it('logs a genuinely failed run to the console only, never to the timeline, and retries it', async () => {
    const warn = consoleCapture(['warn'])
    const lookup = { fails: true }
    const { session, calls } = await openSession(
      { chats: [{ id: RECOVERY_CHAT_A, title: 'Chat', updatedAt: null }], turns: { [RECOVERY_CHAT_A]: [] } },
      {
        overrides: {
          listRuns: async () => ({ items: [{ runId: 'failed-run', docRef: RECOVERY_CHAT_A }], total: 1, hasMore: false }),
          fetchRun: async (runId) => {
            if (lookup.fails) throw new Error('offline')
            return { runId, docRef: RECOVERY_CHAT_A, actionScope: 'chat', groupId: RECOVERY_SCOPE.groupId, status: 'finished', endReason: 'exited', outcome: 'none', exitCode: 0 }
          },
        },
      },
    )
    expect(hasStatusCode(session.state.activities, 'run_history_unconfirmed')).toBe(false)
    expect(warn.messages('warn').some((line) => line.includes(`${RECOVERY_CHAT_A}; unconfirmed runs: failed-run`))).toBe(true)
    const warned = warn.entries.length

    lookup.fails = false
    await session.recover({ history: true })
    expect(hasStatusCode(session.state.activities, 'run_history_unconfirmed')).toBe(false)
    expect(warn.entries).toHaveLength(warned)
    expect(recoveryCallsOf(calls, 'startChatRun')).toHaveLength(0)
  })
})
