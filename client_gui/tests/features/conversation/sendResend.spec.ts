import { describe, expect, it, onTestFinished } from 'vitest'
import { SEND_RESEND_DELAYS_MS, SEND_RETRY_MAX } from '@/features/conversation/conversationSession'
import { setConnectionLost } from '@shared/connectionStatus'
import { conversationRequestError } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openPanel } from '@testkit/seed/features/conversation/recoveryPanel'
import { RECOVERY_CHAT_A, RECOVERY_CHAT_B, recoveryCallsOf, type Failure } from '@testkit/seed/features/conversation/recoverySession'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// One try is the send and its immediate replays.
const POSTS_PER_TRY = SEND_RETRY_MAX + 1

/** Only storing messages fails: every other request answers, so each failure is followed by a "connection is back" signal. */
async function openWithSendsCut() {
  const clock = fakeClock()
  const post: Failure = { error: conversationRequestError(503, 'database unavailable') }
  const panel = await openPanel({}, { withoutComposer: true, failing: { postTurn: post } })
  const posts = () => recoveryCallsOf(panel.calls, 'postTurn')
  const signal = async (name = 'fg:connection_recovered') => {
    window.dispatchEvent(new Event(name))
    await settle(2)
  }
  const pass = async (ms: number) => {
    await clock.advance(ms)
    await settle(2)
  }
  const bubble = () => panel.wrapper.get('[data-test="tl-not-sent"]').text()
  return { ...panel, post, posts, signal, pass, bubble }
}

describe('a message whose send is cut off is sent again by itself', () => {
  it('waits 5, 10, 20 and 30 s whatever the connection signals say, then stays failed with its retry', async () => {
    const { session, wrapper, posts, signal, pass, bubble, post } = await openWithSendsCut()
    expect(await session.send('hello again')).toBe(false)
    await settle(2)
    expect(SEND_RESEND_DELAYS_MS).toEqual([5000, 10000, 20000, 30000])
    for (const [tries, delay] of SEND_RESEND_DELAYS_MS.entries()) {
      await signal()
      expect(posts()).toHaveLength(POSTS_PER_TRY * (tries + 1))
      expect(bubble()).toBe(`${delay / 1000}초 뒤 재전송`)
      await pass(delay - 1000)
      expect(posts()).toHaveLength(POSTS_PER_TRY * (tries + 1))
      expect(bubble()).toBe('1초 뒤 재전송')
      await pass(1000)
      expect(posts()).toHaveLength(POSTS_PER_TRY * (tries + 2))
    }
    const limit = POSTS_PER_TRY * (SEND_RESEND_DELAYS_MS.length + 1)
    expect(bubble()).toBe('전송 실패')
    expect(session.startStop.value).toBe('none')
    await pass(10 * 60_000)
    await signal()
    await signal('online')
    expect(posts()).toHaveLength(limit)
    expect(wrapper.findAll('[data-code="send_failed"]')).toHaveLength(0)

    post.error = null
    await wrapper.get('[data-test="tl-retry"]').trigger('click')
    await settle(2)
    expect(posts()).toHaveLength(limit + 1)
    expect(new Set(posts().map((call) => (call.args[1] as { idempotencyKey: string }).idempotencyKey)).size).toBe(1)
    expect(session.state.pending).toEqual([])
  })

  it('a retry by the user starts the waits over', async () => {
    const { session, posts, pass, bubble, wrapper } = await openWithSendsCut()
    await session.send('hello again')
    await pass(5000)
    expect(bubble()).toBe('10초 뒤 재전송')
    await wrapper.get('[data-test="tl-retry"]').trigger('click')
    await settle(2)
    expect(posts()).toHaveLength(POSTS_PER_TRY * 3)
    expect(bubble()).toBe('5초 뒤 재전송')
  })

  it('stop ends the wait: the message stays failed and no signal sends it', async () => {
    const { session, posts, signal, pass, bubble } = await openWithSendsCut()
    await session.send('hello again')
    await settle(2)
    expect(session.startStop.value).toBe('available')
    await session.stopRun()
    await settle(2)
    expect(session.startStop.value).toBe('none')
    expect(bubble()).toBe('전송 실패')
    await pass(10 * 60_000)
    await signal()
    expect(posts()).toHaveLength(POSTS_PER_TRY)
    expect(session.state.pending).toMatchObject([{ body: 'hello again', failed: true }])
  })

  it('does not use up its tries while the server is unreachable, and goes once it is back', async () => {
    onTestFinished(() => setConnectionLost(false))
    const { session, posts, signal, pass, bubble, post } = await openWithSendsCut()
    await session.send('hello again')
    setConnectionLost(true)
    await pass(10 * 60_000)
    expect(posts()).toHaveLength(POSTS_PER_TRY)
    expect(bubble()).toBe('다시 연결하는 중…')
    post.error = null
    setConnectionLost(false)
    await signal()
    expect(posts()).toHaveLength(POSTS_PER_TRY + 1)
    expect(session.state.pending).toEqual([])
  })

  it('a message whose time passed while another chat was open goes when its chat is opened again', async () => {
    const { session, posts, pass, post } = await openWithSendsCut()
    await session.send('hello again')
    await session.selectChat(RECOVERY_CHAT_B)
    await pass(60_000)
    expect(posts()).toHaveLength(POSTS_PER_TRY)
    post.error = null
    await session.selectChat(RECOVERY_CHAT_A)
    await settle(2)
    expect(posts()).toHaveLength(POSTS_PER_TRY + 1)
    expect(posts().at(-1)?.args[0]).toBe(RECOVERY_CHAT_A)
    expect(session.state.pending).toEqual([])
  })
})
