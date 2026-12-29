// FlowGate Graph Model -> Vue Flow input, one way. The only
// pure file that knows Vue Flow's node / edge shape. Vue Flow objects are rebuilt from the
// Graph whenever it is drawn and never written back; the Graph itself is never modified.
//
// Every element is read-only for the library (no select / focus / delete): FlowGate owns the
// selection (Center session) and passes it in as `data.selected`. a Node the
// Graph marks `movable` can be dragged; the drop is reported back to the session as a move, Vue
// Flow's own position is never the source of truth. the earlier change S3: a node of an editable
// draft (`structureEditable`) can start / end a connection; the new edge is reported to the
// session as a connect command, never added by Vue Flow itself.
//
// an Edge carries whether the work already went through it
// (graph/edgeProgress.ts), whether it is the Canvas's selected Edge and — apart from that —
// whether it may be removed: only an editable draft Edge that is not progressed.
//
// (rejection item 2): only execution Edges are drawn — one kind of
// line, in the direction the work goes. A reference relation (`edgeClass` 'reference': the
// triggered_by / target document relations the server also sends) is left out, so a Requirement
// card no longer fans out dashed lines to every document it triggered. `issues`: the nodes / edges
// the last validation reported, with the text shown on hover.
//
// (CH contract A / B): the Selection may hold several Nodes. In the
// Toolbar's [선택] mode (`selectMode`) Nodes are selectable for the library — its area selection and
// click toggle report what changed, FlowGate keeps the Selection — and carry Vue Flow's `selected`,
// so dragging a selected Node moves every selected movable Node together. Only a selected Node can be
// dragged then (a click selects it first); a Node the Graph does not mark `movable` never moves. Out
// of the mode Nodes are mapped as before and are never `selected` for the library (it keeps a Node's
// earlier fields on a redraw, so a selection left from the mode is cleared explicitly).
//
// a Graph node with a run carries its card state (graph/cardStateView.ts — Working ·
// Waiting for approval · Approved …) for the card's state chip, and whether the chip offers [Approve] now (`approvable`: the
// card waits for its approval, this Canvas may approve and the Flow is not an ownership conflict).
//
// (`marks`, run/flowRunLock.ts): while the Flow's run is locked no card takes a connection and
// no line can be removed; an execution line into a done / open / review node is `protected` (never removed, shown
// with the progressed line's lock mark), and one into a node the work is going through now is `running`. A card
// carries its attempt's result integration (`integration`: conflict / failed / pending / integrating) and its Hold
// for the chip. They come from the run read's node run of the card (`marks.nodeRuns`, the latest) and else
// from the Canvas node run, so a draft view (no node runs on its nodes) keeps them for the cards the run knows; a card
// added to the draft is no node of the run and shows none.
//
// the session may give every card's Hold as it judges it (`holds`: its Hold writes, the run's
// and the Canvas node runs, the Graph read — also of cards the run has no node run of); then that is the card's Hold.
//
// (B1): a card no longer edits its title (the Inspector header does), so the card data carries
// no title edit state.
import type { Edge, Node } from '@vue-flow/core'
import { cardDocumentButtons, type CardDocumentButton } from './cardDocumentButtons'
import { gateApprovalView } from '../../inspector/features/gateCard/useGateApproval'
import { gateHeaderState, type GateHeaderState } from './gateHeaderState'
import { cardNodeRun, cardStateView, type CardStateView } from '../graph/cardStateView'
import { COMMAND_NODE_TYPE, commandCardView, type CommandCardView } from '../graph/commandCardView'
import type { CommandCardRef } from '../../inspector/features/commandCard/useCommandCard'
import { arrowState, progressedEdgeIds } from '../graph/edgeProgress'
import { lineWarns, sourceCardMark, type FlowGraph, type FlowGraphNode, type SourceCardMark } from '../graph/flowGraph'
import { subflowRole, type SubflowRole } from '../graph/subflow'
import { NO_RUN_MARKS, isEdgeProtected, type FlowRunMarks } from '../run/flowRunLock'
import { isJoinNode, lineBand, lineColor, type LineBandView, type LineFocus } from './lineBands'

/** Custom node / edge type key: FlowCanvas renders it with FlowNodeCard / FlowEdgePath. */
export const FLOWGATE_NODE_TYPE = 'flowgate'
export const FLOWGATE_EDGE_TYPE = 'flowgate'

export interface FlowGateNodeData {
  documents?: readonly CardDocumentButton[]
  kind: string
  /** the document type, so a design card is named like its Palette card. */
  docType?: string | null
  title: string
  state: string | null
  selected: boolean
  /** S3: the node takes connections (a node of an editable draft). */
  connectable?: boolean
  /** S3: the last validation reported a problem on this node. */
  issue?: boolean
  /** What it reported (hover text). */
  issueText?: string
  /** the card state of a Graph node with a run (the chip shows it instead of `state`). */
  cardState?: CardStateView
  gateState?: GateHeaderState
  /** the chip offers [승인]. */
  approvable?: boolean
  cancelable?: boolean
  gateAttemptId?: string | null
  /** this card's [승인] is being answered. */
  approving?: boolean
  approvalBlocked?: boolean
  approvalReason?: string | null
  /**
   * the card attempt's result integration when it needs a look — `conflict` | `failed` |
   * `pending` | `integrating` (open key); absent otherwise.
   */
  integration?: string
  /** the result failed the integration's syntax check (`failed` / `verification_failed`). */
  verificationFailed?: boolean
  /**
   * a waiting (`pending`) merge names the card it waits for (`integration_blocked_by`): that card's
   * title, for the hourglass tooltip; absent when it waits for no named card.
   */
  integrationBlockedTitle?: string
  /** that card holds the group with its merge conflict (else it is merging). */
  integrationBlockedConflict?: boolean
  /** the card is held (Hold). */
  hold?: boolean
  /** the card is discarded (greyed, "⊘ 폐기됨"). */
  discarded?: boolean
  /** the card's document holds a question still unanswered (the [Q] mark). */
  question?: boolean
  questionWait?: readonly { seq: number; state: string; code: string | null; message: string | null }[]
  /** whose turn the [Q] is — `ai_answering` ("AI 답변 중") / `awaiting_human` ("사람 답 대기"); absent: not told. */
  questionState?: 'ai_answering' | 'awaiting_human'
  bodyUnreadable?: boolean
  /**
   * the card number in its Flow (`#3`, after the kind name) and its short id (`F74-3`, the hover
   * text); absent while the card has no number.
   */
  cardLocal?: string
  cardShort?: string
  /**
   * the earlier attempts of the card whose uncommitted changes its attempt did not take
   * (kept, never carried over automatically) — the `Not handed off` chip; absent when none.
   */
  uncarried?: { files: number; attempts: number; unknown: boolean }
  /**
   * the card's line as the server computed it — only its `data-line-no` mark: no line name is written on a card;
   * absent for a card on no line or not read yet.
   */
  line?: LineBandView
  /** another line is focused (a click on its card or arrow): this card is faded. */
  lineDimmed?: boolean
  /** a join card (its own shape). */
  join?: boolean
  /** a work card the project's chat or a pull made (its head-row mark). */
  source?: SourceCardMark
  /**
   * the reflection button of a card without document buttons (chat, pull, join); absent on every other card. `empty`:
   * the join has not run yet, `stored`: the server keeps the card, so there is something to open.
   */
  reflection?: { empty: boolean; stored: boolean }
  /** a subflow card with how far its inside is, or the start / end card of an inner Canvas; absent on every other card. */
  subflow?: SubflowCardData
  /** A command card's ✎ (its command count) and head-row run icon (how its last run ended); absent on other cards. */
  commandCard?: CommandCardView
  /** The stored command card its ✎ opens the commands window of; absent until the card is stored (a `tmp_` card). */
  commandCardRef?: CommandCardRef
}

export interface SubflowCardData {
  readonly role: SubflowRole
  /** The inner cards (start, end and discarded ones left out) and those done; 0 on the start and the end. */
  readonly cards: number
  readonly done: number
  /** `waiting` | `running` | `intervention` | `merging` | `conflict` | `done` (open key) of a subflow card. */
  readonly state: string | null
}

function subflowData(node: FlowGraphNode, role: SubflowRole): SubflowCardData {
  if (role !== 'card') return { role, cards: 0, done: 0, state: null }
  // A card just placed has no answer of the server yet: nothing is inside.
  const { cards, done, state } = node.subflow ?? { cards: 0, done: 0, state: 'waiting' }
  return { role, cards, done, state }
}

/** integration states the card chip names (an integrated / absent one says nothing). */
const SHOWN_INTEGRATIONS: readonly string[] = ['conflict', 'failed', 'pending', 'integrating']

/** what the Canvas may do with a card waiting for its approval. */
export interface FlowGateApprovalOptions {
  /** The Canvas may approve cards (the source approves; the Shell wired the event). */
  readonly canApprove: boolean
  /** The card whose [승인] is being answered, or null. */
  readonly approvingNodeId: string | null
}

/** `selected` is Vue Flow's own flag (its drag moves every selected Node); FlowGate always sets it. */
export type FlowGateVueFlowNode = Node<FlowGateNodeData> & { selected?: boolean }

/** the meaning class of an Edge, drawn as a solid or a dashed line. */
export interface FlowGateEdgeData {
  edgeClass: string | null
  /** S3: an execution edge of an editable draft (it can be removed). */
  editable?: boolean
  issue?: boolean
  issueText?: string
  /** the work already went through this Edge (its actual state). */
  progressed: boolean
  /** the Canvas's selected Edge. */
  selected?: boolean
  /** the Edge may be removed (editable and not progressed). */
  deletable: boolean
  /** an execution line into a done / open / review node (never removed). */
  protected?: boolean
  /** an execution line into a node the work is going through now. */
  running?: boolean
  /**
   * the line the arrow carries (line 2 on) and its color — the arrow is drawn in it, its run state told by the
   * stroke; absent for line 1 (the run state colors) and no line.
   */
  lineNo?: number
  lineColor?: string
  /** another line is focused: this arrow is faded. */
  lineDimmed?: boolean
}

/** the approval fields (FlowGateApprovalOptions) ride along; absent = no [승인]. */
export interface VueFlowNodeOptions extends Partial<FlowGateApprovalOptions> {
  /** the Toolbar's [선택] mode is on. */
  selectMode?: boolean
  /** the Flow's run marks; absent = none (no lock). */
  marks?: FlowRunMarks
  /** each card's Hold as the session judges it (by node id); absent = from the node runs. */
  holds?: ReadonlyMap<string, boolean>
  /** the discarded cards as the session judges them (by node id); absent = from the node runs. */
  discards?: ReadonlyMap<string, boolean>
  /** the focused line (lineBands lineFocus): the cards off it are faded. Absent / null = every line shown. */
  focusLine?: LineFocus | null
}

export function toVueFlowNodes(
  graph: FlowGraph,
  selection: string | null | readonly string[],
  issues: ReadonlyMap<string, string> = new Map(),
  options: VueFlowNodeOptions = {},
): FlowGateVueFlowNode[] {
  const selectedIds = new Set<string>(selection === null ? [] : typeof selection === 'string' ? [selection] : selection)
  const marks = options.marks ?? NO_RUN_MARKS
  const locked = marks.lock !== null
  return graph.nodes.map((node) => {
    const runNode = marks.nodeRuns.get(node.id)
    const discarded = (options.discards
      ? options.discards.get(node.id)
      : runNode && typeof runNode.discarded === 'boolean' ? runNode.discarded : node.nodeRun?.discarded) === true
    // a discarded card takes no new arrow, in or out; the ones it has stay. It only moves, by its sides too.
    const connectable = node.structureEditable === true && !!node.definition && !locked && !discarded
    const selected = selectedIds.has(node.id)
    const data: FlowGateNodeData = { kind: node.kind, title: node.title, state: node.state ?? null, selected }
    const role = subflowRole(node)
    if (role) data.subflow = subflowData(node, role)
    // its arrows read it like a document card's state
    if (role === 'card') data.state = arrowState(node)
    const source = sourceCardMark(node)
    const join = isJoinNode(node)
    if (source) data.source = source
    if (source || join) {
      const status = cardNodeRun(node.nodeRun, runNode)?.status ?? 'pending'
      data.reflection = { empty: join && status === 'pending', stored: !node.id.startsWith('tmp_') }
    }
    if (!role) data.documents = source ? [] : cardDocumentButtons(node, graph.flowId)
    if (node.cardDocuments?.some(lineWarns)) data.bodyUnreadable = true
    if (node.docType) data.docType = node.docType
    // the start and the end have no number
    if (node.cardRef && (role === null || role === 'card')) {
      data.cardLocal = node.cardRef.local
      data.cardShort = node.cardRef.short
    }
    if (connectable) data.connectable = true
    if (issues.has(node.id)) {
      data.issue = true
      data.issueText = issues.get(node.id)
    }
    // Gates keep their own decision/job/recovery presentation; general card state is excluded.
    if (node.definition?.nodeType === 'gate') {
      const current = cardNodeRun(node.nodeRun, marks.nodeRuns.get(node.id))
      data.gateState = gateHeaderState(current?.gate, current)
      data.cancelable = options.canApprove === true && graph.ownership !== 'conflict' && current?.gate?.can_cancel === true && !current.gate.decision_in_progress
      data.gateAttemptId = current?.attemptId
      data.approvable = options.canApprove === true && graph.ownership !== 'conflict' && data.gateState.key === 'waiting_confirm'
      const approval = gateApprovalView(graph.flowId, node.id, current?.attemptId)
      data.approving = options.approvingNodeId === node.id || approval.busy
      data.approvalBlocked = approval.blocked
      data.approvalReason = approval.reason
    }
    // A command card has no AI and no document: its footer holds the ✎ of its commands, its head row how they last ended.
    const commandCard = node.definition?.nodeType === COMMAND_NODE_TYPE
    if (commandCard) {
      const view = commandCardView(node.commands)
      // a card the run holds pending (rewound by the Graph Time Machine, or not opened yet) has not run in it: its
      // earlier runs stay the Inspector's Run log, never its head-row state (no mark, as every pending card).
      const pending = cardNodeRun(node.nodeRun, marks.nodeRuns.get(node.id))?.status === 'pending'
      data.commandCard = pending && view.run?.glyph !== 'running' ? { ...view, run: null } : view
      if (!node.id.startsWith('tmp_')) data.commandCardRef = { flowId: graph.flowId, nodeKey: node.id, short: node.cardRef?.short ?? '', title: node.title }
    }
    const cardState = node.definition?.nodeType !== 'gate' && !commandCard && role !== 'card' ? cardStateView(cardNodeRun(node.nodeRun, marks.nodeRuns.get(node.id)), node.cardDocuments?.find(line => line.slot === 'report')?.docReviewStatus ?? node.document?.docReviewStatus) : null
    if (cardState) {
      data.cardState = cardState
    }
    const integration = (runNode && 'integrationStatus' in runNode ? runNode.integrationStatus : node.nodeRun?.integrationStatus) ?? null
    if (integration && SHOWN_INTEGRATIONS.includes(integration)) data.integration = integration
    const integrationReason = (runNode && 'integrationReason' in runNode ? runNode.integrationReason : node.nodeRun?.integrationReason) ?? null
    if (integration === 'failed' && integrationReason === 'verification_failed') data.verificationFailed = true
    const blockedBy = (runNode && 'integrationBlockedBy' in runNode ? runNode.integrationBlockedBy : node.nodeRun?.integrationBlockedBy) ?? null
    if (integration === 'pending' && blockedBy) {
      const blocked = graph.nodes.find((item) => item.id === blockedBy)
      data.integrationBlockedTitle = blocked?.title || blockedBy
      const blockedRun = marks.nodeRuns.get(blockedBy)
      const blockedIntegration = (blockedRun && 'integrationStatus' in blockedRun ? blockedRun.integrationStatus : blocked?.nodeRun?.integrationStatus) ?? null
      data.integrationBlockedConflict = blockedIntegration === 'conflict'
    }
    const hold = options.holds
      ? options.holds.get(node.id)
      : runNode && typeof runNode.hold === 'boolean' ? runNode.hold : node.nodeRun?.hold
    if (hold === true) data.hold = true
    // a discarded card is drawn greyed with its "⊘ 폐기됨" mark (never held as well).
    if (discarded) {
      data.discarded = true
      delete data.hold
    }
    const question = runNode && typeof runNode.question === 'boolean' ? runNode.question : node.nodeRun?.question
    if (question === true) {
      data.question = true
      data.questionWait = runNode && 'questionWait' in runNode ? runNode.questionWait : node.nodeRun?.questionWait
      const questionState = runNode && 'questionState' in runNode ? runNode.questionState : node.nodeRun?.questionState
      if (questionState === 'ai_answering' || questionState === 'awaiting_human') data.questionState = questionState
    }
    // from the run read's node run first, as the integration chip.
    const uncarried = runNode && 'uncarriedChanges' in runNode ? runNode.uncarriedChanges : node.nodeRun?.uncarriedChanges
    if (uncarried && uncarried.attempts > 0) data.uncarried = { files: uncarried.files, attempts: uncarried.attempts, unknown: uncarried.unknown }
    const band = lineBand(graph, node)
    if (band) data.line = band
    if (join) data.join = true
    const dimmed = !!options.focusLine && !options.focusLine.nodeIds.has(node.id)
    if (dimmed) data.lineDimmed = true
    const mapped: FlowGateVueFlowNode = {
      id: node.id,
      type: FLOWGATE_NODE_TYPE,
      position: { x: node.x, y: node.y },
      data,
      draggable: node.movable === true && marks.lock !== 'archived',
      connectable,
      selectable: false,
      selected: false,
      focusable: false,
      deletable: false,
      // Always set (never left out): Vue Flow keeps a node's earlier class when an update omits it, so the fade would
      // stay after the focus ends.
      class: dimmed ? 'is-line-dimmed' : '',
    }
    if (options.selectMode) {
      mapped.selectable = true
      mapped.selected = selected
      mapped.draggable = node.movable === true && selected && marks.lock !== 'archived'
    }
    return mapped
  })
}

/**
 * Edges whose source or target Node is not in the Graph, and self edges, are skipped (with a
 * development warning only). Reference relations are not drawn at all.
 */
export function toVueFlowEdges(
  graph: FlowGraph,
  issues: ReadonlyMap<string, string> = new Map(),
  selectedEdgeId: string | null = null,
  marks: FlowRunMarks = NO_RUN_MARKS,
  focusLine: LineFocus | null = null,
): Edge[] {
  const nodeIds = new Set(graph.nodes.map((node) => node.id))
  const progressed = progressedEdgeIds(graph)
  const edges: Edge[] = []
  for (const edge of graph.edges) {
    if (edge.edgeClass === 'reference') continue
    if (edge.source === edge.target || !nodeIds.has(edge.source) || !nodeIds.has(edge.target)) {
      if (import.meta.env.DEV) console.warn(`[designer canvas] edge ${edge.id} skipped: dangling or self edge`)
      continue
    }
    const isProgressed = progressed.has(edge.id)
    const isProtected = isEdgeProtected({ edgeClass: edge.edgeClass ?? null, target: edge.target }, marks.protectedNodeIds)
    const data: FlowGateEdgeData = {
      edgeClass: edge.edgeClass ?? null,
      progressed: isProgressed,
      deletable: edge.editable === true && !isProgressed && !isProtected && marks.lock === null,
    }
    if (isProtected) data.protected = true
    if (edge.edgeClass === 'execution' && marks.activeNodeIds.has(edge.target)) data.running = true
    if (edge.editable === true) data.editable = true
    if (issues.has(edge.id)) {
      data.issue = true
      data.issueText = issues.get(edge.id)
    }
    if (edge.id === selectedEdgeId) data.selected = true
    const color = edge.edgeClass === 'reference' ? null : lineColor(edge.lineNo)
    if (color && typeof edge.lineNo === 'number') {
      data.lineNo = edge.lineNo
      data.lineColor = color
    }
    const dimmed = !!focusLine && !focusLine.edgeIds.has(edge.id)
    if (dimmed) data.lineDimmed = true
    edges.push({
      id: edge.id,
      type: FLOWGATE_EDGE_TYPE,
      source: edge.source,
      target: edge.target,
      data,
      class: dimmed ? 'is-line-dimmed' : '',
      updatable: false,
      selectable: false,
      focusable: false,
      deletable: false,
    })
  }
  return edges
}
