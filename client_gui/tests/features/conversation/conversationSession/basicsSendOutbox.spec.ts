import { describe, expect, it } from 'vitest'
import { conversationRequestError, conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { BASICS_CHAT_A, BASICS_SCOPE, sessionRig } from '@testkit/seed/features/conversation/sessionBasicsHarness'

describe('sending a message', () => {
  it('repairs an explicitly rejected future basis from a fresh read and keeps the request key', async () => {
    const { session, data, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    data.turns[BASICS_CHAT_A] = [turn(1, 'user', 'restored database')]
    failNext('postTurn', conversationRequestError(422, 'based_on_seq 2 is ahead of head_seq 1.'))
    expect(await session.send('after restore')).toBe(true)
    const posts = callsOf('postTurn')
    expect(posts).toHaveLength(2)
    expect(posts[0][1].basedOnSeq).toBe(2)
    expect(posts[1][1]).toMatchObject({ body: 'after restore', basedOnSeq: 1, idempotencyKey: posts[0][1].idempotencyKey })
    expect(callsOf('fetchTurns')).toContainEqual([BASICS_CHAT_A, { limit: 1 }])
    expect(session.state.pending).toHaveLength(0)
  })

  it('leaves a rejected request retryable when the repair read fails and recovers on the retry', async () => {
    const { session, data, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    data.turns[BASICS_CHAT_A] = []
    failNext('postTurn', conversationRequestError(422, 'based_on_seq 2 is ahead of head_seq 0.'))
    failNext('fetchTurns', conversationRequestError(503, 'database unavailable'))
    expect(await session.send('retry after database returns')).toBe(false)
    const failed = session.state.pending[0]
    expect(failed.failure?.detail).toContain('based_on_seq')
    failNext('postTurn', conversationRequestError(422, 'based_on_seq 2 is ahead of head_seq 0.'))
    expect(await session.retry(failed.localId)).toBe(true)
    const posts = callsOf('postTurn')
    expect(posts.map((call) => call[1].idempotencyKey)).toEqual([failed.idempotencyKey, failed.idempotencyKey, failed.idempotencyKey])
    expect(posts.at(-1)?.[1].basedOnSeq).toBe(0)
  })

  it('never changes the basis or the key after an ambiguous stored response is lost', async () => {
    const { session, data, callsOf, once, answerNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    const saved = turn(3, 'user', 'store once')
    once('postTurn', async () => {
      data.turns[BASICS_CHAT_A].push(saved)
      throw new Error('response lost')
    })
    answerNext('postTurn', { turn: saved, headSeq: 3 })
    expect(await session.send('store once')).toBe(true)
    const posts = callsOf('postTurn')
    expect(posts).toHaveLength(2)
    expect(posts[1][1]).toEqual(posts[0][1])
    expect(data.turns[BASICS_CHAT_A].filter((t) => t.body === 'store once')).toHaveLength(1)
    expect(session.state.turns.filter((t) => t.body === 'store once')).toHaveLength(1)
  })

  it.each([401, 403, 409, 422])('does not blindly replay a status %s rejection or discard its diagnostic', async (status) => {
    const { session, callsOf, countOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    const reads = countOf('fetchTurns')
    failNext('postTurn', conversationRequestError(status, 'specific refusal', 'refused'))
    expect(await session.send('keep this draft')).toBe(false)
    expect(callsOf('postTurn')).toHaveLength(1)
    expect(countOf('fetchTurns')).toBe(reads)
    expect(session.state.pending[0].failure).toMatchObject({ status, detail: 'specific refusal', code: 'refused' })
  })

  it('shows the message at once and replaces it with the numbered turn', async () => {
    const { session, callsOf } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    const sending = session.send('  hi  ')
    expect(session.state.pending).toHaveLength(1)
    expect(session.timeline.value.at(-1)).toMatchObject({ kind: 'message', pending: true })
    expect(await sending).toBe(true)
    expect(callsOf('postTurn')).toContainEqual([BASICS_CHAT_A, expect.objectContaining({ body: 'hi', basedOnSeq: 2 })])
    expect(session.state.pending).toEqual([])
    expect(session.state.turns.at(-1)?.body).toBe('hi')
  })

  it('keeps a failed message with a retry that reuses the same key', async () => {
    const { session, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    failNext('postTurn', conversationRequestError(422, 'corrupted body'))
    expect(await session.send('hi')).toBe(false)
    expect(callsOf('postTurn')).toHaveLength(1)
    const failed = session.state.pending[0]
    expect(failed.failed).toBe(true)
    // The refusal is a line of the chat history that the server recorded: no notice above the composer.
    expect(session.state.notice).toBeNull()
    expect(session.state.activities.filter((a) => a.kind === 'status')).toMatchObject([
      { code: 'send_failed', tone: 'danger', text: 'corrupted body', chatError: true }])
    expect(callsOf('recordChatError')).toContainEqual([BASICS_CHAT_A, expect.objectContaining({ code: 'send_failed', message: 'corrupted body' })])
    expect(await session.retry(failed.localId)).toBe(true)
    expect(callsOf('postTurn')[1][1].idempotencyKey).toBe(failed.idempotencyKey)
    expect(session.state.pending).toEqual([])
  })

  it('keeps a failed message in its place with its reason and lands a later message below it', async () => {
    const { session, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    failNext('postTurn', conversationRequestError(422, 'corrupted body'))
    expect(await session.send('first')).toBe(false)
    const failed = session.state.pending[0]
    expect(failed).toMatchObject({ failed: true, basedOnSeq: 2, failure: { reason: 'rejected', status: 422 } })
    expect(await session.send('second')).toBe(true)
    const keys = session.timeline.value.map((item) => item.key)
    const second = session.state.turns.find((t) => t.body === 'second')!
    expect(keys.indexOf(`local:${failed.localId}`)).toBeGreaterThan(keys.indexOf('turn:2'))
    expect(keys.indexOf(`local:${failed.localId}`)).toBeLessThan(keys.indexOf(`turn:${second.seq}`))
    const bubble = session.timeline.value.find((item) => item.key === `local:${failed.localId}`)
    expect(bubble).toMatchObject({ failed: true, failure: { reason: 'rejected', status: 422 } })
    // A retry is a new send: the reason goes, and the accepted message takes its server seq (the end).
    expect(await session.retry(failed.localId)).toBe(true)
    expect(session.state.pending).toEqual([])
    expect(session.state.turns.map((t) => t.body).slice(-2)).toEqual(['second', 'first'])
  })

  it('retries a transient failure itself', async () => {
    const { session, callsOf, failNext } = sessionRig()
    await session.setScope(BASICS_SCOPE)
    failNext('postTurn', conversationRequestError(503))
    expect(await session.send('hi')).toBe(true)
    expect(callsOf('postTurn')).toHaveLength(2)
  })
})
