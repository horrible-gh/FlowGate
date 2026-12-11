import { describe, expect, it, onTestFinished } from 'vitest'
import { setConnectionLost } from '@shared/connectionStatus'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openPanel } from '@testkit/seed/features/conversation/recoveryPanel'
import { RECOVERY_CHAT_A, recoveryCallsOf, type Failure, type SourceFake } from '@testkit/seed/features/conversation/recoverySession'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const unavailable = () => conversationRequestError(503, 'database unavailable')

async function advance(clock: FakeClock, ms: number): Promise<void> {
  await clock.advance(ms)
  await settle(2)
}

describe('the conversation panel heals itself', () => {
  it('reads a chat list that failed as the Flow opened again after 5 s with no signal, and opens the newest chat', async () => {
    const clock = fakeClock()
    const { session, calls } = await openPanel({}, {
      withoutComposer: true,
      before: (fake: SourceFake) => {
        fake.once('listChats', async () => { throw unavailable() })
        fake.once('listChats', async () => { throw unavailable() })
      },
    })
    expect(session.state.chatsStatus).toBe('error')
    expect(session.state.activeChatId).toBeNull()

    await advance(clock, 5000)
    expect(recoveryCallsOf(calls, 'listChats')).toHaveLength(2)
    expect(session.state.chatsStatus).toBe('error')

    await advance(clock, 10000)
    expect(recoveryCallsOf(calls, 'listChats')).toHaveLength(3)
    expect(session.state.chatsStatus).toBe('ready')
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_A)
    expect(session.state.turnsStatus).toBe('ready')

    // Healthy: nothing more is read.
    await advance(clock, 5 * 60_000)
    expect(recoveryCallsOf(calls, 'listChats')).toHaveLength(3)
  })

  it('opens an open chat whose read failed again after 5 s with no signal', async () => {
    const clock = fakeClock()
    const { session, calls } = await openPanel({}, {
      withoutComposer: true,
      before: (fake: SourceFake) => fake.once('fetchTurns', async () => { throw conversationRequestError(503, 'Service Unavailable') }),
    })
    expect(session.state.activeChatId).toBe(RECOVERY_CHAT_A)
    expect(session.state.turnsStatus).toBe('error')
    await advance(clock, 5000)
    expect(session.state.turnsStatus).toBe('ready')
    expect(recoveryCallsOf(calls, 'fetchTurns').length).toBeGreaterThanOrEqual(2)
  })

  it('says it is reconnecting instead of showing the list failure while the server is unreachable', async () => {
    fakeClock()
    onTestFinished(() => setConnectionLost(false))
    const { wrapper } = await openPanel({}, { withoutComposer: true, failing: { listChats: { error: unavailable() } } })
    expect(wrapper.text()).toContain('채팅 목록을 불러오지 못했습니다')

    setConnectionLost(true)
    await settle()
    expect(wrapper.text()).not.toContain('채팅 목록을 불러오지 못했습니다')
    expect(wrapper.text()).toContain('다시 연결하는 중')
  })

  it('sends a message cut off by the outage again by itself when the connection is back, under the same key', async () => {
    const clock = fakeClock()
    const post: Failure = { error: unavailable() }
    const { session, data, calls } = await openPanel({}, { withoutComposer: true, failing: { postTurn: post } })
    expect(session.state.turnsStatus).toBe('ready')

    const sending = session.send('typed during outage')
    await advance(clock, 60_000)
    expect(await sending).toBe(false)
    const failed = session.state.pending[0]
    expect(failed.failed).toBe(true)
    const tries = recoveryCallsOf(calls, 'postTurn').length
    expect(tries).toBeGreaterThan(0)

    // The server is back; nobody presses retry.
    post.error = null
    window.dispatchEvent(new Event('fg:connection_recovered'))
    await advance(clock, 1000)

    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(tries + 1)
    expect((recoveryCallsOf(calls, 'postTurn')[tries].args[1] as { idempotencyKey: string }).idempotencyKey).toBe(failed.idempotencyKey)
    expect(session.state.pending).toHaveLength(0)
    expect(data.turns[RECOVERY_CHAT_A].filter((turn) => turn.body === 'typed during outage')).toHaveLength(1)
  })

  it('does not send a message the server refused as invalid again by itself', async () => {
    const clock = fakeClock()
    const post: Failure = { error: conversationRequestError(422, 'refused') }
    const { session, calls } = await openPanel({}, { withoutComposer: true, failing: { postTurn: post } })
    const sending = session.send('refused message')
    await advance(clock, 60_000)
    expect(await sending).toBe(false)
    const tries = recoveryCallsOf(calls, 'postTurn').length
    expect(tries).toBeGreaterThan(0)

    window.dispatchEvent(new Event('fg:connection_recovered'))
    window.dispatchEvent(new Event('online'))
    await advance(clock, 60_000)
    expect(recoveryCallsOf(calls, 'postTurn')).toHaveLength(tries)
    expect(session.state.pending[0]?.failed).toBe(true)
  })
})
