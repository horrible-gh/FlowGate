// The panel with two chats, for the specs of a message whose first send failed and that is stored by a resend.
import { DEFAULT_CHAT_SETTINGS, type PostTurnInput } from '@/features/conversation/api'
import { SEND_RETRY_MAX } from '@/features/conversation/conversationSession'
import { draftStamp, loadDraft } from '@/features/conversation/drafts'
import {
  conversationRequestError, conversationTurn, createConversationSourceFake, type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, panelSession } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

export const A = 'p.m.0001.0002-CH'
export const B = 'p.m.0001.0003-CH'
const settings = { ...DEFAULT_CHAT_SETTINGS, sendAction: 'none' as const }
export type Fake = ReturnType<typeof createConversationSourceFake>

export const chats = (): Partial<ConversationFakeData> => ({
  chats: [{ id: A, title: 'A', updatedAt: null }, { id: B, title: 'B', updatedAt: null }],
  turns: { [A]: [conversationTurn(1, 'user', '예전 글')], [B]: [] },
})

/** Every POST of one try gets no stored answer. */
export const cut = (fake: Pick<Fake, 'once'>) => {
  for (let n = 0; n <= SEND_RETRY_MAX; n += 1) fake.once('postTurn', async () => { throw conversationRequestError(503, 'down') })
}

export async function open(init: Partial<ConversationFakeData> = chats(), prepare: (fake: Fake) => void = () => undefined) {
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

/** The stored draft of a chat and its stamp; `EMPTY` = none. */
export const kept = (chatId: string) => [loadDraft(chatId), draftStamp(chatId)]
export const EMPTY = ['', null]
