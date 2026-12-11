// A conversation session, its chat start and an in-memory source for the specs of the send pipeline.
import type { PostTurnInput } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession, readStoredSends } from '@/features/conversation/conversationSession'
import { draftUserId } from '@/features/conversation/drafts'
import { signedIn } from '@testkit/network/signedIn'
import { conversationRequestError, conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

export const SEND_SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
export const SEND_CHAT = 'p.m.0001.0002-CH'
export const EMPTY_PAGE = { turns: [], headSeq: 0, participants: [], myReadSeq: null, nextAfterSeq: null, prevBeforeSeq: null }

type Fake = ReturnType<typeof createConversationSourceFake>

/** Signs `user` in with an access token that names them, the way the draft owner is read. */
export function signInAs(user: string): void {
  signedIn({ username: user, accessToken: `h.${btoa(JSON.stringify({ username: user }))}.s` })
}

/** A source with one chat that already has a turn. */
export function sourceWithChat(): Fake {
  return createConversationSourceFake({
    chats: [{ id: SEND_CHAT, title: 'A', updatedAt: '2026-11-13T04:00:00Z' }],
    turns: { [SEND_CHAT]: [conversationTurn(1, 'user', 'hi')] },
  })
}

/** The unsent messages kept in the browser for `user`. */
export const storedSends = (user = draftUserId()) => readStoredSends(user, 'p')

/** A session and chat start over `fake`, with the post and create calls read back from its call log. */
export async function setupSend(fake: Fake = createConversationSourceFake()) {
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => 'new' })
  await session.setScope(SEND_SCOPE)
  await settle()
  const posts = () => fake.calls.filter((call) => call.method === 'postTurn').map((call) => call.args as [string, PostTurnInput])
  const creates = () => fake.calls.filter((call) => call.method === 'createChat').map((call) => call.args as [unknown, string, { clientRequestId?: string }])
  const refuse = (method: 'postTurn' | 'createChat' | 'fetchTurns', status: number, message: string) =>
    fake.once(method, async () => { throw conversationRequestError(status, message) })
  return { ...fake, fake, session, start, posts, creates, refuse }
}
