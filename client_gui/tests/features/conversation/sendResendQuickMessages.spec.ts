import { describe, expect, it } from 'vitest'
import type { PostTurnInput } from '@/features/conversation/api'
import { SEND_RESEND_DELAYS_MS } from '@/features/conversation/conversationSession'
import { saveDraftImages } from '@/features/conversation/drafts'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'
import { useQuickMessages } from '@/features/conversation/quickMessages/useQuickMessages'
import { apiFake } from '@testkit/network/apiFake'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { A, B, chats, cut, EMPTY, kept, open } from '@testkit/seed/features/conversation/resendDraftPanel'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The once quick messages sent with a message whose first send failed belong to that message: they turn off when it is
// stored, and go off and on with its chat until then.
describe('the quick messages of a stored resend', () => {
  const ONCE: QuickMessage = { id: 2, title: '짧게', message: '짧게 답해 주세요.', kind: 'once', sortOrder: 1 }
  const TABLE: QuickMessage = { id: 3, title: '표로', message: '표로 정리해 주세요.', kind: 'once', sortOrder: 2 }
  const STICKY: QuickMessage = { id: 4, title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sortOrder: 3 }

  /** The panel with these buttons in the row. `on` = the state of each, `go` opens a chat, `hold` keeps the next POST waiting. */
  async function openRow(rows: QuickMessage[] = [ONCE]) {
    const p = await open(chats(), () => serveComposerReplies(rows))
    await waitUntil(() => p.findAll('conv-quick-btn').length === rows.length)
    const press = (at = 0) => p.findAll('conv-quick-btn')[at].trigger('click')
    const on = () => p.findAll('conv-quick-btn').map((button) => button.attributes('data-state') === 'on')
    const go = async (chatId: string) => { await p.session.selectChat(chatId); await settle(2) }
    const blank = async () => { await p.find('conv-new-btn').trigger('click'); await settle(2) }
    const hold = () => {
      const post = deferred()
      p.once('postTurn', async () => {
        await post.promise
        return { turn: conversationTurn(101, 'user', '저장됨'), headSeq: 101 }
      })
      return async () => { post.resolve(); await settle(2) }
    }
    return { ...p, press, on, go, blank, hold }
  }

  it.each(['질문', ''])('turn off with the typed text "%s", and the same one alone is sent again', async (typed) => {
    const p = await open(chats(), () => serveComposerReplies([ONCE]))
    await waitUntil(() => p.findAll('conv-quick-btn').length === 1)
    const button = () => p.find('conv-quick-btn')
    await button().trigger('click')
    await p.fail(typed)
    expect(button().attributes('data-state')).toBe('on')
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect(p.input().value).toBe('')
    expect(button().attributes('data-state')).toBe('off')
    const sent = p.posts().length
    await button().trigger('click')
    await p.submit()
    expect(p.posts()).toHaveLength(sent + 1)
    expect(p.posts()[sent].idempotencyKey).not.toBe(p.posts()[0].idempotencyKey)
  })

  it.each([
    ['질문', false], ['', false], ['', true],
  ])('with another chat on screen: typed text "%s", turned on again there: %s', async (typed, again) => {
    const p = await open(chats(), () => serveComposerReplies([ONCE]))
    await waitUntil(() => p.findAll('conv-quick-btn').length === 1)
    const button = () => p.find('conv-quick-btn')
    await button().trigger('click')
    await p.fail(typed)
    const post = deferred()
    p.once('postTurn', async () => {
      await post.promise
      return { turn: conversationTurn(101, 'user', '저장됨'), headSeq: 101 }
    })
    await p.retry()
    await p.session.selectChat(B)
    await settle(2)
    expect(button().attributes('data-state')).toBe('off')
    if (again) await button().trigger('click')
    post.resolve()
    await settle(2)
    expect(kept(A)).toEqual(EMPTY)
    expect(button().attributes('data-state')).toBe(again ? 'on' : 'off')
    if (!again) {
      await p.type('B의 글')
      await p.submit()
      expect(p.posts().at(-1)?.body).toBe('B의 글')
    }
    // Back in its chat, the same quick message alone is a new message.
    await p.session.selectChat(A)
    await settle(2)
    expect(button().attributes('data-state')).toBe(again ? 'on' : 'off')
    if (!again) await button().trigger('click')
    const sent = p.posts().length
    await p.submit()
    expect(p.posts()).toHaveLength(sent + 1)
    expect(p.posts()[sent].body).toContain(ONCE.message)
    expect(p.posts().slice(0, sent).map((one) => one.idempotencyKey)).not.toContain(p.posts()[sent].idempotencyKey)
    expect(button().attributes('data-state')).toBe('off')
  })

  it.each([
    ['waits for its resend', '질문'], ['was refused', '질문'], ['waits for its resend', ''],
  ])('stay with the chat of a message that %s (typed text "%s"), and it is sent again as itself', async (state, typed) => {
    const p = await openRow()
    await p.press()
    if (state === 'was refused') {
      await p.type(typed)
      p.once('postTurn', async () => { throw conversationRequestError(422, 'refused') })
      await p.submit()
    } else await p.fail(typed)
    const [first] = p.posts()
    await p.go(B)
    expect(p.on()).toEqual([false])
    await p.type('B의 글')
    await p.submit()
    expect(p.posts().at(-1)?.body).toBe('B의 글')
    await p.go(A)
    expect([p.on(), p.input().value]).toEqual([[true], typed])
    await p.submit()
    expect(p.posts().at(-1)).toMatchObject({ body: first.body, idempotencyKey: first.idempotencyKey })
    expect(p.session.state.pending).toEqual([])
    expect([p.on(), p.input().value]).toEqual([[false], ''])
    await p.go(B)
    await p.go(A)
    expect(p.on()).toEqual([false])
  })

  it.each([false, true])('stay with the chat of a message being sent; turned on in the other chat: %s', async (again) => {
    const p = await openRow()
    await p.press()
    await p.type('질문')
    const store = p.hold()
    await p.submit()
    await p.go(B)
    expect(p.on()).toEqual([false])
    if (again) await p.press()
    else {
      await p.go(A)
      expect(p.on()).toEqual([true])
    }
    await store()
    expect(p.on()).toEqual([again])
    expect(kept(A)).toEqual(EMPTY)
    if (!again) return
    for (const text of ['B의 글', 'B의 다음 글']) {
      await p.type(text)
      await p.submit()
    }
    expect(p.posts().slice(-2).map((post) => post.body.includes(ONCE.message))).toEqual([true, false])
  })

  it.each(['the automatic resend', 'the retry button'])('turn off once stored back in the chat: %s', async (by) => {
    const p = await openRow()
    // From now on: an event older than its listener is not handled.
    const clock = fakeClock(Date.now())
    await p.press()
    await p.fail('질문')
    const tries = p.posts().length
    await p.go(B)
    await clock.advance(SEND_RESEND_DELAYS_MS[0] - 1000)
    await p.go(A)
    expect([p.on(), p.posts().length]).toEqual([[true], tries])
    if (by === 'the retry button') await p.retry()
    else await clock.advance(2000)
    await settle(2)
    expect(p.session.state.pending).toEqual([])
    expect(new Set(p.posts().map((post) => post.idempotencyKey)).size).toBe(1)
    expect([p.on(), p.input().value]).toEqual([[false], ''])
  })

  it('go back and forth between two chats that each have a failed message; one stored leaves those of the other', async () => {
    const p = await openRow([ONCE, TABLE])
    await p.press(0)
    await p.fail('A의 글')
    await p.go(B)
    await p.press(0)
    await p.press(1)
    await p.fail('B의 글')
    for (let round = 0; round < 3; round += 1) {
      await p.go(A)
      expect(p.on()).toEqual([true, false])
      await p.go(B)
      expect(p.on()).toEqual([true, true])
    }
    const store = p.hold()
    await p.retry()
    await p.go(A)
    await store()
    expect(p.on()).toEqual([true, false])
    await p.go(B)
    expect(p.on()).toEqual([false, false])
    await p.go(A)
    expect(p.on()).toEqual([true, false])
  })

  it.each(['text', 'an image'])('turned on in another chat stay on when the message with %s is stored on screen', async (kind) => {
    const image = { imageId: `img_${'7'.repeat(32)}`, mediaType: 'image/png', size: 1, width: 1, height: 1,
      url: `/flowgate/api/v1/flows/p.m.0001/message-images/img_${'7'.repeat(32)}/content` }
    const images = kind === 'an image' ? [image] : []
    saveDraftImages(A, images.map((one) => one.imageId))
    apiFake.on('GET /api/v1/flows/p.m.0001/message-images/:image/content', apiFake.ok(new Blob(['x'], { type: 'image/png' })))
    const p = await openRow()
    await p.press()
    await p.fail('질문')
    expect(p.posts()[0].images ?? []).toEqual(images.map((one) => one.imageId))
    await p.go(B)
    await p.press()
    await p.go(A)
    expect(p.on()).toEqual([true])
    p.once('postTurn', async (_chatId: string, sent: PostTurnInput) =>
      ({ turn: conversationTurn(101, 'user', sent.body, null, { images }), headSeq: 101 }))
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect([p.on(), p.input().value]).toEqual([[true], ''])
    await p.go(B)
    expect(p.on()).toEqual([true])
  })

  it('follow the user: turned off before leaving they stay off, turned on again they stay on', async () => {
    const p = await openRow([ONCE, TABLE])
    await p.press(0)
    await p.press(1)
    await p.fail('질문')
    await p.press(0)
    await p.press(1)
    await p.press(1)
    await p.go(B)
    expect(p.on()).toEqual([false, true])
    await p.go(A)
    expect(p.on()).toEqual([false, true])
  })

  it('stay as they are when nothing was sent with them, and the continuous ones always', async () => {
    const p = await openRow([ONCE, TABLE, STICKY])
    await p.press(0)
    await p.press(2)
    await p.fail('질문')
    await p.press(1)
    await p.go(B)
    expect(p.on()).toEqual([false, true, true])
    await p.go(A)
    expect(p.on()).toEqual([true, true, true])
  })

  it.each(['the post failed', 'the chat was not made'])('of the first message of a new chat: %s', async (reason) => {
    const p = await openRow()
    await p.blank()
    await p.press()
    const made = reason === 'the post failed'
    if (made) await p.fail('첫 글')
    else {
      await p.type('첫 글')
      p.once('createChat', async () => { throw conversationRequestError(500, 'down') })
      await p.submit()
    }
    const chatId = p.session.state.activeChatId
    expect([chatId === null, p.on()]).toEqual([!made, [true]])
    await p.go(B)
    expect(p.on()).toEqual([false])
    if (chatId) await p.go(chatId)
    else await p.blank()
    expect([p.on(), p.input().value]).toEqual([[true], '첫 글'])
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect([p.on(), p.input().value]).toEqual([[false], ''])
    expect(p.posts().at(-1)?.body).toContain(ONCE.message)
  })

  it.each([false, true])('of a first message while its chat is made; the screen is left meanwhile: %s', async (left) => {
    const p = await openRow()
    await p.blank()
    await p.press()
    await p.type('첫 글')
    const made = deferred()
    const create = p.source.createChat
    p.once('createChat', async (...args: Parameters<typeof create>) => {
      await made.promise
      return create(...args)
    })
    await p.submit()
    if (left) {
      await p.go(B)
      expect(p.on()).toEqual([false])
    }
    cut(p)
    made.resolve()
    await settle(4)
    const chatId = p.data.chats[0].id
    expect(p.session.state.activeChatId).toBe(left ? B : chatId)
    expect(p.on()).toEqual([!left])
    await p.go(chatId)
    expect(p.on()).toEqual([true])
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect([p.on(), p.input().value]).toEqual([[false], ''])
  })

  it.each(['deleted', 'of another kind', 'of another user'])('are not turned on again once they are %s', async (change) => {
    const quick = useQuickMessages({ userId: () => 'u1', fetch: async () => [ONCE],
      remove: async () => undefined, update: async (id, input) => ({ ...ONCE, ...input, id }) })
    await quick.load()
    quick.toggle(ONCE.id)
    const sent = [quick.take(quick.active.value)]
    quick.park(sent)
    quick.unpark(sent)
    expect(quick.active.value).toHaveLength(1)
    quick.park(sent)
    expect(quick.active.value).toEqual([])
    const input = { title: ONCE.title, message: ONCE.message }
    if (change === 'deleted') await quick.remove(ONCE.id)
    else if (change === 'of another kind') {
      await quick.update(ONCE.id, { ...input, kind: 'sticky' })
      await quick.update(ONCE.id, { ...input, kind: 'once' })
    } else await quick.load()
    quick.unpark(sent)
    expect(quick.isOn(ONCE)).toBe(false)
  })
})
