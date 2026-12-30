// Conversation session: polling a run, starting the AI call and adopting a run already going.
import { ConversationRequestError } from './api'
import { draftUserId } from './drafts'
import { flowCalled, pendingMessageSeqs, readFollowUps } from './followUps'
import { runBelongsToChat } from './runAssessment'
import type { AdoptedFor, LivePoll, LiveStart, OffScreenCall, SessionAiRunMembers, SessionContext, StartOutcome } from './sessionContext'
import { FINAL_TURN_READ_ATTEMPTS, RUN_ADOPT_GRACE_MS, RUN_POLL_MAX, RUN_POLL_MS, START_RECOVERY_MS, START_RESEND_MAX } from './sessionContract'
import { isNoResponse, isSourceLocked, isStartCancelled, isStartPending, newStartRequest } from './sessionHelpers'
import type { ProviderOrigin, SourceAccessMode } from './types'

/** The reads of a poll tick: a timer, not the person, so no permission round starts (shared/api BackgroundReadOption). */
const POLL_READ = { background: true }

export function createSessionAiRun(ctx: SessionContext): SessionAiRunMembers {
  const { accessOfMode, bodyState, currentPoll, enterFlowWait, finalTurnRead, hasProviders, isCurrentChat,
    loadActivities, loadFinalActivities, noteRunEnd, notify, notifyIfCurrent, providerName, queueFollowUp,
    readTurnPages, recordChatError, renderTerminal, runChecks, runEndOf, running, showRunDetail, showRunUnconfirmed,
    sleep, source, state, storeFollowUps, terminalRuns } = ctx

  /**
   * T-A2 (NR): whether the server still lists `runId` as the chat's active run (`GET
   * /ai-invoke/active`) — true / false, or null when that query did not answer.
   */
  async function serverStillRuns(chatId: string, runId: string): Promise<boolean | null> {
    try {
      return (await source.fetchActiveChatRun(chatId)) === runId
    } catch {
      return null
    }
  }

  /** What a /start carries after the mode: the [Allow this time] permission and the messages waiting for this answer. */
  function startExtras(chatId: string, onScreen: boolean, forSeq: number | null, edgeAllowanceId?: string): [string?, number[]?] {
    // Off screen the chat's turns are not known here: every mark goes along and the server leaves out what was read.
    const pending = pendingMessageSeqs(onScreen ? state.turns : [], readFollowUps(draftUserId(), chatId), forSeq)
    if (pending.length) return [edgeAllowanceId, pending]
    return edgeAllowanceId ? [edgeAllowanceId] : []
  }

  async function pollRun(chatId: string, runId: string, gen: number, adopted?: AdoptedFor): Promise<void> {
    if (!isCurrentChat(chatId, gen)) return
    // the run is polled already (an adoption racing a start's answer): one poll per run.
    if (currentPoll(chatId, gen)?.runId === runId) return
    const poll: LivePoll = { chatId, gen, runId, due: false, wake: null }
    ctx.livePoll = poll
    try {
      await trackRun(chatId, runId, gen, poll, adopted)
    } finally {
      if (ctx.livePoll === poll) ctx.livePoll = null
    }
  }

  async function trackRun(chatId: string, runId: string, gen: number, poll: LivePoll, adopted?: AdoptedFor): Promise<void> {
    state.runId = runId
    // D: an adopted run (another tab, F5, a 409 run_in_progress) shows its line at once; the
    // AI name and the access come with its first detail read.
    if (!state.runDisplay) state.runDisplay = { providerName: null, access: null }
    ctx.trackedRunId = runId
    runChecks.set(runId, (runChecks.get(runId) ?? 0) + 1)
    // a run whose stop the server took was let go by the screen at once (stopCurrentRun). Its end is still read
    // here, without touching the screen's run state -- that may be the next call's by then.
    const owned = () => state.runId === runId
    const current = () => isCurrentChat(chatId, gen) && (owned() || ctx.stoppedRuns.has(runId))
    // 0067 #2: the run a 409 run_in_progress named is not this chat's (a card's run, or another chat's edit holds the
    // group's AI slot): it is not followed here. The call waits for the Flow instead, with no error and no run line.
    const leaveForFlow = () => {
      if (!owned()) return
      state.runId = null
      state.runDisplay = null
      ctx.trackedRunId = null
      state.cancelling = false
      if (adopted) enterFlowWait(chatId, gen, adopted.providerId, adopted.providerOrigin, adopted.forSeq, false)
    }
    // RUN_POLL_MS between ticks, cut short by a signal (wakePoll); a signal during a tick skips the next wait.
    const wait = async (): Promise<void> => {
      if (!poll.due) {
        await new Promise<void>((resolve) => {
          poll.wake = resolve
          void sleep(RUN_POLL_MS).then(resolve)
        })
      }
      poll.wake = null
      poll.due = false
    }
    // 0084 registration grace remains independent of response / completion evidence.
    let seen = false
    // The server's running detail has group/action scope but no doc_ref. Only its
    // active endpoint can prove the exact CH/run binding until finished detail arrives.
    let liveMembershipConfirmed = false
    let unseenGone = 0
    const unseenGoneMax = Math.ceil(RUN_ADOPT_GRACE_MS / RUN_POLL_MS)
    // T-A2 (NR): running out of polls (RUN_POLL_MAX), a 404/410 for a run already read (or
    // never registered within the grace) and a detail that does not prove this chat no longer end the run by
    // themselves. The server's active run of the chat is asked first: while it is this run the lock stays and the
    // polling goes on, the budget growing by RUN_POLL_MAX; an unanswered active query is asked again on the next
    // poll, FINAL_TURN_READ_ATTEMPTS times at most. When the budget ran out and the server no longer lists the run,
    // one more detail read decides — normally the finish, judged like any other — and only a run still not terminal
    // then is given up (run_result_unconfirmed).
    let startedAt: string | null = null
    let polls = 0
    let budget = RUN_POLL_MAX
    let unanswered = 0
    let lastRead = false
    const stillActive = async (): Promise<boolean> => {
      const active = await serverStillRuns(chatId, runId)
      if (active === true) {
        unanswered = 0
        lastRead = false
        budget = Math.max(budget, polls + RUN_POLL_MAX)
        return true
      }
      if (active === null && ++unanswered < FINAL_TURN_READ_ATTEMPTS) {
        budget = Math.max(budget, polls + 1)
        return true
      }
      return false
    }
    for (;;) {
      if (!current()) return
      if (polls >= budget) {
        if (lastRead) break
        const active = await stillActive()
        if (!current()) return
        if (!active) {
          lastRead = true
          budget = polls + 1
        }
      }
      polls += 1
      await wait()
      if (!current()) return
      let run
      try {
        run = await source.fetchRun(runId)
      } catch (error) {
        if (!current()) return
        const status = error instanceof ConversationRequestError ? error.status : null
        if (status === 404 || status === 410) {
          unseenGone += 1
          if (seen || unseenGone >= unseenGoneMax) {
            const active = await stillActive()
            if (!current()) return
            if (!active) break
          }
          continue
        }
        await loadActivities(chatId, gen, POLL_READ)
        if (!current()) return
        continue
      }
      if (!current()) return
      seen = true
      startedAt = run.startedAt ?? startedAt
      if (adopted && ((run.actionScope != null && run.actionScope !== 'chat') || (run.docRef != null && run.docRef !== chatId))) {
        leaveForFlow()
        return
      }
      if (!runBelongsToChat(run, runId, chatId)) {
        const liveWithoutDoc = run.status === 'running' && run.runId === runId && run.docRef == null &&
          run.actionScope === 'chat' && run.groupId === chatId.split('.').slice(0, 3).join('.')
        if (!liveWithoutDoc) {
          // The detail is not applied; the run ends here only when the server no longer lists it as active either.
          const active = await stillActive()
          if (!current()) return
          if (!active) break
          continue
        }
        if (!liveMembershipConfirmed) {
          let active: string | null
          try {
            active = await source.fetchActiveChatRun(chatId)
          } catch {
            if (!current()) return
            continue
          }
          if (!current()) return
          // A null answer can mean it finished between the two reads. Do not apply an
          // unowned detail; the next poll verifies the finished payload's own doc_ref.
          // 0067 #2: an adopted run still running that is not the chat's active run is another chat's: wait for the slot.
          if (active !== runId && adopted && run.status === 'running') {
            leaveForFlow()
            return
          }
          if (active !== runId) continue
          liveMembershipConfirmed = true
        }
      }
      if (run.status === 'running') {
        if (owned()) showRunDetail(run)
        await readTurnPages(chatId, ctx.turnsReadSeq, current, POLL_READ)
        if (!current()) return
        await loadActivities(chatId, gen, POLL_READ)
        if (!current()) return
        continue
      }
      const afterSeq = bodyState(runId, 'failed') === 'present' ? ctx.turnsReadSeq : 0
      const result = await finalTurnRead(chatId, current, afterSeq)
      if (!current() || result.status === 'discarded') return
      terminalRuns.set(runId, run)
      renderTerminal(chatId, run, result)
      if (owned()) {
        noteRunEnd(chatId, gen, runEndOf(run))
        state.runId = null
        state.cancelling = false
      } else ctx.settleStoppedRun(chatId, gen, runEndOf(run))
      await loadFinalActivities(chatId, gen)
      return
    }
    if (current()) {
      showRunUnconfirmed(chatId, runId, startedAt)
      if (owned()) {
        // an end that could not be confirmed is not answered again automatically (it may have failed).
        noteRunEnd(chatId, gen, 'failed')
        state.runId = null
        state.cancelling = false
      } else ctx.settleStoppedRun(chatId, gen, 'failed')
      await loadFinalActivities(chatId, gen)
    }
  }

  /** The [AI 호출] button: the AI selected at the moment of the press. */
  async function invokeAi(): Promise<void> {
    // not before the open chat's AI is known.
    if (state.chatProviderStatus !== 'ready') return
    // 0067 #46: a bare press names no message; when another tab's run already answers the chat (409), following that
    // run is the answer to this press (no follow-up after it).
    await startAiRun(state.selectedProviderId, state.providerOrigin, null)
  }

  /** [Allow this time]: the permission is registered first, then the AI selected at the press is called with it. */
  async function allowEdgeOnce(seq: number): Promise<void> {
    const chatId = state.activeChatId
    const allow = state.turns.find((t) => t.seq === seq)?.edgeContext?.allow
    if (!chatId || !allow || allow.allowed || !source.registerEdgeAllowance) return
    if (state.edgeAllowing !== null || running.value || state.sending || state.chatProviderStatus !== 'ready') return
    const gen = ctx.chatGen
    const scope = state.scope ? { ...state.scope } : null
    const providerId = state.selectedProviderId
    const providerOrigin = state.providerOrigin
    state.edgeAllowing = seq
    try {
      let edgeAllowanceId: string
      try {
        edgeAllowanceId = await source.registerEdgeAllowance(chatId, seq)
      } catch (error) {
        edgeRefused(chatId, gen, error)
        return
      }
      // A chat left meanwhile: the press goes on off screen, like any other AI call.
      if (!isCurrentChat(chatId, gen)) {
        if (!ctx.disposed) void startAiRunOffScreen(chatId, gen, providerId, providerOrigin, null, { scope, edgeAllowanceId })
        return
      }
      const outcome = await startAiRun(providerId, providerOrigin, null, false, edgeAllowanceId)
      if (!isCurrentChat(chatId, gen)) return
      if (outcome === 'started') {
        state.turns = state.turns.map((t) => t.seq === seq && t.edgeContext?.allow
          ? { ...t, edgeContext: { ...t.edgeContext, allow: { ...t.edgeContext.allow, allowed: true } } } : t)
      } else if (outcome === 'adopted') void ctx.recover({ revised: true }) // whose run it is, only the server knows
    } finally {
      if (isCurrentChat(chatId, gen)) state.edgeAllowing = null
    }
  }

  /**
   * A call with an [Allow this time] permission ends on these refusals: it never takes another run as its own, and never
   * waits for the Flow — the call made after that wait would go out without the permission.
   */
  function endsEdgeCall(error: unknown): boolean {
    return error instanceof ConversationRequestError && !isStoppedRunBusy(error) && (error.code === 'run_in_progress' ||
      error.code === 'chat_edge_allowance_in_use' || error.code === 'chat_edge_allowance_used' || isSourceLocked(error))
  }

  /** A refused [Allow this time]: a permission already taken or used is read again, anything else is said in the chat. */
  function edgeRefused(chatId: string, gen: number, error: unknown, offScreen = false): void {
    const code = error instanceof ConversationRequestError ? error.code : null
    if (code === 'chat_edge_allowance_in_use' || code === 'chat_edge_allowance_used') {
      if (isCurrentChat(chatId, ctx.chatGen)) void ctx.recover({ revised: true, run: true })
      return
    }
    if (isSourceLocked(error)) recordChatError(chatId, gen, 'source_locked', error, false, offScreen)
    else recordChatError(chatId, gen, 'invoke_failed', error, true, offScreen)
    // The run going on is shown when it is this chat's.
    if (code === 'run_in_progress') void adoptActiveRun(chatId, gen)
  }

  /**
   * starts the chat AI run on `providerId` and on nothing else — it is not read from the
   * selection again here, and an empty / unknown / unlisted id never falls back to the server default or to another
   * connection: the run ends with the `no_provider` notice and no /start request.
   *
   * 0067 #46: `forSeq` is the sent message this call answers (null: the button, or a follow-up). When another tab's run already
   * owns the chat (409 run_in_progress) that run is followed and the message is marked to be answered after it; a
   * follow-up call itself passes null (its marks are already called for).
   *
   * `edgeAllowanceId` is the [Allow this time] permission of the call (allowEdgeOnce); every resend carries it.
   * `afterAnswer`: the call follows the answer just ended, so its mode is read again now (a Flow wait's too).
   */
  async function startAiRun(providerId: string, providerOrigin?: ProviderOrigin, forSeq: number | null = null,
    flowRetry = false, edgeAllowanceId?: string, afterAnswer = false): Promise<StartOutcome> {
    const chatId = state.activeChatId
    if (!chatId || running.value) return 'skipped'
    if (!providerId || !hasProviders.value || !state.providers.some((p) => p.id === providerId)) {
      notify('warning', 'no_provider')
      return 'failed'
    }
    const gen = ctx.chatGen
    const scope = state.scope ? { ...state.scope } : null
    const stale = () => ctx.disposed || gen !== ctx.chatGen
    state.runId = 'starting'
    // D: from the press on — the AI this call is pinned to and the access the user's mode gives
    // it; the run detail later replaces both with what the server applied.
    // The access is the mode this press carries (callMode, below): shown at once when it is settled, else
    // once the save it waits for or the read it needs has answered.
    const reread = flowRetry || afterAnswer
    const settled = reread ? null : ctx.settledMode(scope, chatId)
    state.runDisplay = { providerName: providerName(providerId), access: settled ? accessOfMode(settled) : null }
    // Decided once for the press; its resends and its send off screen carry the same mode.
    let mode: SourceAccessMode = 'read_only'
    const showMode = (decided: SourceAccessMode) => {
      mode = decided
      state.runDisplay = { providerName: state.runDisplay?.providerName ?? providerName(providerId), access: accessOfMode(decided) }
    }
    // this press, named once. Every /start it sends carries the same id, so the server can answer
    // a resend with the run the first request admitted — running or already finished — instead of a second run.
    const requestId = newStartRequest()
    // B: until /start names the run, this press is stopped by its request id (stopStarting).
    const press: LiveStart = { chatId, requestId, stopRequested: false, stopped: false }
    ctx.liveStart = press
    const endStopped = () => {
      noteRunEnd(chatId, gen, 'stopped')
      state.runId = null
      state.cancelling = false
      notifyIfCurrent(gen, 'info', 'start_stopped')
      // a stop at the start reads the settings again too.
      if (isCurrentChat(chatId, gen)) void ctx.loadSettings(state.scope, () => isCurrentChat(chatId, gen) && state.runId === null)
    }
    const quit = () => press.stopped || stale()
    // the stopped run this press waits out before its mode is decided (settleStop); null once it is decided
    // after that end, or when there is none.
    let afterRun: string | null = null
    // a press the server has not taken (waiting for a stopped run, or refused while that run is cleaned up)
    // whose chat was left goes on off screen instead of being lost; a stopped press just ends. It carries the
    // mode decided -- unless a stopped run's end is still to come: off screen then waits for that end and reads the
    // mode again, as settleStop does here (a cancelled edit-once is over: the next call reads).
    const leave = (): StartOutcome => {
      if (press.stopped) return 'stopped'
      if (!flowRetry && !ctx.disposed) {
        void startAiRunOffScreen(chatId, gen, providerId, providerOrigin, forSeq,
          { scope, mode: afterRun ? null : mode, afterRun, edgeAllowanceId })
      }
      return 'skipped'
    }
    const recoveryStarted = Date.now()
    let resends = 0
    try {
      // A mode save the user pressed is waited for first (a chat left meanwhile sends the press off screen).
      const pressed = await ctx.callMode(scope, chatId, reread)
      afterRun = ctx.stopSettles.get(chatId) ?? null
      if (quit()) {
        mode = pressed
        return leave()
      }
      showMode(pressed)
      if (afterRun) {
        if (!await settleStop(chatId, gen, afterRun, quit, showMode)) return leave()
        afterRun = null
      }
      for (;;) {
        try {
          const runId = await source.startChatRun(chatId, providerId, requestId, providerOrigin, mode,
            ...startExtras(chatId, true, forSeq, edgeAllowanceId))
          if (press.stopped) {
            // The server said nothing would start; a run named anyway (a restarted server) is stopped too.
            if (runId) void source.cancelRun(runId).catch(() => undefined)
            return 'stopped'
          }
          if (stale()) return 'skipped'
          if (!runId) {
            state.runId = null
            if (press.stopRequested) endStopped()
            return press.stopRequested ? 'stopped' : 'failed'
          }
          // 0067 #2: the Flow let the waiting call through — its messages are called for now (once).
          if (flowRetry) storeFollowUps(chatId, flowCalled(readFollowUps(draftUserId(), chatId)))
          // A stop sent meanwhile was applied to this run by the server; pollRun shows it stopping and ending.
          void pollRun(chatId, runId, gen)
          return 'started'
        } catch (error) {
          if (press.stopped || stale()) {
            if (!isCleanupPending(error)) return press.stopped ? 'stopped' : 'skipped'
            afterRun = (error as ConversationRequestError).runId!
            return leave()
          }
          if (isStartCancelled(error)) {
            endStopped()
            return 'stopped'
          }
          // the chat's stopped run is still being cleaned up (start_pending naming it): the press stays
          // «Invoking AI», waits for that run's end, reads the settings and is sent again -- no resend limit, the cleanup
          // is bounded. The server forgot the press, so a chat left meanwhile sends it off screen.
          if (isCleanupPending(error)) {
            const stoppedRun = (error as ConversationRequestError).runId!
            afterRun = stoppedRun
            await sleep(RUN_POLL_MS)
            if (quit() || !await settleStop(chatId, gen, stoppedRun, quit, showMode)) return leave()
            afterRun = null
            continue
          }
          if (edgeAllowanceId && endsEdgeCall(error)) {
            if (press.stopRequested) {
              endStopped()
              return 'stopped'
            }
            state.runId = null
            edgeRefused(chatId, gen, error)
            return 'failed'
          }
          // 409 run_in_progress: adopt the run that already owns the group (L0008 §5) -- unless this press was
          // stopped: it started nothing, and the run that owns the group is not the one the user stopped.
          // nor a run this screen stopped (its «stopped» end would drop this call): that one is waited out.
          if (error instanceof ConversationRequestError && error.code === 'run_in_progress' && error.runId &&
            !ctx.stoppedRuns.has(error.runId)) {
            if (press.stopRequested) {
              endStopped()
              return 'stopped'
            }
            if (forSeq !== null) queueFollowUp(chatId, forSeq, providerId, providerOrigin)
            // 0067 #2: when the run turns out to be a card's (not this chat's), the call waits for the Flow instead.
            void pollRun(chatId, error.runId, gen, { providerId, providerOrigin, forSeq })
            return 'adopted'
          }
          // no answer (the first call of a chat used to run past the 30s wait while the server went
          // on to run the AI), or the server still admitting this press: send the same press again. state.runId stays
          // 'starting' meanwhile, so another click cannot start a second press.
          if ((isNoResponse(error) || isStartPending(error) || isStoppedRunBusy(error))
            && resends < START_RESEND_MAX && Date.now() - recoveryStarted < START_RECOVERY_MS) {
            resends += 1
            await sleep(RUN_POLL_MS)
            if (press.stopped || stale()) return press.stopped ? 'stopped' : 'skipped'
            continue
          }
          // recovery ran out without an answer naming a run — adopt the chat's active run if
          // there is one.
          if (isNoResponse(error) || isStartPending(error)) {
            const adopted = await findActiveRun(chatId)
            if (press.stopped || stale()) return press.stopped ? 'stopped' : 'skipped'
            if (adopted) {
              void pollRun(chatId, adopted, gen)
              return 'adopted'
            }
          }
          state.runId = null
          // B: the user stopped this press and it ended without a run: that is the stop's result.
          if (press.stopRequested) {
            endStopped()
            return 'stopped'
          }
          // an edit / edit-once / execute call while the Flow's Graph run is locked (WP answer 2): 0067 #2 — no error,
          // the call waits for the Flow and answers once its run is over.
          if (isSourceLocked(error)) {
            enterFlowWait(chatId, gen, providerId, providerOrigin, forSeq, true)
            return 'flow'
          }
          recordChatError(chatId, gen, 'invoke_failed', error)
          return 'failed'
        }
      }
    } finally {
      if (ctx.liveStart === press) ctx.liveStart = null
    }
  }

  /**
   * the AI run of a message whose screen moved on before its send action ran. It asks the server
   * to run `providerId` on `chatId` — the chat the message went to, named explicitly; nothing of the screen open now
   * is read or written (no run line, no notice, no running state there). The same press rules as startAiRun hold: one
   * request id for every resend, a lost answer is resent and then looked up, and an empty AI never falls back to the
   * server default. A refusal is recorded for that chat (shown when it is open again, kept over F5). When that chat is
   * open again by the time the server names the run, the run is shown there; otherwise opening it adopts the run.
   */
  async function startAiRunOffScreen(chatId: string, gen: number, providerId: string, providerOrigin: ProviderOrigin | undefined,
    forSeq: number | null, call: OffScreenCall): Promise<void> {
    const userId = draftUserId()
    const ended = () => ctx.disposed || userId !== draftUserId()
    if (!providerId) {
      recordChatError(chatId, gen, 'invoke_failed', null, false, true)
      return
    }
    // A press that left its chat carries the mode it decided; a message whose screen moved on carries the mode
    // of the chat it was sent in (`call.scope`; none known: read_only). After a stop -- a press that left while
    // waiting out the stopped run, or a call held back while a stopped run is cleaned up -- that run's end is waited
    // for and the mode is read again then (not the one decided or confirmed before), as settleStop does on screen.
    const decide = async (stoppedRun: string | null, decided: SourceAccessMode | null): Promise<SourceAccessMode | null> => {
      if (stoppedRun && !await stoppedRunEnded(stoppedRun, ended)) return null
      if (stoppedRun && ctx.stopSettles.get(chatId) === stoppedRun) ctx.stopSettles.delete(chatId)
      const mode = !stoppedRun && decided ? decided : await ctx.callMode(call.scope, chatId, !!stoppedRun)
      return ended() ? null : mode
    }
    let mode = await decide(call.afterRun ?? null, call.mode ?? null)
    if (!mode) return
    const requestId = newStartRequest()
    const recoveryStarted = Date.now()
    let resends = 0
    for (;;) {
      try {
        const runId = await source.startChatRun(chatId, providerId, requestId, providerOrigin, mode,
          ...startExtras(chatId, false, forSeq, call.edgeAllowanceId))
        if (runId && !ended()) showRunIfOpen(chatId, runId)
        return
      } catch (error) {
        if (ended()) return
        if (isCleanupPending(error)) {
          await sleep(RUN_POLL_MS)
          if (ended()) return
          const next = await decide((error as ConversationRequestError).runId!, null)
          if (!next) return
          mode = next
          continue
        }
        if (call.edgeAllowanceId && endsEdgeCall(error)) {
          edgeRefused(chatId, gen, error, true)
          return
        }
        if (error instanceof ConversationRequestError && error.code === 'run_in_progress' && error.runId &&
          !ctx.stoppedRuns.has(error.runId)) {
          // 0067 #46: the chat's run (another tab's, or the one this message was sent during) answers first; the
          // message is marked for the chat, so ending that run — watched here, or judged when the chat opens — calls once.
          if (forSeq !== null) queueFollowUp(chatId, forSeq, providerId, providerOrigin)
          showRunIfOpen(chatId, error.runId, { providerId, providerOrigin, forSeq })
          return
        }
        if ((isNoResponse(error) || isStartPending(error) || isStoppedRunBusy(error))
          && resends < START_RESEND_MAX && Date.now() - recoveryStarted < START_RECOVERY_MS) {
          resends += 1
          await sleep(RUN_POLL_MS)
          if (ended()) return
          continue
        }
        if (isNoResponse(error) || isStartPending(error)) {
          const adopted = await findActiveRun(chatId)
          if (ended()) return
          if (adopted) {
            showRunIfOpen(chatId, adopted)
            return
          }
        }
        // 0067 #2: refused for the Flow — the message waits for it (the wait goes on when that chat is open again).
        if (isSourceLocked(error)) enterFlowWait(chatId, gen, providerId, providerOrigin, forSeq, true)
        else recordChatError(chatId, gen, 'invoke_failed', error, true, true)
        return
      }
    }
  }

  /** an off-screen run is polled only once its chat is the open, loaded one again. */
  function showRunIfOpen(chatId: string, runId: string, adopted?: AdoptedFor): void {
    if (ctx.disposed || state.activeChatId !== chatId || state.turnsStatus !== 'ready' || running.value ||
      ctx.stoppedRuns.has(runId)) return
    void pollRun(chatId, runId, ctx.chatGen, adopted)
  }

  async function findActiveRun(chatId: string): Promise<string | null> {
    try {
      const runId = await source.fetchActiveChatRun(chatId)
      // a run this screen stopped is never taken up again (it is only cleaning up).
      return runId && !ctx.stoppedRuns.has(runId) ? runId : null
    } catch {
      return null
    }
  }

  /**
   * a call after a stop waits for that run's end -- an edit-once is over with the call that took it, stopped or not
   * -- and reads the settings then, before it is sent, so the mode shown is the one the call is admitted with. A read
   * that fails leaves the wait to the server (start_pending). False when the press was stopped or its chat left.
   * The press then carries the mode read now (callMode), shown with it (`show`).
   */
  async function settleStop(chatId: string, gen: number, runId: string, quit: () => boolean,
    show: (mode: SourceAccessMode) => void): Promise<boolean> {
    if (!await stoppedRunEnded(runId, quit)) return false
    if (ctx.stopSettles.get(chatId) === runId) ctx.stopSettles.delete(chatId)
    await ctx.loadSettings(state.scope, () => isCurrentChat(chatId, gen))
    if (quit()) return false
    const mode = await ctx.callMode(state.scope, chatId)
    if (quit()) return false
    show(mode)
    return true
  }

  /** Waits until the stopped run is no longer running (gone or no answer: nothing to wait for); false on `quit`. */
  async function stoppedRunEnded(runId: string, quit: () => boolean): Promise<boolean> {
    for (;;) {
      let ended = true
      try {
        ended = (await source.fetchRun(runId)).status !== 'running'
      } catch {
        // gone, or no answer: nothing to wait for here.
      }
      if (quit()) return false
      if (ended) return true
      await sleep(RUN_POLL_MS)
      if (quit()) return false
    }
  }

  /** 409 start_pending naming a run -- the server holds the call until that stopped run's cleanup is over. */
  function isCleanupPending(error: unknown): boolean {
    return isStartPending(error) && error instanceof ConversationRequestError && !!error.runId
  }

  /** 409 run_in_progress for a run this screen stopped: resent like start_pending, never followed. */
  function isStoppedRunBusy(error: unknown): boolean {
    return error instanceof ConversationRequestError && error.code === 'run_in_progress' && !!error.runId &&
      ctx.stoppedRuns.has(error.runId)
  }

  /**
   * Polls the chat's active run, if the server has one. a failed query is asked again up to
   * `attempts` times, RUN_POLL_MS apart (the chat opening: a run missed there showed no progress until its end). A
   * recovery asks once — the next signal asks again. A manual [AI 호출] still adopts the run through 409.
   */
  async function adoptActiveRun(chatId: string, gen: number, attempts = 1): Promise<void> {
    for (let attempt = 1; ; attempt++) {
      if (!isCurrentChat(chatId, gen) || running.value) return
      try {
        const runId = await source.fetchActiveChatRun(chatId)
        if (!runId || ctx.stoppedRuns.has(runId) || !isCurrentChat(chatId, gen) || running.value) return
        void pollRun(chatId, runId, gen)
        return
      } catch {
        if (attempt >= attempts) return
      }
      await sleep(RUN_POLL_MS)
    }
  }

  return {
    invokeAi, allowEdgeOnce, startAiRun, startAiRunOffScreen, adoptActiveRun,
  }
}
