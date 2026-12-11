// Shared setup for the Flow-AI and context-checkpoint conversation specs: a session over an in-memory source with two chats.
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ChatDocSettings, ChatDocSettingsPatch, ProviderList } from '@/features/conversation/types'
import {
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

export const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
export const A = 'p.m.0001.0002-CH'
export const B = 'p.m.0001.0004-CH'

export const DEFAULT_PROVIDERS: ProviderList = {
  providers: [{ id: 'opus', name: 'Opus' }, { id: 'sonnet', name: 'Sonnet' }],
  defaultProviderId: 'opus',
}

/** The argument lists of the recorded calls of one source method. */
export function argsOf(calls: ConversationCall[], method: string): unknown[][] {
  return calls.filter((call) => call.method === method).map((call) => call.args)
}

/** The argument list of the last recorded call of one source method. */
export function lastArgs(calls: ConversationCall[], method: string): unknown[] | undefined {
  return argsOf(calls, method).at(-1)
}

/**
 * A session over an in-memory source with chats A and B, and a per-chat settings store that the source's
 * doc-settings methods read and write. `flowAi` is the AI stored for the Flow (null: none).
 */
export async function setupFlowConversation(
  stored: Record<string, ChatDocSettings> = {},
  init: Partial<ConversationFakeData> = {},
  flowAi: string | null = null,
) {
  const providers = { current: DEFAULT_PROVIDERS }
  const server: Record<string, ChatDocSettings> = { ...stored }
  const empty: ChatDocSettings = { checkpointSeq: null, checkpointKind: null }
  const fake = createConversationSourceFake(
    {
      chats: [
        { id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
        { id: B, title: 'Git conflict', updatedAt: '2026-10-05T08:00:00Z' },
      ],
      turns: {
        [A]: [
          conversationTurn(1, 'user', 'look', '2026-10-06T08:02:00Z'),
          conversationTurn(2, 'ai', 'done', '2026-10-06T08:03:00Z'),
          conversationTurn(3, 'user', 'next', '2026-10-06T08:04:00Z'),
        ],
        [B]: [conversationTurn(1, 'user', 'other chat', '2026-10-05T08:00:00Z')],
      },
      settings: { ...createConversationSourceFake().data.settings, sendAction: 'invoke_ai' as const, providerId: flowAi },
      ...init,
    },
    {
      listProviders: async () => providers.current,
      fetchChatDocSettings: async (chatId) => ({ ...empty, ...server[chatId] }),
      saveChatDocSettings: async (chatId, patch: ChatDocSettingsPatch) => {
        const current: ChatDocSettings = { ...empty, ...server[chatId] }
        if ('context_checkpoint_seq' in patch) {
          current.checkpointSeq = patch.context_checkpoint_seq ?? null
          current.checkpointKind = current.checkpointSeq == null ? null : patch.context_checkpoint_kind ?? 'include'
        }
        server[chatId] = current
        return { ...current }
      },
    },
  )
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await settle()
  return { ...fake, server, session, providers }
}
