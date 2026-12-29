// Conversation session: sending, retrying and resending messages, and the read mark.
import { ConversationRequestError, newIdempotencyKey } from './api'
import { type DraftOwner, type DraftSendSnapshot, draftStamp, draftUserId, saveDraft } from './drafts'
import { beginChatActivity } from './flowChatActivity'
import type { SendOwner, SessionContext, SessionSendMembers } from './sessionContext'
import { SEND_RETRY_MAX, type SendTarget } from './sessionContract'
import { textIds } from './messageTexts'
import { typedTextOf } from './quickMessages/quickMarkup'
import { sameAudio, sameImageIds, sameTexts } from './sessionHelpers'
import { isInterruptedSendFailure, isTerminalSendFailure, patchStoredSend } from './sessionOutbox'
import { knownSendAction, settleSendAction } from './sessionProviders'
import { createSubmissionTrace, type SubmissionTrace } from './submissionTrace'
import { mergeTurns, type PendingTurn, type SendFailure, sendFailureOf } from './timeline'
import type { ConversationScope, SendAction } from './types'

export function createSessionSend(ctx: SessionContext): SessionSendMembers {
  const { acceptedSeqs, catchUp, dropResend, enterFlowWait, flushDeferredRefresh, followUp, forgetFailedSend, isCurrentChat,
    notifyIfCurrent, options, outbox, ownerKey, pendingDrafts, persistSend, planResend, progress, publishOutbox, publishProgress,
    queueFollowUp, recordChatError, reloadChats, retryReceipts, running, scopedOwnerKey, sendOwners,
    settleStoredSend, source, state, stoppedSends, storeSendPhase, traces, visibleOwner } = ctx
  // a message sent without an action (its Flow's settings had not answered) -> the pins it was sent with: their
  // `stopAi` is read again when the action settles, and the settled action is written into their `sendAction`.
  const unsettledPins = new Map<string, SendTarget>()

  /**
   * POST one turn; every replay keeps its original CH, body and key. Only an explicit future-head rejection
   * permits a freshly read basis. True when it was accepted, else why the
   * last attempt failed (A: shown on the failed bubble).
   */
  async function postPending(chatId: string, gen: number, key: string, item: PendingTurn, trace: SubmissionTrace, refresh = false): Promise<true | SendFailure> {
    let failure = sendFailureOf(null)
    let repairedHead = false
    const userId = draftUserId()
    // a send belongs to its chat, not to the screen. Moving to another chat or Flow neither stops
    // it nor its replays (same CH, body and idempotency key: the server stores the turn once); only a disposed session
    // or another signed-in user does.
    const ended = () => ctx.disposed || userId !== draftUserId()
    for (let attempt = 0; attempt <= SEND_RETRY_MAX; attempt++) {
      if (attempt > 0 && ended()) return failure
      publishProgress(key, { phase: 'sending', stage: 'send', attempt: attempt + 1 })
      try {
        trace.mark('turn_start', { docId: chatId, attempt: attempt + 1 })
        const posting = source.postTurn(chatId, { body: item.body, idempotencyKey: item.idempotencyKey, basedOnSeq: item.basedOnSeq, traceId: trace.id,
          ...(item.images?.length ? { images: [...item.images] } : {}), ...(item.texts?.length ? { texts: textIds(item.texts) } : {}),
          ...(item.audio ? { audioId: item.audio } : {}) })
        if (refresh && attempt === 0) void reloadChats(trace)
        const res = await posting
        trace.mark('turn_end', { docId: chatId, attempt: attempt + 1, result: 'ok' })
        publishOutbox(key, (outbox.get(key) ?? []).filter((p) => p.localId !== item.localId))
        traces.delete(item.localId)
        // 0067 #46: the stored message's seq — a follow-up mark names it (runSendAction).
        acceptedSeqs.set(item.localId, res.turn?.seq ?? res.headSeq)
        if (!isCurrentChat(chatId, gen)) {
          if (visibleOwner(key)) void catchUp()
          return true
        }
        if (res.turn) state.turns = mergeTurns(state.turns, [res.turn])
        state.headSeq = Math.max(state.headSeq, res.headSeq)
        trace.frame('accepted_frame', chatId)
        return true
      } catch (error) {
        const status = error instanceof ConversationRequestError ? error.status : null
        trace.mark('turn_end', { docId: chatId, attempt: attempt + 1, result: 'error', ...(status === null ? {} : { status }) })
        failure = { ...sendFailureOf(status),
          ...(error instanceof ConversationRequestError && error.message ? { detail: error.message } : {}),
          ...(error instanceof ConversationRequestError && error.code ? { code: error.code } : {}) }
        // This exact rejection rolls back the insert. Read the current head before repairing its basis;
        // keep the key so a concurrent acceptance or a lost response can only replay the same message.
        const ahead = status === 422 && error instanceof ConversationRequestError &&
          /^based_on_seq \d+ is ahead of head_seq \d+\.$/.test(error.message)
        if (ahead && !repairedHead && attempt < SEND_RETRY_MAX && !ended()) {
          repairedHead = true
          try {
            const page = await source.fetchTurns(chatId, { limit: 1 })
            if (ended()) return failure
            if (Number.isSafeInteger(page.headSeq) && page.headSeq >= 0 && page.headSeq < item.basedOnSeq) {
              item.basedOnSeq = page.headSeq
              publishOutbox(key, (outbox.get(key) ?? []).map((p) => p.localId === item.localId ? { ...p, basedOnSeq: item.basedOnSeq } : p))
              const owner = sendOwners.get(item.localId)
              if (owner) patchStoredSend(userId, owner.projectId, item.localId, { basedOnSeq: item.basedOnSeq })
              continue
            }
          } catch {
            // Keep the rejected request intact if its new basis could not be read.
          }
        }
        if ((status != null && status >= 400 && status < 500) || attempt === SEND_RETRY_MAX || ended()) {
          // A refusal is also a line of the chat's history. A send that got no answer or a 5xx has only its bubble, kept
          // over F5: it is tried again, and a line per try would pile up.
          if (!isInterruptedSendFailure(failure)) recordChatError(chatId, gen, 'send_failed', error, true, !ended())
          return failure
        }
      }
    }
    return failure
  }

  /**
   * the send-time action runs once, only after the turn was accepted, and only
   * for the chat the turn went to — never in another chat: a mention or an AI run must never land in a chat where no
   * turn was just sent.
   *
   * a pressed send is expected to reach the AI. The action is the one pinned when the message was
   * sent (`item.sendAction`, the setting of the message's own Flow; pinned undecided before that Flow's settings answered,
   * it is that answer, read once the turn is accepted), and an AI run still starts after the screen moved
   * on (another chat, Flow or draft): off screen, for the chat the message went to (startAiRunOffScreen) — the screen
   * open now is not touched, and coming back to that chat shows the run (adoptActiveRun). A mention copy is a clipboard
   * act of the screen the user is on, so it runs only while the chat is still the open one.
   *
   * the AI run uses `providerId`, the AI pinned when the message was sent — never the picker's
   * current value. Without a usable one startAiRun ends with the `no_provider` notice (the turn itself stays stored).
   *
   * An undecided message stays kept in this browser until its action settles: a reload meanwhile sends it again (same
   * key) and settles it then. Settled, it acts on the chat open at that moment, and a stop pressed while it waited holds.
   *
   * Off screen the call carries the mode of the Flow the message was sent in (`scope`; none: read_only).
   */
  function runSendAction(chatId: string, gen: number, trace: SubmissionTrace, item: PendingTurn, scope: ConversationScope | null, action: SendAction | undefined): void {
    const seq = acceptedSeqs.get(item.localId) ?? null
    acceptedSeqs.delete(item.localId)
    if (ctx.disposed) return
    if (action) {
      takePins(item.localId, action)
      runAction(action, chatId, gen, trace, item, seq, scope)
      return
    }
    const userId = draftUserId()
    void settleSendAction(ctx, scope).then((settled) => {
      if (ctx.disposed || userId !== draftUserId()) {
        unsettledPins.delete(item.localId)
        stoppedSends.delete(item.localId)
        return
      }
      settleStoredSend(item.localId)
      takePins(item.localId, settled)
      const open = isCurrentChat(chatId, ctx.chatGen)
      runAction(settled, chatId, open ? ctx.chatGen : gen, trace, item, seq, scope, scope?.groupId)
    })
  }

  /** The pins of an undecided message learn its action; a stop pressed on them meanwhile holds for its AI call. */
  function takePins(localId: string, action: SendAction): void {
    const pins = unsettledPins.get(localId)
    unsettledPins.delete(localId)
    if (pins?.stopAi) stoppedSends.add(localId)
    if (pins) pins.sendAction = action
  }

  /**
   * `scope`: the Flow the message was sent in (its mode goes with an off-screen call). `activity`: the Flow whose
   * "answering" activity shows until the AI call is started (an action settled late).
   */
  function runAction(action: SendAction, chatId: string, gen: number, trace: SubmissionTrace, item: PendingTurn, seq: number | null,
    scope: ConversationScope | null, activity?: string): void {
    const onScreen = isCurrentChat(chatId, gen)
    if (action !== 'invoke_ai') stoppedSends.delete(item.localId)
    if (action === 'copy_mention') {
      if (onScreen) options.onAutoCopyMention?.()
    } else if (action === 'invoke_ai') {
      // B: stopped while the message was being stored (or its chat created): the message stays,
      // the AI call is not started.
      if (stoppedSends.delete(item.localId)) {
        notifyIfCurrent(gen, 'info', 'start_stopped')
        return
      }
      trace.mark('ai_start', { docId: chatId })
      // sent while the AI answers: its call waits for that answer to end (0067 #46: marked for the chat, not the screen).
      const forSeq = seq ?? item.basedOnSeq
      if (onScreen && running.value) queueFollowUp(chatId, forSeq, item.providerId, item.providerOrigin)
      // 0067 #2: the chat already waits for its Flow: this message joins the wait (one call answers them all).
      else if (onScreen && followUp.value?.reason === 'flow_run') enterFlowWait(chatId, gen, item.providerId, item.providerOrigin, forSeq, false)
      else {
        const finish = activity ? beginChatActivity(activity) : () => {}
        const call: Promise<unknown> = onScreen ? ctx.startAiRun(item.providerId, item.providerOrigin, forSeq)
          : ctx.startAiRunOffScreen(chatId, gen, item.providerId, item.providerOrigin, forSeq, { scope })
        void call.finally(finish)
      }
    }
  }

  /**
   * Pins sent without an action (chatStart's stop button for a message sent before its Flow's settings answered) get
   * one once nothing of this press is left to settle: the settled action, or `none` when nothing waits for one.
   */
  async function send(text: string, target?: SendTarget, trace = createSubmissionTrace(), snapshot?: DraftSendSnapshot): Promise<boolean> {
    const ok = await sendTurn(text, target, trace, snapshot)
    if (target && target.sendAction === undefined && ![...unsettledPins.values()].includes(target)) target.sendAction = 'none'
    return ok
  }

  async function sendTurn(text: string, target: SendTarget | undefined, trace: SubmissionTrace, snapshot?: DraftSendSnapshot): Promise<boolean> {
    const created = target && 'status' in target ? target : undefined
    if (created && ctx.disposed) return false
    // A first-send continuation only ever addresses the CH it made, in that CH's own Flow. when
    // the screen moved on (another Flow, chat or draft) while the chat was being made or opened — or came back while it
    // opens again — the message still goes to that CH: off screen, never into the chat open now, shown once it is open.
    const inScope = !!created && state.scope?.projectId === created.scope.projectId && state.scope?.groupId === created.scope.groupId
    const offScreen = !!created && !(inScope && state.activeChatId === created.chatId && state.turnsStatus === 'ready')
    const chatId = created?.chatId ?? state.activeChatId
    const body = text.trim()
    if (!chatId || (!body && !snapshot?.images?.length && !snapshot?.texts?.length)) return false
    // an AI answering does not hold the send (its call follows the answer: runSendAction).
    if (!offScreen && (state.sending || state.turnsStatus !== 'ready')) return false
    // a message on the open chat's selection waits until that chat's AI is known.
    if (!offScreen && target?.providerId === undefined && state.chatProviderStatus !== 'ready') return false
    const owner = created && offScreen ? scopedOwnerKey(created.scope, chatId) : ownerKey(chatId)
    if (progress.get(owner)?.phase === 'sending') return false
    const ownerScope = created?.scope ?? state.scope
    // the first message shown since the press of send (handed over to this chat by createChat)
    // is sent as itself: same bubble, same idempotency key, the AI and action pinned at the press.
    const heldId = target?.heldSendId
    const held = heldId ? (outbox.get(owner) ?? []).find((p) => p.localId === heldId) : undefined
    if (held && ownerScope) {
      const item: PendingTurn = { ...held, failed: false, failure: null }
      traces.set(item.localId, trace)
      if (target?.stopAi) stoppedSends.add(item.localId)
      if (target && !item.sendAction) unsettledPins.set(item.localId, target)
      if (snapshot) pendingDrafts.set(item.localId, { ...snapshot, owner: { ...snapshot.owner } })
      publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === item.localId ? item : p))
      publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
      persistSend(item, ownerScope, chatId, null, 'sending')
      trace.frame('pending_frame', chatId)
      return finishSend(chatId, ctx.chatGen, owner, item, trace, inScope, true)
    }
    const receipt = retryReceipts.get(owner)
    retryReceipts.delete(owner)
    if (receipt && snapshot && receipt.body.trim() === body && receipt.body === snapshot.body && receipt.revision === snapshot.revision &&
      receipt.owner.userId === snapshot.owner.userId && receipt.owner.projectId === snapshot.owner.projectId &&
      receipt.owner.groupId === snapshot.owner.groupId && receipt.owner.intentId === snapshot.owner.intentId &&
      sameImageIds(receipt.images, snapshot.images) && sameTexts(receipt.texts, snapshot.texts) && sameAudio(receipt.audio, snapshot.audio)) return true
    // Composer resubmission of a failed message (same text AND same images) reuses its bubble, never a new key.
    // the same text with other images is a new message: the failed bubble of the old attempt is
    // dropped (a refused message was edited and is sent again as what is on screen now; one the server may have
    // stored shows up from the list again), and the current images go out under a new key. Without text only the images
    // tell messages apart: other images are another message, and the failed one stays with its retry. Text files count
    // like the images.
    const sameBody = (outbox.get(owner) ?? []).filter((p) => p.body === body)
    const failed = sameBody.find((p) => sameImageIds(p.images, snapshot?.images) && sameTexts(p.texts, snapshot?.texts) && sameAudio(p.audio, snapshot?.audio))
    const stale = body ? sameBody.filter((p) => p !== failed && p.failed) : []
    if (stale.length) {
      for (const old of stale) forgetFailedSend(old.localId)
      publishOutbox(owner, (outbox.get(owner) ?? []).filter((p) => !stale.includes(p)))
    }
    if (failed) {
      // Sent from the input again, it goes with the draft of this press.
      const again: PendingTurn = snapshot ? { ...failed, draftStamp: snapshot.draftStamp ?? null, quickPresses: snapshot.quickPresses } : failed
      if (snapshot) {
        pendingDrafts.set(failed.localId, { ...snapshot, owner: { ...snapshot.owner } })
        publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === failed.localId ? again : p))
      }
      if (target && !failed.sendAction) unsettledPins.set(failed.localId, target)
      if (!offScreen) return retry(failed.localId, true)
      dropResend(failed.localId)
      publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === failed.localId ? { ...p, failed: false, failure: null, resendAt: undefined } : p))
      publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
      if (ownerScope) persistSend(again, ownerScope, chatId, null, 'sending')
      return finishSend(chatId, ctx.chatGen, owner, again, traces.get(failed.localId) ?? trace, false, true)
    }
    const gen = ctx.chatGen
    const key = newIdempotencyKey()
    // pinned in the same synchronous step as chatId / gen / key, before the first await.
    const providerId = target?.providerId ?? state.selectedProviderId
    const providerOrigin = target?.providerId !== undefined ? target.providerOrigin : state.providerOrigin
    // the send-time action is pinned with them — moving to another Flow before the server accepts
    // the message must not swap it for that Flow's setting. Undecided while its Flow's settings have not answered.
    const sendAction = target?.sendAction ?? knownSendAction(state.settings, ownerScope)
    // off screen nothing of the new CH was read; 0 is its head (always <= the server's).
    const basedOnSeq = offScreen ? 0 : state.headSeq
    const item: PendingTurn = { localId: key, idempotencyKey: key, body, basedOnSeq, createdAt: new Date().toISOString(), failed: false, providerId,
      ...(providerOrigin ? { providerOrigin } : {}), ...(sendAction ? { sendAction } : {}),
      ...(snapshot?.images?.length ? { images: [...snapshot.images] } : {}), ...(snapshot?.texts?.length ? { texts: [...snapshot.texts] } : {}),
      ...(snapshot?.audio ? { audio: snapshot.audio } : {}), ...(snapshot?.draftStamp ? { draftStamp: snapshot.draftStamp } : {}),
      ...(snapshot?.quickPresses ? { quickPresses: snapshot.quickPresses } : {}) }
    traces.set(key, trace)
    if (target?.stopAi) stoppedSends.add(key)
    if (target && !sendAction) unsettledPins.set(key, target)
    if (snapshot) pendingDrafts.set(key, { ...snapshot, owner: { ...snapshot.owner } })
    publishOutbox(owner, [...(outbox.get(owner) ?? []), item])
    publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
    // kept in this browser until the server answers (F5 sends it again with this key).
    if (ownerScope) persistSend(item, ownerScope, chatId, null, 'sending')
    trace.frame('pending_frame', chatId)
    // The Flow shown now reads its list again only when it is the CH's own Flow.
    return finishSend(chatId, gen, owner, item, trace, inScope, true)
  }

  /**
   * A message stored without the input's own submit leaves the draft it was sent from: the stored one, also of a chat
   * that is not open, and the input on screen. Only that very draft (its stamp), never the same words written since.
   * True when either still held it, and for quick messages alone: no draft holds those, so the same ones sent later are
   * always another message.
   */
  function leaveDraft(chatId: string, item: PendingTurn, flow: SendOwner, snapshot: DraftSendSnapshot | undefined): boolean {
    const stamp = item.draftStamp ?? null
    const quick = !!snapshot?.quickIds?.length || !!item.quickPresses
    if (!stamp && !quick) return false
    const owner: DraftOwner = { userId: flow.userId, projectId: flow.projectId, groupId: flow.groupId, intentId: '', chatId }
    const stored = stamp !== null && draftStamp(owner) === stamp
    if (stored) saveDraft(owner, '')
    const shown = options.onResent?.({ owner, stamp, ...(snapshot ? { snapshot } : {}), ...(item.quickPresses ? { quickPresses: item.quickPresses } : {}) }) ?? false
    const quickAlone = quick && !item.images?.length && !item.texts?.length && !typedTextOf(item.body)
    return stored || shown || quickAlone
  }

  /** `bySubmit`: the input that sent the message waits for the result and empties itself. */
  async function finishSend(chatId: string, gen: number, owner: string, item: PendingTurn, trace: SubmissionTrace, refresh = false, bySubmit = false): Promise<boolean> {
    const result = await postPending(chatId, gen, owner, item, trace, refresh)
    if (result !== true) {
      // A stop belonged to this press; a later retry is a new decision to call the AI. Stopped, it is not sent again by itself.
      const resendAt = planResend(item.localId, result, stoppedSends.delete(item.localId))
      unsettledPins.delete(item.localId)
      publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === item.localId ? { ...p, failed: true, failure: result, resendAt } : p))
      publishProgress(owner, { phase: 'failed', stage: 'send', attempt: progress.get(owner)?.attempt ?? 1 })
      // refused for good → no longer kept (the bubble stays with its retry); any other failure
      // (no answer, 5xx, retries used up) stays kept as failed: F5 shows it again with the same key.
      if (isTerminalSendFailure(result)) settleStoredSend(item.localId)
      else storeSendPhase(item.localId, 'failed')
      if (visibleOwner(owner)) flushDeferredRefresh()
      return false
    }
    dropResend(item.localId)
    const flow = sendOwners.get(item.localId)
    const scope = flow ? { projectId: flow.projectId, groupId: flow.groupId } : null
    const action = item.sendAction ?? knownSendAction(state.settings, scope)
    const snapshot = pendingDrafts.get(item.localId)
    // A first message tried again from its bubble before it had a chat: no input waits for it either.
    const fromBubble = !!item.quickPresses && !snapshot?.quickPresses
    if (!bySubmit || fromBubble) {
      // A receipt is for an input that still holds the message; left behind, it would swallow the next one like it.
      const left = !!flow && leaveDraft(chatId, item, flow, snapshot)
      if (snapshot && !left && !bySubmit) retryReceipts.set(owner, snapshot)
    }
    if (action) settleStoredSend(item.localId)
    pendingDrafts.delete(item.localId)
    publishProgress(owner, null)
    runSendAction(chatId, gen, trace, item, scope, action)
    // a signal held while this message was on its way is served once it is stored.
    if (visibleOwner(owner)) flushDeferredRefresh()
    return true
  }

  function retry(localId: string, fromComposer = false): Promise<boolean> {
    return trySend(localId, fromComposer, true)
  }

  function sendAgain(localId: string): Promise<boolean> {
    return trySend(localId, false, false)
  }

  /** `byUser`: a press of retry or send, which starts the count of automatic resends over. */
  async function trySend(localId: string, fromComposer: boolean, byUser: boolean): Promise<boolean> {
    const chatId = state.activeChatId
    const item = state.pending.find((p) => p.localId === localId)
    if (!chatId || !item || state.sending || state.turnsStatus !== 'ready') return false
    const owner = ownerKey(chatId)
    if (progress.get(owner)?.phase === 'sending') return false
    if (byUser) dropResend(localId)
    publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === localId ? { ...p, failed: false, failure: null, resendAt: undefined } : p))
    publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
    if (state.scope) persistSend(item, state.scope, chatId, null, 'sending')
    const gen = ctx.chatGen
    // The first attempt failed before its send action, so the accepted retry runs it once — on the AI and the action
    // pinned at the first send (`item` in finishSend), not on those of this moment.
    return finishSend(chatId, gen, owner, item, traces.get(localId) ?? createSubmissionTrace(), false, fromComposer)
  }


  async function reportRead(seq: number): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || seq <= 0 || seq <= state.readSeq || seq <= ctx.reportedRead) return
    const gen = ctx.chatGen
    ctx.reportedRead = seq
    try {
      const confirmed = await source.markRead(chatId, seq)
      // A late answer for a chat that is no longer open is dropped.
      if (!isCurrentChat(chatId, gen)) return
      // The boundary only moves forward and the server's value wins.
      if (confirmed != null) state.readSeq = Math.max(state.readSeq, confirmed)
    } catch {
      // Only this chat's own report is released for another try.
      if (isCurrentChat(chatId, gen) && ctx.reportedRead === seq) ctx.reportedRead = 0
    }
  }

  return {
    send, finishSend, retry, sendAgain, reportRead,
  }
}
