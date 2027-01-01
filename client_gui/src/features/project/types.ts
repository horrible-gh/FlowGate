// Project domain model owned by features/project. Transport snake_case
// from `/api/v1/projects*` never spreads past api.ts's normalizer — every component/store
// in this feature (and any future consumer of the public surface) only ever sees this shape.

import type { FlowSubflowProgress } from './canvasTypes'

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
   * a module node's Flow count on the server — every Flow of the Group, archived or discarded
   * alike, whatever the tree's own filters. Only what a Group delete may be offered on; the delete itself decides.
   */
  flowTotal?: number
  /** a module (v0.2 Group) node's stored base branch. Absent = not set. */
  workBaseRef?: string
  /** Server key/label (for a module, its key; for a group, its display name). */
  label: string
  /** Server display title, when the node has one separate from `label`. */
  title: string | null
  /** v0.1 group number (e.g. "0023"), when the node carries one. */
  number: string | null
  /** a group (v0.2 Flow) node's display number (`"F77"`), when the server sent it. Not stored. */
  flowLabel?: string | null
  /** a group (Flow) node deleted (DC record) but still in an `includeTerminal` read. Absent when not discarded. */
  discarded?: boolean
  /** a group (Flow) node's subflows, in the server's order. Absent when it has none or the server sent none. */
  subflows?: readonly FlowSubflowSummary[]
}

/** One subflow of a Flow as the project tree lists it. */
export interface FlowSubflowSummary extends FlowSubflowProgress {
  nodeKey: string
  name: string
  /** The card number (`#12`), when sent. */
  ref: string | null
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
  // (base_branch_configured is not true). Never defaulted on the client.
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
  // Only answered to `against`: the Flow is all merged into its parent branch, so `changes` are the
  // files it brought in.
  merged?: boolean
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
  // Only answered to `against`: whether the file was compared the way the merged list is.
  merged?: boolean
}

/** Whether an AI run currently owns the Flow's group. */
export interface FlowAiActivity {
  active: boolean
  // which run, its server status and action scope (null when idle).
  runId: string | null
  status: string | null
  actionScope: string | null
  /**
   * a running conflict resolver's progress — session files with no conflict marker left
   * over all session files, counted by the server. Only asked with `conflictProgress: true`; null / absent = not known.
   */
  conflictProgress?: { done: number; total: number } | null
}

/**
 * a Flow's latest durable Git run (GET /groups/{gid}/git/execution), only what the Designer's
 * Flow tab shows of it. The Git part reads the whole run through its own api.ts.
 */
export interface FlowGitExecution {
  jobId: string
  status: 'running' | 'stopped' | 'remaining' | 'complete'
  steps: ('commit' | 'update' | 'merge' | 'push')[]
  cursor: number
  /** the server's code of a stop (null otherwise). */
  error: string | null
  /** a Fetch passed over without stopping the run, with the server's code. */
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
  /** The Group's base branch; omitted = not set. */
  workBaseRef?: string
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
  /** Explicit selection for Git-enabled creation; omitted for non-Git, or when there is no branch to pick (the server takes the project base). */
  workBaseRef?: string
  /**
   * true = the server also makes the Flow's requirement (R) start card in the same create (`with_requirement`).
   * The desktop and mobile 「새 플로우」 set it (the server names a Flow only when it has this card); other callers
   * omit it and get no card.
   */
  withRequirement?: boolean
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
  /** how many Flows keep a Group from being deleted (409 `module_not_empty` `flow_count`); optional. */
  count?: number
}

/**
 * The answer of a Group rename. An identifier change renames the module key everywhere, so each Flow
 * of the Group has a new id: `renamedGroups` maps old Flow id -> new Flow id (empty when only the title changed).
 */
export interface GroupRenameResult {
  name: string
  previousName: string
  renamedGroups: Record<string, string>
}

/** The answer of a Group archive / restore: display-only, the Group's Flows are not touched. */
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

export interface ProjectMember {
  userId: string
  username: string
}

// The Flow Canvas / Flow graph contract and the Graph run model live in their own files.
export * from './canvasTypes'
export * from './runTypes'
