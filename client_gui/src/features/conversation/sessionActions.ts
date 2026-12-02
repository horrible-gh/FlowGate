// Conversation session: command decisions, AI pick, checkpoint, stopping, mentions, edits, settings and dispose.
import { ConversationRequestError } from './api'
import { draftUserId } from './drafts'
import { readFollowUps, waitingFollowUps, withoutReplyNow } from './followUps'
import type { SessionActionsMembers, SessionContext, StopOutcome } from './sessionContext'
import { isNoResponse, isSourceLocked, messageOf } from './sessionHelpers'
import { forgetStartStop, readStartStops, rememberStartStop } from './sessionOutbox'
import { mergeTurns, upsertActivity } from './timeline'
import type { ChatDocSettingsPatch, ChatSettingsPatch, CheckpointKind, CommandDecision, CommandRequestActivity, ConversationActivity, SourceAccessMode } from './types'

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
    // stored as this chat's pick; a draft keeps it until its first send makes the chat.
    if (!chatId || !source.saveChatDocSettings) return
    // the user's own pick settles the chat's AI (a stored pick still being read is not waited for).
    state.chatProviderStatus = 'ready'
    state.chatProviderError = null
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

  /** B: the open chat's message is being stored: keep it, start no AI call for it. */
  function stopPendingSend(): void {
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

  /** The stop of the open chat's run, shared by [중지] and [지금 멈추고 다시 답하기] (card 3): the same requests, the same notices. */
  async function stopCurrentRun(): Promise<StopOutcome> {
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
      // pollRun observes the finish and releases the button exactly once.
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

  /** Takes the press of [지금 멈추고 다시 답하기] off the open chat's waiting messages (the marks stay). */
  function clearReplyNow(chatId: string): void {
    const marks = readFollowUps(draftUserId(), chatId)
    if (marks.some((m) => m.replyNow)) storeFollowUps(chatId, withoutReplyNow(marks))
  }

  async function stopRun(): Promise<void> {
    const chatId = state.activeChatId
    // [중지] is the person giving up this answer: a stop that [지금 멈추고 다시 답하기] left unconfirmed (no answer, the run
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
   * flowgate.v02test.0067 card 3 — stop the running answer and answer again, as ONE act.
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
    const outcome = await stopCurrentRun()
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
    if ('source_access_mode' in patch && !scope) return false
    const request = ++ctx.settingsRequest
    state.savingSettings = true
    let docSaved = null as { chatId: string; chatGeneration: number; timeoutSeconds: number | null; commandTimeoutSeconds: number | null; cardFollowupLimit: number | null } | null
    try {
      // 채팅 최대 시간 / 명령 실행 제한 / 카드 후속 처리 are the chat's own settings; the rest is mine (/me/chat-settings).
      const { timeout_seconds, command_timeout_seconds, card_followup_limit, ...userPatch } = patch
      const chatId = state.activeChatId
      const chatGeneration = ctx.chatGen
      let timeoutSeconds = state.settings.timeoutSeconds ?? null
      let commandTimeoutSeconds = state.settings.commandTimeoutSeconds ?? null
      let cardFollowupLimit = state.settings.cardFollowupLimit ?? null
      if ('timeout_seconds' in patch || 'command_timeout_seconds' in patch || 'card_followup_limit' in patch) {
        if (!chatId || !source.saveChatDocSettings) return false
        const docPatch: ChatDocSettingsPatch = {}
        if ('timeout_seconds' in patch) docPatch.timeout_seconds = timeout_seconds
        if ('command_timeout_seconds' in patch) docPatch.command_timeout_seconds = command_timeout_seconds
        if ('card_followup_limit' in patch) docPatch.card_followup_limit = card_followup_limit
        const saved = await source.saveChatDocSettings(chatId, docPatch)
        timeoutSeconds = saved.timeoutSeconds ?? null
        commandTimeoutSeconds = saved.commandTimeoutSeconds ?? null
        cardFollowupLimit = saved.cardFollowupLimit ?? null
        docSaved = { chatId, chatGeneration, timeoutSeconds, commandTimeoutSeconds, cardFollowupLimit }
      }
      // Only the chat's own times changed (e.g. the 대화 tab's context is being typed and not valid yet): nothing to
      // send to /me/chat-settings, the confirmed times are taken as they are.
      if (docSaved && !Object.keys(userPatch).length) {
        if (!isCurrentChat(docSaved.chatId, docSaved.chatGeneration) || !settingsCurrent(gen, scope) || request !== ctx.settingsRequest) return false
        state.settings.timeoutSeconds = timeoutSeconds
        state.settings.commandTimeoutSeconds = commandTimeoutSeconds
        state.settings.cardFollowupLimit = cardFollowupLimit
        return true
      }
      const settings = await source.saveChatSettings(userPatch, scope ?? undefined)
      if (chatId && !isCurrentChat(chatId, chatGeneration)) return false
      settings.timeoutSeconds = timeoutSeconds
      settings.commandTimeoutSeconds = commandTimeoutSeconds
      settings.cardFollowupLimit = cardFollowupLimit
      return settingsCurrent(gen, scope) && request === ctx.settingsRequest && applySettings(settings, scope)
    } catch (error) {
      // F108-6: the chat's own PATCH may have been stored before /me/chat-settings failed. Those times are on the
      // server now, so they are kept in the confirmed settings (the window redraws them); only the rest goes back.
      if (docSaved && isCurrentChat(docSaved.chatId, docSaved.chatGeneration)) {
        state.settings.timeoutSeconds = docSaved.timeoutSeconds
        state.settings.commandTimeoutSeconds = docSaved.commandTimeoutSeconds
        state.settings.cardFollowupLimit = docSaved.cardFollowupLimit
      }
      if (settingsCurrent(gen, scope)) notify('danger', 'settings_failed', messageOf(error))
      return false
    } finally {
      if (settingsCurrent(gen, scope)) state.savingSettings = false
    }
  }

  /** Server-confirmed only: the selection moves once the PATCH answers. */
  async function setSourceMode(mode: SourceAccessMode): Promise<void> {
    if (state.pendingSourceMode || state.savingSettings || !state.scope || mode === state.settings.sourceAccessMode) return
    const gen = ctx.scopeGen
    const scope = { ...state.scope }
    const request = ++ctx.settingsRequest
    state.pendingSourceMode = mode
    try {
      const settings = await source.saveChatSettings({ source_access_mode: mode }, scope)
      if (settingsCurrent(gen, scope) && request === ctx.settingsRequest) applySettings(settings, scope)
    } catch (error) {
      if (settingsCurrent(gen, scope)) notify('danger', 'source_mode_failed', messageOf(error))
    } finally {
      if (settingsCurrent(gen, scope) && request === ctx.settingsRequest) state.pendingSourceMode = null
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
