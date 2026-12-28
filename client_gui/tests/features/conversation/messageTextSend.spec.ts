import { beforeEach, describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS, postTurn, toTurn, type PostTurnInput } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession, readStoredSends } from '@/features/conversation/conversationSession'
import { draftUserId, loadDraft, saveDraft, type DraftSendSnapshot } from '@/features/conversation/drafts'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { SEND_RETRY_MAX } from '@/features/conversation/sessionContract'
import type { ConversationTurn, TurnText } from '@/features/conversation/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import {
  conversationRequestError, conversationTurn, createConversationSourceFake, type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { pasteInto } from '@testkit/seed/features/conversation/messageImageComposer'
import { rawText, serveMessageTexts, textIdOf } from '@testkit/seed/features/conversation/messageTextComposer'
import { callsOf, mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The text files of a message in the send pipeline (bubble, retry, reload, first message of a new chat) and on the
// message itself. They ride like the images: `texts: [text_id…]` under one idempotency key.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const NEW_CHAT = 'p.m.0001.0010-CH'
const file = (n: number): TurnText => ({ textId: textIdOf(n), name: '', size: 2000, chars: 2000, lines: 21, head: `head ${n}`, url: rawText(n).url })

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
  const refuse = (method: 'postTurn' | 'createChat', status: number) => fake.once(method, async () => { throw conversationRequestError(status, 'bad') })
  return { ...fake, session, start, posts, refuse }
}
const snapshotOf = (texts: TurnText[], body = '', chatId: string | null = A, intentId = ''): DraftSendSnapshot => ({
  owner: { userId: draftUserId(), ...SCOPE, intentId, chatId }, body, revision: 0, texts })

describe('text files in the send', () => {
  it('a message of files alone is posted by id, and a retry repeats it under the same key', async () => {
    const { session, posts, refuse } = await setup()
    for (let n = 0; n <= SEND_RETRY_MAX; n += 1) refuse('postTurn', 503)
    expect(await session.send('', undefined, undefined, snapshotOf([file(1), file(2)]))).toBe(false)
    const failed = session.state.pending[0]
    expect(failed).toMatchObject({ body: '', failed: true, texts: [file(1), file(2)] })
    expect(readStoredSends(draftUserId(), 'p')[0]).toMatchObject({ body: '', texts: [file(1), file(2)] })
    expect(session.timeline.value.at(-1)).toMatchObject({ failed: true, turn: { texts: [file(1), file(2)] } })
    expect(await session.retry(failed.localId)).toBe(true)
    const last = posts().at(-1)!
    expect(last[1]).toMatchObject({ body: '', texts: [textIdOf(1), textIdOf(2)], idempotencyKey: posts()[0][1].idempotencyKey })
  })

  it('other files are another message: a new key, and the failed one of files alone stays', async () => {
    const { session, posts, refuse } = await setup()
    refuse('postTurn', 422)
    await session.send('', undefined, undefined, snapshotOf([file(1)]))
    expect(await session.send('', undefined, undefined, snapshotOf([file(2)]))).toBe(true)
    expect(posts()[1][1].texts).toEqual([textIdOf(2)])
    expect(posts()[1][1].idempotencyKey).not.toBe(posts()[0][1].idempotencyKey)
    expect(session.state.pending).toMatchObject([{ failed: true, texts: [file(1)] }])
  })

  it('a failed message is restored with its files by the next page', async () => {
    const first = await setup()
    for (let n = 0; n <= SEND_RETRY_MAX; n += 1) first.refuse('postTurn', 503)
    await first.session.send('', undefined, undefined, snapshotOf([file(1)]))
    first.session.dispose()
    const second = await setup()
    expect(second.session.state.pending).toMatchObject([{ failed: true, texts: [file(1)] }])
  })

  it('the first message of a new chat takes its files along, also when its chat is made only on the retry', async () => {
    const { start, session, posts, refuse, calls } = await setup({ chats: [], turns: {} })
    refuse('createChat', 500)
    const intent = start.draftIntentId.value!
    await start.send('', snapshotOf([file(1)], '', null, intent))
    await settle()
    const failed = session.state.pending[0]
    expect(failed).toMatchObject({ failed: true, texts: [file(1)] })
    expect(await start.retry(failed.localId)).toBe(true)
    await settle()
    expect(calls.filter((call) => call.method === 'createChat')).toHaveLength(2)
    expect(posts()).toHaveLength(1)
    expect(posts()[0]).toMatchObject([NEW_CHAT, { body: '', texts: [textIdOf(1)] }])
  })

  it('failed first messages of files alone both stay, and each is sent again as itself', async () => {
    const { start, session, posts, refuse } = await setup({ chats: [], turns: {} })
    const intent = start.draftIntentId.value!
    for (const n of [1, 2]) {
      refuse('createChat', 500)
      expect(await start.send('', snapshotOf([file(n)], '', null, intent))).toBe(false)
    }
    const failed = session.state.pending.filter((p) => p.failed)
    expect(failed.map((p) => p.texts)).toEqual([[file(1)], [file(2)]])
    for (const item of failed) expect(await start.retry(item.localId)).toBe(true)
    await settle()
    expect(posts().map(([chatId, post]) => [chatId, post.texts, post.idempotencyKey]))
      .toEqual(failed.map((p, n) => [NEW_CHAT, [textIdOf(n + 1)], p.idempotencyKey]))
    expect(session.state.pending).toEqual([])
  })

  it('the request carries the ids and the answer gives what the chips show', async () => {
    const route = apiFake.on(`POST /api/v1/documents/${A}/conversation/turn`,
      apiFake.ok({ turn: { seq: 2, speaker: 'user', body: '', texts: [rawText(1), { size: 1 }] }, head_seq: 2 }))
    const { turn } = await postTurn(A, { body: '', idempotencyKey: 'k', basedOnSeq: 1, texts: [textIdOf(1)] })
    expect(route.requests[0].body).toMatchObject({ body: '', texts: [textIdOf(1)] })
    expect(turn?.texts).toEqual([{ textId: textIdOf(1), name: '', size: 1, chars: 1, lines: 1, head: 'server head', url: rawText(1).url }])
    expect(toTurn({ seq: 1, speaker: 'user', body: 'x', texts: [] })).not.toHaveProperty('texts')
  })
})

describe('a failed message sent again from its bubble', () => {
  it.each([
    ['its text as well when the input still holds it', '질문', ''],
    ['not the text typed since', '새 본문', '새 본문'],
  ])('takes its files out of the input, and %s', async (_case, typed, left) => {
    serveMessageTexts()
    const { wrapper, find, findAll, once, calls } = await mountPanel({
      chats: [{ id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' }], turns: { [A]: [] },
      settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'none' } })
    const submit = async () => { await find('conv-composer').trigger('submit'); await settle() }
    pasteInto(wrapper, [], 'a'.repeat(1001))
    await settle()
    await find('conv-input').setValue('질문')
    once('postTurn', async () => { throw conversationRequestError(422, 'bad') })
    await submit()
    await find('conv-input').setValue(typed)
    once('postTurn', async (_chat: string, input: PostTurnInput) => (
      { turn: { ...conversationTurn(101, 'user', input.body, '2026-10-06T10:00:00Z'), texts: [file(1)] }, headSeq: 101 }))
    await find('tl-retry').trigger('click')
    await settle()
    const posts = () => callsOf(calls, 'postTurn').map(([, input]) => input as PostTurnInput)
    expect(posts()[1]).toMatchObject({ body: '질문', texts: [textIdOf(1)], idempotencyKey: posts()[0].idempotencyKey })
    expect(findAll('text-chip-remove')).toHaveLength(0)
    expect((find('conv-input').element as HTMLTextAreaElement).value).toBe(left)
    await find('conv-input').setValue('새 본문')
    await submit()
    expect(posts()).toHaveLength(3)
    expect(posts()[2]).toMatchObject({ body: '새 본문' })
    expect(posts()[2]).not.toHaveProperty('texts')
  })
})

describe('a failed message sent again while another window writes in the chat', () => {
  it('leaves the text of that window in the store', async () => {
    serveMessageTexts()
    const { wrapper, find, findAll, once } = await mountPanel({
      chats: [{ id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' }], turns: { [A]: [] },
      settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'none' } })
    pasteInto(wrapper, [], 'a'.repeat(1001))
    await settle()
    await find('conv-input').setValue('질문')
    once('postTurn', async () => { throw conversationRequestError(422, 'bad') })
    await find('conv-composer').trigger('submit')
    await settle()
    saveDraft(A, '다른 창의 글')
    once('postTurn', async (_chat: string, input: PostTurnInput) => (
      { turn: { ...conversationTurn(101, 'user', input.body, '2026-10-06T10:00:00Z'), texts: [file(1)] }, headSeq: 101 }))
    await find('tl-retry').trigger('click')
    await settle()
    expect(findAll('text-chip-remove')).toHaveLength(0)
    expect((find('conv-input').element as HTMLTextAreaElement).value).toBe('')
    expect(loadDraft(A)).toBe('다른 창의 글')
  })
})

describe('text files on a message', () => {
  // A panel of an earlier test leaves its project's permissions in the shared store; the next request would ask again.
  beforeEach(resetCapabilities)
  const turn = (change: Partial<ConversationTurn> = {}): ConversationTurn => ({
    seq: 3, speaker: 'user', body: '', createdAt: '2026-11-17T09:00:00Z', texts: [file(1), file(2)], ...change })
  const mountMessage = async (t: ConversationTurn) => (await mountApp(TimelineMessage, { props: { turn: t, pending: false, failed: false } })).wrapper

  it('shows a chip per file that opens the whole stored text, without the composer controls', async () => {
    const { content } = serveMessageTexts({ contents: [apiFake.ok(new Blob(['\ufeff전체 글\r\n끝']))] })
    const w = await mountMessage(turn())
    expect(w.findAll('[data-test="text-chip"]').map((chip) => chip.attributes('data-status'))).toEqual(['sent', 'sent'])
    expect(w.find('[data-test="text-chip-remove"]').exists() || w.find('[data-test="text-chip-expand"]').exists()).toBe(false)
    expect(content.requests).toHaveLength(0)
    await w.findAll('[data-test="text-chip-open"]')[1].trigger('click')
    const shown = () => document.body.querySelector('[data-test="text-viewer-body"]')
    await waitUntil(() => shown()?.getAttribute('aria-busy') === 'false')
    expect(content.requests.map((r) => r.path)).toEqual([`/api/v1/flows/p.m.0001/message-texts/${textIdOf(2)}/content`])
    expect(shown()?.textContent).toBe('\ufeff전체 글\r\n끝')
  })

  it('a deleted message shows no chip', async () => {
    expect((await mountMessage(turn({ deletedAt: '2026-11-17T09:01:00Z' }))).find('[data-test="text-chip"]').exists()).toBe(false)
  })
})
