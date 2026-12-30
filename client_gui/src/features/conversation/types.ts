// Conversation part models. A conversation of record is an existing CH
// document whose body is a list of turns (v0.1 ConversationView, P0003 §0-2); the part keeps
// those turns as they are and adds the frontend shapes it needs to show one timeline.

import type { TurnAudio } from './voice/api'

export type { TurnAudio }

/** Validated server title obligation. Missing/invalid metadata never implies owed. */
export interface ChatAutoTitle {
  state: 'owed' | 'claimed' | 'done' | 'manual' | 'failed'
  provisionalTitle: string
}

/** One conversation (a CH document) the chat list can switch to. */
export interface ChatSummary {
  autoTitle?: ChatAutoTitle | null
  id: string
  title: string
  updatedAt: string | null
}

/**
 * how a chat's AI came to be the selected one — sent with the AI call and kept on the
 * run (`ai_invoke_runs.client_provider_origin`), so a run on an unexpected AI can be traced to the path that chose it.
 * 'user_pick' = picked on this screen, 'stored' = the chat's stored pick, 'last_answered' = the AI that last answered
 * in the chat (no stored pick), 'default_fallback' = my default AI (nothing else usable, or a new chat untouched).
 */
export type ProviderOrigin = 'user_pick' | 'stored' | 'last_answered' | 'default_fallback'

/** Where the conversations live: the Designer's active Flow is a v0.1 group. */
export interface ConversationScope {
  projectId: string
  /** v0.1 group id (`project.module.group`) — FlowRef.groupId. */
  groupId: string
}

/** One stored turn (P0003 §0-2 — same fields the server returns). */
export interface ConversationTurn {
  messageVersion?: number
  deletedAt?: string | null
  seq: number
  speaker: 'user' | 'ai' | string
  participantKey?: string | null
  /** The AI / model badge (a badge only, identity is participantKey). */
  displayName?: string | null
  body: string
  /** the message images the turn points at (metadata only; bytes come from `url`). */
  images?: TurnImage[]
  /** the long texts pasted into the message, kept as files (metadata only; the text comes from `url`). */
  texts?: TurnText[]
  /** A voice message's recording (metadata only; the body already holds its transcript). */
  audio?: TurnAudio
  /** Server attribution only; null / missing is unknown. */
  sourceRunId?: string | null
  basedOnSeq?: number | null
  staleSinceSeq?: number | null
  /**
   * the answer of a read chat that started while a card of the Flow ran — the files it read
   * may have been in the middle of the card's change («Content seen during the card run»). Only an AI turn carries it.
   */
  observedDuringCardRun?: boolean
  /**
   * the `[name](fg-attachment:<key>)` links of the body with the current state of each file (server
   * `attachment_links`, one entry per key in first-seen order). Missing = the server did not say (a message not
   * stored yet).
   */
  attachmentLinks?: TurnAttachmentLink[]
  /** What the edge level of the call that wrote this AI answer means for the screen; null / absent for an ordinary turn. */
  edgeContext?: EdgeContext | null
  createdAt: string | null
}

/** A step the server found missing when the strong edge level blocked an answer's work. */
export type EdgeStep = 'requirement' | 'investigation' | 'design'

/** The work the strong edge level blocked in one answer, which a person may allow once. */
export interface EdgeAllow {
  /** The AI's own words (shown as text only); null when it left none — the row then names `action`. */
  text: string | null
  /** What the server refused; null when the AI stopped by itself. */
  action: 'source_change' | 'card_run' | null
  missingSteps: EdgeStep[]
  /** Who may press the button. */
  participantKey: string | null
  /** The permission is taken by a call or used. */
  allowed: boolean
}

export interface EdgeContext {
  /** The edge level could not be read, so this answer was given at the base level. */
  fallback: boolean
  allow: EdgeAllow | null
}

/**
 * One linked Flow attachment of a turn as the server reports it now. `available`: the key is still in the Flow (name and
 * size are the current ones). `replaced`: the key is gone and exactly one file of the same name is there instead
 * (`replacementKey`; name and size are that file's). `deleted`: no file — `name` is the original name when the server
 * could tell it, `size` is null.
 */
export interface TurnAttachmentLink {
  key: string
  status: 'available' | 'replaced' | 'deleted'
  name: string | null
  size: number | null
  replacementKey: string | null
}

/** one message image as the server lists it on a turn (never the bytes). */
export interface TurnImage {
  imageId: string
  mediaType: string
  size: number
  width: number
  height: number
  /** The authenticated content endpoint; fetch it with the session's request, never as a bare `<img src>`. */
  url: string
}

/** one pasted text file as the server lists it on a turn (never the text itself). */
export interface TurnText {
  textId: string
  name: string
  /** Bytes. */
  size: number
  chars: number
  lines: number
  /** The first line with something in it, cut short. */
  head: string
  /** The authenticated content endpoint. */
  url: string
}

/** P0003 §0-4. */
export interface ConversationParticipant {
  key: string
  kind: 'user' | 'ai' | string
  displayName: string | null
  lastReadSeq: number
}

/** One page of GET /documents/{id}/conversation/turns. */
export interface TurnsPage {
  myParticipantKey?: string | null
  turns: ConversationTurn[]
  participants: ConversationParticipant[]
  myReadSeq: number | null
  headSeq: number
  nextAfterSeq: number | null
  prevBeforeSeq: number | null
}

/** Server state of record of a command request — all eight, never inferred. */
export type CommandStatus =
  | 'pending_approval'
  | 'approved'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'timed_out'
  | 'cancelled'
  | 'rejected'

/**
 * What a command shows: the server status, or one of the two optimistic client-only
 * states while this client's own decision is in flight. The optimistic states
 * never come from the server and always fall back to a server status.
 */
export type CommandState = CommandStatus | 'approving' | 'rejecting'

/** Who rejected a request: the user's command policy or the user. */
export type CommandRejectedBy = 'policy' | 'user'

export type AnchorPosition = 'before' | 'after'
/** How the server placed an activity. */
export type AnchorState = 'reply' | 'run_start' | 'ambiguous' | 'unresolved'

/**
 * The server-decided place of a command / run change in the conversation: before or after
 * turn `seq` (`0` = before the first turn). `seq` is null while the server could not place
 * it; the timeline then keeps it after the turns instead of guessing from `createdAt`.
 */
export interface ActivityAnchor {
  seq: number | null
  position: AnchorPosition | null
  state: AnchorState | null
}

/** An AI request to run a command, waiting in the timeline for the user. */
export interface CommandRequestActivity {
  kind: 'command'
  /** request_id */
  id: string
  runId?: string | null
  createdAt: string | null
  /** The command line or a description of what will run. */
  command: string
  cwd?: string | null
  state: CommandState
  /** Cancel / failure reason code (`chat_command_*`, the design); null otherwise. */
  errorCode?: string | null
  /** Set only on a rejected request. */
  rejectedBy?: CommandRejectedBy | null
  exitCode?: number | null
  timedOut?: boolean
  durationMs?: number | null
  /** When the process started; null while it never ran (pending, rejected, withdrawn). */
  startedAt?: string | null
  /**
   * The stored stdout / stderr tails (the server keeps the last 64 KiB of each, redacted).
   * They are only meaningful once `startedAt` is set; the `*Truncated` flags say the start was cut.
   */
  stdout?: string | null
  stderr?: string | null
  stdoutTruncated?: boolean
  stderrTruncated?: boolean
  /** Extra text a source supplies (not used by the HTTP source). */
  detail?: string | null
  anchor?: ActivityAnchor | null
  /** The server refused this user's decision (403): the command keeps its state, without buttons. */
  decisionForbidden?: boolean
}

/**
 * The server's count of the commands one AI run asked for (`GET /chat-activity` `command_runs`). It covers every stored
 * command, while the activity read lists only the newest ones and the ones that have not ended.
 */
export interface CommandRunActivity {
  kind: 'command_run'
  /** `command_run:<run id>` */
  id: string
  runId: string
  /** When the first command of the run was asked for. */
  createdAt: string | null
  total: number
  counts: Partial<Record<CommandStatus, number>>
  anchor?: ActivityAnchor | null
}

/** One changed file of a run change; numbers are null when git has none (binary). */
export interface WorkChangeFile {
  path: string
  /** git name-status letter (`A`, `M`, `D`, `T` …), null when unknown. */
  status: string | null
  insertions: number | null
  deletions: number | null
}

/** File changes one AI run produced, recorded where they happened. */
export interface WorkChangeActivity {
  kind: 'change'
  /** One run change per run: the run id. */
  id: string
  runId: string
  createdAt: string | null
  files: WorkChangeFile[]
  /** Run totals; insertions / deletions are null when no file has numbers. */
  filesChanged: number
  insertions: number | null
  deletions: number | null
  anchor?: ActivityAnchor | null
}

/** One side of a stored run change file diff (same payload as the Group changes diff). */
export interface RunFileDiffSide {
  exists: boolean
  binary: boolean
  truncated: boolean
  size: number
  content: string | null
}

/** GET /chat-activity/{doc}/runs/{run}/diff?path= — run start / run end content of one path. */
export interface RunFileDiff {
  runId: string
  path: string
  status: string
  old: RunFileDiffSide
  new: RunFileDiffSide
}

export type StatusTone = 'info' | 'success' | 'warning' | 'danger'

/** A state event of the conversation run itself (AI run started / finished / failed …). */
export interface StatusActivity {
  kind: 'status'
  id: string
  createdAt: string | null
  tone: StatusTone
  /** Read-derived run status; never treated as a durable server event. */
  runId?: string
  chatId?: string
  runResult?: AiRunState
  /** A known event (`gui.conversation.status.<code>`), or null when `text` says it all. */
  code: string | null
  /** Source-supplied text, or extra detail appended to a known event. */
  text: string | null
  /**
   * D: the run in progress line (`run_running`) — the AI connection name and the read / edit
   * access the run got. Null parts are not known yet (an adopted run before its first detail read).
   */
  run?: RunDisplay
  /** B: a recorded chat error (send / AI call / command decision refused) kept in the history. */
  chatError?: boolean
}

/**
 * D: the read / edit access a chat run actually got (its token's `source_access`).
 * `execute` is a read token that may run commands (`command_access=execute`).
 */
export type ChatSourceAccess = 'read' | 'execute' | 'read_write'

/** D: what the one run in progress line shows. */
export interface RunDisplay {
  providerName: string | null
  access: ChatSourceAccess | null
}

/** A same-name attachment already on a request's target document (server `conflict`). */
export interface ConversationAttachmentConflict {
  readonly docId: string
  readonly filename: string
  readonly caseOnly: boolean
  readonly size: number
  readonly sha256: string | null
}

/**
 * one AI attachment upload request as the chat reads it (`GET /chat-activity` `attachments`).
 * The same shape the card tab's request row takes, so the container's row component draws either.
 */
export interface ConversationAttachmentRequest {
  readonly id: string
  readonly origin: string
  readonly status: string
  readonly projectId: string | null
  readonly flowId: string | null
  readonly nodeKey: string | null
  readonly targetDocId: string | null
  readonly targetTitle: string | null
  readonly runId: string | null
  readonly providerName: string | null
  readonly filename: string
  readonly originalFilename: string | null
  readonly size: number
  readonly contentType: string | null
  readonly sha256: string | null
  readonly note: string | null
  readonly decision: 'keep_both' | 'overwrite' | null
  readonly decidedBy: string | null
  readonly decidedAt: string | null
  readonly finalDocId: string | null
  readonly finalFilename: string | null
  readonly errorCode: string | null
  readonly expiresAt: string | null
  readonly createdAt: string | null
  readonly preview: 'text' | 'image' | null
  readonly conflict: ConversationAttachmentConflict | null
}

/** One run's requests, placed by the server (after the run's last AI reply). */
export interface ConversationAttachmentGroup {
  readonly id: string
  readonly runId: string | null
  readonly anchorSeq: number | null
  readonly anchorPosition: 'before' | 'after' | null
  readonly anchorState: string | null
  readonly createdAt: string | null
  readonly pending: number
  readonly requests: readonly ConversationAttachmentRequest[]
}

/**
 * the AI attachment upload requests one run made, shown as one block right below that run's
 * AI message (server anchor: after the run's last reply). `id` is the run id (or the request id without a run).
 */
export interface AttachmentRequestActivity {
  kind: 'attachments'
  id: string
  runId: string | null
  createdAt: string | null
  pending: number
  requests: readonly ConversationAttachmentRequest[]
  anchor?: ActivityAnchor | null
}

/**
 * one chat AI request to delete a test evidence file as the chat reads it (`GET /chat-activity` `evidence_deletes`).
 * The same shape the container's evidence delete row takes.
 */
export interface ConversationEvidenceDeleteRequest {
  readonly id: string
  readonly status: string
  readonly tsDocId: string | null
  readonly cardName: string | null
  readonly caseId: string | null
  readonly attempt: number | null
  readonly kind: string | null
  readonly key: string | null
  readonly filename: string
  readonly size: number
  readonly contentType: string | null
  readonly preview: 'text' | 'image' | null
  readonly inReport: boolean
  readonly note: string | null
  readonly providerName: string | null
  readonly runId: string | null
  readonly resultCode: string | null
  readonly decidedBy: string | null
  readonly decidedAt: string | null
  readonly expiresAt: string | null
  readonly createdAt: string | null
}

/** One run's evidence delete requests, placed by the server like the upload requests. */
export interface ConversationEvidenceDeleteGroup {
  readonly id: string
  readonly runId: string | null
  readonly anchorSeq: number | null
  readonly anchorPosition: 'before' | 'after' | null
  readonly anchorState: string | null
  readonly createdAt: string | null
  readonly pending: number
  readonly requests: readonly ConversationEvidenceDeleteRequest[]
  readonly bulk?: ConversationEvidenceDeleteBulk | null
}

/** The latest bulk delete / reject of a block as the server carries it out (null when there is none). */
export interface ConversationEvidenceDeleteBulk {
  readonly id: string
  readonly decision: 'delete' | 'reject'
  readonly running: boolean
  readonly total: number
  readonly processed: number
  readonly done: number
  readonly skipped: number
  readonly failed: number
}

/** the evidence delete requests one run made, shown as one block below that run's AI message. */
export interface EvidenceDeleteRequestActivity {
  kind: 'evidence_deletes'
  id: string
  runId: string | null
  createdAt: string | null
  pending: number
  requests: readonly ConversationEvidenceDeleteRequest[]
  bulk?: ConversationEvidenceDeleteBulk | null
  anchor?: ActivityAnchor | null
}

/** The two kinds of file request an AI run makes: a test evidence file to delete, a file to attach to a card. */
export type FileRequestKind = 'evidence' | 'attachment'
/** `accept` deletes the evidence or attaches the file. */
export type FileRequestDecision = 'accept' | 'reject'
export type FileRequestActivity = AttachmentRequestActivity | EvidenceDeleteRequestActivity

/** A request of either kind: what both have, and the fields of one kind when it has them. */
export type FileRequest =
  & Pick<ConversationEvidenceDeleteRequest, keyof ConversationEvidenceDeleteRequest & keyof ConversationAttachmentRequest>
  & Partial<ConversationEvidenceDeleteRequest>
  & Partial<ConversationAttachmentRequest>

export interface FileRequestTarget {
  docId: string
  title: string | null
}

/** How one upload is attached: the target the user saw, and what happens to a file of the same name there. */
export interface FileRequestApproval {
  expectedDocId: string
  conflict: 'keep_both' | 'overwrite'
  existingSha256: string | null
}

/** A refused call: the name of its text, and the document the card has now when that is what changed. */
export interface FileRequestRefusal {
  code: string
  target: FileRequestTarget | null
}

export type FileRequestPreview =
  | { kind: 'text'; text: string; truncated: boolean }
  /** A URL to show, or the bytes. */
  | { kind: 'image'; image: string | Blob }
  | { kind: 'binary' }

/** A bulk call is carried out by the server afterwards (`bulk`), or is done when it answers. */
export interface FileRequestBulkAnswer {
  bulk?: ConversationEvidenceDeleteBulk | null
  left?: { skipped: number; failed: number } | null
  decided?: readonly FileRequest[]
}

/** The server calls of one kind. The container hands them in (ConversationPanel `fileRequestServices`). */
export interface FileRequestService {
  decide(request: FileRequest, decision: FileRequestDecision, approval: FileRequestApproval | null): Promise<FileRequest>
  decideMany(decision: FileRequestDecision, requests: readonly FileRequest[]): Promise<FileRequestBulkAnswer>
  preview(request: FileRequest): Promise<FileRequestPreview>
  download(request: FileRequest): Promise<{ blob: Blob; name: string }>
  refusalOf(error: unknown): FileRequestRefusal
  /** Shows the file an approved request became. */
  showFile?(request: FileRequest): void
}
export type FileRequestServices = Partial<Record<FileRequestKind, FileRequestService>>

/**
 * what a message's file chips need from the panel (ConversationPanel provides it): the Flow the chat
 * belongs to (downloads go to that Flow's attachment API) and the container's "show this file in the attachment window"
 * (`focusAttachment` prop; resolves false when the file or the window is not there). Without it a chip still draws;
 * its buttons report that the file could not be reached.
 */
export interface AttachmentLinkContext {
  flowId: () => string | null
  focus: (flowId: string, key: string) => Promise<boolean>
}
export const ATTACHMENT_LINK_CONTEXT = 'fg.conversation.attachmentLinkContext'

/** the two card kinds the kind choice row switches between (requirement / bug). */
export type KindChoiceKind = 'R' | 'B'

/** Whether the row may be drawn for a start card now, and the kind that card has (null: not a requirement / bug). */
export interface KindChoiceGate {
  readonly shown: boolean
  readonly kind: KindChoiceKind | null
}

/** A switch's answer; `code` is the server's refusal code (or its HTTP status) as it is shown. */
export type KindChoiceOutcome = { readonly ok: true } | { readonly ok: false; readonly code: string }

/**
 * what the kind choice row needs from its container (the Designer hands it in through
 * the panel's `kindChoice` prop). `gate` decides — by the rule of the Inspector's 「요구사항 ▾」 badge — whether the row
 * of the card `docId` may be drawn now; `change` switches that card's kind only (its body stays as it is). Without a
 * host (a container that does not offer it) the marker is still hidden and no row is drawn.
 */
export interface KindChoiceHost {
  gate(docId: string): Promise<KindChoiceGate>
  change(docId: string, kind: KindChoiceKind): Promise<KindChoiceOutcome>
}

/** What a message's kind choice row reaches through the panel (ConversationPanel provides it). */
export interface KindChoiceContext {
  host: () => KindChoiceHost | null
  /** A refused switch: the panel's notice shows the server's code. */
  failed: (code: string) => void
}
export const KIND_CHOICE_CONTEXT = 'fg.conversation.kindChoiceContext'


/** One case of a self-check request; `verdict` is what the AI recorded once it was approved. */
export interface CaseSelfCheckCase {
  readonly caseId: string
  readonly label: string
  readonly verdict: 'pass' | 'fail' | null
}

export type CaseSelfCheckStatus = 'pending' | 'approved' | 'rejected' | 'cancelled'

/** A chat AI asks to judge the listed test cases itself (`GET /chat-activity` `case_self_checks`). */
export interface CaseSelfCheckActivity {
  kind: 'case_self_check'
  /** The request id. */
  id: string
  runId: string | null
  createdAt: string | null
  providerName: string | null
  status: CaseSelfCheckStatus
  /** The person's setting approved it, nobody pressed a button. */
  autoApproved: boolean
  cases: readonly CaseSelfCheckCase[]
  anchor?: ActivityAnchor | null
}

export type ConversationActivity =
  | CommandRequestActivity
  | CommandRunActivity
  | WorkChangeActivity
  | StatusActivity
  | AttachmentRequestActivity
  | EvidenceDeleteRequestActivity
  | CaseSelfCheckActivity

/** The activities TimelineActivity draws (commands and the request blocks have their own components). */
export type TimelineActivityEntry = WorkChangeActivity | StatusActivity

/** The decisions the card offers (the wire also has `cancel`, not offered here — the design). */
export type CommandDecision = 'approve' | 'reject'

/** A provider the composer's AI select offers (GET /ai-invoke/providers). */
export interface ChatProvider {
  id: string
  name: string
  /** 'user' = one of my own AI, 'system' = a system AI; absent = the server did not say (shown as a system AI). */
  owner?: 'system' | 'user'
}

export interface ProviderList {
  providers: ChatProvider[]
  defaultProviderId: string | null
}

/** The signed-in user's context checkpoint of one chat (GET/PATCH /documents/{doc_id}/conversation/settings). */
export interface ChatDocSettings {
  checkpointSeq: number | null
  /** 'include' = send from the checkpoint message, 'exclude' = from the next message; null without a checkpoint. */
  checkpointKind: CheckpointKind | null
}

export type CheckpointKind = 'include' | 'exclude'

export interface ChatDocSettingsPatch {
  context_checkpoint_seq?: number | null
  context_checkpoint_kind?: CheckpointKind
}

export type SendAction = 'copy_mention' | 'invoke_ai' | 'none'
/** 'checkpoint' = the chat's checkpoint decides what is sent (the last 5 turns without one). */
export type ContextMode = 'recent' | 'all' | 'checkpoint' | 'checkpoint_recent'
/** AI source access mode (the earlier change/0568): read / execute (commands only) / edit / edit once. */
export type SourceAccessMode = 'read_only' | 'execute' | 'edit' | 'edit_once'
/** How the AI's chat commands are approved (one value per user, not per chat): user approval (default) / always / refuse all. */
export type CommandPolicy = 'user_approval' | 'always_approve' | 'reject'
/** How firmly a chat AI holds out against an unreasonable request (one value per user), weakest first. */
export type EdgeLevel = 'base' | 'low' | 'mid' | 'high'
export const EDGE_LEVELS: readonly EdgeLevel[] = ['base', 'low', 'mid', 'high']

/** GET/PATCH /me/chat-settings. */
export interface ChatSettings {
  /** Mine, one value each (null = default): chat timeout, command timeout, card follow-up limit. */
  timeoutSeconds?: number | null
  commandTimeoutSeconds?: number | null
  cardFollowupLimit?: number | null
  sendAction: SendAction
  contextMode: ContextMode
  checkpointMaxTurns?: number
  contextTurns: number
  sourceAccessMode: SourceAccessMode
  /** The mode pressed that waits for the running AI call to end (absent: none waits). It locks nothing. */
  sourceAccessNextMode?: SourceAccessMode
  /** The answer's mode is read only because a card holds the Flow: it widens again once the card is done. */
  sourceAccessHeldByCard?: boolean
  sourceAccessScope: ConversationScope | null
  contextTurnsPresets: number[]
  contextTurnsMin: number
  contextTurnsMax: number
  sourceAccessModes: SourceAccessMode[]
  /** Command approval — mine, saved through /me/chat-settings like send action. */
  commandPolicy: CommandPolicy
  /** Mine: a chat AI's request to judge test cases itself is approved at once. */
  caseSelfCheckAutoApprove: boolean
  /** Mine: the edge level (absent = base). */
  edgeContextLevel?: EdgeLevel
  /** The server's name of the edge level setting, the same in every language; null / absent = the server gave none. */
  edgeContextName?: string | null
  /** The AI picked in the Flow of sourceAccessScope (null = my default AI). */
  providerId?: string | null
}

/**
 * my own title AI and repeat limit as the ⚙ AI tab shows them — the existing
 * GET/PATCH /me/ai-preferences (the same API as AI management). title_provider: 'auto' (the system rule), 'off',
 * 'executor' (the AI that answered) or a provider id; repeat_count_max: mine (null = not set, 1~30; the default applies).
 */
export interface MyAiPrefs {
  title_provider: string
  title_provider_effective: string
  repeat_count_max: number | null
  repeat_count_max_effective: number
  repeat_count_default: number
  repeat_count_min: number
  repeat_count_hard_max: number
}

export interface MyAiPrefsUpdate {
  title_provider?: string
  repeat_count_max?: number | null
}

/** 'default' = `type(scope): summary`, 'custom' = in the style the project wrote. */
export type CommitMessageMode = 'default' | 'custom'

/** The two fields of GET / PATCH /projects/{project_id}/settings the settings window uses. The style stays while the default is chosen. */
export interface ProjectCommitMessage {
  commit_message_mode: CommitMessageMode
  commit_message_style: string
}

export interface ChatSettingsPatch {
  timeout_seconds?: number | null
  command_timeout_seconds?: number | null
  card_followup_limit?: number | null
  send_action?: SendAction
  context_mode?: ContextMode
  checkpoint_max_turns?: number
  context_turns?: number
  source_access_mode?: SourceAccessMode
  command_policy?: CommandPolicy
  case_self_check_auto_approve?: boolean
  edge_context_level?: EdgeLevel
  /** The Flow's AI; needs the Flow scope. */
  provider_id?: string | null
}

/** why the run's last connection failed (its fallback_history entry). */
export interface AiRunFailure {
  /** Remote Agent cause (permission_denied, workdir_missing, ...), null when not classified. */
  cause: string | null
  /** The Agent's own (secret-free) words. */
  message: string | null
  /** The Job's working directory on the Agent machine. */
  workdir: string | null
  /** The server's failure line for the connection. */
  detail: string | null
}

/** One chat AI run as the composer tracks it. */
export interface AiRunState {
  runId: string
  status: 'running' | 'finished' | 'unknown'
  endReason: string | null
  outcome?: string | null
  exitCode?: number | null
  docRef?: string | null
  actionScope?: string | null
  groupId?: string | null
  finishedAt?: string | null
  failure?: AiRunFailure | null
  /** when the run started (places a result line without a finish time). */
  startedAt?: string | null
  /** D: the run's AI connection (`provider_id` / live `provider` / the pinned request). */
  providerId?: string | null
  providerName?: string | null
  /** D: the applied read / edit access of a chat run; null when the server does not say. */
  sourceAccess?: ChatSourceAccess | null
  /**
   * the run's last message (Dying message) as its record keeps it — given only for a remote CLI run
   * (the detail's `remote_cli` is true), whose last message stays on the run record. A server-local CLI run
   * and an API run (`api_turns_used` set, already a chat turn) never carry one. Absent when the server sent none.
   */
  lastMessage?: string | null
}

/** Newest-first run-history page. */
export interface AiRunList {
  nextCursor?: string | null
  items: Array<{ runId: string; docRef: string | null; result?: AiRunState }>
  total: number | null
  hasMore: boolean
}
