// Opens a conversation session over the in-memory source and reads what the recovery specs ask about it.
import { onTestFinished } from 'vitest'
import { createConversationSession, type ConversationSession, type ConversationSessionOptions } from '@/features/conversation/conversationSession'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type { ConversationScope } from '@/features/conversation/types'
import { createConversationSourceFake, type ConversationCall, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

export const RECOVERY_SCOPE: ConversationScope = { projectId: 'p', groupId: 'p.m.0001' }
export const RECOVERY_CHAT_A = 'p.m.0001.0002-CH'
export const RECOVERY_CHAT_B = 'p.m.0001.0003-CH'

export type SourceFake = ReturnType<typeof createConversationSourceFake>

/** While `error` is set the method throws it; with null the method answers like the in-memory source. */
export interface Failure {
  error: Error | null
}

export interface RecoverySourceOptions {
  failing?: Partial<Record<keyof ConversationSource & string, Failure>>
  /** Methods the test answers itself. */
  overrides?: Partial<ConversationSource>
}

/** The in-memory source, with methods that can be made to fail on demand. A failed call is written to `calls` like any other. */
export function createRecoverySource(init: Partial<ConversationFakeData> = {}, options: RecoverySourceOptions = {}): SourceFake {
  const fake = createConversationSourceFake(init, options.overrides)
  const inner = fake.source as unknown as Record<string, unknown>
  const source: Record<string, unknown> = { ...inner }
  for (const [name, failure] of Object.entries(options.failing ?? {})) {
    const answer = inner[name] as (...args: unknown[]) => unknown
    source[name] = (...args: unknown[]) => {
      if (!failure?.error) return answer(...args)
      fake.calls.push({ method: name, args })
      return Promise.reject(failure.error)
    }
  }
  return { ...fake, source: source as unknown as ConversationSource }
}

export interface OpenOptions extends RecoverySourceOptions {
  session?: Omit<ConversationSessionOptions, 'source'>
  /** Runs after the source exists and before the session reads it: queue `once` answers here. */
  before?: (fake: SourceFake) => void
}

/** A session over a source made from `init`; it is disposed when the test ends. The Flow is opened and its newest chat read. */
export async function openSession(init: Partial<ConversationFakeData> = {}, open: OpenOptions = {}) {
  const fake = createRecoverySource(init, open)
  open.before?.(fake)
  const session = createConversationSession({ source: fake.source, ...open.session })
  onTestFinished(() => session.dispose())
  await session.setScope(RECOVERY_SCOPE)
  await settle(2)
  return { session, ...fake }
}

/** The text of every message on the timeline, in order. */
export function bodies(session: ConversationSession): string[] {
  return session.timeline.value.map((item) => (item.kind === 'message' ? item.turn.body : null)).filter((body): body is string => body !== null)
}

/** The calls of one source method, in order. */
export const recoveryCallsOf = (calls: readonly ConversationCall[], method: string): ConversationCall[] => calls.filter((call) => call.method === method)

/** How many turn reads were a read after a known seq (a recovery or catch-up read, not the opening one). */
export function turnReadsAfter(calls: readonly ConversationCall[]): number {
  return recoveryCallsOf(calls, 'fetchTurns').filter((call) => (call.args[1] as { afterSeq?: number }).afterSeq != null).length
}
