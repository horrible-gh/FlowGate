// The Designer Center session's public types (designerCenterSession.ts re-exports them).
import type { ComputedRef, DeepReadonly } from 'vue'
import type { FlowRef } from '@/features/project'
import type { CanvasSize, CanvasViewState, CanvasViewport } from './canvasView'
import type { FlowTab, FlowTabsState } from './flowTabs'
import type { ArrangeKind } from './arrange/arrangeNodes'
import type { LayoutRefusal } from './arrange/directionalLayout'
import type { LayoutDirection } from './arrange/layoutInput'
import type { ConnectionCheck } from './edit/connectionRules'
import type { DraftEditState } from './edit/draftController'
import type { CanvasNodeSpec } from './edit/draftModel'
import type { NodePlacement } from './edit/editHistory'
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from './graph/flowGraph'
import type { ShownSubflow } from './graph/subflow'
import type { FlowGraphSource, FlowRunInfo } from './graph/flowGraphSource'
import type { NodeTitleSaveOutcome } from './graph/nodeTitle'
import type { FlowRunMode, FlowRunState, FlowTimeMachineOutcome } from './run/flowRunControl'
import type { V01RunDeps, V01RunMode, V01RunOutcome } from './run/v01RunControl'
import type { FlowCardKindSwitch, FlowCardMenuItem, FlowCardMenuKey } from './run/flowCardMenu'
import type { FlowRunMarks, GateActivitySource } from './run/flowRunLock'

/** a card's size as the Canvas measured it. */
export interface CanvasNodeSize {
  readonly width: number
  readonly height: number
}

/** A rejected directional layout; each notice is shown once by the Shell. */
export interface LayoutNotice {
  readonly seq: number
  readonly kind: 'invalid'
  readonly reason: LayoutRefusal
  readonly flowId: string
  readonly flowName: string | null
}

/**
 * the Graph Time Machine dialog of a card — the confirmation (`confirm`), the request
 * (`running`), and how it ended (`done` | `blocked` | `failed`, its `outcome`).
 */
export interface FlowTimeMachineDialog {
  readonly seq: number
  readonly flowId: string
  readonly nodeId: string
  readonly phase: 'confirm' | 'running' | 'done' | 'blocked' | 'failed'
  /** What the confirmation was given on (the run, its node runs, the revision as this screen knows them). */
  readonly basis: string
  /**
   * Why the confirmation must be given again before it runs: `changed` = its basis changed meanwhile, `unavailable` =
   * the card cannot be rewound now (its menu item is disabled). Null: none.
   */
  readonly notice: 'changed' | 'unavailable' | null
  readonly outcome: FlowTimeMachineOutcome | null
}

/**
 * a card's discard confirmation (`confirm`), its request (`running`) and a refusal (`failed`, the server's code and
 * message). Shown once; the reason is optional. A discard that went through closes it.
 */
export interface FlowCardDiscardDialog {
  readonly seq: number
  readonly flowId: string
  readonly nodeId: string
  readonly phase: 'confirm' | 'running' | 'failed'
  /** What was asked: the discard (its confirmation) or a Undo discard (shown only when it was refused). */
  readonly action: 'discard' | 'cancel'
  readonly errorCode: string | null
  readonly errorMessage: string | null
  /** a multi-selection's Discard… — every card it discards (`nodeId` is the first) and the cards left out. */
  readonly nodeIds?: readonly string[]
  readonly skipped?: number
}

/** what a command on several cards did (`done`) and the cards it left out (`skipped`); shown once. */
export interface CardEditTally {
  readonly seq: number
  /** `links_first`: a discarded card was not deleted, several cards on both sides of it (no count shown). */
  readonly kind: 'delete' | 'apply' | 'hold' | 'discard' | 'links_first'
  readonly done: number
  readonly skipped: number
}

/** the values the shared settings window of a multi-selection may set. */
export const MULTI_CARD_SETTINGS_FIELDS = ['run_ai', 'review_ai', 'instruction_ai', 'time_limit_sec', 'restart', 'review_count'] as const
export type MultiCardSettingsField = typeof MULTI_CARD_SETTINGS_FIELDS[number]
/** A field left out keeps each card's own value. */
export type MultiCardSettingsValues = Partial<Record<MultiCardSettingsField, unknown>>

/** the shared settings window of a multi-selection (`running` while the values are written). */
export interface MultiCardSettingsDialog {
  readonly seq: number
  readonly flowId: string
  readonly nodeIds: readonly string[]
  readonly running: boolean
}

/** a Flow's run status as the screen acts on it. */
export interface FlowRunStatus {
  /** The run (null: none). Not `known`: the run last known, if any. */
  readonly run: FlowRunInfo | null
  /** Confirmed by the run read / a command's answer, or (that read pending or failed) by the Flow's Canvas read. */
  readonly known: boolean
  /**
   * (review): which read tells whether a gate's Git work is going on — `canvas` while the Canvas
   * read is the later one (the run read pending, failed, or older), else (absent) the run read. A gate moving between
   * parked and active raises no run event, so the two reads are ordered by arrival, not by the run's event sequence.
   */
  readonly gateSource?: GateActivitySource
}

/**
 * a view operation the Toolbar / View menu asks of a Flow's Canvas. Fit and
 * the zoom steps need what only the Canvas knows (measured Nodes, its area, the pan bound), so the
 * Canvas performs them and reports the result as its Viewport; a new `seq` makes a repeated
 * request count again.
 */
export type CanvasViewOperation =
  | { kind: 'fit' }
  | { kind: 'zoom-in' }
  | { kind: 'zoom-out' }
  | { kind: 'zoom-to'; zoom: number }

export type CanvasViewRequest = CanvasViewOperation & { readonly flowId: string; readonly seq: number }

/**
 * Graph read state of one open Flow. a failed read keeps the HTTP status (`httpStatus`) and a
 * network failure (`network`) when its error carried them, so a refused Flow (403 / 404) is told apart from a passing
 * failure; neither is set for an error without them.
 */
export type FlowGraphLoad =
  | { status: 'loading' }
  | { status: 'ready'; graph: FlowGraph }
  | { status: 'error'; message: string; httpStatus?: number; network?: true }

/** What the Project Explorer's `activate-flow` carries (ProjectExplorerFlowEvent fits). */
export interface CenterFlowOpenRequest {
  projectId: string
  flowId: string
  flowName: string
}

/** The subflow whose inner Canvas a Flow shows. */
export interface OpenSubflow {
  readonly key: string
  title: string
}

/** The open window of a subflow card: its removal with the cards inside (`count`), or its name. */
export interface SubflowDialog {
  readonly kind: 'remove' | 'rename'
  readonly flowId: string
  readonly nodeKey: string
  readonly count: number
  readonly title: string
}

export interface DesignerCenterState {
  /** the active tab's project; with no active tab, the one setProject gave. */
  projectId: string | null
  tabs: FlowTabsState['tabs']
  activeFlowId: string | null
  /** Keyed by Flow id, one entry per open tab. */
  graphs: Record<string, FlowGraphLoad>
  /** Keyed by Flow id, one entry per open tab. */
  views: Record<string, CanvasViewState>
  /** per open Flow, the subflow whose inside is shown and its name; absent = the main Canvas. */
  canvases?: Record<string, OpenSubflow>
  /** S3: draft editing state per open Flow with an editable / existing draft. */
  edits: Record<string, DraftEditState>
  /** the server run per open Flow whose run was read or acted on. */
  runs: Record<string, FlowRunState>
  /**
   * per open Flow, the card Holds its last shown Graph read told (by node key), with the Holds
   * this tab wrote after that read was sent.
   */
  holds: Record<string, Record<string, boolean>>
  /** the open Graph Time Machine dialog, or null. */
  timeMachine: FlowTimeMachineDialog | null
  /** per open Flow, the discarded cards its last shown Graph read told, with this tab's later discard writes. */
  discards: Record<string, Record<string, boolean>>
  /** the open card discard confirmation, or null. */
  cardDiscard: FlowCardDiscardDialog | null
  /** the latest multi-card command that left cards out, or null. */
  cardEditTally?: CardEditTally | null
  /** the open shared settings window, or null. */
  multiSettings?: MultiCardSettingsDialog | null
  /** the open window of a subflow card, or null. */
  subflowDialog?: SubflowDialog | null
}

export interface DesignerCenterSession {
  /** Read-only view of the whole Center state. */
  readonly state: DeepReadonly<DesignerCenterState>
  /** True when Graphs come from sample data (the Canvas shows a badge). */
  readonly isSampleSource: boolean
  readonly activeTab: ComputedRef<DeepReadonly<FlowTab> | null>
  /** Same object for as long as the same tab stays active. */
  readonly activeFlowRef: ComputedRef<FlowRef | null>
  /** the active tab's project (null: no tab). */
  readonly activeProjectId: ComputedRef<string | null>
  readonly activeGraphLoad: ComputedRef<FlowGraphLoad | null>
  readonly activeView: ComputedRef<DeepReadonly<CanvasViewState> | null>
  /** the selected Node with its Flow's Graph and the project, or null. */
  readonly activeSelection: ComputedRef<FlowGraphSelection | null>
  /**
   * the selected Node of the active Flow's ready Graph, or null (no tab, Graph
   * not ready, nothing selected). The bottom Inspector reads it; it is derived, never stored.
   */
  readonly activeSelectedNode: ComputedRef<FlowGraphNode | null>
  /**
   * the Canvas area size the shown Canvas last reported, or null (none shown
   * yet). One Canvas area serves every tab; the MiniMap turns it and the Viewport into the shown area.
   */
  readonly canvasSize: ComputedRef<CanvasSize | null>

  /** the project shown while no tab is active. Tabs, Graphs and drafts stay. */
  setProject(projectId: string | null): void
  /**
   * Project Explorer activation: open a new tab (and read its Graph) or activate the open one.
   * a just created Flow opens the same way — its Requirement start card is made by the server.
   */
  openFlow(request: CenterFlowOpenRequest): void
  /** Activates an open tab (tab click / arrow keys). Never re-reads the Graph. */
  activateFlow(flowId: string): void
  /** renames an open tab in place (its Flow was renamed). The active tab stays; nothing is read. */
  renameFlow(flowId: string, name: string): void
  /** Closes a tab and drops its Graph, Viewport and Selection. */
  closeFlow(flowId: string): void
  /** closes the tabs of one project only (closeFlow each). */
  closeProjectTabs(projectId: string): void
  /**
   * moves an open tab to `toIndex` in screen order (tab drag / Alt+←→). Only the order changes —
   * the active tab, Graphs and views stay; the Designer session storage keeps the new order.
   */
  moveFlow(flowId: string, toIndex: number): void
  /** Reads the Graph of an open Flow again. */
  retryGraph(flowId: string): void
  /**
   * reads an open Flow again in the background (the shown Graph stays until
   * the new one arrives), once this tab's saves of the Flow have settled. `answered`: the answer of a write that
   * named itself `originClientId`; the Canvas event that write causes carries the same id, and the Flow is read
   * once for the two (whichever comes first).
   */
  refreshFlow(flowId: string, answered?: { readonly originClientId: string }): void
  /** Reads an open Flow's run again; its Graph and an edit in progress stay as they are. */
  refreshRun?(flowId: string): void
  /** Single selection of one Node, or none. */
  selectNode(flowId: string, nodeId: string | null): void
  /** the Selection becomes these Nodes of the Flow (the Canvas in Select mode). */
  selectNodes(flowId: string, nodeIds: readonly string[]): void
  /** Select all — every Node of the Flow's ready Graph, in Select mode. Whether it ran. */
  selectAll(flowId: string): boolean
  /** the Toolbar's [선택] mode is on (area / click multi-selection). */
  readonly selectMode: ComputedRef<boolean>
  /** Turns [선택] mode on / off; off drops every Selection of more than one Node (and nothing else). */
  setSelectMode(on: boolean): void
  /** the subflow whose inside the active Flow shows; null = the main Canvas. */
  readonly activeSubflow: ComputedRef<DeepReadonly<OpenSubflow> | null>
  /** the active Flow's subflows as its shown Graph tells them; null while no Graph is shown. */
  readonly shownSubflows: ComputedRef<{ flowId: string; rows: ShownSubflow[]; complete: boolean } | null>
  /**
   * Shows the inside of a subflow card (`subflowKey` null: the main Canvas) and, when given, selects a card there. Each
   * Canvas keeps its own Viewport and Selection. A card not stored yet opens once its save is answered. False when the
   * Flow is not open.
   */
  openCanvas(flowId: string, subflowKey: string | null, selectNodeId?: string, title?: string): boolean
  /** The card inside the subflow whose merge the run tells to be in conflict (its end card too), or null. */
  subflowConflict(flowId: string, subflowKey: string): Promise<string | null>
  /** Selects a card on whichever Canvas of the Flow it is, opening that Canvas. False when it was not found. */
  showCard(flowId: string, nodeKey: string): Promise<boolean>
  /** Records the Viewport the Canvas (or the Minimap / a later Toolbar) reports. */
  recordViewport(flowId: string, viewport: CanvasViewport): void
  /** the shown Canvas reports its area size (when shown and on every resize). */
  recordCanvasSize(size: CanvasSize): void
  /** a user pan / zoom ended — record it and save it (per user, per Flow). */
  commitViewport(flowId: string, viewport: CanvasViewport): void
  /** the latest view operation asked of a Canvas (fit / zoom), or null. */
  readonly viewRequest: ComputedRef<CanvasViewRequest | null>
  /** Asks the open Flow's shown Canvas to fit / zoom; false when the Flow has no ready Graph. */
  requestView(flowId: string, operation: CanvasViewOperation): boolean
  /** a movable Node was dropped at (x, y) — move it and save its position. */
  moveNode(flowId: string, nodeId: string, x: number, y: number): void
  /**
   * movable Nodes moved by one action (a drop of the dragged selection) — moved and
   * saved like moveNode, one undo entry for all of them. Whether any Node moved.
   */
  moveNodes(flowId: string, placements: readonly NodePlacement[]): boolean
  /** alignment / distribution of the Flow's selected Nodes (one undo entry). Whether any Node moved. */
  arrangeNodes(flowId: string, kind: ArrangeKind): boolean
  /**
   * horizontal / Vertical auto-layout of every movable shown Node (one undo entry), at spacing scale 1.
   * Whether any Node moved — at once, or once the Flow read whole answers when the shown Graph leaves part of the
   * input out. A refused candidate moves nothing and gives a `layoutNotice`.
   */
  autoLayout(flowId: string, direction: LayoutDirection): boolean | Promise<boolean>
  /** the sizes the Canvas measured for the Flow's shown cards (by node id). */
  recordNodeSizes(flowId: string, sizes: Readonly<Record<string, CanvasNodeSize>>): void
  /** the active Flow's measured card sizes (the MiniMap draws with them). */
  readonly activeNodeSizes: ComputedRef<Readonly<Record<string, CanvasNodeSize>> | null>
  /** the latest layout notice (the Shell shows it once), or null. */
  readonly layoutNotice: ComputedRef<LayoutNotice | null>
  /** every auto-layout still reading the whole Flow moves nothing when it answers. */
  cancelAutoLayout(): void
  /** the Shell is going away — send pending saves and stop change reports. */
  dispose(): void

  // S3+S4 — Graph draft editing (edit/draftController.ts).
  readonly activeEdit: ComputedRef<DeepReadonly<DraftEditState> | null>
  /** Something was dropped on the Canvas at Graph coordinates (x, y): a Palette card adds a node. */
  dropOnCanvas(flowId: string, transfer: Pick<DataTransfer, 'getData'>, x: number, y: number): boolean
  /** Whether the draft would take an edge source -> target (pre-check, the server decides). */
  checkConnection(flowId: string, source: string, target: string): ConnectionCheck
  connectNodes(flowId: string, source: string, target: string): boolean
  /** Deletes a card. A subflow goes with the cards inside: with any there it is asked about first (`subflowDialog`). */
  removeNode(flowId: string, nodeId: string): boolean
  removeEdge(flowId: string, edgeId: string): boolean
  // subflow cards (centerSubflowEdit.ts).
  /** Whether the shown cards may go into that subflow now, or (`subflow` null) out of the open one. */
  canMoveCards(flowId: string, nodeIds: readonly string[], subflow: string | null): boolean
  /** Moves them there; the server ties the arrows and places them. False when they may not go. */
  moveCards(flowId: string, nodeIds: readonly string[], subflow: string | null): boolean
  /** What the menu of a subflow card offers now; null when the card is none of the active main Canvas. */
  subflowMenu(flowId: string, nodeId: string): { readonly rename: boolean; readonly remove: boolean } | null
  askSubflowRename(flowId: string, nodeId: string): boolean
  readonly subflowDialog: ComputedRef<DeepReadonly<SubflowDialog> | null>
  /** Answers the open window: removes the subflow, or gives it the name typed. */
  confirmSubflowDialog(title?: string): void
  closeSubflowDialog(): void
  /** Takes back the Flow's last structure edit or card move (one history). */
  undoEdit(flowId: string): boolean
  /** takes back the last undo of the Flow's structure edits / card moves. */
  redoEdit(flowId: string): boolean
  validateDraft(flowId: string): Promise<void>
  confirmDraft(flowId: string): Promise<void>
  /**
   * Run is about to start on the Flow — its edited draft is
   * confirmed first (no separate confirmation on screen). Whether the run may start — at once when there
   * is nothing to confirm, else once the confirmation answered.
   */
  prepareRun(flowId: string): boolean | Promise<boolean>
  /** verification can run on the active Flow now (the Toolbar's button). */
  readonly activeCanValidate: ComputedRef<boolean>
  /** Read the Flow again, dropping local draft edits a refused save left. */
  reloadDraft(flowId: string): void
  /**
   * makes the arrow the one that continues its source card's line and reads the Flow again, so
   * the lines not pinned yet are numbered and banded anew at once. A refusal is told through the draft notice. Whether
   * the server took it (false: nothing to change, not offered now, or refused).
   */
  continueLine(flowId: string, edgeId: string): Promise<boolean>

  // the Flow's server run (run/flowRunControl.ts).
  /** The source can run Flows (the sample source cannot). */
  readonly canRun: boolean
  /** The active Flow's run state, or null (none read yet). */
  readonly activeRun: ComputedRef<DeepReadonly<FlowRunState> | null>
  /** Next Step (`next`) / Run All (`all`): confirms the draft (idle only), then one step / full command. */
  runFlow(flowId: string, mode: FlowRunMode): Promise<boolean>
  /** The active Flow shows the inside of a subflow that cannot be run now: Next Step / Run All run only that inside. */
  readonly activeRunShut: ComputedRef<boolean>
  /**
   * a v0.1 (sequence) Flow has no Graph run — its Next Step / Run All go to the
   * existing v0.1 single run of its work documents (run/v01RunControl.ts). Whether the Flow is one, and its command.
   */
  isV01Flow(flowId: string): boolean
  runV01(flowId: string, mode: V01RunMode): Promise<V01RunOutcome>
  /** Stop the Flow's running or paused run. Whether the server took it. */
  stopRun(flowId: string): Promise<boolean>
  /** the source can pause a run (Pause). */
  readonly canPause: boolean
  /** Pause the Flow's active run. */
  pauseRun(flowId: string): Promise<boolean>
  /** Resume the Flow's paused run (its own command). */
  resumeRun(flowId: string): Promise<boolean>
  /**
   * what the Flow's run means for its Canvas — the edit lock (running / paused / stopping),
   * the protected nodes (done / open / review) and the nodes the work is going through now (running lines).
   */
  runMarks(flowId: string): FlowRunMarks
  /** the active Flow's run marks as shown (the lock also without a ready Graph; the archive lock of isFlowShownReadOnly). */
  readonly activeRunMarks: ComputedRef<FlowRunMarks>
  /** the Flow's confirmed run status (`known` false: not confirmed yet). */
  runStatus(flowId: string): FlowRunStatus
  /** the active Flow's run status (no active Flow: no run). */
  readonly activeRunStatus: ComputedRef<FlowRunStatus>
  /** the source can approve a card (the Canvas offers [승인]). */
  readonly canApprove: boolean
  /**
   * the Flow's confirm cards may offer [승인] now — a run source, a writable Flow and a confirmed
   * run read; each card still needs the server's `gate.can_decide` (`waiting_confirm`). Not read or archived: no [승인].
   */
  canApproveFlow(flowId: string): boolean
  approveNode(flowId: string, nodeId: string): Promise<boolean>
  cancelGateNode(flowId: string, nodeId: string, attemptId: string): Promise<boolean>

  // a card's context menu (run/flowCardMenu.ts).
  /** The items of the card's context menu now (empty: none). */
  cardMenu(flowId: string, nodeId: string): FlowCardMenuItem[]
  /** Lends the card menus the Inspector badge's kind switch (the Shell does); without one no card has the item. */
  setKindSwitch(kindSwitch: FlowCardKindSwitch | null): void
  /** The card whose menu is open now, or null: cardMenu has its kind switch while it is. */
  watchCardKind(card: { readonly flowId: string; readonly nodeId: string } | null): void
  /** Whether the shown card is a subflow, or the start / end of an inner Canvas: none takes a work card's commands. */
  isSubflowCard(flowId: string, nodeId: string): boolean
  /** the card is an orphan empty document card whose Delete is on now (the server's document delete). */
  orphanDeletable(flowId: string, nodeId: string): boolean
  /** deletes that card's document and reads the Flow again; whether it was deleted. */
  deleteOrphanDocument(flowId: string, nodeId: string): Promise<boolean>
  /** A menu item was chosen: the kind switch, Hold Settings / Release, or the Time Machine confirmation. Ignored when it is disabled now. */
  chooseCardMenu(flowId: string, nodeId: string, key: FlowCardMenuKey): void
  /**
   * The card's Hold: this tab's Hold write a later read has not taken over yet, else the run's node run, else the Canvas
   * node run, else the Graph read's; null = unknown.
   */
  cardHold(flowId: string, nodeId: string): boolean | null
  /** cardHold of every card of the Flow's shown Graph whose Hold is known (by node id). */
  cardHolds(flowId: string): ReadonlyMap<string, boolean>
  /** Sets (true) / releases (false) the card's Hold. Whether it is so now. Never starts anything. */
  setCardHold(flowId: string, nodeId: string, on: boolean): Promise<boolean>
  /** The Graph Time Machine dialog, or null. */
  readonly timeMachine: ComputedRef<DeepReadonly<FlowTimeMachineDialog> | null>
  /** Opens the confirmation of a done card's Graph Time Machine. Whether it opened. */
  askTimeMachine(flowId: string, nodeId: string): boolean
  /**
   * Runs the confirmed Graph Time Machine; the dialog then shows its outcome. Not when the card cannot be rewound now or
   * the confirmation's basis changed: the confirmation stays (its `notice` says why) and must be given again. Whether
   * it was done.
   */
  confirmTimeMachine(): Promise<boolean>
  /** Closes the dialog (not while its request is answered). */
  closeTimeMachine(): void
  /** the card is discarded (this tab's write, else the run read, else the Graph read); false when not known. */
  cardDiscarded(flowId: string, nodeId: string): boolean
  /** the discarded cards of the Flow's shown Graph (by node id). */
  cardDiscards(flowId: string): ReadonlyMap<string, boolean>
  /** the card discard confirmation, or null. */
  readonly cardDiscard: ComputedRef<DeepReadonly<FlowCardDiscardDialog> | null>
  /** discards the confirmation's card (`reason` optional). Whether it is discarded now. */
  confirmCardDiscard(reason: string): Promise<boolean>
  /** takes a card's discard back (Undo discard). Whether it is no longer discarded. */
  cancelCardDiscard(flowId: string, nodeId: string): Promise<boolean>
  /** closes the confirmation (not while its request is answered). */
  closeCardDiscard(): void

  // card edit commands and multi-selection commands (centerCardEdit.ts).
  /** The latest multi-card command that left cards out (the Shell shows it once), or null. */
  readonly cardEditTally: ComputedRef<DeepReadonly<CardEditTally> | null>
  /** Removes the deletable cards among `nodeIds` as one edit (one undo); the rest are left out. */
  removeNodes(flowId: string, nodeIds: readonly string[]): { readonly done: number; readonly skipped: number }
  /** Copies the cards (kind, title, card settings) and the arrows between them; whether anything was copied. */
  copyNodes(flowId: string, nodeIds: readonly string[]): boolean
  /** Copy + Delete. */
  cutNodes(flowId: string, nodeIds: readonly string[]): boolean
  /** The copied cards can be pasted on this Flow now (the Flow they were copied from, editable). */
  canPaste(flowId: string): boolean
  /** Puts the copied cards as new cards a little off where they were (one undo). */
  pasteNodes(flowId: string): boolean
  /** Hold Settings (true) / Release (false) of every card among `nodeIds` that allows it, one by one. */
  holdNodes(flowId: string, nodeIds: readonly string[], on: boolean): Promise<void>
  /** Opens the one Discard confirmation of the cards among `nodeIds` that allow it. Whether it opened. */
  askDiscardNodes(flowId: string, nodeIds: readonly string[]): boolean
  /** The shared settings window, or null. */
  readonly multiSettings: ComputedRef<DeepReadonly<MultiCardSettingsDialog> | null>
  openMultiSettings(flowId: string, nodeIds: readonly string[]): boolean
  /** Writes the values given to every card of the window (each card one by one); closes it. */
  applyMultiSettings(values: MultiCardSettingsValues): Promise<void>
  closeMultiSettings(): void

  // a card's own title (graph/nodeTitle.ts).
  /** The source saves card titles (the Canvas opens a card's title for editing). */
  isFlowReadOnly(flowId: string): boolean
  /** read only as the buttons show it: the last answer stays while the archive state is read again; a failed read locks. */
  isFlowShownReadOnly(flowId: string): boolean
  /** a write may go now: waits for an archive read again under way when the Flow is shown open; else as isFlowReadOnly. */
  whenFlowWritable(flowId: string): Promise<boolean>
  /** the Flow's archive state as last answered or set (null: not known / being read again). */
  isFlowArchived(flowId: string): boolean | null
  setFlowArchived(flowId: string, archived: boolean | null): void
  readonly canEditNodeTitles: boolean
  /**
   * Saves one card's title (the text as typed; the server normalizes and judges it). A saved answer newer than the title
   * the Flow shows goes onto its shared Graph at once; a refusal names the server's code. Draft and history stay as they are.
   */
  saveNodeTitle(flowId: string, nodeId: string, title: string): Promise<NodeTitleSaveOutcome>
}

export interface DesignerCenterSessionOptions {
  /** Production archive read; missing/failed answers keep changes locked. */
  readonly readArchive?: (flowId: string) => Promise<{ archived: boolean }>
  readonly beforeRunPrepare?: (flowId: string, mode: FlowRunMode) => Promise<boolean>
  readonly runSetupCurrent?: () => boolean
  /** The v0.1 single run calls behind Next Step / Run All of a v0.1 Flow (the Shell hands them in); absent = none. */
  readonly v01Run?: V01RunDeps
  /** Graph source; the fixture source when omitted. Tests pass a fake one. */
  source?: FlowGraphSource
  /** Quiet time before a batched layout save is sent (layoutSaveQueue.ts default when omitted). */
  layoutSaveDelayMs?: number
  /** Quiet time before a draft save is sent (edit/draftEditor.ts default when omitted). */
  draftSaveDelayMs?: number
  /** Which node a Canvas drop means (the Shell reads Palette drags); absent = drops are ignored. */
  readDrop?: (transfer: Pick<DataTransfer, 'getData'>) => CanvasNodeSpec | null
}
