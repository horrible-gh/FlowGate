// Conversation session: renaming and creating chats, the draft and its held first message.
import { watch } from 'vue'
import { ConversationRequestError, type CreateChatOptions, newIdempotencyKey } from './api'
import { draftUserId } from './drafts'
import type { SessionChatCreateMembers, SessionContext } from './sessionContext'
import type { CreateChatContext, CreateChatResult, CreatedChat, FirstSendHold } from './sessionContract'
import { isNoResponse, isTerminalCreateFailure, messageOf, newCreateIntent, sameAudio, sameImageIds, sameTexts } from './sessionHelpers'
import { patchStoredSend, readStoredSends } from './sessionOutbox'
import type { PendingTurn } from './timeline'
import type { ChatAutoTitle, ChatSummary, ConversationScope } from './types'

export function createSessionChatCreate(ctx: SessionContext): SessionChatCreateMembers {
  const { activeChat, chatProviders, clearChat, draftOwnerKey, forgetFailedSend, loadDraftProvider,
    manualTitlesPending, notify, notifyIfCurrent, outbox, pendingDrafts, persistSend, publishOutbox,
    reloadChats, scopedOwnerKey, selectChat, sendOwners, settleStoredSend, source, state, storeSendPhase, touchTitle,
    unlistedChats, visiblePending } = ctx

  async function renameActiveChat(title: string): Promise<boolean> {
    const chat = activeChat.value
    const next = title.trim()
    if (!chat || !next || (next === chat.title && chat.autoTitle?.state !== 'owed') || state.renaming) return false
    state.renaming = true
    const chatId = chat.id
    const gen = ctx.chatGen
    const scope = ctx.scopeGen
    const userId = draftUserId()
    touchTitle(chatId) // A manual intent invalidates an already pending automatic response.
    manualTitlesPending.add(chatId)
    try {
      const saved = await source.renameChat(chatId, next)
      if (ctx.disposed || scope !== ctx.scopeGen || userId !== draftUserId()) return false
      setChatTitle(chatId, saved.title, { state: 'manual', provisionalTitle: chat.autoTitle?.provisionalTitle ?? chat.title })
      return true
    } catch (error) {
      notifyIfCurrent(gen, 'danger', 'rename_failed', messageOf(error))
      return false
    } finally {
      manualTitlesPending.delete(chatId)
      if (!ctx.disposed && scope === ctx.scopeGen && userId === draftUserId()) state.renaming = false
    }
  }

  /**
   * a standalone CH. Nothing is added before the server answers; on success the
   * list is read again and the new chat opens. A failure keeps the open chat, says why, and
   * never retries on its own — the button stays for another try.
   */
  async function createChat(title: string, options?: CreateChatOptions): Promise<boolean>
  async function createChat(title: string, options: CreateChatOptions | undefined, context: CreateChatContext): Promise<CreateChatResult>
  async function createChat(title: string, options?: CreateChatOptions, context?: CreateChatContext): Promise<boolean | CreateChatResult> {
    const scope = state.scope ? { ...state.scope } : null
    let createdId: string | null = null
    let intent: string | null = null
    const finish = (status: 'cancelled' | 'failed'): false | CreateChatResult => context
      ? { status, chatId: createdId, scope, draftIntentId: context.draftIntentId, createIntentId: intent }
      : false
    const next = title.trim()
    if (!scope || !next || state.creatingChat) {
      failHeldSend(context?.heldSendId, false)
      return finish('failed')
    }
    state.creatingChat = true
    const gen = ctx.scopeGen
    const draftGen = ctx.chatGen
    // the AI of the draft, taken now — not when the create answers, by which time the
    // screen may show another chat (and that chat's AI).
    const draftPick = context?.providerId ?? state.selectedProviderId
    // An AI the user picked in the draft was stored as the Flow's pick when it was picked (selectProvider). Otherwise the
    // draft is on the Flow's stored AI (or my default AI when the Flow has none). A send stores nothing either way: the
    // Flow's AI is never overwritten by a send.
    const pickedInDraft = state.providerOrigin === 'user_pick'
    // a try of the same draft re-sends its intent; the server answers the chat an earlier try
    // made (its answer lost, the chat committed late) instead of making another one. a held
    // first message names its own intent (one restored after F5 keeps the intent of the page that sent it).
    if (!ctx.createIntent || ctx.createIntent.scopeGen !== gen || ctx.createIntent.chatGen !== draftGen ||
      (context?.createIntentId && ctx.createIntent.key !== context.createIntentId)) {
      ctx.createIntent = { key: context?.createIntentId ?? newCreateIntent(), scopeGen: gen, chatGen: draftGen }
    }
    intent = ctx.createIntent.key
    const currentScope = () => !ctx.disposed && gen === ctx.scopeGen && state.scope?.projectId === scope.projectId && state.scope?.groupId === scope.groupId
    const currentDraft = () => currentScope() && draftGen === ctx.chatGen && (!context || context.isCurrent())
    const operation = ++ctx.createOperation
    // Release only the departing owner's progress flag at the switch itself. An old
    // continuation must not clear a new owner's in-flight creation when it completes.
    const stopCreatingWatch = watch(
      () => currentScope() && (context ? context.isCurrent() : (draftGen === ctx.chatGen || state.activeChatId === createdId)),
      (current) => { if (!current && operation === ctx.createOperation) state.creatingChat = false },
      { flush: 'sync' },
    )
    try {
      let created: ChatSummary
      try {
        context?.trace?.mark('create_start')
        created = await source.createChat(scope, next, { ...(options?.autoTitle ? { autoTitle: true } : {}), clientRequestId: intent })
        context?.trace?.mark('create_end', { docId: created.id, result: 'ok' })
      } catch (error) {
        context?.trace?.mark('create_end', { result: 'error' })
        // Only the Flow and the draft the create was for show its failure.
        if (!ctx.disposed && gen === ctx.scopeGen && draftGen === ctx.chatGen) notifyCreateFailed(error)
        // without an answer the server may still have made the chat (on stg it did, minutes
        // later): the Flow's list is read again so that chat shows instead of the next try making another one.
        if (!ctx.disposed && gen === ctx.scopeGen && isNoResponse(error)) void reloadChats()
        failHeldSend(context?.heldSendId, isTerminalCreateFailure(error))
        return finish('failed')
      }
      if (options?.autoTitle && created.autoTitle === undefined) {
        created = { ...created, autoTitle: { state: 'owed', provisionalTitle: next } }
      }
      createdId = created.id
      if (ctx.createIntent?.key === intent) ctx.createIntent = null
      // the held first message belongs to this chat from now on — also when the screen moved on.
      if (context?.heldSendId) handOverFirstSend(context.heldSendId, scope, created.id)
      // A closed session leaves the kept message and its draft as they were: the next one asks for this chat again.
      if (!ctx.disposed) context?.onMade?.()
      // the AI the user picked in the draft is the new chat's pick (already stored as its Flow's AI when picked).
      // set before anything else is checked — also when the screen left the draft while the chat was being made.
      if (pickedInDraft && draftPick && source.saveChatDocSettings && !ctx.disposed) {
        chatProviders.set(scopedOwnerKey(scope, created.id), { providerId: draftPick, origin: 'user_pick' })
      }
      if (!currentDraft()) return finish('cancelled')
      // A list read that failed (or does not show it yet) still gets the chat the server made.
      if (!state.chats.some((c) => c.id === created.id)) {
        unlistedChats.set(created.id, created)
        state.chats = [created, ...state.chats]
      }
      const result: CreatedChat = { status: 'created', chatId: created.id, scope, draftIntentId: context?.draftIntentId ?? null, createIntentId: intent }
      context?.onCreated(result)
      context?.onLoading?.()
      const selection = selectChat(created.id, context?.trace)
      const selectedGen = ctx.chatGen
      await selection
      if (!currentScope() || selectedGen !== ctx.chatGen || state.activeChatId !== created.id || (context && !context.isCurrent())) return finish('cancelled')
      if (state.turnsStatus === 'error') {
        // Nothing was posted (the head is unknown): the bubble shows failed; its retry / a resubmission reuses its key.
        failHeldSend(context?.heldSendId, false)
        return finish('failed')
      }
      // Standalone creation still refreshes; a first send refreshes only after POST starts.
      if (!context) void reloadChats()
      return context ? result : true
    } finally {
      stopCreatingWatch()
      if (operation === ctx.createOperation && currentScope() && (!context || context.isCurrent())) state.creatingChat = false
    }
  }

  // a new chat is a draft until its first send (chatStart.ts creates it then).
  function startDraft(): void {
    ctx.chatGen += 1
    state.notice = null
    clearChat()
    const left = state.activeChatId
    state.activeChatId = null
    state.pending = visiblePending()
    // The mode shown may be the one the AI call of the chat left has.
    if (left) void ctx.refreshSourceMode()
    // a new chat starts on its Flow's AI (my default AI when the Flow has none still offered); while the Flow's AI is
    // not known yet the draft waits for it instead of sending on my default AI.
    void loadDraftProvider()
  }

  function showDraft(intentId: string | null): void {
    ctx.shownDraftIntent = intentId
    if (state.activeChatId === null) state.pending = visiblePending()
  }

  function holdFirstSend(hold: FirstSendHold): { localId: string; createIntentId: string } | null {
    const scope = state.scope ? { ...state.scope } : null
    const body = hold.body.trim()
    if (ctx.disposed || !scope || (!body && !hold.images?.length && !hold.texts?.length) || !hold.intentId) return null
    const key = draftOwnerKey(scope, draftUserId(), hold.intentId)
    const all = outbox.get(key) ?? []
    // A try of the same text in this draft (after a failure, or restored after F5) is that message again — with the
    // same images. Same text with other images (one taken out, one swapped in) is a new message: the failed bubble of
    // the old attempt is dropped, not sent again with the old images. So is one whose create intent made a chat since:
    // sent as that message, this one would go into that chat. Without text only the images tell messages apart: other
    // images are another message, and the failed one stays with its retry. Text files count like the images.
    const sameFiles = (p: PendingTurn) => sameImageIds(p.images, hold.images) && sameTexts(p.texts, hold.texts) && sameAudio(p.audio, hold.audio)
    const same = hold.retryOf ? all.find((p) => p.localId === hold.retryOf)
      : all.find((p) => p.body === body && sameFiles(p) && !hold.spentIntents?.includes(p.createIntentId ?? ''))
    const stale = all.filter((p) => p.body === body && p !== same && p.failed && (body !== '' || sameFiles(p)))
    for (const old of stale) forgetFailedSend(old.localId)
    const list = stale.length ? all.filter((p) => !stale.includes(p)) : all
    const item: PendingTurn = same
      ? { ...same, failed: false, failure: null, ...(hold.snapshot ? { draftStamp: hold.snapshot.draftStamp ?? null, quickPresses: hold.snapshot.quickPresses } : {}) }
      : { localId: '', idempotencyKey: '', body, basedOnSeq: 0, createdAt: new Date().toISOString(), failed: false,
          providerId: hold.providerId, ...(hold.providerOrigin ? { providerOrigin: hold.providerOrigin } : {}),
          sendAction: hold.sendAction, createIntentId: hold.createIntentId,
          ...(hold.images?.length ? { images: [...hold.images] } : {}), ...(hold.texts?.length ? { texts: [...hold.texts] } : {}), ...(hold.audio ? { audio: hold.audio } : {}),
          ...(hold.snapshot?.draftStamp ? { draftStamp: hold.snapshot.draftStamp } : {}),
          ...(hold.snapshot?.quickPresses ? { quickPresses: hold.snapshot.quickPresses } : {}) }
    if (!same) item.localId = item.idempotencyKey = newIdempotencyKey()
    // Its chat may be made and not opened: the message then waits there with what the input sent. Tried again from its
    // bubble it has left the input for good.
    if (hold.snapshot) pendingDrafts.set(item.localId, { ...hold.snapshot, owner: { ...hold.snapshot.owner } })
    else pendingDrafts.delete(item.localId)
    publishOutbox(key, same ? list.map((p) => p.localId === same.localId ? item : p) : [...list, item])
    persistSend(item, scope, null, hold.intentId, 'creating')
    return { localId: item.localId, createIntentId: item.createIntentId ?? hold.createIntentId }
  }

  /**
   * Moves the held first message to the chat its create made (same item, same key). The other failed messages of that
   * draft go with it: the draft is left for the chat, so there each of them still shows with its own retry.
   */
  function handOverFirstSend(localId: string, scope: ConversationScope, chatId: string): void {
    const owner = sendOwners.get(localId)
    if (!owner || owner.chatId !== null || !owner.intentId) return
    const from = draftOwnerKey(scope, owner.userId, owner.intentId)
    const held = outbox.get(from) ?? []
    if (!held.some((p) => p.localId === localId)) return
    const moved = held.filter((p) => p.localId === localId || p.failed)
    publishOutbox(from, held.filter((p) => !moved.includes(p)))
    const to = JSON.stringify([owner.userId, scope.projectId, scope.groupId, chatId])
    publishOutbox(to, [...(outbox.get(to) ?? []).filter((p) => !moved.some((m) => m.localId === p.localId)), ...moved])
    owner.chatId = chatId
    if (ctx.disposed || owner.userId !== draftUserId()) return
    // The chat exists now: from here on an F5 sends the message to it (same key) instead of asking for a new chat.
    patchStoredSend(owner.userId, owner.projectId, localId, { chatId, phase: 'loading' })
    // The others stay failed, now in that chat. One dropped from storage because its chat was refused for good is kept
    // again: that refusal was about the chat, and the message itself was never sent.
    for (const other of moved) if (other.localId !== localId) persistSend(other, scope, chatId, owner.intentId, 'failed')
  }

  /** The held first message could not be sent (its chat not made, or not opened): a failed bubble with its retry. */
  function failHeldSend(localId: string | undefined, terminal: boolean): void {
    if (!localId) return
    for (const [key, list] of [...outbox]) {
      if (list.some((p) => p.localId === localId && !p.failed)) {
        publishOutbox(key, list.map((p) => p.localId === localId ? { ...p, failed: true, failure: null } : p))
      }
    }
    if (terminal) settleStoredSend(localId)
    else storeSendPhase(localId, 'failed')
  }

  function heldDraftIntent(): string | null {
    const scope = state.scope
    if (!scope) return null
    const waiting = readStoredSends(draftUserId(), scope.projectId)
      .filter((e) => e.groupId === scope.groupId && e.chatId === null && !!e.intentId && !sendOwners.has(e.localId))
      .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt))
    return waiting[0]?.intentId ?? null
  }

  function setChatTitle(chatId: string, title: string, marker?: ChatAutoTitle): void {
    if (ctx.disposed) return
    touchTitle(chatId)
    const update = (chat: ChatSummary): ChatSummary => ({ ...chat, title,
      autoTitle: marker ?? { state: 'done', provisionalTitle: chat.autoTitle?.provisionalTitle ?? chat.title } })
    const unlisted = unlistedChats.get(chatId)
    if (unlisted) unlistedChats.set(chatId, update(unlisted))
    state.chats = state.chats.map((chat) => chat.id === chatId ? update(chat) : chat)
  }

  function notifyCreateFailed(error: unknown): void {
    const status = error instanceof ConversationRequestError ? error.status : null
    const code = error instanceof ConversationRequestError ? error.code : null
    // 403 and a disposed group are the readOnly meaning: nothing to try again.
    if (status === 403) notify('warning', 'create_forbidden')
    else if (code === 'conversation_group_disposed') notify('warning', 'create_group_disposed')
    else notify('danger', 'create_failed', messageOf(error))
  }

  // ── Send ───────────────────────────────────────────────────────────────────────────
  /** True while the chat opened as generation `gen` is still the one on screen. */
  function isCurrentChat(chatId: string, gen: number): boolean {
    return !ctx.disposed && gen === ctx.chatGen && chatId === state.activeChatId
  }

  return {
    renameActiveChat, createChat, startDraft, showDraft, holdFirstSend, heldDraftIntent, setChatTitle, isCurrentChat,
  }
}
