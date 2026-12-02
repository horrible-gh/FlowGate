// Conversation session: the AI list, the per-chat AI pick and the chat settings.
import { subscribeAiProvidersChanged } from '@shared/aiProvidersChanged'
import { ConversationRequestError } from './api'
import { draftUserId } from './drafts'
import type { ChatPick, SessionContext, SessionProvidersMembers } from './sessionContext'
import { messageOf } from './sessionHelpers'
import type { ChatSettings, ConversationScope } from './types'

export function createSessionProviders(ctx: SessionContext): SessionProvidersMembers {
  const { chatProviders, notify, ownerKey, providerName, source, state } = ctx

  // ── Scope / chat list ──────────────────────────────────────────────────────────────
  function loadProviders(projectId: string): Promise<void> {
    if (ctx.providersProject === projectId && state.providersStatus !== 'error') return ctx.providersLoad
    ctx.providersProject = projectId
    state.providersStatus = 'loading'
    ctx.providersLoad = fetchProviders(projectId)
    return ctx.providersLoad
  }

  const stopProviderChanges = subscribeAiProvidersChanged(() => {
    if (ctx.disposed) return
    const projectId = state.scope?.projectId ?? ctx.providersProject
    ctx.providersProject = null
    if (projectId) void loadProviders(projectId)
  })

  function providersLoaded(): Promise<void> {
    return ctx.providersLoad
  }

  // ── Per-chat AI pick and context checkpoint ──────────────────
  /** My default AI when this scope offers it, else the first offered AI. */
  function defaultProviderId(): string {
    const id = ctx.providersDefaultId
    return id && state.providers.some((p) => p.id === id) ? id : state.providers[0]?.id ?? ''
  }

  const offeredProvider = (id: string | null | undefined): id is string => !!id && state.providers.some((p) => p.id === id)

  /** the AI that wrote the newest AI turn of the open chat (`provider:<id>`), if any. */
  function lastAnsweredProvider(): { providerId: string; name: string | null } | null {
    for (let i = state.turns.length - 1; i >= 0; i--) {
      const turn = state.turns[i]
      const key = turn.speaker === 'ai' ? turn.participantKey ?? '' : ''
      if (key.startsWith('provider:') && key.length > 'provider:'.length) {
        return { providerId: key.slice('provider:'.length), name: turn.displayName ?? null }
      }
    }
    return null
  }

  /**
   * Shows the chat's AI and returns it (null while the AI list is not ready). Its own pick when that is still offered;
   * else — the earlier change — the AI that last answered in it (`answered`) when still offered; else my default AI.
   * Falling back to my default because the chat's AI (its pick or the AI that answered last) can no longer be used is
   * said on screen (`chat_ai_fallback`, naming that AI): the AI never changes silently.
   */
  function applyChatProvider(pick: ChatPick | null, answered: { providerId: string; name: string | null } | null = null): ChatPick | null {
    if (state.providersStatus !== 'ready') return null
    let shown: ChatPick
    let lost: string | null = null
    if (pick && offeredProvider(pick.providerId)) shown = pick
    else if (!pick && answered && offeredProvider(answered.providerId)) shown = { providerId: answered.providerId, origin: 'last_answered' }
    else {
      shown = { providerId: defaultProviderId(), origin: 'default_fallback' }
      const gone = pick ? { providerId: pick.providerId, name: null } : answered
      if (gone && gone.providerId !== shown.providerId) lost = gone.name ?? providerName(gone.providerId) ?? gone.providerId
    }
    state.selectedProviderId = shown.providerId
    state.providerOrigin = shown.origin
    if (lost) notify('warning', 'chat_ai_fallback', lost)
    return shown
  }

  function persistChatProvider(chatId: string, providerId: string): void {
    if (!source.saveChatDocSettings) return
    source.saveChatDocSettings(chatId, { provider_id: providerId }).catch((error) => {
      if (!ctx.disposed && state.activeChatId === chatId) notify('warning', 'chat_ai_save_failed', messageOf(error))
    })
  }

  /**
   * reads the chat's stored AI pick and context checkpoint.
   * a chat this screen has no pick for waits here ('loading': sending waits) until the stored
   * pick is read; with none stored, the AI that last answered in the chat is taken (its turns are read for that). A
   * failed read leaves the chat 'error' — sending waits and the composer offers another try — instead of carrying on
   * with my default AI unnoticed. A chat that has this screen's pick keeps sending on it while the read is out.
   */
  async function loadChatDocSettings(chatId: string, gen: number): Promise<void> {
    const key = ownerKey(chatId)
    const before = chatProviders.get(key)
    if (!source.fetchChatDocSettings) return
    try {
      // A server without per-chat settings (404: no such route) stores nothing: the chat has no stored pick.
      const read = source.fetchChatDocSettings(chatId).catch((error: unknown) => {
        if (error instanceof ConversationRequestError && error.status === 404) return null
        throw error
      })
      const [stored] = await Promise.all([read, ctx.providersLoad])
      if (!ctx.isCurrentChat(chatId, gen)) return
      const settings = stored ?? { providerId: null, checkpointSeq: state.checkpointSeq, checkpointKind: state.checkpointKind }
      state.settings.timeoutSeconds = settings.timeoutSeconds ?? null
      state.settings.commandTimeoutSeconds = settings.commandTimeoutSeconds ?? null
      state.settings.cardFollowupLimit = settings.cardFollowupLimit ?? null
      state.checkpointSeq = settings.checkpointSeq
      state.checkpointKind = settings.checkpointKind
      // A pick made on this screen while the read was out wins: it is the newer one (and is being saved).
      if (chatProviders.get(key) !== before) return
      let answered: { providerId: string; name: string | null } | null = null
      if (!settings.providerId && !before) {
        await ctx.openTurnsRead
        if (!ctx.isCurrentChat(chatId, gen) || chatProviders.get(key) !== before) return
        answered = lastAnsweredProvider()
      }
      const pick: ChatPick | null = settings.providerId
        ? (before?.providerId === settings.providerId ? before : { providerId: settings.providerId, origin: 'stored' })
        : before ?? null
      const shown = applyChatProvider(pick, answered)
      if (shown) chatProviders.set(key, shown)
      state.chatProviderStatus = 'ready'
      state.chatProviderError = null
    } catch (error) {
      if (!ctx.isCurrentChat(chatId, gen) || chatProviders.get(key) !== before) return
      // This screen's own pick of the chat stays usable; without one, nothing is sent until the AI is known.
      if (before) return
      state.chatProviderStatus = 'error'
      state.chatProviderError = messageOf(error)
    }
  }

  function retryChatProvider(): void {
    const chatId = state.activeChatId
    if (ctx.disposed || !chatId || state.chatProviderStatus !== 'error') return
    state.chatProviderStatus = 'loading'
    state.chatProviderError = null
    void loadChatDocSettings(chatId, ctx.chatGen)
  }

  async function fetchProviders(projectId: string): Promise<void> {
    const request = ++ctx.providersRequest
    const userId = draftUserId()
    try {
      const list = await source.listProviders(projectId)
      if (ctx.disposed || ctx.providersProject !== projectId || request !== ctx.providersRequest || userId !== draftUserId()) return
      const before = state.selectedProviderId
      const beforeName = providerName(before)
      // Only a list read again for the same project can take the shown AI away; another project's chats pick their own.
      const relisted = ctx.providersShownProject === projectId
      state.providers = list.providers
      ctx.providersDefaultId = list.defaultProviderId
      state.defaultProviderId = list.defaultProviderId
      const keep = list.providers.some((p) => p.id === state.selectedProviderId)
      state.selectedProviderId = keep
        ? state.selectedProviderId
        : list.defaultProviderId && list.providers.some((p) => p.id === list.defaultProviderId)
          ? list.defaultProviderId
          : list.providers[0]?.id ?? ''
      if (!keep) state.providerOrigin = 'default_fallback'
      state.providersStatus = 'ready'
      ctx.providersShownProject = projectId
      // a list read again that no longer offers the AI shown changes it — said on screen.
      if (!keep && relisted && before && before !== state.selectedProviderId) notify('warning', 'chat_ai_fallback', beforeName ?? before)
    } catch {
      if (ctx.disposed || ctx.providersProject !== projectId || request !== ctx.providersRequest || userId !== draftUserId()) return
      state.providers = []
      state.selectedProviderId = ''
      state.providersStatus = 'error'
      ctx.providersShownProject = null
    }
  }
  function sameScope(left: ConversationScope | null, right: ConversationScope | null): boolean {
    return left === null ? right === null : !!right && left.projectId === right.projectId && left.groupId === right.groupId
  }

  function settingsCurrent(gen: number, scope: ConversationScope | null): boolean {
    return !ctx.disposed && gen === ctx.scopeGen && sameScope(scope, state.scope)
  }

  function applySettings(settings: ChatSettings, scope: ConversationScope | null): boolean {
    if (!sameScope(settings.sourceAccessScope, scope)) return false
    state.settings = {
      ...settings,
      timeoutSeconds: settings.timeoutSeconds === undefined ? state.settings.timeoutSeconds : settings.timeoutSeconds,
      commandTimeoutSeconds: settings.commandTimeoutSeconds === undefined ? state.settings.commandTimeoutSeconds : settings.commandTimeoutSeconds,
      cardFollowupLimit: settings.cardFollowupLimit === undefined ? state.settings.cardFollowupLimit : settings.cardFollowupLimit,
      sourceAccessMode: scope ? settings.sourceAccessMode : 'read_only' }
    return true
  }

  async function loadSettings(requestScope: ConversationScope | null, current: () => boolean = () => true): Promise<void> {
    const gen = ctx.scopeGen
    const scope = requestScope ? { ...requestScope } : null
    if (!settingsCurrent(gen, scope) || !current()) return
    const request = ++ctx.settingsRequest
    if (scope) state.pendingSourceMode = 'read_only'
    try {
      const settings = await source.fetchChatSettings(scope ?? undefined)
      if (settingsCurrent(gen, scope) && request === ctx.settingsRequest && current()) applySettings(settings, scope)
    } catch {
      // keep chatting on defaults, never block.
    } finally {
      if (settingsCurrent(gen, scope) && request === ctx.settingsRequest) state.pendingSourceMode = null
    }
  }

  return {
    settingsRequest: 0,
    loadProviders, stopProviderChanges, providersLoaded, applyChatProvider, persistChatProvider, loadChatDocSettings,
    retryChatProvider, settingsCurrent, applySettings, loadSettings,
  }
}
