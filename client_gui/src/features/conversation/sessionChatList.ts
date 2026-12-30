// Conversation session: the chat list, the scope switch, the outbox restore and opening a chat.
import type { ConversationSource } from './conversationSource'
import { draftUserId } from './drafts'
import { storedTexts } from './messageTexts'
import type { SessionChatListMembers, SessionContext } from './sessionContext'
import { ACTIVE_RUN_ADOPT_ATTEMPTS, CATCHUP_MAX_ROUNDS, type LoadStatus, PREPEND_PAGE_SIZE, TURN_PAGE_SIZE } from './sessionContract'
import { messageOf } from './sessionHelpers'
import { readStoredSends } from './sessionOutbox'
import { createSubmissionTrace, type SubmissionTrace } from './submissionTrace'
import { type PendingTurn, upsertActivity } from './timeline'
import type { ConversationScope } from './types'

export function createSessionChatList(ctx: SessionContext): SessionChatListMembers {
  const { applyPage, clearChat, draftOwnerKey, loadChatDocSettings, loadProviders, noteTurnsRead,
    loadSettings, manualTitlesPending, oldestSeq, outbox, ownerKey, progress, publishOutbox, restoreLocalChatErrors,
    scopedOwnerKey, sendOwners, settleFollowUpOnOpen, source, state, storeSendPhase, titleGuard, titleRevision,
    titleRevisions, titleTerminal, touchTitle, unlistedChats, visibleOwner, visiblePending } = ctx

  let pendingChatRecovery = false
  // 0060: the Flow's chat list failed while the Flow was opening, so its newest chat (or the one to resume) was never
  // opened. The first list read that succeeds later — by itself, on a signal or on [다시 시도] — opens it then.
  let openAfterList: { gen: number; resumeChatId: string | null; restoredDraft: boolean } | null = null

  async function reloadChats(trace?: SubmissionTrace): Promise<void> {
    const scope = state.scope
    if (!scope) return
    const gen = ctx.scopeGen
    const request = ++ctx.chatsRequest
    const revisions = new Map(titleRevisions)
    const userId = draftUserId()
    pendingChatRecovery = false
    state.chatsStatus = 'loading'
    state.chatsError = null
    try {
      trace?.mark('list_start')
      const chats = await source.listChats(scope)
      trace?.mark('list_end', { result: 'ok' })
      if (ctx.disposed || gen !== ctx.scopeGen || request !== ctx.chatsRequest || userId !== draftUserId()) return
      const merged = chats.map((chat) => {
        const current = state.chats.find((item) => item.id === chat.id)
        if (current && (manualTitlesPending.has(chat.id) || (revisions.get(chat.id) ?? 0) !== titleRevision(chat.id) ||
          (titleTerminal(current) && !titleTerminal(chat)))) return current
        // Creation/rename responses do not all carry meta. Keep only previously known data.
        const next = current && chat.autoTitle === undefined ? { ...chat, autoTitle: current.autoTitle } : chat
        if (current && (current.title !== next.title || (next.autoTitle?.state === 'manual' && current.autoTitle?.state !== 'manual'))) touchTitle(chat.id)
        return next
      })
      for (const chat of merged) unlistedChats.delete(chat.id)
      state.chats = [...unlistedChats.values(), ...merged]
      titleGuard.listRevision++
      state.chatsStatus = 'ready'
      pendingChatRecovery = false
      const reopen = openAfterList
      if (reopen && reopen.gen === gen) {
        openAfterList = null
        // Nothing the user started meanwhile is replaced: an open chat, a chat being made, a message held for a draft.
        if (state.activeChatId === null && !state.creatingChat && state.pending.length === 0) {
          const first = (reopen.resumeChatId !== null ? state.chats.find((c) => c.id === reopen.resumeChatId) : undefined) ?? state.chats[0]
          if (first && !reopen.restoredDraft) void selectChat(first.id)
        }
      }
    } catch (error) {
      trace?.mark('list_end', { result: 'error' })
      if (ctx.disposed || gen !== ctx.scopeGen || request !== ctx.chatsRequest || userId !== draftUserId()) return
      state.chatsStatus = 'error'
      state.chatsError = messageOf(error)
      if (pendingChatRecovery) {
        pendingChatRecovery = false
        await reloadChats()
      }
    }
  }

  function recoverChatList(): Promise<void> {
    if (ctx.disposed || !state.scope) return Promise.resolve()
    if (state.chatsStatus === 'loading') {
      pendingChatRecovery = true
      return Promise.resolve()
    }
    if (state.chatsStatus !== 'error') return Promise.resolve()
    return reloadChats()
  }

  async function setScope(scope: ConversationScope | null): Promise<void> {
    const same = scope && state.scope && scope.projectId === state.scope.projectId && scope.groupId === state.scope.groupId
    if (same || (!scope && !state.scope)) return
    // the scope going away (null) parks the chat open in it; only the same Flow coming right
    // back (for the same user) reopens it. Moving to another Flow forgets it.
    const leaving = state.scope && state.activeChatId !== null
      ? { userId: draftUserId(), projectId: state.scope.projectId, groupId: state.scope.groupId, chatId: state.activeChatId }
      : null
    const parked = ctx.parkedChat
    ctx.parkedChat = scope ? null : leaving
    const resumeChatId = scope && parked && parked.userId === draftUserId() && parked.projectId === scope.projectId &&
      parked.groupId === scope.groupId ? parked.chatId : null
    ctx.scopeGen += 1
    ctx.chatGen += 1
    unlistedChats.clear()
    state.renaming = false
    state.scope = scope ? { ...scope } : null
    state.chats = []
    state.chatsStatus = 'idle'
    state.chatsError = null
    state.activeChatId = null
    state.notice = null
    clearChat()
    state.chatProviderStatus = 'ready'
    state.chatProviderError = null
    state.settings = { ...state.settings, sourceAccessMode: 'read_only', sourceAccessNextMode: undefined, sourceAccessScope: null }
    state.savingSettings = false
    state.pendingSourceMode = scope ? 'read_only' : null
    void loadSettings(scope)
    if (!scope) return
    // what an earlier page left unconfirmed in this Flow comes back now (and is sent again).
    const restoredDraft = restoreStoredSends(scope)
    state.pending = visiblePending()
    void loadProviders(scope.projectId)
    const gen = ctx.scopeGen
    openAfterList = null
    await reloadChats()
    if (ctx.disposed || gen !== ctx.scopeGen) return
    // reloadChats set the status; TypeScript still holds the 'idle' assigned above.
    if ((state.chatsStatus as LoadStatus) === 'error') {
      openAfterList = { gen, resumeChatId, restoredDraft: restoredDraft && state.pending.some((p) => p.failed) }
      // Meanwhile the Flow shows its draft, on the Flow's AI.
      if (state.activeChatId === null) void ctx.loadDraftProvider()
      return
    }
    // The newest conversation of the Flow opens first — unless an earlier page (F5, a closed
    // panel) left the first message of the draft shown unconfirmed: that draft stays open with the message and its
    // retry, so it is not hidden behind another chat. Within one session the Flow opens as before.
    // the same Flow back after a blink (scope null) reopens the chat that was open, on its AI.
    const first = (resumeChatId !== null ? state.chats.find((c) => c.id === resumeChatId) : undefined) ?? state.chats[0]
    if (first && !(restoredDraft && state.activeChatId === null && state.pending.some((p) => p.failed))) await selectChat(first.id)
    // No chat opened (none yet, or a held first message keeps its draft): the draft starts on the Flow's AI.
    else if (state.activeChatId === null) void ctx.loadDraftProvider()
  }

  /**
   * the unconfirmed sends this browser kept for the scope's Flow (this user's only) that this
   * session does not already own. A chat's message still on its way is sent again (same key, its own AI and action);
   * one that had failed shows failed with its retry; a first message whose chat was never confirmed made shows failed
   * in its draft — no chat is created by a reload. True when such a first message is restored into the draft shown.
   */
  function restoreStoredSends(scope: ConversationScope): boolean {
    const userId = draftUserId()
    const gen = ctx.chatGen
    let restoredDraft = false
    for (const entry of readStoredSends(userId, scope.projectId)) {
      if (entry.groupId !== scope.groupId || sendOwners.has(entry.localId)) continue
      const resend = entry.chatId !== null && entry.phase !== 'failed'
      const item: PendingTurn = {
        localId: entry.localId, idempotencyKey: entry.idempotencyKey, body: entry.body, basedOnSeq: entry.basedOnSeq,
        createdAt: entry.createdAt, failed: !resend, failure: null, providerId: entry.providerId,
        ...(entry.sendAction ? { sendAction: entry.sendAction } : {}),
        ...(entry.createIntentId ? { createIntentId: entry.createIntentId } : {}),
        ...(Array.isArray(entry.images) && entry.images.length ? { images: entry.images.filter((id) => typeof id === 'string') } : {}),
        ...(storedTexts(entry.texts).length ? { texts: storedTexts(entry.texts) } : {}),
        ...(typeof entry.audio === 'string' && entry.audio ? { audio: entry.audio } : {}),
        ...(typeof entry.draftStamp === 'string' && entry.draftStamp ? { draftStamp: entry.draftStamp } : {}),
      }
      const key = entry.chatId !== null ? scopedOwnerKey(scope, entry.chatId) : draftOwnerKey(scope, userId, entry.intentId!)
      if ((outbox.get(key) ?? []).some((p) => p.localId === item.localId)) continue
      sendOwners.set(item.localId, { userId, projectId: scope.projectId, groupId: scope.groupId, chatId: entry.chatId,
        intentId: entry.intentId, createIntentId: entry.createIntentId })
      publishOutbox(key, [...(outbox.get(key) ?? []), item])
      if (entry.chatId === null && visibleOwner(key)) restoredDraft = true
      if (!resend) {
        if (entry.phase !== 'failed') storeSendPhase(item.localId, 'failed')
        continue
      }
      void ctx.finishSend(entry.chatId!, gen, key, item, createSubmissionTrace())
    }
    return restoredDraft
  }

  async function readTurns(chatId: string, query: Parameters<ConversationSource['fetchTurns']>[1], trace: SubmissionTrace | undefined, stage: 'history' | 'catchup' | 'older') {
    trace?.mark(`${stage}_start`, { docId: chatId })
    try {
      const page = await source.fetchTurns(chatId, query)
      trace?.mark(`${stage}_end`, { docId: chatId, result: 'ok' })
      return page
    } catch (error) {
      trace?.mark(`${stage}_end`, { docId: chatId, result: 'error' })
      throw error
    }
  }

  // ── Active chat ────────────────────────────────────────────────────────────────────
  async function selectChat(chatId: string, trace?: SubmissionTrace): Promise<void> {
    if (chatId === state.activeChatId && state.turnsStatus !== 'error') {
      if (state.turnsStatus === 'ready') await ctx.catchUp()
      return
    }
    // Another chat is not the one a shown notice was about (a reload of the same chat keeps it).
    if (chatId !== state.activeChatId) state.notice = null
    ctx.chatGen += 1
    const gen = ctx.chatGen
    clearChat()
    state.activeChatId = chatId
    restoreLocalChatErrors(chatId)
    state.pending = outbox.get(ownerKey(chatId)) ?? []
    state.sending = progress.get(ownerKey(chatId))?.phase === 'sending'
    state.turnsStatus = 'loading'
    // this chat's AI is its Flow's AI, read from the server: the chat waits for it ('loading': sending waits) instead
    // of sending meanwhile on the previous chat's AI, my default AI or a pick cached for this chat earlier (the Flow's
    // AI may have been changed since in another chat of the Flow).
    let turnsRead: () => void = () => undefined
    ctx.openTurnsRead = new Promise<void>((resolve) => { turnsRead = resolve })
    state.chatProviderError = null
    if (source.fetchChatDocSettings) {
      state.chatProviderStatus = 'loading'
      void loadChatDocSettings(chatId, gen)
    } else state.chatProviderStatus = 'ready'
    try {
      // No cursor: the server resumes from the position it remembers.
      const first = await readTurns(chatId, { includeHead: true, limit: TURN_PAGE_SIZE }, trace, 'history')
      if (ctx.disposed || gen !== ctx.chatGen) return
      applyPage(first, true)
      noteTurnsRead(first, null)
      let cursor = first.nextAfterSeq
      for (let round = 0; cursor != null && round < CATCHUP_MAX_ROUNDS; round++) {
        const page = await readTurns(chatId, { afterSeq: cursor, limit: TURN_PAGE_SIZE }, trace, 'catchup')
        if (ctx.disposed || gen !== ctx.chatGen) return
        applyPage(page)
        noteTurnsRead(page, cursor)
        cursor = page.nextAfterSeq
      }
      state.hasMoreBefore = oldestSeq() > 1
      while (state.hasMoreBefore && state.turns.length < PREPEND_PAGE_SIZE) {
        const before = oldestSeq()
        await ctx.loadOlder(trace)
        if (ctx.disposed || gen !== ctx.chatGen || oldestSeq() >= before) break
      }
      if (ctx.disposed || gen !== ctx.chatGen) return
      state.turnsStatus = 'ready'
    } catch (error) {
      if (ctx.disposed || gen !== ctx.chatGen) return
      state.turnsStatus = 'error'
      state.turnsError = messageOf(error)
      return
    } finally {
      turnsRead()
    }
    const history = openActivities(chatId, gen).then(() => ctx.restoreRuns(chatId, gen))
    const adopted = ctx.adoptActiveRun(chatId, gen, ACTIVE_RUN_ADOPT_ATTEMPTS)
    // 0067 #46: messages still waiting from before (F5, another chat, another tab) are judged once the chat's run
    // history and its active run are known.
    void settleFollowUpOnOpen(chatId, gen, Promise.allSettled([history, adopted]))
    // A signal that came while the chat was opening (after its pages were read, possibly) is served now.
    ctx.flushDeferredRefresh()
  }

  async function openActivities(chatId: string, gen: number): Promise<void> {
    await ctx.loadActivities(chatId, gen)
    if (ctx.disposed || gen !== ctx.chatGen || !source.supportsActivities || !source.subscribeActivities) return
    ctx.unsubscribe = source.subscribeActivities(chatId, (activity) => {
      if (!ctx.disposed && gen === ctx.chatGen) state.activities = upsertActivity(state.activities, activity)
    })
  }

  return {
    reloadChats, recoverChatList, setScope, readTurns, selectChat,
  }
}
