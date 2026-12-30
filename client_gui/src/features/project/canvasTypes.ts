// Flow Canvas read / layout save and Flow graph draft / definition types, re-exported by types.ts.
import type { FlowQuestionState, FlowRaisedQuestion, RoleRunFields } from './runTypes'

// ── Flow Canvas ────────────────────────────────────────────
// The Canvas read / layout save contract of P0008 §2·§3·§4, camelCase. kind / state /
// ownership / identitySource / origin are open keys: a value this build does not know is
// passed through untouched and the Canvas falls back to its default look (P0008 §1.5).

/** P0008 §2.1 — `unassigned` | `v01` | `graph` | `conflict` (open key). */
export interface FlowCanvasOwnership {
  state: string
  sequenceRootDocId: string | null
  graphRevisionNo: number | null
  assignedAt: string | null
}

export interface FlowCanvasPosition {
  x: number
  y: number
  /** `saved` = stored layout, `auto` = server auto placement (never stored). */
  source: string
}

export interface FlowCanvasDocument {
  docId: string
  typeCode: string | null
  seq: number | null
  title: string | null
  docReviewStatus: string | null
  status: string | null
  supersedes: string[]
  /** a free document card's body is written (absent: not sent, read as written). */
  hasBody?: boolean
}

export interface FlowCanvasSlot {
  itemId: number
  itemSeq: number | null
  order: number
  type: string
  label: string | null
  derivedStatus: string | null
  protected: boolean
  sourceWpCardId: string | null
}

/**
 * How far a subflow is, as the server computed it: `cards` counts the inner cards (the start, the end and discarded
 * cards left out), `done` those finished. `state` is an open key: `waiting` | `running` | `intervention` | `merging` |
 * `conflict` | `done`.
 */
export interface FlowSubflowProgress {
  cards: number
  done: number
  state: string
}

/** The open inner Canvas (`subflow`), sent only when one was asked for. */
export interface FlowCanvasSubflow extends FlowSubflowProgress {
  nodeKey: string
  cardRef: FlowCardRef | null
  title: string
  startNodeKey: string | null
  endNodeKey: string | null
}

export interface FlowCanvasNode {
  /** Node identity (P0008 §1.6): opaque, stable across reads and v0.1 edits. */
  nodeKey: string
  identitySource: string
  origin: string
  kind: string
  docType: string | null
  /**
   * the type (R / B) of the root document the bound start card shows (`display_doc_type`), for display only: after a kind
   * change it differs from `docType`, the stored definition a draft save sends back. Absent on every other node.
   */
  displayDocType?: string
  title: string
  state: string | null
  position: FlowCanvasPosition
  editable: { move: boolean; structure: boolean }
  document: FlowCanvasDocument | null
  slot: FlowCanvasSlot | null
  /** S3: the Graph definition of a draft / revision node. */
  graphNode?: FlowCanvasGraphNode | null
  /** the run state of a Graph node (`node_run`); absent elsewhere. */
  nodeRun?: FlowCanvasNodeRun | null
  /** the card's document lines (`card_documents`) of a Graph / draft node; absent elsewhere. */
  cardDocuments?: FlowCanvasCardDocument[]
  /** a subflow card's progress (`cards`, `done`, `state`); absent on every other node. */
  subflow?: FlowSubflowProgress
  /**
   * the node's card title state; null on a v0.1 free document / slot node
   * and a v0.1 Flow. Absent when an older server sent none — read as null: its title cannot be edited and no version is
   * compared.
   */
  titleState?: FlowCanvasTitleState | null
  /**
   * the card's display ids (`card_ref`: `#12`, `F77-12`, `flowgate.v02test.F77-12`). null while
   * the card has no number yet; absent when an older server sent none. A screen name and lookup alias only — the node
   * key, document ids and group id stay the stored keys.
   */
  cardRef?: FlowCardRef | null
  /**
   * A command card's (`graph_node.node_type` `exec`) summary (`commands`): how many commands it holds and its last
   * run. Absent on every other node; null when the server could not read it.
   */
  commands?: FlowCardCommandsSummary | null
  /**
   * the line the card is on (`line`: its number, the `_02` suffix, whether it heads / is pinned), null for a card
   * on no line (an isolated card, no Graph definition drawn); absent when an older server sent none.
   */
  line?: FlowCanvasNodeLine | null
}

/** a card's `line` block of the Canvas read (`Lines.node_block`). */
export interface FlowCanvasNodeLine {
  lineNo: number
  /** `_02`, `_03` ...; null for line 1 (the Flow branch itself). */
  suffix: string | null
  /** The card is the first card of its line. */
  head: boolean
  /** The line's number is pinned (its branch exists, or existed): arrows never renumber it. */
  pinned: boolean
}

/** one line of the top-level `lines` block. */
export interface FlowCanvasLine {
  lineNo: number
  suffix: string | null
  /** The first card of the line; null for a line that is only an arrow (a branch arrow straight into a join point). */
  headNodeKey: string | null
  pinned: boolean
  /** The arrows carrying the line. */
  edgeIds: string[]
  /** The line's branch name (`<Flow branch>_02`) when the Flow has a git branch, else null. */
  branch: string | null
}

/**
 * the top-level `lines` block of the Canvas read — the lines of the drawn definition, the branch cards' chosen
 * continuing arrows (`mainlines`) and the plain cards fed by two or more lines (`violations`). `flowBranch` is the Flow
 * branch (line 1) when the Flow has a git branch, else null (document-only: no branch names are shown).
 */
export interface FlowCanvasLines {
  flowBranch: string | null
  lines: FlowCanvasLine[]
  mainlines: Array<{ source: string; target: string }>
  violations: Array<{ nodeKey: string; lines: number[] }>
}

/** The `commands` block of a command card on the Canvas. */
export interface FlowCardCommandsSummary {
  count: number
  /** The first command's line, for a one-line preview; null when the card holds none. */
  first: string | null
  lastRun: FlowCardCommandRunSummary | null
}

export interface FlowCardCommandRunSummary {
  runNo: number
  /** `running` | `succeeded` | `partial` | `failed` | `interrupted` (open key). */
  status: string
  total: number
  succeeded: number
  stoppedAt: number | null
  current: number | null
  startedAt: string | null
  finishedAt: string | null
}

/**
 * `card_documents` line: one document a card holds (made when the card is placed).
 * `slot` / `author` are open keys as the server sends them; `docId` is null when the line's document is gone.
 */
export interface FlowCanvasCardDocument {
  /** requirement · delegation · plan · deploy · instruction · scenario · report. */
  slot: string
  docType: string | null
  /**
   * `human` (a person writes it) | `run` (a run fills it) | `instruction_ai_or_human` (the earlier change O2: a
   * run card's instruction line — its instruction AI or a person writes it).
   */
  author: string | null
  docId: string | null
  title: string | null
  status: string | null
  docReviewStatus: string | null
  /**
   * the line's document has a body after its front matter (false
   * without a document); absent when not sent. M and WP lines are always true (the v0.1 approval rule).
   */
  hasBody?: boolean
  readonly instructionOmitted?: boolean
  readonly bodyState?: string | null
  /** (O3): AI reviews of the line's document (`ai_review_history` length); absent when not sent. */
  reviewCount?: number
  /** (O3): rejections with a reason (what the history window shows); absent when not sent. */
  rejectionCount?: number
  /** (O3): reviewCount + rejectionCount — the history button's number; absent when not sent. */
  historyCount?: number
}

/**
 * `node_run.uncarried_changes` — the earlier attempts of the card whose uncommitted
 * changes its current attempt did not take (they stay kept: the old tree or a Stop snapshot), their changed files and
 * whether a count could not be read.
 */
export interface UncarriedChanges {
  attempts: number
  files: number
  unknown: boolean
}

/**
 * the card record of the report section's policy check for the node's current attempt —
 * how many times the policy AI rejected the report and why (no card review round), and whether the report then passed
 * with the "방침 미충족" mark after the rejection cap (`limit`).
 */
export interface ReportPolicyRecord {
  rejections: number
  reasons: { reason: string; doc_id?: string | null; seq?: number | null }[]
  unmet: boolean
  limit?: number | null
}

/** P0008 §2.6 `node_run`: what the Inspector shows of a Graph node's run (status kept as the server sends it). */
export interface FlowCanvasNodeRun extends RoleRunFields {
  /** null when none; absent when not sent. */
  uncarriedChanges?: UncarriedChanges | null
  /** Existing node_run.dispatch.error_code; no result is still an open card. */
  dispatchErrorCode?: string | null
  /** node_run.dispatch.error_detail, the failed AI call's short cause; absent when not sent. */
  dispatchErrorDetail?: string | null
  /** node_run.dispatch.start_failure.reason, why the card's AI was refused (`owner_no_project_access`, ...); absent when not sent. */
  startRefusalReason?: string | null
  status: string | null
  openedAt: string | null
  finishedAt: string | null
  resultDocId: string | null
  /** the card waits for its approval; absent when not sent. */
  awaitingApproval?: boolean
  /** `instruction` | `result` | null; absent when not sent. */
  stage?: string | null
  /** the card run's instruction document; absent when not sent. */
  instructionDocId?: string | null
  /** (B-2): why the result was not approved automatically while the card awaits its approval (the latest B-1 reason, e.g. `approval_refused`, `review_not_passed:review_count_exhausted`), or null; absent when not sent. */
  reviewExhaustionApproval?: { review_count?: number | null; stage?: string | null; doc_id?: string | null; revision_no?: number | null; left_broken?: number | null } | null
  /** the server approved the test card itself: every case was judged, only the review verdict was missing. */
  judgedApproval?: { doc_id?: string | null; revision_no?: number | null } | null
  /** the broken cases (불량) a stopped test card holds now, or null; absent when not sent. */
  leftBroken?: number | null
  approvalWaitReason?: string | null
  /** the report section's policy rejections of the attempt and its "방침 미충족" mark, null when none; absent when not sent. */
  reportPolicy?: ReportPolicyRecord | null
  /**
   * the node's attempt result integration (`pending` | `integrating` | `integrated` |
   * `conflict` | `failed`, open key) and why; absent when not sent, null when the attempt has none.
   */
  integrationStatus?: string | null
  integrationReason?: string | null
  /** the card (node key) whose merge this card's merge waits for, or null; absent when not sent. */
  integrationBlockedBy?: string | null
  /** the card is held (Hold); absent when not sent. */
  hold?: boolean
  /** the card is discarded; absent when not sent. */
  discarded?: boolean
  /** the card's AI asked a question still unanswered; absent when not sent. */
  question?: boolean
  /**
   * whose turn the card's unanswered question is (`question_state`) — `ai_answering`
   * (an AI holds one of them: "AI 답변 중") or `awaiting_human` ("사람 답 대기"); null with no question. Absent when not sent.
   */
  questionState?: FlowQuestionState | null
  questionWait?: readonly { seq: number; state: string; code: string | null; message: string | null }[]
  /** the questions of all the card's attempts on any document of the Flow, answered ones too; absent when not sent. */
  raisedQuestions?: readonly FlowRaisedQuestion[]
  /**
   * the card is running now — the card settings' running lock a title save is refused by
   * (`node_running`; actually running — an AI execution of it requested / running, or its AI
   * review — never merely open); absent when not sent.
   */
  nodeRunning?: boolean
  /** the node attempt's running / requested AI executions; absent when not sent. */
  runningExecutionCount?: number
  requestedExecutionCount?: number
  /** the node's current attempt (active, else last ended), null when none; absent when not sent. */
  attemptId?: string | null
}

/** P0008 §2.6 `graph_node`: what a Graph node is, besides where it is drawn. */
export interface FlowCanvasGraphNode {
  /** `document` | `gate` | `custom` | `exec` (the command card). */
  nodeType: string
  label: string
  paletteItemId: string | null
  assignee: FlowGraphAssignee | null
  /** The start node the Flow's existing root R / B document is bound to. */
  rootBound: boolean
}

/**
 * a Graph node's own card title state — the title a person (or later the AI)
 * gave it, read with its `version` in one transaction. `version` 0 = no state yet (title null); it only grows.
 */
/** a card's display ids as the server sends them (`card_ref`). */
export interface FlowCardRef {
  /** The card number within its Flow (1, 2, …; never reused). */
  cardNo: number
  /** Within the same Flow: `#12`. */
  local: string
  /** Another Flow of the same module: `F77-12`. */
  short: string
  /** Another module: `v02test.F77-12` (null when not sent). */
  moduleRef: string | null
  /** The full id (ID Copy, search, links): `flowgate.v02test.F77-12`. */
  full: string
}

export interface FlowCanvasTitleState {
  title: string | null
  /** `human` | `ai` | null (open key). */
  titleSource: string | null
  version: number
}

export interface FlowGraphAssignee {
  kind: string
  userId: string | null
  providerId: string | null
}

/** P0008 §3 `view`: which Graph definition the Canvas shows. */
export interface FlowCanvasView {
  /** `revision` | `draft`. */
  mode: string
  revisionNo: number | null
  draftVersion: number | null
}

/** P0008 §3 `graph` block. */
export interface FlowCanvasGraphBlock {
  draft: {
    draftVersion: number
    baseRevisionNo: number | null
    updatedAt: string | null
    updatedBy: string | null
    confirmable: boolean
    /** Why the draft cannot be confirmed: `flow_owned_by_v01` | `flow_ownership_conflict`. */
    blockedReason: string | null
  } | null
  latestRevisionNo: number | null
  rootBinding: { nodeKey: string; docId: string | null; boundAtRevisionNo: number | null } | null
}

export interface FlowCanvasEdge {
  edgeId: string
  /** `execution` decides what runs next; `reference` only shows a document relation. */
  edgeClass: string
  origin: string
  source: string
  target: string
  relation: string | null
  editable: boolean
  /** the line the execution arrow carries (`line_no`), null when none; absent when not sent. */
  lineNo?: number | null
  /** the arrow continues the line of both its cards (`continues_line`); absent when not sent. */
  continuesLine?: boolean
}

export interface FlowCanvasExternalRelation {
  nodeKey: string
  relation: string
  otherDocId: string
  otherFlowId: string | null
  otherTitle: string | null
}

export interface FlowCanvasViewport {
  x: number
  y: number
  zoom: number
  /** the visible Canvas width in world units (layout save only; the server keeps it for the chat card wrap). */
  width?: number
}

/**
 * S1-3 `run` — the run the Canvas read shows (a Graph Flow's running / paused /
 * stopping run on whatever revision it pinned, else its latest run on the latest revision), whatever the view.
 */
export interface FlowCanvasRun {
  runId: string
  status: string
  revisionNo: number | null
  /** the run's event sequence (grows with every run event); absent when not sent. */
  lastEventSeq?: number
  /**
   * the run band's facts of the same read (the run read's names) — its command, idle reason,
   * AI executions and the Flow's limit, and the cards waiting for the next command. Each absent when not sent.
   */
  mode?: string | null
  idleReason?: string | null
  runningExecutionCount?: number
  requestedExecutionCount?: number
  executionLimit?: number | null
  pendingPropagationCount?: number
  /** (W1): the same read's `qa_responding` (FlowRun's), absent when not sent. */
  qaResponding?: boolean
  pendingNodeKeys?: string[]
}

/** GET /api/v1/flows/{flowId}/canvas. */
export interface FlowCanvas {
  flowId: string
  projectId: string | null
  ownership: FlowCanvasOwnership
  /** `documents` | `sequence` | `graph` (open key). */
  projection: string
  nodes: FlowCanvasNode[]
  edges: FlowCanvasEdge[]
  externalRelations: FlowCanvasExternalRelation[]
  /** The requesting user's saved viewport, or null (fit all nodes). */
  viewport: FlowCanvasViewport | null
  identity: { sequenceTag: string | null; rematched: boolean; retiredNodeKeys: string[] }
  collapsed: { applied: string[]; ignoredKeys: string[]; hiddenCounts: Record<string, number> }
  /** S3: the shown Graph definition, or null (no Graph nodes drawn). */
  view?: FlowCanvasView | null
  graph?: FlowCanvasGraphBlock | null
  /** the run block — null = the read shows no run; absent = not sent. */
  run?: FlowCanvasRun | null
  /** the lines of the drawn definition — null when no Graph definition is drawn; absent = not sent. */
  lines?: FlowCanvasLines | null
  /** the subflow this read shows the inside of; absent on the main Canvas. */
  subflow?: FlowCanvasSubflow
}

/** PUT /api/v1/flows/{flowId}/canvas/layout input. `viewport: null` = unchanged. */
export interface FlowCanvasLayoutInput {
  positions: Array<{ nodeKey: string; x: number; y: number }>
  viewport: FlowCanvasViewport | null
  /** The Canvas saved: the node key of the subflow it is the inside of, null for the main one. Absent = not named. */
  subflowKey?: string | null
}

export interface FlowCanvasLayoutResult {
  savedPositions: number
  viewportSaved: boolean
  /** Keys the server did not store (`retired` / `unknown_node_key`): re-read the Canvas. */
  ignored: Array<{ nodeKey: string; reason: string }>
}

// ── Graph definition ───────────────────────────────────────
// P0008 §5 / §6: draft save (whole replacement), validation and confirmation. Node / edge keys
// are opaque; a new node or edge carries a `tmp_` client key until the save answers its key.

/** P0008 §5.1 node of a draft save. Exactly one of nodeKey / clientKey. */
export interface FlowGraphDraftNodeInput {
  nodeKey: string | null
  clientKey: string | null
  nodeType: string
  docType: string | null
  paletteItemId: string | null
  label: string
  assignee: FlowGraphAssignee | null
  /** A new card that takes over the discard of the deleted card this key was. */
  discardedFrom?: string
  /**
   * Only in a save of the whole definition: the subflow a card is inside of (a node key, or the client key of a subflow of
   * the same request), null for the main Canvas. A stored card keeps its Canvas.
   */
  subflowKey?: string | null
}

/** P0008 §5.1 edge; source / target are node keys or client keys of the same request. */
export interface FlowGraphDraftEdgeInput {
  edgeId: string | null
  clientKey: string | null
  source: string
  target: string
}

export interface FlowGraphDraftInput {
  /** The draft version this save replaces (0 = the first save). */
  draftVersion: number
  nodes: FlowGraphDraftNodeInput[]
  edges: FlowGraphDraftEdgeInput[]
  /**
   * The Canvas these cards are of: a subflow's node key, null for the main one; the server keeps the other cards.
   * Absent: the whole definition, every Canvas at once.
   */
  subflowKey?: string | null
}

/** What an edit of two Canvases at once changed (cards moved between them, a subflow removed). */
export interface FlowSubflowEditResult {
  draftVersion: number
  /** The cards moved, or every card taken away (the subflow, its start, its end and the cards inside). */
  nodeKeys: string[]
  /** The join cards the server put where lines meet. */
  joins: string[]
  positions: Array<{ nodeKey: string; x: number; y: number }>
  addedEdges: FlowGraphDefinitionEdge[]
  removedEdgeIds: string[]
}

export interface FlowGraphDraftSaveResult {
  draftVersion: number
  /** client key -> issued key, for nodes and edges alike. */
  keyMap: Record<string, string>
  removedNodeKeys: string[]
  removedEdgeIds: string[]
  /** node key -> the saved draft node's card lines (`card_documents`), when answered. */
  cardDocuments?: Record<string, FlowCanvasCardDocument[]>
}

/** P0008 S3-5 issue: `code` / `structure` are open keys, `message` is display text. */
export interface FlowGraphIssue {
  code: string
  ruleRef: string | null
  structure: string | null
  nodeKeys: string[]
  edgeIds: string[]
  message: string
}

export interface FlowGraphValidation {
  draftVersion: number
  confirmable: boolean
  issues: FlowGraphIssue[]
  rootBindingPreview: { status: string; nodeKey: string | null; docId: string | null; reason: string | null } | null
}

export interface FlowGraphConfirmResult {
  revisionNo: number
  ownership: FlowCanvasOwnership
  rootBinding: { status: string; nodeKey: string | null; docId: string | null; boundAtRevisionNo: number | null }
  retiredNodeKeys: string[]
}

export interface FlowGraphDefinitionNode {
  nodeKey: string
  nodeType: string
  docType: string | null
  paletteItemId: string | null
  label: string
  assignee: FlowGraphAssignee | null
  /** the card's Hold as the Graph read tells it (`hold`); absent = not told. */
  hold?: boolean
  /** the card is discarded (`discarded`); absent = not told. */
  discarded?: boolean
  /** the node key of the subflow the card is inside of; absent on a card of the main Canvas. */
  subflowKey?: string
}

export interface FlowGraphDefinitionEdge {
  edgeId: string
  source: string
  target: string
}

/** GET /api/v1/flows/{flowId}/graph (P0008 §5.2). */
export interface FlowGraphDefinition {
  flowId: string
  ownership: FlowCanvasOwnership
  draft: { draftVersion: number; nodes: FlowGraphDefinitionNode[]; edges: FlowGraphDefinitionEdge[] } | null
  latestRevision: { revisionNo: number; nodes: FlowGraphDefinitionNode[]; edges: FlowGraphDefinitionEdge[] } | null
  policies: Record<string, string>
}
