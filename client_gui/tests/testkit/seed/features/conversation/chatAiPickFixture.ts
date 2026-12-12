// Fixture for the chat AI-pick specs: an in-memory conversation source with two chats, and a session opened on their Flow.
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { createConversationSession, type ConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { ChatDocSettings, ChatSettings, ChatSummary, ConversationScope, ConversationTurn } from '@/features/conversation/types'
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
export const EMPTY: ChatDocSettings = { checkpointSeq: null, checkpointKind: null }
export const CHAT_A: ChatSummary = { id: A, title: 'Auth bug', updatedAt: '2026-11-17T03:00:00Z' }
export const CHAT_B: ChatSummary = { id: B, title: 'Git conflict', updatedAt: '2026-11-16T03:00:00Z' }

export interface AiPickOptions {
  /** The Flow's stored AI; null when the Flow has none. */
  flowAi?: string | null
  chats?: ChatSummary[]
  /** The turns of chat B. */
  turnsB?: ConversationTurn[]
  /** When given, the Flow's AI settings answer only after this promise settles. */
  flowGate?: Promise<unknown>
}

export interface AiPickReads {
  /** Answers each read of one chat's AI settings; replace it to change later answers. */
  doc: (chatId: string) => Promise<ChatDocSettings>
  /** Answers each read of the Flow's AI settings; replace it to change later answers. */
  flow: (scope?: ConversationScope) => Promise<ChatSettings>
}

export interface AiPickFixture {
  /** The source the session and the tests use; every call is recorded in `calls`. */
  source: ConversationSource
  data: ConversationFakeData
  calls: ConversationCall[]
  once: ReturnType<typeof createConversationSourceFake>['once']
  /** The next call of `method` waits for `gate`, then gets the source's own answer. */
  gateNext: (method: keyof ConversationSource & string, gate: Promise<unknown>) => void
  session: ConversationSession
  reads: AiPickReads
}

/** The argument lists of one source method, in call order. */
export function callsOf(calls: ConversationCall[], method: string): unknown[][] {
  return calls.filter((call) => call.method === method).map((call) => call.args)
}

/** The chat-settings saves that carry an AI pick, as argument lists (patch, scope). */
export function pickSaves(calls: ConversationCall[]): unknown[][] {
  return callsOf(calls, 'saveChatSettings').filter((args) => 'provider_id' in (args[0] as object))
}

/** Opens a session on the Flow SCOPE with chats A and B, reading the AI settings through `reads`. */
export async function openAiPick(options: AiPickOptions = {}): Promise<AiPickFixture> {
  const settings = { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' as const, providerId: options.flowAi ?? null }
  const server: Record<string, ChatDocSettings> = {}
  const reads: AiPickReads = {
    doc: async (chatId) => ({ ...EMPTY, ...server[chatId] }),
    flow: async (scope) => {
      await options.flowGate
      return { ...settings, sourceAccessScope: scope ?? null }
    },
  }
  const base = createConversationSourceFake(
    {
      chats: (options.chats ?? [CHAT_A, CHAT_B]).map((chat) => ({ ...chat })),
      turns: { [A]: [conversationTurn(1, 'user', 'look')], [B]: options.turnsB ?? [conversationTurn(1, 'user', 'other chat')] },
      settings,
    },
    {
      fetchChatSettings: (scope) => reads.flow(scope),
      fetchChatDocSettings: (chatId) => reads.doc(chatId),
      saveChatDocSettings: async (chatId) => {
        const current: ChatDocSettings = { ...EMPTY, ...server[chatId] }
        server[chatId] = current
        return { ...current }
      },
    },
  )
  // The recorded layer forwards every call to `base`, so a gated call can answer through `base` without being recorded twice.
  const forwarded = Object.fromEntries(Object.entries(base.source).map(([name, member]) => [name,
    typeof member === 'function' ? (...args: unknown[]) => (member as (...rest: unknown[]) => unknown)(...args) : member]))
  const fake = createConversationSourceFake({}, forwarded as Partial<ConversationSource>)
  const gateNext = (method: keyof ConversationSource & string, gate: Promise<unknown>) => {
    fake.once(method, async (...args: unknown[]) => {
      await gate
      return (base.source[method] as unknown as (...rest: unknown[]) => unknown)(...args)
    })
  }
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await settle()
  return { source: fake.source, data: base.data, calls: fake.calls, once: fake.once, gateNext, session, reads }
}
