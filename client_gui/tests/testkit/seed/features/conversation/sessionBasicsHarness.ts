// Rig for the basic conversation session specs: a two-chat source fake, a session over it, call readers and hand-driven waits.
import { onTestFinished } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { ChatSettings, CommandRequestActivity, ConversationTurn, SendAction, WorkChangeActivity } from '@/features/conversation/types'
import { conversationTurn, createConversationSourceFake, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

export const BASICS_SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
export const BASICS_CHAT_A = 'p.m.0001.0002-CH'
export const BASICS_CHAT_B = 'p.m.0001.0004-CH'

type SourceMethod = keyof ConversationSource & string

/** The argument lists of the calls of one source method, oldest first. */
export type CallArgs = any[]

export function twoChats() {
  return [
    { id: BASICS_CHAT_A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
    { id: BASICS_CHAT_B, title: 'Git conflict', updatedAt: '2026-10-05T08:00:00Z' },
  ]
}

/** Chat A holds a question and an answer, chat B one message. */
export function answeredTurns(): Record<string, ConversationTurn[]> {
  return {
    [BASICS_CHAT_A]: [
      conversationTurn(1, 'user', 'look', '2026-10-06T08:02:00Z'),
      conversationTurn(2, 'ai', 'done', '2026-10-06T08:03:00Z', { displayName: 'Opus' }),
    ],
    [BASICS_CHAT_B]: [conversationTurn(1, 'user', 'other chat', '2026-10-05T08:00:00Z')],
  }
}

export interface SessionRigOptions {
  /** The wait between AI-run polls; it resolves at once by default. */
  sleep?: (ms: number) => Promise<void>
  /** Source methods that answer differently from the first call on. */
  overrides?: Partial<ConversationSource>
}

/** A session over a source fake (chats A and B, `answeredTurns`) that `init` changes; the session is disposed after the test. */
export function sessionRig(init: Partial<ConversationFakeData> = {}, options: SessionRigOptions = {}) {
  const fake = createConversationSourceFake({ chats: twoChats(), turns: answeredTurns(), ...init }, options.overrides)
  let copies = 0
  const session = createConversationSession({
    source: fake.source,
    sleep: options.sleep ?? (async () => undefined),
    onAutoCopyMention: () => { copies += 1 },
  })
  onTestFinished(() => session.dispose())
  // A second fake over the same data runs the real answer of a call the test has held back.
  let twin: Record<string, (...args: unknown[]) => unknown> | null = null
  const callsOf = (method: string): CallArgs[] => fake.calls.filter((call) => call.method === method).map((call) => call.args)
  return {
    ...fake,
    session,
    callsOf,
    countOf: (method: string): number => callsOf(method).length,
    /** How many times the session asked for the mention to be copied. */
    copies: () => copies,
    /** The next call of `method` answers with `value`. */
    answerNext: (method: SourceMethod, value: unknown) => fake.once(method, async () => value),
    /** The next call of `method` is refused with `error`. */
    failNext: (method: SourceMethod, error: unknown) => fake.once(method, async () => { throw error }),
    /** The next call of `method` waits until `release` is called, then gives its usual answer. */
    holdNext: (method: SourceMethod) => {
      const gate = deferred()
      twin ??= createConversationSourceFake(fake.data).source as unknown as Record<string, (...args: unknown[]) => unknown>
      const real = twin
      fake.once(method, async (...args) => {
        await gate.promise
        return real[method](...args)
      })
      return { release: () => gate.resolve() }
    },
  }
}

/** Settings of the Flow whose send action is `sendAction`. */
export function settingsWith(sendAction: SendAction): ChatSettings {
  return { ...DEFAULT_CHAT_SETTINGS, sendAction }
}

/** A wait the test releases one polling tick at a time; `waits` lists the delays the session asked for. */
export function basicsSleep() {
  const waiting: Array<() => void> = []
  const waits: number[] = []
  const sleep = (ms: number) => new Promise<void>((resolve) => {
    waits.push(ms)
    waiting.push(resolve)
  })
  return {
    sleep,
    waits,
    async tick() {
      await settle()
      waiting.shift()?.()
      await settle()
    },
  }
}

/** A wait that never ends: a run stays in flight. */
export const neverSleep = () => new Promise<void>(() => undefined)

/** A command request of run `run-1` waiting for the user's decision. */
export function pendingCommand(id: string, extra: Partial<CommandRequestActivity> = {}): CommandRequestActivity {
  return {
    kind: 'command',
    id,
    runId: 'run-1',
    createdAt: null,
    command: `git ${id}`,
    state: 'pending_approval',
    anchor: { seq: 2, position: 'after', state: 'run_start' },
    ...extra,
  }
}

/** The change of run `run-1`, placed after the answer with seq 3. */
export const runChangeActivity: WorkChangeActivity = {
  kind: 'change',
  id: 'run-1',
  runId: 'run-1',
  createdAt: null,
  files: [{ path: 'src/a.ts', status: 'M', insertions: 2, deletions: 1 }],
  filesChanged: 1,
  insertions: 2,
  deletions: 1,
  anchor: { seq: 3, position: 'after', state: 'reply' },
}
