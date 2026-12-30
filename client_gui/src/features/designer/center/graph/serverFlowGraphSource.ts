// S1+S2 — server Graph source ("Server Graph source"): implements the
// FlowGraphSource boundary over the Canvas read / layout save API of P0008 §3 / §4. It replaces
// the sample source in the Designer (isSample = false, no sample badge). The transport model
// comes from the features/project store loaders, so this file holds no API, store or axios of
// its own; it only translates FlowCanvas <-> FlowGate Graph Model.
//
// S3+S4: the Graph definition fields (node definition, editable draft, view) and
// the draft operations (save, validate, confirm, start from the latest revision) of P0008 §5 / §6.
//
// each Node also keeps its bound document, v0.1 slot and Graph node run.
//
// the Flow's Graph run — read the current one, start, stop, resume.
//
// auto-layout's input when the shown Graph is not the server's whole one — the same
// Canvas read with nothing left out (no collapse) and, given the v0.1 document read, a document's
// supersede link (the sequence root's chain).
//
// approve a card of it; a run carries its pending propagation.
//
// the run is the server's one run per Flow — the step / full command, Pause, Stop, Resume —
// and carries its command, idle reason, execution counts and its nodes' integration / Hold.
//
// a card's Hold is read with the Graph — each Canvas read goes with the Graph read, whose nodes
// tell their cards' Hold (`holds`, also of cards the run has no node run of) — and written through the card settings
// call the Shell hands in (`cardHold`, features/document); a done card's Graph Time Machine goes through the run transport.
//
// each node keeps its card title state; a card's title is saved through the store loader.
import type { FlowRunAnswer, RunCommandLookup, RunStartReport } from '@/features/project/flowRunApi'
import type {
  FlowCanvas,
  FlowCanvasChangeHandlers,
  FlowCanvasLayoutInput,
  FlowCanvasLayoutResult,
  FlowCanvasTitleState,
  FlowGraphConfirmResult,
  FlowGraphDefinition,
  FlowGraphDraftInput,
  FlowGraphDraftSaveResult,
  FlowGraphIssue,
  FlowGraphValidation,
  FlowRun,
  FlowRunTimeMachine,
  FlowSubflowEditResult,
} from '@/features/project'
import type { FlowOutline } from './flowOutline'
import type { FlowGraph, FlowGraphDraftInfo, FlowGraphRun } from './flowGraph'
import type {
  FlowDocumentLink,
  FlowDraftContent,
  FlowDraftIssue,
  FlowGraphSource,
  FlowLayoutChange,
  FlowLayoutSaveResult,
  FlowRunCommand,
  FlowRunError,
  FlowRunInfo,
  FlowWholeDefinition,
} from './flowGraphSource'

/** The project store loaders this source needs (`useProjectStore()` satisfies it). */
export interface FlowCanvasLoaders {
  loadFlowCanvas(flowId: string, view?: string, collapse?: readonly string[], subflow?: string | null): Promise<FlowCanvas>
  saveFlowCanvasLayout(flowId: string, input: FlowCanvasLayoutInput): Promise<FlowCanvasLayoutResult>
  /** Other tabs' / devices' Canvas changes (P0008 §8); absent = no change reports. */
  subscribeFlowCanvasChanges?(projectId: string, handlers: FlowCanvasChangeHandlers): () => void
  /** Graph definition saver (P0008 §5 / §6); absent = the Canvas cannot edit structure. */
  loadFlowGraph?(flowId: string): Promise<FlowGraphDefinition>
  saveFlowGraphDraft?(flowId: string, input: FlowGraphDraftInput): Promise<FlowGraphDraftSaveResult>
  /** Cards into a subflow (null: out of one), and a subflow removed; absent = the Canvas does neither. */
  moveFlowCards?(flowId: string, draftVersion: number, cards: readonly string[], subflow: string | null): Promise<FlowSubflowEditResult>
  removeFlowSubflow?(flowId: string, draftVersion: number, nodeKey: string): Promise<FlowSubflowEditResult>
  validateFlowGraphDraft?(flowId: string, draftVersion: number): Promise<FlowGraphValidation>
  confirmFlowGraphRevision?(flowId: string, draftVersion: number, baseRevisionNo: number | null): Promise<FlowGraphConfirmResult>
  /** the Graph run; absent = the Designer runs nothing. */
  loadFlowRun?(flowId: string): Promise<FlowRun | null>
  checkFlowRevisionAdoption?(flowId: string): Promise<FlowRunError | null>
  startFlowRun?(flowId: string, mode?: FlowRunCommand, commandRequestId?: string, subflow?: string): Promise<FlowRunAnswer>
  lookupFlowRunCommand?(flowId: string, cid: string): Promise<RunCommandLookup>
  voidFlowRunCommand?(flowId: string, cid: string): Promise<RunCommandLookup>
  reportFlowRunStart?(report: RunStartReport): void
  stopFlowRun?(runId: string): Promise<FlowRun>
  resumeFlowRun?(runId: string): Promise<FlowRun>
  /** Pause; absent = the Designer cannot pause. */
  pauseFlowRun?(runId: string): Promise<FlowRun>
  /** a card's [승인]; absent = the Canvas approves nothing. */
  /** a done card's Graph Time Machine; absent = none. */
  timeMachineFlowRunNode?(runId: string, nodeKey: string): Promise<{ run: FlowRun; timeMachine: FlowRunTimeMachine }>
  /** a card's title save; absent = no inline title edit. */
  saveFlowNodeTitle?(flowId: string, nodeKey: string, title: string): Promise<FlowCanvasTitleState>
  /** a branch card's continuing arrow; absent = no such arrow menu. */
  setFlowLineMainline?(flowId: string, source: string, target: string | null): Promise<void>
  /** the server's document delete (an orphan empty document card). */
  deleteFlowDocument?(docId: string): Promise<void>
}

/** a card's Hold write through the card settings (features/document settingsNodeHoldWrite). */
export interface FlowCardHoldLoaders {
  write(flowId: string, nodeKey: string, on: boolean): Promise<boolean>
}

/** a card's discard write (features/document settingsNodeDiscardWrite); answers whether it is discarded now. */
export interface FlowCardDiscardLoaders {
  write(flowId: string, nodeKey: string, on: boolean, reason?: string | null): Promise<boolean>
}

/** the card Holds a Graph read tells (draft and latest revision nodes, by node key). */
export function toCardHolds(definition: FlowGraphDefinition): Record<string, boolean> {
  const holds: Record<string, boolean> = {}
  for (const node of [...(definition.latestRevision?.nodes ?? []), ...(definition.draft?.nodes ?? [])]) {
    if (typeof node.hold === 'boolean') holds[node.nodeKey] = node.hold
  }
  return holds
}

/** the discarded cards a Graph read tells (draft and latest revision nodes, by node key). */
export function toCardDiscards(definition: FlowGraphDefinition): Record<string, boolean> {
  const discards: Record<string, boolean> = {}
  for (const node of [...(definition.latestRevision?.nodes ?? []), ...(definition.draft?.nodes ?? [])]) {
    if (typeof node.discarded === 'boolean') discards[node.nodeKey] = node.discarded
  }
  return discards
}

/** The definition an edit starts from: the stored draft, else the latest revision. */
const currentDefinition = ({ draft, latestRevision }: FlowGraphDefinition) => draft ?? latestRevision ?? { nodes: [], edges: [] }

/** The cards and arrows of every Canvas a Graph read tells. */
export function toFlowOutline(definition: FlowGraphDefinition): FlowOutline {
  const { nodes, edges } = currentDefinition(definition)
  return {
    cards: nodes.map((node) => ({ key: node.nodeKey, nodeType: node.nodeType, docType: node.docType, subflowKey: node.subflowKey ?? null })),
    links: edges.map(({ source, target }) => ({ source, target })),
  }
}

function toWholeDefinition(definition: FlowGraphDefinition): FlowWholeDefinition {
  const { nodes, edges } = currentDefinition(definition)
  return {
    version: definition.draft?.draftVersion ?? 0,
    nodes: nodes.map((node) => ({
      key: node.nodeKey, nodeType: node.nodeType, docType: node.docType, paletteItemId: node.paletteItemId, label: node.label,
      assignee: node.assignee, subflowKey: node.subflowKey ?? null, ...(node.discarded ? { discarded: true } : {}),
    })),
    edges: edges.map((edge) => ({ key: edge.edgeId, source: edge.source, target: edge.target })),
  }
}

const toRunInfo = (run: FlowRunAnswer): FlowRunInfo => ({
  ...(run.command ? { command: run.command } : {}),
  runId: run.runId,
  status: run.status,
  openNodeKeys: run.openNodeKeys,
  // the run band's "Stopped · Next card: N waiting".
  pendingPropagationCount: run.pendingPropagationCount ?? 0,
  pendingNodeKeys: run.pendingNodeKeys ?? [],
  // the band's status line and the Canvas lock / running lines.
  mode: run.mode ?? null,
  idleReason: run.idleReason ?? null,
  runningExecutionCount: run.runningExecutionCount ?? 0,
  requestedExecutionCount: run.requestedExecutionCount ?? 0,
  executionLimit: run.executionLimit ?? null,
  ...(run.nodeRuns ? { nodeRuns: run.nodeRuns } : {}),
  // the run's history as the Time Machine confirmation compares it.
  revisionNo: run.revisionNo ?? null,
  lastEventSeq: run.lastEventSeq ?? 0,
  // only what the server said; absent = not told (no [승인]).
  ...(typeof run.viewerCanApprove === 'boolean' ? { viewerCanApprove: run.viewerCanApprove } : {}),
  // (W1): only what the server said; absent = not told (never held).
  ...(typeof run.qaResponding === 'boolean' ? { qaResponding: run.qaResponding } : {}),
  // the run read's Q-answer AIs, only when sent.
  ...(run.qaResponders ? { qaResponders: run.qaResponders } : {}),
})

/**
 * conversations (CH, and the Q / A of the same server collapse group,
 * P0008 §2.5) are not part of the work flow; every Canvas read asks the server to leave them out,
 * so a new conversation never shows up as a memo card.
 */
export const CANVAS_COLLAPSE: readonly string[] = ['conversation']

/** P0008 §3 `graph` + `view` -> the draft the Canvas may edit. */
function draftInfo(canvas: FlowCanvas): FlowGraphDraftInfo | null {
  const state = canvas.ownership.state
  const stored = canvas.graph?.draft ?? null
  const inDraftView = canvas.view?.mode === 'draft'
  const editable = state === 'unassigned' || (state === 'graph' && inDraftView)
  if (!stored && !editable) return null
  return {
    version: stored?.draftVersion ?? 0,
    editable,
    confirmable: stored ? stored.confirmable : state === 'unassigned',
    blockedReason: stored?.blockedReason ?? null,
    baseRevisionNo: stored?.baseRevisionNo ?? null,
  }
}

/** Server Canvas -> FlowGate Graph Model. Node ids are the server node identities. */
export function toFlowGraph(canvas: FlowCanvas): FlowGraph {
  return {
    flowId: canvas.flowId,
    nodes: canvas.nodes.map((node) => ({
      id: node.nodeKey,
      kind: node.kind,
      title: node.title,
      state: node.state,
      // shown type; the definition below keeps the stored one, which a draft save sends back.
      docType: node.displayDocType ?? node.docType,
      x: node.position.x,
      y: node.position.y,
      positionSource: node.position.source,
      movable: node.editable.move,
      structureEditable: node.editable.structure,
      definition: node.graphNode
        ? {
            nodeType: node.graphNode.nodeType,
            docType: node.docType,
            paletteItemId: node.graphNode.paletteItemId,
            label: node.graphNode.label,
            assignee: node.graphNode.assignee,
            rootBound: node.graphNode.rootBound,
          }
        : null,
      document: node.document,
      slot: node.slot,
      nodeRun: node.nodeRun ?? null,
      ...(node.cardDocuments ? { cardDocuments: node.cardDocuments } : {}),
      // the card title state, as sent (absent from an older server).
      ...(node.titleState !== undefined ? { titleState: node.titleState } : {}),
      // the card's display ids, as sent (absent from an older server).
      ...(node.cardRef !== undefined ? { cardRef: node.cardRef } : {}),
      // the card's line, as the server computed it.
      ...(node.line !== undefined ? { line: node.line } : {}),
      ...(node.commands !== undefined ? { commands: node.commands } : {}),
      ...(node.subflow ? { subflow: node.subflow } : {}),
    })),
    edges: canvas.edges.map((edge) => ({
      id: edge.edgeId,
      source: edge.source,
      target: edge.target,
      edgeClass: edge.edgeClass,
      editable: edge.editable,
      ...(edge.lineNo !== undefined ? { lineNo: edge.lineNo } : {}),
      ...(edge.continuesLine !== undefined ? { continuesLine: edge.continuesLine } : {}),
    })),
    ownership: canvas.ownership.state,
    viewport: canvas.viewport,
    draft: draftInfo(canvas),
    viewMode: canvas.view?.mode ?? null,
    latestRevisionNo: canvas.graph?.latestRevisionNo ?? null,
    viewRevisionNo: canvas.view?.revisionNo ?? null,
    projection: canvas.projection || null,
    sequenceRootDocId: canvas.ownership.sequenceRootDocId ?? null,
    hiddenNodeCount: Object.values(canvas.collapsed?.hiddenCounts ?? {}).reduce((sum, count) => sum + (Number(count) || 0), 0),
    // the run block's status (the run lock while the run read is pending or failed).
    // with the revision it runs and its event sequence (the Time Machine confirmation's basis).
    // and the band's facts it sent (toRun keeps only those).
    ...(canvas.run !== undefined ? { run: canvas.run ? toGraphRun(canvas.run) : null } : {}),
    ...(canvas.lines !== undefined ? { lines: canvas.lines } : {}),
    ...(canvas.subflow ? { subflow: canvas.subflow } : {}),
  }
}

function toGraphRun(run: NonNullable<FlowCanvas['run']>): FlowGraphRun {
  const { runId, status, revisionNo, lastEventSeq, ...band } = run
  return { runId, status, revisionNo, ...(lastEventSeq !== undefined ? { lastEventSeq } : {}), ...band }
}

export function toLayoutInput(change: FlowLayoutChange, subflow?: string): FlowCanvasLayoutInput {
  return {
    subflowKey: subflow ?? null,
    positions: change.positions.map((p) => ({ nodeKey: p.nodeId, x: p.x, y: p.y })),
    viewport: change.viewport
      ? {
          x: change.viewport.x, y: change.viewport.y, zoom: change.viewport.zoom,
          ...(change.viewport.width ? { width: change.viewport.width } : {}),
        }
      : null,
  }
}

/** `subflow`: the Canvas the content is of (absent: the main one); null: `content` is the whole definition. */
export function toDraftInput(version: number, content: FlowDraftContent, subflow?: string | null): FlowGraphDraftInput {
  return {
    ...(subflow === null ? {} : { subflowKey: subflow ?? null }),
    draftVersion: version,
    nodes: content.nodes.map((n) => ({
      nodeKey: n.isNew ? null : n.key,
      clientKey: n.isNew ? n.key : null,
      nodeType: n.nodeType,
      docType: n.docType,
      paletteItemId: n.paletteItemId,
      label: n.label,
      assignee: n.assignee ? { ...n.assignee } : null,
      ...(n.discardedFrom ? { discardedFrom: n.discardedFrom } : {}),
      ...(subflow === null ? { subflowKey: n.subflowKey ?? null } : {}),
    })),
    edges: content.edges.map((e) => ({
      edgeId: e.isNew ? null : e.key,
      clientKey: e.isNew ? e.key : null,
      source: e.source,
      target: e.target,
    })),
  }
}

const toIssue = (issue: FlowGraphIssue): FlowDraftIssue => ({
  code: issue.code, structure: issue.structure, nodeIds: issue.nodeKeys, edgeIds: issue.edgeIds, message: issue.message,
})

function asDraftError(error: unknown): unknown {
  const issues = (error as { issues?: FlowGraphIssue[] } | null)?.issues
  if (error && typeof error === 'object' && Array.isArray(issues)) {
    Object.defineProperty(error, 'issues', { value: issues.map(toIssue), configurable: true })
  }
  return error
}

/**
 * `readDocument`: the v0.1 document read (`documentRead` of features/document fits); absent = no supersede
 * link is read, so auto-layout cannot tell a v0.1 root that replaced an older root document.
 * `cardHold`: a card's Hold write; absent = the Canvas holds nothing.
 */
export function createServerFlowGraphSource(
  loaders: FlowCanvasLoaders,
  readDocument?: (docId: string) => Promise<FlowDocumentLink>,
  cardHold?: FlowCardHoldLoaders,
  cardDiscard?: FlowCardDiscardLoaders,
): FlowGraphSource {
  const graphLoaders = loaders.saveFlowGraphDraft && loaders.validateFlowGraphDraft && loaders.confirmFlowGraphRevision
  const runLoaders = loaders.loadFlowRun && loaders.startFlowRun && loaders.stopFlowRun && loaders.resumeFlowRun
  // the card Holds of a Canvas read, read beside it; a failed Graph read leaves them unknown.
  // the discarded cards and the outline of every Canvas come with the same Graph read.
  type CardMarks = { holds: Record<string, boolean>; discards: Record<string, boolean>; outline: FlowOutline }
  const readHolds = (flowId: string): Promise<CardMarks | null> =>
    cardHold && loaders.loadFlowGraph
      ? loaders.loadFlowGraph(flowId).then((definition) => ({
          holds: toCardHolds(definition), discards: toCardDiscards(definition), outline: toFlowOutline(definition),
        }), () => null)
      : Promise.resolve(null)
  // A Canvas read asked while a read of the same Flow and view is still out gets its own answer. `getRequest` hands a GET
  // of the same address still on its way to the next caller, so that answer may predate the change this read is for: a
  // command card run that ends within milliseconds of its start sends its end signal while the read its start signal
  // began is still out (0105). Such a read waits for the earlier one and then reads again.
  const canvasReads = new Map<string, Promise<unknown>>()
  const readCanvas = (flowId: string, view: string, subflow?: string) => {
    const key = `${flowId}\n${view}\n${subflow ?? ''}`
    const earlier = canvasReads.get(key)
    const load = () => (subflow
      ? loaders.loadFlowCanvas(flowId, view, CANVAS_COLLAPSE, subflow)
      : loaders.loadFlowCanvas(flowId, view, CANVAS_COLLAPSE))
    const start = () => Promise.all([load(), readHolds(flowId)])
    const read = earlier ? earlier.then(start, start) : start()
    canvasReads.set(key, read)
    const done = () => {
      if (canvasReads.get(key) === read) canvasReads.delete(key)
    }
    read.then(done, done)
    return read
  }
  return {
    isSample: false,
    // The Flow id is the global v0.1 group id; the project id is not part of the address.
    loadGraph: async (_projectId: string, flowId: string, view?: string, subflow?: string) => {
      const [canvas, marks] = await readCanvas(flowId, view ?? 'latest', subflow)
      const graph = toFlowGraph(canvas)
      return marks ? { ...graph, ...marks } : graph
    },
    saveLayout: async (_projectId: string, flowId: string, change: FlowLayoutChange, subflow?: string): Promise<FlowLayoutSaveResult> => {
      const result = await loaders.saveFlowCanvasLayout(flowId, toLayoutInput(change, subflow))
      return { ignoredNodeIds: result.ignored.map((item) => item.nodeKey) }
    },
    watchChanges: loaders.subscribeFlowCanvasChanges
      ? (projectId, handlers) => loaders.subscribeFlowCanvasChanges!(projectId, handlers)
      : undefined,
    saveDraft: graphLoaders
      ? async (_projectId, flowId, version, content, subflow) => {
          const result = await loaders.saveFlowGraphDraft!(flowId, toDraftInput(version, content, subflow))
          return {
            version: result.draftVersion,
            keyMap: result.keyMap,
            ...(result.cardDocuments ? { cardDocuments: result.cardDocuments } : {}),
          }
        }
      : undefined,
    validateDraft: graphLoaders
      ? async (_projectId, flowId, version) => {
          const result = await loaders.validateFlowGraphDraft!(flowId, version)
          return { confirmable: result.confirmable, issues: result.issues.map(toIssue) }
        }
      : undefined,
    confirmDraft: graphLoaders
      ? async (_projectId, flowId, version, baseRevisionNo) => {
          try {
            return (await loaders.confirmFlowGraphRevision!(flowId, version, baseRevisionNo)).revisionNo
          } catch (error) {
            throw asDraftError(error)
          }
        }
      : undefined,
    ...(graphLoaders && loaders.loadFlowGraph && loaders.moveFlowCards && loaders.removeFlowSubflow ? {
      loadWhole: async (_projectId: string, flowId: string) => toWholeDefinition(await loaders.loadFlowGraph!(flowId)),
      saveWhole: async (_projectId: string, flowId: string, version: number, content: FlowDraftContent) => {
        const { draftVersion, keyMap } = await loaders.saveFlowGraphDraft!(flowId, toDraftInput(version, content, null))
        return { version: draftVersion, keyMap }
      },
      moveCards: async (_projectId: string, flowId: string, version: number, cards: readonly string[], subflow: string | null) => {
        await loaders.moveFlowCards!(flowId, version, cards, subflow)
      },
      removeSubflow: async (_projectId: string, flowId: string, version: number, nodeKey: string) => {
        await loaders.removeFlowSubflow!(flowId, version, nodeKey)
      },
    } : {}),
    // The Graph definition read names the subflow every card is inside of, whichever Canvas is shown.
    findCard: loaders.loadFlowGraph
      ? async (_projectId, flowId, nodeKey) => {
          const { draft, latestRevision } = await loaders.loadFlowGraph!(flowId)
          const card = [...(draft?.nodes ?? []), ...(latestRevision?.nodes ?? [])].find((node) => node.nodeKey === nodeKey)
          return card ? { subflowKey: card.subflowKey ?? null } : null
        }
      : undefined,
    loadRevision: loaders.loadFlowGraph
      ? async (_projectId, flowId) => {
          const latest = (await loaders.loadFlowGraph!(flowId)).latestRevision
          if (!latest) return null
          return {
            revisionNo: latest.revisionNo,
            content: {
              nodes: latest.nodes.map((n) => ({
                key: n.nodeKey, isNew: false, nodeType: n.nodeType, docType: n.docType,
                paletteItemId: n.paletteItemId, label: n.label, assignee: n.assignee,
              })),
              edges: latest.edges.map((e) => ({ key: e.edgeId, isNew: false, source: e.source, target: e.target })),
            },
          }
        }
      : undefined,
    loadRun: runLoaders
      ? async (_projectId, flowId) => {
          const run = await loaders.loadFlowRun!(flowId)
          return run ? toRunInfo(run) : null
        }
      : undefined,
    checkRevisionAdoption: loaders.checkFlowRevisionAdoption
      ? (_projectId, flowId) => loaders.checkFlowRevisionAdoption!(flowId)
      : undefined,
    startRun: runLoaders ? async (_projectId, flowId, mode, commandRequestId, subflow) => toRunInfo(await (
      subflow ? loaders.startFlowRun!(flowId, mode, commandRequestId, subflow)
        : commandRequestId ? loaders.startFlowRun!(flowId, mode, commandRequestId) : loaders.startFlowRun!(flowId, mode))) : undefined,
    ...(loaders.lookupFlowRunCommand ? { lookupCommand: (_projectId: string, flowId: string, cid: string) => loaders.lookupFlowRunCommand!(flowId, cid) } : {}),
    ...(loaders.voidFlowRunCommand ? { voidCommand: (_projectId: string, flowId: string, cid: string) => loaders.voidFlowRunCommand!(flowId, cid) } : {}),
    ...(loaders.reportFlowRunStart ? { reportRunStart: (report: RunStartReport) => loaders.reportFlowRunStart!(report) } : {}),
    stopRun: runLoaders ? async (_projectId, runId) => toRunInfo(await loaders.stopFlowRun!(runId)) : undefined,
    resumeRun: runLoaders ? async (_projectId, runId) => toRunInfo(await loaders.resumeFlowRun!(runId)) : undefined,
    pauseRun: runLoaders && loaders.pauseFlowRun ? async (_projectId, runId) => toRunInfo(await loaders.pauseFlowRun!(runId)) : undefined,
    loadLayoutGraph: async (_projectId: string, flowId: string, view?: string, subflow?: string) =>
      toFlowGraph(await (subflow
        ? loaders.loadFlowCanvas(flowId, view ?? 'latest', undefined, subflow)
        : loaders.loadFlowCanvas(flowId, view ?? 'latest'))),
    readDocumentLink: readDocument ? (_projectId, docId) => readDocument(docId) : undefined,
    writeCardHold: cardHold ? (_projectId, flowId, nodeKey, on) => cardHold.write(flowId, nodeKey, on) : undefined,
    discardCard: cardDiscard ? (_projectId, flowId, nodeKey, on, reason) => cardDiscard.write(flowId, nodeKey, on, reason) : undefined,
    timeMachine:
      runLoaders && loaders.timeMachineFlowRunNode
        ? async (_projectId, runId, nodeKey) => {
            const answer = await loaders.timeMachineFlowRunNode!(runId, nodeKey)
            return { result: { ...answer.timeMachine }, run: toRunInfo(answer.run) }
          }
        : undefined,
    saveNodeTitle: loaders.saveFlowNodeTitle
      ? async (_projectId, flowId, nodeKey, title) => ({ ...(await loaders.saveFlowNodeTitle!(flowId, nodeKey, title)) })
      : undefined,
    deleteDocument: loaders.deleteFlowDocument ? (_projectId, docId) => loaders.deleteFlowDocument!(docId) : undefined,
    setLineMainline: loaders.setFlowLineMainline
      ? (_projectId, flowId, source, target) => loaders.setFlowLineMainline!(flowId, source, target)
      : undefined,
  }
}
