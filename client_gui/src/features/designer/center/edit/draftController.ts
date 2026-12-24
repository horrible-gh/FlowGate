// S3+S4 — Graph draft editing of the open Flows (center/edit):
// one draft editor per Flow whose shown Graph is an editable draft, the Palette drop / connect /
// remove / undo commands, and the draft actions — validate (S3-5) and confirm (S4). the earlier implementation:
// no start-draft / switch-view actions — the Center session picks the shown definition, and a
// Graph Flow's revision is edited as is (its first save creates the draft).
//
// The Center session is the host: it owns the shown Graph, the layout queue and the reads; this
// controller only hands it edited Graphs and asks for reads. A Palette drop arrives as the raw
// drag data; the host's `readDrop` (given by the Shell) says which node it means, so the Canvas
// and the Palette never know each other.
//
// An editor stopped mid-save (tab closed, project changed) keeps its new nodes' shown positions
// and stores them through `keepPositions` once the save answers their keys, Graph gone or not.
//
// nothing about saving is shown. A save the server refuses (`conflict`: saved
// elsewhere first; `error`) is not dropped: the editor keeps the edit, retries it and rebases a version conflict
// onto the stored draft, so the Flow is not read again for it.
// a read shown while such a refused save still waits keeps the cards and edges the person
// placed and the refused save did not store (`carry`): they go onto the read draft and are saved again, so a placed
// card never vanishes. Once only: when that save is refused too, a later read drops them; any stored save allows it
// again. A save that got no answer at all (`save_failed`: it may still be stored) carries nothing.
//
// a stored save's card lines (the documents the server made for a placed card,
// ) go onto the shown Graph at once, so the Inspector's documents tab has them without a read.
//
// (CH contract C): card moves (`recordMove`) share the Flow's undo / redo with
// the structure edits; a stepped move goes back through the host's `placeNodes` (Graph + layout save). A
// Flow whose Graph is no editable draft keeps a moves-only history (an editor without save).
//
// Each Canvas of a Flow has its own undo / redo, kept while another Canvas is shown (`leave`) and gone once the draft was
// changed elsewhere, its tab is closed, or an edit of two Canvases changed what the other ones go back to.
import { SUBFLOW_NODE_TYPE, canvasId, loadCanvasGraph } from '../graph/subflow'
import { pendingKey } from './pendingDraft'
import type { FlowGraph } from '../graph/flowGraph'
import type { FlowDraftCheck, FlowDraftSaveResult, FlowGraphSource } from '../graph/flowGraphSource'
import { checkConnection, type ConnectionCheck } from './connectionRules'
import { planCardRemoval } from './cardRemoval'
import { cutBy, innerFrame, planAfterCut, planAfterRemoval, planFirstPlaced, planInnerConnect, type InnerRules } from './innerConnections'
import { createDraftActions } from './draftActions'
import { EMPTY_DRAFT, editableRevision, draftFromGraph, remapGraph, withCardDocuments, withDraft, type CanvasNodeSpec, type DraftModel, type DraftNode } from './draftModel'
import { PLACEMENT_REFUSALS, createDraftEditor, type DraftEditor, type DraftEditStatus } from './draftEditor'
import { createCanvasHistories, type HistoryStack, type HistoryStacks, type NodeMove, type NodePlacement } from './editHistory'
import { applyCommands, type EditCommand } from './graphEditCommands'
import type { SubflowStep } from './subflowSteps'

export type DraftAction = 'validate' | 'confirm'

/** What the Canvas shows about one Flow's draft editing. */
export interface DraftEditState {
  status: DraftEditStatus
  errorCode: string | null
  canUndo: boolean; canRedo: boolean
  /** The action running now, if any. */
  action: DraftAction | null
  /** The last validation (or refused confirmation) of the draft; cleared by the next edit. */
  check: FlowDraftCheck | null
  /**
   * Outcome of the last action: a confirmed revision, or a refusal code. a placement rule's refusal of a save
   * (and a refused line change) carries the server's words (`message`), told as they are.
   */
  notice: { kind: 'confirmed'; revisionNo: number } | { kind: 'error'; code: string; message?: string } | null
}

export interface DraftHost {
  readonly source: FlowGraphSource
  canWrite?(flowId: string): boolean
  /** An edit of two Canvases is on its way: nothing else changes the draft until the Flow is read again. */
  held?(flowId: string): boolean
  projectId(flowId: string): string | null
  /** The ready Graph of an open Flow, else null. */
  graph(flowId: string): FlowGraph | null
  /** Shows an edited Graph (the Graph stays the session's; its Selection keeps only Nodes it holds). */
  setGraph(flowId: string, graph: FlowGraph): void
  /** Renames the selected node after a save issued its key. */
  renameSelection(flowId: string, keyMap: Readonly<Record<string, string>>): void
  queuePosition(flowId: string, nodeId: string, x: number, y: number): void
  /** puts cards where an undone / redone move has them; whether any card went. */
  placeNodes(flowId: string, placements: readonly NodePlacement[]): boolean
  /** The subflow whose inside the Flow shows now (null / absent: the main Canvas). */
  subflowOf?(flowId: string): string | null
  /**
   * Stores positions of new nodes whose editor was stopped (the tab / project may be gone, another Canvas of the Flow
   * may be shown). `subflow`: the Canvas they are of (null: the main one).
   */
  keepPositions?(projectId: string, flowId: string, positions: ReadonlyArray<{ nodeId: string; x: number; y: number }>, subflow: string | null): void
  /** A stopped editor's save answered keys (the Flow may show another Canvas by now, or be closed). */
  stoppedKeys?(projectId: string, flowId: string, keyMap: Readonly<Record<string, string>>): void
  /** Reads the Flow again once its saves settled (layout and draft). */
  reread(flowId: string): void
  /** a draft save was stored: the lines the server computes may have changed (absent: nothing to refresh). */
  refreshLines?(flowId: string): void
  /** The Flow's draft has nothing waiting or running any more (a deferred read may go now). */
  settled?(flowId: string): void
  /** The definition a Graph Flow shows from now on: 'draft' | 'revision' | null (server default). */
  setView(flowId: string, view: string | null): void
  readDrop?(transfer: Pick<DataTransfer, 'getData'>): CanvasNodeSpec | null
  /** Whether a shown card is discarded. */
  cardDiscarded?(flowId: string, nodeId: string): boolean
  /** Whether the work of a shown card is through or under way: it takes no other arrow in. */
  nodeProtected?(flowId: string, nodeId: string): boolean
  /** A stepped edit of two Canvases: the server makes it, and the opposite entry is recorded when it is done. */
  stepSubflow?(flowId: string, step: SubflowStep, from: HistoryStack): boolean
  delayMs?: number
}

export function createDraftController(host: DraftHost, edits: Record<string, DraftEditState>) {
  const editors = new Map<string, DraftEditor>()
  // the move history of each open Flow with no editable draft.
  const moveOnly = new Map<string, DraftEditor>()
  const historyOf = (flowId: string) => editors.get(flowId) ?? moveOnly.get(flowId)
  // Stopped editors whose save still runs: their Flow and the positions of their `tmp_` nodes.
  const stopped = new Map<DraftEditor, { flowId: string; positions: Map<string, { x: number; y: number }> }>()
  // the editor model of a refused save, waiting for the Flow's next read (`carry`), and the
  // Flows whose carried edits were not stored yet (a second refusal drops them).
  const carried = new Map<string, DraftModel>()
  const carriedOnce = new Set<string>()
  // The Flows whose next read is the one after our own edit of two Canvases: it keeps the undo / redo.
  const ownRead = new Set<string>()
  // The Flows whose next read keeps the undo / redo too when the draft is still as our own edits left it.
  const sameRead = new Set<string>()
  const histories = createCanvasHistories()
  // By canvasId: the last cards inside a subflow whose arrow to the end a person cut.
  const cuts = new Map<string, ReadonlySet<string>>()
  const shownCanvas = (flowId: string) => canvasId(flowId, host.subflowOf?.(flowId))

  function setCut(canvas: string, change: (keys: string[]) => string[]) {
    cuts.set(canvas, new Set(change([...cuts.get(canvas) ?? []])))
  }

  function innerRules(flowId: string, editor: DraftEditor): InnerRules {
    const end = innerFrame(editor.model())?.end
    return {
      cut: cuts.get(shownCanvas(flowId)) ?? new Set(),
      discarded: (key) => host.cardDiscarded?.(flowId, key) === true,
      newKey: () => editor.newKey(),
      closed: !!end && host.nodeProtected?.(flowId, end) === true,
    }
  }

  function stateOf(flowId: string): DraftEditState {
    if (!edits[flowId]) edits[flowId] = { status: 'idle', errorCode: null, canUndo: false, canRedo: false, action: null, check: null, notice: null }
    return edits[flowId]
  }

  const refused = (status: DraftEditStatus) => status === 'conflict' || status === 'error'

  function mirror(flowId: string) {
    const editor = editors.get(flowId)
    const state = stateOf(flowId)
    const before = state.status
    state.status = editor?.status() ?? 'idle'
    state.errorCode = editor?.errorCode() ?? null
    state.canUndo = historyOf(flowId)?.canUndo() ?? false
    state.canRedo = historyOf(flowId)?.canRedo() ?? false
    // a placement rule refused the save — tell it with the server's words (the cards a new card may follow, or
    // "put a join card in") while the refused edit stays on screen; gone once a later save is stored or the edit is undone.
    if (state.status === 'error' && state.errorCode !== null && PLACEMENT_REFUSALS.has(state.errorCode)) {
      const message = editor?.errorMessage?.() ?? null
      state.notice = { kind: 'error', code: state.errorCode, ...(message ? { message } : {}) }
    } else if (state.notice?.kind === 'error' && PLACEMENT_REFUSALS.has(state.notice.code) && state.status !== 'error') {
      state.notice = null
    }
    // Unacknowledged edits stay visible; the editor retries and rebases version conflicts (no read again).
    // a refusal the server answered also keeps the editor model, so a read shown before the
    // retry is stored puts the placed cards back (`carry`). A save with no answer may still be stored.
    if (editor && refused(state.status) && !refused(before) && !carriedOnce.has(flowId) && state.errorCode !== 'save_failed') {
      carried.set(flowId, editor.model())
    }
    if (editor && !editor.busy() && !refused(state.status)) host.settled?.(flowId)
  }

  function show(flowId: string, editor: DraftEditor) {
    const graph = host.graph(flowId)
    if (graph) host.setGraph(flowId, withDraft(graph, editor.model()))
  }

  /**
   * the cards (`tmp_` nodes) and edges a refused save left unsaved, put onto the draft just read
   * and saved again. An edge whose card is gone from the read draft stays out.
   */
  function carry(flowId: string, kept: DraftModel) {
    const editor = editors.get(flowId)
    if (!editor) return
    let applied = false
    const nodes = new Set(editor.model().nodes.map((n) => n.key))
    for (const node of kept.nodes) {
      if (node.isNew && !nodes.has(node.key)) applied = editor.apply({ type: 'add_node', node }) || applied
    }
    const edges = new Set(editor.model().edges.map((e) => e.key))
    for (const edge of kept.edges) {
      if (edge.isNew && !edges.has(edge.key)) applied = editor.apply({ type: 'connect', edge }) || applied
    }
    if (!applied) return
    carriedOnce.add(flowId)
    show(flowId, editor)
  }

  function onKeys(flowId: string, keyMap: Readonly<Record<string, string>>) {
    const graph = host.graph(flowId)
    if (!graph) return
    const renamed = remapGraph(graph, keyMap)
    host.renameSelection(flowId, keyMap) // first: the renamed Graph shown next keeps only the Nodes it holds
    host.setGraph(flowId, renamed)
    // A new node's position is stored once it has its key (a `tmp_` key is unknown to the server).
    for (const key of Object.values(keyMap)) {
      const node = renamed.nodes.find((n) => n.id === key)
      if (node) host.queuePosition(flowId, node.id, node.x, node.y)
    }
  }

  /** the card lines a save answered, on the shown Graph (no read again). */
  function showLines(flowId: string, lines: NonNullable<FlowDraftSaveResult['cardDocuments']>) {
    const graph = host.graph(flowId)
    if (graph) host.setGraph(flowId, withCardDocuments(graph, lines))
  }

  function keepStoppedPositions(pid: string, flowId: string, editor: DraftEditor, keyMap: Readonly<Record<string, string>>, subflow: string | null) {
    host.stoppedKeys?.(pid, flowId, keyMap)
    const positions = stopped.get(editor)?.positions
    const kept = Object.entries(keyMap).flatMap(([tmp, nodeId]) => (positions?.has(tmp) ? [{ nodeId, ...positions.get(tmp)! }] : []))
    if (kept.length) host.keepPositions?.(pid, flowId, kept, subflow)
  }

  function openEditor(flowId: string, pid: string, model: DraftModel, version: number, history?: HistoryStacks): DraftEditor {
    // The Canvas this editor edits, whatever the Flow shows when a save goes out or is answered.
    const subflow = host.subflowOf?.(flowId) ?? null
    const draftKey = () => pendingKey(pid, canvasId(flowId, subflow), 'draft')
    const storageKey = draftKey()
    const editor: DraftEditor = createDraftEditor(model, version, {
      storageKey,
      history,
      recover: async () => {
        const graph = await loadCanvasGraph(host.source, pid, flowId, undefined, subflow)
        const editable = editableRevision(graph) ?? graph
        if (!editable.draft?.editable) throw new Error('Draft is not editable')
        return { model: draftFromGraph(editable), version: editable.draft.version }
      },
      onRecovered: () => {
        histories.drop(flowId)
        show(flowId, editor)
      },
      save: (v, content) => host.canWrite?.(flowId) === false || storageKey !== draftKey()
        ? Promise.reject(Object.assign(new Error('Flow is read only'), { code: 'flow_archived' }))
        : subflow ? host.source.saveDraft!(pid, flowId, v, content, subflow) : host.source.saveDraft!(pid, flowId, v, content),
      onKeys: (keyMap) => {
        const canvas = canvasId(flowId, subflow)
        if (cuts.has(canvas)) setCut(canvas, (keys) => keys.map((key) => keyMap[key] ?? key))
        if (editors.get(flowId) === editor) onKeys(flowId, keyMap)
        else keepStoppedPositions(pid, flowId, editor, keyMap, subflow)
      },
      onSaved: (result) => {
        carried.delete(flowId)
        carriedOnce.delete(flowId)
        histories.stored(flowId, result.version)
        if (editors.get(flowId) === editor) {
          if (result.cardDocuments) showLines(flowId, result.cardDocuments)
          host.refreshLines?.(flowId)
        }
      },
      discarded: (key) => host.cardDiscarded?.(flowId, key) === true,
      onMove: (placements) => editors.get(flowId) === editor && host.placeNodes(flowId, placements),
      onSubflow: (step, from) => editors.get(flowId) === editor && host.stepSubflow?.(flowId, step, from) === true,
      onChange: () => {
        if (editors.get(flowId) === editor) mirror(flowId)
        else if (!editor.busy() && stopped.delete(editor)) host.settled?.(flowId)
      },
      delayMs: host.delayMs,
    })
    return editor
  }

  function keepMoves(flowId: string) {
    const kept = moveOnly.get(flowId)
    if (kept) return kept.reset(EMPTY_DRAFT, 0)
    const history: DraftEditor = createDraftEditor(EMPTY_DRAFT, 0, {
      onKeys: () => {},
      onChange: () => moveOnly.get(flowId) === history && mirror(flowId),
      onMove: (placements) => moveOnly.get(flowId) === history && host.placeNodes(flowId, placements),
    })
    moveOnly.set(flowId, history)
  }

  /** Stops editing the Flow: what waits is sent, new nodes keep the positions shown now. */
  function stop(flowId: string) {
    const editor = editors.get(flowId)
    if (!editor) return
    editors.delete(flowId)
    const shown = new Map((host.graph(flowId)?.nodes ?? []).map((node) => [node.id, node] as const))
    const positions = new Map(editor.model().nodes.filter((n) => n.isNew)
      .map((n) => [n.key, { x: shown.get(n.key)?.x ?? n.x, y: shown.get(n.key)?.y ?? n.y }] as const))
    stopped.set(editor, { flowId, positions })
    editor.dispose()
    if (!editor.busy()) stopped.delete(editor)
  }

  // A save of the Flow waits or runs, also one of a stopped editor (a read now could be older).
  const busy = (flowId: string) =>
    !!editors.get(flowId)?.busy() || [...stopped].some(([editor, entry]) => entry.flowId === flowId && editor.busy())

  /** A Graph read was shown: (re)start the Flow's editor from it, or drop it. */
  function graphLoaded(flowId: string, graph: FlowGraph) {
    const pid = host.projectId(flowId)
    const editable = graph.draft?.editable === true && !!host.source.saveDraft && pid !== null
    const existing = editors.get(flowId)
    const kept = carried.get(flowId)
    carried.delete(flowId)
    const own = ownRead.delete(flowId)
    const again = sameRead.delete(flowId)
    if (!editable) {
      stop(flowId)
      histories.drop(flowId)
      keepMoves(flowId)
      mirror(flowId)
      return
    }
    moveOnly.delete(flowId)
    const model = draftFromGraph(graph)
    const version = graph.draft!.version
    // The save sent on leaving another Canvas still runs: the read after it tells whether the draft is as we left it.
    const waiting = !existing && busy(flowId)
    if (own) histories.stored(flowId, version)
    const same = waiting || histories.unchanged(flowId, version)
    if (existing) existing.reset(model, version, own || (again && same))
    else {
      const history = histories.take(flowId, shownCanvas(flowId))
      editors.set(flowId, openEditor(flowId, pid, model, version, history))
      if (history) sameRead.add(flowId)
    }
    const opened = editors.get(flowId)
    if (opened?.busy()) {
      const positions = new Map(opened.model().nodes.map(node => [node.key, node]))
      const shown = withDraft(graph, opened.model())
      host.setGraph(flowId, { ...shown, nodes: shown.nodes.map(node => {
        const saved = positions.get(node.id)
        return saved ? { ...node, x: saved.x, y: saved.y } : node
      }) })
      for (const node of opened.model().nodes) if (!node.isNew) host.queuePosition(flowId, node.key, node.x, node.y)
    }
    if (kept) carry(flowId, kept)
    mirror(flowId)
  }

  const closedNow = (flowId: string) => host.canWrite?.(flowId) === false || host.held?.(flowId) === true

  function run(flowId: string, command: EditCommand, undoable = true): boolean {
    if (closedNow(flowId)) return false
    const editor = editors.get(flowId)
    if (!editor || !editor.apply(command, undoable)) return false
    const state = stateOf(flowId)
    state.check = null
    state.notice = null
    show(flowId, editor)
    mirror(flowId)
    return true
  }

  /** several commands as one edit (one undo entry). */
  function runAll(flowId: string, commands: readonly EditCommand[]): boolean {
    if (closedNow(flowId)) return false
    const editor = editors.get(flowId)
    if (!editor || !editor.applyAll(commands)) return false
    const state = stateOf(flowId)
    state.check = null
    state.notice = null
    show(flowId, editor)
    mirror(flowId)
    return true
  }

  /** removes the draft's cards among `nodeIds`, a `discarded` one joined over (one undo entry); the keys removed. */
  function removeNodes(flowId: string, nodeIds: readonly string[], discarded: (nodeId: string) => boolean = () => false): readonly string[] {
    const editor = editors.get(flowId)
    if (!editor) return []
    const { commands, removed } = planCardRemoval(editor.model(), nodeIds, discarded, () => editor.newKey())
    const edited = applyCommands(editor.model(), commands)
    const last = edited ? planAfterRemoval(editor.model(), edited, innerRules(flowId, editor)) : []
    return removed.length && runAll(flowId, [...commands, ...last]) ? removed : []
  }

  /**
   * copied cards as new `tmp_` cards with the arrows between them (one undo entry). `nodes` carry the key they
   * were copied from; the answer maps it to the new key, or null when nothing was placed.
   */
  function paste(
    flowId: string,
    nodes: ReadonlyArray<{ readonly from: string; readonly node: Omit<DraftNode, 'key' | 'isNew'> }>,
    edges: ReadonlyArray<{ readonly source: string; readonly target: string }>,
  ): Record<string, string> | null {
    const editor = editors.get(flowId)
    if (!editor || !nodes.length) return null
    const keys: Record<string, string> = {}
    const placed: DraftNode[] = nodes.map(({ from, node }) => {
      keys[from] = editor.newKey()
      return { ...node, key: keys[from], isNew: true }
    })
    const links = edges.filter((edge) => keys[edge.source] && keys[edge.target] && edge.source !== edge.target)
      .map((edge) => ({ key: editor.newKey(), isNew: true, source: keys[edge.source], target: keys[edge.target] }))
    return runAll(flowId, [
      ...placed.map((node): EditCommand => ({ type: 'add_node', node })),
      ...links.map((edge): EditCommand => ({ type: 'connect', edge })),
      ...planFirstPlaced(editor.model(), placed, links, innerRules(flowId, editor)),
    ]) ? keys : null
  }

  function addNode(flowId: string, spec: CanvasNodeSpec, x: number, y: number, undoable = true): boolean {
    const editor = editors.get(flowId)
    if (!editor || !Number.isFinite(x) || !Number.isFinite(y)) return false
    const node: DraftNode = { ...spec, key: editor.newKey(), isNew: true, assignee: null, x, y }
    const first = planFirstPlaced(editor.model(), [node], [], innerRules(flowId, editor))
    return first.length ? runAll(flowId, [{ type: 'add_node', node }, ...first]) : run(flowId, { type: 'add_node', node }, undoable)
  }

  function drop(flowId: string, transfer: Pick<DataTransfer, 'getData'>, x: number, y: number): boolean {
    const spec = editors.has(flowId) && host.readDrop ? host.readDrop(transfer) : null
    if (spec?.nodeType !== SUBFLOW_NODE_TYPE) return !!spec && addNode(flowId, spec, x, y)
    // A subflow goes on the main Canvas only (one level). Its save makes the inside, which only its own removal takes
    // away, so placing it is not offered to undo.
    return !host.subflowOf?.(flowId) && addNode(flowId, spec, x, y, false)
  }

  function check(flowId: string, source: string, target: string): ConnectionCheck {
    const editor = editors.get(flowId)
    if (!editor) return { ok: false, reason: 'not_editable' }
    const checked = checkConnection(editor.model(), source, target)
    // The arrow to an end whose work is through stays, so the card it comes from goes on to nothing else.
    const end = innerFrame(editor.model())?.end
    const held = checked.ok && !!end && editor.model().edges.some((edge) => edge.source === source && edge.target === end)
      && host.nodeProtected?.(flowId, end) === true
    return held ? { ok: false, reason: 'protected' } : checked
  }

  function connect(flowId: string, source: string, target: string): boolean {
    const editor = editors.get(flowId)
    if (!editor || !check(flowId, source, target).ok) return false
    if (!runAll(flowId, planInnerConnect(editor.model(), source, target, innerRules(flowId, editor)))) return false
    const canvas = shownCanvas(flowId)
    if (cuts.has(canvas)) setCut(canvas, (keys) => keys.filter((key) => key !== source))
    return true
  }

  function removeEdge(flowId: string, edgeId: string): boolean {
    const editor = editors.get(flowId)
    if (!editor) return false
    const cut = cutBy(editor.model(), edgeId)
    if (!runAll(flowId, [{ type: 'disconnect', key: edgeId }, ...planAfterCut(editor.model(), edgeId, innerRules(flowId, editor))])) return false
    if (cut) setCut(shownCanvas(flowId), (keys) => [...keys, cut])
    return true
  }

  function stepHistory(flowId: string, move: 'undo' | 'redo'): boolean {
    const editor = historyOf(flowId)
    if (!editor || host.held?.(flowId) || !editor[move]()) return false // undo / redo of the structure edits and moves
    stateOf(flowId).check = null
    if (editors.get(flowId) === editor) show(flowId, editor)
    mirror(flowId)
    return true
  }

  /**
   * takes the draft's self edges (a card connected to itself) out, saved and not offered to undo.
   * Such an edge is always a `cycle` validation error and is never drawn (vueFlowMapping), so a draft stored with one
   * — before the connection pre-check refused it — could not be confirmed, and no run of its Flow started, while the
   * Canvas showed nothing to remove. Whether any edge was taken out.
   */
  function dropSelfEdges(flowId: string): boolean {
    const loops = editors.get(flowId)?.model().edges.filter((edge) => edge.source === edge.target) ?? []
    let dropped = false
    for (const edge of loops) dropped = run(flowId, { type: 'disconnect', key: edge.key }, false) || dropped
    return dropped
  }

  // The validate / confirm actions (draftActions.ts, moved there as they were).
  const { validate, confirm } = createDraftActions({
    host, stateOf, editor: (flowId) => editors.get(flowId), stop, tidy: dropSelfEdges,
  })

  function end(flowId: string) {
    stop(flowId)
    sameRead.delete(flowId)
    moveOnly.delete(flowId)
    carried.delete(flowId)
    carriedOnce.delete(flowId)
    delete edits[flowId]
  }

  /** Another Canvas of the Flow is opened: send what waits, keep the undo / redo of this one for when it is shown again. */
  function leave(flowId: string) {
    const editor = editors.get(flowId)
    if (editor) histories.keep(flowId, shownCanvas(flowId), editor.history())
    end(flowId)
  }

  /** A tab closed / the project changed: send what waits, forget the Flow. */
  function close(flowId: string) {
    end(flowId)
    ownRead.delete(flowId)
    histories.forget(flowId)
  }

  return {
    graphLoaded,
    busy,
    drop,
    check,
    connect,
    removeNode: (flowId: string, nodeId: string) => removeNodes(flowId, [nodeId]).length === 1,
    removeNodes,
    paste,
    removeEdge,
    /** Whether the Flow's edits are stored now (sent first); false when it has no draft or its save was refused. */
    settled: (flowId: string) => editors.get(flowId)?.settled() ?? Promise.resolve(false),
    /** An edit of two Canvases was made by the server: one undo entry, and the read after it keeps the history. */
    recordSubflow(flowId: string, step: SubflowStep, onto: 'new' | HistoryStack, renamed: Readonly<Record<string, string>> = {}) {
      const editor = editors.get(flowId)
      if (!editor) return
      editor.renameKeys(renamed)
      editor.recordSubflow(step, onto)
      histories.drop(flowId) // what the other Canvases go back to is not there any more
      ownRead.add(flowId)
    },
    /** An edit of two Canvases ended, made or not: the read after it keeps the history unless the draft was changed. */
    keepHistory: (flowId: string) => { sameRead.add(flowId) },
    /** The Flow's editor has something saved or being saved (Run confirms it first). */
    drawn: (flowId: string) => !!editors.get(flowId) && (editors.get(flowId)!.version() > 0 || editors.get(flowId)!.busy()),
    undo: (flowId: string) => stepHistory(flowId, 'undo'), redo: (flowId: string) => stepHistory(flowId, 'redo'),
    /** cards were moved by one action (one undo entry) / were put somewhere (no entry). */
    recordMove: (flowId: string, moves: readonly NodeMove[]) => historyOf(flowId)?.record(moves) ?? false,
    placed: (flowId: string, placements: readonly NodePlacement[]) => editors.get(flowId)?.place(placements),
    validate,
    confirm,
    /**
     * Save the current candidate without confirming or altering its structure. a refused save rejects with the
     * save's refusal (its code, status, params and words), so ▶ tells it as a run refusal instead of ending silently.
     * A draft refused before is sent again first (`settled`); only the answer of that retry decides.
     */
    async saveBeforeRunCheck(flowId: string): Promise<boolean> {
      const editor = editors.get(flowId)
      if (!editor) return false
      if (await editor.settled()) return true
      const cause = editor.errorCause?.() as { code?: unknown } | null | undefined
      if (cause && typeof cause === 'object' && typeof cause.code === 'string' && cause.code) throw cause
      throw Object.assign(new Error(editor.errorMessage?.() ?? ''), { code: editor.errorCode() ?? 'save_failed' })
    },
    /** Reads the Flow again (after a refused save: the stored draft replaces the local edits). */
    reload: (flowId: string) => host.reread(flowId),
    leave,
    close,
    closeAll() {
      for (const flowId of new Set([...editors.keys(), ...Object.keys(edits)])) close(flowId)
    },
  }
}

export type DraftController = ReturnType<typeof createDraftController>
