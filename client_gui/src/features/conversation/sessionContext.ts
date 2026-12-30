// Conversation session context: the object the session parts share, and the types only the parts use.
import type { ComputedRef, DeepReadonly, Reactive, Ref, WatchHandle } from 'vue'
import type { BackgroundReadOption, CreateChatOptions } from './api'
import type { ConversationSource } from './conversationSource'
import type { DraftOwner, DraftSendSnapshot } from './drafts'
import type { FollowUpMark, FollowUpView, RunEnd } from './followUps'
import type { RunBodyState, TurnReadResult } from './runAssessment'
import type { ChatRefresh, ConversationSessionOptions, ConversationState, CreateChatContext, CreateChatResult, FirstSendHold, SendTarget, StartStopState } from './sessionContract'
import type { StoredSendPhase } from './sessionOutbox'
import type { SubmissionPhase, SubmissionTrace } from './submissionTrace'
import type { PendingTurn, SendFailure, TimelineItem } from './timeline'
import type { AiRunState, ChatAutoTitle, ChatSettings, ChatSettingsPatch, ChatSourceAccess, ChatSummary, CheckpointKind, CommandDecision, ConversationActivity, ConversationScope, ProviderOrigin, RunDisplay, SourceAccessMode, StatusActivity, StatusTone, TurnsPage } from './types'

/** The Flow run statuses an edit / edit-once / execute chat waits through (server LOCKED: running, paused, stopping). */
export const FLOW_RUN_LOCKED: ReadonlySet<string> = new Set(['running', 'paused', 'stopping'])
/** How a start of the chat's AI ended (0067 #2: the Flow wait reads it). */
export type StartOutcome = 'started' | 'adopted' | 'flow' | 'failed' | 'stopped' | 'skipped'
/** 0067 #2: the call a 409 `run_in_progress` adopted a run for — used when that run turns out to be a card's. */
export interface AdoptedFor {
  providerId: string
  providerOrigin?: ProviderOrigin
  forSeq: number | null
}

/** B: the AI-call press whose /start has not named its run yet. */
export interface LiveStart {
  chatId: string
  requestId: string
  /** A stop was sent for this press. */
  stopRequested: boolean
  /** The server answered that nothing was or will be started: the press is over. */
  stopped: boolean
}

export interface SendOwner { userId: string; projectId: string; groupId: string; chatId: string | null; intentId: string | null; createIntentId: string | null }
export interface ChatPick { providerId: string; origin: ProviderOrigin }
export interface LivePoll { chatId: string; gen: number; runId: string; due: boolean; wake: (() => void) | null }
export interface Recovery { chatId: string; gen: number; wanted: ChatRefresh | null; done: Promise<void> }
/** How a stop of the open chat's run went: nothing to stop, asked and not refused, refused, or no answer (it may have arrived). */
export type StopOutcome = 'idle' | 'sent' | 'refused' | 'unconfirmed'
/**
 * Where a /me/chat-settings answer comes from: `mark` is settingsMark() when its request was sent; `write` when it
 * answers a save, which saved the execution limits (`savedLimits`) or the Flow's AI (`savedPick`) itself or not. `mode`
 * is modeAsk() when a read was sent, 'keep' when the answer says nothing about the mode; absent: it saved the mode.
 */
export interface SettingsAnswer { mark: number; write?: boolean; savedLimits?: boolean; savedPick?: boolean; mode?: ModeAsk | 'keep' }
/** When a read of the mode shown was sent: its place among those reads, the mode saves till then, whether the open chat's AI call was running, and the chat it asks for (null: a draft). */
export interface ModeAsk { read: number; saves: number; duringCall: boolean; chatId: string | null }
/**
 * The mode of a call sent off screen (startAiRunOffScreen). `scope` is the Flow it was made in; `mode` the mode
 * a press decided (absent: the Flow's, decided then); `afterRun` a stopped run whose end comes first -- the mode is then
 * read again after that end, whatever was decided before.
 */
export interface OffScreenCall {
  scope: ConversationScope | null
  mode?: SourceAccessMode | null
  afterRun?: string | null
  /** The [Allow this time] permission the call uses. */
  edgeAllowanceId?: string
}

export interface SessionCoreMembers {
  shownDraftIntent: string | null
  disposed: boolean
  scopeGen: number
  chatGen: number
  createIntent: { key: string; scopeGen: number; chatGen: number } | null
  createOperation: number
  providersProject: string | null
  providersDefaultId: string | null
  providersShownProject: string | null
  openTurnsRead: Promise<void>
  parkedChat: { userId: string; projectId: string; groupId: string; chatId: string } | null
  providersRequest: number
  providersLoad: Promise<void>
  noticeSeq: number
  chatsRequest: number
  unsubscribe: (() => void) | null
  reportedRead: number
  turnsReadSeq: number
  activityReads: number
  activityApplied: number
  activityStaleUpTo: number
  offscreenUnattributed: boolean
  trackedRunId: string | null
  historyRequest: number
  livePoll: LivePoll | null
  recovery: Recovery | null
  deferredRefresh: { gen: number; parts: ChatRefresh } | null
  options: ConversationSessionOptions
  source: ConversationSource
  sleep: (ms: number) => Promise<void>
  state: Reactive<ConversationState>
  outbox: Map<string, PendingTurn[]>
  progress: Reactive<Map<string, SubmissionPhase>>
  traces: Map<string, SubmissionTrace>
  pendingDrafts: Map<string, DraftSendSnapshot>
  retryReceipts: Map<string, DraftSendSnapshot>
  ownerKey: (chatId: string) => string
  scopedOwnerKey: (scope: ConversationScope, chatId: string) => string
  submission: ComputedRef<SubmissionPhase | null>
  draftOwnerKey: (scope: ConversationScope, userId: string, intentId: string) => string
  visibleOwner: (key: string) => boolean
  visiblePending: () => PendingTurn[]
  unsentOf: (owner: DraftOwner) => readonly PendingTurn[]
  sendOwners: Map<string, SendOwner>
  persistSend: (item: PendingTurn, scope: ConversationScope, chatId: string | null, intentId: string | null, phase: StoredSendPhase) => void
  storeSendPhase: (localId: string, phase: StoredSendPhase) => void
  settleStoredSend: (localId: string) => void
  forgetFailedSend: (localId: string) => void
  publishOutbox: (key: string, items: PendingTurn[]) => void
  publishProgress: (key: string, value: SubmissionPhase | null) => void
  chatProviders: Map<string, ChatPick>
  unlistedChats: Map<string, ChatSummary>
  titleGuard: Reactive<{ disposed: boolean; revision: number; listRevision: number; userId: string }>
  titleRevisions: Map<string, number>
  manualTitlesPending: Set<string>
  titleRevision: (chatId: string) => number
  touchTitle: (chatId: string) => void
  titleTerminal: (chat: ChatSummary) => boolean
  terminalRuns: Map<string, AiRunState>
  runChecks: Map<string, number>
  settingsRefreshedRuns: Set<string>
  offscreenReplies: Set<string>
  /** runs whose stop the server accepted; the screen let go of them at once (never adopted again). */
  stoppedRuns: Set<string>
  /** per chat, the run stopped last; the chat's next call waits for its end and reads the settings first. */
  stopSettles: Map<string, string>
}

export interface SessionFollowUpsMembers {
  runEnd: { chatId: string; gen: number; end: RunEnd } | null
  flowWait: { chatId: string; gen: number; wake: (() => void) | null; due: boolean } | null
  activeChat: ComputedRef<ChatSummary | null>
  timeline: ComputedRef<TimelineItem[]>
  running: ComputedRef<boolean>
  followUpMarks: Ref<{ chatId: string | null; marks: FollowUpMark[] }>
  followUp: ComputedRef<FollowUpView | null>
  storeFollowUps: (chatId: string, marks: FollowUpMark[]) => void
  queueFollowUp: (chatId: string, seq: number, providerId: string, providerOrigin?: ProviderOrigin) => void
  noteRunEnd: (chatId: string, gen: number, end: RunEnd) => void
  runEndOf: (run: AiRunState) => RunEnd
  settleFollowUpOnOpen: (chatId: string, gen: number, ready: Promise<unknown>) => Promise<void>
  settleStoppedRun: (chatId: string, gen: number, end: RunEnd) => void
  flowRunSeen: Ref<{ chatId: string | null; locked: boolean; }, { chatId: string | null; locked: boolean; } | { chatId: string | null; locked: boolean; }>
  flowRunning: ComputedRef<boolean>
  enterFlowWait: (chatId: string, gen: number, providerId: string, providerOrigin: ProviderOrigin | undefined, forSeq: number | null, flowLocked: boolean) => void
  wakeFlowWait: () => void
  cancelFlowWait: () => void
  onStorage: (event: StorageEvent) => void
}

export interface SessionRunDisplayMembers {
  liveStart: LiveStart | null
  stoppedSends: Reactive<Set<string>>
  acceptedSeqs: Map<string, number>
  startStop: ComputedRef<StartStopState>
  hasProviders: ComputedRef<boolean>
  notify: (tone: StatusTone, code: string, detail?: string | null) => void
  notifyIfCurrent: (gen: number, tone: StatusTone, code: string, detail?: string | null) => void
  runLine: (display: DeepReadonly<RunDisplay> | RunDisplay) => StatusActivity
  providerName: (providerId: string | null | undefined) => string | null
  accessOfMode: (mode: SourceAccessMode) => ChatSourceAccess
  showRunDetail: (run: AiRunState) => void
  recordChatError: (chatId: string, gen: number, code: string, error: unknown, withDetail?: boolean, offScreen?: boolean) => void
  restoreLocalChatErrors: (chatId: string) => void
  bodyState: (runId: string, read: TurnReadResult["status"]) => RunBodyState
  keepOnScreen: (page: Awaited<ReturnType<ConversationSource["fetchTurns"]>>) => Awaited<ReturnType<ConversationSource["fetchTurns"]>>
  renderTerminal: (chatId: string, run: AiRunState, read: TurnReadResult) => void
  showRunUnconfirmed: (chatId: string, runId: string, startedAt?: string | null) => void
  logHistoryUnconfirmed: (chatId: string, failedRuns: string[]) => void
  clearChat: () => void
  applyPage: (page: Awaited<ReturnType<ConversationSource["fetchTurns"]>>, participantsComplete?: boolean) => void
  /** Notes a page read after `afterSeq` (null: the opening read) as read; a page past a gap changes nothing. */
  noteTurnsRead: (page: Awaited<ReturnType<ConversationSource["fetchTurns"]>>, afterSeq: number | null) => void
  oldestSeq: () => number
}

export interface SessionProvidersMembers {
  settingsRequest: number
  loadProviders: (projectId: string) => Promise<void>
  stopProviderChanges: () => void
  providersLoaded: () => Promise<void>
  applyChatProvider: (pick: ChatPick | null, answered?: { providerId: string; name: string | null; } | null) => ChatPick | null
  persistChatProvider: (chatId: string | null, providerId: string, scope?: ConversationScope | null) => void
  loadChatDocSettings: (chatId: string, gen: number) => Promise<void>
  loadDraftProvider: () => Promise<void>
  retryChatProvider: () => void
  settingsCurrent: (gen: number, scope: ConversationScope | null) => boolean
  /** The moment a /me/chat-settings request is sent, to tell an answer older than a confirmed save. */
  settingsMark: () => number
  /** The moment a read of the mode shown is sent. */
  modeAsk: (scope: ConversationScope, chatId?: string | null) => ModeAsk
  /** The open chat as the last argument of a settings request whose answer sets the mode shown (`onScreen` false: none). */
  shownChat: (onScreen?: boolean) => [string?]
  applySettings: (settings: ChatSettings, scope: ConversationScope | null, answer?: SettingsAnswer) => boolean
  loadSettings: (requestScope: ConversationScope | null, current?: () => boolean, locks?: boolean) => Promise<void>
  /** The mode a call made in the Flow's chat carries; the only place that decides it. */
  callMode: (scope: ConversationScope | null, chatId: string, reread?: boolean) => Promise<SourceAccessMode>
  /** What callMode answers at once when nothing is to wait for or read; null otherwise. */
  settledMode: (scope: ConversationScope | null, chatId: string) => SourceAccessMode | null
  /** A mode save the user pressed starts; the function returned ends it with its answer (null: failed). */
  beginModeSave: (scope: ConversationScope) => (saved: ChatSettings | null) => void
  /** Reads the Flow's mode again after the server said it changed, and shows it. */
  refreshSourceMode: () => Promise<void>
}

export interface SessionChatListMembers {
  reloadChats: (trace?: SubmissionTrace) => Promise<void>
  recoverChatList: () => Promise<void>
  setScope: (scope: ConversationScope | null) => Promise<void>
  readTurns: (chatId: string, query: Parameters<ConversationSource["fetchTurns"]>[1], trace: SubmissionTrace | undefined, stage: "history" | "catchup" | "older") => Promise<TurnsPage>
  selectChat: (chatId: string, trace?: SubmissionTrace) => Promise<void>
}

export interface SessionReadsMembers {
  loadActivities: (chatId: string, gen: number, options?: BackgroundReadOption) => Promise<boolean>
  loadFinalActivities: (chatId: string, gen: number) => Promise<void>
  loadOlder: (trace?: SubmissionTrace) => Promise<void>
  stopRevealWatch: WatchHandle
  readTurnPages: (chatId: string, afterSeq: number, current: () => boolean, options?: BackgroundReadOption) => Promise<TurnReadResult>
  finalTurnRead: (chatId: string, current: () => boolean, afterSeq?: number) => Promise<TurnReadResult>
  catchUp: () => Promise<void>
  currentPoll: (chatId: string, gen: number) => LivePoll | null
  flushDeferredRefresh: () => void
  recover: (parts?: ChatRefresh) => Promise<void>
  rereadActivities: () => Promise<void>
  restoreRuns: (chatId: string, gen: number) => Promise<void>
}

export interface SessionChatCreateMembers {
  renameActiveChat: (title: string) => Promise<boolean>
  createChat: {
    (title: string, options?: CreateChatOptions): Promise<boolean>
    (title: string, options: CreateChatOptions | undefined, context: CreateChatContext): Promise<CreateChatResult>
  }
  startDraft: () => void
  showDraft: (intentId: string | null) => void
  holdFirstSend: (hold: FirstSendHold) => { localId: string; createIntentId: string; } | null
  heldDraftIntent: () => string | null
  setChatTitle: (chatId: string, title: string, marker?: ChatAutoTitle) => void
  isCurrentChat: (chatId: string, gen: number) => boolean
}

export interface SessionResendMembers {
  /** The send failed: when it is sent again by itself (ms since the epoch), or undefined when it is not. */
  planResend: (localId: string, failure: SendFailure, stopped: boolean) => number | undefined
  /** The message was stored, or the user sends it again: its count starts over. */
  dropResend: (localId: string) => void
  clearResends: () => void
  resendInterrupted: (online?: boolean) => Promise<void>
  /** The open chat's messages waiting for their resend stay failed with their retry. */
  stopResends: () => void
}

export interface SessionSendMembers {
  send: (text: string, target?: SendTarget, trace?: SubmissionTrace, snapshot?: DraftSendSnapshot) => Promise<boolean>
  finishSend: (chatId: string, gen: number, owner: string, item: PendingTurn, trace: SubmissionTrace, refresh?: boolean, bySubmit?: boolean) => Promise<boolean>
  retry: (localId: string, fromComposer?: boolean) => Promise<boolean>
  /** One automatic resend of a failed message of the open chat. */
  sendAgain: (localId: string) => Promise<boolean>
  reportRead: (seq: number) => Promise<void>
}

export interface SessionAiRunMembers {
  invokeAi: () => Promise<void>
  allowEdgeOnce: (seq: number) => Promise<void>
  startAiRun: (providerId: string, providerOrigin?: ProviderOrigin, forSeq?: number | null, flowRetry?: boolean,
    edgeAllowanceId?: string, afterAnswer?: boolean) => Promise<StartOutcome>
  startAiRunOffScreen: (chatId: string, gen: number, providerId: string, providerOrigin: ProviderOrigin | undefined, forSeq: number | null,
    call: OffScreenCall) => Promise<void>
  adoptActiveRun: (chatId: string, gen: number, attempts?: number) => Promise<void>
}

export interface SessionActionsMembers {
  decideCommand: (commandId: string, decision: CommandDecision) => Promise<void>
  selectProvider: (providerId: string) => void
  setCheckpoint: (seq: number | null, kind?: CheckpointKind) => Promise<void>
  replayStartStops: () => void
  stopRun: () => Promise<void>
  replyNow: () => Promise<void>
  issueMention: () => Promise<string | null>
  setManualCopyText: (text: string | null) => void
  mutateTurn: (seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version?: number) => Promise<void>
  saveSettings: (patch: ChatSettingsPatch) => Promise<boolean>
  setSourceMode: (mode: SourceAccessMode) => Promise<void>
  pushActivity: (activity: ConversationActivity) => void
  dismissNotice: () => void
  dispose: () => void
}

/** The members of every part plus the counters more than one part changes (properties, so all parts see one value). */
export interface SessionContext extends SessionCoreMembers,
  SessionFollowUpsMembers,
  SessionRunDisplayMembers,
  SessionProvidersMembers,
  SessionChatListMembers,
  SessionReadsMembers,
  SessionChatCreateMembers,
  SessionResendMembers,
  SessionSendMembers,
  SessionAiRunMembers,
  SessionActionsMembers {}
