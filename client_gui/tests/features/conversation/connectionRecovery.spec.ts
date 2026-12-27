import { describe, expect, it } from 'vitest'
import { CHAT_EVENT_COALESCE_MS } from '@/features/conversation/conversationEvents'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openPanel } from '@testkit/seed/features/conversation/recoveryPanel'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, bodies, recoveryCallsOf, type Failure, type SourceFake } from '@testkit/seed/features/conversation/recoverySession'
import { pageVisibility } from '@testkit/seed/shared/pageVisibility'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The first read of the open chat fails: the panel opens on chat A with its turns in the error state.
const firstReadFails = { before: (fake: SourceFake) => fake.once('fetchTurns', async () => { throw conversationRequestError(503, 'Service Unavailable') }) }

describe('the browser coming online recovers the open chat', () => {
  it('recovers the screen after an outage and sends the failed message again without a reload or a stream reconnect', async () => {
    const clock = fakeClock()
    const post: Failure = { error: conversationRequestError(503, 'database unavailable') }
    const { wrapper, session, data, calls } = await openPanel({}, { withoutComposer: true, failing: { postTurn: post } })
    expect(session.state.turnsStatus).toBe('ready')

    expect(await session.send('held during outage')).toBe(false)
    await settle()
    const failed = session.state.pending[0]
    expect(wrapper.get('[data-test="tl-not-sent"]').text()).toBe('5초 뒤 재전송')
    expect(wrapper.get('[data-test="tl-not-sent"]').attributes('title')).toContain('database unavailable')
    data.turns[RECOVERY_CHAT_A].push(conversationTurn(3, 'ai', 'arrived during outage'))

    post.error = null
    window.dispatchEvent(new Event('online'))
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(bodies(session)).toContain('arrived during outage')
    // Sent again by itself on online, under the same key; nobody pressed retry.
    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(4)
    expect((recoveryCallsOf(calls, 'postTurn')[3].args[1] as { idempotencyKey: string }).idempotencyKey).toBe(failed.idempotencyKey)
    expect(session.state.pending).toHaveLength(0)
    expect(data.turns[RECOVERY_CHAT_A].filter((turn) => turn.body === 'held during outage')).toHaveLength(1)
  })

  it('reads the open chat again on online (turns, active run, activities, history) without a stream reconnect', async () => {
    const clock = fakeClock()
    const { session, data, calls } = await openPanel({}, { withoutComposer: true })
    const before = {
      turns: recoveryCallsOf(calls, 'fetchTurns').length,
      active: recoveryCallsOf(calls, 'fetchActiveChatRun').length,
      activities: recoveryCallsOf(calls, 'listActivities').length,
      history: recoveryCallsOf(calls, 'listRuns').length,
    }
    data.turns[RECOVERY_CHAT_A].push(conversationTurn(3, 'ai', 'stored while offline'))

    window.dispatchEvent(new Event('online'))
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)

    expect(bodies(session)).toEqual(['hello', 'hi', 'stored while offline'])
    expect(recoveryCallsOf(calls, 'fetchTurns').length).toBeGreaterThan(before.turns)
    expect(recoveryCallsOf(calls, 'fetchActiveChatRun').length).toBeGreaterThan(before.active)
    expect(recoveryCallsOf(calls, 'listActivities').length).toBeGreaterThan(before.activities)
    expect(recoveryCallsOf(calls, 'listRuns').length).toBeGreaterThan(before.history)
    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(0)
  })

  it('treats online and a stream reconnect together as one recovery', async () => {
    const clock = fakeClock()
    const { stream, calls } = await openPanel({}, { withoutComposer: true })
    const before = recoveryCallsOf(calls, 'fetchActiveChatRun').length
    window.dispatchEvent(new Event('online'))
    stream.reconnect()
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(recoveryCallsOf(calls, 'fetchActiveChatRun')).toHaveLength(before + 1)
  })

  it('drops a recovery raised for one chat when another chat opens first', async () => {
    const clock = fakeClock()
    const { session, calls } = await openPanel({}, { withoutComposer: true })
    window.dispatchEvent(new Event('online'))
    await session.selectChat(RECOVERY_CHAT_B)
    const afterSwitch = recoveryCallsOf(calls, 'fetchTurns').length
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(recoveryCallsOf(calls, 'fetchTurns').slice(afterSwitch).map((call) => call.args[0])).not.toContain(RECOVERY_CHAT_A)
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_B)
  })
})

describe('a chat whose first read failed recovers by itself', () => {
  it('reads again when the browser comes online', async () => {
    const clock = fakeClock()
    const { session, calls } = await openPanel({}, { withoutComposer: true, ...firstReadFails })
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_A)
    expect(session.state.turnsStatus).toBe('error')

    window.dispatchEvent(new Event('online'))
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(session.state.turnsStatus).toBe('ready')
    expect(bodies(session)).toEqual(['hello', 'hi'])
    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(0)
  })

  it('reads again when the event stream reconnects', async () => {
    const clock = fakeClock()
    const { session, stream } = await openPanel({}, { withoutComposer: true, ...firstReadFails })
    expect(session.state.turnsStatus).toBe('error')

    stream.reconnect()
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(session.state.turnsStatus).toBe('ready')
  })

  it('reads again when the tab is shown again, and not while it is hidden', async () => {
    fakeClock()
    const page = pageVisibility()
    const { session } = await openPanel({}, { withoutComposer: true, ...firstReadFails })
    expect(session.state.turnsStatus).toBe('error')

    page.hide()
    await settle(2)
    expect(session.state.turnsStatus).toBe('error')

    page.show()
    await settle(2)
    expect(session.state.turnsStatus).toBe('ready')
  })

  it('stays failed and retryable when the read fails again, and the next signal tries again', async () => {
    const clock = fakeClock()
    const { session, once } = await openPanel({}, { withoutComposer: true, ...firstReadFails })
    once('fetchTurns', async () => { throw conversationRequestError(502, 'Bad Gateway') })
    window.dispatchEvent(new Event('online'))
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(session.state.turnsStatus).toBe('error')

    window.dispatchEvent(new Event('online'))
    await clock.advance(CHAT_EVENT_COALESCE_MS)
    await settle(2)
    expect(session.state.turnsStatus).toBe('ready')
  })
})
