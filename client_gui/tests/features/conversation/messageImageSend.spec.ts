import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession, readStoredSends } from '@/features/conversation/conversationSession'
import { draftUserId, type DraftSendSnapshot } from '@/features/conversation/drafts'
import { ConversationRequestError, type PostTurnInput } from '@/features/conversation/api'
import { SEND_RETRY_MAX } from '@/features/conversation/sessionContract'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The ids of the message images ride the send pipeline (bubble, retry, reload record, first message of a new chat) and
// reach POST /conversation/turn as `images: [image_id…]`, under one idempotency key.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const NEW_CHAT = 'p.m.0001.0010-CH'
const ID1 = `img_${'1'.repeat(32)}`
const ID2 = `img_${'2'.repeat(32)}`

async function setup(init: Partial<ConversationFakeData> = {}) {
  const fake = createConversationSourceFake({
    chats: [{ id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' }],
    turns: { [A]: [conversationTurn(1, 'user', 'look', '2026-10-06T08:02:00Z')] },
    ...init,
  })
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => '새 대화' })
  await session.setScope(SCOPE)
  await settle()
  const posts = () => fake.calls.filter((call) => call.method === 'postTurn').map((call) => call.args as [string, PostTurnInput])
  const creates = () => fake.calls.filter((call) => call.method === 'createChat')
  const refuse = (method: 'postTurn' | 'createChat', status: number, message: string) =>
    fake.once(method, async () => { throw conversationRequestError(status, message) })
  return { ...fake, session, start, posts, creates, refuse }
}

const snapshotOf = (images: string[], body = 'look at this'): DraftSendSnapshot => ({
  owner: { userId: draftUserId(), projectId: 'p', groupId: SCOPE.groupId, intentId: '', chatId: A }, body, revision: 0, images,
})

describe('message images in the send', () => {
  it('posts the image ids with the turn in the chat that is open', async () => {
    const { session, posts } = await setup()
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID1, ID2]))).toBe(true)
    await settle()
    expect(posts()).toHaveLength(1)
    expect(posts()[0][0]).toBe(A)
    expect(posts()[0][1]).toMatchObject({ body: 'look at this', images: [ID1, ID2] })
  })

  it('a text message posts no images field', async () => {
    const { session, posts } = await setup()
    await session.send('just text')
    await settle()
    expect(posts()[0][1]).not.toHaveProperty('images')
  })

  it('keeps the ids on the pending bubble and in the reload record while the server has not answered', async () => {
    const { session, once } = await setup()
    const gate = deferred<void>()
    once('postTurn', async (_id: string, input: { body: string }) => {
      await gate.promise
      return { turn: conversationTurn(2, 'user', input.body, '2026-10-06T10:00:00Z'), headSeq: 2 }
    })
    const sending = session.send('look at this', undefined, undefined, snapshotOf([ID1]))
    expect(session.state.pending[0]).toMatchObject({ body: 'look at this', images: [ID1] })
    expect(readStoredSends(draftUserId(), 'p')[0]).toMatchObject({ chatId: A, images: [ID1] })
    gate.resolve()
    expect(await sending).toBe(true)
    expect(readStoredSends(draftUserId(), 'p')).toEqual([])
  })

  it('a retry after a failed send posts the same images under the same idempotency key', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID1]))).toBe(false)
    const failed = session.state.pending[0]
    expect(failed).toMatchObject({ failed: true, images: [ID1] })
    expect(await session.retry(failed.localId)).toBe(true)
    await settle()
    expect(posts()).toHaveLength(2)
    expect(posts()[1][1]).toMatchObject({ idempotencyKey: posts()[0][1].idempotencyKey, images: [ID1] })
  })

  it('sending the same text again after a failure reuses the failed bubble with its images', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    await session.send('look at this', undefined, undefined, snapshotOf([ID1]))
    await session.send('look at this', undefined, undefined, snapshotOf([ID1]))
    await settle()
    expect(posts()[1][1]).toMatchObject({ idempotencyKey: posts()[0][1].idempotencyKey, images: [ID1] })
  })

  it('the same text with another image after a refused send posts the current image, under a new key (A → B)', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID1]))).toBe(false)
    const refused = session.state.pending[0]
    expect(refused).toMatchObject({ failed: true, images: [ID1] })
    // the user took A out and attached B, the text stayed
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID2]))).toBe(true)
    await settle()
    expect(posts()).toHaveLength(2)
    const second = posts()[1][1]
    expect(second.images).toEqual([ID2])
    expect(second.idempotencyKey).not.toBe(posts()[0][1].idempotencyKey)
    // the failed bubble of the old attempt is gone, and no stored reload record of it is left to send A again
    expect(session.state.pending.some((p) => p.localId === refused.localId)).toBe(false)
    expect(session.state.pending.filter((p) => p.failed)).toEqual([])
    expect(readStoredSends(draftUserId(), 'p')).toEqual([])
  })

  it('the same text after a refused send, with its image taken out, posts no images (A → none)', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    await session.send('look at this', undefined, undefined, snapshotOf([ID1]))
    const noImages: DraftSendSnapshot = { ...snapshotOf([]), images: undefined }
    expect(await session.send('look at this', undefined, undefined, noImages)).toBe(true)
    await settle()
    expect(posts()).toHaveLength(2)
    expect(posts()[1][1]).not.toHaveProperty('images')
    expect(posts()[1][1].idempotencyKey).not.toBe(posts()[0][1].idempotencyKey)
    expect(session.state.pending.filter((p) => p.failed)).toEqual([])
  })

  it('the same text after a failed send, with an image added, posts the current images (none → A)', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    await session.send('look at this')
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID1]))).toBe(true)
    await settle()
    expect(posts()[1][1]).toMatchObject({ images: [ID1] })
    expect(posts()[1][1].idempotencyKey).not.toBe(posts()[0][1].idempotencyKey)
  })

  it('an unanswered send (no refusal) followed by the same text with another image also sends the current image', async () => {
    const { session, posts, once } = await setup()
    // The answer is lost on the first send and every automatic replay, not only on the first attempt.
    for (let attempt = 0; attempt <= SEND_RETRY_MAX; attempt++) {
      once('postTurn', async () => { throw new ConversationRequestError('timeout', null, null) })
    }
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID1]))).toBe(false)
    expect(posts()).toHaveLength(SEND_RETRY_MAX + 1)
    expect(posts().map(([, post]) => post.images)).toEqual(Array.from({ length: SEND_RETRY_MAX + 1 }, () => [ID1]))
    expect(new Set(posts().map(([, post]) => post.idempotencyKey)).size).toBe(1)
    expect(readStoredSends(draftUserId(), 'p')).toHaveLength(1)
    const before = posts().length
    expect(await session.send('look at this', undefined, undefined, snapshotOf([ID2]))).toBe(true)
    await settle()
    expect(posts()[before][1].images).toEqual([ID2])
    expect(session.state.pending.filter((p) => p.failed)).toEqual([])
    expect(readStoredSends(draftUserId(), 'p')).toEqual([])
  })

  it('two messages of images alone that failed both stay, and each is sent again as itself', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    expect(await session.send('', undefined, undefined, snapshotOf([ID1], ''))).toBe(false)
    refuse('postTurn', 422, 'bad')
    expect(await session.send('', undefined, undefined, snapshotOf([ID2], ''))).toBe(false)
    const failed = session.state.pending.filter((p) => p.failed)
    expect(failed.map((p) => p.images)).toEqual([[ID1], [ID2]])
    for (const item of failed) expect(await session.retry(item.localId)).toBe(true)
    await settle()
    expect(posts().slice(2).map(([, post]) => [post.body, post.images, post.idempotencyKey]))
      .toEqual(failed.map((p) => ['', p.images, p.idempotencyKey]))
    expect(session.state.pending).toEqual([])
  })

  it('images alone sent again after a failure reuse the failed bubble; nothing at all is not sent', async () => {
    const { session, posts, refuse } = await setup()
    expect(await session.send('', undefined, undefined, { ...snapshotOf([], ''), images: undefined })).toBe(false)
    expect(posts()).toEqual([])
    refuse('postTurn', 422, 'bad')
    await session.send('', undefined, undefined, snapshotOf([ID1], ''))
    expect(session.timeline.value.at(-1)).toMatchObject({ kind: 'message', failed: true,
      turn: { body: '', images: [{ imageId: ID1, url: `/api/v1/flows/${SCOPE.groupId}/message-images/${ID1}/content` }] } })
    expect(await session.send('', undefined, undefined, snapshotOf([ID1], ''))).toBe(true)
    expect(posts()[1][1].idempotencyKey).toBe(posts()[0][1].idempotencyKey)
  })

  it('a refused send is tried again with its bubble button using its own images (the bubble keeps A until replaced)', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422, 'bad')
    await session.send('look at this', undefined, undefined, snapshotOf([ID1, ID2]))
    // the same images again, in the same order: the failed bubble is the message
    await session.send('look at this', undefined, undefined, snapshotOf([ID1, ID2]))
    expect(posts()[1][1]).toMatchObject({ idempotencyKey: posts()[0][1].idempotencyKey, images: [ID1, ID2] })
    // the same ids in another order are another message
    refuse('postTurn', 422, 'bad')
    await session.send('other', undefined, undefined, snapshotOf([ID1, ID2], 'other'))
    await session.send('other', undefined, undefined, snapshotOf([ID2, ID1], 'other'))
    expect(posts()[3][1].images).toEqual([ID2, ID1])
    expect(posts()[3][1].idempotencyKey).not.toBe(posts()[2][1].idempotencyKey)
  })
})

describe('first message of a new chat (no chat yet)', () => {
  const newChatOwner = (start: Awaited<ReturnType<typeof setup>>['start']) =>
    ({ userId: draftUserId(), ...SCOPE, intentId: start.draftIntentId.value!, chatId: null })

  it('creates the chat, then posts the first message with its images', async () => {
    const { start, posts, creates, session } = await setup({ chats: [], turns: {} })
    expect(start.isDraft.value).toBe(true)
    expect(await start.send('첫 메시지', { owner: newChatOwner(start), body: '첫 메시지', revision: 0, images: [ID1] })).toBe(true)
    await settle()
    expect(creates()).toHaveLength(1)
    expect(posts()[0][0]).toBe(NEW_CHAT)
    expect(posts()[0][1]).toMatchObject({ body: '첫 메시지', images: [ID1] })
    expect(session.state.activeChatId).toBe(NEW_CHAT)
  })

  it('shows the first message at once and keeps its images in the reload record until the chat is made', async () => {
    const { start, source, once, posts, session } = await setup({ chats: [], turns: {} })
    const gate = deferred<void>()
    once('createChat', async (...args: unknown[]) => {
      await gate.promise
      return (source.createChat as (...a: unknown[]) => Promise<unknown>)(...args)
    })
    const sending = start.send('첫 메시지', { owner: newChatOwner(start), body: '첫 메시지', revision: 0, images: [ID1, ID2] })
    await settle()
    expect(session.state.pending[0]).toMatchObject({ body: '첫 메시지', images: [ID1, ID2] })
    expect(readStoredSends(draftUserId(), 'p')[0]).toMatchObject({ chatId: null, images: [ID1, ID2] })
    gate.resolve()
    expect(await sending).toBe(true)
    expect(posts()[0][0]).toBe(NEW_CHAT)
    expect(posts()[0][1]).toMatchObject({ images: [ID1, ID2] })
  })

  it('a failed first message is tried again with its images', async () => {
    const { start, posts, session, refuse } = await setup({ chats: [], turns: {} })
    refuse('createChat', 500, 'down')
    expect(await start.send('첫 메시지', { owner: newChatOwner(start), body: '첫 메시지', revision: 0, images: [ID1] })).toBe(false)
    await settle()
    const failed = session.state.pending.find((p) => p.failed)
    expect(failed).toMatchObject({ body: '첫 메시지', images: [ID1] })
    expect(posts()).toEqual([])
    expect(await start.retry(failed!.localId)).toBe(true)
    await settle()
    expect(posts()[0][0]).toBe(NEW_CHAT)
    expect(posts()[0][1]).toMatchObject({ body: '첫 메시지', images: [ID1] })
  })

  it.each([
    ['a server error (500), the first one first', 500, 0],
    ['a server error (500), the last one first', 500, 1],
    ['refused for good (422), the first one first', 422, 0],
  ])('failed first messages of images alone both stay and are each sent again to the one chat made: %s', async (_case, status, index) => {
    const { start, posts, session, refuse } = await setup({ chats: [], turns: {} })
    const owner = newChatOwner(start)
    expect(await start.send('')).toBe(false)
    refuse('createChat', status, 'down')
    expect(await start.send('', { owner, body: '', revision: 0, images: [ID1] })).toBe(false)
    refuse('createChat', status, 'down')
    expect(await start.send('', { owner, body: '', revision: 0, images: [ID2] })).toBe(false)
    await settle()
    const failed = session.state.pending.filter((p) => p.failed)
    expect(failed.map((p) => p.images)).toEqual([[ID1], [ID2]])
    const again = failed[index]
    const left = failed[1 - index]
    expect(await start.retry(again.localId)).toBe(true)
    await settle()
    // The screen is on the chat made; the other message shows there, still failed, and was not sent by itself.
    expect(session.state.activeChatId).toBe(NEW_CHAT)
    expect(posts()).toHaveLength(1)
    expect(session.state.pending).toMatchObject([{ localId: left.localId, images: left.images, failed: true }])
    expect(await start.retry(left.localId)).toBe(true)
    await settle()
    expect(posts().map(([chatId, post]) => [chatId, post.body, post.images, post.idempotencyKey]))
      .toEqual([again, left].map((p) => [NEW_CHAT, '', p.images, p.idempotencyKey]))
    expect(session.state.pending).toEqual([])
    expect(readStoredSends(draftUserId(), 'p')).toEqual([])
  })

  it('a failed first message sent again with another image posts the current image, not the old one (A → B)', async () => {
    const { start, posts, session, refuse } = await setup({ chats: [], turns: {} })
    refuse('createChat', 422, 'bad')
    const owner = newChatOwner(start)
    expect(await start.send('첫 메시지', { owner, body: '첫 메시지', revision: 0, images: [ID1] })).toBe(false)
    await settle()
    expect(session.state.pending.find((p) => p.failed)).toMatchObject({ images: [ID1] })
    expect(await start.send('첫 메시지', { owner, body: '첫 메시지', revision: 0, images: [ID2] })).toBe(true)
    await settle()
    expect(posts()).toHaveLength(1)
    expect(posts()[0][0]).toBe(NEW_CHAT)
    expect(posts()[0][1]).toMatchObject({ body: '첫 메시지', images: [ID2] })
    expect(session.state.pending.filter((p) => p.failed)).toEqual([])
  })
})
