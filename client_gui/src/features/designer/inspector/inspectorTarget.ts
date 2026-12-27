// what the bottom Inspector works on. One pure translation of
// the Center session's selection context (FlowGraphSelection) into an InspectorTarget: the
// document bound to the selected Node, its card kind, its states and whether the Flow is read
// only. Every Inspector part reads this one shape, so the rules here (card kind, read only) are
// decided once and never again per feature.
// (B1): the card's own title state and whether it may be edited now (the session's titleEdit) —
// the Inspector header edits the title; the title text rules it checks before sending are the Canvas's (nodeTitle.ts).
import { JOIN_NODE_TYPE, isJoinNode } from '../center/canvas/lineBands'
import { cardApprovalFailureView, cardStateView, type CardApprovalFailureView, type CardStateView } from '../center/graph/cardStateView'
import type { FlowCardRef } from '@/features/project'
import { sourceCardMark, type SourceCardMark } from '../center/graph/flowGraph'
import { JOIN_KIND_VIEW, flowNodeKindView } from '../../palette/flowNodeKinds'
import type {
  FlowGraph,
  FlowGraphCardDocument,
  FlowGraphNodeRun,
  FlowGraphNodeSlot,
  FlowGraphSelection,
  FlowGraphTitleState,
} from '../center/graph/flowGraph'

export type { CardApprovalFailureView, CardStateView }
export { cardStateReasonText, cardStateTitle, codeRunReasonText } from '../center/graph/cardStateView'
export { NODE_TITLE_MAX_CHARS, checkNodeTitle, type NodeTitleSaveOutcome } from '../center/graph/nodeTitle'

/** Inspector card kinds (D#1 §4.3) — the one value set registrations may name. */
export const INSPECTOR_CARD_KINDS = ['requirement', 'research', 'task', 'design', 'test', 'check', 'other'] as const

export type InspectorCardKind = (typeof INSPECTOR_CARD_KINDS)[number]

/** Document types of each card kind; `other` takes every remaining (open) type. */
export const INSPECTOR_CARD_DOC_TYPES: Readonly<Record<Exclude<InspectorCardKind, 'other'>, readonly string[]>> = {
  requirement: ['R', 'B'],
  research: ['N', 'NR'],
  task: ['T', 'TR', 'T2', 'TR2'],
  design: ['DS', 'D', 'P', 'L', 'DB'],
  test: ['TS', 'TSR', 'V'],
  check: ['AC'],
}

/** The document types a registration's `docTypes` may name (every type outside `other`). */
export const INSPECTOR_DOC_TYPES: readonly string[] = Object.values(INSPECTOR_CARD_DOC_TYPES).flat()

/** Flow ownership keys a registration's `ownerships` may name. */
export const INSPECTOR_OWNERSHIPS = ['unassigned', 'v01', 'graph', 'conflict'] as const

/** One document line of a card (FlowGraphCardDocument). */
export type InspectorCardDocument = FlowGraphCardDocument

/**
 * a card before a Confirm card that came through with its review count spent — approved without passing a
 * review (the node run's `review_exhaustion_approval`, as the server sends it).
 */
export interface InspectorExhaustedCard {
  readonly nodeId: string
  readonly kind: string
  readonly docType: string | null
  readonly title: string
  readonly reviewCount: number | null
  readonly revisionNo: number | null
  /** the broken cases (불량) a test card went on with; absent: none. */
  readonly leftBroken?: number
}

/** Why the Inspector may not change anything: ownership conflict, or a Graph revision view. */
export type InspectorReadOnly = 'conflict' | 'revision' | 'archived' | null

export interface InspectorTarget {
  readonly projectId: string
  /** Flow id = v0.1 group id. */
  readonly flowId: string
  /** Canvas Node identity (node_key). */
  readonly nodeId: string
  /** Canvas Node kind key, for the header look only (flowNodeKinds.ts). */
  readonly nodeKind: string
  /** The live document bound to the Node, or null. */
  readonly docId: string | null
  /**
   * the card's display ids (`F74-1`, `flowgate.v02test.F74-1`); absent while it has no number
   * (an older server, a card not saved yet). The header shows and copies it.
   */
  readonly cardRef?: FlowCardRef
  /** Document type: the bound document's, else the Graph definition's, else the Node's. */
  readonly docType: string | null
  readonly cardKind: InspectorCardKind
  readonly title: string
  /** Canvas state key (5 kinds, flowNodeKinds.ts) — the state chip. */
  readonly canvasState: string | null
  readonly docReviewStatus: string | null
  readonly docStatus: string | null
  readonly supersedes: readonly string[]
  readonly slot: FlowGraphNodeSlot | null
  readonly nodeRun: FlowGraphNodeRun | null
  /**
   * the card's document lines as the server keeps them (made when the card
   * is placed), in its order; empty on a Node without them (a document / sequence Node).
   */
  readonly cardDocuments: readonly InspectorCardDocument[]
  /** Graph definition node type (`document` | `gate` | `custom` | `exec`), or null. */
  readonly nodeType: string | null
  /** A command card's summary as the Canvas read it (its command count and last run); absent on other cards. */
  readonly commands?: import('@/features/project/types').FlowCardCommandsSummary | null
  /**
   * the Graph card's own document type (its definition), whatever document its run bound
   * (a Investigation card stays N with its NR result); null on a Node without a definition.
   */
  readonly cardDocType: string | null
  readonly rootBound: boolean
  readonly ownership: string | null
  readonly viewMode: string | null
  /**
   * the Canvas shows the Flow's draft or its latest revision, not a past one (a revision view whose revision is the
   * Flow's latest). Absent = not known (treated as a past revision).
   */
  readonly viewsLatest?: boolean
  readonly readOnly: InspectorReadOnly
  /** Settings only; structure/documents retain readOnly. Missing context fails closed on revisions. */
  readonly settingsReadOnly?: InspectorReadOnly
  readonly settingsContext?: { readonly run_id: string | null; readonly graph_revision_no: number | null; readonly draft_version: number | null }
  /**
   * `run` while the Flow's Graph run is running, paused or stopping — its structure and card
   * settings cannot change (the Center session's run lock); `unknown` while the run's status is not
   * confirmed (being read, or the read failed). Absent / null = not locked.
   */
  readonly editLock?: 'run' | 'unknown' | 'archived' | null
  /** the server confirmed the user may approve the Flow's cards. Absent = no [승인]. */
  readonly canApprove?: boolean
  /** the card's own title state as shown (its version), or null / absent (none). */
  readonly titleState?: FlowGraphTitleState | null
  /** the card's title may be edited now (the Canvas's rule, graph/nodeTitle.ts). Absent = no. */
  readonly canEditTitle?: boolean
  /** why it may not — the card runs (an open edit then closes with the lock note). */
  readonly titleLock?: 'running' | null
  /**
   * on a Confirm card (gate), the cards before it (every ancestor along execution edges, in the Graph's order)
   * approved after their review count ran out; empty / absent on any other card or when there is none.
   */
  readonly exhaustedUpstream?: readonly InspectorExhaustedCard[]
  /** the card is inside a subflow: Git reflection and the archive belong to the main Canvas's Confirm card. */
  readonly insideSubflow?: true
  /** a work card the project's chat or a pull made; absent on every other card. It has a reflection and no document line. */
  readonly sourceCard?: SourceCardMark
  /** on a join card, the Graph's numbered cards by their node key (its own included): kind name key and number. */
  readonly joinCardNames?: Readonly<Record<string, { readonly labelKey: string; readonly local: string }>>
}

const CARD_KIND_BY_DOC_TYPE: ReadonlyMap<string, InspectorCardKind> = new Map(
  Object.entries(INSPECTOR_CARD_DOC_TYPES).flatMap(([kind, types]) => types.map((type) => [type, kind as InspectorCardKind])),
)

/** Card kind of a document type; unknown or missing types are `other`. */
export function inspectorCardKind(docType: string | null | undefined): InspectorCardKind {
  if (!docType) return 'other'
  return CARD_KIND_BY_DOC_TYPE.get(docType.trim().toUpperCase()) ?? 'other'
}

/** Read-only reason: an ownership conflict wins over a Graph revision view (D#1 §4.3 / §8.3). */
export function inspectorReadOnly(ownership: string | null | undefined, viewMode: string | null | undefined): InspectorReadOnly {
  if (ownership === 'conflict') return 'conflict'
  if (viewMode === 'revision') return 'revision'
  return null
}

/**
 * The read-only reason a card's own work keeps in the selected view, or null when it stays open. A card's commands,
 * cases, results, evidence and runs are the card's own, not the revision's, and the server takes them in any view, so a
 * revision view stays open when it shows the Flow's latest revision (`viewsLatest`: confirmed and not run yet, a run
 * that stopped at this card, a run that ended) or the revision the Flow's Graph run goes on with (`editLock` `run`).
 * An archived Flow, an ownership conflict and a past revision (or one not known to be the latest) stay locked.
 */
export function inspectorCardWorkReadOnly<R extends string>(
  target: { readonly readOnly: R | null; readonly editLock?: string | null; readonly viewsLatest?: boolean } | null | undefined,
): R | null {
  if (!target?.readOnly) return null
  if (target.readOnly !== 'revision') return target.readOnly
  return target.viewsLatest === true || target.editLock === 'run' ? null : target.readOnly
}

/**
 * what the settings tab holds for a Node, by the kinds the server keeps card settings
 * by (`fields.card_kind`): run (investigation · work · design · Custom), test, requirement, check.
 */
export const INSPECTOR_SETTINGS_KINDS = ['run', 'test', 'requirement', 'check'] as const

export type InspectorSettingsKind = (typeof INSPECTOR_SETTINGS_KINDS)[number]

/** Document card types with run settings (`fields._RUN_DOC_TYPES`). */
const SETTINGS_RUN_TYPES: readonly string[] = ['N', 'T', 'T2', 'D', 'P', 'L', 'DB']

/**
 * The settings kind of a Node, or null (no settings tab). A Graph card (a definition node) has the kind the
 * server keeps its settings by: a Custom card runs, a gate is a check, a document card
 * goes by its own (definition) type — not by the result its run bound (N → NR, T → TR), so a done card keeps its
 * form.
 * A Node without a definition (a v0.1 Flow's document Node) keeps what 0048 / 0051 gave it: a run or test
 * card as a v0.1 sequence step (its slot), the requirement and check cards drawn without a store.
 */
export function inspectorSettingsKind(
  target: Pick<InspectorTarget, 'nodeType' | 'cardDocType' | 'docType' | 'cardKind' | 'slot'>,
): InspectorSettingsKind | null {
  if (target.nodeType === 'custom') return 'run'
  if (target.nodeType === 'gate') return 'check'
  if (target.nodeType !== null) {
    if (target.nodeType !== 'document') return null
    const type = (target.cardDocType ?? target.docType)?.trim().toUpperCase() ?? ''
    if (type === 'R' || type === 'B') return 'requirement'
    if (type === 'TS') return 'test'
    return SETTINGS_RUN_TYPES.includes(type) ? 'run' : null
  }
  if (target.cardKind === 'requirement' || target.cardKind === 'check') return target.cardKind
  if (!target.slot) return null
  if (target.cardKind === 'test') return 'test'
  return target.cardKind === 'research' || target.cardKind === 'task' || target.cardKind === 'design' ? 'run' : null
}

/** A join card: it only merges lines, so it has no document, settings, AI, Q&A or memo (the Canvas's isJoinNode). */
export function isJoinTarget(target: Pick<InspectorTarget, 'nodeType' | 'nodeKind'> | null): boolean {
  return target?.nodeType === JOIN_NODE_TYPE || target?.nodeKind === JOIN_NODE_TYPE
}

export function hasAiTab(target: InspectorTarget | null): boolean {
  return !!target && target.nodeType !== null && ['run', 'test'].includes(inspectorSettingsKind(target) ?? '')
}

/** The key a placed card keeps until its first draft save answers the stored one (the server knows it not). */
export const INSPECTOR_CLIENT_KEY_PREFIX = 'tmp_'

/** The node_key of the stored Graph card behind the target, or null: a Node without a definition or a `tmp_` card. */
export function inspectorCardNodeKey(target: Pick<InspectorTarget, 'nodeType' | 'nodeId'> | null): string | null {
  return target && target.nodeType !== null && !target.nodeId.startsWith(INSPECTOR_CLIENT_KEY_PREFIX) ? target.nodeId : null
}

/**
 * the target with the card lines written from the Inspector ([작성]) that
 * the Canvas read does not show yet: a written line takes the place of its slot's line while that line has no
 * document (or the card has no line of the slot); a line the read shows with a document stays as read. The same
 * target when nothing changes.
 */
export function withWrittenCardLines(target: InspectorTarget | null, written: readonly InspectorCardDocument[]): InspectorTarget | null {
  if (!target || !written.length) return target
  let changed = false
  const lines = target.cardDocuments.map((line) => {
    const own = written.find((item) => item.slot === line.slot)
    if (!own || line.docId !== null) return line
    changed = true
    return own
  })
  const added = written.filter((item) => !target.cardDocuments.some((line) => line.slot === item.slot))
  if (!changed && !added.length) return target
  return { ...target, cardDocuments: [...lines, ...added] }
}

const wholeOrNull = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null)

/** the done cards before `nodeId` (ancestors along execution edges) approved after their review count ran out. */
export function exhaustedUpstream(graph: Pick<FlowGraph, 'nodes' | 'edges'>, nodeId: string): InspectorExhaustedCard[] {
  const parents = new Map<string, string[]>()
  for (const edge of graph.edges) {
    if (edge.edgeClass === 'reference') continue
    parents.set(edge.target, [...(parents.get(edge.target) ?? []), edge.source])
  }
  const seen = new Set<string>()
  const stack = [...(parents.get(nodeId) ?? [])]
  while (stack.length) {
    const key = stack.pop()!
    if (key === nodeId || seen.has(key)) continue
    seen.add(key)
    stack.push(...(parents.get(key) ?? []))
  }
  return graph.nodes
    .filter((node) => seen.has(node.id) && node.nodeRun?.status === 'done' && !!node.nodeRun.reviewExhaustionApproval)
    .map((node) => ({
      nodeId: node.id,
      kind: node.kind,
      docType: node.definition?.docType ?? node.docType ?? null,
      title: node.title,
      reviewCount: wholeOrNull(node.nodeRun!.reviewExhaustionApproval!.review_count),
      revisionNo: wholeOrNull(node.nodeRun!.reviewExhaustionApproval!.revision_no),
      ...(wholeOrNull(node.nodeRun!.reviewExhaustionApproval!.left_broken) ? { leftBroken: node.nodeRun!.reviewExhaustionApproval!.left_broken! } : {}),
    }))
}

/** The Graph's numbered cards as a join's reflection names them. */
function cardNames(graph: Pick<FlowGraph, 'nodes'>): NonNullable<InspectorTarget['joinCardNames']> {
  return Object.fromEntries(graph.nodes.flatMap((node) => (node.cardRef ? [[node.id, {
    labelKey: isJoinNode(node) ? JOIN_KIND_VIEW.labelKey : flowNodeKindView(node.kind, node.definition?.docType ?? node.docType).labelKey,
    local: node.cardRef.local,
  }]] : [])))
}

/** Selection context -> InspectorTarget; null when nothing is selected. */
export function toInspectorTarget(selection: FlowGraphSelection | null | undefined): InspectorTarget | null {
  if (!selection) return null
  const { graph, node } = selection
  const document = node.document ?? null
  const docType = document?.typeCode ?? node.definition?.docType ?? node.docType ?? null
  const ownership = graph.ownership ?? null
  const viewMode = graph.viewMode ?? null
  return {
    projectId: selection.projectId,
    flowId: graph.flowId,
    nodeId: node.id,
    nodeKind: node.kind,
    docId: document?.docId ?? null,
    ...(node.cardRef ? { cardRef: node.cardRef } : {}),
    docType,
    cardKind: inspectorCardKind(docType),
    title: node.title,
    canvasState: node.state ?? null,
    docReviewStatus: document?.docReviewStatus ?? null,
    docStatus: document?.status ?? null,
    supersedes: document?.supersedes ?? [],
    slot: node.slot ?? null,
    nodeRun: node.nodeRun ?? null,
    cardDocuments: node.cardDocuments ?? [],
    nodeType: node.definition?.nodeType ?? null,
    cardDocType: node.definition?.docType ?? null,
    rootBound: node.definition?.rootBound === true,
    ownership,
    viewMode,
    viewsLatest: viewMode !== 'revision' || (graph.viewRevisionNo != null && graph.viewRevisionNo === graph.latestRevisionNo),
    readOnly: selection.flowReadOnly ? 'archived' : inspectorReadOnly(ownership, viewMode),
    // a card's settings follow the server's capability in every view (revision, an older revision,
    // draft, with or without a Canvas run) — the view never turns the AI tab off; only an ownership conflict does here.
    settingsReadOnly: selection.flowReadOnly ? 'archived' : ownership === 'conflict' ? 'conflict' : viewMode === 'revision' ? null : undefined,
    settingsContext: node.definition ? {
      run_id: graph.run?.runId ?? null,
      graph_revision_no: viewMode === 'revision' ? graph.viewRevisionNo ?? null : null,
      draft_version: viewMode === 'draft' ? graph.draft?.version ?? null : null,
    } : undefined,
    editLock: selection.editLock ?? null,
    canApprove: selection.canApprove === true,
    titleState: node.titleState ?? null,
    canEditTitle: selection.titleEdit?.editable === true,
    titleLock: selection.titleEdit?.lock ?? null,
    ...(node.definition?.nodeType === 'gate' ? { exhaustedUpstream: exhaustedUpstream(graph, node.id) } : {}),
    ...(node.commands !== undefined ? { commands: node.commands } : {}),
    ...(graph.subflow ? { insideSubflow: true as const } : {}),
    ...(sourceCardMark(node) ? { sourceCard: sourceCardMark(node)! } : {}),
    ...(isJoinNode(node) ? { joinCardNames: cardNames(graph) } : {}),
  }
}

/**
 * the card state of a Graph card with a run (Working · Awaiting approval · Approved …), decided by the
 * one rule the Canvas card uses too (center/graph/cardStateView.ts); null on a gate (✓ Confirm · ✕ Reject is its own),
 * a card not saved yet, a Node without a definition or without a run.
 */
export function inspectorCardState(target: Pick<InspectorTarget, 'nodeType' | 'nodeId' | 'nodeRun'> & Partial<Pick<InspectorTarget, 'docReviewStatus' | 'cardDocuments'>> | null): CardStateView | null {
  // A command card has no AI and no document: its Canvas state stands as sent.
  if (!target || target.nodeType === 'gate' || target.nodeType === 'exec' || inspectorCardNodeKey(target) === null) return null
  return cardStateView(target.nodeRun, target.cardDocuments?.find(line => line.slot === 'report')?.docReviewStatus ?? target.docReviewStatus)
}

/** how a refused [승인] is worded and handled (the Canvas' grouping, cardStateView.ts). */
export function inspectorApprovalFailure(code: string | null, status: number | null, network: boolean): CardApprovalFailureView {
  return cardApprovalFailureView(code, status, network)
}

export { gateHeaderState } from '../center/canvas/gateHeaderState'
export { flowNodeKindView, flowNodeHeaderIcon } from '../../palette/flowNodeKinds'
export type { RunGateState, RunGateResult, SettingsNode, SettingsMergeTargetState } from '@/features/document'
