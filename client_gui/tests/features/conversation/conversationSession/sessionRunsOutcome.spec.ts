import { describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { FINAL_TURN_READ_ATTEMPTS, RUN_POLL_MS } from '@/features/conversation/conversationSession'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'
import { openWithManualSleep } from '@testkit/seed/features/conversation/sessionRunsHarness'
import { RUNS_CHAT_A, NORMAL_RUN, statusCodes } from '@testkit/seed/features/conversation/sessionRunsFixtures'

const failedRead = async () => { throw new Error('isolated GET failure') }

describe('how a finished run is judged by its body, end reason and outcome', () => {
  it('judges a saved reply added after the start as a normal end and re-reads the settings for that run', async () => {
    const { session, data, time, countOf } = await openWithManualSleep()
    const settingsBefore = countOf('fetchChatSettings')
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'saved answer', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(session.state.turns.at(-1)).toMatchObject({ seq: 2, sourceRunId: 'r1', body: 'saved answer' })
    expect(statusCodes(session)).toEqual([])
    expect(session.running.value).toBe(false)
    expect(countOf('fetchChatSettings')).toBe(settingsBefore + 1)
    expect(countOf('startChatRun')).toBe(1)
    expect(countOf('postTurn')).toBe(0)
  })

  it.each(['select', '409', 'lost-start'] as const)('adds no turn and shows no run line when a reply saved earlier meets the %s adoption', async (adopt) => {
    const { session, time, once, countOf, callsOf } = await openWithManualSleep({
      activeRun: adopt === 'select' ? 'r1' : null,
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'input'), turn(2, 'ai', 'already saved', null, { sourceRunId: 'r1' })] },
    })
    if (adopt === '409') {
      once('startChatRun', async () => { throw new ConversationRequestError('', 409, 'run_in_progress', 'r1') })
      await session.invokeAi()
    } else if (adopt === 'lost-start') {
      // The same press is sent again with the same request id and the server answers with the run it already admitted.
      once('startChatRun', async () => { throw new ConversationRequestError('lost', null, null) })
      const first = session.invokeAi()
      await settle()
      await session.invokeAi() // the lock refuses a second press while the first recovers
      await time.tick() // the wait before the resend
      await first
      const keys = callsOf('startChatRun').map((call) => call[2])
      expect(keys).toHaveLength(2)
      expect(keys[0]).toEqual(expect.any(String))
      expect(keys[1]).toBe(keys[0])
    }
    const seqs = session.state.turns.map((t) => [t.seq, t.sourceRunId])
    await time.tick()
    expect(statusCodes(session)).toEqual([])
    expect(session.state.turns.map((t) => [t.seq, t.sourceRunId])).toEqual(seqs)
    expect(session.state.runId).toBeNull()
    expect(countOf('startChatRun')).toBe(adopt === 'select' ? 0 : adopt === 'lost-start' ? 2 : 1)
    expect(countOf('postTurn')).toBe(0)
  })

  it('reads an adopted run again when the server does not know it yet, within the adopt grace', async () => {
    const { session, time, once, countOf } = await openWithManualSleep({
      activeRun: 'r1',
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'input'), turn(2, 'ai', 'saved before registration', null, { sourceRunId: 'r1' })] },
    })
    once('fetchRun', async () => { throw new ConversationRequestError('isolated not registered', 410, 'run_not_found') })
    await time.tick()
    expect(session.state.runId).toBe('r1')
    expect(statusCodes(session)).toEqual([])
    await time.tick()
    expect(countOf('fetchRun')).toBe(2)
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(countOf('startChatRun')).toBe(0)
  })

  it('gives up the final turn read after exactly three attempts and repairs on a later catch-up', async () => {
    const { session, data, time, setAnswer, forget, clearAnswer, countOf } = await openWithManualSleep({}, { ...NORMAL_RUN, exitCode: null, succeeded: true })
    forget('fetchTurns')
    setAnswer('fetchTurns', failedRead)
    await session.invokeAi()
    await time.tick(); await time.tick(); await time.tick()
    expect(countOf('fetchTurns')).toBe(FINAL_TURN_READ_ATTEMPTS)
    expect(time.delays).toEqual([RUN_POLL_MS, RUN_POLL_MS, RUN_POLL_MS])
    expect(statusCodes(session)).toEqual(['run_query_unconfirmed'])
    expect(statusCodes(session)).not.toContain('run_no_reply')
    expect(session.running.value).toBe(false)
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'late confirmed', null, { sourceRunId: 'r1' }))
    clearAnswer('fetchTurns')
    await session.catchUp()
    expect(statusCodes(session)).toEqual([])
    expect(countOf('startChatRun')).toBe(1)
    expect(countOf('postTurn')).toBe(0)
  })

  it.each([false, true])('ends after a failed then successful final turn read (saved body %s)', async (hasBody) => {
    const { session, data, time, forget, once, countOf } = await openWithManualSleep()
    forget('fetchTurns')
    once('fetchTurns', async () => { throw new Error('blip') })
    if (hasBody) data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'answer', null, { sourceRunId: 'r1' }))
    await session.invokeAi()
    await time.tick(); await time.tick()
    expect(countOf('fetchTurns')).toBe(2)
    expect(statusCodes(session)).toEqual(hasBody ? [] : ['run_no_reply'])
    expect(session.running.value).toBe(false)
  })

  it.each(['none', 'complete'])('keeps a partial reply and the timeout together when the outcome is %s', async (outcome) => {
    const { session, data, time } = await openWithManualSleep({}, { ...NORMAL_RUN, endReason: 'timeout', outcome, exitCode: null })
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'partial reply', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(session.state.turns.at(-1)?.body).toBe('partial reply')
    expect(statusCodes(session)).toEqual(['run_failed'])
    expect(session.state.activities.find((a) => a.kind === 'status')?.text).toContain('timeout')
    expect(statusCodes(session)).not.toContain('run_no_reply')
  })

  it.each([
    ['complete', 0, 'run_no_reply'], ['none', 0, 'run_no_reply'], ['none', 7, 'run_no_reply'],
    ['future', 0, 'run_result_unconfirmed'], [null, 0, 'run_result_unconfirmed'], ['complete', null, 'run_result_unconfirmed'],
  ])('shows one line for an exited run without a body (outcome %s, exit code %s) as %s', async (outcome, exitCode, expected) => {
    const { session, time } = await openWithManualSleep({}, { ...NORMAL_RUN, outcome: outcome as string | null, exitCode: exitCode as number | null })
    await session.invokeAi(); await time.tick()
    expect(statusCodes(session)).toEqual([expected])
    expect(session.state.activities.find((a) => a.kind === 'status')?.runResult?.exitCode).toBe(exitCode)
  })

  it.each([false, true])('keeps a cancelled run as cancelled with its partial body kept (partial body %s)', async (hasBody) => {
    const { session, time, setAnswer } = await openWithManualSleep({
      activeRun: 'r1',
      turns: { [RUNS_CHAT_A]: [turn(1, 'user', 'input'), ...(hasBody ? [turn(2, 'ai', 'partial', null, { sourceRunId: 'r1' })] : [])] },
    }, { ...NORMAL_RUN, endReason: 'cancelled', outcome: 'none', exitCode: null })
    await session.invokeAi()
    setAnswer('fetchTurns', async () => { throw new Error('read unavailable') })
    // A body already fetched stays visible even when all three final reads fail.
    await time.tick(); await time.tick(); await time.tick()
    expect(statusCodes(session)).toEqual(['run_cancelled'])
    if (hasBody) expect(session.state.turns.at(-1)?.body).toBe('partial')
    expect(session.running.value).toBe(false)
  })
})

describe('which turns count as the reply of a run', () => {
  it('ignores growth from another run and blank own turns for delivery; the end reads the settings once, with or without a reply', async () => {
    const { session, data, time, countOf } = await openWithManualSleep()
    const n = countOf('fetchChatSettings')
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'other answer', null, { sourceRunId: 'other' }), turn(3, 'ai', ' \n ', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual(['run_no_reply'])
    // F175-2: every end of the tracked run reads the settings again (a cancelled edit-once comes back, a used one goes).
    expect(countOf('fetchChatSettings')).toBe(n + 1)
  })

  it('keeps unattributed legacy AI text and reports the attribution as unconfirmed', async () => {
    const { session, data, time } = await openWithManualSleep()
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'legacy reply'))
    await time.tick()
    expect(statusCodes(session)).toEqual(['run_attribution_unconfirmed'])
    expect(session.state.turns.at(-1)?.body).toBe('legacy reply')
  })

  it.each([
    ['complete', 2, 'run_failed'], ['none', 0, 'run_result_unconfirmed'], ['partial', 0, 'run_result_unconfirmed'], ['future', 0, 'run_result_unconfirmed'],
  ])('keeps the %s outcome with exit code %s visible as %s although a body exists', async (outcome, exitCode, expected) => {
    const { session, data, time } = await openWithManualSleep({}, { ...NORMAL_RUN, outcome: String(outcome), exitCode: Number(exitCode) })
    await session.invokeAi()
    data.turns[RUNS_CHAT_A].push(turn(2, 'ai', 'body', null, { sourceRunId: 'r1' }))
    await time.tick()
    expect(statusCodes(session)).toEqual([expected])
    expect(session.state.turns.at(-1)?.body).toBe('body')
  })
})
