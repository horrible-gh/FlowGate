import { beforeEach, describe, expect, it } from 'vitest'
import { OUTBOX_TTL_MS, outboxStorageKey, SEND_RETRY_MAX, type StoredSend } from '@/features/conversation/conversationSession'
import { draftUserId } from '@/features/conversation/drafts'
import { conversationRequestError, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { SEND_CHAT, SEND_SCOPE, setupSend, signInAs, sourceWithChat, storedSends } from '@testkit/seed/features/conversation/sendFlowSetup'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// Every send the server has not confirmed yet is kept per user in localStorage so a reload brings it back (sent again
// with the same key, or failed with its retry) — never for another user, never past its TTL, and never by creating a
// chat on reload.
beforeEach(() => signInAs('alice'))

describe('unconfirmed sends survive a reload', () => {
  it('a send still on its way comes back sending in a fresh session and is sent again with the same key', async () => {
    const fake = sourceWithChat()
    const first = await setupSend(fake)
    fake.once('postTurn', () => new Promise(() => {}))
    void first.start.send('끊긴 메시지')
    await settle()
    const [item] = first.session.state.pending
    expect(storedSends()).toMatchObject([{ chatId: SEND_CHAT, phase: 'sending', idempotencyKey: item.idempotencyKey, basedOnSeq: 1, body: '끊긴 메시지' }])
    first.session.dispose()

    const gate = deferred()
    fake.once('postTurn', async (chatId: string, input: unknown) => {
      await gate.promise
      return fake.source.postTurn(chatId, input as never)
    })
    const second = await setupSend(fake)
    expect(second.session.state.activeChatId).toBe(SEND_CHAT)
    expect(second.session.state.pending).toMatchObject([{ localId: item.localId, idempotencyKey: item.idempotencyKey, failed: false }])
    expect(second.session.timeline.value.at(-1)).toMatchObject({ kind: 'message', pending: true })
    expect(second.posts()).toHaveLength(2)
    expect(second.posts()[1][0]).toBe(SEND_CHAT)
    expect(second.posts()[1][1]).toMatchObject({ idempotencyKey: item.idempotencyKey, body: '끊긴 메시지', basedOnSeq: 1 })
    gate.resolve()
    await settle()
    expect(second.session.state.pending).toEqual([])
    expect(second.session.state.turns.map((t) => t.body)).toContain('끊긴 메시지')
    expect(storedSends()).toEqual([])
    second.session.dispose()
  })

  it('a message of images alone still on its way comes back and is sent again with its images', async () => {
    const image = `img_${'1'.repeat(32)}`
    const fake = sourceWithChat()
    const first = await setupSend(fake)
    fake.once('postTurn', () => new Promise(() => {}))
    void first.start.send('', { owner: { userId: draftUserId(), ...SEND_SCOPE, intentId: first.start.draftIntentId.value!, chatId: SEND_CHAT },
      body: '', revision: 0, images: [image] })
    await settle()
    const [item] = first.session.state.pending
    first.session.dispose()

    const second = await setupSend(fake)
    await settle()
    expect(second.posts()).toHaveLength(2)
    expect(second.posts()[1][1]).toMatchObject({ idempotencyKey: item.idempotencyKey, body: '', images: [image] })
    expect(storedSends()).toEqual([])
    second.session.dispose()
  })

  it('a send that had failed (retries used up) comes back failed, is not sent by the reload, and retries with its key', async () => {
    const fake = sourceWithChat()
    const first = await setupSend(fake)
    for (let i = 0; i <= SEND_RETRY_MAX; i++) first.refuse('postTurn', 503, 'down')
    expect(await first.start.send('실패')).toBe(false)
    const [item] = first.session.state.pending
    expect(storedSends()).toMatchObject([{ chatId: SEND_CHAT, phase: 'failed', idempotencyKey: item.idempotencyKey }])
    first.session.dispose()
    const posted = first.posts().length

    const second = await setupSend(fake)
    expect(second.posts()).toHaveLength(posted)
    expect(second.session.state.pending).toMatchObject([{ localId: item.localId, failed: true }])
    expect(await second.start.retry(item.localId)).toBe(true)
    expect(second.posts().at(-1)![1].idempotencyKey).toBe(item.idempotencyKey)
    expect(storedSends()).toEqual([])
    second.session.dispose()
  })

  it('a refusal for good (422) is no longer kept: the bubble stays with its retry, a reload does not bring it back', async () => {
    const fake = sourceWithChat()
    const first = await setupSend(fake)
    first.refuse('postTurn', 422, 'invalid')
    expect(await first.start.send('거부')).toBe(false)
    expect(first.session.state.pending).toMatchObject([{ body: '거부', failed: true }])
    expect(storedSends()).toEqual([])
    first.session.dispose()
    const second = await setupSend(fake)
    expect(second.session.state.pending).toEqual([])
    second.session.dispose()
  })

  it('a first message whose chat was never confirmed made comes back failed in its draft; no chat is created by the reload', async () => {
    const fake = sourceWithChat()
    const first = await setupSend(fake)
    first.start.startNew()
    fake.once('createChat', () => new Promise(() => {}))
    void first.start.send('생성 중 새로고침')
    await settle()
    const [item] = first.session.state.pending
    const intent = first.creates()[0][2].clientRequestId
    expect(storedSends()).toMatchObject([{ chatId: null, phase: 'creating' }])
    first.session.dispose()

    const second = await setupSend(fake)
    expect(second.creates()).toHaveLength(1)
    // The draft stays open on the message instead of the newest chat.
    expect(second.start.isDraft.value).toBe(true)
    expect(second.session.state.activeChatId).toBeNull()
    expect(second.session.state.pending).toMatchObject([{ localId: item.localId, body: '생성 중 새로고침', failed: true }])
    expect(storedSends()).toMatchObject([{ chatId: null, phase: 'failed' }])
    expect(second.posts()).toEqual([])

    expect(await second.start.retry(item.localId)).toBe(true)
    expect(second.creates()[1][2].clientRequestId).toBe(intent)
    expect(second.posts()).toHaveLength(1)
    expect(second.posts()[0][1].idempotencyKey).toBe(item.idempotencyKey)
    expect(storedSends()).toEqual([])
    second.session.dispose()
  })

  it('a first message whose chat was made before the reload is sent to that chat again with its key', async () => {
    const fake = createConversationSourceFake()
    const first = await setupSend(fake)
    fake.once('fetchTurns', () => new Promise(() => {}))
    void first.start.send('로딩 중 새로고침')
    await settle()
    const [item] = first.session.state.pending
    const chatId = first.session.state.activeChatId!
    expect(storedSends()).toMatchObject([{ chatId, phase: 'loading' }])
    first.session.dispose()

    const second = await setupSend(fake)
    await settle()
    expect(second.creates()).toHaveLength(1)
    expect(second.posts()).toHaveLength(1)
    expect(second.posts()[0][0]).toBe(chatId)
    expect(second.posts()[0][1]).toMatchObject({ idempotencyKey: item.idempotencyKey })
    expect(second.session.state.activeChatId).toBe(chatId)
    expect(second.session.state.turns.map((t) => t.body)).toEqual(['로딩 중 새로고침'])
    expect(second.session.state.pending).toEqual([])
    expect(storedSends()).toEqual([])
    second.session.dispose()
  })

  it.each([500, 422])('a failed first message left when another one made the chat comes back failed in that chat (create answered %i)', async (status) => {
    const [one, two] = ['1', '2'].map((n) => `img_${n.repeat(32)}`)
    const fake = createConversationSourceFake()
    const first = await setupSend(fake)
    const owner = { userId: draftUserId(), ...SEND_SCOPE, intentId: first.start.draftIntentId.value!, chatId: null }
    for (const image of [one, two]) {
      first.refuse('createChat', status, 'down')
      expect(await first.start.send('', { owner, body: '', revision: 0, images: [image] })).toBe(false)
    }
    const [sent, left] = first.session.state.pending
    expect(await first.start.retry(sent.localId)).toBe(true)
    const chatId = first.session.state.activeChatId!
    expect(storedSends()).toMatchObject([{ localId: left.localId, chatId, phase: 'failed', images: [two] }])
    first.session.dispose()

    const second = await setupSend(fake)
    expect(second.session.state.activeChatId).toBe(chatId)
    expect(second.posts()).toHaveLength(1)
    expect(second.session.state.pending).toMatchObject([{ localId: left.localId, failed: true, images: [two] }])
    expect(await second.start.retry(left.localId)).toBe(true)
    expect(second.posts()[1]).toMatchObject([chatId, { idempotencyKey: left.idempotencyKey, body: '', images: [two] }])
    expect(storedSends()).toEqual([])
    second.session.dispose()
  })

  it('another user never sees or sends them; their owner does after signing in again', async () => {
    const fake = sourceWithChat()
    const first = await setupSend(fake)
    fake.once('postTurn', () => new Promise(() => {}))
    void first.start.send('alice 메시지')
    await settle()
    const [item] = first.session.state.pending
    first.session.dispose()

    signInAs('bob')
    const bob = await setupSend(fake)
    expect(bob.session.state.pending).toEqual([])
    expect(bob.posts()).toHaveLength(1)
    expect(storedSends('bob')).toEqual([])
    expect(storedSends('alice')).toHaveLength(1)
    bob.session.dispose()

    signInAs('alice')
    const again = await setupSend(fake)
    await settle()
    expect(again.posts()).toHaveLength(2)
    expect(again.posts()[1][1].idempotencyKey).toBe(item.idempotencyKey)
    expect(storedSends('alice')).toEqual([])
    again.session.dispose()
  })

  it('a sign-out during the send leaves it kept for its user instead of marking it failed there', async () => {
    const fake = sourceWithChat()
    const x = await setupSend(fake)
    const post = deferred()
    fake.once('postTurn', async () => {
      await post.promise
      throw conversationRequestError(503, 'down')
    })
    const sending = x.start.send('로그아웃')
    await settle()
    signInAs('bob')
    post.resolve()
    expect(await sending).toBe(false)
    expect(x.posts()).toHaveLength(1)
    expect(storedSends('alice')).toMatchObject([{ phase: 'sending', body: '로그아웃' }])
    x.session.dispose()
  })

  it('entries past the TTL are dropped (every user) and never sent', async () => {
    const old = new Date(Date.now() - OUTBOX_TTL_MS - 60_000).toISOString()
    const entry = (user: string, localId: string): StoredSend => ({
      localId, idempotencyKey: localId, body: `${user} 오래됨`, basedOnSeq: 1, createdAt: old, projectId: 'p', groupId: SEND_SCOPE.groupId,
      chatId: SEND_CHAT, intentId: null, createIntentId: null, phase: 'sending', providerId: 'opus',
    })
    localStorage.setItem(outboxStorageKey('alice', 'p'), JSON.stringify([entry('alice', 'sess_old_alice')]))
    localStorage.setItem(outboxStorageKey('carol', 'p'), JSON.stringify([entry('carol', 'sess_old_carol')]))
    const x = await setupSend(sourceWithChat())
    await settle()
    expect(x.posts()).toEqual([])
    expect(x.session.state.pending).toEqual([])
    expect(localStorage.getItem(outboxStorageKey('alice', 'p'))).toBeNull()
    expect(localStorage.getItem(outboxStorageKey('carol', 'p'))).toBeNull()
    x.session.dispose()
  })
})
