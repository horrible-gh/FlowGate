// starting a chat from the composer. With no chat open
// in a Flow the composer writes the first message of a new one: that chat exists only once the
// message is sent — created through the same createChat contract, then sent through the same
// send — so an untouched draft never reaches the chat list. A failed create keeps the text in
// the composer; a failed send keeps the bubble with its retry, as for any other chat.
//
// A chat made this way is created owing one AI title (`autoTitle`; the server records the debt),
// asked right after its first message was accepted and never awaited by the send. The ask goes
// to the chat the message went to, so leaving it (for [+] or another chat of the list) while the
// message posts does not lose the title; and it waits for the provider list when the first
// message beat it, so a list still loading does not lose it either. A title the user typed (on the draft or afterwards) wins: the draft's typed title
// is used as is and owes nothing, and the server pays the debt once and drops it on any manual
// rename.
//
// the first message shows at once, as a bubble marked Sending, from the press of send — through the
// chat's create, its opening and the POST (session.holdFirstSend): there is no silent gap before the chat exists. It is
// the same message all the way (the session hands it over to the chat made, with the key it was given at the press):
// accepted, it is the chat's turn; a failed create or opening leaves it failed with its retry, which asks for the same
// chat (same create intent) and sends the same key. Kept over F5: a first message whose chat was never confirmed made
// comes back failed in its draft (the Flow reopens on that draft once) and is sent only when the user tries again.
import { beginChatActivity } from './flowChatActivity'
import { isDefaultChatTitle } from '@/app/i18n/defaultTitles'
import { subscribeProjectEvents } from '../project/projectEvents'
import { computed, reactive, readonly, ref, watch, getCurrentScope, onScopeDispose, type ComputedRef, type Ref } from 'vue'
import { draftIntent, draftCreateIntent, draftKey, draftStamp, draftUserId, dropDraftImages, dropDraftTexts, hasStoredDraft, loadDraft, openDraftIntent, saveDraft, spendCreateIntent, spentCreateIntents, type DraftOwner, type DraftSendSnapshot } from './drafts'
import { ConversationRequestError } from './api'
import { createSubmissionTrace, type SubmissionTrace, type SubmissionPhase } from './submissionTrace'
import type { ConversationSession, SendTarget, StartStopState } from './conversationSession'
import type { ConversationSource } from './conversationSource'
import { textIds } from './messageTexts'
import { typedTextOf } from './quickMessages/quickMarkup'
import { sameAudio, sameImageIds, sameTexts } from './sessionHelpers'
import { readStoredSends } from './sessionOutbox'
import { knownSendAction } from './sessionProviders'
import type { SendAction } from './types'

export interface ChatStart {
  /** A Flow is open and no chat is: the composer starts a new one. */
  readonly isDraft: ComputedRef<boolean>
  /** The title the user typed for the draft; null keeps the default one. */
  readonly draftTitle: Readonly<Ref<string | null>>
  /** The draft's chat is being created and its first message sent. */
  readonly starting: Readonly<Ref<boolean>>
  readonly phase: ComputedRef<SubmissionPhase | null>
  /**
   * B: the stop button while the draft's chat is being created (its first message will call the
   * AI). Once the message is being stored the session's own `startStop` takes over. A message sent before its Flow's
   * settings answered keeps one here until its action is settled.
   */
  readonly stopState: ComputedRef<StartStopState>
  /** B: the chat and its first message are still made; the AI call is not started. */
  stopCreate(): void
  readonly draftIntentId: Readonly<Ref<string | null>>
  /** [+]: leave the open chat for the unsent new one still stored, or for a blank one. */
  startNew(): void
  rename(title: string): Promise<boolean>
  send(text: string, snapshot?: DraftSendSnapshot, trace?: SubmissionTrace): Promise<boolean>
  retry(localId: string): Promise<boolean>
}

export interface ChatStartOptions {
  session: ConversationSession
  source: ConversationSource
  /** The provisional title a new chat is created with. */
  defaultTitle: () => string
  /** The stamp of the stored draft this window's composer last read or wrote. Absent: the stored one is this window's. */
  seenDraftStamp?: (owner: DraftOwner) => string | null
  /** The first message `sent` has its chat: what this window's composer still holds of it in the draft goes. */
  draftSent?: (sent: DraftSendSnapshot) => void
}

export function createChatStart({ session, source, defaultTitle, seenDraftStamp = draftStamp, draftSent }: ChatStartOptions): ChatStart {
  const state = session.state
  const draftTitle = ref<string | null>(null)
  const draftIntentId = ref<string | null>(null)
  // B: `sendAction` is the one pinned at the press (undefined: its Flow's settings had not answered); `stopAi` = the user
  // pressed stop meanwhile.
  const operations = ref<{ origin: DraftSendSnapshot; status: SubmissionPhase; active: boolean; sendAction: SendAction | undefined; stopAi: boolean }[]>([])
  const ownsScreen = (snapshot: DraftSendSnapshot) => snapshot.owner.userId === draftUserId() &&
    snapshot.owner.projectId === state.scope?.projectId && snapshot.owner.groupId === state.scope?.groupId &&
    snapshot.owner.intentId === draftIntentId.value &&
    (state.activeChatId === snapshot.owner.chatId || state.activeChatId === snapshot.createdChatId)
  const starting = computed(() => operations.value.some((op) => op.active && ownsScreen(op.origin)))
  const phase = computed(() => session.submission.value ?? [...operations.value].reverse().find((op) => ownsScreen(op.origin))?.status ?? null)
  const stoppableOperation = () => operations.value.find((op) => op.active && ownsScreen(op.origin) &&
    (op.sendAction === undefined || op.sendAction === 'invoke_ai'))
  // a message sent before its Flow's settings answered, with the pins handed to session.send: it reads `stopAi` again
  // when the action settles and writes that action into `sendAction`. Stoppable until then while its chat is open.
  const waits = ref<{ userId: string; chatId: string; pins: SendTarget }[]>([])
  const stoppableWait = () => waits.value.find((w) => w.userId === draftUserId() && w.chatId === state.activeChatId &&
    w.pins.sendAction === undefined)
  function holdStop(chatId: string, pins: SendTarget): SendTarget {
    const wait = { userId: draftUserId(), chatId, pins: reactive(pins) }
    waits.value = [...waits.value.filter((w) => w.pins.sendAction === undefined), wait]
    return wait.pins
  }
  const stopState = computed<StartStopState>(() => {
    const op = stoppableOperation()
    const wait = stoppableWait()
    return !op && !wait ? 'none' : op?.stopAi || wait?.pins.stopAi ? 'requested' : 'available'
  })
  function stopCreate(): void {
    const op = stoppableOperation()
    if (op) op.stopAi = true
    const wait = stoppableWait()
    if (wait) wait.pins.stopAi = true
  }
  function clearSettledFailures(): void {
    operations.value = operations.value.filter((op) => op.active || (ownsScreen(op.origin) &&
      !(op.status.phase === 'failed' && op.status.stage === 'load' && state.turnsStatus === 'ready')))
  }
  watch(() => [state.scope?.projectId, state.scope?.groupId, draftUserId(), draftIntentId.value, state.activeChatId, state.turnsStatus] as const,
    clearSettledFailures, { flush: 'sync' })
  watch(() => [state.scope?.projectId, state.scope?.groupId, draftUserId()] as const, () => {
    // a draft whose first message an earlier page (F5) left unconfirmed reopens.
    draftIntentId.value = state.scope ? session.heldDraftIntent() ?? draftIntent({ ...state.scope, userId: draftUserId() }) : null
    draftTitle.value = null
  }, { immediate: true, flush: 'sync' })
  // the session shows the first messages held for the draft the composer writes in.
  watch(draftIntentId, (intentId) => session.showDraft(intentId), { immediate: true, flush: 'sync' })
  // Chats made on their first send whose AI title is still owed, with their provisional title
  // and the project whose AI picks it. Kept per chat: a first send that failed in one chat stays
  // owed while another chat is started.
  type Debt = { title: string; projectId: string; groupId: string; userId: string; accepted: boolean;
    status: 'owed' | 'unknown' | 'claimed'; lastTrigger?: string; lastWatch?: string; checkRevision?: number }
  const owed = new Map<string, Debt>()
  const inFlight = new Map<string, { waiting: boolean }>()
  const ended = new Set<string>()
  let acceptance = 0
  let lifetime = 0
  let stopped = false
  const keyOf = (chatId: string) => JSON.stringify([draftUserId(), state.scope?.projectId, state.scope?.groupId, chatId])
  const listed = (chatId: string) => state.chats.find((chat) => chat.id === chatId)
  const sameOwner = (due: Debt) => !stopped && !session.titleGuard.disposed && due.userId === draftUserId() &&
    due.userId === session.titleGuard.userId && due.projectId === state.scope?.projectId && due.groupId === state.scope?.groupId
  function observe(chatId: string): Debt | undefined {
    const key = keyOf(chatId)
    const chat = listed(chatId)
    const marker = chat?.autoTitle
    if (marker && ['done', 'manual', 'failed'].includes(marker.state)) { owed.delete(key); ended.add(key); return }
    if (ended.has(key)) return
    let due = owed.get(key)
    if (!due && chat && (marker?.state === 'owed' || (!marker && (chat.title === defaultTitle() || isDefaultChatTitle(chat.title)))) && state.scope) {
      due = { title: marker?.provisionalTitle ?? chat.title, ...state.scope, userId: draftUserId(), accepted: false, status: 'owed' }
      owed.set(key, due)
    }
    if (due && marker?.state === 'claimed') { due.status = 'claimed'; due.checkRevision = session.titleGuard.listRevision }
    if (due && due.status !== 'owed' && marker?.state === 'owed' && state.chatsStatus === 'ready' &&
      session.titleGuard.listRevision > (due.checkRevision ?? -1)) { due.status = 'owed'; due.lastTrigger = undefined; due.lastWatch = undefined }
    return due
  }

  const isDraft = computed(() => state.scope !== null && state.activeChatId === null)

  // The drafts (draft keys) whose first message this window is sending: from the press until the send ended.
  const firstSends = new Set<string>()
  /** The first message of this draft is on its way, here or (its chat still being made) in another window. */
  const firstSendRunning = (owner: DraftOwner): boolean => firstSends.has(draftKey(owner)) ||
    readStoredSends(owner.userId, owner.projectId).some((e) => e.groupId === owner.groupId && e.intentId === owner.intentId &&
      e.chatId === null && e.phase !== 'failed')

  /** The unsent new chat [+] opens again: this window's own first, then the stored current one. */
  function unsentDraft(scope: Pick<DraftOwner, 'userId' | 'projectId' | 'groupId'>): DraftOwner | null {
    const drafts = [draftIntentId.value, draftIntent(scope)].flatMap((id): DraftOwner[] => id ? [{ ...scope, intentId: id, chatId: null }] : [])
    const found = drafts.find((owner) => firstSendRunning(owner) || hasStoredDraft(owner))
    return found && !firstSendRunning(found) ? found : null
  }

  function startNew(): void {
    if (state.scope) {
      const scope = { ...state.scope, userId: draftUserId() }
      const unsent = unsentDraft(scope)
      // Another message written in it is another chat, also when a try that failed did make its chat (the answer was
      // lost). The failed message itself keeps the create intent it was tried with.
      if (unsent) draftCreateIntent(unsent, true)
      // A failure to open a chat made from this draft is that chat's.
      operations.value = operations.value.filter((op) => op.active || !op.origin.createdChatId)
      draftIntentId.value = unsent ? openDraftIntent(scope, unsent.intentId) : draftIntent(scope, true)
    }
    session.startDraft()
    draftTitle.value = null
  }

  async function rename(title: string): Promise<boolean> {
    if (!isDraft.value) return session.renameActiveChat(title)
    const next = title.trim()
    // A default localized title (New conversation) is not a typed one: it owes the AI title.
    draftTitle.value = next && next !== defaultTitle() && !isDefaultChatTitle(next) ? next : null
    return true
  }

  /** `retryOf`: the failed first message (local id) this send tries again as itself. */
  async function send(text: string, snapshot?: DraftSendSnapshot, trace = createSubmissionTrace(), retryOf?: string): Promise<boolean> {
    trace.mark('handler')
    if (starting.value || (snapshot && !ownsScreen(snapshot))) return false
    if (!isDraft.value) {
      const chatId = state.activeChatId
      operations.value = operations.value.filter((op) => !ownsScreen(op.origin))
      const action = state.scope ? knownSendAction(state.settings, state.scope) : undefined
      const finish = state.scope && action === 'invoke_ai' ? beginChatActivity(state.scope.groupId) : () => {}
      const pins = chatId && state.scope && !action ? holdStop(chatId, { stopAi: false }) : undefined
      try { return settle(chatId, await session.send(text, pins, trace, snapshot)) } finally { finish() }
    }
    if (starting.value || (!text.trim() && !snapshot?.images?.length && !snapshot?.texts?.length) || !state.scope || !draftIntentId.value) return false
    // The draft's AI is its Flow's stored AI: nothing is sent (or stored as the Flow's AI) before it is known.
    if (state.chatProviderStatus !== 'ready') return false
    const origin: DraftSendSnapshot = snapshot ?? { owner: { ...state.scope, userId: draftUserId(), intentId: draftIntentId.value, chatId: null }, body: text, revision: 0 }
    if (!ownsScreen(origin)) return false
    // the AI chosen now is the one of this first message, whatever the picker shows once the
    // chat has been created.
    const providerId = state.selectedProviderId
    // and how it was chosen, kept with it for the AI call's record.
    const providerOrigin = state.providerOrigin
    // so is the send-time action of this Flow — the screen may show another Flow (with its own
    // setting) by the time the create answers. Undecided while this Flow's settings have not answered.
    const sendAction = knownSendAction(state.settings, state.scope)
    const { owner } = origin
    const seen = seenDraftStamp(owner)
    // the same message another window failed to send from this draft asks for the same chat — unless its create intent
    // made one since (for another text, or for these words sent elsewhere): then this is a new message with a new chat.
    const spentIntents = spentCreateIntents(owner)
    const tried = readStoredSends(owner.userId, owner.projectId).find((e) => e.groupId === owner.groupId && e.intentId === owner.intentId &&
      e.chatId === null && !spentIntents.includes(e.createIntentId ?? '') &&
      e.body === text.trim() && sameImageIds(e.images, origin.images) && sameTexts(e.texts, origin.texts) && sameAudio(e.audio, origin.audio))
    const createIntentId = tried?.createIntentId ?? draftCreateIntent(owner)
    // the bubble shows now (Sending), before the create; a held try of this text keeps its intent (a spent one only
    // when the bubble itself is tried again).
    const held = session.holdFirstSend({ intentId: owner.intentId, createIntentId, spentIntents, ...(retryOf ? { retryOf } : {}),
      // an undecided action stays absent on the held message (its PendingTurn.sendAction is optional).
      body: text, providerId, providerOrigin, sendAction: sendAction as SendAction, ...(origin.images?.length ? { images: origin.images } : {}),
      ...(origin.texts?.length ? { texts: origin.texts } : {}), ...(origin.audio ? { audio: origin.audio } : {}),
      ...(snapshot && !retryOf ? { snapshot } : {}) })
    origin.createIntentId = held?.createIntentId ?? createIntentId
    const heldSendId = held?.localId
    const typed = draftTitle.value
    const title = typed ?? defaultTitle()
    operations.value = operations.value.filter((op) => !ownsScreen(op.origin))
    const operation = { origin, status: { phase: 'creating', stage: 'create', attempt: 1 } as SubmissionPhase, active: true,
      sendAction, stopAi: false }
    operations.value.push(operation)
    const currentOperation = () => operations.value.find((op) => op.origin.createIntentId === origin.createIntentId)
    const update = (status: SubmissionPhase) => { const op = currentOperation(); if (op) op.status = status }
    const finishActivity = sendAction === 'invoke_ai' ? beginChatActivity(origin.owner.groupId) : () => {}
    const stopAi = () => currentOperation()?.stopAi === true
    let made = false
    // From here on the message is the chat's (its bubble, kept over F5): it leaves the draft, whatever becomes of the
    // send. A text another window stored since stays, the same words included, and gets a chat of its own.
    const leaveDraft = () => {
      if (owner.userId !== draftUserId()) return
      made = true
      spendCreateIntent(owner, origin.createIntentId!)
      if (!origin.audio && draftStamp(owner) === seen && loadDraft(owner).trim() === typedTextOf(origin.body)) saveDraft(owner, '')
      if (origin.images?.length) dropDraftImages(owner, origin.images)
      if (origin.texts?.length) dropDraftTexts(owner, textIds(origin.texts))
    }
    firstSends.add(draftKey(owner))
    try {
      const result = await session.createChat(title, typed === null ? { autoTitle: true } : undefined, {
        draftIntentId: origin.owner.intentId,
        createIntentId: origin.createIntentId,
        isCurrent: () => ownsScreen(origin),
        onMade: leaveDraft,
        onCreated: (created) => { origin.createdChatId = created.chatId },
        onLoading: () => update({ phase: 'loading', stage: 'load', attempt: 1 }),
        trace,
        heldSendId,
        providerId,
      })
      if (made) draftSent?.(origin)
      // once the create made the chat, its first message is sent to it even when the screen
      // moved on (another Flow, chat or draft) during the create or while the chat opened: the send goes on off screen,
      // to that chat only. Never another user's.
      const madeOffScreen = result.chatId !== null && result.scope !== null &&
        (result.status === 'created' ? !ownsScreen(origin) : result.status === 'cancelled')
      if (madeOffScreen) {
        const stopped = stopAi()
        operations.value = operations.value.filter((op) => op.origin.createIntentId !== origin.createIntentId)
        if (origin.owner.userId !== draftUserId()) return false
        return await session.send(text, { status: 'created', chatId: result.chatId!, scope: result.scope!, draftIntentId: result.draftIntentId,
          createIntentId: result.createIntentId ?? origin.createIntentId!, providerId, providerOrigin, sendAction, stopAi: stopped, heldSendId }, trace, origin)
      }
      if (result.status !== 'created' || !ownsScreen(origin)) {
        if (result.status === 'failed') {
          const stage = currentOperation()?.status.stage ?? 'create'
          update({ phase: 'failed', stage, attempt: 1 })
        } else operations.value = operations.value.filter((op) => op.origin.createIntentId !== origin.createIntentId)
        return false
      }
      draftTitle.value = null
      if (typed === null && !ended.has(keyOf(result.chatId))) owed.set(keyOf(result.chatId), { title, ...result.scope, userId: origin.owner.userId, accepted: false, status: 'owed' })
      // No await between this ownership check and the explicitly addressed first send.
      if (!ownsScreen(origin)) return false
      update({ phase: 'sending', stage: 'send', attempt: 1 })
      const pins = { ...result, providerId, providerOrigin, stopAi: stopAi(), heldSendId }
      const ok = await session.send(text, sendAction ? { ...pins, sendAction } : holdStop(result.chatId, pins), trace, origin)
      // Session owns send progress (and its retained failure bubble).
      operations.value = operations.value.filter((op) => op.origin.createIntentId !== origin.createIntentId)
      return settle(result.chatId, ok)
    } finally {
      firstSends.delete(draftKey(owner))
      finishActivity()
      const op = currentOperation()
      if (op) op.active = false
      clearSettledFailures()
    }
  }

  async function retry(localId: string): Promise<boolean> {
    // a failed first message of the draft (its chat not made or not opened, or left by an earlier
    // page) is tried again as itself: the same chat is asked for (same create intent) and the same key is sent.
    if (isDraft.value) {
      const item = state.pending.find((p) => p.localId === localId && p.failed)
      if (!item || !state.scope || !draftIntentId.value) return false
      const owner: DraftOwner = { ...state.scope, userId: draftUserId(), intentId: draftIntentId.value, chatId: null }
      // the failed message is tried again with the images and text files it was written with.
      const retrySnapshot: DraftSendSnapshot | undefined = item.images?.length || item.texts?.length || item.audio
        ? { owner, body: item.body, revision: 0, ...(item.images?.length ? { images: [...item.images] } : {}),
          ...(item.texts?.length ? { texts: [...item.texts] } : {}), ...(item.audio ? { audio: item.audio } : {}) }
        : undefined
      return send(item.body, retrySnapshot, undefined, item.localId)
    }
    const chatId = state.activeChatId
    return settle(chatId, await session.retry(localId))
  }

  /** A successful send is never held for title generation. */
  function settle(chatId: string | null, ok: boolean): boolean {
    if (ok && chatId) {
      const due = observe(chatId)
      if (due) { due.accepted = true; void requestTitle(chatId, due, `send:${++acceptance}`) }
    }
    return ok
  }

  // One reconciliation read per ambiguous request, never a timer/finally retry loop.
  async function reconcile(chatId: string, due: Debt, current: () => boolean): Promise<void> {
    if (!current()) return
    due.status = 'unknown'
    due.checkRevision = session.titleGuard.listRevision
    await session.reloadChats()
    if (!current() || state.chatsStatus !== 'ready') return
    const marker = listed(chatId)?.autoTitle
    if (marker?.state === 'owed') due.status = 'owed'
    else if (marker?.state === 'claimed') due.status = 'claimed'
    observe(chatId)
  }

  async function requestTitle(chatId: string, due: Debt, trigger: string): Promise<void> {
    const key = keyOf(chatId)
    if (trigger.startsWith('watch:')) {
      if (due.lastWatch === trigger) return
      due.lastWatch = trigger // Also consume identical observations made during an in-flight request.
    }
    if (!source.autoTitleChat || !sameOwner(due) || !due.accepted || due.status !== 'owed' || ended.has(key) ||
      inFlight.has(key) || due.lastTrigger === trigger) return
    due.lastTrigger = trigger
    const flight = { waiting: true }
    inFlight.set(key, flight) // Includes provider wait, not just the HTTP request.
    const generation = lifetime
    const revision = session.titleRevision(chatId)
    const current = () => sameOwner(due) && generation === lifetime
    try {
      await session.providersLoaded()
      if (!current() || session.titleRevision(chatId) !== revision) return
      const chat = listed(chatId)
      if (!chat || state.chatsStatus === 'error' || (chat.autoTitle && chat.autoTitle.state !== 'owed') || chat.title !== due.title) return
      const providerId = state.selectedProviderId
      if (state.providersStatus !== 'ready' || !providerId || !state.providers.some((p) => p.id === providerId)) return
      flight.waiting = false
      const saved = await source.autoTitleChat(chatId, providerId)
      if (!current()) return
      if (session.titleRevision(chatId) !== revision) { await reconcile(chatId, due, current); return }
      if (saved.id !== chatId || typeof saved.title !== 'string' || !saved.title.trim()) {
        await reconcile(chatId, due, current)
        return
      }
      if (listed(chatId)?.autoTitle?.state === 'manual') return
      session.setChatTitle(saved.id, saved.title)
      owed.delete(key)
      ended.add(key)
    } catch (error) {
      if (!current()) return
      const code = error instanceof ConversationRequestError ? error.code : null
      if (code === 'conversation_auto_title_unavailable') return // Server returned the unexecuted debt.
      if (code === 'conversation_auto_title_no_message') { due.accepted = false; return }
      if (code === 'conversation_title_changed' || code === 'conversation_auto_title_failed' ||
        (error instanceof ConversationRequestError && (error.status === 403 || error.status === 404 || code === 'conversation_group_disposed'))) {
        owed.delete(key); ended.add(key); return
      }
      await reconcile(chatId, due, current)
    } finally {
      if (inFlight.get(key) === flight) inFlight.delete(key)
      // A distinct scope reentry that happened during HTTP waits for that request,
      // then reads once before recovering. This is not a failure/finally retry loop.
      if (generation !== lifetime && sameOwner(due) && state.activeChatId === chatId &&
        owed.get(key) === due && !ended.has(key) && !inFlight.has(key)) {
        const reentry = lifetime
        const returned = () => sameOwner(due) && reentry === lifetime
        await reconcile(chatId, due, returned)
        if (returned() && listed(chatId)?.autoTitle?.state === 'owed' && due.status === 'owed') {
          void requestTitle(chatId, due, `reentry:${reentry}`)
        }
      }
    }
  }

  const stopLifetime = watch(() => [state.scope?.projectId, state.scope?.groupId, draftUserId(), session.titleGuard.disposed] as const,
    (now, before) => {
      lifetime++
      for (const [key, flight] of inFlight) if (flight.waiting) inFlight.delete(key)
      if (!state.scope || now[2] !== before?.[2] || session.titleGuard.disposed) { owed.clear(); ended.clear() }
      if (session.titleGuard.disposed) cleanup()
    }, { flush: 'sync' })
  // Fingerprint values, not array identity/loading/finally. Identical reloads cannot retry.
  const stopRecovery = watch(() => JSON.stringify([
    state.scope, draftUserId(), state.activeChatId, state.chatsStatus === 'ready', state.providersStatus, state.selectedProviderId,
    state.providers.map((p) => p.id), state.turnsStatus === 'ready' && state.turns.some((t) => t.speaker === 'user' && t.body.trim()),
    state.turns.filter((t) => t.speaker === 'ai' && t.body.trim()).map((t) => t.seq),
    state.chats.map((chat) => [chat.id, chat.title, chat.autoTitle]),
  ]), (trigger) => {
    if (stopped || session.titleGuard.disposed || !state.scope || state.chatsStatus !== 'ready') return
    const active = state.activeChatId
    if (active) {
      const due = observe(active)
      if (due && state.turnsStatus === 'ready' && state.turns.some((t) => t.speaker === 'ai' && t.body.trim())) due.accepted = true
    }
    for (const [key, due] of owed) {
      if (sameOwner(due)) {
        const chatId = JSON.parse(key)[3] as string
        if (chatId === active && (state.sending || starting.value)) continue
        observe(chatId)
        if (owed.has(key)) void requestTitle(chatId, due, `watch:${trigger}`)
      }
    }
  }, { immediate: true, flush: 'post' })
  let stopTitleEvents: (() => void) | undefined
  const stopTitleScope = watch(() => state.scope?.projectId, (projectId) => {
    stopTitleEvents?.()
    stopTitleEvents = projectId ? subscribeProjectEvents(projectId, {
      events: ['group_view_refresh'],
      event: (frame) => {
        if (frame.groupId === state.scope?.groupId && frame.payload.reason === 'first_names') void session.reloadChats()
      },
      resync: () => { void session.reloadChats() },
    }) : undefined
  }, { immediate: true })
  function cleanup(): void {
    stopped = true; lifetime++; owed.clear(); ended.clear()
    stopRecovery(); stopLifetime(); stopTitleScope(); stopTitleEvents?.()
  }
  if (getCurrentScope()) onScopeDispose(cleanup)

  return { isDraft, phase, stopState, stopCreate, draftIntentId: readonly(draftIntentId), draftTitle: readonly(draftTitle), starting: readonly(starting), startNew, rename, send, retry }
}
