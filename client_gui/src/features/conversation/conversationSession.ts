// Conversation session: the single owner of the part's state (current
// scope, chat list, the active chat's turns / activities / participants, providers, chat
// settings, the send and AI-run state). Not a Pinia store: ConversationPanel creates one and it
// lives and dies with the panel, like the Designer Center session. Screens read `state` and
// change it only through the actions; every server call goes through the ConversationSource.
//
// The send / retry / read / AI-run / settings rules are the ones the v0.1 ConversationView
// already follows (P0003, L0004, L0008, L0010, 0264, 0568); only the screen around them is new.
//
// command requests and run changes are re-read
// from the server — when a chat opens, on every AI-run polling tick, once right after the run
// ends and once after each decision — and each read replaces them as a whole. A new chat is a
// standalone CH; nothing is shown before the server has it.
import { subscribeAiProvidersChanged } from '@shared/aiProvidersChanged'
import { computed, reactive, readonly, ref, watch, type ComputedRef, type DeepReadonly } from 'vue'
import { draftUserId, type DraftSendSnapshot } from './drafts'
import { createSubmissionTrace, type SubmissionTrace, type SubmissionPhase } from './submissionTrace'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS, newIdempotencyKey, type CreateChatOptions } from './api'
import { createHttpConversationSource, type ConversationSource } from './conversationSource'
import { buildTimeline, mergeTurns, replaceServerActivities, sendFailureOf, upsertActivity, type PendingTurn, type SendFailure, type TimelineItem } from './timeline'
import { runLookupFailure, runMembershipFailure, type RunRestoreFailure } from './runRestoreDiagnostics'
import { finishedRunFailed, runBelongsToChat, runBodyState, runStatusLines, type RunBodyState, type TurnReadResult } from './runAssessment'
import {
  flowCalled, flowWaitingFollowUps, followUpStorageKey, readFollowUps, replyNowRequested, waitingFollowUps, waitingMessageSeqs,
  withFlowWait, withFollowUp, withoutFlowWait, withoutReplyNow, writeFollowUps,
  type FollowUpMark, type FollowUpView, type RunEnd,
} from './followUps'
import { chatErrorActivity, keepLocalChatError, newChatErrorId, readLocalChatErrors, redactChatError, type ChatErrorRecord } from './chatErrors'
import type {
  AiRunState,
  ChatProvider,
  ChatSettings,
  ChatSettingsPatch,
  ChatSummary,
  ChatAutoTitle,
  ChatDocSettingsPatch,
  CheckpointKind,
  CommandDecision,
  CommandRequestActivity,
  ConversationActivity,
  ConversationParticipant,
  ConversationScope,
  ConversationTurn,
  ChatSourceAccess,
  ProviderOrigin,
  RunDisplay,
  SendAction,
  SourceAccessMode,
  StatusActivity,
  StatusTone,
} from './types'

// L0004 §1-5 screen parameters (same values as the v0.1 ConversationView).
export const TURN_PAGE_SIZE = 50
export const PREPEND_PAGE_SIZE = 10
export const CATCHUP_MAX_ROUNDS = 20
export const SEND_RETRY_MAX = 2
export const RUN_POLL_MS = 2500
/**
 * flowgate.v02test.0067 #2: how often a call that waits for the Flow (a card's run) looks at the Flow's run again. The
 * Designer's own run lock (ConversationPanel `sourceLocked` going off) wakes it at once.
 */
export const FLOW_WAIT_POLL_MS = 5000
/** The Flow run statuses an edit / edit-once / execute chat waits through (server LOCKED: running, paused, stopping). */
const FLOW_RUN_LOCKED: ReadonlySet<string> = new Set(['running', 'paused', 'stopping'])
/** How a start of the chat's AI ended (0067 #2: the Flow wait reads it). */
type StartOutcome = 'started' | 'adopted' | 'flow' | 'failed' | 'stopped' | 'skipped'
/** 0067 #2: the call a 409 `run_in_progress` adopted a run for — used when that run turns out to be a card's. */
interface AdoptedFor {
  providerId: string
  providerOrigin?: ProviderOrigin
  forSeq: number | null
}
export const RUN_POLL_MAX = 480
export const FINAL_TURN_READ_ATTEMPTS = 3
// T-A2 (NR ⑤): the activity read after a run ended is tried as often as its final turn read.
export const FINAL_ACTIVITY_READ_ATTEMPTS = FINAL_TURN_READ_ATTEMPTS
// T-A2 (NR ②): the shortest gap between two catch-ups started by coming back to the panel.
export const REVISIT_CATCHUP_MIN_MS = 3000
export const RUN_HISTORY_INITIAL_LIMIT = 20
export const RUN_HISTORY_MAX_LIMIT = 100 // server services/ai_invoke/runtime.py
export const RUN_HISTORY_DETAIL_LIMIT = 50 // sequential reads: concurrency = 1
// a run adopted before the server has registered it (409 right after the
// lease, or a /start that timed out) reads 404 for a while; it is polled this long before giving up.
export const RUN_ADOPT_GRACE_MS = 60_000
// a /start that got no answer (or 409 `start_pending`: the server is still admitting that same
// press) is sent again with the same client_request_id, RUN_POLL_MS apart, for at most START_RECOVERY_MS (a group's
// first source sync can hold admission for minutes) and at most START_RESEND_MAX times (what bounds it under a test
// clock). The server answers a known press with the run it admitted, so a resend never starts a second run.
export const START_RESEND_MAX = 120
export const START_RECOVERY_MS = 300_000
// the chat's active run looked up when a chat opens is asked this often, RUN_POLL_MS apart,
// when the query itself fails; a run missed then would otherwise go untracked until the next signal.
export const ACTIVE_RUN_ADOPT_ATTEMPTS = FINAL_TURN_READ_ATTEMPTS

/**
 * what a signal (a server event, a stream reconnect, coming back to the panel) says may have
 * changed in the open chat: `run` its active run (adopt it and poll), `turns` its messages after the last one shown,
 * `activities` its command requests and run changes, `history` the terminal state of runs that ended unseen.
 */
export interface ChatRefresh {
  revised?: boolean
  run?: boolean
  turns?: boolean
  activities?: boolean
  history?: boolean
}

/** Everything: a reconnect or a return to the panel, after which any of it may be missing. */
export const FULL_CHAT_REFRESH: Readonly<Required<ChatRefresh>> = Object.freeze({ revised: true, run: true, turns: true, activities: true, history: true })

/** The union of two refresh requests (null: none yet). */
export function mergeChatRefresh(a: ChatRefresh | null, b: ChatRefresh): ChatRefresh {
  return {
    revised: !!(a?.revised || b.revised),
    run: !!(a?.run || b.run),
    turns: !!(a?.turns || b.turns),
    activities: !!(a?.activities || b.activities),
    history: !!(a?.history || b.history),
  }
}

type LoadStatus = 'idle' | 'loading' | 'ready' | 'error'

export type { ProviderOrigin }
export type { FollowUpView }

/**
 * whether the open chat's AI is settled. 'loading' = its stored pick is still being read (and
 * this screen has none of its own): sending waits. 'error' = that read failed: sending waits, the composer says why
 * and offers another try — the AI is never swapped for my default without a word.
 */
export type ChatProviderStatus = 'ready' | 'loading' | 'error'

/** Inline feedback line (the part opens no dialog — the requirement: chat stays dialog-free). */
export interface ConversationNotice {
  id: number
  tone: StatusTone
  /** `gui.conversation.notice.<code>` */
  code: string
  detail: string | null
}

export interface ConversationState {
  myParticipantKey: string | null
  scope: ConversationScope | null
  chats: ChatSummary[]
  chatsStatus: LoadStatus
  chatsError: string | null
  activeChatId: string | null
  turnsStatus: LoadStatus
  turnsError: string | null
  turns: ConversationTurn[]
  pending: PendingTurn[]
  activities: ConversationActivity[]
  participants: ConversationParticipant[]
  headSeq: number
  readSeq: number
  hasMoreBefore: boolean
  loadingOlder: boolean
  providers: ChatProvider[]
  providersStatus: LoadStatus
  /** my default AI as the providers call names it (null = none); the AI picker lists it first (v02test.0096). */
  defaultProviderId: string | null
  /** the open chat's AI (each chat keeps its own; a new chat starts on my default AI). */
  selectedProviderId: string
  /** how `selectedProviderId` was chosen (sent with the AI call). */
  providerOrigin: ProviderOrigin
  /** whether the open chat's AI is settled (sending waits until 'ready'). */
  chatProviderStatus: ChatProviderStatus
  /** why the open chat's stored AI could not be read ('error'); null otherwise. */
  chatProviderError: string | null
  /** seq of the message the open chat's AI context starts from; null = no checkpoint. */
  checkpointSeq: number | null
  /** 'include' = the AI context starts at that message, 'exclude' = at the next one; null without a checkpoint. */
  checkpointKind: CheckpointKind | null
  savingCheckpoint: boolean
  settings: ChatSettings
  savingSettings: boolean
  pendingSourceMode: SourceAccessMode | null
  sending: boolean
  creatingChat: boolean
  renaming: boolean
  runId: string | null
  /**
   * D: what the one run in progress line shows while `runId` is set — the AI connection name
   * and the read / edit access, from the call itself first and then from the server's run detail (the applied value).
   */
  runDisplay: RunDisplay | null
  cancelling: boolean
  /** Command ids whose decision is in flight. */
  deciding: string[]
  /** Invalidates panel-owned change windows whenever clearChat resets this chat lifetime. */
  changeWindowEpoch: number
  copyingMention: boolean
  /** Text of a mention copy that did not reach the clipboard (inline manual copy, 0240). */
  manualCopyText: string | null
  notice: ConversationNotice | null
}

export interface CreatedChat {
  status: 'created'
  chatId: string
  scope: ConversationScope
  draftIntentId: string | null
  createIntentId: string
}
/**
 * what `send` addresses — the chat just made by a first send (`CreatedChat`), the AI the
 * message is pinned to (`providerId`), both, or neither (the open chat on the current selection).
 * `sendAction` is the send-time action read when the user pressed send (the first message of a
 * new chat: before the chat was created, while the screen still showed its Flow); absent = the current setting.
 */
// B: `stopAi` -- the user pressed stop while this message's chat was still being created; the
// message is stored and its AI call is not started.
// `heldSendId` -- the bubble shown for this first message since the press of send (holdFirstSend):
// it is sent as that message, with the idempotency key it was given then.
// `providerOrigin` -- how `providerId` was chosen, pinned with it.
interface SendPins { providerId?: string; providerOrigin?: ProviderOrigin; sendAction?: SendAction; stopAi?: boolean; heldSendId?: string }
/**
 * B: the stop button of the composer from the press of send on. 'available' = it can be pressed
 * (the message is being stored, the AI call is starting or running), 'requested' = a stop was asked and is under way,
 * 'none' = nothing to stop.
 */
export type StartStopState = 'none' | 'available' | 'requested'
export type SendTarget = (CreatedChat & SendPins) | SendPins
export type CreateChatResult = CreatedChat | { status: 'cancelled' | 'failed'; chatId: string | null; scope: ConversationScope | null; draftIntentId: string | null; createIntentId: string | null }
export interface CreateChatContext {
  draftIntentId: string
  createIntentId: string
  isCurrent(): boolean
  onCreated(result: CreatedChat): void
  onLoading?(): void
  trace?: SubmissionTrace
  /** the first message held for this draft (holdFirstSend); handed over to the chat made. */
  heldSendId?: string
  /**
   * the AI picked in the draft when send was pressed. It is stored as the new chat's pick as soon
   * as the chat exists — also when the screen moved on meanwhile. Absent: the selection at the start of createChat.
   */
  providerId?: string
}

/** the first message of a new chat, held from the press of send on (before its chat exists). */
export interface FirstSendHold {
  /** The draft intent (chatStart.draftIntentId) the message was written in. */
  intentId: string
  /** The create intent its chat is made with (used only when the draft holds no bubble for this text yet). */
  createIntentId: string
  body: string
  providerId: string
  /** how `providerId` was chosen. */
  providerOrigin?: ProviderOrigin
  sendAction: SendAction
  /** ids of the message images the first message carries. */
  images?: string[]
  /** Id of the voice recording the first message carries. */
  audio?: string
}

export interface ConversationSession {
  readonly state: DeepReadonly<ConversationState>
  readonly activeChat: ComputedRef<DeepReadonly<ChatSummary> | null>
  readonly timeline: ComputedRef<TimelineItem[]>
  readonly running: ComputedRef<boolean>
  /**
   * flowgate.v02test.0067 #46: the open chat's messages waiting for the answer after the current one (null: none, or
   * no run to wait for). Card 3 puts its [지금 멈추고 다시 답하기] next to this line; card 4 waits on it for a Flow run.
   */
  readonly followUp: ComputedRef<FollowUpView | null>
  /**
   * flowgate.v02test.0067 #2: the open chat last saw its Flow's Graph run running / paused / stopping (from a refused
   * call or the Flow wait's reads). The panel shows «플로우 실행 중» from this and the Designer's run lock.
   */
  readonly flowRunning: ComputedRef<boolean>
  /** B: the stop button's state for the open chat (see StartStopState). */
  readonly startStop: ComputedRef<StartStopState>
  readonly hasProviders: ComputedRef<boolean>
  readonly submission: ComputedRef<SubmissionPhase | null>
  readonly supportsActivities: boolean
  /** Title-only lifetime/revision guard; no second title store. */
  readonly titleGuard: DeepReadonly<{ disposed: boolean; revision: number; listRevision: number; userId: string }>
  titleRevision(chatId: string): number

  setScope(scope: ConversationScope | null): Promise<void>
  /** Settles once the provider list of the current scope has loaded (or failed to). */
  providersLoaded(): Promise<void>
  reloadChats(trace?: SubmissionTrace): Promise<void>
  /**
   * B3: reads the chat list again only when its last read failed (a dropped connection, a
   * server restart). Called on signals that the connection is back — the event stream reconnected, the browser is
   * online again, the tab is shown again. Any other list state is left alone, so these signals cost nothing.
   */
  recoverChatList(): Promise<void>
  /**
   * 0060: sends again, one by one, the open chat's messages whose last try got no answer or a 5xx (a dropped
   * connection, a server or DB restart) — under their own idempotency key, so one the server did store is not stored
   * twice. Refused messages (4xx) stay with their reason and retry. Called when the connection is back.
   */
  resendInterrupted(): Promise<void>
  selectChat(chatId: string, trace?: SubmissionTrace): Promise<void>
  renameActiveChat(title: string): Promise<boolean>
  createChat(title: string, options?: CreateChatOptions): Promise<boolean>
  createChat(title: string, options: CreateChatOptions | undefined, context: CreateChatContext): Promise<CreateChatResult>
  /** Leaves the open chat for an unsaved new one: nothing exists until its first send. */
  startDraft(): void
  /**
   * the draft intent the composer writes in (chatStart.draftIntentId). While no chat is open the
   * timeline shows the first messages held for it (holdFirstSend).
   */
  showDraft(intentId: string | null): void
  /**
   * shows the first message of a new chat at once — before its chat is created — as a bubble
   * marked Sending, and keeps it in this browser until the server answers (F5). Keyed by user x Flow x draft intent;
   * createChat hands it over to the chat it made and `send` sends it there with the key it was given now. The same
   * text held already in this draft (a failed try) is reused, with its key and create intent. Null: nothing to hold.
   */
  holdFirstSend(hold: FirstSendHold): { localId: string; createIntentId: string } | null
  /**
   * the draft intent of the current Flow whose first message an earlier page (F5, a closed panel)
   * left unconfirmed — the newest one — so the composer reopens that draft; null when none.
   */
  heldDraftIntent(): string | null
  /** Shows a title the server already stored (the AI title of a new chat). */
  setChatTitle(chatId: string, title: string, marker?: ChatAutoTitle): void
  loadOlder(trace?: SubmissionTrace): Promise<void>
  catchUp(): Promise<void>
  /**
   * brings the open chat back in line with the server after a signal (default: everything).
   * One recovery runs at a time: a signal while it runs is merged into one more round after it, so nothing asked for
   * is dropped and nothing is read twice side by side. A run already polled is not read beside its poll: the poll's
   * wait is cut short instead. While the chat is still opening, or a message of it is being sent, the request waits
   * and runs right after (a turn read then could show the message twice: once sending, once stored).
   * ③: a chat whose first read failed (turnsStatus 'error') is opened again instead, the
   * way its [다시 시도] does (selectChat of the same chat), so a reconnect, online or a return to the panel brings it
   * back without a page reload.
   */
  recover(parts?: ChatRefresh): Promise<void>
  /**
   * the AI of the message is pinned when it is sent: `target.providerId` when given (the first
   * message of a new chat, whose AI was chosen before the chat was created), else the current selection.
   */
  send(text: string, target?: SendTarget, trace?: SubmissionTrace, snapshot?: DraftSendSnapshot): Promise<boolean>
  retry(localId: string): Promise<boolean>
  reportRead(seq: number): Promise<void>
  decideCommand(commandId: string, decision: CommandDecision): Promise<void>
  /** Picks the open chat's AI and stores it as that chat's pick (a draft keeps it for the chat its first send makes). */
  selectProvider(providerId: string): void
  /** reads the open chat's stored AI again after the read failed (chatProviderStatus 'error'). */
  retryChatProvider(): void
  /**
   * the open chat's checkpoint: send from message `seq` ('include') or from the next one
   * ('exclude'); null clears it. Applied while the context setting is "체크포인트 사용".
   */
  setCheckpoint(seq: number | null, kind?: CheckpointKind): Promise<void>
  /** Whether the source keeps per-chat settings (AI pick, context checkpoint). */
  readonly supportsChatDocSettings: boolean
  invokeAi(): Promise<void>
  /**
   * Stops the open chat's AI call wherever it is: while its message is being stored the
   * message is kept and the call is not started; while the call is starting the press is stopped by its request id
   * (the run id is not known yet); a running call is cancelled by its run id.
   */
  stopRun(): Promise<void>
  /**
   * flowgate.v02test.0067 card 3 — [지금 멈추고 다시 답하기]: stops the open chat's run the way [중지] does and, once
   * the stop is confirmed (the run has ended, not before), calls the AI once more; that call reads the waiting messages
   * too. Only while a message waits (`followUp`); pressing it again meanwhile does nothing. A refused stop leaves the
   * run and the waiting messages as they were.
   */
  replyNow(): Promise<void>
  /**
   * flowgate.v02test.0067 #2: [중지] of the «카드 실행이 끝나면 이어서 답합니다» line — gives up the wait only (the
   * messages stay stored, no call follows). The card's run goes on: nothing is sent to the Flow.
   */
  cancelFlowWait(): void
  /** flowgate.v02test.0067 #2: the Flow's run lock went off (the Designer saw it): a waiting call looks again now. */
  wakeFlowWait(): void
  /** Resolves the chat mention; the screen writes it to the clipboard (it owns the click). */
  issueMention(): Promise<string | null>
  setManualCopyText(text: string | null): void
  mutateTurn(seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version?: number): Promise<void>
  saveSettings(patch: ChatSettingsPatch): Promise<boolean>
  setSourceMode(mode: SourceAccessMode): Promise<void>
  /** Adds an activity pushed by the container or the source (upsert by id). */
  pushActivity(activity: ConversationActivity): void
  /** Shows the inline notice line (`gui.conversation.notice.<code>`). */
  notify(tone: StatusTone, code: string, detail?: string | null): void
  dismissNotice(): void
  dispose(): void
}

export interface ConversationSessionOptions {
  source?: ConversationSource
  /** Wait between AI-run polls; tests replace it. */
  sleep?: (ms: number) => Promise<void>
  /** Called with `{ auto: true }` after a send whose send action is copy_mention. */
  onAutoCopyMention?: () => void
}

/**
 * (WP answer 2): the server refused an edit / edit-once source access because the Flow's Graph
 * run is running, paused or stopping (409 `graph_run_locked`).
 */
function isSourceLocked(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.code === 'graph_run_locked'
}

/** the request got no answer (timeout / network); the server may still have acted. */
function isNoResponse(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status === null
}

/** the server is still admitting the first request of this same press; ask again shortly. */
function isStartPending(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status === 409 && error.code === 'start_pending'
}

/** one id per AI-call press (`client_request_id`, 8..200 of [A-Za-z0-9._:-]). */
function newStartRequest(): string {
  const random = globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  return `run-${random}`
}

/** a fresh create intent id (`client_request_id`, 8..200 of [A-Za-z0-9._:-]). */
function newCreateIntent(): string {
  const random = globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  return `chat-${random}`
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

/** B: the server stopped this press before it started anything (409 `start_cancelled`). */
function isStartCancelled(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status === 409 && error.code === 'start_cancelled'
}

// B: a stop pressed while the AI call was starting is kept in this tab's sessionStorage until the
// server answered it, so an F5 in between still delivers it (the server keeps the stop under the press's request id).
const START_STOPS_KEY = 'flowgate.conversation.startStops' // fg-legacy-ref: storage-key (stored browser key, not a module path; renaming drops pending stops)
const START_STOP_TTL_MS = 30 * 60 * 1000
interface StoredStartStop { userId: string; chatId: string; requestId: string; at: number }

function readStartStops(): StoredStartStop[] {
  try {
    const raw = globalThis.sessionStorage?.getItem(START_STOPS_KEY)
    const list: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(list)) return []
    return list.filter((e): e is StoredStartStop => !!e && typeof e.userId === 'string' && typeof e.chatId === 'string' &&
      typeof e.requestId === 'string' && typeof e.at === 'number' && Date.now() - e.at < START_STOP_TTL_MS)
  } catch {
    return []
  }
}

function writeStartStops(list: StoredStartStop[]): void {
  try {
    if (list.length) globalThis.sessionStorage?.setItem(START_STOPS_KEY, JSON.stringify(list))
    else globalThis.sessionStorage?.removeItem(START_STOPS_KEY)
  } catch {
    // Storage unavailable: the stop still goes out now; only the F5 replay is lost.
  }
}

function rememberStartStop(entry: StoredStartStop): void {
  writeStartStops([...readStartStops().filter((e) => e.requestId !== entry.requestId), entry])
}

function forgetStartStop(requestId: string): void {
  writeStartStops(readStartStops().filter((e) => e.requestId !== requestId))
}

// every send the server has not confirmed yet is kept in this browser's localStorage, per signed-in
// user and project, until the server answers it: an F5 or a closed panel no longer loses it. A new session of the same
// user restores the entries of the Flow it opens: a message whose chat exists and that was still on its way is shown
// Sending and sent again with the SAME idempotency key (the server answers a stored turn by that key, never a second
// one); a message whose sending had already failed comes back as the failed bubble with its retry; the first message
// of a chat never confirmed made comes back as a failed bubble in its draft — a reload never creates a chat by itself.
// An entry goes once the server stored the message, or refused it for good (400 / 404 / 409 / 422: the failed bubble
// stays on screen with its same-key retry). Another user's session never reads them; entries older than OUTBOX_TTL_MS
// are dropped.
export const OUTBOX_TTL_MS = 24 * 60 * 60 * 1000
const OUTBOX_LIMIT = 50
const OUTBOX_KEY = /^flowgate\.user\..+\.chat\.outbox\./
/** A send's state when it was last written: creating / loading its chat (first message), sending, failed. */
export type StoredSendPhase = SubmissionPhase['phase']
export interface StoredSend {
  localId: string
  idempotencyKey: string
  body: string
  basedOnSeq: number
  /** The bubble's time (ISO); the TTL counts from it. */
  createdAt: string
  projectId: string
  groupId: string
  /** The chat it goes to; null while that chat is not made (a first message, then `intentId` is its draft). */
  chatId: string | null
  intentId: string | null
  createIntentId: string | null
  phase: StoredSendPhase
  providerId: string
  sendAction?: SendAction
  /** ids of the message images the message carries (sent again with the same key after F5). */
  images?: string[]
  /** Id of the voice recording the message carries (sent again with the same key after F5). */
  audio?: string
}

export function outboxStorageKey(userId: string, projectId: string): string {
  return `flowgate.user.${userId}.chat.outbox.${encodeURIComponent(projectId)}`
}

function validStoredSend(value: unknown): value is StoredSend {
  const e = value as Partial<StoredSend> | null
  return !!e && typeof e.localId === 'string' && typeof e.idempotencyKey === 'string' && !!e.idempotencyKey &&
    typeof e.body === 'string' && !!e.body.trim() && typeof e.basedOnSeq === 'number' && typeof e.createdAt === 'string' &&
    typeof e.projectId === 'string' && typeof e.groupId === 'string' && (e.chatId === null || typeof e.chatId === 'string') &&
    (e.intentId === null || typeof e.intentId === 'string') && (e.chatId !== null || !!e.intentId) &&
    ['creating', 'loading', 'sending', 'failed'].includes(e.phase as string) && typeof e.providerId === 'string'
}

function storedFresh(entry: StoredSend, now: number): boolean {
  const at = Date.parse(entry.createdAt)
  return Number.isFinite(at) && now - at < OUTBOX_TTL_MS
}

function writeStoredList(key: string, list: StoredSend[]): void {
  try {
    if (list.length) localStorage.setItem(key, JSON.stringify(list.slice(-OUTBOX_LIMIT)))
    else localStorage.removeItem(key)
  } catch {
    // Storage unavailable or full: the send still goes out now; only the F5 restore is lost.
  }
}

/** The valid, unexpired entries under `key`; anything else found there is dropped from storage. */
function readStoredList(key: string, now = Date.now()): StoredSend[] {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    const list = Array.isArray(parsed) ? parsed : []
    const kept = list.filter((e): e is StoredSend => validStoredSend(e) && storedFresh(e, now))
    if (kept.length !== list.length) writeStoredList(key, kept)
    return kept
  } catch {
    writeStoredList(key, [])
    return []
  }
}

export function readStoredSends(userId: string, projectId: string, now = Date.now()): StoredSend[] {
  return readStoredList(outboxStorageKey(userId, projectId), now)
}

function keepStoredSend(userId: string, entry: StoredSend): void {
  const key = outboxStorageKey(userId, entry.projectId)
  writeStoredList(key, [...readStoredList(key).filter((e) => e.localId !== entry.localId), entry])
}

function patchStoredSend(userId: string, projectId: string, localId: string, patch: Partial<Pick<StoredSend, 'chatId' | 'phase' | 'basedOnSeq'>>): void {
  const key = outboxStorageKey(userId, projectId)
  const list = readStoredList(key)
  if (list.some((e) => e.localId === localId)) writeStoredList(key, list.map((e) => e.localId === localId ? { ...e, ...patch } : e))
}

function forgetStoredSend(userId: string, projectId: string, localId: string): void {
  const key = outboxStorageKey(userId, projectId)
  const list = readStoredList(key)
  if (list.some((e) => e.localId === localId)) writeStoredList(key, list.filter((e) => e.localId !== localId))
}

/** Drops the expired entries of every user of this browser (each user's list is otherwise read only by that user). */
export function sweepStoredSends(now = Date.now()): void {
  try {
    const keys: string[] = []
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i)
      if (key && OUTBOX_KEY.test(key)) keys.push(key)
    }
    for (const key of keys) readStoredList(key, now)
  } catch {
    // Best effort.
  }
}

/** the server refused this message for good; resending it (now or after F5) cannot help. */
function isTerminalSendFailure(failure: SendFailure): boolean {
  return failure.status != null && [400, 404, 409, 422].includes(failure.status)
}

/** 0060: the try got no answer or the server was failing — the same message may simply be sent again. */
export function isInterruptedSendFailure(failure: SendFailure | null | undefined): boolean {
  return !!failure && !isTerminalSendFailure(failure) && (failure.status == null || failure.status >= 500)
}

/**
 * two sends are the same message only when the text AND the image list (ids, in order) are the
 * same. The same idempotency key may only go out again with the images it first went with (the server refuses a key
 * reused with other images), so a failed bubble is reused only for an equal image list.
 */
function sameImageIds(a: readonly string[] | undefined, b: readonly string[] | undefined): boolean {
  const left = a ?? []
  const right = b ?? []
  return left.length === right.length && left.every((id, index) => id === right[index])
}

/** Like the images: a key may only go out again with the voice recording it first went with. */
function sameAudio(a: string | undefined, b: string | undefined): boolean {
  return (a ?? '') === (b ?? '')
}

/** the server refused to make the chat for good (also the readOnly meanings: 403, disposed). */
function isTerminalCreateFailure(error: unknown): boolean {
  return error instanceof ConversationRequestError && error.status !== null &&
    ([400, 403, 404, 409, 422].includes(error.status) || error.code === 'conversation_group_disposed')
}

/** B: the AI-call press whose /start has not named its run yet. */
interface LiveStart {
  chatId: string
  requestId: string
  /** A stop was sent for this press. */
  stopRequested: boolean
  /** The server answered that nothing was or will be started: the press is over. */
  stopped: boolean
}

export function createConversationSession(options: ConversationSessionOptions = {}): ConversationSession {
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
  // The draft intent the composer shows while no chat is open (chatStart).
  let shownDraftIntent: string | null = null
  function visibleKey(): string | null {
    if (state.activeChatId !== null) return ownerKey(state.activeChatId)
    return state.scope && shownDraftIntent ? draftOwnerKey(state.scope, draftUserId(), shownDraftIntent) : null
  }
  const visibleOwner = (key: string) => visibleKey() === key
  function visiblePending(): PendingTurn[] {
    const key = visibleKey()
    return key ? outbox.get(key) ?? [] : []
  }
  // the unconfirmed sends of this session and where they are kept in this browser (local id ->
  // owner). An entry's user is the one who sent it; only that user's storage is ever written for it.
  interface SendOwner { userId: string; projectId: string; groupId: string; chatId: string | null; intentId: string | null; createIntentId: string | null }
  const sendOwners = new Map<string, SendOwner>()
  function storedOf(item: PendingTurn, owner: SendOwner, phase: StoredSendPhase): StoredSend {
    return {
      localId: item.localId, idempotencyKey: item.idempotencyKey, body: item.body, basedOnSeq: item.basedOnSeq, createdAt: item.createdAt,
      projectId: owner.projectId, groupId: owner.groupId, chatId: owner.chatId, intentId: owner.intentId, createIntentId: owner.createIntentId,
      phase, providerId: item.providerId, ...(item.sendAction ? { sendAction: item.sendAction } : {}),
      ...(item.images?.length ? { images: [...item.images] } : {}),
      ...(item.audio ? { audio: item.audio } : {}),
    }
  }
  /** Writes the send as `phase` (starting to keep it when this session did not yet). */
  function persistSend(item: PendingTurn, scope: ConversationScope, chatId: string | null, intentId: string | null, phase: StoredSendPhase): void {
    let owner = sendOwners.get(item.localId)
    if (!owner) {
      owner = { userId: draftUserId(), projectId: scope.projectId, groupId: scope.groupId, chatId, intentId, createIntentId: item.createIntentId ?? null }
      sendOwners.set(item.localId, owner)
    } else if (chatId !== null) owner.chatId = chatId
    if (disposed || owner.userId !== draftUserId()) return
    keepStoredSend(owner.userId, storedOf(item, owner, phase))
  }
  /**
   * A new phase of a kept send. Not written once the session is gone or another user signed in: what stopped the send
   * then is not the server's answer, so the entry stays as it was and that user's next session sends it again.
   */
  function storeSendPhase(localId: string, phase: StoredSendPhase): void {
    const owner = sendOwners.get(localId)
    if (!owner || disposed || owner.userId !== draftUserId()) return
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
    stoppedSends.delete(localId)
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
  let disposed = false
  // Bumped on every scope / chat switch; a response for an older generation is dropped.
  let scopeGen = 0
  let chatGen = 0
  // the create intent of the open draft (one per Flow + draft): kept across its failed tries.
  let createIntent: { key: string; scopeGen: number; chatGen: number } | null = null
  let createOperation = 0
  let providersProject: string | null = null
  let providersDefaultId: string | null = null
  // the project whose AI list is the one shown (null: none yet, or its read failed).
  let providersShownProject: string | null = null
  // each chat's AI pick as last read or picked on this screen (key: ownerKey).
  // with how it was chosen. A chat found here opens on it at once (sending need not wait).
  interface ChatPick { providerId: string; origin: ProviderOrigin }
  const chatProviders = new Map<string, ChatPick>()
  // settles once the open chat's first turn pages were read (or failed): the AI that last
  // answered in it is known then.
  let openTurnsRead: Promise<void> = Promise.resolve()
  // the chat that was open when the scope went away (null): the same Flow coming back reopens
  // it instead of the newest chat (a Designer panel that blinks must not change the chat or its AI).
  let parkedChat: { userId: string; projectId: string; groupId: string; chatId: string } | null = null
  let providersRequest = 0
  let providersLoad: Promise<void> = Promise.resolve()
  let noticeSeq = 0
  let chatsRequest = 0
  const unlistedChats = new Map<string, ChatSummary>()
  const titleGuard = reactive({ disposed: false, revision: 0, listRevision: 0, userId: draftUserId() })
  const titleRevisions = new Map<string, number>()
  const manualTitlesPending = new Set<string>()
  function titleRevision(chatId: string): number { return titleRevisions.get(chatId) ?? 0 }
  function touchTitle(chatId: string): void { titleRevisions.set(chatId, ++titleGuard.revision) }
  const titleTerminal = (chat: ChatSummary) => ['done', 'manual', 'failed'].includes(chat.autoTitle?.state ?? '')
  let unsubscribe: (() => void) | null = null
  // Highest read seq already reported for the active chat; it belongs to that chat and is
  // reset with it (clearChat), so another chat's position never suppresses a report.
  let reportedRead = 0
  // Activity reads are numbered. An answer older than one already applied is dropped, and so
  // is every read started before a decision answered: it may still show the request pending.
  let activityReads = 0
  let activityApplied = 0
  let activityStaleUpTo = 0
  // Rebuilt from the server on every entry; this cache only supports a later catch-up repair.
  const terminalRuns = new Map<string, AiRunState>()
  const runChecks = new Map<string, number>()
  const settingsRefreshedRuns = new Set<string>()
  // A: a final read starts at seq 0 to look for a run's reply, but turns older than the oldest
  // one on screen are never merged into the list (that put the whole chat on screen right after it opened and left
  // nothing for scrolling up to load). What such a read saw is kept here only as evidence of a stored reply.
  const offscreenReplies = new Set<string>()
  let offscreenUnattributed = false
  let trackedRunId: string | null = null
  let historyRequest = 0
  // the poll of the tracked run (pollRun). A signal sets `due` and calls `wake`, so the
  // poll's next tick reads now instead of after the rest of its RUN_POLL_MS wait (a signal during a tick makes the
  // next wait none). Exactly one per chat generation: clearChat wakes and drops it, and pollRun refuses a second
  // poll of the run it already polls.
  interface LivePoll { chatId: string; gen: number; runId: string; due: boolean; wake: (() => void) | null }
  let livePoll: LivePoll | null = null
  // the recovery running for the open chat, with what was asked for while it runs.
  interface Recovery { chatId: string; gen: number; wanted: ChatRefresh | null; done: Promise<void> }
  let recovery: Recovery | null = null
  // a recovery asked for while the chat was opening or one of its messages was being sent.
  let deferredRefresh: { gen: number; parts: ChatRefresh } | null = null


  const activeChat = computed(() => state.chats.find((c) => c.id === state.activeChatId) ?? null)
  // D: while a run goes on, ONE status line says which AI runs it and with which access. It is
  // untimed — the newest thing in the chat, after every turn — and goes the moment the run ends (runId null), when the
  // run's own result lines take over.
  const timeline = computed(() => {
    const display = state.runId !== null ? state.runDisplay : null
    // flowgate.v02test.0029 / 0067 #46: a person's message sent with [AI 호출] while the AI was answering waits ("대기")
    // for the answer that follows the current one, and one untimed line after every entry says so (with how many wait).
    const view = followUp.value
    const activities = display || view
      ? [...state.activities, ...(display ? [runLine(display)] : []), ...(view ? [followUpLine(view)] : [])]
      : state.activities
    const items = buildTimeline(state.turns, activities, state.pending, state.readSeq)
    if (!view) return items
    const waiting = new Set(view.waitingSeqs)
    return items.map((item) => item.kind === 'message' && !item.pending && !item.failed && item.turn.speaker === 'user' &&
      waiting.has(item.turn.seq) ? { ...item, waiting: true } : item)
  })
  const running = computed(() => state.runId !== null)
  /**
   * flowgate.v02test.0067 #46 — the follow-up ("이어서 답하기"), judged from the chat, not from the screen.
   *
   * A message sent with [AI 호출] while the chat's AI answers is stored at once; its AI call is not started next to
   * the running one (one run per chat). It is marked instead (followUps.ts: kept in this browser per user and chat, so
   * F5, another chat or Flow and another tab of this browser keep it) and, once the run has ended, ONE call answers
   * every waiting message — on the AI of the latest one. The same happens to a message whose call met another tab's
   * run (409 run_in_progress): that run is followed and judged when it ends. When the run ends:
   *   - stopped ([중지]) or failed (or its end could not be confirmed): no call; the marks go, the messages stay —
   *     except a stop made by [지금 멈추고 다시 답하기] (card 3: the marks carry `replyNow`), which is called for as if
   *     the run had ended done: the stop and the new call are one act;
   *   - done: the marks an AI answer has read since (`based_on_seq`, else `stale_since_seq`) go; the rest are called
   *     for once (`auto`) — a follow-up that ends without covering them does not call again (no loop).
   * Opening a chat whose run ended meanwhile (F5, back from another chat) judges the same way from its last run.
   */
  const followUpMarks = ref<{ chatId: string | null; marks: FollowUpMark[] }>({ chatId: null, marks: [] })
  // how the open chat's last run ended, noted right before its runId goes to null (read by the watch below).
  let runEnd: { chatId: string; gen: number; end: RunEnd } | null = null
  const followUp = computed<FollowUpView | null>(() => {
    const chatId = state.activeChatId
    const shown = followUpMarks.value
    if (!chatId || shown.chatId !== chatId || !shown.marks.length) return null
    const waiting = waitingFollowUps(state.turns, shown.marks)
    if (!waiting.length) return null
    const waitingSeqs = waitingMessageSeqs(state.turns, shown.marks)
    // 0067 #2: a call refused for the Flow waits with no run of the chat at all (and keeps waiting while its retry starts).
    if (waiting.some((m) => m.flow)) {
      return { chatId, reason: 'flow_run', waitingSeqs, count: waitingSeqs.length, stopping: false, editsFiles: false }
    }
    if (state.runId === null) return null
    return {
      chatId, reason: 'run', waitingSeqs, count: waitingSeqs.length,
      stopping: replyNowRequested(state.turns, shown.marks),
      // the run's own access once its detail is read; before that (an adopted run, F5) the chat's mode, the safe side.
      editsFiles: (state.runDisplay?.access ?? accessOfMode(state.settings.sourceAccessMode)) === 'read_write',
    }
  })

  function followUpLine(view: FollowUpView): StatusActivity {
    return {
      kind: 'status', id: 'local-status-follow-up', chatId: view.chatId, createdAt: null, tone: 'info',
      code: view.reason === 'flow_run' ? 'follow_up_flow_waiting' : 'follow_up_waiting',
      text: view.count > 0 ? String(view.count) : null,
    }
  }

  /** Reads the open chat's marks again (its chat opened, or another tab changed them). */
  function refreshFollowUps(chatId: string): void {
    if (disposed || state.activeChatId !== chatId) return
    followUpMarks.value = { chatId, marks: readFollowUps(draftUserId(), chatId) }
  }

  function storeFollowUps(chatId: string, marks: FollowUpMark[]): void {
    writeFollowUps(draftUserId(), chatId, marks)
    if (!disposed && state.activeChatId === chatId) followUpMarks.value = { chatId, marks }
  }

  /** Marks one message sent with [AI 호출] as waiting for the chat's next answer. */
  function queueFollowUp(chatId: string, seq: number, providerId: string, providerOrigin?: ProviderOrigin): void {
    if (!providerId) return
    const mark: FollowUpMark = { seq, providerId, at: Date.now(), ...(providerOrigin ? { providerOrigin } : {}) }
    storeFollowUps(chatId, withFollowUp(readFollowUps(draftUserId(), chatId), mark))
  }

  function noteRunEnd(chatId: string, gen: number, end: RunEnd): void {
    runEnd = { chatId, gen, end }
  }

  function runEndOf(run: AiRunState): RunEnd {
    if (run.endReason === 'cancelled') return 'stopped'
    const succeeded = (run as { succeeded?: boolean | null }).succeeded
    if (run.status !== 'finished' || succeeded === false || finishedRunFailed(run.endReason, run.exitCode)) return 'failed'
    return 'done'
  }

  /** Judges the open chat's marks once its run has ended `end` (see above). */
  function settleFollowUp(chatId: string, gen: number, end: RunEnd): void {
    if (!isCurrentChat(chatId, gen) || running.value || state.turnsStatus !== 'ready') return
    const marks = readFollowUps(draftUserId(), chatId)
    if (!marks.length) {
      refreshFollowUps(chatId)
      return
    }
    const unanswered = waitingFollowUps(state.turns, marks)
    // 0067 #2: messages waiting for the Flow are called by the Flow wait, not by the end of the chat's own run.
    if (unanswered.some((m) => m.flow)) {
      void runFlowWait(chatId, gen)
      return
    }
    // card 3: a run stopped for [지금 멈추고 다시 답하기] is answered again; a failed one never is, and a [중지] pressed
    // by the person (which cleared the `replyNow` marks) is not.
    const waiting = end === 'done' || (end === 'stopped' && unanswered.some((m) => m.replyNow)) ? unanswered : []
    // the marks it calls for stay (as `auto`) until the next end: a mark is answered at most once automatically.
    storeFollowUps(chatId, withoutReplyNow(waiting).map((m) => ({ ...m, auto: true })))
    const latest = waiting.at(-1)
    if (latest) void startAiRun(latest.providerId, latest.providerOrigin, null)
  }

  /**
   * A chat opened (or reopened) with marks and no run going on: its run ended while this screen did not watch it. The
   * chat's last run decides — when it ended after the first waiting mark was queued (a minute of clock skew allowed).
   */
  async function settleFollowUpOnOpen(chatId: string, gen: number, ready: Promise<unknown>): Promise<void> {
    refreshFollowUps(chatId)
    if (!followUpMarks.value.marks.length) return
    await ready
    if (!isCurrentChat(chatId, gen) || running.value) return
    const marks = readFollowUps(draftUserId(), chatId)
    const waiting = waitingFollowUps(state.turns, marks)
    if (!waiting.length) {
      storeFollowUps(chatId, [])
      return
    }
    // 0067 #2: still waiting for the Flow (F5, back from another chat): the wait goes on here.
    if (waiting.some((m) => m.flow)) {
      void runFlowWait(chatId, gen)
      return
    }
    const since = Math.min(...waiting.map((m) => m.at)) - 60_000
    const ended = (run: AiRunState) => Date.parse(run.finishedAt ?? run.startedAt ?? '') || 0
    const last = [...terminalRuns.values()].sort((a, b) => ended(b) - ended(a))[0]
    settleFollowUp(chatId, gen, last && ended(last) >= since ? runEndOf(last) : 'done')
  }

  watch(() => state.runId, (runId) => {
    if (runId !== null) return
    const ended = runEnd
    runEnd = null
    if (ended) void Promise.resolve().then(() => settleFollowUp(ended.chatId, ended.gen, ended.end))
  })
  /**
   * flowgate.v02test.0067 #2 — an edit / edit-once / execute call while a card of the Flow runs.
   *
   * The server refuses it (409 `graph_run_locked` while the Flow's Graph run is running, paused or stopping; 409
   * `run_in_progress` while another run — a card's, or another chat's edit — holds the group's AI slot). That is no
   * error any more: the message is marked to wait for the Flow (`flow`, kept like every mark), the line says
   * «카드 실행이 끝나면 이어서 답합니다», and the open chat looks at the Flow's run every FLOW_WAIT_POLL_MS (or at once when
   * the Designer's run lock goes off). A paused / stopping run is waited through. Once the run is over ONE call answers
   * every waiting message; refused again, it waits again (no error, no count); failing otherwise, the wait ends with
   * the error like any call. [중지] on the line gives up the wait only — the card is never touched. Only the open chat
   * waits actively; another chat's marks wait in storage and its wait goes on once it is opened.
   */
  const flowRunSeen = ref<{ chatId: string | null; locked: boolean }>({ chatId: null, locked: false })
  // only while the open chat waits for its Flow: otherwise the Designer's own run lock tells it (ConversationPanel).
  const flowRunning = computed(() => flowRunSeen.value.chatId !== null && flowRunSeen.value.chatId === state.activeChatId &&
    flowRunSeen.value.locked && followUp.value?.reason === 'flow_run')
  let flowWait: { chatId: string; gen: number; wake: (() => void) | null; due: boolean } | null = null

  const flowIdOf = (chatId: string) => chatId.split('.').slice(0, 3).join('.')

  function noteFlowRun(chatId: string, status: string | null): void {
    flowRunSeen.value = { chatId, locked: !!status && FLOW_RUN_LOCKED.has(status) }
  }

  /** The chat's call met the Flow: its message (and the ones this call answered) wait for the Flow from now on. */
  function enterFlowWait(chatId: string, gen: number, providerId: string, providerOrigin: ProviderOrigin | undefined,
    forSeq: number | null, flowLocked: boolean): void {
    const onScreen = isCurrentChat(chatId, gen)
    // a bare [AI 호출] names no message: it waits to answer the chat as it stands (its latest turn).
    const seq = forSeq ?? (onScreen ? state.turns.at(-1)?.seq ?? null : null)
    const mark: FollowUpMark | null = seq !== null && providerId
      ? { seq, providerId, at: Date.now(), flow: true, ...(providerOrigin ? { providerOrigin } : {}) }
      : null
    storeFollowUps(chatId, withFlowWait(onScreen ? state.turns : [], readFollowUps(draftUserId(), chatId), mark))
    if (flowLocked) noteFlowRun(chatId, 'running')
    if (onScreen) void runFlowWait(chatId, gen)
  }

  function wakeFlowWait(): void {
    const wait = flowWait
    if (!wait) return
    wait.due = true
    wait.wake?.()
  }

  function cancelFlowWait(): void {
    const chatId = state.activeChatId
    if (!chatId) return
    storeFollowUps(chatId, withoutFlowWait(readFollowUps(draftUserId(), chatId)))
    wakeFlowWait()
  }

  /** The open chat's wait for its Flow (one per chat; see above). */
  async function runFlowWait(chatId: string, gen: number): Promise<void> {
    if (disposed || !isCurrentChat(chatId, gen)) return
    if (flowWait && flowWait.chatId === chatId && flowWait.gen === gen) return
    flowWait?.wake?.()
    const me: { chatId: string; gen: number; wake: (() => void) | null; due: boolean } = { chatId, gen, wake: null, due: false }
    flowWait = me
    const current = () => !disposed && flowWait === me && isCurrentChat(chatId, gen)
    try {
      for (;;) {
        if (!me.due) {
          await new Promise<void>((resolve) => {
            me.wake = resolve
            void sleep(FLOW_WAIT_POLL_MS).then(resolve)
          })
        }
        me.wake = null
        me.due = false
        if (!current()) return
        const waiting = flowWaitingFollowUps(state.turns, readFollowUps(draftUserId(), chatId))
        if (!waiting.length) {
          refreshFollowUps(chatId)
          return
        }
        // the chat's own run (another tab answered meanwhile) or its history being read: look again on the next tick.
        if (running.value || state.turnsStatus !== 'ready') continue
        if (source.fetchFlowRunStatus) {
          let status: string | null
          try {
            status = await source.fetchFlowRunStatus(flowIdOf(chatId))
          } catch {
            if (!current()) return
            continue
          }
          if (!current()) return
          noteFlowRun(chatId, status)
          if (status && FLOW_RUN_LOCKED.has(status)) continue
        }
        const latest = waiting.at(-1)!
        const outcome = await startAiRun(latest.providerId, latest.providerOrigin, null, true)
        if (!current()) return
        // refused for the Flow again: wait on. Anything else ends this wait (a run answers, or the call failed).
        if (outcome === 'flow') continue
        if (outcome === 'failed' || outcome === 'stopped' || outcome === 'skipped') {
          storeFollowUps(chatId, withoutFlowWait(readFollowUps(draftUserId(), chatId)))
        }
        return
      }
    } finally {
      if (flowWait === me) flowWait = null
    }
  }

  // another tab of this browser changed the open chat's marks (queued, answered, called for).
  const onStorage = (event: StorageEvent) => {
    const chatId = state.activeChatId
    if (chatId && event.key === followUpStorageKey(draftUserId(), chatId)) refreshFollowUps(chatId)
  }
  if (typeof window !== 'undefined') window.addEventListener('storage', onStorage)
  // B: messages (local ids) whose AI call the user stopped while they were being stored. Kept
  // until the send action of that message runs (it starts no AI then) or its store fails.
  const stoppedSends = reactive(new Set<string>())
  // 0067 #46: the seq the server gave each accepted message (local id), until its send action runs.
  const acceptedSeqs = new Map<string, number>()
  let liveStart: LiveStart | null = null
  const startStop = computed<StartStopState>(() => {
    if (state.runId !== null) return state.cancelling ? 'requested' : 'available'
    if (!state.sending) return 'none'
    const calls = state.pending.filter((p) => !p.failed && (p.sendAction ?? state.settings.sendAction) === 'invoke_ai')
    if (!calls.length) return 'none'
    return calls.every((p) => stoppedSends.has(p.localId)) ? 'requested' : 'available'
  })
  watch(() => state.runId, (runId) => { if (runId === null) state.runDisplay = null }, { flush: 'sync' })
  const hasProviders = computed(() => state.providersStatus === 'ready' && state.providers.length > 0)

  function notify(tone: StatusTone, code: string, detail: string | null = null): void {
    noticeSeq += 1
    state.notice = { id: noticeSeq, tone, code, detail }
  }

  // the notice line belongs to the Flow and the chat (or draft) it was
  // raised for. Moving to another Flow, another chat or a new draft clears it, and an answer that
  // arrives after such a move (chat generation `gen` is gone) does not raise one on the new screen.
  function notifyIfCurrent(gen: number, tone: StatusTone, code: string, detail: string | null = null): void {
    if (!disposed && gen === chatGen) notify(tone, code, detail)
  }

  function runLine(display: DeepReadonly<RunDisplay> | RunDisplay): StatusActivity {
    return {
      kind: 'status', id: 'local-status-run-running', chatId: state.activeChatId ?? undefined, createdAt: null,
      tone: 'info', code: 'run_running', text: null, run: { providerName: display.providerName, access: display.access },
    }
  }

  function providerName(providerId: string | null | undefined): string | null {
    return providerId ? state.providers.find((p) => p.id === providerId)?.name ?? null : null
  }

  /** The access a call made now gets: the user's stored mode decides the run's token (an edit once is an edit). */
  function accessOfMode(mode: SourceAccessMode): ChatSourceAccess {
    return mode === 'read_only' ? 'read' : mode === 'execute' ? 'execute' : 'read_write'
  }

  /** The server's run detail is the applied value; what it does not say yet keeps what the line already shows. */
  function showRunDetail(run: AiRunState): void {
    const shown = state.runDisplay
    state.runDisplay = {
      providerName: run.providerName ?? providerName(run.providerId) ?? shown?.providerName ?? null,
      access: run.sourceAccess ?? shown?.access ?? null,
    }
  }

  /**
   * B: a refused send / AI call / command decision becomes a line of this chat's history (at its
   * time) instead of the notice above the composer, and is recorded so F5 and reopening the chat bring it back: the
   * server keeps what it answered (4xx / 5xx); what got no answer — or whose record could not be stored — stays in
   * this browser. Only the code, the server's words and the time; never a token or a header.
   */
  function recordChatError(chatId: string, gen: number, code: string, error: unknown, withDetail = true, offScreen = false): void {
    // a failed send is recorded for the chat it went to even after the user left it (`offScreen`),
    // so coming back (or F5) shows it; it is drawn now only when that chat is the open one.
    const current = isCurrentChat(chatId, gen)
    if (!current && !offScreen) return
    const record: ChatErrorRecord = {
      id: newChatErrorId(), code, occurredAt: new Date().toISOString(),
      message: withDetail && error != null ? redactChatError(messageOf(error)) : '',
    }
    if (current || (!disposed && state.activeChatId === chatId)) state.activities = upsertActivity(state.activities, chatErrorActivity(chatId, record))
    void persistChatError(chatId, record, error)
  }

  async function persistChatError(chatId: string, record: ChatErrorRecord, error: unknown): Promise<void> {
    const userId = draftUserId()
    const answered = error instanceof ConversationRequestError && error.status !== null
    if (answered && source.recordChatError) {
      try {
        await source.recordChatError(chatId, record)
        return
      } catch {
        // The server could not take it: this browser keeps it instead.
      }
    }
    keepLocalChatError(userId, chatId, record)
  }

  /** The errors this browser kept for the chat (the server's come with its activity read). */
  function restoreLocalChatErrors(chatId: string): void {
    for (const record of readLocalChatErrors(draftUserId(), chatId)) {
      state.activities = upsertActivity(state.activities, chatErrorActivity(chatId, record))
    }
  }

  function runStatusPrefix(chatId: string, runId: string): string {
    return `local-status-run:${encodeURIComponent(chatId)}:${encodeURIComponent(runId)}:`
  }

  /** runBodyState over the turns on screen plus the replies a final read saw above the oldest one on screen. */
  function bodyState(runId: string, read: TurnReadResult['status']): RunBodyState {
    if (offscreenReplies.has(runId)) return 'present'
    const body = runBodyState(state.turns, runId, read)
    return body === 'absent' && offscreenUnattributed ? 'unattributed' : body
  }

  /** Keeps a read page's turns from the oldest one on screen on; the older ones only leave their reply evidence. */
  function keepOnScreen(page: Awaited<ReturnType<ConversationSource['fetchTurns']>>): Awaited<ReturnType<ConversationSource['fetchTurns']>> {
    const floor = state.hasMoreBefore && state.turns.length > 0 ? state.turns[0].seq : null
    if (floor == null || !page.turns.some((turn) => turn.seq < floor)) return page
    for (const turn of page.turns) {
      if (turn.seq >= floor || turn.seq <= 0 || turn.speaker !== 'ai' || !turn.body.trim()) continue
      if (turn.sourceRunId) offscreenReplies.add(turn.sourceRunId)
      else offscreenUnattributed = true
    }
    return { ...page, turns: page.turns.filter((turn) => turn.seq >= floor) }
  }

  function renderTerminal(chatId: string, run: AiRunState, read: TurnReadResult): void {
    const prefix = runStatusPrefix(chatId, run.runId)
    const body = bodyState(run.runId, read.status)
    state.activities = state.activities.filter((a) => !a.id.startsWith(prefix))
    for (const line of runStatusLines(run, body, read.status)) {
      state.activities = upsertActivity(state.activities, {
        kind: 'status', id: prefix + line.slot, chatId, runId: run.runId, runResult: { ...run },
        // B: a result line sits at its run's time like any entry of the history. Without a
        // finish time the start places it; only a run with neither stays untimed (after every turn).
        createdAt: run.finishedAt ?? run.startedAt ?? null, tone: line.tone, code: line.code, text: line.text,
      })
    }
    if (body === 'present' && trackedRunId === run.runId && !settingsRefreshedRuns.has(run.runId)) {
      settingsRefreshedRuns.add(run.runId)
      const gen = chatGen
      void loadSettings(state.scope, () => isCurrentChat(chatId, gen) && trackedRunId === run.runId &&
        (state.runId == null || state.runId === run.runId))
    }
  }

  function showRunUnconfirmed(chatId: string, runId: string, startedAt: string | null = null): void {
    const id = runStatusPrefix(chatId, runId) + 'result'
    state.activities = upsertActivity(state.activities, {
      kind: 'status', id, chatId, runId, createdAt: startedAt, tone: 'warning', code: 'run_result_unconfirmed', text: null,
    })
  }

  /**
   * part of the run history could not be confirmed (a list read failed or was cut short, or a run could not be read
   * or proven to belong to this chat). The user can do nothing about it, so it is not shown in the timeline (CH 0002
   * 101·106); it goes to the developer console once per history restore, with the chat and the unconfirmed runs.
   */
  function logHistoryUnconfirmed(chatId: string, failedRuns: string[]): void {
    console.warn(`[conversation] run history incomplete for ${chatId}; unconfirmed runs: ${failedRuns.length ? failedRuns.join(', ') : '(run list incomplete)'}`)
  }

  function clearChat(): void {
    terminalRuns.clear()
    runChecks.clear()
    settingsRefreshedRuns.clear()
    offscreenReplies.clear()
    offscreenUnattributed = false
    trackedRunId = null
    historyRequest += 1
    // The old chat's poll ends on its next check; waking it lets that happen now, not after its wait.
    const poll = livePoll
    livePoll = null
    poll?.wake?.()
    recovery = null
    deferredRefresh = null
    unsubscribe?.()
    unsubscribe = null
    state.turns = []
    state.pending = []
    state.sending = false
    // the marks stay stored for the chat (followUps.ts); only the open chat's copy goes.
    followUpMarks.value = { chatId: null, marks: [] }
    runEnd = null
    // 0067 #2: the old chat's Flow wait ends (its marks stay stored; opening it again waits on).
    const wait = flowWait
    flowWait = null
    wait?.wake?.()
    flowRunSeen.value = { chatId: null, locked: false }
    state.activities = []
    state.participants = []
    state.headSeq = 0
    state.readSeq = 0
    reportedRead = 0
    state.hasMoreBefore = false
    state.loadingOlder = false
    state.turnsStatus = 'idle'
    state.turnsError = null
    state.manualCopyText = null
    state.runId = null
    state.cancelling = false
    state.deciding = []
    state.settings.timeoutSeconds = null
    state.settings.commandTimeoutSeconds = null
    state.myParticipantKey = null
    state.checkpointSeq = null
    state.checkpointKind = null
    state.savingCheckpoint = false
    state.changeWindowEpoch += 1
  }

  function applyPage(page: Awaited<ReturnType<ConversationSource['fetchTurns']>>, participantsComplete = false): void {
    if (page.myParticipantKey != null) state.myParticipantKey = page.myParticipantKey
    state.turns = mergeTurns(state.turns, page.turns)
    state.headSeq = Math.max(state.headSeq, page.headSeq)
    // Empty scroll pages omit metadata; an includeHead response is authoritative, even empty.
    if (participantsComplete || page.participants.length > 0) state.participants = page.participants
    if (page.myReadSeq != null) state.readSeq = Math.max(state.readSeq, page.myReadSeq)
  }

  function oldestSeq(): number {
    return state.turns.length > 0 ? state.turns[0].seq : state.headSeq + 1
  }

  // ── Scope / chat list ──────────────────────────────────────────────────────────────
  function loadProviders(projectId: string): Promise<void> {
    if (providersProject === projectId && state.providersStatus !== 'error') return providersLoad
    providersProject = projectId
    state.providersStatus = 'loading'
    providersLoad = fetchProviders(projectId)
    return providersLoad
  }

  const stopProviderChanges = subscribeAiProvidersChanged(() => {
    if (disposed) return
    const projectId = state.scope?.projectId ?? providersProject
    providersProject = null
    if (projectId) void loadProviders(projectId)
  })

  function providersLoaded(): Promise<void> {
    return providersLoad
  }

  // ── Per-chat AI pick and context checkpoint ──────────────────
  /** My default AI when this scope offers it, else the first offered AI. */
  function defaultProviderId(): string {
    const id = providersDefaultId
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
      if (!disposed && state.activeChatId === chatId) notify('warning', 'chat_ai_save_failed', messageOf(error))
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
      const [stored] = await Promise.all([read, providersLoad])
      if (!isCurrentChat(chatId, gen)) return
      const settings = stored ?? { providerId: null, checkpointSeq: state.checkpointSeq, checkpointKind: state.checkpointKind }
      state.settings.timeoutSeconds = settings.timeoutSeconds ?? null
      state.settings.commandTimeoutSeconds = settings.commandTimeoutSeconds ?? null
      state.checkpointSeq = settings.checkpointSeq
      state.checkpointKind = settings.checkpointKind
      // A pick made on this screen while the read was out wins: it is the newer one (and is being saved).
      if (chatProviders.get(key) !== before) return
      let answered: { providerId: string; name: string | null } | null = null
      if (!settings.providerId && !before) {
        await openTurnsRead
        if (!isCurrentChat(chatId, gen) || chatProviders.get(key) !== before) return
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
      if (!isCurrentChat(chatId, gen) || chatProviders.get(key) !== before) return
      // This screen's own pick of the chat stays usable; without one, nothing is sent until the AI is known.
      if (before) return
      state.chatProviderStatus = 'error'
      state.chatProviderError = messageOf(error)
    }
  }

  function retryChatProvider(): void {
    const chatId = state.activeChatId
    if (disposed || !chatId || state.chatProviderStatus !== 'error') return
    state.chatProviderStatus = 'loading'
    state.chatProviderError = null
    void loadChatDocSettings(chatId, chatGen)
  }

  async function fetchProviders(projectId: string): Promise<void> {
    const request = ++providersRequest
    const userId = draftUserId()
    try {
      const list = await source.listProviders(projectId)
      if (disposed || providersProject !== projectId || request !== providersRequest || userId !== draftUserId()) return
      const before = state.selectedProviderId
      const beforeName = providerName(before)
      // Only a list read again for the same project can take the shown AI away; another project's chats pick their own.
      const relisted = providersShownProject === projectId
      state.providers = list.providers
      providersDefaultId = list.defaultProviderId
      state.defaultProviderId = list.defaultProviderId
      const keep = list.providers.some((p) => p.id === state.selectedProviderId)
      state.selectedProviderId = keep
        ? state.selectedProviderId
        : list.defaultProviderId && list.providers.some((p) => p.id === list.defaultProviderId)
          ? list.defaultProviderId
          : list.providers[0]?.id ?? ''
      if (!keep) state.providerOrigin = 'default_fallback'
      state.providersStatus = 'ready'
      providersShownProject = projectId
      // a list read again that no longer offers the AI shown changes it — said on screen.
      if (!keep && relisted && before && before !== state.selectedProviderId) notify('warning', 'chat_ai_fallback', beforeName ?? before)
    } catch {
      if (disposed || providersProject !== projectId || request !== providersRequest || userId !== draftUserId()) return
      state.providers = []
      state.selectedProviderId = ''
      state.providersStatus = 'error'
      providersShownProject = null
    }
  }

  let settingsRequest = 0
  function sameScope(left: ConversationScope | null, right: ConversationScope | null): boolean {
    return left === null ? right === null : !!right && left.projectId === right.projectId && left.groupId === right.groupId
  }

  function settingsCurrent(gen: number, scope: ConversationScope | null): boolean {
    return !disposed && gen === scopeGen && sameScope(scope, state.scope)
  }

  function applySettings(settings: ChatSettings, scope: ConversationScope | null): boolean {
    if (!sameScope(settings.sourceAccessScope, scope)) return false
    state.settings = {
      ...settings,
      timeoutSeconds: settings.timeoutSeconds === undefined ? state.settings.timeoutSeconds : settings.timeoutSeconds,
      commandTimeoutSeconds: settings.commandTimeoutSeconds === undefined ? state.settings.commandTimeoutSeconds : settings.commandTimeoutSeconds,
      sourceAccessMode: scope ? settings.sourceAccessMode : 'read_only' }
    return true
  }

  async function loadSettings(requestScope: ConversationScope | null, current: () => boolean = () => true): Promise<void> {
    const gen = scopeGen
    const scope = requestScope ? { ...requestScope } : null
    if (!settingsCurrent(gen, scope) || !current()) return
    const request = ++settingsRequest
    if (scope) state.pendingSourceMode = 'read_only'
    try {
      const settings = await source.fetchChatSettings(scope ?? undefined)
      if (settingsCurrent(gen, scope) && request === settingsRequest && current()) applySettings(settings, scope)
    } catch {
      // keep chatting on defaults, never block.
    } finally {
      if (settingsCurrent(gen, scope) && request === settingsRequest) state.pendingSourceMode = null
    }
  }

  let pendingChatRecovery = false
  // 0060: the Flow's chat list failed while the Flow was opening, so its newest chat (or the one to resume) was never
  // opened. The first list read that succeeds later — by itself, on a signal or on [다시 시도] — opens it then.
  let openAfterList: { gen: number; resumeChatId: string | null; restoredDraft: boolean } | null = null

  async function reloadChats(trace?: SubmissionTrace): Promise<void> {
    const scope = state.scope
    if (!scope) return
    const gen = scopeGen
    const request = ++chatsRequest
    const revisions = new Map(titleRevisions)
    const userId = draftUserId()
    pendingChatRecovery = false
    state.chatsStatus = 'loading'
    state.chatsError = null
    try {
      trace?.mark('list_start')
      const chats = await source.listChats(scope)
      trace?.mark('list_end', { result: 'ok' })
      if (disposed || gen !== scopeGen || request !== chatsRequest || userId !== draftUserId()) return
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
      if (disposed || gen !== scopeGen || request !== chatsRequest || userId !== draftUserId()) return
      state.chatsStatus = 'error'
      state.chatsError = messageOf(error)
      if (pendingChatRecovery) {
        pendingChatRecovery = false
        await reloadChats()
      }
    }
  }

  function recoverChatList(): Promise<void> {
    if (disposed || !state.scope) return Promise.resolve()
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
    const parked = parkedChat
    parkedChat = scope ? null : leaving
    const resumeChatId = scope && parked && parked.userId === draftUserId() && parked.projectId === scope.projectId &&
      parked.groupId === scope.groupId ? parked.chatId : null
    scopeGen += 1
    chatGen += 1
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
    state.settings = { ...state.settings, sourceAccessMode: 'read_only', sourceAccessScope: null }
    state.savingSettings = false
    state.pendingSourceMode = scope ? 'read_only' : null
    void loadSettings(scope)
    if (!scope) return
    // what an earlier page left unconfirmed in this Flow comes back now (and is sent again).
    const restoredDraft = restoreStoredSends(scope)
    state.pending = visiblePending()
    void loadProviders(scope.projectId)
    const gen = scopeGen
    openAfterList = null
    await reloadChats()
    if (disposed || gen !== scopeGen) return
    // reloadChats set the status; TypeScript still holds the 'idle' assigned above.
    if ((state.chatsStatus as LoadStatus) === 'error') {
      openAfterList = { gen, resumeChatId, restoredDraft: restoredDraft && state.pending.some((p) => p.failed) }
      return
    }
    // The newest conversation of the Flow opens first — the earlier change: unless an earlier page (F5, a closed
    // panel) left the first message of the draft shown unconfirmed: that draft stays open with the message and its
    // retry, so it is not hidden behind another chat. Within one session the Flow opens as before.
    // the same Flow back after a blink (scope null) reopens the chat that was open, on its AI.
    const first = (resumeChatId !== null ? state.chats.find((c) => c.id === resumeChatId) : undefined) ?? state.chats[0]
    if (first && !(restoredDraft && state.activeChatId === null && state.pending.some((p) => p.failed))) await selectChat(first.id)
  }

  /**
   * the unconfirmed sends this browser kept for the scope's Flow (this user's only) that this
   * session does not already own. A chat's message still on its way is sent again (same key, its own AI and action);
   * one that had failed shows failed with its retry; a first message whose chat was never confirmed made shows failed
   * in its draft — no chat is created by a reload. True when such a first message is restored into the draft shown.
   */
  function restoreStoredSends(scope: ConversationScope): boolean {
    const userId = draftUserId()
    const gen = chatGen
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
        ...(typeof entry.audio === 'string' && entry.audio ? { audio: entry.audio } : {}),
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
      void finishSend(entry.chatId!, gen, key, item, createSubmissionTrace())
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
      if (state.turnsStatus === 'ready') await catchUp()
      return
    }
    // Another chat is not the one a shown notice was about (a reload of the same chat keeps it).
    if (chatId !== state.activeChatId) state.notice = null
    chatGen += 1
    const gen = chatGen
    clearChat()
    state.activeChatId = chatId
    restoreLocalChatErrors(chatId)
    state.pending = outbox.get(ownerKey(chatId)) ?? []
    state.sending = progress.get(ownerKey(chatId))?.phase === 'sending'
    state.turnsStatus = 'loading'
    // this chat's own AI, never the previous chat's; the stored pick follows from the server.
    // a pick this screen already has for the chat is shown and usable at once; without one the
    // chat waits for its stored pick ('loading': sending waits) instead of sending on my default AI meanwhile.
    let turnsRead: () => void = () => undefined
    openTurnsRead = new Promise<void>((resolve) => { turnsRead = resolve })
    state.chatProviderError = null
    if (source.fetchChatDocSettings) {
      const cached = chatProviders.get(ownerKey(chatId)) ?? null
      state.chatProviderStatus = cached ? 'ready' : 'loading'
      if (cached) applyChatProvider(cached)
      void loadChatDocSettings(chatId, gen)
    } else state.chatProviderStatus = 'ready'
    try {
      // No cursor: the server resumes from the position it remembers.
      const first = await readTurns(chatId, { includeHead: true, limit: TURN_PAGE_SIZE }, trace, 'history')
      if (disposed || gen !== chatGen) return
      applyPage(first, true)
      let cursor = first.nextAfterSeq
      for (let round = 0; cursor != null && round < CATCHUP_MAX_ROUNDS; round++) {
        const page = await readTurns(chatId, { afterSeq: cursor, limit: TURN_PAGE_SIZE }, trace, 'catchup')
        if (disposed || gen !== chatGen) return
        applyPage(page)
        cursor = page.nextAfterSeq
      }
      state.hasMoreBefore = oldestSeq() > 1
      while (state.hasMoreBefore && state.turns.length < PREPEND_PAGE_SIZE) {
        const before = oldestSeq()
        await loadOlder(trace)
        if (disposed || gen !== chatGen || oldestSeq() >= before) break
      }
      if (disposed || gen !== chatGen) return
      state.turnsStatus = 'ready'
    } catch (error) {
      if (disposed || gen !== chatGen) return
      state.turnsStatus = 'error'
      state.turnsError = messageOf(error)
      return
    } finally {
      turnsRead()
    }
    const history = openActivities(chatId, gen).then(() => restoreRuns(chatId, gen))
    const adopted = adoptActiveRun(chatId, gen, ACTIVE_RUN_ADOPT_ATTEMPTS)
    // 0067 #46: messages still waiting from before (F5, another chat, another tab) are judged once the chat's run
    // history and its active run are known.
    void settleFollowUpOnOpen(chatId, gen, Promise.allSettled([history, adopted]))
    // A signal that came while the chat was opening (after its pages were read, possibly) is served now.
    flushDeferredRefresh()
  }

  async function openActivities(chatId: string, gen: number): Promise<void> {
    await loadActivities(chatId, gen)
    if (disposed || gen !== chatGen || !source.supportsActivities || !source.subscribeActivities) return
    unsubscribe = source.subscribeActivities(chatId, (activity) => {
      if (!disposed && gen === chatGen) state.activities = upsertActivity(state.activities, activity)
    })
  }

  /**
   * One full read of the chat's command requests and run changes.
   * T-A2 (NR ④⑤): true once the server answered — applied, or dropped because a newer read
   * or a decision already answered after it started, or because the chat / generation is gone — and false when the
   * read failed. A failed read changes nothing on screen.
   */
  async function loadActivities(chatId: string, gen: number): Promise<boolean> {
    if (!source.supportsActivities) return true
    activityReads += 1
    const read = activityReads
    try {
      const list = await source.listActivities(chatId)
      if (!isCurrentChat(chatId, gen) || read <= activityApplied || read <= activityStaleUpTo) return true
      activityApplied = read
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
      if (!isCurrentChat(chatId, gen)) return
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
    const gen = chatGen
    state.loadingOlder = true
    try {
      const page = await readTurns(chatId, { beforeSeq: before, limit: PREPEND_PAGE_SIZE }, trace, 'older')
      if (disposed || gen !== chatGen) return
      applyPage(page)
      state.hasMoreBefore = page.prevBeforeSeq != null || oldestSeq() > 1
    } catch {
      // Keep what is on screen; the [이전 대화] button stays to try again.
    } finally {
      if (gen === chatGen) state.loadingOlder = false
    }
  }

  /**
   * flowgate.v02test.0025: under "체크포인트 사용" the checkpoint message is always on screen, so the
   * "▼ 여기부터 전송됩니다" line is drawn right next to it. When the chat opens on its recent messages only (or the
   * mode is switched on later), older pages are read until the checkpoint message is loaded. Nothing is drawn for a
   * message that is not on screen. A failed read stops here; the [이전 대화] button stays to try again.
   */
  let revealingCheckpoint = false

  function checkpointOffScreen(): boolean {
    const seq = state.checkpointSeq
    return (state.settings.contextMode === 'checkpoint' || state.settings.contextMode === 'checkpoint_recent') && seq != null && state.turnsStatus === 'ready' && state.hasMoreBefore && oldestSeq() > seq
  }

  async function revealCheckpoint(): Promise<void> {
    if (revealingCheckpoint || !checkpointOffScreen()) return
    const gen = chatGen
    revealingCheckpoint = true
    try {
      while (!disposed && gen === chatGen && checkpointOffScreen()) {
        const before = oldestSeq()
        await loadOlder()
        if (disposed || gen !== chatGen) return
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

  /** Explicit completion contract: errors / a remaining cursor are never a completed read. */
  async function readTurnPages(chatId: string, afterSeq: number, current: () => boolean): Promise<TurnReadResult> {
    let cursor: number | null = afterSeq
    for (let round = 0; round < CATCHUP_MAX_ROUNDS; round++) {
      if (!current()) return { status: 'discarded', nextAfterSeq: cursor }
      let page
      try {
        // Reuse the existing head contract once per refresh to keep the participant strip current.
        page = await source.fetchTurns(chatId, { afterSeq: cursor, limit: TURN_PAGE_SIZE, ...(round === 0 ? { includeHead: true } : {}) })
      } catch {
        return { status: current() ? 'failed' : 'discarded', nextAfterSeq: cursor }
      }
      if (!current()) return { status: 'discarded', nextAfterSeq: cursor }
      applyPage(keepOnScreen(page), round === 0)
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
    if (!chatId || disposed) return
    const gen = chatGen
    const current = () => isCurrentChat(chatId, gen)
    const result = await readTurnPages(chatId, Math.max(0, oldestSeq() - 1), current)
    if (!current() || result.status === 'discarded') return
    await loadActivities(chatId, gen)
    if (!current()) return
    await restoreRuns(chatId, gen)
  }

  // ── Recovery after a signal ────────────────────────────────
  /** The poll of the open chat's tracked run, when one is running. */
  function currentPoll(chatId: string, gen: number): LivePoll | null {
    const poll = livePoll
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
    const held = deferredRefresh
    if (!held || held.gen !== chatGen || disposed || mustDefer()) return
    deferredRefresh = null
    void recover(held.parts)
  }

  function recover(parts: ChatRefresh = FULL_CHAT_REFRESH): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || disposed) return Promise.resolve()
    const gen = chatGen
    if (mustDefer()) {
      deferredRefresh = { gen, parts: mergeChatRefresh(deferredRefresh?.gen === gen ? deferredRefresh.parts : null, parts) }
      return Promise.resolve()
    }
    // T0005 ③: a chat whose first read failed is opened again through its own [다시 시도] path. That read sets
    // 'loading' at once, so a signal meanwhile is held (mustDefer) and served after it succeeds.
    if (state.turnsStatus === 'error') return selectChat(chatId)
    if (state.turnsStatus !== 'ready') return Promise.resolve()
    const ongoing = recovery
    if (ongoing && ongoing.chatId === chatId && ongoing.gen === gen) {
      ongoing.wanted = mergeChatRefresh(ongoing.wanted, parts)
      return ongoing.done
    }
    const entry: Recovery = { chatId, gen, wanted: mergeChatRefresh(null, parts), done: Promise.resolve() }
    recovery = entry
    entry.done = (async () => {
      try {
        while (entry.wanted && isCurrentChat(chatId, gen)) {
          const wanted = entry.wanted
          entry.wanted = null
          await recoverOnce(chatId, gen, wanted)
        }
      } finally {
        if (recovery === entry) recovery = null
      }
    })()
    return entry.done
  }

  async function recoverOnce(chatId: string, gen: number, wanted: ChatRefresh): Promise<void> {
    const current = () => isCurrentChat(chatId, gen)
    // A run started elsewhere (another window, a resend that was answered late) or missed when the chat opened.
    if (wanted.run && !running.value) await adoptActiveRun(chatId, gen, 1)
    if (!current()) return
    if (wanted.revised) {
      await readTurnPages(chatId, Math.max(0, oldestSeq() - 1), current)
      if (!current()) return
    }
    // The poll reads the turns and activities on every tick and ends the run with its own final reads.
    const poll = currentPoll(chatId, gen)
    if (poll) {
      wakePoll(poll)
      return
    }
    if (wanted.turns) {
      const result = await readTurnPages(chatId, state.turns.at(-1)?.seq ?? 0, current)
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
    if (!isCurrentChat(chatId, gen) || !state.scope) return
    const request = ++historyRequest
    const scope = { ...state.scope }
    const current = () => isCurrentChat(chatId, gen) && request === historyRequest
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
    for (const activity of state.activities) if (activity.runId) candidates.add(activity.runId)
    for (const runId of terminalRuns.keys()) candidates.add(runId)
    const confirmed: AiRunState[] = []
    for (const runId of candidates) {
      const summary = listedResults.get(runId)
      if (bodyState(runId, 'failed') === 'present' && summary && runId !== state.runId) {
        terminalRuns.set(runId, summary)
        confirmed.push(summary)
        continue
      }
      if (!current()) return
      if (runId === state.runId) continue // history never owns the active-run lock
      const check = (runChecks.get(runId) ?? 0) + 1
      runChecks.set(runId, check)
      try {
        const run = await source.fetchRun(runId)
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
      const afterSeq = group === withBody ? state.turns.at(-1)?.seq ?? 0 : 0
      const result = await finalTurnRead(chatId, current, afterSeq)
      if (!current() || result.status === 'discarded') return
      for (const run of group) {
        if (run.runId !== state.runId && terminalRuns.get(run.runId) === run) renderTerminal(chatId, run, result)
      }
    }
    // Keep diagnostics separate from warning UI; never pass raw runs or exceptions.
    if (current() && failures.length) console.warn('[conversation] run history restore failures', { chatId, failures })
    // The unconfirmed history is not shown in the timeline (CH 0002 101·106); it only goes to the console.
    if (current() && uncertain) logHistoryUnconfirmed(chatId, failedRuns)
  }

  async function renameActiveChat(title: string): Promise<boolean> {
    const chat = activeChat.value
    const next = title.trim()
    if (!chat || !next || (next === chat.title && chat.autoTitle?.state !== 'owed') || state.renaming) return false
    state.renaming = true
    const chatId = chat.id
    const gen = chatGen
    const scope = scopeGen
    const userId = draftUserId()
    touchTitle(chatId) // A manual intent invalidates an already pending automatic response.
    manualTitlesPending.add(chatId)
    try {
      const saved = await source.renameChat(chatId, next)
      if (disposed || scope !== scopeGen || userId !== draftUserId()) return false
      setChatTitle(chatId, saved.title, { state: 'manual', provisionalTitle: chat.autoTitle?.provisionalTitle ?? chat.title })
      return true
    } catch (error) {
      notifyIfCurrent(gen, 'danger', 'rename_failed', messageOf(error))
      return false
    } finally {
      manualTitlesPending.delete(chatId)
      if (!disposed && scope === scopeGen && userId === draftUserId()) state.renaming = false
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
    const gen = scopeGen
    const draftGen = chatGen
    // the AI picked in the draft, taken now — not when the create answers, by which time the
    // screen may show another chat (and that chat's AI).
    const draftPick = context?.providerId ?? state.selectedProviderId
    // Once stored it is the chat's stored pick; one the user made in the draft stays their pick.
    const draftOrigin: ProviderOrigin = state.providerOrigin === 'user_pick' ? 'user_pick' : 'stored'
    // a try of the same draft re-sends its intent; the server answers the chat an earlier try
    // made (its answer lost, the chat committed late) instead of making another one. the earlier change: a held
    // first message names its own intent (one restored after F5 keeps the intent of the page that sent it).
    if (!createIntent || createIntent.scopeGen !== gen || createIntent.chatGen !== draftGen ||
      (context?.createIntentId && createIntent.key !== context.createIntentId)) {
      createIntent = { key: context?.createIntentId ?? newCreateIntent(), scopeGen: gen, chatGen: draftGen }
    }
    intent = createIntent.key
    const currentScope = () => !disposed && gen === scopeGen && state.scope?.projectId === scope.projectId && state.scope?.groupId === scope.groupId
    const currentDraft = () => currentScope() && draftGen === chatGen && (!context || context.isCurrent())
    const operation = ++createOperation
    // Release only the departing owner's progress flag at the switch itself. An old
    // continuation must not clear a new owner's in-flight creation when it completes.
    const stopCreatingWatch = watch(
      () => currentScope() && (context ? context.isCurrent() : (draftGen === chatGen || state.activeChatId === createdId)),
      (current) => { if (!current && operation === createOperation) state.creatingChat = false },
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
        if (!disposed && gen === scopeGen && draftGen === chatGen) notifyCreateFailed(error)
        // without an answer the server may still have made the chat (on stg it did, minutes
        // later): the Flow's list is read again so that chat shows instead of the next try making another one.
        if (!disposed && gen === scopeGen && isNoResponse(error)) void reloadChats()
        failHeldSend(context?.heldSendId, isTerminalCreateFailure(error))
        return finish('failed')
      }
      if (options?.autoTitle && created.autoTitle === undefined) {
        created = { ...created, autoTitle: { state: 'owed', provisionalTitle: next } }
      }
      createdId = created.id
      if (createIntent?.key === intent) createIntent = null
      // the held first message belongs to this chat from now on — also when the screen moved on.
      if (context?.heldSendId) handOverFirstSend(context.heldSendId, scope, created.id)
      // the AI picked in the draft becomes the new chat's own pick.
      // stored before anything else is checked — also when the screen left the draft while the
      // chat was being made: a chat left without its pick reopened later on my default AI.
      if (draftPick && source.saveChatDocSettings && !disposed) {
        chatProviders.set(scopedOwnerKey(scope, created.id), { providerId: draftPick, origin: draftOrigin })
        persistChatProvider(created.id, draftPick)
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
      const selectedGen = chatGen
      await selection
      if (!currentScope() || selectedGen !== chatGen || state.activeChatId !== created.id || (context && !context.isCurrent())) return finish('cancelled')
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
      if (operation === createOperation && currentScope() && (!context || context.isCurrent())) state.creatingChat = false
    }
  }

  // a new chat is a draft until its first send (chatStart.ts creates it then).
  function startDraft(): void {
    chatGen += 1
    state.notice = null
    clearChat()
    state.activeChatId = null
    state.pending = visiblePending()
    // a new chat starts on my default AI, not on the AI of the chat left behind.
    state.chatProviderStatus = 'ready'
    state.chatProviderError = null
    if (source.fetchChatDocSettings) applyChatProvider(null)
  }

  function showDraft(intentId: string | null): void {
    shownDraftIntent = intentId
    if (state.activeChatId === null) state.pending = visiblePending()
  }

  function holdFirstSend(hold: FirstSendHold): { localId: string; createIntentId: string } | null {
    const scope = state.scope ? { ...state.scope } : null
    const body = hold.body.trim()
    if (disposed || !scope || !body || !hold.intentId) return null
    const key = draftOwnerKey(scope, draftUserId(), hold.intentId)
    const all = outbox.get(key) ?? []
    // A try of the same text in this draft (after a failure, or restored after F5) is that message again — with the
    // same images. Same text with other images (one taken out, one swapped in) is a new message: the failed bubble of
    // the old attempt is dropped, not sent again with the old images.
    const same = all.find((p) => p.body === body && sameImageIds(p.images, hold.images) && sameAudio(p.audio, hold.audio))
    const stale = all.filter((p) => p.body === body && p !== same && p.failed)
    for (const old of stale) forgetFailedSend(old.localId)
    const list = stale.length ? all.filter((p) => !stale.includes(p)) : all
    const item: PendingTurn = same
      ? { ...same, failed: false, failure: null }
      : { localId: '', idempotencyKey: '', body, basedOnSeq: 0, createdAt: new Date().toISOString(), failed: false,
          providerId: hold.providerId, ...(hold.providerOrigin ? { providerOrigin: hold.providerOrigin } : {}),
          sendAction: hold.sendAction, createIntentId: hold.createIntentId,
          ...(hold.images?.length ? { images: [...hold.images] } : {}), ...(hold.audio ? { audio: hold.audio } : {}) }
    if (!same) item.localId = item.idempotencyKey = newIdempotencyKey()
    publishOutbox(key, same ? list.map((p) => p.localId === same.localId ? item : p) : [...list, item])
    persistSend(item, scope, null, hold.intentId, 'creating')
    return { localId: item.localId, createIntentId: item.createIntentId ?? hold.createIntentId }
  }

  /** Moves the held first message to the chat its create made (same item, same key). */
  function handOverFirstSend(localId: string, scope: ConversationScope, chatId: string): void {
    const owner = sendOwners.get(localId)
    if (!owner || owner.chatId !== null || !owner.intentId) return
    const from = draftOwnerKey(scope, owner.userId, owner.intentId)
    const item = (outbox.get(from) ?? []).find((p) => p.localId === localId)
    if (!item) return
    publishOutbox(from, (outbox.get(from) ?? []).filter((p) => p.localId !== localId))
    const to = JSON.stringify([owner.userId, scope.projectId, scope.groupId, chatId])
    publishOutbox(to, [...(outbox.get(to) ?? []).filter((p) => p.localId !== localId), item])
    owner.chatId = chatId
    // The chat exists now: from here on an F5 sends the message to it (same key) instead of asking for a new chat.
    if (!disposed && owner.userId === draftUserId()) patchStoredSend(owner.userId, owner.projectId, localId, { chatId, phase: 'loading' })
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
    if (disposed) return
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
    return !disposed && gen === chatGen && chatId === state.activeChatId
  }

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
    const ended = () => disposed || userId !== draftUserId()
    for (let attempt = 0; attempt <= SEND_RETRY_MAX; attempt++) {
      if (attempt > 0 && ended()) return failure
      publishProgress(key, { phase: 'sending', stage: 'send', attempt: attempt + 1 })
      try {
        trace.mark('turn_start', { docId: chatId, attempt: attempt + 1 })
        const posting = source.postTurn(chatId, { body: item.body, idempotencyKey: item.idempotencyKey, basedOnSeq: item.basedOnSeq, traceId: trace.id,
          ...(item.images?.length ? { images: [...item.images] } : {}), ...(item.audio ? { audioId: item.audio } : {}) })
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
          recordChatError(chatId, gen, 'send_failed', error, true, !ended())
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
   * sent (`item.sendAction`, the setting of the message's own Flow), and an AI run still starts after the screen moved
   * on (another chat, Flow or draft): off screen, for the chat the message went to (startAiRunOffScreen) — the screen
   * open now is not touched, and coming back to that chat shows the run (adoptActiveRun). A mention copy is a clipboard
   * act of the screen the user is on, so it runs only while the chat is still the open one.
   *
   * the AI run uses `providerId`, the AI pinned when the message was sent — never the picker's
   * current value. Without a usable one startAiRun ends with the `no_provider` notice (the turn itself stays stored).
   */
  function runSendAction(chatId: string, gen: number, trace: SubmissionTrace, item: PendingTurn): void {
    const seq = acceptedSeqs.get(item.localId) ?? null
    acceptedSeqs.delete(item.localId)
    if (disposed) return
    const action = item.sendAction ?? state.settings.sendAction
    const onScreen = isCurrentChat(chatId, gen)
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
      else if (onScreen) void startAiRun(item.providerId, item.providerOrigin, forSeq)
      else void startAiRunOffScreen(chatId, gen, item.providerId, item.providerOrigin, forSeq)
    }
  }

  async function send(text: string, target?: SendTarget, trace = createSubmissionTrace(), snapshot?: DraftSendSnapshot): Promise<boolean> {
    const created = target && 'status' in target ? target : undefined
    if (created && disposed) return false
    // A first-send continuation only ever addresses the CH it made, in that CH's own Flow. the earlier change: when
    // the screen moved on (another Flow, chat or draft) while the chat was being made or opened — or came back while it
    // opens again — the message still goes to that CH: off screen, never into the chat open now, shown once it is open.
    const inScope = !!created && state.scope?.projectId === created.scope.projectId && state.scope?.groupId === created.scope.groupId
    const offScreen = !!created && !(inScope && state.activeChatId === created.chatId && state.turnsStatus === 'ready')
    const chatId = created?.chatId ?? state.activeChatId
    const body = text.trim()
    if (!chatId || !body) return false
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
      if (snapshot) pendingDrafts.set(item.localId, { ...snapshot, owner: { ...snapshot.owner } })
      publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === item.localId ? item : p))
      publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
      persistSend(item, ownerScope, chatId, null, 'sending')
      trace.frame('pending_frame', chatId)
      return finishSend(chatId, chatGen, owner, item, trace, inScope)
    }
    const receipt = retryReceipts.get(owner)
    retryReceipts.delete(owner)
    if (receipt && snapshot && receipt.body.trim() === body && receipt.body === snapshot.body && receipt.revision === snapshot.revision &&
      receipt.owner.userId === snapshot.owner.userId && receipt.owner.projectId === snapshot.owner.projectId &&
      receipt.owner.groupId === snapshot.owner.groupId && receipt.owner.intentId === snapshot.owner.intentId &&
      sameImageIds(receipt.images, snapshot.images) && sameAudio(receipt.audio, snapshot.audio)) return true
    // Composer resubmission of a failed message (same text AND same images) reuses its bubble, never a new key.
    // the same text with other images is a new message: the failed bubble of the old attempt is
    // dropped (a refused message was edited and is sent again as what is on screen now; one the server may have
    // stored shows up from the list again), and the current images go out under a new key.
    const sameBody = (outbox.get(owner) ?? []).filter((p) => p.body === body)
    const failed = sameBody.find((p) => sameImageIds(p.images, snapshot?.images) && sameAudio(p.audio, snapshot?.audio))
    const stale = sameBody.filter((p) => p !== failed && p.failed)
    if (stale.length) {
      for (const old of stale) forgetFailedSend(old.localId)
      publishOutbox(owner, (outbox.get(owner) ?? []).filter((p) => !stale.includes(p)))
    }
    if (failed) {
      if (snapshot) pendingDrafts.set(failed.localId, { ...snapshot, owner: { ...snapshot.owner } })
      if (!offScreen) return retry(failed.localId, true)
      publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === failed.localId ? { ...p, failed: false, failure: null } : p))
      publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
      if (ownerScope) persistSend(failed, ownerScope, chatId, null, 'sending')
      return finishSend(chatId, chatGen, owner, failed, traces.get(failed.localId) ?? trace)
    }
    const gen = chatGen
    const key = newIdempotencyKey()
    // pinned in the same synchronous step as chatId / gen / key, before the first await.
    const providerId = target?.providerId ?? state.selectedProviderId
    const providerOrigin = target?.providerId !== undefined ? target.providerOrigin : state.providerOrigin
    // the send-time action is pinned with them — moving to another Flow before the server accepts
    // the message must not swap it for that Flow's setting.
    const sendAction = target?.sendAction ?? state.settings.sendAction
    // off screen nothing of the new CH was read; 0 is its head (always <= the server's).
    const basedOnSeq = offScreen ? 0 : state.headSeq
    const item: PendingTurn = { localId: key, idempotencyKey: key, body, basedOnSeq, createdAt: new Date().toISOString(), failed: false, providerId,
      ...(providerOrigin ? { providerOrigin } : {}), sendAction,
      ...(snapshot?.images?.length ? { images: [...snapshot.images] } : {}), ...(snapshot?.audio ? { audio: snapshot.audio } : {}) }
    traces.set(key, trace)
    if (target?.stopAi) stoppedSends.add(key)
    if (snapshot) pendingDrafts.set(key, { ...snapshot, owner: { ...snapshot.owner } })
    publishOutbox(owner, [...(outbox.get(owner) ?? []), item])
    publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
    // kept in this browser until the server answers (F5 sends it again with this key).
    if (ownerScope) persistSend(item, ownerScope, chatId, null, 'sending')
    trace.frame('pending_frame', chatId)
    // The Flow shown now reads its list again only when it is the CH's own Flow.
    return finishSend(chatId, gen, owner, item, trace, inScope)
  }

  async function finishSend(chatId: string, gen: number, owner: string, item: PendingTurn, trace: SubmissionTrace, refresh = false): Promise<boolean> {
    const result = await postPending(chatId, gen, owner, item, trace, refresh)
    if (result !== true) {
      // A stop belonged to this press; a later retry is a new decision to call the AI.
      stoppedSends.delete(item.localId)
      publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === item.localId ? { ...p, failed: true, failure: result } : p))
      publishProgress(owner, { phase: 'failed', stage: 'send', attempt: progress.get(owner)?.attempt ?? 1 })
      // refused for good → no longer kept (the bubble stays with its retry); any other failure
      // (no answer, 5xx, retries used up) stays kept as failed: F5 shows it again with the same key.
      if (isTerminalSendFailure(result)) settleStoredSend(item.localId)
      else storeSendPhase(item.localId, 'failed')
      if (visibleOwner(owner)) flushDeferredRefresh()
      return false
    }
    settleStoredSend(item.localId)
    pendingDrafts.delete(item.localId)
    publishProgress(owner, null)
    runSendAction(chatId, gen, trace, item)
    // a signal held while this message was on its way is served once it is stored.
    if (visibleOwner(owner)) flushDeferredRefresh()
    return true
  }

  async function retry(localId: string, fromComposer = false): Promise<boolean> {
    const chatId = state.activeChatId
    const item = state.pending.find((p) => p.localId === localId)
    if (!chatId || !item || state.sending || state.turnsStatus !== 'ready') return false
    const owner = ownerKey(chatId)
    if (progress.get(owner)?.phase === 'sending') return false
    publishOutbox(owner, (outbox.get(owner) ?? []).map((p) => p.localId === localId ? { ...p, failed: false, failure: null } : p))
    publishProgress(owner, { phase: 'sending', stage: 'send', attempt: 1 })
    if (state.scope) persistSend(item, state.scope, chatId, null, 'sending')
    const gen = chatGen
    const snapshot = pendingDrafts.get(localId)
    // The first attempt failed before its send action, so the accepted retry runs it once — on the AI and the action
    // pinned at the first send (v02gui.0009: `item` in finishSend), not on those of this moment.
    const ok = await finishSend(chatId, gen, owner, item, traces.get(localId) ?? createSubmissionTrace())
    if (ok && !fromComposer && snapshot) retryReceipts.set(owner, snapshot)
    return ok
  }

  let resending = false

  async function resendInterrupted(): Promise<void> {
    if (disposed || resending) return
    const chatId = state.activeChatId
    if (!chatId || state.turnsStatus !== 'ready') return
    resending = true
    try {
      const due = state.pending.filter((p) => p.failed && isInterruptedSendFailure(p.failure)).map((p) => p.localId)
      for (const localId of due) {
        if (disposed || state.activeChatId !== chatId) return
        // Stops at the first that fails again: the connection is not back after all, the next signal tries again.
        if (!(await retry(localId))) return
      }
    } finally {
      resending = false
    }
  }

  async function reportRead(seq: number): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || seq <= 0 || seq <= state.readSeq || seq <= reportedRead) return
    const gen = chatGen
    reportedRead = seq
    try {
      const confirmed = await source.markRead(chatId, seq)
      // A late answer for a chat that is no longer open is dropped.
      if (!isCurrentChat(chatId, gen)) return
      // The boundary only moves forward and the server's value wins.
      if (confirmed != null) state.readSeq = Math.max(state.readSeq, confirmed)
    } catch {
      // Only this chat's own report is released for another try.
      if (isCurrentChat(chatId, gen) && reportedRead === seq) reportedRead = 0
    }
  }

  // ── Command requests ───────────────────────────────────────────────────────────────
  /**
   * Only a pending request the user may still decide is sent. The optimistic
   * approving / rejecting state lives only while the call is in flight: a success replaces the
   * card with the server's request, any failure puts the card back first, and either way the
   * activity is read once more so the card ends on the server's state.
   */
  async function decideCommand(commandId: string, decision: CommandDecision): Promise<void> {
    const chatId = state.activeChatId
    const current = state.activities.find((a): a is CommandRequestActivity => a.kind === 'command' && a.id === commandId)
    if (!chatId || !current || current.state !== 'pending_approval' || current.decisionForbidden || state.deciding.includes(commandId)) return
    const gen = chatGen
    state.deciding = [...state.deciding, commandId]
    state.activities = upsertActivity(state.activities, { ...current, state: decision === 'approve' ? 'approving' : 'rejecting' })
    try {
      const decided = await source.decideCommand(chatId, commandId, decision)
      if (!isCurrentChat(chatId, gen)) return
      state.activities = upsertActivity(state.activities, decided)
    } catch (error) {
      if (!isCurrentChat(chatId, gen)) return
      const status = error instanceof ConversationRequestError ? error.status : null
      if (status === 403) {
        // Not this user's request to decide: the server state stays, the buttons go.
        state.activities = upsertActivity(state.activities, { ...current, decisionForbidden: true })
        notify('warning', 'command_decision_forbidden')
      } else {
        state.activities = upsertActivity(state.activities, current)
        // 409: someone or something already settled it — the re-read shows how; no retry.
        // 404: the re-read drops the card if the server no longer has it.
        // Network / 5xx: the card is pending again and can be pressed again.
        if (status === 409) notify('info', 'command_already_handled')
        else if (status !== 404) recordChatError(chatId, gen, 'command_decision_failed', error)
      }
    } finally {
      state.deciding = state.deciding.filter((id) => id !== commandId)
      activityStaleUpTo = activityReads
    }
    if (isCurrentChat(chatId, gen)) await loadActivities(chatId, gen)
  }

  // ── Chat AI run (STOP) ─────────────────────────────────────
  function selectProvider(providerId: string): void {
    if (!state.providers.some((p) => p.id === providerId)) return
    const changed = state.selectedProviderId !== providerId
    state.selectedProviderId = providerId
    state.providerOrigin = 'user_pick'
    const chatId = state.activeChatId
    // stored as this chat's pick; a draft keeps it until its first send makes the chat.
    if (!chatId || !source.saveChatDocSettings) return
    // the user's own pick settles the chat's AI (a stored pick still being read is not waited for).
    state.chatProviderStatus = 'ready'
    state.chatProviderError = null
    const key = ownerKey(chatId)
    if (!changed && chatProviders.get(key)?.providerId === providerId) return
    chatProviders.set(key, { providerId, origin: 'user_pick' })
    persistChatProvider(chatId, providerId)
  }

  async function setCheckpoint(seq: number | null, kind: CheckpointKind = 'include'): Promise<void> {
    const chatId = state.activeChatId
    if (!chatId || !source.saveChatDocSettings || state.savingCheckpoint) return
    if (seq === state.checkpointSeq && (seq == null || kind === state.checkpointKind)) return
    const gen = chatGen
    state.savingCheckpoint = true
    try {
      const saved = await source.saveChatDocSettings(
        chatId,
        seq == null ? { context_checkpoint_seq: null } : { context_checkpoint_seq: seq, context_checkpoint_kind: kind },
      )
      if (isCurrentChat(chatId, gen)) {
        state.checkpointSeq = saved.checkpointSeq
        state.checkpointKind = saved.checkpointKind
      }
    } catch (error) {
      if (isCurrentChat(chatId, gen)) notify('danger', 'checkpoint_failed', messageOf(error))
    } finally {
      if (isCurrentChat(chatId, gen)) state.savingCheckpoint = false
    }
  }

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

  async function pollRun(chatId: string, runId: string, gen: number, adopted?: AdoptedFor): Promise<void> {
    if (!isCurrentChat(chatId, gen)) return
    // the run is polled already (an adoption racing a start's answer): one poll per run.
    if (currentPoll(chatId, gen)?.runId === runId) return
    const poll: LivePoll = { chatId, gen, runId, due: false, wake: null }
    livePoll = poll
    try {
      await trackRun(chatId, runId, gen, poll, adopted)
    } finally {
      if (livePoll === poll) livePoll = null
    }
  }

  async function trackRun(chatId: string, runId: string, gen: number, poll: LivePoll, adopted?: AdoptedFor): Promise<void> {
    state.runId = runId
    // D: an adopted run (another tab, F5, a 409 run_in_progress) shows its line at once; the
    // AI name and the access come with its first detail read.
    if (!state.runDisplay) state.runDisplay = { providerName: null, access: null }
    trackedRunId = runId
    runChecks.set(runId, (runChecks.get(runId) ?? 0) + 1)
    const current = () => isCurrentChat(chatId, gen) && state.runId === runId
    // 0067 #2: the run a 409 run_in_progress named is not this chat's (a card's run, or another chat's edit holds the
    // group's AI slot): it is not followed here. The call waits for the Flow instead, with no error and no run line.
    const leaveForFlow = () => {
      state.runId = null
      state.runDisplay = null
      trackedRunId = null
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
        await loadActivities(chatId, gen)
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
        showRunDetail(run)
        await readTurnPages(chatId, state.turns.at(-1)?.seq ?? 0, current)
        if (!current()) return
        await loadActivities(chatId, gen)
        if (!current()) return
        continue
      }
      const afterSeq = bodyState(runId, 'failed') === 'present' ? state.turns.at(-1)?.seq ?? 0 : 0
      const result = await finalTurnRead(chatId, current, afterSeq)
      if (!current() || result.status === 'discarded') return
      terminalRuns.set(runId, run)
      renderTerminal(chatId, run, result)
      noteRunEnd(chatId, gen, runEndOf(run))
      state.runId = null
      state.cancelling = false
      await loadFinalActivities(chatId, gen)
      return
    }
    if (current()) {
      showRunUnconfirmed(chatId, runId, startedAt)
      // an end that could not be confirmed is not answered again automatically (it may have failed).
      noteRunEnd(chatId, gen, 'failed')
      state.runId = null
      state.cancelling = false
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

  /**
   * starts the chat AI run on `providerId` and on nothing else — it is not read from the
   * selection again here, and an empty / unknown / unlisted id never falls back to the server default or to another
   * connection: the run ends with the `no_provider` notice and no /start request.
   *
   * 0067 #46: `forSeq` is the sent message this call answers (null: the button, or a follow-up). When another tab's run already
   * owns the chat (409 run_in_progress) that run is followed and the message is marked to be answered after it; a
   * follow-up call itself passes null (its marks are already called for).
   */
  async function startAiRun(providerId: string, providerOrigin?: ProviderOrigin, forSeq: number | null = null,
    flowRetry = false): Promise<StartOutcome> {
    const chatId = state.activeChatId
    if (!chatId || running.value) return 'skipped'
    if (!providerId || !hasProviders.value || !state.providers.some((p) => p.id === providerId)) {
      notify('warning', 'no_provider')
      return 'failed'
    }
    const gen = chatGen
    const stale = () => disposed || gen !== chatGen
    state.runId = 'starting'
    // D: from the press on — the AI this call is pinned to and the access the user's mode gives
    // it; the run detail later replaces both with what the server applied.
    state.runDisplay = { providerName: providerName(providerId), access: accessOfMode(state.settings.sourceAccessMode) }
    // this press, named once. Every /start it sends carries the same id, so the server can answer
    // a resend with the run the first request admitted — running or already finished — instead of a second run.
    const requestId = newStartRequest()
    // B: until /start names the run, this press is stopped by its request id (stopStarting).
    const press: LiveStart = { chatId, requestId, stopRequested: false, stopped: false }
    liveStart = press
    const endStopped = () => {
      noteRunEnd(chatId, gen, 'stopped')
      state.runId = null
      state.cancelling = false
      notifyIfCurrent(gen, 'info', 'start_stopped')
    }
    const recoveryStarted = Date.now()
    let resends = 0
    try {
      for (;;) {
        try {
          const runId = await source.startChatRun(chatId, providerId, requestId, providerOrigin)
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
          if (press.stopped || stale()) return press.stopped ? 'stopped' : 'skipped'
          if (isStartCancelled(error)) {
            endStopped()
            return 'stopped'
          }
          // 409 run_in_progress: adopt the run that already owns the group (L0008 §5) -- unless this press was
          // stopped: it started nothing, and the run that owns the group is not the one the user stopped.
          if (error instanceof ConversationRequestError && error.code === 'run_in_progress' && error.runId) {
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
          if ((isNoResponse(error) || isStartPending(error))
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
      if (liveStart === press) liveStart = null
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
  async function startAiRunOffScreen(chatId: string, gen: number, providerId: string, providerOrigin?: ProviderOrigin, forSeq: number | null = null): Promise<void> {
    const userId = draftUserId()
    const ended = () => disposed || userId !== draftUserId()
    if (!providerId) {
      recordChatError(chatId, gen, 'invoke_failed', null, false, true)
      return
    }
    const requestId = newStartRequest()
    const recoveryStarted = Date.now()
    let resends = 0
    for (;;) {
      try {
        const runId = await source.startChatRun(chatId, providerId, requestId, providerOrigin)
        if (runId && !ended()) showRunIfOpen(chatId, runId)
        return
      } catch (error) {
        if (ended()) return
        if (error instanceof ConversationRequestError && error.code === 'run_in_progress' && error.runId) {
          // 0067 #46: the chat's run (another tab's, or the one this message was sent during) answers first; the
          // message is marked for the chat, so ending that run — watched here, or judged when the chat opens — calls once.
          if (forSeq !== null) queueFollowUp(chatId, forSeq, providerId, providerOrigin)
          showRunIfOpen(chatId, error.runId, { providerId, providerOrigin, forSeq })
          return
        }
        if ((isNoResponse(error) || isStartPending(error))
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
    if (disposed || state.activeChatId !== chatId || state.turnsStatus !== 'ready' || running.value) return
    void pollRun(chatId, runId, chatGen, adopted)
  }

  async function findActiveRun(chatId: string): Promise<string | null> {
    try {
      return await source.fetchActiveChatRun(chatId)
    } catch {
      return null
    }
  }

  /**
   * Polls the chat's active run, if the server has one. the earlier change: a failed query is asked again up to
   * `attempts` times, RUN_POLL_MS apart (the chat opening: a run missed there showed no progress until its end). A
   * recovery asks once — the next signal asks again. A manual [AI 호출] still adopts the run through 409.
   */
  async function adoptActiveRun(chatId: string, gen: number, attempts = 1): Promise<void> {
    for (let attempt = 1; ; attempt++) {
      if (!isCurrentChat(chatId, gen) || running.value) return
      try {
        const runId = await source.fetchActiveChatRun(chatId)
        if (!runId || !isCurrentChat(chatId, gen) || running.value) return
        void pollRun(chatId, runId, gen)
        return
      } catch {
        if (attempt >= attempts) return
      }
      await sleep(RUN_POLL_MS)
    }
  }

  /** B: the open chat's message is being stored: keep it, start no AI call for it. */
  function stopPendingSend(): void {
    if (!state.sending) return
    for (const item of state.pending) {
      if (!item.failed && (item.sendAction ?? state.settings.sendAction) === 'invoke_ai') stoppedSends.add(item.localId)
    }
  }

  /**
   * B: the AI call is starting and /start has not named its run. The press is stopped by its
   * request id; the answer says whether anything was started:
   * - `cancelled`: nothing was and nothing will be -- the press ends here ("stopped");
   * - `cancel_pending` / `cancelling` / `finished`: the run exists or is about to; the server stops it and /start names
   *   it, so pollRun shows it stopping and ending.
   * A stop without an answer (network) is kept for an F5 and shown as unconfirmed; the button can be pressed again.
   */
  async function stopStarting(chatId: string): Promise<StopOutcome> {
    const press = liveStart
    if (!press || press.chatId !== chatId || press.stopRequested || !source.cancelChatStart) return 'idle'
    press.stopRequested = true
    state.cancelling = true
    const gen = chatGen
    rememberStartStop({ userId: draftUserId(), chatId, requestId: press.requestId, at: Date.now() })
    try {
      const answer = await source.cancelChatStart(chatId, press.requestId)
      forgetStartStop(press.requestId)
      if (answer.state !== 'cancelled') return 'sent'
      press.stopped = true
      if (!isCurrentChat(chatId, gen) || state.runId !== 'starting' || liveStart !== press) return 'sent'
      noteRunEnd(chatId, gen, 'stopped')
      state.runId = null
      state.cancelling = false
      notify('info', 'start_stopped')
      return 'sent'
    } catch (error) {
      if (!isNoResponse(error)) forgetStartStop(press.requestId)
      press.stopRequested = false
      if (!isCurrentChat(chatId, gen)) return isNoResponse(error) ? 'unconfirmed' : 'refused'
      state.cancelling = false
      if (isNoResponse(error)) notify('warning', 'cancel_unconfirmed')
      else notify('danger', 'cancel_failed', messageOf(error))
      return isNoResponse(error) ? 'unconfirmed' : 'refused'
    }
  }

  /** B: stops left in sessionStorage by a page that was reloaded before the server answered. */
  function replayStartStops(): void {
    if (!source.cancelChatStart) return
    const userId = draftUserId()
    for (const entry of readStartStops()) {
      if (entry.userId !== userId) continue
      void source.cancelChatStart(entry.chatId, entry.requestId).then(
        () => forgetStartStop(entry.requestId),
        (error: unknown) => { if (!isNoResponse(error)) forgetStartStop(entry.requestId) },
      )
    }
  }

  /** How a stop of the open chat's run went: nothing to stop, asked and not refused, refused, or no answer (it may have arrived). */
  type StopOutcome = 'idle' | 'sent' | 'refused' | 'unconfirmed'

  /** The stop of the open chat's run, shared by [중지] and [지금 멈추고 다시 답하기] (card 3): the same requests, the same notices. */
  async function stopCurrentRun(): Promise<StopOutcome> {
    const runId = state.runId
    const chatId = state.activeChatId
    if (!chatId || state.cancelling) return 'idle'
    if (!runId) {
      stopPendingSend()
      return 'idle'
    }
    if (runId === 'starting') return stopStarting(chatId)
    state.cancelling = true
    const gen = chatGen
    try {
      await source.cancelRun(runId)
      // pollRun observes the finish and releases the button exactly once.
      return 'sent'
    } catch (error) {
      if (!isCurrentChat(chatId, gen) || state.runId !== runId) return 'sent'
      const status = error instanceof ConversationRequestError ? error.status : null
      // the run is gone already: its end is what pollRun is about to see.
      if (status === 404 || status === 410) return 'sent'
      state.cancelling = false
      // B: no answer is not a refusal -- the stop may have arrived; say so, and allow another press.
      if (isNoResponse(error)) {
        notifyIfCurrent(gen, 'warning', 'cancel_unconfirmed')
        return 'unconfirmed'
      }
      notifyIfCurrent(gen, 'danger', 'cancel_failed', messageOf(error))
      return 'refused'
    }
  }

  /** Takes the press of [지금 멈추고 다시 답하기] off the open chat's waiting messages (the marks stay). */
  function clearReplyNow(chatId: string): void {
    const marks = readFollowUps(draftUserId(), chatId)
    if (marks.some((m) => m.replyNow)) storeFollowUps(chatId, withoutReplyNow(marks))
  }

  async function stopRun(): Promise<void> {
    const chatId = state.activeChatId
    // [중지] is the person giving up this answer: a stop that [지금 멈추고 다시 답하기] left unconfirmed (no answer, the run
    // went on) must not turn it into a new call. While that stop is in flight (`cancelling`) this press does nothing.
    if (chatId && !state.cancelling) clearReplyNow(chatId)
    // 0067 #2: no run, only a wait for the Flow — [중지] gives up the wait (the card goes on).
    if (state.runId === null && !state.sending && followUp.value?.reason === 'flow_run') {
      cancelFlowWait()
      return
    }
    await stopCurrentRun()
  }

  /**
   * flowgate.v02test.0067 card 3 — stop the running answer and answer again, as ONE act.
   *
   * The press marks the waiting messages (`replyNow`, kept like the marks themselves) BEFORE it asks for the stop, so
   * the flag is there whenever the run's end is judged: by this screen, by another tab, or after an F5. The stop is the
   * one [중지] sends. The new call is not started here: settleFollowUp starts it when the run has ended (the stop is
   * confirmed by the run's own end, the same as every other end), and it calls once (`auto`) for every waiting message.
   * Pressing again while the stop is in flight, or after the flag is set, does nothing — so two presses are one call.
   */
  async function replyNow(): Promise<void> {
    const chatId = state.activeChatId
    const view = followUp.value
    if (!chatId || !view || view.stopping || state.cancelling || state.runId === null) return
    const marks = readFollowUps(draftUserId(), chatId)
    const waiting = new Set(waitingFollowUps(state.turns, marks).map((m) => m.seq))
    if (!waiting.size) return
    storeFollowUps(chatId, marks.map((m) => (waiting.has(m.seq) ? { ...m, replyNow: true } : m)))
    const outcome = await stopCurrentRun()
    // nothing was stopped (no run to stop, or the server refused): back to waiting for the run to end by itself. No
    // answer to the stop (`unconfirmed`) keeps the press: the stop may have arrived.
    if (outcome === 'idle' || outcome === 'refused') clearReplyNow(chatId)
  }

  // ── Mention / settings ─────────────────────────────────────────────────────────────
  async function issueMention(): Promise<string | null> {
    const chatId = state.activeChatId
    if (!chatId || state.copyingMention) return null
    state.copyingMention = true
    const settingsScope = state.scope ? { ...state.scope } : null
    const gen = chatGen
    try {
      const mention = await source.issueChatMention(chatId)
      // An edit_once one-shot may have just been consumed server-side.
      if (gen === chatGen) void loadSettings(settingsScope)
      return mention
    } catch (error) {
      if (isSourceLocked(error)) recordChatError(chatId, gen, 'source_locked', error, false)
      else notifyIfCurrent(gen, 'danger', 'mention_failed', messageOf(error))
      return null
    } finally {
      state.copyingMention = false
    }
  }

  function setManualCopyText(text: string | null): void {
    state.manualCopyText = text || null
  }

  async function mutateTurn(seq: number, body: string | null, done: (ok: boolean, error?: string) => void, version?: number): Promise<void> {
    const chatId = state.activeChatId
    const gen = chatGen
    const turn = state.turns.find((t) => t.seq === seq)
    if (!chatId || !source.mutateTurn || !turn) { done(false); return }
    try {
      const saved = await source.mutateTurn(chatId, seq, version ?? turn.messageVersion ?? 1, body)
      if (isCurrentChat(chatId, gen)) state.turns = mergeTurns(state.turns, [saved])
      done(true)
    } catch (error) {
      if (isCurrentChat(chatId, gen)) await readTurnPages(chatId, Math.max(0, oldestSeq() - 1), () => isCurrentChat(chatId, gen))
      done(false, messageOf(error))
    }
  }

  async function saveSettings(patch: ChatSettingsPatch): Promise<boolean> {
    if (state.savingSettings || state.pendingSourceMode) return false
    const gen = scopeGen
    const scope = state.scope ? { ...state.scope } : null
    if ('source_access_mode' in patch && !scope) return false
    const request = ++settingsRequest
    state.savingSettings = true
    let docSaved = null as { chatId: string; chatGeneration: number; timeoutSeconds: number | null; commandTimeoutSeconds: number | null } | null
    try {
      // 채팅 최대 시간 / 명령 실행 제한 are the chat's own settings; the rest is mine (/me/chat-settings).
      const { timeout_seconds, command_timeout_seconds, ...userPatch } = patch
      const chatId = state.activeChatId
      const chatGeneration = chatGen
      let timeoutSeconds = state.settings.timeoutSeconds ?? null
      let commandTimeoutSeconds = state.settings.commandTimeoutSeconds ?? null
      if ('timeout_seconds' in patch || 'command_timeout_seconds' in patch) {
        if (!chatId || !source.saveChatDocSettings) return false
        const docPatch: ChatDocSettingsPatch = {}
        if ('timeout_seconds' in patch) docPatch.timeout_seconds = timeout_seconds
        if ('command_timeout_seconds' in patch) docPatch.command_timeout_seconds = command_timeout_seconds
        const saved = await source.saveChatDocSettings(chatId, docPatch)
        timeoutSeconds = saved.timeoutSeconds ?? null
        commandTimeoutSeconds = saved.commandTimeoutSeconds ?? null
        docSaved = { chatId, chatGeneration, timeoutSeconds, commandTimeoutSeconds }
      }
      // Only the chat's own times changed (e.g. the 대화 tab's context is being typed and not valid yet): nothing to
      // send to /me/chat-settings, the confirmed times are taken as they are.
      if (docSaved && !Object.keys(userPatch).length) {
        if (!isCurrentChat(docSaved.chatId, docSaved.chatGeneration) || !settingsCurrent(gen, scope) || request !== settingsRequest) return false
        state.settings.timeoutSeconds = timeoutSeconds
        state.settings.commandTimeoutSeconds = commandTimeoutSeconds
        return true
      }
      const settings = await source.saveChatSettings(userPatch, scope ?? undefined)
      if (chatId && !isCurrentChat(chatId, chatGeneration)) return false
      settings.timeoutSeconds = timeoutSeconds
      settings.commandTimeoutSeconds = commandTimeoutSeconds
      return settingsCurrent(gen, scope) && request === settingsRequest && applySettings(settings, scope)
    } catch (error) {
      // F108-6: the chat's own PATCH may have been stored before /me/chat-settings failed. Those times are on the
      // server now, so they are kept in the confirmed settings (the window redraws them); only the rest goes back.
      if (docSaved && isCurrentChat(docSaved.chatId, docSaved.chatGeneration)) {
        state.settings.timeoutSeconds = docSaved.timeoutSeconds
        state.settings.commandTimeoutSeconds = docSaved.commandTimeoutSeconds
      }
      if (settingsCurrent(gen, scope)) notify('danger', 'settings_failed', messageOf(error))
      return false
    } finally {
      if (settingsCurrent(gen, scope)) state.savingSettings = false
    }
  }

  /** Server-confirmed only: the selection moves once the PATCH answers. */
  async function setSourceMode(mode: SourceAccessMode): Promise<void> {
    if (state.pendingSourceMode || state.savingSettings || !state.scope || mode === state.settings.sourceAccessMode) return
    const gen = scopeGen
    const scope = { ...state.scope }
    const request = ++settingsRequest
    state.pendingSourceMode = mode
    try {
      const settings = await source.saveChatSettings({ source_access_mode: mode }, scope)
      if (settingsCurrent(gen, scope) && request === settingsRequest) applySettings(settings, scope)
    } catch (error) {
      if (settingsCurrent(gen, scope)) notify('danger', 'source_mode_failed', messageOf(error))
    } finally {
      if (settingsCurrent(gen, scope) && request === settingsRequest) state.pendingSourceMode = null
    }
  }

  function pushActivity(activity: ConversationActivity): void {
    state.activities = upsertActivity(state.activities, activity)
  }

  function dismissNotice(): void {
    state.notice = null
  }

  function dispose(): void {
    stopProviderChanges()
    state.changeWindowEpoch += 1
    disposed = true
    titleGuard.disposed = true
    if (typeof window !== 'undefined') window.removeEventListener('storage', onStorage)
    stopRevealWatch()
    const wait = flowWait
    flowWait = null
    wait?.wake?.()
    const poll = livePoll
    livePoll = null
    poll?.wake?.()
    recovery = null
    deferredRefresh = null
    unsubscribe?.()
    unsubscribe = null
  }

  void loadSettings(state.scope)
  replayStartStops()
  sweepStoredSends()

  return {
    state: readonly(state) as DeepReadonly<ConversationState>,
    activeChat,
    timeline,
    running,
    followUp,
    flowRunning,
    startStop,
    hasProviders,
    submission,
    supportsActivities: source.supportsActivities,
    titleGuard: readonly(titleGuard),
    titleRevision,
    setScope,
    providersLoaded,
    reloadChats,
    recoverChatList,
    resendInterrupted,
    selectChat,
    renameActiveChat,
    createChat,
    startDraft,
    showDraft,
    holdFirstSend,
    heldDraftIntent,
    setChatTitle,
    loadOlder,
    catchUp,
    recover,
    send,
    retry,
    reportRead,
    decideCommand,
    selectProvider,
    retryChatProvider,
    setCheckpoint,
    supportsChatDocSettings: !!(source.fetchChatDocSettings && source.saveChatDocSettings),
    invokeAi,
    stopRun,
    replyNow,
    cancelFlowWait,
    wakeFlowWait,
    issueMention,
    setManualCopyText,
    mutateTurn,
    saveSettings,
    setSourceMode,
    pushActivity,
    notify,
    dismissNotice,
    dispose,
  }
}
