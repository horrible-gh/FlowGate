// Conversation session: activity and turn reads, older pages, catch-up, recovery and the run history restore.
import { watch } from 'vue'
import { ConversationRequestError } from './api'
import type { BackgroundReadOption } from './chatActivityApi'
import { runBelongsToChat, type TurnReadResult } from './runAssessment'
import { runLookupFailure, runMembershipFailure, type RunRestoreFailure } from './runRestoreDiagnostics'
import type { LivePoll, Recovery, SessionContext, SessionReadsMembers } from './sessionContext'
import { CATCHUP_MAX_ROUNDS, type ChatRefresh, FINAL_ACTIVITY_READ_ATTEMPTS, FINAL_TURN_READ_ATTEMPTS, FULL_CHAT_REFRESH, mergeChatRefresh, PREPEND_PAGE_SIZE, RUN_DETAILS_BATCH, RUN_HISTORY_INITIAL_LIMIT, RUN_POLL_MS, TURN_PAGE_SIZE } from './sessionContract'
import type { SubmissionTrace } from './submissionTrace'
import { replaceServerActivities } from './timeline'
import type { AiRunState } from './types'

export function createSessionReads(ctx: SessionContext): SessionReadsMembers {
  const { applyPage, bodyState, keepOnScreen, logHistoryUnconfirmed, noteTurnsRead, oldestSeq, readTurns, renderTerminal,
    runChecks, running, selectChat, sleep, source, state, terminalRuns } = ctx

  /**
   * One full read of the chat's command requests and run changes.
   * T-A2 (NR ④⑤): true once the server answered — applied, or dropped because a newer read
   * or a decision already answered after it started, or because the chat / generation is gone — and false when the
   * read failed. A failed read changes nothing on screen.
   * `background` is for the run poll only: every other read may start a permission round.
   */
  async function loadActivities(chatId: string, gen: number, options?: BackgroundReadOption): Promise<boolean> {
    if (!source.supportsActivities) return true
    ctx.activityReads += 1
    const read = ctx.activityReads
    try {
      const list = await (options ? source.listActivities(chatId, options) : source.listActivities(chatId))
      if (!ctx.isCurrentChat(chatId, gen) || read <= ctx.activityApplied || read <= ctx.activityStaleUpTo) return true
      ctx.activityApplied = read
      state.activities = replaceServerActivities(state.activities, list, state.deciding)
      return true
    } catch {
      // Activities are an addition to the conversation of record: what is shown stays and the
      // next polling tick (or reopening the chat) reads again.
      return false
    }
  }

  /**
   * T-A2 (NR ⑤): the read once a run ended (or was given up) is tried up to
   * FINAL_ACTIVITY_READ_ATTEMPTS times, RUN_POLL_MS apart, for the chat and generation it was for. When every try
   * fails nothing is removed; the next catch-up (coming back to the panel, the same chat opened again) reads again.
   */
  async function loadFinalActivities(chatId: string, gen: number): Promise<void> {
    for (let attempt = 1; ; attempt++) {
      if (!ctx.isCurrentChat(chatId, gen)) return
      if (await loadActivities(chatId, gen) || attempt >= FINAL_ACTIVITY_READ_ATTEMPTS) return
      await sleep(RUN_POLL_MS)
    }
  }

  /** The page read in flight, so a caller that needs it finished (revealCheckpoint) can wait for it. */
  let olderLoad: Promise<void> | null = null

  function loadOlder(trace?: SubmissionTrace): Promise<void> {
    if (state.loadingOlder && olderLoad) return olderLoad
    const load = loadOlderPage(trace)
    olderLoad = load
    void load.finally(() => {
      if (olderLoad === load) olderLoad = null
    })
    return load
  }

  async function loadOlderPage(trace?: SubmissionTrace): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || state.loadingOlder) return
    const before = oldestSeq()
    if (before <= 1) {
      state.hasMoreBefore = false
      return
    }
    const gen = ctx.chatGen
    const emptyScreen = state.turns.length === 0
    state.loadingOlder = true
    try {
      const page = await readTurns(chatId, { beforeSeq: before, limit: PREPEND_PAGE_SIZE }, trace, 'older')
      if (ctx.disposed || gen !== ctx.chatGen) return
      applyPage(page)
      // The opening read brought no turn: this page is the newest one, so everything before `before` is read now.
      if (emptyScreen) ctx.turnsReadSeq = Math.max(ctx.turnsReadSeq, before - 1)
      state.hasMoreBefore = page.prevBeforeSeq != null || oldestSeq() > 1
    } catch {
      // Keep what is on screen; the [Previous conversation] button stays to try again.
    } finally {
      if (gen === ctx.chatGen) state.loadingOlder = false
    }
  }

  /**
   * under "체크포인트 사용" the checkpoint message is always on screen, so the
   * "▼ 여기부터 전송됩니다" line is drawn right next to it. When the chat opens on its recent messages only (or the
   * mode is switched on later), older pages are read until the checkpoint message is loaded. Nothing is drawn for a
   * message that is not on screen. A failed read stops here; the [Previous conversation] button stays to try again.
   */
  let revealingCheckpoint = false

  function checkpointOffScreen(): boolean {
    const seq = state.checkpointSeq
    return (state.settings.contextMode === 'checkpoint' || state.settings.contextMode === 'checkpoint_recent') && seq != null && state.turnsStatus === 'ready' && state.hasMoreBefore && oldestSeq() > seq
  }

  async function revealCheckpoint(): Promise<void> {
    if (revealingCheckpoint || !checkpointOffScreen()) return
    const gen = ctx.chatGen
    revealingCheckpoint = true
    try {
      while (!ctx.disposed && gen === ctx.chatGen && checkpointOffScreen()) {
        const before = oldestSeq()
        await loadOlder()
        if (ctx.disposed || gen !== ctx.chatGen) return
        // The read that was already out may have been someone else's; read again until one adds nothing.
        if (oldestSeq() >= before && !state.loadingOlder) return
      }
    } finally {
      revealingCheckpoint = false
    }
  }

  const stopRevealWatch = watch(
    () => [state.activeChatId, state.turnsStatus, state.settings.contextMode, state.checkpointSeq] as const,
    () => void revealCheckpoint(),
  )

  /** Where a read of everything on screen starts: before its oldest turn, and never past a gap in what was read. */
  function beforeScreen(): number {
    return Math.max(0, Math.min(oldestSeq() - 1, ctx.turnsReadSeq))
  }

  /** Explicit completion contract: errors / a remaining cursor are never a completed read. `background`: see loadActivities. */
  async function readTurnPages(chatId: string, afterSeq: number, current: () => boolean, options?: BackgroundReadOption): Promise<TurnReadResult> {
    let cursor: number | null = afterSeq
    for (let round = 0; round < CATCHUP_MAX_ROUNDS; round++) {
      if (!current()) return { status: 'discarded', nextAfterSeq: cursor }
      let page
      try {
        // Reuse the existing head contract once per refresh to keep the participant strip current.
        page = await source.fetchTurns(chatId, { afterSeq: cursor, limit: TURN_PAGE_SIZE, ...(round === 0 ? { includeHead: true } : {}), ...options })
      } catch {
        return { status: current() ? 'failed' : 'discarded', nextAfterSeq: cursor }
      }
      if (!current()) return { status: 'discarded', nextAfterSeq: cursor }
      applyPage(keepOnScreen(page), round === 0)
      noteTurnsRead(page, cursor)
      const next = page.nextAfterSeq
      if (next == null) return { status: 'complete', nextAfterSeq: null }
      if (next <= cursor) return { status: 'limited', nextAfterSeq: next }
      cursor = next
    }
    return { status: 'limited', nextAfterSeq: cursor }
  }

  async function finalTurnRead(chatId: string, current: () => boolean, afterSeq = 0): Promise<TurnReadResult> {
    // A known attributed body only needs a final tail read. Otherwise start at zero to
    // cover replies before the saved read position. Only that full range certifies absence.
    for (let attempt = 0; attempt < FINAL_TURN_READ_ATTEMPTS; attempt++) {
      if (!current()) return { status: 'discarded', nextAfterSeq: null }
      const result = await readTurnPages(chatId, afterSeq, current)
      if (!current()) return { status: 'discarded', nextAfterSeq: result.nextAfterSeq }
      if (result.status !== 'failed' || attempt === FINAL_TURN_READ_ATTEMPTS - 1) return result
      await sleep(RUN_POLL_MS)
      if (!current()) return { status: 'discarded', nextAfterSeq: result.nextAfterSeq }
    }
    return { status: 'failed', nextAfterSeq: null }
  }

  /**
   * Fill a tail gap, re-read the activities, then repair terminal evidence / a failed history lookup on reconnect.
   * T-A2 (NR ①③④): the activities are read between the turns and the run history — the
   * order selectChat uses, since restoreRuns takes candidate runs from the activities — so every caller (the same chat
   * selected again, a POST that finished after a switch, the panel coming back into view) also brings late run
   * changes and command requests. Every step is for the chat and generation the catch-up started on; an older read
   * answering late is dropped by the activity read numbers and by restoreRuns' own request number.
   */
  async function catchUp(): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || ctx.disposed) return
    const gen = ctx.chatGen
    const current = () => ctx.isCurrentChat(chatId, gen)
    const result = await readTurnPages(chatId, beforeScreen(), current)
    if (!current() || result.status === 'discarded') return
    await loadActivities(chatId, gen)
    if (!current()) return
    await restoreRuns(chatId, gen)
  }

  // ── Recovery after a signal ────────────────────────────────
  /** The poll of the open chat's tracked run, when one is running. */
  function currentPoll(chatId: string, gen: number): LivePoll | null {
    const poll = ctx.livePoll
    return poll && poll.chatId === chatId && poll.gen === gen && state.runId === poll.runId ? poll : null
  }

  /** Cuts the poll's wait short: its next tick reads the run, the turns and the activities now. */
  function wakePoll(poll: LivePoll): void {
    poll.due = true
    poll.wake?.()
  }

  /** A signal is held while the chat is opening or one of its messages is on its way to the server. */
  function mustDefer(): boolean {
    return state.turnsStatus === 'loading' || state.pending.some((p) => !p.failed)
  }

  function flushDeferredRefresh(): void {
    const held = ctx.deferredRefresh
    if (!held || held.gen !== ctx.chatGen || ctx.disposed || mustDefer()) return
    ctx.deferredRefresh = null
    void recover(held.parts)
  }

  function recover(parts: ChatRefresh = FULL_CHAT_REFRESH): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || ctx.disposed) return Promise.resolve()
    const gen = ctx.chatGen
    if (mustDefer()) {
      ctx.deferredRefresh = { gen, parts: mergeChatRefresh(ctx.deferredRefresh?.gen === gen ? ctx.deferredRefresh.parts : null, parts) }
      return Promise.resolve()
    }
    // A chat whose first read failed is opened again through its own [Retry] path. That read sets
    // 'loading' at once, so a signal meanwhile is held (mustDefer) and served after it succeeds.
    if (state.turnsStatus === 'error') return selectChat(chatId)
    if (state.turnsStatus !== 'ready') return Promise.resolve()
    const ongoing = ctx.recovery
    if (ongoing && ongoing.chatId === chatId && ongoing.gen === gen) {
      ongoing.wanted = mergeChatRefresh(ongoing.wanted, parts)
      return ongoing.done
    }
    const entry: Recovery = { chatId, gen, wanted: mergeChatRefresh(null, parts), done: Promise.resolve() }
    ctx.recovery = entry
    entry.done = (async () => {
      try {
        while (entry.wanted && ctx.isCurrentChat(chatId, gen)) {
          const wanted = entry.wanted
          entry.wanted = null
          await recoverOnce(chatId, gen, wanted)
        }
      } finally {
        if (ctx.recovery === entry) ctx.recovery = null
      }
    })()
    return entry.done
  }

  function rereadActivities(): Promise<void> {
    ctx.activityStaleUpTo = ctx.activityReads
    return recover({ activities: true })
  }

  async function recoverOnce(chatId: string, gen: number, wanted: ChatRefresh): Promise<void> {
    const current = () => ctx.isCurrentChat(chatId, gen)
    // A run started elsewhere (another window, a resend that was answered late) or missed when the chat opened.
    if (wanted.run && !running.value) await ctx.adoptActiveRun(chatId, gen, 1)
    if (!current()) return
    if (wanted.revised) {
      await readTurnPages(chatId, beforeScreen(), current)
      if (!current()) return
    }
    // The poll reads the turns and activities on every tick and ends the run with its own final reads.
    const poll = currentPoll(chatId, gen)
    if (poll) {
      wakePoll(poll)
      return
    }
    if (wanted.turns) {
      const result = await readTurnPages(chatId, ctx.turnsReadSeq, current)
      if (!current() || result.status === 'discarded') return
    }
    if (wanted.activities) {
      await loadActivities(chatId, gen)
      if (!current()) return
    }
    // A run being started or polled owns its own end; the history is read once nothing is.
    if (wanted.history && !running.value) await restoreRuns(chatId, gen)
  }

  /** Read keyset pages, then resolve only runs without a proven reply. */
  async function restoreRuns(chatId: string, gen: number): Promise<void> {
    if (!ctx.isCurrentChat(chatId, gen) || !state.scope) return
    const request = ++ctx.historyRequest
    const scope = { ...state.scope }
    const current = () => ctx.isCurrentChat(chatId, gen) && request === ctx.historyRequest
    let uncertain = false
    const failedRuns: string[] = []
    const failures: RunRestoreFailure[] = []
    const candidates = new Set<string>()
    const listedLiveChats = new Map<string, string>()
    const listedResults = new Map<string, AiRunState>()
    try {
      let cursor: string | undefined
      const seenCursors = new Set<string>()
      do {
        const list = await source.listRuns(scope, RUN_HISTORY_INITIAL_LIMIT, cursor, chatId)
        if (!current()) return
        for (const item of list.items) if (item.docRef === chatId) {
          candidates.add(item.runId)
          listedLiveChats.set(item.runId, item.docRef)
          if (item.result) listedResults.set(item.runId, item.result)
        }
        if (!list.hasMore) break
        if (!list.nextCursor || seenCursors.has(list.nextCursor)) { uncertain = true; break }
        cursor = list.nextCursor
        seenCursors.add(cursor)
      } while (current())
    } catch {
      if (!current()) return
      uncertain = true
    }
    // Include referenced runs outside the list window, without guessing an id from a badge / time.
    for (const turn of state.turns) if (turn.sourceRunId) candidates.add(turn.sourceRunId)
    for (const activity of state.activities) if (activity.kind !== 'command_run' && activity.runId) candidates.add(activity.runId)
    for (const runId of terminalRuns.keys()) candidates.add(runId)
    const confirmed: AiRunState[] = []
    const runIds = [...candidates]
    const batched = new Set<string>()
    const answers = new Map<string, { check: number; answer: AiRunState | ConversationRequestError }>()
    const needsDetail = (runId: string) =>
      runId !== state.runId && !(listedResults.has(runId) && bodyState(runId, 'failed') === 'present')
    for (const [index, runId] of runIds.entries()) {
      const summary = listedResults.get(runId)
      if (bodyState(runId, 'failed') === 'present' && summary && runId !== state.runId) {
        terminalRuns.set(runId, summary)
        confirmed.push(summary)
        continue
      }
      if (!current()) return
      if (runId === state.runId) continue // history never owns the active-run lock
      if (source.fetchRunDetails && !batched.has(runId)) {
        const batch = runIds.slice(index).filter((id) => !batched.has(id) && needsDetail(id)).slice(0, RUN_DETAILS_BATCH)
        for (const id of batch) {
          batched.add(id)
          runChecks.set(id, (runChecks.get(id) ?? 0) + 1)
        }
        const checks = new Map(batch.map((id) => [id, runChecks.get(id)!]))
        try {
          for (const [id, answer] of await source.fetchRunDetails(batch)) answers.set(id, { check: checks.get(id)!, answer })
        } catch {
          // Runs without an answer are asked one by one below.
        }
        if (!current()) return
        if (runId === state.runId) continue
      }
      const answered = answers.get(runId)
      const check = answered?.check ?? (runChecks.get(runId) ?? 0) + 1
      if (answered && check !== runChecks.get(runId)) continue
      if (!answered) runChecks.set(runId, check)
      try {
        if (answered?.answer instanceof ConversationRequestError) throw answered.answer
        const run = answered?.answer ?? await source.fetchRun(runId)
        if (!current()) return
        if (runId === state.runId || check !== runChecks.get(runId)) continue
        if (!runBelongsToChat(run, runId, chatId, listedLiveChats.get(runId) ?? null)) {
          uncertain = true
          failedRuns.push(runId)
          failures.push(runMembershipFailure(run, runId, chatId, listedLiveChats.get(runId) ?? null))
          continue
        }
        if (run.status === 'running') continue
        terminalRuns.set(runId, run)
        confirmed.push(run)
      } catch (error) {
        if (!current()) return
        uncertain = true
        failedRuns.push(runId)
        failures.push(runLookupFailure(runId, error))
      }
    }
    // Do not make an already-proven reply depend on covering unrelated older history.
    // Each run belongs to exactly one read group, so its failed reads still total at most 3.
    const withBody = confirmed.filter((run) => bodyState(run.runId, 'failed') === 'present')
    const withoutBody = confirmed.filter((run) => !withBody.includes(run))
    for (const group of [withBody, withoutBody]) {
      if (!group.length) continue
      const afterSeq = group === withBody ? ctx.turnsReadSeq : 0
      const result = await finalTurnRead(chatId, current, afterSeq)
      if (!current() || result.status === 'discarded') return
      for (const run of group) {
        if (run.runId !== state.runId && terminalRuns.get(run.runId) === run) renderTerminal(chatId, run, result)
      }
    }
    // Keep diagnostics separate from warning UI; never pass raw runs or exceptions.
    if (current() && failures.length) console.warn('[conversation] run history restore failures', { chatId, failures })
    // The unconfirmed history is not shown in the timeline; it only goes to the console.
    if (current() && uncertain) logHistoryUnconfirmed(chatId, failedRuns)
  }

  return {
    loadActivities, loadFinalActivities, loadOlder, stopRevealWatch, readTurnPages, finalTurnRead, catchUp,
    currentPoll, flushDeferredRefresh, recover, rereadActivities, restoreRuns,
  }
}
