// Conversation session: the automatic resend of a message whose send got no answer or a 5xx.
//
// A failed send is followed at once by a "connection is back" signal whenever any other request still works, so the
// signal alone must not send it again. Each message waits its own time (SEND_RESEND_DELAYS_MS), a limited number of
// times; then it stays failed with its retry. A retry by the user starts the count again.
import { connectionLost } from '@shared/connectionStatus'
import type { SessionContext, SessionResendMembers } from './sessionContext'
import { SEND_RESEND_DELAYS_MS } from './sessionContract'
import { isInterruptedSendFailure } from './sessionOutbox'
import type { PendingTurn, SendFailure } from './timeline'

/** How soon a resend that is due but cannot go yet (server unreachable, another message on its way) looks again. */
const RECHECK_MS = 1000

interface Resend {
  /** Automatic resends planned so far. */
  tries: number
  failedAt: number
  /** When it is sent again; null: not by itself any more (limit reached, or stopped by the user). */
  at: number | null
  timer: ReturnType<typeof setTimeout> | null
}

export function createSessionResend(ctx: SessionContext): SessionResendMembers {
  const { outbox, ownerKey, publishOutbox, state } = ctx
  const resends = new Map<string, Resend>()
  let resending = false

  function disarm(resend: Resend): void {
    if (resend.timer !== null) clearTimeout(resend.timer)
    resend.timer = null
  }

  function arm(localId: string, resend: Resend, ms: number): void {
    disarm(resend)
    resend.timer = setTimeout(() => fire(localId), ms)
  }

  function dropResend(localId: string): void {
    const resend = resends.get(localId)
    if (resend) disarm(resend)
    resends.delete(localId)
  }

  function clearResends(): void {
    for (const localId of [...resends.keys()]) dropResend(localId)
  }

  function planResend(localId: string, failure: SendFailure, stopped: boolean): number | undefined {
    const tries = resends.get(localId)?.tries ?? 0
    dropResend(localId)
    if (ctx.disposed || !isInterruptedSendFailure(failure)) return undefined
    const failedAt = Date.now()
    const delay = stopped ? undefined : SEND_RESEND_DELAYS_MS[tries]
    if (delay === undefined) {
      resends.set(localId, { tries, failedAt, at: null, timer: null })
      return undefined
    }
    const resend: Resend = { tries: tries + 1, failedAt, at: failedAt + delay, timer: null }
    resends.set(localId, resend)
    arm(localId, resend, delay)
    return failedAt + delay
  }

  function fire(localId: string): void {
    const resend = resends.get(localId)
    if (!resend || resend.at === null || ctx.disposed) return
    resend.timer = null
    // A timer may run a moment early by the clock.
    resend.at = Math.min(resend.at, Date.now())
    // Its chat is not open: opening it again sends the message.
    if (!state.pending.some((p) => p.localId === localId)) return
    if (connectionLost.value || resending || state.sending || state.turnsStatus !== 'ready') arm(localId, resend, RECHECK_MS)
    else void resendDue(Number.POSITIVE_INFINITY)
  }

  /** `gap`: how long after its last failure a message may go before its time. */
  function isDue(item: PendingTurn, gap: number): boolean {
    if (!item.failed || !isInterruptedSendFailure(item.failure)) return false
    const resend = resends.get(item.localId)
    if (!resend) return true
    if (resend.at === null) return false
    const now = Date.now()
    return now >= resend.at || now - resend.failedAt >= gap
  }

  async function resendDue(gap: number): Promise<void> {
    const chatId = state.activeChatId
    if (ctx.disposed || resending || !chatId || state.turnsStatus !== 'ready') return
    resending = true
    const tried = new Set<string>()
    try {
      while (!ctx.disposed && state.activeChatId === chatId) {
        const item = state.pending.find((p) => !tried.has(p.localId) && isDue(p, gap))
        if (!item) return
        const { localId } = item
        tried.add(localId)
        const resend = resends.get(localId)
        if (resend) disarm(resend)
        const ok = await ctx.sendAgain(localId)
        // Not tried after all (another message was on its way): the same plan stands, look again shortly.
        if (!ok && resend && resend.at !== null && resends.get(localId) === resend) arm(localId, resend, RECHECK_MS)
      }
    } finally {
      resending = false
    }
  }

  function resendInterrupted(online = false): Promise<void> {
    return resendDue(online ? 0 : SEND_RESEND_DELAYS_MS[0])
  }

  function stopResends(): void {
    const chatId = state.activeChatId
    const waiting = new Set(state.pending.filter((p) => p.resendAt !== undefined).map((p) => p.localId))
    if (!chatId || !waiting.size) return
    for (const localId of waiting) {
      const resend = resends.get(localId)
      if (!resend) continue
      disarm(resend)
      resend.at = null
    }
    const owner = ownerKey(chatId)
    publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => waiting.has(p.localId) ? { ...p, resendAt: undefined } : p))
  }

  return { planResend, dropResend, clearResends, resendInterrupted, stopResends }
}
