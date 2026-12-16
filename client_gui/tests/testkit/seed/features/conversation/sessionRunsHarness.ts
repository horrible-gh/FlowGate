// A scripted conversation source and a hand-driven sleep for the run-tracking session specs.
import { onTestFinished } from 'vitest'
import type { ChatRunState } from '@/features/conversation/api'
import { RUN_POLL_MS, createConversationSession, type ConversationSession } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import {
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { RUNS_CHAT_A, RUNS_CHAT_B, FINISHED_RUN, NORMAL_RUN, RUNS_SCOPE, chatRows } from '@testkit/seed/features/conversation/sessionRunsFixtures'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

type Answer = (...args: any[]) => unknown
type Method = keyof ConversationSource & string

export interface ScriptedSource {
  source: ConversationSource
  /** The data the source serves; change it to change what the next read returns. */
  data: ConversationFakeData
  calls: ConversationCall[]
  /** Answer every later call of `method` with `answer` (a queued `once` still goes first). */
  setAnswer: (method: Method, answer: Answer) => void
  /** Go back to the fake's own answer for `method`. */
  clearAnswer: (method: Method) => void
  /** Answer only the next call of `method`; several calls queue up. */
  once: (method: Method, answer: Answer) => void
  /** The arguments of every call of `method`, oldest first. */
  callsOf: (method: Method) => unknown[][]
  countOf: (method: Method) => number
  /** Forget the recorded calls of `method`; its scripted answer stays. */
  forget: (method: Method) => void
  /** Position in `calls` of the `nth` (0-based) call of `method`, to compare the order of two methods. */
  callIndex: (method: Method, nth: number) => number
}

/** The conversation source fake whose answers a test can swap while the session runs. */
export function createScriptedSource(init: Partial<ConversationFakeData> = {}): ScriptedSource {
  const inner = createConversationSourceFake(init)
  const scripted = new Map<string, Answer>()
  const overrides: Record<string, Answer> = {}
  for (const [name, member] of Object.entries(inner.source)) {
    if (typeof member === 'function') overrides[name] = (...args) => (scripted.get(name) ?? (member as Answer))(...args)
  }
  const outer = createConversationSourceFake({}, overrides as Partial<ConversationSource>)
  const callsOf = (method: Method) => outer.calls.filter((call) => call.method === method).map((call) => call.args)
  return {
    source: outer.source,
    data: inner.data,
    calls: outer.calls,
    setAnswer: (method, answer) => { scripted.set(method, answer) },
    clearAnswer: (method) => { scripted.delete(method) },
    once: outer.once,
    callsOf,
    countOf: (method) => callsOf(method).length,
    forget: (method) => {
      for (let at = outer.calls.length - 1; at >= 0; at -= 1) if (outer.calls[at].method === method) outer.calls.splice(at, 1)
    },
    callIndex: (method, nth) => {
      let seen = -1
      const at = outer.calls.findIndex((call) => call.method === method && ++seen === nth)
      if (at < 0) throw new Error(`call ${nth} of ${method} was never made`)
      return at
    },
  }
}

/** A sleep the test releases one wait at a time with `tick`; `delays` lists the waits asked for. */
export function createManualSleep() {
  const waiting: Array<() => void> = []
  const delays: number[] = []
  return {
    sleep: (ms: number) => new Promise<void>((resolve) => { delays.push(ms); waiting.push(resolve) }),
    delays,
    /** Let pending work settle, release the oldest wait, and let what it starts settle. */
    async tick() {
      await settle()
      waiting.shift()?.()
      await settle()
    },
  }
}

/** Open a session on the scripted source in the standard scope; it is disposed when the test ends. */
export async function startRunsSession(script: ScriptedSource, options: { sleep?: (ms: number) => Promise<void> } = {}): Promise<ConversationSession> {
  const session = createConversationSession({ source: script.source, ...options })
  onTestFinished(() => session.dispose())
  await session.setScope(RUNS_SCOPE)
  await settle()
  return session
}

/**
 * Chats A and B with one user turn in A, a run that always starts as `r1` and reads back as `result`, and a sleep the test
 * drives by hand (`time.tick()`).
 */
export async function openWithManualSleep(init: Partial<ConversationFakeData> = {}, result: ChatRunState = NORMAL_RUN) {
  const script = createScriptedSource({
    chats: chatRows(),
    turns: { [RUNS_CHAT_A]: [conversationTurn(1, 'user', 'isolated input')] },
    ...init,
  })
  const time = createManualSleep()
  script.setAnswer('startChatRun', async () => 'r1')
  script.setAnswer('fetchRun', async (runId: string) => ({ ...result, runId }))
  const session = await startRunsSession(script, { sleep: time.sleep })
  return { ...script, time, session }
}

/**
 * Chats A and B with one user turn each, every run read back as a finished normal run, and the default (clock driven) sleep.
 * `prepare` scripts the source before the session opens.
 */
export async function openChat(init: Partial<ConversationFakeData> = {}, prepare?: (script: ScriptedSource) => void) {
  const script = createScriptedSource({
    chats: chatRows(),
    turns: { [RUNS_CHAT_A]: [conversationTurn(1, 'user', 'start')], [RUNS_CHAT_B]: [conversationTurn(1, 'user', 'other chat')] },
    ...init,
  })
  script.setAnswer('fetchRun', async (runId: string) => ({ ...FINISHED_RUN, runId }))
  prepare?.(script)
  const session = await startRunsSession(script)
  return { ...script, session }
}

/** Answer run reads from `details` (a run state, or an error to throw); other runs read as normal finished runs. */
export function serveRuns(script: ScriptedSource, details: Record<string, () => ChatRunState | Error>): void {
  script.setAnswer('fetchRun', async (runId: string) => {
    const answer = details[runId]?.() ?? { ...FINISHED_RUN, runId }
    if (answer instanceof Error) throw answer
    return { ...answer, runId }
  })
}

/** Move the fake clock by `n` polling intervals and let every answer land. */
export async function pollRuns(clock: FakeClock, n = 1): Promise<void> {
  await clock.advance(RUN_POLL_MS * n)
  await settle()
}
