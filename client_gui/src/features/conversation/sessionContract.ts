// Conversation session contract: screen parameters, refresh requests, the state shape and the session's public API.
import type { ComputedRef, DeepReadonly } from 'vue'
import type { CreateChatOptions } from './api'
import type { ConversationSource } from './conversationSource'
import type { DraftOwner, DraftSendSnapshot } from './drafts'
import type { FollowUpView } from './followUps'
import type { SubmissionPhase, SubmissionTrace } from './submissionTrace'
import type { PendingTurn, TimelineItem } from './timeline'
import type {
  ChatProvider,
  ChatSettings,
  ChatSettingsPatch,
  ChatSummary,
  ChatAutoTitle,
  CheckpointKind,
  CommandDecision,
  ConversationActivity,
  ConversationParticipant,
  ConversationScope,
  ConversationTurn,
  ProviderOrigin,
  RunDisplay,
  SendAction,
  SourceAccessMode,
  StatusTone,
  TurnText,
} from './types'

// L0004 §1-5 screen parameters (same values as the v0.1 ConversationView).
export const TURN_PAGE_SIZE = 50
export const PREPEND_PAGE_SIZE = 10
export const CATCHUP_MAX_ROUNDS = 20
export const SEND_RETRY_MAX = 2
/** Waits before a message whose send got no answer or a 5xx is sent again by itself; after the last one it stays failed. */
export const SEND_RESEND_DELAYS_MS: readonly number[] = Object.freeze([5000, 10000, 20000, 30000])
export const RUN_POLL_MS = 2500
/**
 * how often a call that waits for the Flow (a card's run) looks at the Flow's run again. The
 * Designer's own run lock (ConversationPanel `sourceLocked` going off) wakes it at once.
 */
export const FLOW_WAIT_POLL_MS = 5000
export const RUN_POLL_MAX = 480
export const FINAL_TURN_READ_ATTEMPTS = 3
// T-A2 (NR ⑤): the activity read after a run ended is tried as often as its final turn read.
export const FINAL_ACTIVITY_READ_ATTEMPTS = FINAL_TURN_READ_ATTEMPTS
// T-A2 (NR ②): the shortest gap between two catch-ups started by coming back to the panel.
export const REVISIT_CATCHUP_MIN_MS = 3000
export const RUN_HISTORY_INITIAL_LIMIT = 20
export const RUN_DETAILS_BATCH = 20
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

export type LoadStatus = 'idle' | 'loading' | 'ready' | 'error'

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
  /** my default AI as the providers call names it (null = none); the AI picker lists it first. */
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
  /** Seq of the answer whose [Allow this time] was pressed, until its AI call started or failed; null = none. */
  edgeAllowing: number | null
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
  /** The server made the chat; called at once, also when the screen moved on (then `onCreated` is not). */
  onMade?(): void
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
  /** The create intents of this draft that made a chat already: a bubble held with one is not the message sent now. */
  spentIntents?: readonly string[]
  /** The held bubble (local id) tried again as itself: it keeps its create intent, a spent one too. */
  retryOf?: string
  body: string
  providerId: string
  /** how `providerId` was chosen. */
  providerOrigin?: ProviderOrigin
  sendAction: SendAction
  /** ids of the message images the first message carries. */
  images?: string[]
  /** the text files the first message carries. */
  texts?: TurnText[]
  /** Id of the voice recording the first message carries. */
  audio?: string
  /** What the input sent (absent when the bubble itself is tried again). */
  snapshot?: DraftSendSnapshot
}

export interface ConversationSession {
  readonly state: DeepReadonly<ConversationState>
  readonly activeChat: ComputedRef<DeepReadonly<ChatSummary> | null>
  readonly timeline: ComputedRef<TimelineItem[]>
  readonly running: ComputedRef<boolean>
  /**
   * the open chat's messages waiting for the answer after the current one (null: none, or
   * no run to wait for). Card 3 puts its [Stop now and answer again] next to this line; card 4 waits on it for a Flow run.
   */
  readonly followUp: ComputedRef<FollowUpView | null>
  /**
   * the open chat last saw its Flow's Graph run running / paused / stopping (from a refused
   * call or the Flow wait's reads). The panel shows «Flow running» from this and the Designer's run lock.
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
  /** The Flow's source mode may have changed on the server (another window, an AI call): reads it again and shows it. */
  refreshSourceMode(): Promise<void>
  /**
   * 0060: sends again, one by one, the open chat's messages whose last try got no answer or a 5xx (a dropped
   * connection, a server or DB restart) — under their own idempotency key, so one the server did store is not stored
   * twice. Refused messages (4xx) stay with their reason and retry. Called when the connection is back: a message that
   * failed only a moment ago keeps waiting for its time (SEND_RESEND_DELAYS_MS) unless the browser itself came back
   * `online`, and one past the limit or stopped by the user is left to its retry.
   */
  resendInterrupted(online?: boolean): Promise<void>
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
  /** The messages of this draft owner (a chat, or a new chat not made yet) the server has not stored yet. */
  unsentOf(owner: DraftOwner): readonly PendingTurn[]
  /**
   * shows the first message of a new chat at once — before its chat is created — as a bubble
   * marked Sending, and keeps it in this browser until the server answers (F5). Keyed by user x Flow x draft intent;
   * createChat hands it over to the chat it made and `send` sends it there with the key it was given now. The same
   * text held already in this draft (a failed try) is reused, with its key and create intent — unless that intent made
   * a chat since: then the failed bubble is replaced by a new message. Null: nothing to hold.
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
  /** After a decision on the open chat that another part sent: activity reads that began before now are dropped, and a new one is made. */
  rereadActivities(): Promise<void>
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
   * [Allow this time] under the blocked answer `seq`: registers the permission and calls the AI with it. The answer shows
   * as allowed once that call started; after a failure the button can be pressed again. One press at a time.
   */
  allowEdgeOnce(seq: number): Promise<void>
  /**
   * Stops the open chat's AI call wherever it is: while its message is being stored the
   * message is kept and the call is not started; while the call is starting the press is stopped by its request id
   * (the run id is not known yet); a running call is cancelled by its run id.
   */
  stopRun(): Promise<void>
  /**
   * [Stop now and answer again]: stops the open chat's run the way [Stop] does and, once
   * the stop is confirmed (the run has ended, not before), calls the AI once more; that call reads the waiting messages
   * too. Only while a message waits (`followUp`); pressing it again meanwhile does nothing. A refused stop leaves the
   * run and the waiting messages as they were.
   */
  replyNow(): Promise<void>
  /**
   * [Stop] of the «Answer continues after the card run» line — gives up the wait only (the
   * messages stay stored, no call follows). The card's run goes on: nothing is sent to the Flow.
   */
  cancelFlowWait(): void
  /** the Flow's run lock went off (the Designer saw it): a waiting call looks again now. */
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

/** A message stored without the input's own submit: resent by itself, by its retry, or after a reload. */
export interface ResentMessage {
  /** The chat's draft. */
  owner: DraftOwner
  /** The stamp of the draft it was sent from (null: it had no typed text). */
  stamp: string | null
  /** What the input sent; absent after a reload. */
  snapshot?: DraftSendSnapshot
  /** The once quick messages that went with it; absent after a reload. */
  quickPresses?: Readonly<Record<number, number>>
}

export interface ConversationSessionOptions {
  source?: ConversationSource
  /** Wait between AI-run polls; tests replace it. */
  sleep?: (ms: number) => Promise<void>
  /** Called with `{ auto: true }` after a send whose send action is copy_mention. */
  onAutoCopyMention?: () => void
  /** Takes a resent message out of the input on screen; true when the input still held it. */
  onResent?: (sent: ResentMessage) => boolean
}
