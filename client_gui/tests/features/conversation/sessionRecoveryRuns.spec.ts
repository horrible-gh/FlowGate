import { describe, expect, it } from 'vitest'
import { ACTIVE_RUN_ADOPT_ATTEMPTS, RUN_POLL_MS } from '@/features/conversation/conversationSession'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { RUNNING, FINISHED, openRecoveryChat, runChange } from '@testkit/seed/features/conversation/recoveryScenario'
import { RECOVERY_CHAT_A, bodies, recoveryCallsOf, type Failure } from '@testkit/seed/features/conversation/recoverySession'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('a run the chat missed is adopted', () => {
  it('asks the active-run lookup of an opening chat again when it fails, and then polls the run', async () => {
    const clock = fakeClock()
    const { session, calls } = await openRecoveryChat({ activeRun: 'r1' }, {
      before: (fake) => fake.once('fetchActiveChatRun', async () => { throw new Error('active query unavailable') }),
    }, RUNNING)
    expect(recoveryCallsOf(calls, 'fetchActiveChatRun')).toHaveLength(1)
    expect(session.state.runId).toBeNull()

    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(recoveryCallsOf(calls, 'fetchActiveChatRun')).toHaveLength(2)
    expect(session.state.runId).toBe('r1')
    expect(session.running.value).toBe(true)
  })

  it('stops after the allowed failed lookups and asks again on the next signal', async () => {
    const clock = fakeClock()
    const lookup: Failure = { error: new Error('active query unavailable') }
    const { session, calls, data, run } = await openRecoveryChat({}, { failing: { fetchActiveChatRun: lookup } })
    await clock.advance(RUN_POLL_MS * (ACTIVE_RUN_ADOPT_ATTEMPTS + 2))
    await settle()
    expect(recoveryCallsOf(calls, 'fetchActiveChatRun')).toHaveLength(ACTIVE_RUN_ADOPT_ATTEMPTS)

    lookup.error = null
    data.activeRun = 'r1'
    run.detail = RUNNING
    await session.recover({ run: true })
    await settle()
    expect(session.state.runId).toBe('r1')
  })

  it('adopts a run started elsewhere on a signal and reads its first tick at once, not after the poll wait', async () => {
    fakeClock()
    const { session, calls, data, run } = await openRecoveryChat()
    expect(session.running.value).toBe(false)
    data.activeRun = 'r1'
    run.detail = RUNNING
    const turnReads = recoveryCallsOf(calls, 'fetchTurns').length

    await session.recover({ run: true })
    await settle()
    expect(session.state.runId).toBe('r1')
    expect(recoveryCallsOf(calls, 'fetchRun').map((call) => call.args)).toContainEqual(['r1'])
    expect(recoveryCallsOf(calls, 'fetchTurns').length).toBeGreaterThan(turnReads)
  })
})

describe('a polled run is woken, never read beside', () => {
  it('cuts the poll wait short on a signal, waits the full interval for the next tick and starts no second poll', async () => {
    const clock = fakeClock()
    const { session, calls, data, once } = await openRecoveryChat({}, {}, RUNNING)
    once('startChatRun', async () => 'r1')
    await session.invokeAi()
    await settle()
    expect(session.state.runId).toBe('r1')
    expect(recoveryCallsOf(calls, 'fetchRun')).toHaveLength(0) // still in its first wait

    data.turns[RECOVERY_CHAT_A].push(conversationTurn(2, 'ai', 'progress', null, { sourceRunId: 'r1' }))
    data.activities[RECOVERY_CHAT_A] = [runChange('r1', 2)]
    const listRuns = recoveryCallsOf(calls, 'listRuns').length
    await session.recover({ turns: true, activities: true, history: true })
    await settle()
    expect(recoveryCallsOf(calls, 'fetchRun')).toHaveLength(1)
    expect(bodies(session)).toEqual(['start', 'progress'])
    expect(session.state.activities.some((activity) => activity.id === 'r1')).toBe(true)
    expect(recoveryCallsOf(calls, 'listRuns')).toHaveLength(listRuns) // no history read while the run is polled

    // One poll: an adoption asking for the same run does not start another.
    data.activeRun = 'r1'
    await session.recover({ run: true })
    await settle()
    const ticks = recoveryCallsOf(calls, 'fetchRun').length
    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(recoveryCallsOf(calls, 'fetchRun')).toHaveLength(ticks + 1)
  })

  it('brings the reply in on a finish signal without waiting for the poll interval', async () => {
    const clock = fakeClock()
    const { session, data, run, once } = await openRecoveryChat({}, {}, RUNNING)
    once('startChatRun', async () => 'r1')
    await session.invokeAi()
    await clock.advance(RUN_POLL_MS)
    await settle()
    expect(session.state.runId).toBe('r1')

    run.detail = FINISHED
    data.turns[RECOVERY_CHAT_A].push(conversationTurn(2, 'ai', 'done', null, { sourceRunId: 'r1' }))
    await session.recover({ turns: true, activities: true, history: true })
    await settle()
    expect(session.state.runId).toBeNull()
    expect(bodies(session)).toEqual(['start', 'done'])
  })
})
