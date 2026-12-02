// Project domain model owned by features/project. Transport snake_case
// from `/api/v1/projects*` never spreads past api.ts's normalizer — every component/store
// in this feature (and any future consumer of the public surface) only ever sees this shape.

export interface ProjectModule {
  name: string
  title: string
}

export interface Project {
  id: string
  name: string
  description: string
  color: string | null
  // Archive/active flag (backend `is_active`). This is NOT "is this the current project" —
  // that meaning lives entirely in currentProjectId/currentProjectStorage (the review row
  // "is_active", the earlier implementation "is_active indicates archived/active status, not the current project").
  isActive: boolean
  createdAt: string | null
  // Only the "last modified" meaning is allowed; do not use it for last used or last opened.
  updatedAt: string | null
  modules: ProjectModule[]
}

export interface CreateProjectInput {
  name: string
  // Required at the v0.2 frontend contract boundary — the v0.1 create
  // screen never treated this as optional, and the backend's own ability to slugify a
  // missing project_id is a backend capability only, not grounds to relax this contract.
  id: string
  description?: string
  color?: string
}

// ── Group tree ───────────────────────────────────────────────────
// the project's group tree as `/api/v1/projects/{id}/groups/tree`
// returns it: ONE flat node list in server order, linked by parentId. The node kinds keep
// their v0.1 storage names on purpose (this is the transport model, shared by every v0.2
// screen that reads the tree); what each kind MEANS on screen is the consuming feature's
// call — the Designer Project Explorer reads `module` as a v0.2 Group and `group` as a
// v0.2 Flow, and never shows `document` (a v0.2 Node).
export type GroupTreeNodeKind = 'project' | 'module' | 'group' | 'subgroup' | 'orphan' | 'document'

export interface GroupTreeNode {
  id: string
  parentId: string | null
  kind: GroupTreeNodeKind
  archivedAt?: string | null
  /**
   * v02gui.0027 (0008-T): a module node's Flow count on the server — every Flow of the Group, archived or discarded
   * alike, whatever the tree's own filters. Only what a Group delete may be offered on; the delete itself decides.
   */
  flowTotal?: number
  /** Server key/label (for a module, its key; for a group, its display name). */
  label: string
  /** Server display title, when the node has one separate from `label`. */
  title: string | null
  /** v0.1 group number (e.g. "0023"), when the node carries one. */
  number: string | null
  /** flowgate.v02test.0077: a group (v0.2 Flow) node's display number (`"F77"`), when the server sent it. Not stored. */
  flowLabel?: string | null
}

export interface FetchGroupTreeOptions {
  /** Read a fresh tree instead of answering from the store cache / joining an older read. */
  force?: boolean
  /** Keep final-approved/discarded groups. Defaults to false (the pruned variant). */
  includeTerminal?: boolean
  includeArchived?: boolean
}

// ── Flow file context ─────────────────────────────────────────
// Read models for the Designer File Explorer. A Flow is backed by a group worktree, so
// `groupId` is the key every server Git/file contract understands. Like Project above, the
// server's snake_case never leaves api.ts.

/** The active Flow a Designer hands to Flow-scoped views. */
export interface FlowRef {
  groupId: string
  name: string
  branch?: string | null
}

export interface FlowFileNode {
  id: string
  parentId: string | null
  type: 'folder' | 'file'
  name: string
  label: string
  path: string
  permissions: string[]
}

/** The Flow worktree tree: HEAD tree plus untracked files/empty folders, readable nodes only. */
export interface FlowFileTree {
  branch: string
  commit: string | null
  nodes: FlowFileNode[]
}

export interface ProjectGitSlot {
  groupId: string
  branch: string | null
  status: string
  // True only when the server says this slot still has a live, writable worktree. A server
  // that omits the field reads as not writable.
  writable: boolean
}

/**
 * S1 planned finalize of a held (waiting) group. Present only when
 * the server sends the S1 fields; `action` / `targetBranch` may still be null (no plan).
 */
export interface ProjectGitPendingPlan {
  action: string | null
  targetBranch: string | null
}

/** One git/status `pending` row. */
export interface ProjectGitPendingRow {
  groupId: string
  status: string
  mergeId: number | null
  // The group's final approval (AC) document.
  acDocId: string | null
  reviewState: string | null
  // A conflict tied to a final approval in progress; a new finalize is refused meanwhile.
  finalApprovalBound: boolean
  // null = the server does not send the S1 fields at all (stage 1), which is not the same
  // as an S1 row without a plan. `default_action` is the project default, never read here.
  plan: ProjectGitPendingPlan | null
}

/** Tracked changes of the Base checkout. `files` is the full path list (no status letter). */
export interface ProjectGitBaseDirty {
  files: string[]
  // A merge is stopped on the Base checkout: these changes are that merge, not stray edits.
  mergeInProgress: boolean
  // A Base cleanup AI run owns the checkout right now.
  aiRun: boolean
}

/** Untracked (new) files of the Base checkout. */
export interface ProjectGitBaseUntracked {
  // Capped by the server; only a part of them when `truncated`.
  files: string[]
  truncated: boolean
  // S2 total of new files. null = the server does not send it (stage 1). The stage-1
  // `count` is the capped list length and is deliberately not carried.
  total: number | null
}

/** One merge commit of the Base not on its remote yet (git/status `unpushed.merges[]`). */
export interface ProjectGitUnpushedMerge {
  // Short SHA.
  mergeCommit: string
  // null = the server could not map the merge to a group (`unmapped`).
  groupId: string | null
  subject: string | null
  mergedAt: string | null
  canUnmerge: boolean
  blockedReason: string | null
}

/**
 * What of the project Base is not on its remote. Base only: a non-Base
 * target's remote state is the group merge result read.
 */
export interface ProjectGitUnpushed {
  // Unpushed merge commits / commits ahead of the remote. null whenever `measured` is false:
  // an unmeasured Base is never read as "in sync" (0).
  count: number | null
  commitCount: number | null
  measured: boolean
  remoteBranchMissing: boolean | null
  // Only meaningful while unmeasured; null otherwise.
  localCommitCount: number | null
  merges: ProjectGitUnpushedMerge[]
}

export interface ProjectGitStatus {
  enabled: boolean
  // The project's configured Base branch exactly as the server reports it, or null when it
  // is not configured — including when the server only reports its own main-branch fallback
  // (base_branch_configured is not true). Never defaulted on the client (0024-D §12).
  baseBranch: string | null
  slots: ProjectGitSlot[]
  // what the Designer Git part reads. Additive only.
  pending: ProjectGitPendingRow[]
  baseDirty: ProjectGitBaseDirty
  baseUntracked: ProjectGitBaseUntracked
  // Base against its remote. Left out (undefined) when the server does not
  // send the field at all; null when it sends no number. Both read as "unknown", never 0.
  aheadCount?: number | null
  behindCount?: number | null
  unpushed?: ProjectGitUnpushed | null
}

/**
 * The scope floor a group's changes are measured from: the group work base
 * and the commit the comparison starts at. Each value is null when the server does not say.
 */
export interface GroupScopeFloor {
  workBaseRef: string | null
  scopeBaseSha: string | null
  workBaseSha: string | null
  workBaseSyncSha: string | null
  workBaseState: string | null
}

export interface FlowChangeEntry {
  path: string
  // Raw git letter from the server: M / A / D / R / T / ... and '?' for untracked.
  status: string
  // line counts; left out when the server does not send them, null when
  // it sends no number.
  insertions?: number | null
  deletions?: number | null
}

export interface FlowChangeSet {
  groupId: string
  branch: string
  commit: string | null
  // The branch the server actually compared against, or null when the answer did not say.
  baseBranch: string | null
  changes: FlowChangeEntry[]
  // left out when the server sends none of the floor fields.
  floor?: GroupScopeFloor
  // how many uncommitted tool artifacts the server left out of the list
  // (their paths are not kept). Left out when the server does not send the list.
  toolArtifactCount?: number
}

export interface FlowDiffSide {
  exists: boolean
  binary: boolean
  truncated: boolean
  size: number
  content: string | null
}

export interface FlowFileDiff {
  groupId: string
  branch: string
  commit: string | null
  baseBranch: string | null
  mergeBase: string | null
  path: string
  status: 'M' | 'A' | 'D'
  old: FlowDiffSide
  new: FlowDiffSide
}

/** Whether an AI run currently owns the Flow's group. */
export interface FlowAiActivity {
  active: boolean
  // which run, its server status and action scope (null when idle).
  runId: string | null
  status: string | null
  actionScope: string | null
  /**
   * flowgate.v02test.0066 (#36-1): a running conflict resolver's progress — session files with no conflict marker left
   * over all session files, counted by the server. Only asked with `conflictProgress: true`; null / absent = not known.
   */
  conflictProgress?: { done: number; total: number } | null
}

/**
 * flowgate.v02test.0068: a Flow's latest durable Git run (GET /groups/{gid}/git/execution), only what the Designer's
 * Flow tab shows of it. The Git part reads the whole run through its own api.ts.
 */
export interface FlowGitExecution {
  jobId: string
  status: 'running' | 'stopped' | 'remaining' | 'complete'
  steps: ('commit' | 'update' | 'merge' | 'push')[]
  cursor: number
  /** the server's code of a stop (null otherwise). */
  error: string | null
  /** a 받아오기 passed over without stopping the run, with the server's code. */
  skipped: { update?: string }
}

/**
 * Old/new content of one Base checkout file (HEAD blob vs working tree,
 * GET /projects/{pid}/git/diff). Same sides as FlowFileDiff.
 */
export interface BaseFileDiff {
  branch: string | null
  commit: string | null
  path: string
  status: 'M' | 'A' | 'D'
  old: FlowDiffSide
  new: FlowDiffSide
}

/** Old/new content of one file of a frozen merge review candidate (review-diff). */
export interface MergeReviewFileDiff {
  groupId: string
  mergeId: number
  path: string
  status: 'M' | 'A' | 'D'
  old: FlowDiffSide
  new: FlowDiffSide
}

// ── Recent items and Group / Flow creation ─────────────────────────
// What the Designer File menu needs from this feature: the Recent Project / Group / Flow lists
// (recentStorage.ts) and the two creates the menu's New Group / New Flow dialogs call. Ids follow
// the group tree: a Group id is its tree node id (`module:<project>:<name>`), a Flow id is the
// v0.1 group id.

/** A Project opened with "열기". */
export interface RecentProject {
  id: string
  name: string
}

/** A Group (v0.1 module) opened in the Designer, with the Project it belongs to. */
export interface RecentGroup {
  id: string
  name: string
  projectId: string
}

/** A Flow (v0.1 group) opened in the Designer; `groupId` is its Group's tree node id. */
export interface RecentFlow {
  id: string
  name: string
  projectId: string
  groupId: string
}

/** POST /projects/{id}/modules input: `name` is the module key ([a-z0-9_-]), `title` the display name. */
export interface CreateGroupInput {
  name: string
  title: string
}

/** The created Group as the Designer sees it: `id` is the group tree node id. */
export interface CreatedGroup {
  id: string
  name: string
  title: string
}

/** POST /groups input; `moduleName` is the owning Group's module key. */
export interface CreateFlowInput {
  projectId: string
  moduleName: string
  title: string
  /** Explicit selection for Git-enabled creation; omitted only for non-Git/legacy callers. */
  workBaseRef?: string
}

export interface FlowWorkBase {
  groupId: string
  projectId: string
  gitEnabled: boolean
  workBaseRef: string | null
  effectiveWorkBaseRef: string | null
  workBaseLocked: boolean
  lockEvidence: string[]
  workBaseEditable: boolean
  reason: string | null
  canEdit: boolean
}
export interface FlowWorkBaseUpdate {
  workBaseRef: string
  expectedWorkBaseRef: string | null
}

export interface WorkBaseOptions {
  gitEnabled: boolean
  baseBranch: string | null
  canImport?: boolean
  branches: Array<{ name: string; isProjectBase: boolean; remoteOnly?: boolean }>
}

/** The created Flow: `id` is the v0.1 group id the server reserved. */
export interface CreatedFlow {
  id: string
  title: string
  workBaseRef: string | null
  effectiveWorkBaseRef: string | null
}

// ── Group / Flow / source file commands ──────────────
// The existing server contracts the Designer context menu runs: Group title (module PATCH), Flow title (group PUT),
// Flow dispose (DC), the Flow worktree's folder / file create, download, upload and delete. A refused call is
// described by `SourceMutationRefusal` — what the screen says, never the server's own text.

/** Why the server refused a Group / Flow / source command (status and code are kept for a tooltip only). */
export interface SourceMutationRefusal {
  reason:
    | 'disposed'
    | 'not_found'
    | 'forbidden'
    | 'locked'
    | 'managed'
    | 'exists'
    | 'invalid'
    | 'worktree'
    | 'too_large'
    | 'network'
    | 'failed'
  status: number | null
  code: string | null
  /** A name the refusal carries (the group holding an identifier, busy Flows, existing branches); optional. */
  subject?: string
  /** Structured Group identifier refusal details. */
  busy?: { group_id: string; reason: string; status?: string }[]
  holderArchived?: boolean
  documents?: number
  limit?: number
  titleChanged?: boolean
  /** v02gui.0027: how many Flows keep a Group from being deleted (409 `module_not_empty` `flow_count`); optional. */
  count?: number
}

/**
 * The answer of a Group rename (v02gui.0012). An identifier change renames the module key everywhere, so each Flow
 * of the Group has a new id: `renamedGroups` maps old Flow id -> new Flow id (empty when only the title changed).
 */
export interface GroupRenameResult {
  name: string
  previousName: string
  renamedGroups: Record<string, string>
}

/** The answer of a Group archive / restore (v02gui.0027): display-only, the Group's Flows are not touched. */
export interface GroupArchiveResult {
  archived: boolean
  archivedAt: string | null
}

/** A downloaded worktree file or folder ZIP: the bytes and the name the server gave them. */
export interface SourceDownload {
  filename: string
  blob: Blob
}

/** POST /projects/{pid}/files/upload answer: the paths written and the ones the server skipped (with its reason). */
export interface SourceUploadResult {
  uploaded: Array<{ path: string; size: number }>
  skipped: Array<{ path: string; reason: string }>
}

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

export interface FlowCanvasNode {
  /** Node identity (P0008 §1.6): opaque, stable across reads and v0.1 edits. */
  nodeKey: string
  identitySource: string
  origin: string
  kind: string
  docType: string | null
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
  /**
   * the node's card title state; null on a v0.1 free document / slot node
   * and a v0.1 Flow. Absent when an older server sent none — read as null: its title cannot be edited and no version is
   * compared.
   */
  titleState?: FlowCanvasTitleState | null
  /**
   * flowgate.v02test.0077: the card's display ids (`card_ref`: `#12`, `F77-12`, `flowgate.v02test.F77-12`). null while
   * the card has no number yet; absent when an older server sent none. A screen name and lookup alias only — the node
   * key, document ids and group id stay the stored keys.
   */
  cardRef?: FlowCardRef | null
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
 * v02gui.0015 T2: `node_run.uncarried_changes` — the earlier attempts of the card whose uncommitted
 * changes its current attempt did not take (they stay kept: the old tree or a Stop snapshot), their changed files and
 * whether a count could not be read.
 */
export interface UncarriedChanges {
  attempts: number
  files: number
  unknown: boolean
}

/** P0008 §2.6 `node_run`: what the Inspector shows of a Graph node's run (status kept as the server sends it). */
/**
 * F57-5 (0057 0001-R 3.3): the card record of the report section's policy check for the node's current attempt —
 * how many times the policy AI rejected the report and why (no card review round), and whether the report then passed
 * with the "방침 미충족" mark after the rejection cap (`limit`).
 */
export interface ReportPolicyRecord {
  rejections: number
  reasons: { reason: string; doc_id?: string | null; seq?: number | null }[]
  unmet: boolean
  limit?: number | null
}

export interface FlowCanvasNodeRun extends RoleRunFields {
  /** v02gui.0015 T2: null when none; absent when not sent. */
  uncarriedChanges?: UncarriedChanges | null
  /** Existing node_run.dispatch.error_code; no result is still an open card. */
  dispatchErrorCode?: string | null
  /** node_run.dispatch.error_detail, the failed AI call's short cause; absent when not sent. */
  dispatchErrorDetail?: string | null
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
  reviewExhaustionApproval?: { review_count?: number | null; stage?: string | null; doc_id?: string | null; revision_no?: number | null } | null
  approvalWaitReason?: string | null
  /** F57-5: the report section's policy rejections of the attempt and its "방침 미충족" mark, null when none; absent when not sent. */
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
  /** the card's AI asked a question still unanswered; absent when not sent. */
  question?: boolean
  /**
   * F57-3 (0057 0001-R 4.3.2, Q-10): whose turn the card's unanswered question is (`question_state`) — `ai_answering`
   * (an AI holds one of them: "AI 답변 중") or `awaiting_human` ("사람 답 대기"); null with no question. Absent when not sent.
   */
  questionState?: FlowQuestionState | null
  questionWait?: readonly { seq: number; state: string; code: string | null; message: string | null }[]
  /**
   * the card is running now — the card settings' running lock a title save is refused by
   * (`node_running`; the earlier change the earlier implementation: actually running — an AI execution of it requested / running, or its AI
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
  /** `document` | `gate` | `custom` (P0008 §5.1). */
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
/** flowgate.v02test.0077: a card's display ids as the server sends them (`card_ref`). */
export interface FlowCardRef {
  /** The card number within its Flow (1, 2, …; never reused). */
  cardNo: number
  /** Within the same Flow: `#12`. */
  local: string
  /** Another Flow of the same module: `F77-12`. */
  short: string
  /** Another module: `v02test.F77-12` (null when not sent). */
  moduleRef: string | null
  /** The full id (ID 복사, search, links): `flowgate.v02test.F77-12`. */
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
}

/** PUT /api/v1/flows/{flowId}/canvas/layout input. `viewport: null` = unchanged. */
export interface FlowCanvasLayoutInput {
  positions: Array<{ nodeKey: string; x: number; y: number }>
  viewport: FlowCanvasViewport | null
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

// the Graph run of a Flow (S5: start / current / stop / resume). The top
// band's "다음 단계" · "전체 실행" · "중지" drive it; the Canvas shows the node states it causes.
// one run per Flow (`running` | `paused` | `stopping` | `idle`): the step / full command,
// Pause, Stop and Resume, with the idle reason, the execution counts and each node's integration / Hold.

/** One node of a run (P0008 S5-4 `node_runs[]`). */
export interface FlowRunNode extends RoleRunFields {
  nodeKey: string
  /** `pending` | `open` | `review` | `done` | `rejected` … (open key, as sent). */
  status: string
  resultDocId: string | null
  /** the card waits for its approval; absent when not sent. */
  awaitingApproval?: boolean
  /** `instruction` | `result` | null; absent when not sent. */
  stage?: string | null
  /** the node attempt's result integration status (open key) or null; absent when not sent. */
  integrationStatus?: string | null
  /** v02gui.0015 T4: the integration's reason (open key, e.g. `verification_failed`) or null; absent when not sent. */
  integrationReason?: string | null
  /** the card (node key) whose merge this card's merge waits for, or null; absent when not sent. */
  integrationBlockedBy?: string | null
  /** the card is held; absent when not sent. */
  hold?: boolean
  /** the card's AI asked a question still unanswered; absent when not sent. */
  question?: boolean
  /**
   * F57-3 (0057 0001-R 4.3.2, Q-10): whose turn the card's unanswered question is (`question_state`) — `ai_answering`
   * (an AI holds one of them: "AI 답변 중") or `awaiting_human` ("사람 답 대기"); null with no question. Absent when not sent.
   */
  questionState?: FlowQuestionState | null
  questionWait?: readonly { seq: number; state: string; code: string | null; message: string | null }[]
  /**
   * the card is running now — the card settings' running lock a title save is refused by
   * (`node_running`; the earlier change the earlier implementation: actually running — an AI execution of it requested / running, or its AI
   * review — never merely open); absent when not sent.
   */
  nodeRunning?: boolean
  /** the node attempt's running / requested AI executions; absent when not sent. */
  runningExecutionCount?: number
  requestedExecutionCount?: number
  /** the node's current attempt (active, else last ended), null when none; absent when not sent. */
  attemptId?: string | null
  /** (B-2): why the result was not approved automatically while the card awaits its approval (the latest B-1 reason, e.g. `approval_refused`, `review_not_passed:review_count_exhausted`), or null; absent when not sent. */
  reviewExhaustionApproval?: { review_count?: number | null; stage?: string | null; doc_id?: string | null; revision_no?: number | null } | null
  approvalWaitReason?: string | null
  /** F57-5: the report section's policy rejections of the attempt and its "방침 미충족" mark, null when none; absent when not sent. */
  reportPolicy?: ReportPolicyRecord | null
  /** v02gui.0015 T2: the earlier attempts' uncommitted changes not carried over, null when none; absent when not sent. */
  uncarriedChanges?: UncarriedChanges | null
  /** abandoned gate recovery waits for the existing Time Machine. */
  gateRecoveryResetRequired?: boolean
}

/** A Graph run (P0008 S5-4). */
export interface FlowRun {
  runId: string
  flowId: string
  revisionNo: number | null
  /** `running` | `paused` | `stopping` | `idle` (open key, as sent). */
  status: string
  /** the run's last command, `step` | `full` (open key), or null when not sent. */
  mode: string | null
  /**
   * why an idle run is idle — `completed` | `no_targets` | `waiting_approval` |
   * `blocked_rejected` | `error` | `stopped` | `merge_conflict` | `hold` | `step_done` (open key) — or null.
   */
  idleReason: string | null
  /** the run's running / requested AI executions and the Flow's limit (null: not sent). */
  runningExecutionCount: number
  requestedExecutionCount: number
  executionLimit: number | null
  openNodeKeys: string[]
  /** Present when the server answered with the nodes (start / current / gate decision). */
  nodeRuns: FlowRunNode[] | null
  lastEventSeq: number
  /**
   * cards approved while the run was stopped whose successors wait for
   * the run to go on ("멈춤 · 다음 카드 N개 대기"), and their node keys (sorted). 0 / [] when not sent.
   */
  pendingPropagationCount: number
  pendingNodeKeys: string[]
  /**
   * (B-6): the requesting user may approve the run's cards (`viewer.can_approve`, the card approval
   * route's own judgement). Absent when not sent (an older server): no [승인].
   */
  viewerCanApprove?: boolean
  /**
   * (W1): an automatic Q&A responder answers a question of the idle run's card now (`qa_responding`,
   * the server's word; the header holds "다음 단계" / "전체 실행" on it). Absent when not sent (an older server).
   */
  qaResponding?: boolean
  /**
   * F57-3 (0057 0001-R 4.3.2, Q-9): the run's Q-answer AIs (`qa_responders`), one per question an AI holds — shown to
   * whoever reads the run as "<card name> · Q 답변". Absent when not sent (an older server).
   */
  qaResponders?: FlowQaResponder[]
}

/**
 * what a Graph Time Machine did (`time_machine`): the operation, the server's impact
 * (the node and every node below it that it took back) and what changed. Lists are [] and counts 0 when not sent.
 */
export interface FlowRunTimeMachine {
  operationId: string | null
  /** `completed` (open key, as sent), or null. */
  operationStatus: string | null
  nodeKey: string
  /** The impact's node keys (the selected node and its downstream, by the server's execution history). */
  impactNodeKeys: string[]
  /** The nodes set back to pending. */
  resetNodeKeys: string[]
  /** The documents opened again. */
  reopenedDocumentIds: string[]
  /** The integration commits reverted on the group branch. */
  revertedCommitCount: number
  /** The attempts invalidated. */
  invalidatedAttemptCount: number
  revokedTokenCount: number
  /** The run's idle reason after it, or null. */
  idleReason: string | null
  /** F99-4: `operationStatus` `conflict` — the files that differ from "after", parked in the conflict window ([] otherwise). */
  conflictFiles?: string[]
  /** The parked conflict session's merge id, or null. */
  conflictMergeId?: number | null
  /** F99-4: the card whose files are in the conflict window, or null. */
  conflictNodeKey?: string | null
  /** F99-4: the cards done so far, newest first (`outcome` `reverted` / `empty`). */
  revertSteps?: FlowRunTimeMachineStep[]
  /** F99-4: the cards still waiting behind the conflict, in order. */
  waitingNodeKeys?: string[]
}

/** F99-4: one card of a Graph Time Machine done (its revert commit, or none when nothing of it was left). */
export interface FlowRunTimeMachineStep {
  nodeKey: string
  revertCommit: string | null
  outcome: string | null
}

/** one reason a Graph Time Machine was refused (409 `graph_time_machine_blocked`). */
export interface FlowRunTimeMachineReason {
  code: string
  /** The server's sentence (x-locale), or ''. */
  message: string
}

/** a refused Graph Time Machine's assessment as sent in the refusal's params. */
export interface FlowRunTimeMachineRefusal {
  reasons: FlowRunTimeMachineReason[]
  /** The impact's node keys the assessment found ([] when not sent). */
  impactNodeKeys: string[]
}

/** what a card approval did. */
export interface FlowRunApproval {
  nodeKey: string
  /** The card's documents in the order they are approved (instruction first, the result last). */
  targetDocIds: string[]
  /** The documents this approval approved. */
  approvedDocIds: string[]
}

/** P-1 §6: read-only role assignment facts, absent on older servers. */
export interface RoleWaitReason { code: string; role: string | null; stage: string | null; seq: number | null; detail: string | null }
export interface RoleSubmission { docId: string | null; revisionNo: number | null; rejectionCount: number | null }
export interface RoleStageAssignment {
  stage: string | null; seq: number | null; current: boolean; role: string | null
  actor: string | null; actorReason: string | null; providerId: string | null; providerName: string | null
  roleValue: import('../ai/roles/types').AiRoleValue | null
  source: string | null; cause: string | null
  plan: { instructionType: string | null; resultType: string | null } | null
  reusedDocId: string | null; reviewRounds: number | null; reworkProviderId: string | null
  author: string | null; authorProviderId: string | null; basis: RoleSubmission | null
  decidedAt: string | null; stageState: string | null; failCause: string | null; verdict: string | null
  intent: { kind: string | null; execId: string | null } | null
}
export interface RoleRunFields {
  readonly intervention?: { readonly kind: string; readonly reason: string | null; readonly stop_detail?: string | null } | null
  readonly gate?: import('@/features/document').RunGateState | null
  waitReason?: RoleWaitReason | null
  stageAssignments?: RoleStageAssignment[] | null
  approvalWaitSubmission?: RoleSubmission | null
}

/** F57-3 (0057 0001-R 4.3.2, Q-10): whose turn a card's unanswered question is (`node_runs[].question_state`). */
export type FlowQuestionState = 'ai_answering' | 'awaiting_human'

/**
 * F57-3 (0057 0001-R 4.3.2, Q-9): one Q-answer AI of a run read (`qa_responders[]`): the server's label
 * ("<card name> · Q 답변"), the card, the question and its responder. `state`: `answering` (a responder run works),
 * `starting` (none claimed it yet / between retries) or `retry_wait` (fast retries spent, the next try waits) — all the
 * AI's turn (open key, as sent).
 */
export interface FlowQaResponder {
  label: string
  nodeKey: string
  cardName: string
  itemId: number | null
  seq: number | null
  docId: string | null
  responderRunId: string | null
  providerId: string | null
  state: string
}
