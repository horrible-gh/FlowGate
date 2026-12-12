import { beforeEach, describe, expect, it } from 'vitest'
import type { ChatRunState } from '@/features/conversation/api'
import { FINAL_TURN_READ_ATTEMPTS, RUN_POLL_MAX } from '@/features/conversation/conversationSession'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openChat, pollRuns, serveRuns } from '@testkit/seed/features/conversation/sessionRunsHarness'
import {
  RUNS_CHAT_A, FAILED_RUN, FINISHED_RUN, RUNNING_RUN, after, changeCards, placedKeys, statusCodes, workChange,
} from '@testkit/seed/features/conversation/sessionRunsFixtures'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

let clock: FakeClock
beforeEach(() => { clock = fakeClock() })
const poll = (n = 1) => pollRuns(clock, n)

describe('the server active run decides before the polling gives a run up', () => {
  it('keeps the lock past the poll budget while the server lists the run as active, then judges the finish', async () => {
    const chat = await openChat()
    const { session, data, countOf } = chat
    let detail = RUNNING_RUN
    serveRuns(chat, { r1: () => detail })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    data.activeRun = 'r1'
    const activeBefore = countOf('fetchActiveChatRun')

    await poll(RUN_POLL_MAX)
    expect(countOf('fetchRun')).toBe(RUN_POLL_MAX)
    expect(countOf('fetchActiveChatRun')).toBe(activeBefore + 1)
    expect(statusCodes(session)).toEqual([])
    expect(session.state.runId).toBe('r1')
    expect(session.running.value).toBe(true)

    await poll(5) // the polling goes on at the same interval
    expect(countOf('fetchRun')).toBe(RUN_POLL_MAX + 5)
    expect(session.state.runId).toBe('r1')
    expect(statusCodes(session)).toEqual([])

    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'long answer', null, { sourceRunId: 'r1' }))
    data.activities[RUNS_CHAT_A] = [workChange('r1', after(2))]
    data.activeRun = null
    detail = FINISHED_RUN
    const reads = countOf('listActivities')
    await poll()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(countOf('listActivities')).toBeGreaterThan(reads)
    expect(placedKeys(session)).toEqual(['turn:1', 'turn:2', 'change:r1'])
  })

  it.each([
    ['success', FINISHED_RUN, true, [] as string[]],
    ['failure', FAILED_RUN, false, ['run_no_reply']],
  ])('judges the real %s with one more read after the poll budget when the server lists no active run', async (_name, finished, withBody, expected) => {
    const chat = await openChat()
    const { session, data, countOf } = chat
    let detail = RUNNING_RUN
    serveRuns(chat, { r1: () => detail })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()

    await poll(RUN_POLL_MAX)
    expect(countOf('fetchRun')).toBe(RUN_POLL_MAX)
    // The server lists no active run, yet the run is not given up before one more detail read.
    expect(session.state.runId).toBe('r1')
    expect(statusCodes(session)).toEqual([])

    if (withBody) data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'answer', null, { sourceRunId: 'r1' }))
    data.activities[RUNS_CHAT_A] = [workChange('r1', withBody ? after(2) : after(1, 'run_start'))]
    detail = finished
    const reads = countOf('listActivities')
    await poll()
    expect(countOf('fetchRun')).toBe(RUN_POLL_MAX + 1)
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual(expected)
    expect(statusCodes(session)).not.toContain('run_result_unconfirmed')
    expect(countOf('listActivities')).toBeGreaterThanOrEqual(reads + 1)
    expect(changeCards(session).map((c) => c.runId)).toEqual(['r1'])
  })

  it('gives up with one line a run the server no longer lists that is still not terminal on the last read', async () => {
    const chat = await openChat()
    const { session, countOf } = chat
    serveRuns(chat, { r1: () => RUNNING_RUN })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    const activeBefore = countOf('fetchActiveChatRun')
    await poll(RUN_POLL_MAX + 1)
    expect(countOf('fetchRun')).toBe(RUN_POLL_MAX + 1)
    expect(countOf('fetchActiveChatRun')).toBe(activeBefore + 1)
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
    await poll(3)
    expect(countOf('fetchRun')).toBe(RUN_POLL_MAX + 1)
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
  })

  it('keeps the lock on an unanswered active query and asks again at most the final read attempts', async () => {
    const chat = await openChat()
    const { session, countOf } = chat
    serveRuns(chat, { r1: () => RUNNING_RUN })
    chat.setAnswer('startChatRun', async () => 'r1')
    chat.setAnswer('fetchActiveChatRun', async () => { throw new Error('isolated active query unavailable') })
    await session.invokeAi()
    const activeBefore = countOf('fetchActiveChatRun')
    await poll(RUN_POLL_MAX)
    expect(countOf('fetchActiveChatRun')).toBe(activeBefore + 1)
    for (let asked = 2; asked <= FINAL_TURN_READ_ATTEMPTS; asked += 1) {
      expect(session.state.runId).toBe('r1')
      await poll()
      expect(countOf('fetchActiveChatRun')).toBe(activeBefore + asked)
    }
    expect(session.state.runId).toBe('r1')
    expect(statusCodes(session)).toEqual([])
    await poll() // the one more detail read, still running: given up
    expect(countOf('fetchActiveChatRun')).toBe(activeBefore + FINAL_TURN_READ_ATTEMPTS)
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
  })

  it.each([true, false])('asks the active run first when a run already read answers 404 (still active %s)', async (active) => {
    const chat = await openChat()
    const { session, data, countOf } = chat
    let detail: ChatRunState | Error = RUNNING_RUN
    serveRuns(chat, { r1: () => detail })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    await poll() // read once: running
    detail = conversationRequestError(404, 'isolated run gone')
    data.activeRun = active ? 'r1' : null
    const activeBefore = countOf('fetchActiveChatRun')
    await poll()
    expect(countOf('fetchActiveChatRun')).toBe(activeBefore + 1)
    if (active) {
      expect(session.state.runId).toBe('r1')
      expect(statusCodes(session)).toEqual([])
      await poll()
      expect(countOf('fetchActiveChatRun')).toBe(activeBefore + 2)
      expect(session.state.runId).toBe('r1')
      data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'answer', null, { sourceRunId: 'r1' }))
      data.activeRun = null
      detail = FINISHED_RUN
      await poll()
      expect(session.state.runId).toBeNull()
      expect(statusCodes(session)).toEqual([])
    } else {
      expect(session.state.runId).toBeNull()
      expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
      await poll(3)
      expect(countOf('fetchRun')).toBe(2)
      expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
    }
  })

  it('does not apply a detail that fails to prove this chat and keeps the lock while the run is active', async () => {
    const chat = await openChat()
    const { session, data, forget, countOf } = chat
    let detail = RUNNING_RUN
    serveRuns(chat, { r1: () => detail })
    chat.setAnswer('startChatRun', async () => 'r1')
    await session.invokeAi()
    detail = { ...RUNNING_RUN, docRef: null, actionScope: null }
    data.activeRun = 'r1'
    forget('fetchTurns')
    await poll()
    expect(session.state.runId).toBe('r1')
    expect(statusCodes(session)).toEqual([])
    expect(countOf('fetchTurns')).toBe(0)
    data.activeRun = null
    await poll()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual(['run_result_unconfirmed'])
    expect(countOf('fetchTurns')).toBe(0)
  })
})
