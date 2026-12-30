// Conversation session: the screen views, the follow-up marks and the wait for the Flow run.
import { computed, ref, watch } from 'vue'
import { messageImageUrl } from './api'
import { draftUserId } from './drafts'
import { flowWaitingFollowUps, type FollowUpMark, followUpStorageKey, type FollowUpView, readFollowUps, replyNowRequested, type RunEnd, waitingFollowUps, waitingMessageSeqs, withFlowWait, withFollowUp, withoutFlowWait, withoutReplyNow, writeFollowUps } from './followUps'
import { finishedRunFailed } from './runAssessment'
import { FLOW_RUN_LOCKED, type SessionContext, type SessionFollowUpsMembers } from './sessionContext'
import { FLOW_WAIT_POLL_MS } from './sessionContract'
import { buildTimeline } from './timeline'
import type { AiRunState, ProviderOrigin, StatusActivity } from './types'

export function createSessionFollowUps(ctx: SessionContext): SessionFollowUpsMembers {
  const { sleep, source, state, terminalRuns } = ctx

  const activeChat = computed(() => state.chats.find((c) => c.id === state.activeChatId) ?? null)
  // D: while a run goes on, ONE status line says which AI runs it and with which access. It is
  // untimed — the newest thing in the chat, after every turn — and goes the moment the run ends (runId null), when the
  // run's own result lines take over.
  const timeline = computed(() => {
    const display = state.runId !== null ? state.runDisplay : null
    // a person's message sent with [AI 호출] while the AI was answering waits ("대기")
    // for the answer that follows the current one, and one untimed line after every entry says so (with how many wait).
    const view = followUp.value
    const activities = display || view
      ? [...state.activities, ...(display ? [ctx.runLine(display)] : []), ...(view ? [followUpLine(view)] : [])]
      : state.activities
    const flowId = state.scope?.groupId
    const items = buildTimeline(state.turns, activities, state.pending, state.readSeq,
      flowId ? (imageId) => messageImageUrl(flowId, imageId) : undefined)
    if (!view) return items
    const waiting = new Set(view.waitingSeqs)
    return items.map((item) => item.kind === 'message' && !item.pending && !item.failed && item.turn.speaker === 'user' &&
      waiting.has(item.turn.seq) ? { ...item, waiting: true } : item)
  })
  const running = computed(() => state.runId !== null)
  /**
   * the follow-up ("Continue answering"), judged from the chat, not from the screen.
   *
   * A message sent with [AI 호출] while the chat's AI answers is stored at once; its AI call is not started next to
   * the running one (one run per chat). It is marked instead (followUps.ts: kept in this browser per user and chat, so
   * F5, another chat or Flow and another tab of this browser keep it) and, once the run has ended, ONE call answers
   * every waiting message — on the AI of the latest one. The same happens to a message whose call met another tab's
   * run (409 run_in_progress): that run is followed and judged when it ends. When the run ends:
   *   - stopped ([중지]) or failed (or its end could not be confirmed): no call; the marks go, the messages stay —
   *     except a stop made by [Stop now and answer again] (card 3: the marks carry `replyNow`), which is called for as if
   *     the run had ended done: the stop and the new call are one act;
   *   - done: the marks an AI answer has read since (`based_on_seq`, else `stale_since_seq`) go; the rest are called
   *     for once (`auto`) — a follow-up that ends without covering them does not call again (no loop).
   * Opening a chat whose run ended meanwhile (F5, back from another chat) judges the same way from its last run.
   */
  const followUpMarks = ref<{ chatId: string | null; marks: FollowUpMark[] }>({ chatId: null, marks: [] })
  const followUp = computed<FollowUpView | null>(() => {
    const chatId = state.activeChatId
    const shown = followUpMarks.value
    if (!chatId || shown.chatId !== chatId || !shown.marks.length) return null
    const waiting = waitingFollowUps(state.turns, shown.marks)
    if (!waiting.length) return null
    const waitingSeqs = waitingMessageSeqs(state.turns, shown.marks)
    // 0067 #2: a call refused for the Flow waits with no run of the chat at all (and keeps waiting while its retry starts).
    if (waiting.some((m) => m.flow)) {
      return { chatId, reason: 'flow_run', waitingSeqs, count: waitingSeqs.length, stopping: false, editsFiles: false }
    }
    if (state.runId === null) return null
    return {
      chatId, reason: 'run', waitingSeqs, count: waitingSeqs.length,
      stopping: replyNowRequested(state.turns, shown.marks),
      // the run's own access once its detail is read; before that (an adopted run, F5) the chat's mode, the safe side.
      editsFiles: (state.runDisplay?.access ?? ctx.accessOfMode(state.settings.sourceAccessMode)) === 'read_write',
    }
  })

  function followUpLine(view: FollowUpView): StatusActivity {
    return {
      kind: 'status', id: 'local-status-follow-up', chatId: view.chatId, createdAt: null, tone: 'info',
      code: view.reason === 'flow_run' ? 'follow_up_flow_waiting' : 'follow_up_waiting',
      text: view.count > 0 ? String(view.count) : null,
    }
  }

  /** Reads the open chat's marks again (its chat opened, or another tab changed them). */
  function refreshFollowUps(chatId: string): void {
    if (ctx.disposed || state.activeChatId !== chatId) return
    followUpMarks.value = { chatId, marks: readFollowUps(draftUserId(), chatId) }
  }

  function storeFollowUps(chatId: string, marks: FollowUpMark[]): void {
    writeFollowUps(draftUserId(), chatId, marks)
    if (!ctx.disposed && state.activeChatId === chatId) followUpMarks.value = { chatId, marks }
  }

  /** Marks one message sent with [AI 호출] as waiting for the chat's next answer. */
  function queueFollowUp(chatId: string, seq: number, providerId: string, providerOrigin?: ProviderOrigin): void {
    if (!providerId) return
    const mark: FollowUpMark = { seq, providerId, at: Date.now(), ...(providerOrigin ? { providerOrigin } : {}) }
    storeFollowUps(chatId, withFollowUp(readFollowUps(draftUserId(), chatId), mark))
  }

  function noteRunEnd(chatId: string, gen: number, end: RunEnd): void {
    ctx.runEnd = { chatId, gen, end }
  }

  function runEndOf(run: AiRunState): RunEnd {
    if (run.endReason === 'cancelled') return 'stopped'
    const succeeded = (run as { succeeded?: boolean | null }).succeeded
    if (run.status !== 'finished' || succeeded === false || finishedRunFailed(run.endReason, run.exitCode)) return 'failed'
    return 'done'
  }

  /** Judges the open chat's marks once its run has ended `end` (see above). */
  function settleFollowUp(chatId: string, gen: number, end: RunEnd): void {
    if (!ctx.isCurrentChat(chatId, gen) || running.value || state.turnsStatus !== 'ready') return
    const marks = readFollowUps(draftUserId(), chatId)
    if (!marks.length) {
      refreshFollowUps(chatId)
      return
    }
    const unanswered = waitingFollowUps(state.turns, marks)
    // 0067 #2: messages waiting for the Flow are called by the Flow wait, not by the end of the chat's own run.
    if (unanswered.some((m) => m.flow)) {
      void runFlowWait(chatId, gen)
      return
    }
    // card 3: a run stopped for [Stop now and answer again] is answered again; a failed one never is, and a [Stop] pressed
    // by the person (which cleared the `replyNow` marks) is not.
    const waiting = end === 'done' || (end === 'stopped' && unanswered.some((m) => m.replyNow)) ? unanswered : []
    // the marks it calls for stay (as `auto`) until the next end: a mark is answered at most once automatically.
    storeFollowUps(chatId, withoutReplyNow(waiting).map((m) => ({ ...m, auto: true })))
    const latest = waiting.at(-1)
    // the mode is read after the answer ended: what that answer could do is over, a mode pressed meanwhile is on.
    if (latest) void ctx.startAiRun(latest.providerId, latest.providerOrigin, null, false, undefined, true)
  }

  /**
   * A chat opened (or reopened) with marks and no run going on: its run ended while this screen did not watch it. The
   * chat's last run decides — when it ended after the first waiting mark was queued (a minute of clock skew allowed).
   */
  async function settleFollowUpOnOpen(chatId: string, gen: number, ready: Promise<unknown>): Promise<void> {
    refreshFollowUps(chatId)
    if (!followUpMarks.value.marks.length) return
    await ready
    if (!ctx.isCurrentChat(chatId, gen) || running.value) return
    const marks = readFollowUps(draftUserId(), chatId)
    const waiting = waitingFollowUps(state.turns, marks)
    if (!waiting.length) {
      storeFollowUps(chatId, [])
      return
    }
    // 0067 #2: still waiting for the Flow (F5, back from another chat): the wait goes on here.
    if (waiting.some((m) => m.flow)) {
      void runFlowWait(chatId, gen)
      return
    }
    const since = Math.min(...waiting.map((m) => m.at)) - 60_000
    const ended = (run: AiRunState) => Date.parse(run.finishedAt ?? run.startedAt ?? '') || 0
    const last = [...terminalRuns.values()].sort((a, b) => ended(b) - ended(a))[0]
    settleFollowUp(chatId, gen, last && ended(last) >= since ? runEndOf(last) : 'done')
  }

  /**
   * the end of a run [중지] let go of at once (its input opened when the server took the stop) is judged here,
   * when the run has really ended -- the same as any end. A call the chat started since judges the marks at its own end.
   */
  function settleStoppedRun(chatId: string, gen: number, end: RunEnd): void {
    if (running.value) return
    void Promise.resolve().then(() => settleFollowUp(chatId, gen, end))
  }

  watch(() => state.runId, (runId) => {
    if (runId !== null) return
    const ended = ctx.runEnd
    ctx.runEnd = null
    if (ended) void Promise.resolve().then(() => settleFollowUp(ended.chatId, ended.gen, ended.end))
  })
  /**
   * an edit / edit-once / execute call while a card of the Flow runs.
   *
   * The server refuses it (409 `graph_run_locked` while the Flow's Graph run is running, paused or stopping; 409
   * `run_in_progress` while another run — a card's, or another chat's edit — holds the group's AI slot). That is no
   * error any more: the message is marked to wait for the Flow (`flow`, kept like every mark), the line says
   * «Will resume replying when the card run ends», and the open chat looks at the Flow's run every FLOW_WAIT_POLL_MS (or at once when
   * the Designer's run lock goes off). A paused / stopping run is waited through. Once the run is over ONE call answers
   * every waiting message; refused again, it waits again (no error, no count); failing otherwise, the wait ends with
   * the error like any call. [중지] on the line gives up the wait only — the card is never touched. Only the open chat
   * waits actively; another chat's marks wait in storage and its wait goes on once it is opened.
   */
  const flowRunSeen = ref<{ chatId: string | null; locked: boolean }>({ chatId: null, locked: false })
  // only while the open chat waits for its Flow: otherwise the Designer's own run lock tells it (ConversationPanel).
  const flowRunning = computed(() => flowRunSeen.value.chatId !== null && flowRunSeen.value.chatId === state.activeChatId &&
    flowRunSeen.value.locked && followUp.value?.reason === 'flow_run')

  const flowIdOf = (chatId: string) => chatId.split('.').slice(0, 3).join('.')

  function noteFlowRun(chatId: string, status: string | null): void {
    flowRunSeen.value = { chatId, locked: !!status && FLOW_RUN_LOCKED.has(status) }
  }

  /** The chat's call met the Flow: its message (and the ones this call answered) wait for the Flow from now on. */
  function enterFlowWait(chatId: string, gen: number, providerId: string, providerOrigin: ProviderOrigin | undefined,
    forSeq: number | null, flowLocked: boolean): void {
    const onScreen = ctx.isCurrentChat(chatId, gen)
    // a bare [AI 호출] names no message: it waits to answer the chat as it stands (its latest turn).
    const seq = forSeq ?? (onScreen ? state.turns.at(-1)?.seq ?? null : null)
    const mark: FollowUpMark | null = seq !== null && providerId
      ? { seq, providerId, at: Date.now(), flow: true, ...(providerOrigin ? { providerOrigin } : {}) }
      : null
    storeFollowUps(chatId, withFlowWait(onScreen ? state.turns : [], readFollowUps(draftUserId(), chatId), mark))
    if (flowLocked) noteFlowRun(chatId, 'running')
    if (onScreen) void runFlowWait(chatId, gen)
  }

  function wakeFlowWait(): void {
    const wait = ctx.flowWait
    if (!wait) return
    wait.due = true
    wait.wake?.()
  }

  function cancelFlowWait(): void {
    const chatId = state.activeChatId
    if (!chatId) return
    storeFollowUps(chatId, withoutFlowWait(readFollowUps(draftUserId(), chatId)))
    wakeFlowWait()
  }

  /** The open chat's wait for its Flow (one per chat; see above). */
  async function runFlowWait(chatId: string, gen: number): Promise<void> {
    if (ctx.disposed || !ctx.isCurrentChat(chatId, gen)) return
    if (ctx.flowWait && ctx.flowWait.chatId === chatId && ctx.flowWait.gen === gen) return
    ctx.flowWait?.wake?.()
    const me: { chatId: string; gen: number; wake: (() => void) | null; due: boolean } = { chatId, gen, wake: null, due: false }
    ctx.flowWait = me
    const current = () => !ctx.disposed && ctx.flowWait === me && ctx.isCurrentChat(chatId, gen)
    try {
      for (;;) {
        if (!me.due) {
          await new Promise<void>((resolve) => {
            me.wake = resolve
            void sleep(FLOW_WAIT_POLL_MS).then(resolve)
          })
        }
        me.wake = null
        me.due = false
        if (!current()) return
        const waiting = flowWaitingFollowUps(state.turns, readFollowUps(draftUserId(), chatId))
        if (!waiting.length) {
          refreshFollowUps(chatId)
          return
        }
        // the chat's own run (another tab answered meanwhile) or its history being read: look again on the next tick.
        if (running.value || state.turnsStatus !== 'ready') continue
        if (source.fetchFlowRunStatus) {
          let status: string | null
          try {
            status = await source.fetchFlowRunStatus(flowIdOf(chatId))
          } catch {
            if (!current()) return
            continue
          }
          if (!current()) return
          noteFlowRun(chatId, status)
          if (status && FLOW_RUN_LOCKED.has(status)) continue
        }
        const latest = waiting.at(-1)!
        const outcome = await ctx.startAiRun(latest.providerId, latest.providerOrigin, null, true)
        if (!current()) return
        // refused for the Flow again: wait on. Anything else ends this wait (a run answers, or the call failed).
        if (outcome === 'flow') continue
        if (outcome === 'failed' || outcome === 'stopped' || outcome === 'skipped') {
          storeFollowUps(chatId, withoutFlowWait(readFollowUps(draftUserId(), chatId)))
        }
        return
      }
    } finally {
      if (ctx.flowWait === me) ctx.flowWait = null
    }
  }

  // another tab of this browser changed the open chat's marks (queued, answered, called for).
  const onStorage = (event: StorageEvent) => {
    const chatId = state.activeChatId
    if (chatId && event.key === followUpStorageKey(draftUserId(), chatId)) refreshFollowUps(chatId)
  }
  if (typeof window !== 'undefined') window.addEventListener('storage', onStorage)

  return {
    // how the open chat's last run ended, noted right before its runId goes to null (read by the watch below).
    runEnd: null,
    flowWait: null,
    activeChat, timeline, running, followUpMarks, followUp, storeFollowUps, queueFollowUp, noteRunEnd, runEndOf,
    settleFollowUpOnOpen, settleStoppedRun, flowRunSeen, flowRunning, enterFlowWait, wakeFlowWait, cancelFlowWait, onStorage,
  }
}
