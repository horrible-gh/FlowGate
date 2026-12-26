import { describe, expect, it, onTestFinished } from 'vitest'
import { fetchActivities, fetchRun, fetchTurns } from '@/features/conversation/api'
import { RUN_POLL_MS } from '@/features/conversation/conversationSession'
import type { CommandRequestActivity, ConversationActivity } from '@/features/conversation/types'
import { onRequestLeaving } from '@shared/permissions/requestSignal'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_CHAT_B, BASICS_SCOPE, basicsSleep, pendingCommand, runChangeActivity, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const keys = (list: readonly ConversationActivity[]) => list.map((a) => `${a.kind}:${a.id}`)
const commandOf = (list: readonly ConversationActivity[], id: string) =>
  list.find((a): a is CommandRequestActivity => a.kind === 'command' && a.id === id)

// Chat A holds two user messages; the run the session starts or adopts is polled one tick at a time.
const requests = () => ({
  [BASICS_CHAT_A]: [turn(1, 'user', 'look', '2026-10-06T08:02:00Z'), turn(2, 'user', 'run the build', '2026-10-06T08:03:00Z')],
  [BASICS_CHAT_B]: [turn(1, 'user', 'other chat', '2026-10-05T08:00:00Z')],
})

describe('request-leaving signal of a chat with a running AI', () => {
  it('reports the reads of the opening and of the end, and none of the polling ticks', async () => {
    const TURNS = `/api/v1/documents/${BASICS_CHAT_A}/conversation/turns`
    const ACTIVITY = `/api/v1/chat-activity/${BASICS_CHAT_A}`
    const detail = (status: string) => apiFake.ok({ run_id: 'run-1', status, doc_ref: BASICS_CHAT_A, action_scope: 'chat',
      group_id: BASICS_SCOPE.groupId, ...(status === 'finished' ? { end_reason: 'exited', outcome: 'complete', exit_code: 0 } : {}) })
    const turns = apiFake.on(`GET ${TURNS}`, apiFake.ok({ turns: [{ seq: 1, speaker: 'user', body: 'look' }], head_seq: 1 }))
    const activities = apiFake.on(`GET ${ACTIVITY}`, apiFake.ok({}))
    // The third tick cannot read the run: it still reads the activities.
    apiFake.on('GET /api/v1/ai-invoke/run-1', detail('running'), detail('running'), serverError(), detail('running'), detail('finished'))
    const signals: string[] = []
    onTestFinished(onRequestLeaving((path) => { signals.push(path) }))
    const clock = basicsSleep()
    const { session, answerNext } = sessionRig({}, { sleep: clock.sleep, overrides: { fetchRun, fetchTurns, listActivities: fetchActivities } })
    answerNext('startChatRun', 'run-1')

    await session.setScope(BASICS_SCOPE)
    await waitUntil(() => activities.requests.length === 1)
    expect(signals).toEqual([TURNS, ACTIVITY]) // chat opened

    await session.invokeAi()
    for (let tick = 1; tick <= 4; tick += 1) {
      await waitUntil(() => clock.waits.length === tick)
      await clock.tick()
    }
    await waitUntil(() => clock.waits.length === 5)
    expect([turns.requests.length, activities.requests.length]).toEqual([1 + 3, 1 + 4])
    expect(signals).toEqual([TURNS, ACTIVITY])

    await clock.tick()
    await waitUntil(() => session.state.runId === null && activities.requests.length === 6)
    expect(signals).toEqual([TURNS, ACTIVITY, TURNS, ACTIVITY]) // the final reads
  })
})

describe('activity re-read during an AI run', () => {
  it('shows a pending command within one polling tick and the run change right after the run ends', async () => {
    const clock = basicsSleep()
    const { session, data, countOf, answerNext } = sessionRig({ turns: requests(), runs: { 'run-1': ['running', 'running', 'finished'] } }, { sleep: clock.sleep })
    answerNext('startChatRun', 'run-1')
    await session.setScope(BASICS_SCOPE)
    await settle()
    expect(countOf('listActivities')).toBe(1) // chat opened

    await session.invokeAi()
    expect(clock.waits).toContain(RUN_POLL_MS)
    // The AI asks for a command while the run is going.
    data.activities[BASICS_CHAT_A] = [pendingCommand('k1')]
    await clock.tick()
    expect(countOf('listActivities')).toBe(2)
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('pending_approval')
    // Only the one run in progress line follows the command, until the run ends.
    expect(session.timeline.value.map((i) => i.key)).toEqual(['turn:1', 'turn:2', 'commands:run-1', 'status:local-status-run-running'])

    // The user approves; the same live run keeps being polled and gets its reply.
    await session.decideCommand('k1', 'approve')
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('approved')
    expect(session.state.runId).toBe('run-1')
    data.activities[BASICS_CHAT_A] = [{ ...pendingCommand('k1'), state: 'succeeded', exitCode: 0 }]
    await clock.tick()
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('succeeded')

    // The run ends: the reply arrives and one more read brings the run change.
    data.turns[BASICS_CHAT_A].push(turn(3, 'ai', 'build is green', '2026-10-06T08:10:00Z'))
    data.activities[BASICS_CHAT_A] = [{ ...pendingCommand('k1'), state: 'succeeded' }, runChangeActivity]
    const readsBefore = countOf('listActivities')
    await clock.tick()
    expect(session.state.runId).toBeNull()
    expect(countOf('listActivities')).toBe(readsBefore + 1)
    expect(keys(session.state.activities.filter((a) => a.kind !== 'status'))).toEqual(['command:k1', 'change:run-1'])
    expect(session.timeline.value.filter((i) => i.kind !== 'status').map((i) => i.key)).toEqual([
      'turn:1',
      'turn:2',
      'commands:run-1',
      'turn:3',
      'change:run-1',
    ])
  })

  it('re-reads on the ticks of an adopted run too after a 409 run in progress', async () => {
    const clock = basicsSleep()
    const { session, data, failNext } = sessionRig({ turns: requests(), runs: { 'run-9': ['running', 'finished'] } }, { sleep: clock.sleep })
    await session.setScope(BASICS_SCOPE)
    await settle()
    failNext('startChatRun', Object.assign(conversationRequestError(409, 'busy', 'run_in_progress'), { runId: 'run-9' }))
    await session.invokeAi()
    data.activities[BASICS_CHAT_A] = [pendingCommand('k1', { runId: 'run-9' })]
    await clock.tick()
    expect(commandOf(session.state.activities, 'k1')).toBeTruthy()
  })

  it('keeps what is shown when a read fails and reads again on the next tick', async () => {
    const clock = basicsSleep()
    const { session, data, answerNext, failNext } = sessionRig(
      { turns: requests(), activities: { [BASICS_CHAT_A]: [pendingCommand('k1')] }, runs: { 'run-1': ['running', 'running', 'finished'] } },
      { sleep: clock.sleep },
    )
    answerNext('startChatRun', 'run-1')
    await session.setScope(BASICS_SCOPE)
    await settle()
    await session.invokeAi()
    failNext('listActivities', conversationRequestError(500, 'down'))
    await clock.tick()
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('pending_approval')
    expect(session.state.notice).toBeNull()
    data.activities[BASICS_CHAT_A] = [{ ...pendingCommand('k1'), state: 'running' }]
    await clock.tick()
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('running')
  })

  it('restores the server state when the chat is opened again', async () => {
    const { session, data, callsOf } = sessionRig({ turns: requests(), activities: { [BASICS_CHAT_A]: [pendingCommand('k1')] } })
    await session.setScope(BASICS_SCOPE)
    await settle()
    await session.selectChat(BASICS_CHAT_B)
    await settle()
    expect(keys(session.state.activities)).toEqual([])
    data.activities[BASICS_CHAT_A] = [{ ...pendingCommand('k1'), state: 'running' }]
    await session.selectChat(BASICS_CHAT_A)
    await settle()
    expect(callsOf('listActivities').at(-1)).toEqual([BASICS_CHAT_A])
    expect(commandOf(session.state.activities, 'k1')?.state).toBe('running')
  })

  it('drops a command the server no longer lists and keeps local status events', async () => {
    const { session, data } = sessionRig({
      turns: requests(),
      activities: { [BASICS_CHAT_A]: [pendingCommand('k1'), pendingCommand('k2')] },
      runs: { 'run-1': ['finished'] },
    })
    await session.setScope(BASICS_SCOPE)
    await settle()
    session.pushActivity({ kind: 'status', id: 's1', createdAt: null, tone: 'info', code: null, text: 'local' })
    data.activities[BASICS_CHAT_A] = [pendingCommand('k2')]
    await session.invokeAi()
    await settle()
    expect(keys(session.state.activities).filter((k) => !k.startsWith('status:local-'))).toEqual(['status:s1', 'command:k2'])
  })
})
