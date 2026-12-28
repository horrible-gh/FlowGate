// Conversation session: the stop state, notices, run status lines, chat errors and the chat reset.
import { computed, type DeepReadonly, reactive, watch } from 'vue'
import { ConversationRequestError } from './api'
import { chatErrorActivity, type ChatErrorRecord, keepLocalChatError, newChatErrorId, readLocalChatErrors, redactChatError } from './chatErrors'
import type { ConversationSource } from './conversationSource'
import { draftUserId } from './drafts'
import { runBodyState, type RunBodyState, runStatusLines, type TurnReadResult } from './runAssessment'
import type { SessionContext, SessionRunDisplayMembers } from './sessionContext'
import type { StartStopState } from './sessionContract'
import { messageOf } from './sessionHelpers'
import { mergeTurns, upsertActivity } from './timeline'
import type { AiRunState, ChatSourceAccess, RunDisplay, SourceAccessMode, StatusActivity, StatusTone } from './types'

export function createSessionRunDisplay(ctx: SessionContext): SessionRunDisplayMembers {
  const { flowRunSeen, followUpMarks, offscreenReplies, runChecks, settingsRefreshedRuns, source, state,
    terminalRuns } = ctx

  // B: messages (local ids) whose AI call the user stopped while they were being stored. Kept
  // until the send action of that message runs (it starts no AI then) or its store fails.
  const stoppedSends = reactive(new Set<string>())
  // 0067 #46: the seq the server gave each accepted message (local id), until its send action runs.
  const acceptedSeqs = new Map<string, number>()
  const startStop = computed<StartStopState>(() => {
    if (state.runId !== null) return state.cancelling ? 'requested' : 'available'
    // A message waiting to be sent again by itself can be stopped too.
    if (!state.sending) return state.pending.some((p) => p.resendAt !== undefined) ? 'available' : 'none'
    const calls = state.pending.filter((p) => !p.failed && (p.sendAction ?? state.settings.sendAction) === 'invoke_ai')
    if (!calls.length) return 'none'
    return calls.every((p) => stoppedSends.has(p.localId)) ? 'requested' : 'available'
  })
  watch(() => state.runId, (runId) => { if (runId === null) state.runDisplay = null }, { flush: 'sync' })
  const hasProviders = computed(() => state.providersStatus === 'ready' && state.providers.length > 0)

  function notify(tone: StatusTone, code: string, detail: string | null = null): void {
    ctx.noticeSeq += 1
    state.notice = { id: ctx.noticeSeq, tone, code, detail }
  }

  // the notice line belongs to the Flow and the chat (or draft) it was
  // raised for. Moving to another Flow, another chat or a new draft clears it, and an answer that
  // arrives after such a move (chat generation `gen` is gone) does not raise one on the new screen.
  function notifyIfCurrent(gen: number, tone: StatusTone, code: string, detail: string | null = null): void {
    if (!ctx.disposed && gen === ctx.chatGen) notify(tone, code, detail)
  }

  function runLine(display: DeepReadonly<RunDisplay> | RunDisplay): StatusActivity {
    return {
      kind: 'status', id: 'local-status-run-running', chatId: state.activeChatId ?? undefined, createdAt: null,
      tone: 'info', code: 'run_running', text: null, run: { providerName: display.providerName, access: display.access },
    }
  }

  function providerName(providerId: string | null | undefined): string | null {
    return providerId ? state.providers.find((p) => p.id === providerId)?.name ?? null : null
  }

  /** The access a call made now gets: the user's stored mode decides the run's token (an edit once is an edit). */
  function accessOfMode(mode: SourceAccessMode): ChatSourceAccess {
    return mode === 'read_only' ? 'read' : mode === 'execute' ? 'execute' : 'read_write'
  }

  /** The server's run detail is the applied value; what it does not say yet keeps what the line already shows. */
  function showRunDetail(run: AiRunState): void {
    const shown = state.runDisplay
    state.runDisplay = {
      providerName: run.providerName ?? providerName(run.providerId) ?? shown?.providerName ?? null,
      access: run.sourceAccess ?? shown?.access ?? null,
    }
  }

  /**
   * B: a refused send / AI call / command decision becomes a line of this chat's history (at its
   * time) instead of the notice above the composer, and is recorded so F5 and reopening the chat bring it back: the
   * server keeps what it answered (4xx / 5xx); what got no answer — or whose record could not be stored — stays in
   * this browser. Only the code, the server's words and the time; never a token or a header.
   */
  function recordChatError(chatId: string, gen: number, code: string, error: unknown, withDetail = true, offScreen = false): void {
    // a failed send is recorded for the chat it went to even after the user left it (`offScreen`),
    // so coming back (or F5) shows it; it is drawn now only when that chat is the open one.
    const current = ctx.isCurrentChat(chatId, gen)
    if (!current && !offScreen) return
    const record: ChatErrorRecord = {
      id: newChatErrorId(), code, occurredAt: new Date().toISOString(),
      message: withDetail && error != null ? redactChatError(messageOf(error)) : '',
    }
    if (current || (!ctx.disposed && state.activeChatId === chatId)) state.activities = upsertActivity(state.activities, chatErrorActivity(chatId, record))
    void persistChatError(chatId, record, error)
  }

  async function persistChatError(chatId: string, record: ChatErrorRecord, error: unknown): Promise<void> {
    const userId = draftUserId()
    const answered = error instanceof ConversationRequestError && error.status !== null
    if (answered && source.recordChatError) {
      try {
        await source.recordChatError(chatId, record)
        return
      } catch {
        // The server could not take it: this browser keeps it instead.
      }
    }
    keepLocalChatError(userId, chatId, record)
  }

  /** The errors this browser kept for the chat (the server's come with its activity read). */
  function restoreLocalChatErrors(chatId: string): void {
    for (const record of readLocalChatErrors(draftUserId(), chatId)) {
      state.activities = upsertActivity(state.activities, chatErrorActivity(chatId, record))
    }
  }

  function runStatusPrefix(chatId: string, runId: string): string {
    return `local-status-run:${encodeURIComponent(chatId)}:${encodeURIComponent(runId)}:`
  }

  /** runBodyState over the turns on screen plus the replies a final read saw above the oldest one on screen. */
  function bodyState(runId: string, read: TurnReadResult['status']): RunBodyState {
    if (offscreenReplies.has(runId)) return 'present'
    const body = runBodyState(state.turns, runId, read)
    return body === 'absent' && ctx.offscreenUnattributed ? 'unattributed' : body
  }

  /** Keeps a read page's turns from the oldest one on screen on; the older ones only leave their reply evidence. */
  function keepOnScreen(page: Awaited<ReturnType<ConversationSource['fetchTurns']>>): Awaited<ReturnType<ConversationSource['fetchTurns']>> {
    const floor = state.hasMoreBefore && state.turns.length > 0 ? state.turns[0].seq : null
    if (floor == null || !page.turns.some((turn) => turn.seq < floor)) return page
    for (const turn of page.turns) {
      if (turn.seq >= floor || turn.seq <= 0 || turn.speaker !== 'ai' || !turn.body.trim()) continue
      if (turn.sourceRunId) offscreenReplies.add(turn.sourceRunId)
      else ctx.offscreenUnattributed = true
    }
    return { ...page, turns: page.turns.filter((turn) => turn.seq >= floor) }
  }

  function renderTerminal(chatId: string, run: AiRunState, read: TurnReadResult): void {
    const prefix = runStatusPrefix(chatId, run.runId)
    const body = bodyState(run.runId, read.status)
    state.activities = state.activities.filter((a) => !a.id.startsWith(prefix))
    for (const line of runStatusLines(run, body, read.status)) {
      state.activities = upsertActivity(state.activities, {
        kind: 'status', id: prefix + line.slot, chatId, runId: run.runId, runResult: { ...run },
        // B: a result line sits at its run's time like any entry of the history. Without a
        // finish time the start places it; only a run with neither stays untimed (after every turn).
        createdAt: run.finishedAt ?? run.startedAt ?? null, tone: line.tone, code: line.code, text: line.text,
      })
    }
    // every end of the tracked run reads the settings again, with or without a reply (an edit-once is over with
    // its call: the button shows read). A run the screen let go at its stop is read here only while no call has started
    // since; a call started after the stop reads them itself before it is sent (sessionAiRun settleStop).
    const tracked = ctx.trackedRunId === run.runId && (state.runId == null || state.runId === run.runId)
    const stopped = ctx.stoppedRuns.has(run.runId) && state.runId == null
    if ((tracked || stopped) && !settingsRefreshedRuns.has(run.runId)) {
      settingsRefreshedRuns.add(run.runId)
      const gen = ctx.chatGen
      void ctx.loadSettings(state.scope, () => ctx.isCurrentChat(chatId, gen) && (state.runId == null || state.runId === run.runId))
    }
  }

  function showRunUnconfirmed(chatId: string, runId: string, startedAt: string | null = null): void {
    const id = runStatusPrefix(chatId, runId) + 'result'
    state.activities = upsertActivity(state.activities, {
      kind: 'status', id, chatId, runId, createdAt: startedAt, tone: 'warning', code: 'run_result_unconfirmed', text: null,
    })
  }

  /**
   * part of the run history could not be confirmed (a list read failed or was cut short, or a run could not be read
   * or proven to belong to this chat). The user can do nothing about it, so it is not shown in the timeline;
   * it goes to the developer console once per history restore, with the chat and the unconfirmed runs.
   */
  function logHistoryUnconfirmed(chatId: string, failedRuns: string[]): void {
    console.warn(`[conversation] run history incomplete for ${chatId}; unconfirmed runs: ${failedRuns.length ? failedRuns.join(', ') : '(run list incomplete)'}`)
  }

  function clearChat(): void {
    terminalRuns.clear()
    runChecks.clear()
    settingsRefreshedRuns.clear()
    offscreenReplies.clear()
    ctx.offscreenUnattributed = false
    ctx.trackedRunId = null
    ctx.historyRequest += 1
    // The old chat's poll ends on its next check; waking it lets that happen now, not after its wait.
    const poll = ctx.livePoll
    ctx.livePoll = null
    poll?.wake?.()
    ctx.recovery = null
    ctx.deferredRefresh = null
    ctx.unsubscribe?.()
    ctx.unsubscribe = null
    state.turns = []
    state.pending = []
    state.sending = false
    // the marks stay stored for the chat (followUps.ts); only the open chat's copy goes.
    followUpMarks.value = { chatId: null, marks: [] }
    ctx.runEnd = null
    // 0067 #2: the old chat's Flow wait ends (its marks stay stored; opening it again waits on).
    const wait = ctx.flowWait
    ctx.flowWait = null
    wait?.wake?.()
    flowRunSeen.value = { chatId: null, locked: false }
    state.activities = []
    state.participants = []
    state.headSeq = 0
    state.readSeq = 0
    ctx.reportedRead = 0
    ctx.turnsReadSeq = 0
    state.hasMoreBefore = false
    state.loadingOlder = false
    state.turnsStatus = 'idle'
    state.turnsError = null
    state.manualCopyText = null
    state.runId = null
    state.cancelling = false
    state.deciding = []
    state.edgeAllowing = null
    state.settings.timeoutSeconds = null
    state.settings.commandTimeoutSeconds = null
    state.settings.cardFollowupLimit = null
    state.myParticipantKey = null
    state.checkpointSeq = null
    state.checkpointKind = null
    state.savingCheckpoint = false
    state.changeWindowEpoch += 1
  }

  function applyPage(page: Awaited<ReturnType<ConversationSource['fetchTurns']>>, participantsComplete = false): void {
    if (page.myParticipantKey != null) state.myParticipantKey = page.myParticipantKey
    state.turns = mergeTurns(state.turns, page.turns)
    state.headSeq = Math.max(state.headSeq, page.headSeq)
    // Empty scroll pages omit metadata; an includeHead response is authoritative, even empty.
    if (participantsComplete || page.participants.length > 0) state.participants = page.participants
    if (page.myReadSeq != null) state.readSeq = Math.max(state.readSeq, page.myReadSeq)
  }

  function noteTurnsRead(page: Awaited<ReturnType<ConversationSource['fetchTurns']>>, afterSeq: number | null): void {
    if (afterSeq != null && afterSeq > ctx.turnsReadSeq) return
    const last = page.nextAfterSeq ?? page.turns.at(-1)?.seq ?? afterSeq ?? 0
    ctx.turnsReadSeq = Math.max(ctx.turnsReadSeq, last)
  }

  function oldestSeq(): number {
    return state.turns.length > 0 ? state.turns[0].seq : state.headSeq + 1
  }

  return {
    liveStart: null,
    stoppedSends, acceptedSeqs, startStop, hasProviders, notify, notifyIfCurrent, runLine, providerName,
    accessOfMode, showRunDetail, recordChatError, restoreLocalChatErrors, bodyState, keepOnScreen, renderTerminal,
    showRunUnconfirmed, logHistoryUnconfirmed, clearChat, applyPage, noteTurnsRead, oldestSeq,
  }
}
