import { describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS, type PostTurnInput } from '@/features/conversation/api'
import { outboxStorageKey, readStoredSends, SEND_RESEND_DELAYS_MS, SEND_RETRY_MAX } from '@/features/conversation/conversationSession'
import { draftStamp, draftUserId, loadDraft, saveDraft } from '@/features/conversation/drafts'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'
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
    expect(button().attributes('data-state')).toBe('on')
    if (again) {
      await button().trigger('click')
      await button().trigger('click')
    }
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
    if (!again) await button().trigger('click')
    const sent = p.posts().length
    await p.submit()
    expect(p.posts()).toHaveLength(sent + 1)
    expect(p.posts()[sent].body).toContain(ONCE.message)
    expect(p.posts().slice(0, sent).map((one) => one.idempotencyKey)).not.toContain(p.posts()[sent].idempotencyKey)
    expect(button().attributes('data-state')).toBe('off')
  })
})
