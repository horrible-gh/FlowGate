import { beforeEach, describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS, type ChatRunState } from '@/features/conversation/api'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { createScriptedSource, openChat, pollRuns, serveRuns, startRunsSession } from '@testkit/seed/features/conversation/sessionRunsHarness'
import {
  RUNS_CHAT_A, CANCELLED_RUN, FAILED_RUN, FINISHED_RUN, RUNNING_RUN, after, chatRows, placedKeys, statusCodes, statusLines, workChange,
} from '@testkit/seed/features/conversation/sessionRunsFixtures'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock
beforeEach(() => { clock = fakeClock() })
const poll = (n = 1) => pollRuns(clock, n)

describe('a fresh session restores past runs', () => {
  it.each([false, true])('restores each past run once on every fresh session (active run %s)', async (active) => {
    const runs: Record<string, ChatRunState> = {
      ok: { ...FINISHED_RUN, runId: 'ok' }, bad: { ...FAILED_RUN, runId: 'bad' }, stop: { ...CANCELLED_RUN, runId: 'stop' },
    }
    const script = createScriptedSource({
      chats: chatRows(RUNS_CHAT_A),
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'q1'), turn(2, 'ai', 'a1', null, { sourceRunId: 'ok' }), turn(3, 'user', 'q2'),
        turn(4, 'ai', 'partial', null, { sourceRunId: 'bad' }), turn(5, 'user', 'q3'), turn(6, 'ai', 'stopped', null, { sourceRunId: 'stop' })] },
      activities: { [RUNS_CHAT_A]: [workChange('ok', after(2))] },
      runDetails: runs,
      activeRun: active ? 'live' : null,
    })
    script.setAnswer('fetchRun', async (runId: string) => (runId === 'live' ? { ...RUNNING_RUN, runId: 'live' } : { ...runs[runId] }))
    for (let reload = 0; reload < 2; reload += 1) {
      const reads = script.countOf('listActivities')
      const session = await startRunsSession(script)
      expect(script.countOf('listActivities')).toBe(reads + 1)
      expect(statusLines(session)).toMatchObject([
        { runId: 'bad', tone: 'danger', code: 'run_failed' },
        { runId: 'stop', tone: 'info', code: 'run_cancelled' },
      ])
      expect(new Set(session.state.activities.map((a) => a.id)).size).toBe(session.state.activities.length)
      expect(placedKeys(session)).toEqual(['turn:1', 'turn:2', 'change:ok', 'turn:3', 'turn:4', 'turn:5', 'turn:6'])
      expect(session.state.runId).toBe(active ? 'live' : null)
      expect(session.running.value).toBe(active)
      session.dispose()
    }
    expect(script.countOf('startChatRun')).toBe(0)
  })
})

describe('cancelling a run and sending again', () => {
  it('keeps the lock with one notice after a failed cancel; a retried cancel lets go at once and ends as cancelled', async () => {
    const chat = await openChat()
    const { session, once, countOf } = chat
    let detail = RUNNING_RUN
    serveRuns(chat, { r1: () => detail })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    once('cancelRun', async () => { throw conversationRequestError(500, 'isolated cancel down') })
    await session.stopRun()
    expect(session.state.cancelling).toBe(false)
    expect(session.state.notice).toMatchObject({ tone: 'danger', code: 'cancel_failed' })
    expect(session.state.runId).toBe('r1')
    await poll()
    expect(session.state.runId).toBe('r1')
    expect(statusCodes(session)).toEqual([])

    await session.stopRun()
    expect(countOf('cancelRun')).toBe(2)
    // F175-2: the stop the server took lets the screen go at once; the run's end is still read behind it.
    expect(session.state.cancelling).toBe(false)
    expect(session.state.runId).toBeNull()
    await poll() // the stopped run still reads as running (cancelling maps to running)
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    detail = CANCELLED_RUN
    await poll()
    expect(session.state.runId).toBeNull()
    expect(session.state.cancelling).toBe(false)
    expect(statusLines(session)).toMatchObject([{ runId: 'r1', tone: 'info', code: 'run_cancelled' }])
  })

  it.each([404, 410])('returns quietly from a cancel answered %s', async (status) => {
    const chat = await openChat()
    const { session, once } = chat
    serveRuns(chat, { r1: () => RUNNING_RUN })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    once('cancelRun', async () => { throw conversationRequestError(status, 'isolated gone') })
    await session.stopRun()
    expect(session.state.notice).toBeNull()
    expect(session.state.cancelling).toBe(true)
    expect(session.state.runId).toBe('r1')
  })

  it('keeps the line and card of a cancelled first run while the second run adds only its own', async () => {
    const chat = await openChat()
    const { session, data, once } = chat
    let r1 = RUNNING_RUN
    let r2 = RUNNING_RUN
    serveRuns(chat, { R1: () => r1, R2: () => r2 })
    once('startChatRun', async () => 'R1')
    once('startChatRun', async () => 'R2')
    await session.invokeAi()
    await session.stopRun()
    data.activities[RUNS_CHAT_A] = [workChange('R1', after(1, 'run_start'), ['src/half.ts'])]
    r1 = CANCELLED_RUN
    await poll()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual(['run_cancelled'])

    await session.invokeAi()
    expect(session.state.runId).toBe('R2')
    await poll()
    data.turns[RUNS_CHAT_A].push(turn(3, 'ai', 'second try', null, { sourceRunId: 'R2' }))
    data.activities[RUNS_CHAT_A] = [workChange('R1', after(1, 'run_start'), ['src/half.ts']), workChange('R2', after(3), ['src/full.ts'])]
    r2 = FINISHED_RUN
    await poll()
    expect(session.state.runId).toBeNull()
    expect(statusLines(session)).toMatchObject([{ runId: 'R1', code: 'run_cancelled' }])
    expect(placedKeys(session)).toEqual(['turn:1', 'change:R1', 'turn:3', 'change:R2'])
  })

  it('keeps the key of a failed send and reuses it for the same text so the send action runs once', async () => {
    const { session, once, setAnswer, countOf, callsOf } = await openChat({ settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' } })
    once('postTurn', async () => { throw conversationRequestError(422, 'isolated refused') })
    expect(await session.send('hello')).toBe(false)
    expect(session.state.pending).toMatchObject([{ body: 'hello', failed: true }])
    expect(countOf('startChatRun')).toBe(0)
    setAnswer('startChatRun', async () => 'r1')
    expect(await session.send('hello')).toBe(true)
    await settle()
    expect(countOf('postTurn')).toBe(2)
    const keys = callsOf('postTurn').map((call) => (call[1] as { idempotencyKey: string }).idempotencyKey)
    expect(keys[1]).toBe(keys[0])
    expect(countOf('startChatRun')).toBe(1)
    expect(session.state.pending).toEqual([])
  })
})
