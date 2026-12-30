// Conversation session core: the state, the per-chat send bookkeeping and the lifetime counters every part shares.
import { computed, reactive } from 'vue'
import { DEFAULT_CHAT_SETTINGS } from './api'
import { createHttpConversationSource } from './conversationSource'
import { type DraftOwner, type DraftSendSnapshot, draftUserId } from './drafts'
import type { ChatPick, SendOwner, SessionContext, SessionCoreMembers } from './sessionContext'
import type { ConversationSessionOptions, ConversationState } from './sessionContract'
import { defaultSleep } from './sessionHelpers'
import { forgetStoredSend, keepStoredSend, patchStoredSend, type StoredSend, type StoredSendPhase } from './sessionOutbox'
import type { SubmissionPhase, SubmissionTrace } from './submissionTrace'
import type { PendingTurn } from './timeline'
import type { AiRunState, ChatSummary, ConversationScope } from './types'

export function createSessionCore(ctx: SessionContext, options: ConversationSessionOptions): SessionCoreMembers {
  const source = options.source ?? createHttpConversationSource()
  const sleep = options.sleep ?? defaultSleep

  const state = reactive<ConversationState>({
    scope: null,
    chats: [],
    chatsStatus: 'idle',
    chatsError: null,
    activeChatId: null,
    turnsStatus: 'idle',
    turnsError: null,
    turns: [],
    pending: [],
    activities: [],
    participants: [],
    headSeq: 0,
    readSeq: 0,
    hasMoreBefore: false,
    loadingOlder: false,
    providers: [],
    providersStatus: 'idle',
    defaultProviderId: null,
    selectedProviderId: '',
    providerOrigin: 'default_fallback',
    chatProviderStatus: 'ready',
    chatProviderError: null,
    myParticipantKey: null,
    checkpointSeq: null,
    checkpointKind: null,
    savingCheckpoint: false,
    settings: { ...DEFAULT_CHAT_SETTINGS },
    savingSettings: false,
    pendingSourceMode: null,
    sending: false,
    creatingChat: false,
    renaming: false,
    runId: null,
    runDisplay: null,
    cancelling: false,
    deciding: [],
    edgeAllowing: null,
    changeWindowEpoch: 0,
    copyingMention: false,
    manualCopyText: null,
    notice: null,
  })

  // Outbox and progress belong to the original user / Flow / CH, including while hidden.
  const outbox = new Map<string, PendingTurn[]>()
  const progress = reactive(new Map<string, SubmissionPhase>())
  const traces = new Map<string, SubmissionTrace>()
  // A receipt acknowledges only the unchanged draft that produced this failed turn.
  // Re-entering the same text after an edit is a new submission, with a new revision.
  const pendingDrafts = new Map<string, DraftSendSnapshot>()
  const retryReceipts = new Map<string, DraftSendSnapshot>()
  const ownerKey = (chatId: string) => JSON.stringify([draftUserId(), state.scope?.projectId, state.scope?.groupId, chatId])
  // the same owner, named by the chat's own Flow (a first send whose screen moved on to another one).
  const scopedOwnerKey = (scope: ConversationScope, chatId: string) => JSON.stringify([draftUserId(), scope.projectId, scope.groupId, chatId])
  const submission = computed(() => state.activeChatId ? progress.get(ownerKey(state.activeChatId)) ?? null : null)
  // a first message held before its chat exists belongs to the user, the Flow and the draft intent
  // it was written in (never a chat id: the null slot keeps the two kinds of owner apart).
  const draftOwnerKey = (scope: ConversationScope, userId: string, intentId: string) => JSON.stringify([userId, scope.projectId, scope.groupId, null, intentId])
  function visibleKey(): string | null {
    if (state.activeChatId !== null) return ownerKey(state.activeChatId)
    return state.scope && ctx.shownDraftIntent ? draftOwnerKey(state.scope, draftUserId(), ctx.shownDraftIntent) : null
  }
  const visibleOwner = (key: string) => visibleKey() === key
  function visiblePending(): PendingTurn[] {
    const key = visibleKey()
    return key ? outbox.get(key) ?? [] : []
  }
  /** The messages not stored yet of a chat, or of a new chat not made yet, also while it is not on screen. */
  const unsentOf = (owner: DraftOwner): readonly PendingTurn[] => outbox.get(owner.chatId !== null
    ? JSON.stringify([owner.userId, owner.projectId, owner.groupId, owner.chatId])
    : draftOwnerKey(owner, owner.userId, owner.intentId)) ?? []
  // the unconfirmed sends of this session and where they are kept in this browser (local id ->
  // owner). An entry's user is the one who sent it; only that user's storage is ever written for it.
  const sendOwners = new Map<string, SendOwner>()
  function storedOf(item: PendingTurn, owner: SendOwner, phase: StoredSendPhase): StoredSend {
    return {
      localId: item.localId, idempotencyKey: item.idempotencyKey, body: item.body, basedOnSeq: item.basedOnSeq, createdAt: item.createdAt,
      projectId: owner.projectId, groupId: owner.groupId, chatId: owner.chatId, intentId: owner.intentId, createIntentId: owner.createIntentId,
      phase, providerId: item.providerId, ...(item.sendAction ? { sendAction: item.sendAction } : {}),
      ...(item.images?.length ? { images: [...item.images] } : {}),
      ...(item.texts?.length ? { texts: [...item.texts] } : {}),
      ...(item.audio ? { audio: item.audio } : {}),
      ...(item.draftStamp ? { draftStamp: item.draftStamp } : {}),
    }
  }
  /** Writes the send as `phase` (starting to keep it when this session did not yet). */
  function persistSend(item: PendingTurn, scope: ConversationScope, chatId: string | null, intentId: string | null, phase: StoredSendPhase): void {
    let owner = sendOwners.get(item.localId)
    if (!owner) {
      owner = { userId: draftUserId(), projectId: scope.projectId, groupId: scope.groupId, chatId, intentId, createIntentId: item.createIntentId ?? null }
      sendOwners.set(item.localId, owner)
    } else if (chatId !== null) owner.chatId = chatId
    if (ctx.disposed || owner.userId !== draftUserId()) return
    keepStoredSend(owner.userId, storedOf(item, owner, phase))
  }
  /**
   * A new phase of a kept send. Not written once the session is gone or another user signed in: what stopped the send
   * then is not the server's answer, so the entry stays as it was and that user's next session sends it again.
   */
  function storeSendPhase(localId: string, phase: StoredSendPhase): void {
    const owner = sendOwners.get(localId)
    if (!owner || ctx.disposed || owner.userId !== draftUserId()) return
    patchStoredSend(owner.userId, owner.projectId, localId, { phase })
  }
  /** The server answered for good (stored, or refused for good): the send is no longer kept. */
  function settleStoredSend(localId: string): void {
    const owner = sendOwners.get(localId)
    if (!owner) return
    sendOwners.delete(localId)
    forgetStoredSend(owner.userId, owner.projectId, localId)
  }
  /** a failed bubble the user replaced by sending the text again with other images. */
  function forgetFailedSend(localId: string): void {
    settleStoredSend(localId)
    pendingDrafts.delete(localId)
    traces.delete(localId)
    ctx.stoppedSends.delete(localId)
  }
  function publishOutbox(key: string, items: PendingTurn[]): void {
    if (items.length) outbox.set(key, items)
    else outbox.delete(key)
    if (visibleOwner(key)) state.pending = items
  }
  function publishProgress(key: string, value: SubmissionPhase | null): void {
    if (value) progress.set(key, value)
    else progress.delete(key)
    if (visibleOwner(key)) state.sending = value?.phase === 'sending'
  }
  // each chat's AI pick as last read or picked on this screen (key: ownerKey).
  // with how it was chosen. A chat found here opens on it at once (sending need not wait).
  const chatProviders = new Map<string, ChatPick>()
  const unlistedChats = new Map<string, ChatSummary>()
  const titleGuard = reactive({ disposed: false, revision: 0, listRevision: 0, userId: draftUserId() })
  const titleRevisions = new Map<string, number>()
  const manualTitlesPending = new Set<string>()
  function titleRevision(chatId: string): number { return titleRevisions.get(chatId) ?? 0 }
  function touchTitle(chatId: string): void { titleRevisions.set(chatId, ++titleGuard.revision) }
  const titleTerminal = (chat: ChatSummary) => ['done', 'manual', 'failed'].includes(chat.autoTitle?.state ?? '')
  // Rebuilt from the server on every entry; this cache only supports a later catch-up repair.
  const terminalRuns = new Map<string, AiRunState>()
  const runChecks = new Map<string, number>()
  const settingsRefreshedRuns = new Set<string>()
  // A: a final read starts at seq 0 to look for a run's reply, but turns older than the oldest
  // one on screen are never merged into the list (that put the whole chat on screen right after it opened and left
  // nothing for scrolling up to load). What such a read saw is kept here only as evidence of a stored reply.
  const offscreenReplies = new Set<string>()
  const stoppedRuns = new Set<string>()
  const stopSettles = new Map<string, string>()

  return {
    // The draft intent the composer shows while no chat is open (chatStart).
    shownDraftIntent: null,
    disposed: false,
    // Bumped on every scope / chat switch; a response for an older generation is dropped.
    scopeGen: 0,
    chatGen: 0,
    // the create intent of the open draft (one per Flow + draft): kept across its failed tries.
    createIntent: null,
    createOperation: 0,
    providersProject: null,
    providersDefaultId: null,
    // the project whose AI list is the one shown (null: none yet, or its read failed).
    providersShownProject: null,
    // settles once the open chat's first turn pages were read (or failed): the AI that last
    // answered in it is known then.
    openTurnsRead: Promise.resolve(),
    // the chat that was open when the scope went away (null): the same Flow coming back reopens
    // it instead of the newest chat (a Designer panel that blinks must not change the chat or its AI).
    parkedChat: null,
    providersRequest: 0,
    providersLoad: Promise.resolve(),
    noticeSeq: 0,
    chatsRequest: 0,
    unsubscribe: null,
    // Highest read seq already reported for the active chat; it belongs to that chat and is
    // reset with it (clearChat), so another chat's position never suppresses a report.
    reportedRead: 0,
    // The last seq of the open chat up to which every turn was read from the server; new turns are read after it. A sent
    // message joins the screen on its own and never moves it: turns of another window may sit just before that message.
    turnsReadSeq: 0,
    // Activity reads are numbered. An answer older than one already applied is dropped, and so
    // is every read started before a decision answered: it may still show the request pending.
    activityReads: 0,
    activityApplied: 0,
    activityStaleUpTo: 0,
    offscreenUnattributed: false,
    trackedRunId: null,
    historyRequest: 0,
    // the poll of the tracked run (pollRun). A signal sets `due` and calls `wake`, so the
    // poll's next tick reads now instead of after the rest of its RUN_POLL_MS wait (a signal during a tick makes the
    // next wait none). Exactly one per chat generation: clearChat wakes and drops it, and pollRun refuses a second
    // poll of the run it already polls.
    livePoll: null,
    // the recovery running for the open chat, with what was asked for while it runs.
    recovery: null,
    // a recovery asked for while the chat was opening or one of its messages was being sent.
    deferredRefresh: null,
    options, source, sleep, state, outbox, progress, traces, pendingDrafts, retryReceipts, ownerKey, scopedOwnerKey,
    submission, draftOwnerKey, visibleOwner, visiblePending, unsentOf, sendOwners, persistSend, storeSendPhase,
    settleStoredSend, forgetFailedSend, publishOutbox, publishProgress, chatProviders, unlistedChats, titleGuard,
    titleRevisions, manualTitlesPending, titleRevision, touchTitle, titleTerminal, terminalRuns, runChecks,
    settingsRefreshedRuns, offscreenReplies, stoppedRuns, stopSettles,
  }
}
