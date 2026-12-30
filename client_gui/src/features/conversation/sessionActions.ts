// Conversation session: command decisions, AI pick, checkpoint, stopping, mentions, edits, settings and dispose.
import { ConversationRequestError } from './api'
import { draftUserId } from './drafts'
import { readFollowUps, waitingFollowUps, withoutReplyNow } from './followUps'
import type { SessionActionsMembers, SessionContext, StopOutcome } from './sessionContext'
import { isNoResponse, isSourceLocked, messageOf } from './sessionHelpers'
import { forgetStartStop, readStartStops, rememberStartStop } from './sessionOutbox'
import { mergeTurns, upsertActivity } from './timeline'
import type { ChatSettings, ChatSettingsPatch, CheckpointKind, CommandDecision, CommandRequestActivity, ConversationActivity, SourceAccessMode } from './types'

export function createSessionActions(ctx: SessionContext): SessionActionsMembers {
  const { applySettings, cancelFlowWait, chatProviders, followUp, isCurrentChat, loadActivities, loadSettings,
    noteRunEnd, notify, notifyIfCurrent, oldestSeq, onStorage, ownerKey, persistChatProvider, readTurnPages,
    recordChatError, settingsCurrent, source, state, stopProviderChanges, stopRevealWatch, stoppedSends,
    storeFollowUps, titleGuard } = ctx

  // ── Command requests ───────────────────────────────────────────────────────────────
  /**
   * Only a pending request the user may still decide is sent. The optimistic
   * approving / rejecting state lives only while the call is in flight: a success replaces the
   * card with the server's request, any failure puts the card back first, and either way the
   * activity is read once more so the card ends on the server's state.
   */
  async function decideCommand(commandId: string, decision: CommandDecision): Promise<void> {
    const chatId = state.activeChatId
    const current = state.activities.find((a): a is CommandRequestActivity => a.kind === 'command' && a.id === commandId)
    if (!chatId || !current || current.state !== 'pending_approval' || current.decisionForbidden || state.deciding.includes(commandId)) return
    const gen = ctx.chatGen
    state.deciding = [...state.deciding, commandId]
    state.activities = upsertActivity(state.activities, { ...current, state: decision === 'approve' ? 'approving' : 'rejecting' })
    try {
      const decided = await source.decideCommand(chatId, commandId, decision)
      if (!isCurrentChat(chatId, gen)) return
      state.activities = upsertActivity(state.activities, decided)
    } catch (error) {
      if (!isCurrentChat(chatId, gen)) return
      const status = error instanceof ConversationRequestError ? error.status : null
      if (status === 403) {
        // Not this user's request to decide: the server state stays, the buttons go.
        state.activities = upsertActivity(state.activities, { ...current, decisionForbidden: true })
        notify('warning', 'command_decision_forbidden')
      } else {
        state.activities = upsertActivity(state.activities, current)
        // 409: someone or something already settled it — the re-read shows how; no retry.
        // 404: the re-read drops the card if the server no longer has it.
        // Network / 5xx: the card is pending again and can be pressed again.
        if (status === 409) notify('info', 'command_already_handled')
        else if (status !== 404) recordChatError(chatId, gen, 'command_decision_failed', error)
      }
    } finally {
      state.deciding = state.deciding.filter((id) => id !== commandId)
      ctx.activityStaleUpTo = ctx.activityReads
    }
    if (isCurrentChat(chatId, gen)) await loadActivities(chatId, gen)
  }

  // ── Chat AI run (STOP) ─────────────────────────────────────
  function selectProvider(providerId: string): void {
    if (!state.providers.some((p) => p.id === providerId)) return
    const changed = state.selectedProviderId !== providerId
    state.selectedProviderId = providerId
    state.providerOrigin = 'user_pick'
    const chatId = state.activeChatId
    // the user's own pick settles the chat's (or the draft's) AI: a Flow's AI still being read is not waited for.
    if (source.fetchChatDocSettings) {
      state.chatProviderStatus = 'ready'
      state.chatProviderError = null
    }
    // stored as the Flow's pick at once — also in a draft, so the draft reopened later (another tab, another Flow and
    // back) starts on it instead of falling back to my default AI.
    if (!source.saveChatDocSettings) return
    if (!chatId) {
      if (changed || state.settings.providerId !== providerId) persistChatProvider(null, providerId)
      return
    }
    const key = ownerKey(chatId)
    if (!changed && chatProviders.get(key)?.providerId === providerId) return
    chatProviders.set(key, { providerId, origin: 'user_pick' })
    persistChatProvider(chatId, providerId)
  }

  async function setCheckpoint(seq: number | null, kind: CheckpointKind = 'include'): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || !source.saveChatDocSettings || state.savingCheckpoint) return
    if (seq === state.checkpointSeq && (seq == null || kind === state.checkpointKind)) return
    const gen = ctx.chatGen
    state.savingCheckpoint = true
    try {
      const saved = await source.saveChatDocSettings(
        chatId,
        seq == null ? { context_checkpoint_seq: null } : { context_checkpoint_seq: seq, context_checkpoint_kind: kind },
      )
      if (isCurrentChat(chatId, gen)) {
        state.checkpointSeq = saved.checkpointSeq
        state.checkpointKind = saved.checkpointKind
      }
    } catch (error) {
      if (isCurrentChat(chatId, gen)) notify('danger', 'checkpoint_failed', messageOf(error))
    } finally {
      if (isCurrentChat(chatId, gen)) state.savingCheckpoint = false
    }
  }

  /** B: the open chat's message is being stored: keep it, start no AI call for it. One waiting to be sent again stops waiting. */
  function stopPendingSend(): void {
    ctx.stopResends()
    if (!state.sending) return
    for (const item of state.pending) {
      if (!item.failed && (item.sendAction ?? state.settings.sendAction) === 'invoke_ai') stoppedSends.add(item.localId)
    }
  }

  /**
   * B: the AI call is starting and /start has not named its run. The press is stopped by its
   * request id; the answer says whether anything was started:
   * - `cancelled`: nothing was and nothing will be -- the press ends here ("stopped");
   * - `cancel_pending` / `cancelling` / `finished`: the run exists or is about to; the server stops it and /start names
   *   it, so pollRun shows it stopping and ending.
   * A stop without an answer (network) is kept for an F5 and shown as unconfirmed; the button can be pressed again.
   */
  async function stopStarting(chatId: string): Promise<StopOutcome> {
    const press = ctx.liveStart
    if (!press || press.chatId !== chatId || press.stopRequested || !source.cancelChatStart) return 'idle'
    press.stopRequested = true
    state.cancelling = true
    const gen = ctx.chatGen
    rememberStartStop({ userId: draftUserId(), chatId, requestId: press.requestId, at: Date.now() })
    try {
      const answer = await source.cancelChatStart(chatId, press.requestId)
      forgetStartStop(press.requestId)
      if (answer.state !== 'cancelled') return 'sent'
      press.stopped = true
      if (!isCurrentChat(chatId, gen) || state.runId !== 'starting' || ctx.liveStart !== press) return 'sent'
      noteRunEnd(chatId, gen, 'stopped')
      state.runId = null
      state.cancelling = false
      notify('info', 'start_stopped')
      // every end reads the settings again (the mode shown is the server's).
      void loadSettings(state.scope, () => isCurrentChat(chatId, gen) && state.runId === null)
      return 'sent'
    } catch (error) {
      if (!isNoResponse(error)) forgetStartStop(press.requestId)
      press.stopRequested = false
      if (!isCurrentChat(chatId, gen)) return isNoResponse(error) ? 'unconfirmed' : 'refused'
      state.cancelling = false
      if (isNoResponse(error)) notify('warning', 'cancel_unconfirmed')
      else notify('danger', 'cancel_failed', messageOf(error))
      return isNoResponse(error) ? 'unconfirmed' : 'refused'
    }
  }

  /** B: stops left in sessionStorage by a page that was reloaded before the server answered. */
  function replayStartStops(): void {
    if (!source.cancelChatStart) return
    const userId = draftUserId()
    for (const entry of readStartStops()) {
      if (entry.userId !== userId) continue
      void source.cancelChatStart(entry.chatId, entry.requestId).then(
        () => forgetStartStop(entry.requestId),
        (error: unknown) => { if (!isNoResponse(error)) forgetStartStop(entry.requestId) },
      )
    }
  }

  /**
   * The stop of the open chat's run, shared by [Stop] and [Stop now and answer again] (card 3): the same requests, the same notices.
   * [Stop] (`release`) lets the screen go as soon as the server takes the stop; [Stop now and answer again] keeps the
   * run on screen until it has ended (its new call follows that end).
   */
  async function stopCurrentRun(release = true): Promise<StopOutcome> {
    const runId = state.runId
    const chatId = state.activeChatId
    if (!chatId || state.cancelling) return 'idle'
    if (!runId) {
      stopPendingSend()
      return 'idle'
    }
    if (runId === 'starting') return stopStarting(chatId)
    state.cancelling = true
    const gen = ctx.chatGen
    try {
      await source.cancelRun(runId)
      if (isCurrentChat(chatId, gen) && state.runId === runId) {
        // the chat's next call waits for this run's end and reads the settings before it is sent.
        ctx.stopSettles.set(chatId, runId)
        if (release) {
          // the screen lets go now (input open). pollRun goes on reading the run's end in the background --
          // result line, last turn, activity, settings, and the follow-up judgement of how it really ended.
          ctx.stoppedRuns.add(runId)
          state.runId = null
          state.cancelling = false
        }
      }
      return 'sent'
    } catch (error) {
      if (!isCurrentChat(chatId, gen) || state.runId !== runId) return 'sent'
      const status = error instanceof ConversationRequestError ? error.status : null
      // the run is gone already: its end is what pollRun is about to see.
      if (status === 404 || status === 410) return 'sent'
      state.cancelling = false
      // B: no answer is not a refusal -- the stop may have arrived; say so, and allow another press.
      if (isNoResponse(error)) {
        notifyIfCurrent(gen, 'warning', 'cancel_unconfirmed')
        return 'unconfirmed'
      }
      notifyIfCurrent(gen, 'danger', 'cancel_failed', messageOf(error))
      return 'refused'
    }
  }

  /** Takes the press of [Stop now and answer again] off the open chat's waiting messages (the marks stay). */
  function clearReplyNow(chatId: string): void {
    const marks = readFollowUps(draftUserId(), chatId)
    if (marks.some((m) => m.replyNow)) storeFollowUps(chatId, withoutReplyNow(marks))
  }

  async function stopRun(): Promise<void> {
    const chatId = state.activeChatId
    // [Stop] is the person giving up this answer: a stop that [Stop now and answer again] left unconfirmed (no answer, the run
    // went on) must not turn it into a new call. While that stop is in flight (`cancelling`) this press does nothing.
    if (chatId && !state.cancelling) clearReplyNow(chatId)
    // 0067 #2: no run, only a wait for the Flow — [중지] gives up the wait (the card goes on).
    if (state.runId === null && !state.sending && followUp.value?.reason === 'flow_run') {
      cancelFlowWait()
      return
    }
    await stopCurrentRun()
  }

  /**
   * stop the running answer and answer again, as ONE act.
   *
   * The press marks the waiting messages (`replyNow`, kept like the marks themselves) BEFORE it asks for the stop, so
   * the flag is there whenever the run's end is judged: by this screen, by another tab, or after an F5. The stop is the
   * one [중지] sends. The new call is not started here: settleFollowUp starts it when the run has ended (the stop is
   * confirmed by the run's own end, the same as every other end), and it calls once (`auto`) for every waiting message.
   * Pressing again while the stop is in flight, or after the flag is set, does nothing — so two presses are one call.
   */
  async function replyNow(): Promise<void> {
    const chatId = state.activeChatId
    const view = followUp.value
    if (!chatId || !view || view.stopping || state.cancelling || state.runId === null) return
    const marks = readFollowUps(draftUserId(), chatId)
    const waiting = new Set(waitingFollowUps(state.turns, marks).map((m) => m.seq))
    if (!waiting.size) return
    storeFollowUps(chatId, marks.map((m) => (waiting.has(m.seq) ? { ...m, replyNow: true } : m)))
    const outcome = await stopCurrentRun(false)
    // nothing was stopped (no run to stop, or the server refused): back to waiting for the run to end by itself. No
    // answer to the stop (`unconfirmed`) keeps the press: the stop may have arrived.
    if (outcome === 'idle' || outcome === 'refused') clearReplyNow(chatId)
  }

  // ── Mention / settings ─────────────────────────────────────────────────────────────
  async function issueMention(): Promise<string | null> {
    const chatId = state.activeChatId
    if (!chatId || state.copyingMention) return null
    state.copyingMention = true
    const settingsScope = state.scope ? { ...state.scope } : null
    const gen = ctx.chatGen
    try {
      const mention = await source.issueChatMention(chatId)
      // An edit_once one-shot may have just been consumed server-side.
      if (gen === ctx.chatGen) void loadSettings(settingsScope)
      return mention
    } catch (error) {
      if (isSourceLocked(error)) recordChatError(chatId, gen, 'source_locked', error, false)
      else notifyIfCurrent(gen, 'danger', 'mention_failed', messageOf(error))
      return null
    } finally {
      state.copyingMention = false
    }
  }

  function setManualCopyText(text: string | null): void {
    state.manualCopyText = text || null
  }

  async function mutateTurn(seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version?: number): Promise<void> {
    const chatId = state.activeChatId
    const gen = ctx.chatGen
    const turn = state.turns.find((t) => t.seq === seq)
    if (!chatId || !source.mutateTurn || !turn) { done(false); return }
    try {
      const saved = await source.mutateTurn(chatId, seq, version ?? turn.messageVersion ?? 1, body)
      if (isCurrentChat(chatId, gen)) state.turns = mergeTurns(state.turns, [saved])
      done(true)
    } catch (error) {
      if (isCurrentChat(chatId, gen)) await readTurnPages(chatId, Math.max(0, oldestSeq() - 1), () => isCurrentChat(chatId, gen))
      done(false, messageOf(error))
    }
  }

  async function saveSettings(patch: ChatSettingsPatch): Promise<boolean> {
    if (state.savingSettings || state.pendingSourceMode) return false
    const gen = ctx.scopeGen
    const scope = state.scope ? { ...state.scope } : null
    if (('source_access_mode' in patch || 'provider_id' in patch) && !scope) return false
    const request = ++ctx.settingsRequest
    const mark = ctx.settingsMark()
    // What this save sends is confirmed by its answer; the rest of the answer never undoes a newer confirmed value.
    const savedLimits = 'timeout_seconds' in patch || 'command_timeout_seconds' in patch || 'card_followup_limit' in patch
    state.savingSettings = true
    try {
      // Every value of the window is mine: one PATCH of /me/chat-settings.
      const settings = await source.saveChatSettings(patch, scope ?? undefined)
      return settingsCurrent(gen, scope) && request === ctx.settingsRequest &&
        applySettings(settings, scope, { mark, write: true, savedLimits, savedPick: 'provider_id' in patch,
          ...('source_access_mode' in patch ? {} : { mode: 'keep' as const }) })
    } catch (error) {
      if (settingsCurrent(gen, scope)) notify('danger', 'settings_failed', messageOf(error))
      return false
    } finally {
      if (settingsCurrent(gen, scope)) state.savingSettings = false
    }
  }

  /**
   * Server-confirmed only: the selection moves once the PATCH answers. The mode shown is saved again too; calls
   * of the Flow wait for this save (callMode), and a settings read sent meanwhile neither drops nor undoes its answer.
   */
  async function setSourceMode(mode: SourceAccessMode): Promise<void> {
    if (state.pendingSourceMode || state.savingSettings || !state.scope) return
    const scope = { ...state.scope }
    // The answer is the Flow's newest mode: it is shown, and the lock released, whenever that Flow is on screen (also
    // left and opened again meanwhile -- its read then kept the mode for this answer).
    const here = () => !ctx.disposed && state.scope?.projectId === scope.projectId && state.scope?.groupId === scope.groupId
    const mark = ctx.settingsMark()
    const chatId = state.activeChatId
    state.pendingSourceMode = mode
    const endSave = ctx.beginModeSave(scope)
    let saved: ChatSettings | null = null
    try {
      saved = await source.saveChatSettings({ source_access_mode: mode }, scope, ...ctx.shownChat())
      if (here()) applySettings(saved, scope, { mark, write: true })
    } catch (error) {
      if (here()) notify('danger', 'source_mode_failed', messageOf(error))
    } finally {
      // a failed save leaves the Flow's mode unconfirmed: the next call reads it again (callMode).
      endSave(saved)
      if (here()) state.pendingSourceMode = null
      // The answer is for the chat the button was pressed in; another one opened meanwhile reads its own.
      if (here() && chatId !== state.activeChatId) void ctx.refreshSourceMode()
    }
  }

  function pushActivity(activity: ConversationActivity): void {
    state.activities = upsertActivity(state.activities, activity)
  }

  function dismissNotice(): void {
    state.notice = null
  }

  function dispose(): void {
    stopProviderChanges()
    state.changeWindowEpoch += 1
    ctx.disposed = true
    ctx.clearResends()
    titleGuard.disposed = true
    if (typeof window !== 'undefined') window.removeEventListener('storage', onStorage)
    stopRevealWatch()
    const wait = ctx.flowWait
    ctx.flowWait = null
    wait?.wake?.()
    const poll = ctx.livePoll
    ctx.livePoll = null
    poll?.wake?.()
    ctx.recovery = null
    ctx.deferredRefresh = null
    ctx.unsubscribe?.()
    ctx.unsubscribe = null
  }

  return {
    decideCommand, selectProvider, setCheckpoint, replayStartStops, stopRun, replyNow, issueMention,
    setManualCopyText, mutateTurn, saveSettings, setSourceMode, pushActivity, dismissNotice, dispose,
  }
}
