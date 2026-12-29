// Conversation session: the AI list, the Flow's AI pick and the chat settings.
import { subscribeAiProvidersChanged } from '@shared/aiProvidersChanged'
import { ConversationRequestError } from './api'
import { draftUserId } from './drafts'
import type { ChatPick, ModeAsk, SessionContext, SessionProvidersMembers, SettingsAnswer } from './sessionContext'
import { messageOf } from './sessionHelpers'
import type { ChatSettings, ConversationScope, SendAction, SourceAccessMode } from './types'

function sameScope(left: ConversationScope | null, right: ConversationScope | null): boolean {
  return left === null ? right === null : !!right && left.projectId === right.projectId && left.groupId === right.groupId
}

/**
 * The send action a message of `scope` pins when sent: the setting shown once it is that Flow's answer, else undefined
 * (settled when the message is accepted: settleSendAction). Reads only these two fields, so the readonly settings of
 * the session state pass as they are.
 */
export function knownSendAction(settings: Pick<ChatSettings, 'sourceAccessScope' | 'sendAction'>, scope: ConversationScope | null): SendAction | undefined {
  return !scope || sameScope(settings.sourceAccessScope, scope) ? settings.sendAction : undefined
}

/**
 * The send action of an accepted message pinned undecided: the answer of its own Flow, never of the Flow on screen.
 * A screen still on that Flow without its answer takes it too. A failed read is `none`: nothing runs, the chat goes on.
 */
export async function settleSendAction(ctx: SessionContext, scope: ConversationScope | null): Promise<SendAction> {
  if (!scope) return ctx.state.settings.sendAction
  const known = knownSendAction(ctx.state.settings, scope)
  if (known) return known
  const gen = ctx.scopeGen
  const mark = ctx.settingsMark()
  const onScreen = ctx.settingsCurrent(gen, scope)
  const mode = onScreen ? ctx.modeAsk(scope) : 'keep'
  try {
    const settings = await ctx.source.fetchChatSettings(scope, ...ctx.shownChat(onScreen))
    if (!sameScope(settings.sourceAccessScope, scope)) return 'none'
    if (ctx.settingsCurrent(gen, scope) && !knownSendAction(ctx.state.settings, scope)) ctx.applySettings(settings, scope, { mark, mode })
    return settings.sendAction
  } catch {
    return 'none'
  }
}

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
   * else — the AI that last answered in it (`answered`) when still offered; else my default AI.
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

  // ── Settings answers in order ──────────────────────────────────────────────────────
  // Every /me/chat-settings answer is the server's settings at the moment it was answered. A read sent before a save was
  // confirmed may have been answered before that save landed, so it never undoes the confirmed value: the execution
  // limits and each Flow's AI keep the value a save confirmed and when (`settingsEpoch`), and an answer to a request
  // sent before that moment (`settingsMark()` taken when it was sent) takes the confirmed value instead of its own.
  let settingsEpoch = 0
  let confirmedLimits: { at: number; timeoutSeconds: number | null; commandTimeoutSeconds: number | null; cardFollowupLimit: number | null } | null = null
  const confirmedPicks = new Map<string, { at: number; providerId: string | null }>()
  const scopeKey = (scope: ConversationScope) => `${scope.projectId}\u0000${scope.groupId}`

  function settingsMark(): number {
    return settingsEpoch
  }

  /** The execution limits a save confirmed after `mark`, or null (an answer to a request sent at `mark` is current). */
  function limitsConfirmedAfter(mark: number) {
    return confirmedLimits && confirmedLimits.at > mark ? confirmedLimits : null
  }

  /** The Flow's AI a save confirmed after `mark`, or null. */
  function pickConfirmedAfter(scope: ConversationScope | null, mark: number) {
    const confirmed = scope ? confirmedPicks.get(scopeKey(scope)) : undefined
    return confirmed && confirmed.at > mark ? confirmed : null
  }

  function confirmLimits(limits: Pick<ChatSettings, 'timeoutSeconds' | 'commandTimeoutSeconds' | 'cardFollowupLimit'>): void {
    confirmedLimits = {
      at: ++settingsEpoch,
      timeoutSeconds: limits.timeoutSeconds ?? null,
      commandTimeoutSeconds: limits.commandTimeoutSeconds ?? null,
      cardFollowupLimit: limits.cardFollowupLimit ?? null,
    }
  }

  function confirmPick(scope: ConversationScope, providerId: string | null): void {
    confirmedPicks.set(scopeKey(scope), { at: ++settingsEpoch, providerId })
  }

  // The Flow's AI is one value per Flow. Its saves go one at a time per Flow, the newest pick last: a pick made while an
  // earlier save of that Flow is out waits for it, and of the picks waiting only the newest is sent. So the server ends
  // on the newest pick, and the answers come back in the order of the picks.
  let flowPickSaves = 0
  const savingPicks = new Map<string, { providerId: string; save: number }>()
  const pickWrites = new Map<string, Promise<void>>()

  /** This screen's newest pick of the Flow while it is still being saved. */
  function savingPickFor(scope: ConversationScope | null): string | null {
    return scope ? savingPicks.get(scopeKey(scope))?.providerId ?? null : null
  }

  /**
   * The Flow's AI for an answer to a request sent at `mark`: this screen's newest pick while it is being saved, else the
   * pick a save confirmed after the request was sent, else the answer's own.
   */
  function flowPickOf(scope: ConversationScope | null, mark: number, read: string | null): string | null {
    const saving = savingPickFor(scope)
    if (saving) return saving
    const confirmed = pickConfirmedAfter(scope, mark)
    return confirmed ? confirmed.providerId : read
  }

  /**
   * Stores the AI as the pick of the chat's Flow (/me/chat-settings with that Flow's scope). Once stored, the chat or
   * draft the screen shows in that Flow shows it too (unless the user picked another AI in that draft). `chatId` null =
   * picked in a draft (no chat yet).
   */
  function persistChatProvider(chatId: string | null, providerId: string, chatScope: ConversationScope | null = state.scope): void {
    const scope = chatScope ? { ...chatScope } : null
    if (!scope) return
    const key = scopeKey(scope)
    const save = ++flowPickSaves
    savingPicks.set(key, { providerId, save })
    const newest = () => savingPicks.get(key)?.save === save
    const send = async (): Promise<void> => {
      // A newer pick of the Flow was made while the earlier save was out: only that one is sent.
      if (!newest()) return
      try {
        const saved = await source.saveChatSettings({ provider_id: providerId }, scope)
        const stored = saved.providerId ?? providerId
        confirmPick(scope, stored)
        // A newer pick of the Flow waits for this save: it is sent next, and its answer is the one shown.
        if (!newest()) return
        savingPicks.delete(key)
        if (!settingsCurrent(ctx.scopeGen, scope)) return
        state.settings.providerId = stored
        showFlowPick(chatId, stored)
      } catch (error) {
        if (newest()) savingPicks.delete(key)
        if (!ctx.disposed && state.activeChatId === chatId) notify('warning', 'chat_ai_save_failed', messageOf(error))
      }
    }
    const earlier = pickWrites.get(key)
    const write = earlier ? earlier.then(send) : send()
    pickWrites.set(key, write)
    void write.finally(() => { if (pickWrites.get(key) === write) pickWrites.delete(key) })
  }

  /** The Flow's AI just stored, shown on the chat (or draft) on screen when that is not where it was picked. */
  function showFlowPick(pickedIn: string | null, providerId: string): void {
    const active = state.activeChatId
    // A read still out (or failed) brings the Flow's AI itself (the stored pick wins over an older answer); the chat
    // it was picked in already shows it.
    if (active === pickedIn || state.chatProviderStatus !== 'ready' || state.selectedProviderId === providerId) return
    // A draft's own pick stays on that draft.
    if (active === null && state.providerOrigin === 'user_pick') return
    const shown = applyChatProvider(offeredProvider(providerId) ? { providerId, origin: 'stored' } : null)
    if (shown && active) chatProviders.set(ownerKey(active), shown)
  }

  /** Shows a Flow's AI on a draft: the stored one while offered, else my default AI (silently, nothing is lost yet). */
  function applyDraftPick(providerId: string | null): void {
    applyChatProvider(offeredProvider(providerId) ? { providerId, origin: 'stored' } : null)
  }

  /**
   * A draft (no chat yet) starts on its Flow's stored AI. While that is not known yet the draft waits ('loading'), so
   * its first message is never sent on my default AI meanwhile — that send would also store my default as the Flow's
   * AI. A failed read leaves the draft 'error' with a retry; picking an AI in the draft settles it at once.
   */
  async function loadDraftProvider(): Promise<void> {
    const gen = ctx.chatGen
    const scope = state.scope ? { ...state.scope } : null
    state.chatProviderError = null
    if (!scope || !source.fetchChatDocSettings) {
      state.chatProviderStatus = 'ready'
      return
    }
    // A pick of the chat shown before is not this draft's pick.
    state.providerOrigin = 'default_fallback'
    if (state.providersStatus === 'ready' && sameScope(state.settings.sourceAccessScope, scope)) {
      applyDraftPick(savingPickFor(scope) ?? state.settings.providerId ?? null)
      state.chatProviderStatus = 'ready'
      return
    }
    const current = () => !ctx.disposed && gen === ctx.chatGen && state.activeChatId === null && sameScope(scope, state.scope)
    // Read through a function: the assignment above would otherwise narrow providerOrigin past the await (TS2367).
    const pickedInDraft = () => state.providerOrigin === 'user_pick'
    const mark = settingsMark()
    state.chatProviderStatus = 'loading'
    try {
      const [own] = await Promise.all([source.fetchChatSettings(scope), ctx.providersLoad])
      // The user picked an AI in the draft meanwhile: that pick stands (selectProvider settled the draft).
      if (!current() || pickedInDraft()) return
      // A pick saved after this read was sent is newer than the read's.
      if (sameScope(own.sourceAccessScope, scope) && !pickConfirmedAfter(scope, mark)) state.settings.providerId = own.providerId ?? null
      applyDraftPick(flowPickOf(scope, mark, own.providerId ?? null))
      state.chatProviderStatus = 'ready'
    } catch (error) {
      if (!current() || pickedInDraft()) return
      state.chatProviderStatus = 'error'
      state.chatProviderError = messageOf(error)
    }
  }

  /**
   * reads the AI picked in the chat's Flow, my execution limits (/me/chat-settings) and the chat's context checkpoint.
   * Every chat waits here ('loading': sending waits) until the Flow's AI is read — a pick cached for the chat earlier
   * may be older than the Flow's (picked since in another chat of the Flow), so it never makes the chat sendable. With
   * none stored, the AI that last answered in the chat is taken (its turns are read for that). A failed read leaves the
   * chat 'error' — sending waits and the composer offers another try — instead of carrying on unnoticed on an AI
   * that may not be the Flow's. A value a save confirmed after this read was sent (the Flow's AI picked in another
   * chat, the limits saved in ⚙) is newer than the read's and is kept. The same read says the mode of the chat opened.
   */
  async function loadChatDocSettings(chatId: string, gen: number): Promise<void> {
    const key = ownerKey(chatId)
    const before = chatProviders.get(key)
    if (!source.fetchChatDocSettings) return
    const scope = state.scope ? { ...state.scope } : null
    const mark = settingsMark()
    const mode = scope ? modeAsk(scope, chatId) : null
    try {
      // A server without per-chat settings (404: no such route) stores nothing: the chat has no checkpoint.
      const read = source.fetchChatDocSettings(chatId).catch((error: unknown) => {
        if (error instanceof ConversationRequestError && error.status === 404) return null
        throw error
      })
      const mine: Promise<ChatSettings | null> = scope ? source.fetchChatSettings(scope, chatId) : Promise.resolve(null)
      // The mode is shown as soon as it is read, whatever the chat's other reads do.
      void mine.then((own) => {
        if (own && scope && mode && ctx.isCurrentChat(chatId, gen)) showMode(own, scope, mode)
      }, () => undefined)
      const [stored, own] = await Promise.all([read, mine, ctx.providersLoad])
      if (!ctx.isCurrentChat(chatId, gen)) return
      const settings = stored ?? { checkpointSeq: state.checkpointSeq, checkpointKind: state.checkpointKind }
      if (own) {
        const limits = limitsConfirmedAfter(mark) ?? own
        state.settings.timeoutSeconds = limits.timeoutSeconds ?? null
        state.settings.commandTimeoutSeconds = limits.commandTimeoutSeconds ?? null
        state.settings.cardFollowupLimit = limits.cardFollowupLimit ?? null
        const confirmed = pickConfirmedAfter(scope, mark)
        state.settings.providerId = confirmed ? confirmed.providerId : own.providerId ?? null
      }
      // The Flow's AI: this screen's newest pick while its save is out, else a pick confirmed since, else the one read.
      const providerId = flowPickOf(scope, mark, own?.providerId ?? null)
      state.checkpointSeq = settings.checkpointSeq
      state.checkpointKind = settings.checkpointKind
      // A pick made on this screen while the read was out wins: it is the newer one (and is being saved).
      if (chatProviders.get(key) !== before) return
      let answered: { providerId: string; name: string | null } | null = null
      if (!providerId) {
        await ctx.openTurnsRead
        if (!ctx.isCurrentChat(chatId, gen) || chatProviders.get(key) !== before) return
        answered = lastAnsweredProvider()
      }
      // The Flow's AI decides; the chat's cached pick only keeps saying how it was chosen when it is that same AI.
      const pick: ChatPick | null = providerId
        ? (before?.providerId === providerId ? before : { providerId, origin: 'stored' })
        : null
      const shown = applyChatProvider(pick, answered)
      if (shown) chatProviders.set(key, shown)
      state.chatProviderStatus = 'ready'
      state.chatProviderError = null
    } catch (error) {
      // A pick made by hand while the read was out settled the chat; otherwise nothing is sent until the Flow's AI is
      // known — a pick cached for the chat earlier is not used, it may be older than the Flow's.
      if (!ctx.isCurrentChat(chatId, gen) || chatProviders.get(key) !== before) return
      state.chatProviderStatus = 'error'
      state.chatProviderError = messageOf(error)
    }
  }

  function retryChatProvider(): void {
    const chatId = state.activeChatId
    if (ctx.disposed || state.chatProviderStatus !== 'error') return
    // A draft reads its Flow's AI again.
    if (!chatId) {
      void loadDraftProvider()
      return
    }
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
  function settingsCurrent(gen: number, scope: ConversationScope | null): boolean {
    return !ctx.disposed && gen === ctx.scopeGen && sameScope(scope, state.scope)
  }

  /**
   * Applies a /me/chat-settings answer. `answer.mark` is settingsMark() when its request was sent: the limits and the
   * Flow's AI a save confirmed after that are kept instead of the answer's (they are newer), except the values that
   * request saved itself. A save's answer (`write`) is then the newest confirmed state of what it applied.
   */
  function applySettings(settings: ChatSettings, scope: ConversationScope | null, answer: SettingsAnswer = { mark: settingsEpoch }): boolean {
    if (!sameScope(settings.sourceAccessScope, scope)) return false
    if (scope && answer.mode === undefined) setMode(settings, scope, callGoingOn())
    else if (scope && answer.mode && answer.mode !== 'keep') showMode(settings, scope, answer.mode)
    const limits = answer.savedLimits ? null : limitsConfirmedAfter(answer.mark)
    const pick = answer.savedPick || !scope ? null : pickConfirmedAfter(scope, answer.mark)
    state.settings = {
      ...settings,
      timeoutSeconds: limits ? limits.timeoutSeconds
        : settings.timeoutSeconds === undefined ? state.settings.timeoutSeconds : settings.timeoutSeconds,
      commandTimeoutSeconds: limits ? limits.commandTimeoutSeconds
        : settings.commandTimeoutSeconds === undefined ? state.settings.commandTimeoutSeconds : settings.commandTimeoutSeconds,
      cardFollowupLimit: limits ? limits.cardFollowupLimit
        : settings.cardFollowupLimit === undefined ? state.settings.cardFollowupLimit : settings.cardFollowupLimit,
      providerId: pick ? pick.providerId : settings.providerId,
      sourceAccessMode: scope ? state.settings.sourceAccessMode : 'read_only',
      sourceAccessNextMode: scope ? state.settings.sourceAccessNextMode : undefined }
    if (answer.write) {
      if (!limits && settings.timeoutSeconds !== undefined) confirmLimits(state.settings)
      // A pick of this Flow still being saved confirms itself when it lands.
      if (scope && !pick && settings.providerId !== undefined && !savingPickFor(scope)) confirmPick(scope, settings.providerId ?? null)
    }
    return true
  }

  /** `locks`: the mode buttons wait for the read (false: they stay as they are, and one pressed meanwhile decides). */
  async function loadSettings(requestScope: ConversationScope | null, current: () => boolean = () => true, locks = true): Promise<void> {
    const gen = ctx.scopeGen
    const scope = requestScope ? { ...requestScope } : null
    if (!settingsCurrent(gen, scope) || !current()) return
    const request = ++ctx.settingsRequest
    const mark = settingsMark()
    const mode = scope ? modeAsk(scope) : 'keep'
    // A read never takes the lock of a mode save the user pressed (that save releases it).
    const saving = () => !!scope && modeSaves.has(scopeKey(scope))
    if (scope && locks && !saving()) state.pendingSourceMode = 'read_only'
    try {
      const settings = await source.fetchChatSettings(scope ?? undefined, ...shownChat(!!scope))
      if (settingsCurrent(gen, scope) && request === ctx.settingsRequest && current()) applySettings(settings, scope, { mark, mode })
    } catch (error) {
      // keep chatting, never block. The mode shown is not confirmed now (the next call reads it again) -- said.
      if (scope) confirmedModes.delete(scopeKey(scope))
      if (scope && settingsCurrent(gen, scope) && request === ctx.settingsRequest) notify('warning', 'settings_read_failed', messageOf(error))
    } finally {
      if (settingsCurrent(gen, scope) && request === ctx.settingsRequest && !saving()) state.pendingSourceMode = null
    }
  }

  // ── The mode a call carries ──────────────────────────────────────────────
  // Per Flow: the mode the server confirmed for what its screen shows (a read or a save answered) and the chat it was
  // answered for (an edit-once goes on in one chat of the Flow only; null: a draft), absent while not
  // confirmed (a read or a save failed) and while it is the grant of a running AI call, which no other call carries;
  // `held`: it is read only because a card holds the Flow, so a call asks again whether the card is done; the
  // mode save the user pressed that is still out; and a counter that moves when such a save starts or ends, so a read
  // sent before or during it never undoes its answer (showMode).
  interface ConfirmedMode { mode: SourceAccessMode; chatId: string | null; held: boolean }
  const confirmedModes = new Map<string, ConfirmedMode>()
  const modeSaves = new Map<string, Promise<void>>()
  const modeEpochs = new Map<string, number>()
  const nextModeEpoch = (key: string) => modeEpochs.set(key, (modeEpochs.get(key) ?? 0) + 1)

  /** -1 while a mode save of the Flow is out (a read sent then never sets the mode), else the Flow's counter. */
  function modeMark(scope: ConversationScope): number {
    const key = scopeKey(scope)
    return modeSaves.has(key) ? -1 : modeEpochs.get(key) ?? 0
  }

  let modeReads = 0
  let modeShownBy = 0

  /** An AI call of the open chat is running: the server then answers the mode that call has. */
  const callGoingOn = () => state.runId !== null && state.runId !== 'starting' && !ctx.terminalRuns.has(state.runId)
  const shownChat = (onScreen = true): [string?] => (onScreen && state.activeChatId ? [state.activeChatId] : [])

  function modeAsk(scope: ConversationScope, chatId = state.activeChatId): ModeAsk {
    return { read: ++modeReads, saves: modeMark(scope), duringCall: callGoingOn(), chatId }
  }

  /** Keeps the mode for the Flow's next call, unless it is the one a running call has. */
  function confirmMode(key: string, settings: ChatSettings, duringCall: boolean, chatId: string | null): void {
    if (duringCall) confirmedModes.delete(key)
    else confirmedModes.set(key, { mode: settings.sourceAccessMode, chatId, held: settings.sourceAccessHeldByCard === true })
  }

  function setMode(settings: ChatSettings, scope: ConversationScope, duringCall: boolean, chatId = state.activeChatId): void {
    confirmMode(scopeKey(scope), settings, duringCall, chatId)
    state.settings.sourceAccessMode = settings.sourceAccessMode
    state.settings.sourceAccessNextMode = settings.sourceAccessNextMode
  }

  /**
   * Shows the mode a read answered. A read sent before or during a mode save the user pressed (that save's answer sets
   * it), or before a read already shown, changes nothing.
   */
  function showMode(settings: ChatSettings, scope: ConversationScope, ask: ModeAsk): void {
    if (!sameScope(settings.sourceAccessScope, scope)) return
    if (ask.saves < 0 || ask.saves !== modeMark(scope) || ask.read < modeShownBy) return
    modeShownBy = ask.read
    setMode(settings, scope, ask.duringCall || callGoingOn(), ask.chatId)
  }

  function beginModeSave(requestScope: ConversationScope): (saved: ChatSettings | null) => void {
    const scope = { ...requestScope }
    const key = scopeKey(scope)
    const chatId = state.activeChatId
    let end!: () => void
    const done = new Promise<void>((resolve) => { end = resolve })
    modeSaves.set(key, done)
    nextModeEpoch(key)
    return (saved) => {
      if (saved && sameScope(saved.sourceAccessScope, scope)) confirmMode(key, saved, callGoingOn(), chatId)
      else confirmedModes.delete(key)
      if (modeSaves.get(key) === done) modeSaves.delete(key)
      nextModeEpoch(key)
      end()
    }
  }

  /** The chat is the one open on screen, in its Flow. */
  const chatOnScreen = (scope: ConversationScope, chatId: string) => settingsCurrent(ctx.scopeGen, scope) && chatId === state.activeChatId

  /**
   * The mode of the Flow's chat as it stands -- no mode save of the Flow out, and confirmed (on screen: what its settings
   * show for this Flow, not the stand-in shown while the Flow is read; off screen: for this very chat) -- else null.
   */
  function confirmedMode(scope: ConversationScope, chatId: string): ConfirmedMode | null {
    const key = scopeKey(scope)
    if (modeSaves.has(key)) return null
    const confirmed = confirmedModes.get(key) ?? null
    if (!chatOnScreen(scope, chatId)) return confirmed?.chatId === chatId ? confirmed : null
    return sameScope(state.settings.sourceAccessScope, scope) ? confirmed : null
  }

  /** The confirmed mode callMode answers without waiting; null for a read held by a card, which may be done by now. */
  function settledMode(scope: ConversationScope | null, chatId: string): SourceAccessMode | null {
    if (!scope) return 'read_only'
    const confirmed = confirmedMode(scope, chatId)
    return confirmed && !confirmed.held ? confirmed.mode : null
  }

  /**
   * The mode a call made in the Flow's chat carries (`client_source_access_mode`). A mode save pressed there is waited
   * for. A mode not confirmed (a failed read or save; on screen, the Flow's read not answered yet) is read again first --
   * through loadSettings while the chat is on screen -- and is read_only when that read fails too. So is a read held by
   * a card: the card may have stopped before the screen heard of it. `reread`: the mode
   * confirmed before is not taken, it is read now (after an answer or a stopped run ended: an edit-once is over). While
   * another AI call runs in the open chat the screen shows that call's mode, so what a new call gets is read apart.
   * On screen the mode buttons then show what the call carries: a read that failed again (said by loadSettings,
   * settings_read_failed) shows 「읽기」, the read_only the call is sent with -- never the edit mode shown before.
   */
  async function callMode(requestScope: ConversationScope | null, chatId: string, reread = false): Promise<SourceAccessMode> {
    if (!requestScope) return 'read_only'
    const scope = { ...requestScope }
    const key = scopeKey(scope)
    let fresh = reread
    for (;;) {
      while (modeSaves.has(key)) await modeSaves.get(key)
      if (fresh) confirmedModes.delete(key)
      const mode = settledMode(scope, chatId)
      if (mode) return mode
      if (!chatOnScreen(scope, chatId) || callGoingOn()) return readModeOffScreen(scope, chatId)
      const gen = ctx.scopeGen
      await loadSettings(scope, undefined, !confirmedMode(scope, chatId)?.held)
      fresh = false
      // A mode save pressed during the read decides (its answer, above); a chat left during it is read off screen.
      if (modeSaves.has(key)) continue
      if (gen !== ctx.scopeGen || !chatOnScreen(scope, chatId)) {
        fresh = true
        continue
      }
      const read = confirmedMode(scope, chatId)
      if (read) return read.mode
      if (callGoingOn()) return readModeOffScreen(scope, chatId)
      state.settings.sourceAccessMode = 'read_only'
      return 'read_only'
    }
  }

  let modeRefreshes = 0

  /**
   * The mode may have changed on the server (another window, cards that took or left the Flow, an AI call that started
   * or ended, an edit-once over) or the chat it is shown for was left for a new one: it is read again and shown. Only the
   * mode is touched and no button is locked, so nothing the user is saving is held or undone; a mode save the user
   * pressed is waited for first. Of overlapping reads the newest decides. A failed read leaves the mode unconfirmed: the
   * next call reads it again (callMode).
   */
  async function refreshSourceMode(): Promise<void> {
    const scope = state.scope ? { ...state.scope } : null
    if (!scope || ctx.disposed) return
    const gen = ctx.scopeGen
    const key = scopeKey(scope)
    const refresh = ++modeRefreshes
    while (modeSaves.has(key)) await modeSaves.get(key)
    if (refresh !== modeRefreshes || !settingsCurrent(gen, scope)) return
    // The Flow's own first read is still out (or failed): that whole read is made again.
    if (!sameScope(state.settings.sourceAccessScope, scope)) return loadSettings(scope)
    const ask = modeAsk(scope)
    const chatId = state.activeChatId
    let read: ChatSettings | null = null
    try {
      read = await source.fetchChatSettings(scope, ...shownChat())
    } catch {
      // Unconfirmed below.
    }
    if (refresh !== modeRefreshes || ask.saves !== modeMark(scope)) return
    if (!read || !sameScope(read.sourceAccessScope, scope) || !settingsCurrent(gen, scope)) {
      confirmedModes.delete(key)
      return
    }
    // Another chat opened meanwhile reads its own mode.
    if (chatId === state.activeChatId) showMode(read, scope, ask)
  }

  /**
   * What a new call of the chat gets, read without changing anything shown; read_only on failure. The chat is named, so
   * an edit-once that goes on in it is answered; while its AI call runs, the mode waiting for that call to end is taken.
   */
  async function readModeOffScreen(scope: ConversationScope, chatId: string): Promise<SourceAccessMode> {
    try {
      const settings = await source.fetchChatSettings(scope, chatId)
      return sameScope(settings.sourceAccessScope, scope) ? settings.sourceAccessNextMode ?? settings.sourceAccessMode : 'read_only'
    } catch {
      return 'read_only'
    }
  }

  return {
    settingsRequest: 0,
    loadProviders, stopProviderChanges, providersLoaded, applyChatProvider, persistChatProvider, loadChatDocSettings,
    loadDraftProvider, retryChatProvider, settingsCurrent, settingsMark, applySettings, loadSettings, callMode, settledMode,
    beginModeSave, refreshSourceMode, modeAsk, shownChat,
  }
}
