// Graph source (adapter) boundary: "project id + Flow id
// -> FlowGraph". Whatever transport a source uses (server JSON field names, ...) stays inside
// the source; only the FlowGate Graph Model leaves it. The Center session takes a source at
// creation and falls back to the fixture source (fixtureFlowGraphSource.ts); the Designer Shell
// passes the server source (serverFlowGraphSource.ts). A server source goes
// through the features/project public surface (store loaders), never @shared/api or axios
// directly (structure.0024).
import type { RunCommandIdentity, RunCommandLookup, RunStartReport } from '@/features/project/flowRunApi'
import type { CardRunFacts } from './cardStateView'
import type { RoleRunFields } from '@/features/project'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNodeDefinition, FlowGraphTitleState, FlowGraphViewport } from './flowGraph'

/** One batched layout change of a Flow: moved Node positions and / or the Viewport. */
export interface FlowLayoutChange {
  readonly positions: ReadonlyArray<{ readonly nodeId: string; readonly x: number; readonly y: number }>
  /** null = Viewport unchanged. */
  readonly viewport: FlowGraphViewport | null
}

export interface FlowLayoutSaveResult {
  /** Node ids the source did not store (no longer current): the Graph should be read again. */
  readonly ignoredNodeIds: readonly string[]
}

/** What a change report knows of the write that caused it. */
export interface FlowGraphChangeSignal {
  /** The change event's `origin_client_id`: the id the write named itself with (`x-canvas-client-id`). */
  readonly originClientId?: string
}

/** What a source reports about Graphs changed elsewhere (another tab, device or user). */
export interface FlowGraphChangeHandlers {
  /** This Flow's Graph changed elsewhere: read it again. `signal`: what the event says of the write behind it. */
  changed(flowId: string, signal?: FlowGraphChangeSignal): void
  /** Change reports may have been missed (reconnect): read every open Graph again. */
  resync(): void
}

/**
 * S3: a whole Graph draft as the Center edits it. A node / edge created here and
 * not yet saved has `isNew` and a `tmp_` key; the save answers the key it got (`keyMap`).
 */
export interface FlowDraftContent {
  readonly nodes: ReadonlyArray<{
    readonly key: string
    readonly isNew: boolean
    readonly nodeType: string
    readonly docType: string | null
    readonly paletteItemId: string | null
    readonly label: string
    readonly assignee: FlowGraphNodeDefinition['assignee']
    /** A new card that takes over the discard of the card stored under this key. */
    readonly discardedFrom?: string
    /** Only in a save of the whole definition: the subflow the card is inside of, null for the main Canvas. */
    readonly subflowKey?: string | null
  }>
  readonly edges: ReadonlyArray<{ readonly key: string; readonly isNew: boolean; readonly source: string; readonly target: string }>
}

/** The definition an edit starts from now (the stored draft, else the latest revision), every Canvas of the Flow. */
export interface FlowWholeDefinition {
  /** The draft version an edit replaces; 0 = no stored draft. */
  readonly version: number
  readonly nodes: ReadonlyArray<{
    readonly key: string
    readonly nodeType: string
    readonly docType: string | null
    readonly paletteItemId: string | null
    readonly label: string
    readonly assignee: FlowGraphNodeDefinition['assignee']
    /** The subflow the card is inside of; null on the main Canvas. */
    readonly subflowKey: string | null
    readonly discarded?: boolean
  }>
  readonly edges: ReadonlyArray<{ readonly key: string; readonly source: string; readonly target: string }>
}

export interface FlowDraftSaveResult {
  /** The draft version now stored. */
  readonly version: number
  /** `tmp_` key -> stored key, nodes and edges alike. */
  readonly keyMap: Readonly<Record<string, string>>
  /** stored node key -> the card's document lines the save made or kept. */
  readonly cardDocuments?: Readonly<Record<string, readonly FlowGraphCardDocument[]>>
}

/** One structure / root binding problem (P0008 S3-5); ids are node / edge ids of the Graph. */
export interface FlowDraftIssue {
  readonly code: string
  readonly structure: string | null
  readonly nodeIds: readonly string[]
  readonly edgeIds: readonly string[]
  readonly message: string
}

export interface FlowDraftCheck {
  readonly confirmable: boolean
  readonly issues: readonly FlowDraftIssue[]
}

/**
 * A refused draft operation rejects with an Error carrying the server's `code` (open key, e.g.
 * `draft_version_conflict`, `graph_validation_failed`, `flow_owned_by_v01`) and, for a refused
 * confirmation, its `issues`.
 */
export interface FlowDraftError extends Error {
  readonly code?: string | null
  readonly issues?: readonly FlowDraftIssue[]
}

/**
 * one node of a run as the band and the Canvas lock read it — its state, its attempt's
 * result integration and Hold, and its attempt's running / requested AI executions. Its current attempt
 * (`attemptId`, null when none; absent when not known), a basis of the Time Machine confirmation.
 */
export interface FlowRunNodeInfo extends CardRunFacts, RoleRunFields {
  /** The run API owns the complete wait shape; explicitly resolve the inherited display subset. */
  readonly waitReason?: RoleRunFields['waitReason']
  readonly gateRecoveryResetRequired?: boolean
  /** the card's result is merged into the target branch or pushed. Absent = not told. */
  readonly alreadyPublished?: boolean
  readonly nodeKey: string
  readonly status: string
  readonly integrationStatus?: string | null
  readonly integrationReason?: string | null
  /** the card (node key) whose merge this card's merge waits for, or null. */
  readonly integrationBlockedBy?: string | null
  readonly hold?: boolean
  readonly discarded?: boolean
  /** the card's document holds a question still unanswered. */
  readonly question?: boolean
  questionWait?: readonly { seq: number; state: string; code: string | null; message: string | null }[]
  /** the questions the card's own AI asked on any document of the Flow, answered ones too; absent when not sent. */
  readonly raisedQuestions?: readonly import('@/features/project/types').FlowRaisedQuestion[]
  /** the card is running now (the server's card running lock, `node_running`). */
  readonly nodeRunning?: boolean
  readonly runningExecutionCount?: number
  readonly requestedExecutionCount?: number
  readonly attemptId?: string | null
  /** the run API sends the full report policy record (reasons included); narrows CardRunFacts' display subset so the run merges into FlowGraphNodeRun. */
  readonly reportPolicy?: import('@/features/project/types').ReportPolicyRecord | null
  /** the earlier attempts' uncommitted changes the attempt did not take, null when none. */
  readonly uncarriedChanges?: import('@/features/project/types').UncarriedChanges | null
}

/** the server's step / full command (Next Step / Run All). */
export type FlowRunCommand = 'step' | 'full'

/**
 * a Flow's Graph run as the top band shows it. `status` is the server's
 * open key — `running` | `paused` | `stopping` | `idle` (one run per Flow).
 */
export interface FlowRunInfo {
  readonly command?: RunCommandIdentity
  readonly runId: string
  readonly status: string
  readonly openNodeKeys: readonly string[]
  /** the run's last command (`step` | `full`), or null / absent when not known. */
  readonly mode?: string | null
  /** why an idle run is idle (open key), or null / absent. */
  readonly idleReason?: string | null
  /** running / requested AI executions of the run and the Flow's limit. Absent = not known. */
  readonly runningExecutionCount?: number
  readonly requestedExecutionCount?: number
  readonly executionLimit?: number | null
  /** the run's nodes when the answer carried them, else absent. */
  readonly nodeRuns?: readonly FlowRunNodeInfo[]
  /**
   * the revision the run runs and its event sequence (grows with every run event). Absent = not
   * known. With the node runs' attempts they tell the Time Machine confirmation that the run's history changed.
   */
  readonly revisionNo?: number | null
  readonly lastEventSeq?: number
  /**
   * cards approved while the run was stopped whose successors wait
   * ("Stopped · N next cards waiting"), and their node keys. Absent = none (a source that does not know them).
   */
  readonly pendingPropagationCount?: number
  readonly pendingNodeKeys?: readonly string[]
  /**
   * (B-6): the server confirmed that the requesting user may approve the run's cards
   * (`viewer.can_approve`). Absent = not told (an older server, a run the Canvas read alone tells): no [승인].
   */
  readonly viewerCanApprove?: boolean
  /**
   * (W1): the server's `qa_responding` — an automatic Q&A responder answers a question of the idle
   * run's card now (designerTop `runCommandHold`). Absent = not told (an older server, a sample source): never held.
   */
  readonly qaResponding?: boolean
  /**
   * the run read's Q-answer AIs (`qa_responders`, "<card name> · Q Answer") — the bell's run
   * tab and the band's tooltip. Absent = not told (an older server, a Canvas read).
   */
  readonly qaResponders?: readonly import('@/features/project/types').FlowQaResponder[]
}

/**
 * a document's supersede link as the v0.1 document read gives it — what the server's
 * live_end follows to find the document a v0.1 sequence root shows.
 */
export interface FlowDocumentLink {
  readonly docId: string
  /** v0.1 group id = Flow id. */
  readonly groupId: string | null
  readonly status: string | null
  readonly supersededBy: string | null
}

/** A refused run operation rejects with an Error carrying the server's `code` (e.g. `run_policy_undecided`). */
export interface FlowRunError extends Error {
  readonly serverRequestId?: string | null
  readonly code?: string | null
  /** the HTTP status and the server's params (a refused approval names its document). */
  readonly status?: number | null
  readonly params?: Readonly<Record<string, unknown>>
  /** a refused Graph Time Machine's assessment (`graph_time_machine_blocked`), else absent. */
  readonly timeMachine?: FlowTimeMachineRefusal
}

/**
 * what a Graph Time Machine of a done node did: the server's impact (the node and every
 * node below it) and what changed. The run stays idle; the next step / full command opens the pending nodes again.
 */
export interface FlowTimeMachineResult {
  readonly operationId: string | null
  readonly operationStatus: string | null
  readonly nodeKey: string
  readonly impactNodeKeys: readonly string[]
  readonly resetNodeKeys: readonly string[]
  readonly reopenedDocumentIds: readonly string[]
  readonly revertedCommitCount: number
  readonly invalidatedAttemptCount: number
  readonly revokedTokenCount: number
  readonly idleReason: string | null
  /** the files parked in the conflict window when `operationStatus` is `conflict` (else []). */
  readonly conflictFiles?: readonly string[]
  readonly conflictMergeId?: number | null
  /** the steps of the screen: the cards done, the one in conflict, the ones waiting. */
  readonly conflictNodeKey?: string | null
  readonly revertSteps?: ReadonlyArray<{ readonly nodeKey: string; readonly revertCommit: string | null; readonly outcome: string | null }>
  readonly waitingNodeKeys?: readonly string[]
}

/** why a Graph Time Machine was refused — the server's reasons (its sentences) and impact. */
export interface FlowTimeMachineRefusal {
  readonly reasons: ReadonlyArray<{ readonly code: string; readonly message: string }>
  readonly impactNodeKeys: readonly string[]
}

export interface FlowGraphSource {
  /** True for sample data: the Canvas then shows the "sample data" badge. */
  readonly isSample: boolean
  /**
   * Reads the Graph of one Flow. Rejects with an Error whose `message` is safe to show to the
   * user when the Graph cannot be read. `view` ('draft' | 'revision' | 'latest') picks the definition a
   * Graph Flow shows; omitted, the source's default. With the card Holds (`holds`) when the
   * source keeps Holds. `subflow`: the inside of that subflow card; omitted, the main Canvas.
   */
  loadGraph(projectId: string, flowId: string, view?: string, subflow?: string): Promise<FlowGraph>
  /**
   * Stores a layout change. Absent = the source keeps no layout (moves stay on screen only). `subflow`: the change is
   * of the inside of that subflow card; omitted, of the main Canvas.
   */
  saveLayout?(projectId: string, flowId: string, change: FlowLayoutChange, subflow?: string): Promise<FlowLayoutSaveResult>
  /**
   * Starts reporting the project's Graph changes made elsewhere; returns the stop. Changes this
   * screen made itself are not reported. Absent = the source reports nothing.
   */
  watchChanges?(projectId: string, handlers: FlowGraphChangeHandlers): () => void
  /**
   * S3: replaces the Flow's draft (`version` = the one replaced, 0 = none). `content` is one Canvas: the inside of
   * `subflow`, or the main Canvas when omitted; the cards of the Flow's other Canvases stay.
   */
  saveDraft?(projectId: string, flowId: string, version: number, content: FlowDraftContent, subflow?: string): Promise<FlowDraftSaveResult>
  /** The whole definition an edit of several Canvases starts from. Absent = no such edit. */
  loadWhole?(projectId: string, flowId: string): Promise<FlowWholeDefinition>
  /** Replaces the whole definition, every Canvas at once (`content` nodes name theirs with `subflowKey`). */
  saveWhole?(projectId: string, flowId: string, version: number, content: FlowDraftContent): Promise<FlowDraftSaveResult>
  /**
   * Cards of the main Canvas go into a subflow, or (`subflow` null) cards inside one come out. The source ties the
   * arrows and places the cards that moved.
   */
  moveCards?(projectId: string, flowId: string, version: number, cards: readonly string[], subflow: string | null): Promise<void>
  /** Removes a subflow with every card inside; the cards before and after it are joined. */
  removeSubflow?(projectId: string, flowId: string, version: number, nodeKey: string): Promise<void>
  /** Which Canvas of the Flow holds the card, or null when the Flow has no such card. Absent = one Canvas only. */
  findCard?(projectId: string, flowId: string, nodeKey: string): Promise<{ readonly subflowKey: string | null } | null>
  /** Checks the saved draft without changing anything. */
  validateDraft?(projectId: string, flowId: string, version: number): Promise<FlowDraftCheck>
  /** S4: confirms the saved draft as the next revision; resolves its number. */
  confirmDraft?(projectId: string, flowId: string, version: number, baseRevisionNo: number | null): Promise<number>
  /** The latest revision's definition, to start a new draft from it (null = no revision). */
  loadRevision?(projectId: string, flowId: string): Promise<{ revisionNo: number; content: FlowDraftContent } | null>
  /** the Flow's run, or null. Absent = the source runs nothing. */
  loadRun?(projectId: string, flowId: string): Promise<FlowRunInfo | null>
  /**
   * one step / full command — a new run of the Flow's latest revision, or its idle run going on
   * (`full` when omitted).
   */
  /** Read-only assessment of the saved draft or newer confirmed revision; null means allowed, an Error means refused.
   * Rejection means the check failed and the command retains its existing fallback. */
  checkRevisionAdoption?(projectId: string, flowId: string): Promise<FlowRunError | null>
  /** `subflow`: only the cards inside that subflow are run. */
  startRun?(projectId: string, flowId: string, mode?: FlowRunCommand, commandRequestId?: string, subflow?: string): Promise<FlowRunInfo>
  lookupCommand?(projectId: string, flowId: string, cid: string): Promise<RunCommandLookup>
  voidCommand?(projectId: string, flowId: string, cid: string): Promise<RunCommandLookup>
  /** Tells the server's log how a start that met trouble ended. Absent = nobody is told. */
  reportRunStart?(report: RunStartReport): void
  /** Stop — the run is stopping, then idle (stopped) once its AI processes ended. */
  stopRun?(projectId: string, runId: string): Promise<FlowRunInfo>
  /** Resumes a paused run with its own command. */
  resumeRun?(projectId: string, runId: string): Promise<FlowRunInfo>
  /** Pause (running -> paused). Absent = the source cannot pause. */
  pauseRun?(projectId: string, runId: string): Promise<FlowRunInfo>
  /**
   * the Graph as loadGraph reads it but with nothing left out (no collapse) — the
   * input of auto-layout when the shown Graph left Nodes out. Absent = loadGraph leaves nothing out.
   */
  loadLayoutGraph?(projectId: string, flowId: string, view?: string, subflow?: string): Promise<FlowGraph>
  /** one document's supersede link (a v0.1 sequence root's chain). Absent = none read. */
  readDocumentLink?(projectId: string, docId: string): Promise<FlowDocumentLink>
  /**
   * sets (true) / releases (false) a card's Hold; resolves whether it is held now. Only the
   * setting changes: nothing runs before the next command. Rejects with a FlowRunError (the server's code).
   */
  writeCardHold?(projectId: string, flowId: string, nodeKey: string, on: boolean): Promise<boolean>
  /**
   * discards (`on`) a card / takes its discard back (Undo discard); answers whether it is discarded now. A refusal
   * rejects with the server's Error (`code`, `status`). Absent = the Canvas discards nothing.
   */
  discardCard?(projectId: string, flowId: string, nodeKey: string, on: boolean, reason?: string | null): Promise<boolean>
  /**
   * the Graph Time Machine of a done node of the run — the node and every node below it.
   * Answers what it did and the run after it; a refusal rejects with a FlowRunError (`timeMachine` when blocked).
   * Absent = the source has no Time Machine.
   */
  timeMachine?(projectId: string, runId: string, nodeKey: string): Promise<{ result: FlowTimeMachineResult; run: FlowRunInfo }>
  /**
   * saves one card's title (no draft save, no undo entry); resolves the title
   * state the server answered. A refusal rejects with a FlowRunError (the server's code: `title_empty`, `node_title_locked`
   * …). Absent = the source keeps no card title (no inline edit).
   */
  saveNodeTitle?(projectId: string, flowId: string, nodeKey: string, title: string): Promise<FlowGraphTitleState>
  /**
   * which arrow of a branch card continues its line (`target` null = the default arrow).
   * A refusal rejects with the server's code and message. Absent = the Canvas offers no such arrow menu.
   */
  setLineMainline?(projectId: string, flowId: string, source: string, target: string | null): Promise<void>
  /** deletes a document (the server's document delete); a refusal rejects. Absent = no orphan card delete. */
  deleteDocument?(projectId: string, docId: string): Promise<void>
}
