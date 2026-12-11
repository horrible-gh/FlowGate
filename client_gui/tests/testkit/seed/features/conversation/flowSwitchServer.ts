// In-memory Conversation server for the send-across-Flow-switch specs: chat lists per Flow, a turn store keyed by chat and idempotency key, and gated or failing sends.
import { expect } from 'vitest'
import { ConversationRequestError, type TurnsQuery } from '@/features/conversation/api'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ChatSummary, ConversationTurn, SendAction } from '@/features/conversation/types'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

export const FLOW_A = { projectId: 'p', groupId: 'p.m.0001' }
export const FLOW_B = { projectId: 'p', groupId: 'p.m.0002' }
export const A1 = 'p.m.0001.0002-CH'
export const B1 = 'p.m.0002.0002-CH'
export const B2 = 'p.m.0002.0003-CH'
export const B_TURNS = ['B 대화', '네']

/** One step of the fake POST /turn: wait for `gate`, then answer ok, refuse with a status, or store the turn and lose the answer. */
export interface PostStep {
  gate?: Promise<unknown>
  outcome?: 'ok' | 'lost' | number
}

export interface FlowSwitchOptions {
  /** Flow A starts with one chat (A1). */
  aChats?: boolean
  /** The send-time action of Flow A and Flow B; by default the source's own setting for both. */
  sendActions?: { a: SendAction; b: SendAction }
}

export interface PostedTurn {
  chatId: string
  key: string
  body: string
}

/** The turns of one chat, answered the way the source's fetchTurns answers. */
export function readTurns(data: ConversationFakeData, chatId: string, query: TurnsQuery) {
  const all = data.turns[chatId] ?? []
  let list = all
  if (query.afterSeq != null) list = all.filter((t) => t.seq > query.afterSeq!)
  if (query.beforeSeq != null) list = all.filter((t) => t.seq < query.beforeSeq!)
  const headSeq = all.reduce((max, t) => Math.max(max, t.seq), 0)
  return { turns: list.map((t) => ({ ...t })), participants: data.participants, myReadSeq: null, headSeq, nextAfterSeq: null, prevBeforeSeq: null }
}

/** A conversation source whose sends are stored like the server does: one turn per (chat, idempotency key). */
export function createFlowSwitchServer(opts: FlowSwitchOptions = {}) {
  const actions = opts.sendActions
  const chatsOf: Record<string, ChatSummary[]> = {
    [FLOW_A.groupId]: opts.aChats ? [{ id: A1, title: 'A 대화', updatedAt: '2026-11-13T04:00:00Z' }] : [],
    [FLOW_B.groupId]: [
      { id: B1, title: 'B 대화', updatedAt: '2026-11-13T04:00:00Z' },
      { id: B2, title: 'B 다른 채팅', updatedAt: '2026-11-13T03:00:00Z' },
    ],
  }
  const steps: PostStep[] = []
  const creates: Array<Promise<unknown>> = []
  const stored = new Map<string, ConversationTurn>()
  let made = 0
  let seq = 100
  let fake!: ReturnType<typeof createConversationSourceFake>
  fake = createConversationSourceFake(
    {
      turns: {
        [A1]: [conversationTurn(1, 'user', 'A 대화')],
        [B1]: [conversationTurn(1, 'user', B_TURNS[0]), conversationTurn(2, 'ai', B_TURNS[1])],
        [B2]: [conversationTurn(1, 'user', 'B 다른 채팅')],
      },
    },
    {
      fetchChatSettings: async (scope) => ({
        ...fake.data.settings,
        ...(actions ? { sendAction: scope?.groupId === FLOW_B.groupId ? actions.b : actions.a } : {}),
        sourceAccessScope: scope ?? null,
      }),
      listChats: async (scope) => (chatsOf[scope.groupId] ?? []).map((c) => ({ ...c })),
      createChat: async (scope, title) => {
        const gate = creates.shift()
        if (gate) await gate
        made += 1
        const chat = { id: `${scope.groupId}.00${10 + made}-CH`, title, updatedAt: '2026-11-13T05:00:00Z' }
        chatsOf[scope.groupId].unshift(chat)
        fake.data.turns[chat.id] = []
        return { ...chat }
      },
      postTurn: async (chatId, input) => {
        const step = steps.shift() ?? {}
        if (step.gate) await step.gate
        if (typeof step.outcome === 'number') throw conversationRequestError(step.outcome, `server ${step.outcome}`)
        const key = `${chatId}\n${input.idempotencyKey}`
        let saved = stored.get(key)
        if (!saved) {
          saved = conversationTurn(++seq, 'user', input.body, '2026-11-13T06:00:00Z')
          ;(fake.data.turns[chatId] ??= []).push(saved)
          stored.set(key, saved)
        }
        if (step.outcome === 'lost') throw new ConversationRequestError('timeout of 30000ms exceeded', null, null)
        return { turn: { ...saved }, headSeq: seq }
      },
    },
  )
  /** The arguments of every call of one source method, in order. */
  const argsOf = (name: string): unknown[][] => fake.calls.filter((c) => c.method === name).map((c) => c.args)
  /** Every (chat, key) the client posted, in order. */
  const posts = (): PostedTurn[] => argsOf('postTurn').map(([chatId, input]) => {
    const sent = input as { idempotencyKey: string; body: string }
    return { chatId: chatId as string, key: sent.idempotencyKey, body: sent.body }
  })
  const bodies = (chatId: string) => (fake.data.turns[chatId] ?? []).map((t) => t.body)
  return { ...fake, argsOf, chatsOf, steps, creates, posts, bodies }
}

export async function setupFlowSwitch(opts: FlowSwitchOptions = {}) {
  const fake = createFlowSwitchServer(opts)
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  const start = createChatStart({ session, source: fake.source, defaultTitle: () => '새 대화' })
  await session.setScope(FLOW_A)
  await settle()
  return { ...fake, session, start }
}

export type FlowSwitchSetup = Awaited<ReturnType<typeof setupFlowSwitch>>

/** Flow B is shown exactly as before: its own chat open, its turns and list untouched, nothing posted to it. */
export function expectFlowBUntouched(x: FlowSwitchSetup) {
  expect(x.session.state.scope).toEqual(FLOW_B)
  expect(x.session.state.activeChatId).toBe(B1)
  expect(x.session.state.turns.map((t) => t.body)).toEqual(B_TURNS)
  expect(x.session.state.pending).toEqual([])
  expect(x.chatsOf[FLOW_B.groupId].map((c) => c.id)).toEqual([B1, B2])
  expect(x.bodies(B1)).toEqual(B_TURNS)
  expect(x.posts().every((p) => p.chatId.startsWith(`${FLOW_A.groupId}.`))).toBe(true)
}

export const chatErrors = (x: FlowSwitchSetup) =>
  x.session.state.activities.filter((a) => a.kind === 'status' && a.code === 'send_failed')
