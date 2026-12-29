import { describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS, type PostTurnInput } from '@/features/conversation/api'
import { outboxStorageKey, readStoredSends, SEND_RESEND_DELAYS_MS, SEND_RETRY_MAX } from '@/features/conversation/conversationSession'
import { draftStamp, draftUserId, loadDraft, saveDraft, saveDraftImages } from '@/features/conversation/drafts'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'
import { useQuickMessages } from '@/features/conversation/quickMessages/useQuickMessages'
import { apiFake } from '@testkit/network/apiFake'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import {
  conversationRequestError, conversationTurn, createConversationSourceFake, type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, panelSession } from '@testkit/seed/features/conversation/panelMount'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// A message of text alone whose first send failed: once a resend is stored, the draft it was sent from leaves the input
// and the browser's store. Any other draft stays, the same words written again included.
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
const NEW_CHAT = 'p.m.0001.0010-CH'
const settings = { ...DEFAULT_CHAT_SETTINGS, sendAction: 'none' as const }
type Fake = ReturnType<typeof createConversationSourceFake>

const chats = (): Partial<ConversationFakeData> => ({
  chats: [{ id: A, title: 'A', updatedAt: null }, { id: B, title: 'B', updatedAt: null }],
  turns: { [A]: [conversationTurn(1, 'user', '예전 글')], [B]: [] },
})

/** Every POST of one try gets no stored answer. */
const cut = (fake: Pick<Fake, 'once'>) => {
  for (let n = 0; n <= SEND_RETRY_MAX; n += 1) fake.once('postTurn', async () => { throw conversationRequestError(503, 'down') })
}

async function open(init: Partial<ConversationFakeData> = chats(), prepare: (fake: Fake) => void = () => undefined) {
  const panel = await mountPanel({ settings, ...init }, {}, {}, prepare)
  const input = () => panel.find('conv-input').element as HTMLTextAreaElement
  const type = (text: string) => panel.find('conv-input').setValue(text)
  const submit = async () => { await panel.find('conv-composer').trigger('submit'); await settle(2) }
  const retry = async () => { await panel.find('tl-retry').trigger('click'); await settle(2) }
  const posts = () => callsOf(panel.calls, 'postTurn').map(([, sent]) => sent as PostTurnInput)
  /** Types `text` and sends it; the try fails. */
  const fail = async (text: string) => { await type(text); cut(panel); await submit() }
  return { ...panel, session: panelSession(panel.wrapper), input, type, submit, retry, posts, fail }
}

/** The page is loaded again over the same server data. */
const reload = (page: Awaited<ReturnType<typeof open>>, prepare?: (fake: Fake) => void) => {
  page.wrapper.unmount()
  return open({ chats: page.data.chats, turns: page.data.turns }, prepare)
}

const kept = (chatId: string) => [loadDraft(chatId), draftStamp(chatId)]
const EMPTY = ['', null]

describe('a resend that is stored empties the input', () => {
  it('after the automatic resend, not while it waits, and leaves the focus alone', async () => {
    const clock = fakeClock()
    const p = await open()
    await p.fail('질문')
    p.input().blur()
    await clock.advance(SEND_RESEND_DELAYS_MS[0] - 1000)
    await settle(2)
    expect([p.input().value, loadDraft(A)]).toEqual(['질문', '질문'])
    await clock.advance(1000)
    await settle(2)
    expect(p.session.state.pending).toEqual([])
    expect(new Set(p.posts().map((post) => post.idempotencyKey)).size).toBe(1)
    expect(p.input().value).toBe('')
    expect(kept(A)).toEqual(EMPTY)
    expect(document.activeElement).not.toBe(p.input())
  })

  it('after the retry button, and a message sent again from the input goes with its new draft', async () => {
    const p = await open()
    await p.fail('질문')
    await p.type('질문 고침')
    await p.fail('질문')
    expect(p.input().value).toBe('질문')
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect(p.input().value).toBe('')
    expect(kept(A)).toEqual(EMPTY)
    await p.type('질문')
    await p.submit()
    expect(new Set(p.posts().map((post) => post.idempotencyKey)).size).toBe(2)
  })

  it('after a reload, stored before its chat is open or once it shows the text', async () => {
    const first = await open()
    await first.type('질문')
    first.once('postTurn', () => new Promise(() => {}))
    await first.submit()
    const page = deferred()
    const early = await reload(first, (fake) => fake.once('fetchTurns', async () => {
      await page.promise
      return { turns: [], headSeq: 0, participants: [], myReadSeq: null, nextAfterSeq: null, prevBeforeSeq: null }
    }))
    expect(early.posts()).toHaveLength(1)
    expect(early.session.state.turnsStatus).toBe('loading')
    expect(kept(A)).toEqual(EMPTY)
    page.resolve()
    await settle(2)
    expect(early.input().value).toBe('')

    await early.type('다음 질문')
    early.once('postTurn', () => new Promise(() => {}))
    await early.submit()
    const post = deferred()
    const late = await reload(early, (fake) => fake.once('postTurn', async () => {
      await post.promise
      return { turn: conversationTurn(201, 'user', '다음 질문'), headSeq: 201 }
    }))
    expect(late.input().value).toBe('다음 질문')
    post.resolve()
    await settle(2)
    expect(late.input().value).toBe('')
    expect(kept(A)).toEqual(EMPTY)
  })

  it('after a reload that brought it back failed and its retry', async () => {
    const first = await open()
    await first.fail('질문')
    const p = await reload(first)
    expect(p.input().value).toBe('질문')
    await p.retry()
    expect(p.input().value).toBe('')
    expect(kept(A)).toEqual(EMPTY)
  })

  it.each(['the post failed', 'the new chat did not open', 'the page was loaded again'])('for the first message of a new chat: %s', async (reason) => {
    let p = await open({ chats: [], turns: {} })
    if (reason === 'the new chat did not open') {
      await p.type('첫 글')
      p.once('fetchTurns', async () => { throw conversationRequestError(500, 'down') })
      await p.submit()
      await p.session.recover()
      await settle(2)
    } else await p.fail('첫 글')
    if (reason === 'the page was loaded again') p = await reload(p)
    expect(p.session.state).toMatchObject({ activeChatId: NEW_CHAT, pending: [{ body: '첫 글', failed: true }] })
    expect([p.input().value, loadDraft(NEW_CHAT)]).toEqual(['첫 글', '첫 글'])
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect(p.input().value).toBe('')
    expect(kept(NEW_CHAT)).toEqual(EMPTY)
  })

  it('in the store of its chat while another chat is on screen, whose text stays', async () => {
    saveDraft(B, '질문')
    const p = await open()
    await p.fail('질문')
    const post = deferred()
    p.once('postTurn', async () => {
      await post.promise
      return { turn: conversationTurn(101, 'user', '질문'), headSeq: 101 }
    })
    await p.retry()
    await p.session.selectChat(B)
    await settle(2)
    post.resolve()
    await settle(2)
    expect(kept(A)).toEqual(EMPTY)
    expect([p.input().value, loadDraft(B)]).toEqual(['질문', '질문'])
  })
})

describe('a stored resend leaves every other draft', () => {
  it.each([['other words', ['새 글']], ['the same words again', ['질문 고침', '질문']]])('the text was edited meanwhile: %s', async (_case, edits) => {
    const p = await open()
    await p.fail('질문')
    for (const text of edits) await p.type(text)
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect([p.input().value, loadDraft(A)]).toEqual([edits.at(-1), edits.at(-1)])
  })

  it('the words of an old message are being written when the list is read again', async () => {
    const p = await open()
    await p.type('예전 글')
    p.data.turns[A].push(conversationTurn(2, 'ai', '답'))
    await p.session.recover()
    await settle(2)
    expect(p.session.state.turns).toHaveLength(2)
    expect([p.input().value, loadDraft(A)]).toEqual(['예전 글', '예전 글'])
  })

  it('another window stored the same words in the chat', async () => {
    const p = await open()
    await p.fail('질문')
    const stamp = saveDraft(A, '질문')
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect(kept(A)).toEqual(['질문', stamp])
  })

  it('the message was kept before drafts were stamped', async () => {
    const first = await open()
    await first.fail('질문')
    const key = outboxStorageKey(draftUserId(), 'p')
    const p = await reload(first, () => {
      localStorage.setItem(key, JSON.stringify(readStoredSends(draftUserId(), 'p').map((entry) => ({ ...entry, draftStamp: undefined }))))
    })
    await p.retry()
    expect(p.session.state.pending).toEqual([])
    expect([p.input().value, loadDraft(A)]).toEqual(['질문', '질문'])
  })
})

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
