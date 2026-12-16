import { describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { RUN_ADOPT_GRACE_MS, RUN_POLL_MS, START_RESEND_MAX } from '@/features/conversation/conversationSession'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_SCOPE, basicsSleep, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { settle } from '@testkit/time/settle'

// A slow server must not make a run that exists look failed: a run adopted before the server registered it,
// and a start request that got no answer.
const oneChat = () => ({
  chats: [{ id: BASICS_CHAT_A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' }],
  turns: { [BASICS_CHAT_A]: [turn(1, 'user', 'look', '2026-10-06T08:02:00Z')] },
})
const timedOut = () => new ConversationRequestError('timeout of 30000ms exceeded', null, null)
const reply = () => ({ chatId: BASICS_CHAT_A, turn: turn(2, 'ai', 'reply', '2026-10-06T08:10:00Z') })
const busyWithRun = (runId: string) => Object.assign(conversationRequestError(409, 'busy', 'run_in_progress'), { runId })

describe('run adoption on a slow server', () => {
  it('keeps tracking a run adopted after a 409 through 404 answers until the server has it', async () => {
    const clock = basicsSleep()
    const { session, data, countOf, failNext } = sessionRig({ ...oneChat(), runs: { 'run-x': ['running', 'finished'] } }, { sleep: clock.sleep })
    data.replies['run-x'] = reply()
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('startChatRun', busyWithRun('run-x'))
    failNext('fetchRun', conversationRequestError(404, 'gone'))
    failNext('fetchRun', conversationRequestError(404, 'gone'))
    await session.invokeAi()

    await clock.tick()
    await clock.tick()
    // Not registered yet: still the running run, no failure shown.
    expect(countOf('fetchRun')).toBe(2)
    expect(session.state.runId).toBe('run-x')
    expect(session.state.notice).toBeNull()

    await clock.tick()
    expect(session.state.runId).toBe('run-x')
    await clock.tick()
    expect(session.state.runId).toBeNull()
    expect(session.state.turns.at(-1)?.body).toBe('reply')
    expect(session.state.activities.filter((a) => a.kind === 'status')).toEqual([])
  })

  // The first call of a chat ran past the wait while the server went on to run the AI: the press is sent again with
  // the same request id and the server answers with the run it already admitted.
  it.each([
    { name: 'running then finished', statuses: ['running', 'finished'] as const },
    { name: 'already finished', statuses: ['finished'] as const },
  ])('sends the same press again after a start without an answer and follows the run the server admitted ($name)', async ({ statuses }) => {
    const { session, data, callsOf, once } = sessionRig({ ...oneChat(), runs: { 'run-late': [...statuses] } })
    data.replies['run-late'] = reply()
    await session.setScope(BASICS_SCOPE)
    await settle()
    // The server admitted the press (and may already have finished it), but its answer never arrived.
    once('startChatRun', async (_chat: string, _provider: string | null, key?: string) => {
      data.admitted[key!] = 'run-late'
      throw timedOut()
    })
    await session.invokeAi()
    await settle()
    const starts = callsOf('startChatRun')
    expect(starts).toHaveLength(2)
    const [first, resend] = starts
    expect(first[2]).toEqual(expect.any(String))
    expect(resend[2]).toBe(first[2])
    expect(callsOf('fetchRun')).toContainEqual(['run-late'])
    // Exactly one run, its one reply, no failure.
    expect(Object.keys(data.runs)).toEqual(['run-late'])
    expect(session.state.turns.filter((t) => t.speaker === 'ai').map((t) => t.body)).toEqual(['reply'])
    expect(session.state.runId).toBeNull()
    expect(session.state.notice).toBeNull()
  })

  it('waits while the server is still admitting the same press, with the button locked', async () => {
    const clock = basicsSleep()
    const { session, data, callsOf, failNext } = sessionRig(oneChat(), { sleep: clock.sleep })
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('startChatRun', conversationRequestError(409, 'still starting', 'start_pending'))
    const first = session.invokeAi()
    await settle()
    expect(session.state.runId).toBe('starting')
    expect(clock.waits.at(-1)).toBe(RUN_POLL_MS)
    await session.invokeAi() // A second click during recovery sends nothing.
    expect(callsOf('startChatRun')).toHaveLength(1)
    await clock.tick()
    await first
    const starts = callsOf('startChatRun')
    expect(starts).toHaveLength(2)
    expect(starts[1][2]).toBe(starts[0][2])
    expect(session.state.runId).toBe('run-1')
    expect(Object.keys(data.admitted)).toHaveLength(1)
    expect(session.state.notice).toBeNull()
  })

  it('stops resending after the resend limit, then adopts an active run or shows the failure', async () => {
    const lost = sessionRig({ ...oneChat(), runs: { 'run-late': ['running', 'finished'] } }, { overrides: { startChatRun: async () => { throw timedOut() } } })
    await lost.session.setScope(BASICS_SCOPE)
    await settle()
    const opened = lost.countOf('fetchActiveChatRun')
    lost.data.activeRun = 'run-late'
    await lost.session.invokeAi()
    await settle()
    const starts = lost.callsOf('startChatRun')
    expect(starts).toHaveLength(1 + START_RESEND_MAX)
    expect(new Set(starts.map((call) => call[2])).size).toBe(1)
    expect(lost.countOf('fetchActiveChatRun')).toBe(opened + 1)
    expect(lost.callsOf('fetchRun')).toContainEqual(['run-late'])
    expect(lost.session.state.notice).toBeNull()

    const none = sessionRig(oneChat(), { overrides: { startChatRun: async () => { throw timedOut() } } })
    await none.session.setScope(BASICS_SCOPE)
    await settle()
    await none.session.invokeAi()
    expect(none.callsOf('startChatRun')).toHaveLength(1 + START_RESEND_MAX)
    expect(none.session.state.runId).toBeNull()
    // A line of the chat history; without an answer this browser keeps it, not the server.
    expect(none.session.state.notice).toBeNull()
    expect(none.session.state.activities.filter((a) => a.kind === 'status')).toMatchObject([
      { code: 'invoke_failed', text: 'timeout of 30000ms exceeded', chatError: true }])
    expect(none.countOf('recordChatError')).toBe(0)
    expect(Object.keys(localStorage).some((key) => key.includes('.chat.errors.'))).toBe(true)
  })

  it('neither resends nor re-checks a 4xx decision', async () => {
    const { session, countOf, failNext } = sessionRig(oneChat())
    await session.setScope(BASICS_SCOPE)
    await settle()
    const opened = countOf('fetchActiveChatRun')
    failNext('startChatRun', conversationRequestError(422, 'bad request'))
    await session.invokeAi()
    expect(countOf('startChatRun')).toBe(1)
    expect(countOf('fetchActiveChatRun')).toBe(opened)
    expect(session.state.runId).toBeNull()
    // A line of the chat history that the server keeps, because it answered.
    expect(session.state.notice).toBeNull()
    expect(session.state.activities.filter((a) => a.kind === 'status')).toMatchObject([{ code: 'invoke_failed', text: 'bad request' }])
    expect(countOf('recordChatError')).toBe(1)
  })

  it('names every press anew so a deliberate second call is its own run', async () => {
    const { session, data, callsOf } = sessionRig(oneChat())
    await session.setScope(BASICS_SCOPE)
    await settle()
    await session.invokeAi()
    await settle()
    expect(session.state.runId).toBeNull()
    await session.invokeAi()
    await settle()
    const keys = callsOf('startChatRun').map((call) => call[2])
    expect(keys).toHaveLength(2)
    expect(keys[1]).not.toBe(keys[0])
    expect(Object.values(data.admitted).sort()).toEqual(['run-1', 'run-2'])
  })

  it('ends at a 404 once the run was read and lets a never-read run go after the grace', async () => {
    let seenReads = 0
    const seen = sessionRig({ ...oneChat(), runs: { 'run-1': ['running'] } }, {
      overrides: {
        fetchRun: async () => {
          seenReads += 1
          if (seenReads > 1) throw conversationRequestError(404, 'gone')
          return { runId: 'run-1', docRef: BASICS_CHAT_A, actionScope: 'chat', status: 'running', endReason: null, outcome: null, exitCode: null }
        },
      },
    })
    await seen.session.setScope(BASICS_SCOPE)
    await settle()
    seen.answerNext('startChatRun', 'run-1')
    await seen.session.invokeAi()
    await settle()
    expect(seen.countOf('fetchRun')).toBe(2)
    expect(seen.session.state.runId).toBeNull()

    const never = sessionRig(oneChat(), { overrides: { fetchRun: async () => { throw conversationRequestError(404, 'gone') } } })
    await never.session.setScope(BASICS_SCOPE)
    await settle()
    never.answerNext('startChatRun', 'run-2')
    await never.session.invokeAi()
    await settle()
    expect(never.countOf('fetchRun')).toBe(Math.ceil(RUN_ADOPT_GRACE_MS / RUN_POLL_MS))
    expect(never.session.state.runId).toBeNull()
  })
})
