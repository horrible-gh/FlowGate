/**
 * F116-5 Canvas line bands (F116-1 requirement 3.5 refusals, 3.6, 3.8; completion criteria 3, 5, 6, 7):
 *
 * - the Canvas read's line fields (card `line` / `join_card_needed`, arrow `line_no` / `continues_line`, top-level `lines`
 *   with the F116-5 branch names, the run's `unmerged_lines` / `has_unmerged_lines`) reach the Graph model;
 * - each card on a line shows its line's color band and name, and the branch only when the Flow has a git branch; the
 *   arrows carrying a line are drawn in its color; a join card has its own shape; a plain card fed by two lines is told
 *   to become a join card;
 * - the arrow menu offers "continue the original line" on a branch arrow only, and the session tells the server and
 *   reads the Flow again (the bands redrawn at once);
 * - (rework r1) a line refresh started by a stored draft save whose answer comes back after a later save's refresh, or
 *   after a line change made here, is dropped: older lines and mainlines never cover the latest Graph;
 * - a placement rule's refusal of a save is told in the server's words (the cards a new card may follow) and is not
 *   retried; the join card is placed from the Canvas menu as node type `join`;
 * - a completed run with unmerged lines says so on the Canvas and merges a line with the existing branch merge.
 */
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import { toVueFlowEdges, toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { continueLineChoice, isJoinNode, lineBand, lineColor, withLines } from '@/features/designer/center/canvas/lineBands'
import FlowLineBand from '@/features/designer/center/canvas/FlowLineBand.vue'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import DraftActionNotice from '@/features/designer/center/edit/DraftActionNotice.vue'
import UnmergedLinesNotice from '@/features/designer/center/UnmergedLinesNotice.vue'
import { PLACEMENT_REFUSALS, createDraftEditor } from '@/features/designer/center/edit/draftEditor'
import { withDraft, type DraftModel } from '@/features/designer/center/edit/draftModel'
import { canvasMenu } from '@/features/designer/contextMenu/canvasMenu'
import { DEFAULT_PALETTE_ITEMS, JOIN_PALETTE_ITEM, paletteItemDefinition, paletteNodeSpec, placedPaletteDefinition } from '@/features/designer/palette/paletteCatalog'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'

registerAppMessages(i18n)

const FLOW_BRANCH = 'flowgate_v02test_0116'

/** A Canvas read of A -> B -> J, A -> C -> J (J a join card), A -> D, and X a plain card fed by B and D (an old Flow). */
function rawCanvas(options: { git?: boolean; run?: Record<string, unknown> | null } = {}) {
  const git = options.git !== false
  const node = (key: string, line: Record<string, unknown> | null, extra: Record<string, unknown> = {}) => ({
    node_key: key, kind: 'task', doc_type: 'T', title: key, position: { x: 0, y: 0, source: 'auto' },
    editable: { move: true, structure: true },
    graph_node: { node_type: 'document', label: key, palette_item_id: 'task' },
    line, join_card_needed: false, ...extra,
  })
  return {
    flow_id: 'f1', project_id: 'p1', ownership: { state: 'graph' }, projection: 'graph',
    nodes: [
      node('A', { line_no: 1, suffix: null, head: true, pinned: true }),
      node('B', { line_no: 1, suffix: null, head: false, pinned: false }),
      node('C', { line_no: 2, suffix: '_02', head: true, pinned: true }),
      node('D', { line_no: 3, suffix: '_03', head: true, pinned: false }),
      node('J', { line_no: 1, suffix: null, head: false, pinned: false }, {
        kind: 'join', doc_type: null, graph_node: { node_type: 'join', label: '합류', palette_item_id: 'join' },
      }),
      node('X', { line_no: 1, suffix: null, head: false, pinned: false }, { join_card_needed: true }),
      node('Y', null),
    ],
    edges: [
      { edge_id: 'e1', edge_class: 'execution', source: 'A', target: 'B', line_no: 1, continues_line: true, editable: true },
      { edge_id: 'e2', edge_class: 'execution', source: 'A', target: 'C', line_no: 2, continues_line: false, editable: true },
      { edge_id: 'e3', edge_class: 'execution', source: 'A', target: 'D', line_no: 3, continues_line: false, editable: true },
      { edge_id: 'e4', edge_class: 'execution', source: 'B', target: 'J', line_no: 1, continues_line: true, editable: true },
      { edge_id: 'e5', edge_class: 'execution', source: 'C', target: 'J', line_no: 2, continues_line: false, editable: true },
      { edge_id: 'e6', edge_class: 'execution', source: 'D', target: 'X', line_no: 3, continues_line: false, editable: true },
      { edge_id: 'e7', edge_class: 'execution', source: 'B', target: 'X', line_no: 1, continues_line: true, editable: true },
    ],
    external_relations: [], identity: {}, collapsed: {},
    view: { mode: 'draft', revision_no: null, draft_version: 3 },
    graph: { draft: { draft_version: 3, confirmable: true }, latest_revision_no: 1 },
    run: options.run === undefined ? null : options.run,
    lines: {
      flow_branch: git ? FLOW_BRANCH : null,
      lines: [
        { line_no: 1, suffix: null, head_node_key: 'A', pinned: true, edge_ids: ['e1', 'e4', 'e7'], branch: git ? FLOW_BRANCH : null },
        { line_no: 2, suffix: '_02', head_node_key: 'C', pinned: true, edge_ids: ['e2', 'e5'], branch: git ? `${FLOW_BRANCH}_02` : null },
        { line_no: 3, suffix: '_03', head_node_key: 'D', pinned: false, edge_ids: ['e3', 'e6'], branch: git ? `${FLOW_BRANCH}_03` : null },
      ],
      mainlines: [],
      violations: [{ node_key: 'X', lines: [1, 3], edge_ids: ['e6', 'e7'] }],
    },
  }
}

const graphOf = (options?: Parameters<typeof rawCanvas>[0]): FlowGraph => toFlowGraph(toFlowCanvas(rawCanvas(options)))

describe('the Canvas read carries the lines into the Graph model', () => {
  it('reads card lines, join marks, arrow lines and the branch names', () => {
    const canvas = toFlowCanvas(rawCanvas())
    expect(canvas.nodes.find((n) => n.nodeKey === 'C')?.line).toEqual({ lineNo: 2, suffix: '_02', head: true, pinned: true })
    expect(canvas.nodes.find((n) => n.nodeKey === 'Y')?.line).toBeNull()
    expect(canvas.nodes.find((n) => n.nodeKey === 'X')?.joinCardNeeded).toBe(true)
    expect(canvas.edges.find((e) => e.edgeId === 'e2')).toMatchObject({ lineNo: 2, continuesLine: false })
    expect(canvas.lines?.flowBranch).toBe(FLOW_BRANCH)
    expect(canvas.lines?.lines.map((l) => [l.lineNo, l.branch])).toEqual([[1, FLOW_BRANCH], [2, `${FLOW_BRANCH}_02`], [3, `${FLOW_BRANCH}_03`]])
    expect(canvas.lines?.violations).toEqual([{ nodeKey: 'X', lines: [1, 3] }])
  })

  it('keeps an older answer without line fields free of them', () => {
    const raw = rawCanvas() as Record<string, any>
    delete raw.lines
    for (const n of raw.nodes) { delete n.line; delete n.join_card_needed }
    for (const e of raw.edges) { delete e.line_no; delete e.continues_line }
    const graph = toFlowGraph(toFlowCanvas(raw))
    expect(graph).not.toHaveProperty('lines')
    expect(graph.nodes[0]).not.toHaveProperty('line')
    expect(graph.edges[0]).not.toHaveProperty('lineNo')
    expect(toVueFlowNodes(graph, null)[0].data).not.toHaveProperty('line')
    expect(toVueFlowEdges(graph)[0].data).not.toHaveProperty('lineColor')
  })

  it('reads the unmerged lines of the run', () => {
    const graph = graphOf({ run: {
      run_id: 'r1', status: 'idle', revision_no: 1, has_unmerged_lines: true,
      unmerged_lines: [{ line_no: 3, suffix: '_03', branch: `${FLOW_BRANCH}_03`, head: 'abc123', worktree: false }, { line_no: 4 }],
    } })
    expect(graph.run?.hasUnmergedLines).toBe(true)
    expect(graph.run?.unmergedLines).toEqual([{ lineNo: 3, suffix: '_03', branch: `${FLOW_BRANCH}_03`, head: 'abc123', worktree: false }])
  })
})

describe('line bands, arrows and the join card on the Canvas', () => {
  it('gives every card on a line its band with name, color and (git) branch', () => {
    const nodes = toVueFlowNodes(graphOf(), null)
    const of = (id: string) => nodes.find((n) => n.id === id)!.data
    expect(of('A').line).toEqual({ lineNo: 1, suffix: null, branch: FLOW_BRANCH, color: lineColor(1), head: true, pinned: true })
    expect(of('C').line).toMatchObject({ lineNo: 2, suffix: '_02', branch: `${FLOW_BRANCH}_02`, color: lineColor(2) })
    expect(of('D').line?.color).toBe(lineColor(3))
    expect(of('Y').line).toBeUndefined()
    expect(of('J').join).toBe(true)
    expect(of('X').joinCardNeeded).toBe(true)
    expect(of('A').join).toBeUndefined()
    expect(new Set([lineColor(1), lineColor(2), lineColor(3)]).size).toBe(3)
  })

  it('shows the same bands and join card without git, only with no branch name', () => {
    const graph = graphOf({ git: false })
    const nodes = toVueFlowNodes(graph, null)
    const of = (id: string) => nodes.find((n) => n.id === id)!.data
    expect(of('C').line).toMatchObject({ lineNo: 2, suffix: '_02', branch: null, color: lineColor(2) })
    expect(of('J').join).toBe(true)
    expect(lineBand(graph, graph.nodes.find((n) => n.id === 'A')!)?.branch).toBeNull()
  })

  it('draws each arrow in the color of the line it carries', () => {
    const edges = toVueFlowEdges(graphOf())
    const color = (id: string) => (edges.find((e) => e.id === id)!.data as { lineColor?: string }).lineColor
    expect(color('e1')).toBe(lineColor(1))
    expect(color('e2')).toBe(lineColor(2))
    expect(color('e5')).toBe(lineColor(2))
    expect(color('e6')).toBe(lineColor(3))
  })

  it('renders the band above the card with its branch, and the join card note', () => {
    const band = lineBand(graphOf(), { line: { lineNo: 2, suffix: '_02', head: true, pinned: true } })
    const wrapper = mount(FlowLineBand, { props: { line: band, joinCardNeeded: true }, global: { plugins: [i18n] } })
    const el = wrapper.get('[data-test="designer-canvas-line-band"]')
    expect(el.attributes('data-line-no')).toBe('2')
    expect(wrapper.get('[data-test="designer-canvas-line-name"]').text()).toBe(i18n.global.t('gui.designer.lines.name', { n: 2 }))
    expect(el.text()).toContain('_02')
    expect(wrapper.get('[data-test="designer-canvas-line-branch"]').text()).toBe(`${FLOW_BRANCH}_02`)
    expect(wrapper.get('[data-test="designer-canvas-join-needed"]').text()).toBe(i18n.global.t('gui.designer.lines.join_needed'))
    const plain = mount(FlowLineBand, { props: { line: { ...band!, branch: null } }, global: { plugins: [i18n] } })
    expect(plain.find('[data-test="designer-canvas-line-branch"]').exists()).toBe(false)
    expect(plain.find('[data-test="designer-canvas-join-needed"]').exists()).toBe(false)
  })

  it('draws a join card with its own shape and name, and a band edge on a card on a line', () => {
    const nodes = toVueFlowNodes(graphOf(), null)
    const card = (id: string) => mount(FlowNodeCard, {
      props: { id, data: nodes.find((n) => n.id === id)!.data },
      global: { plugins: [i18n], stubs: { Handle: true } },
    })
    const join = card('J').get('[data-test="designer-canvas-node"]')
    expect(join.classes()).toContain('is-join')
    expect(join.attributes('data-kind')).toBe('join')
    expect(card('J').get('[data-test="designer-canvas-node-kind"]').text()).toBe(i18n.global.t('gui.designer.lines.join_card'))
    const task = card('C').get('[data-test="designer-canvas-node"]')
    expect(task.classes()).toEqual(expect.arrayContaining(['has-line']))
    expect(task.classes()).not.toContain('is-join')
    expect(task.attributes('data-line-no')).toBe('2')
    expect(card('X').get('[data-test="designer-canvas-node"]').classes()).toContain('needs-join')
    expect(isJoinNode({ kind: 'task', definition: { nodeType: 'join', docType: null, paletteItemId: 'join', label: '', assignee: null } })).toBe(true)
  })
})

describe('the arrow menu: continue the original line', () => {
  it('offers it on branch arrows only, and marks the arrow already continuing', () => {
    const graph = graphOf()
    expect(continueLineChoice(graph, 'e1')).toEqual({ source: 'A', target: 'B', current: true, unsaved: false })
    expect(continueLineChoice(graph, 'e2')).toEqual({ source: 'A', target: 'C', current: false, unsaved: false })
    // B has two arrows out (B -> J, B -> X): a branch arrow too; C has one (C -> J): none.
    expect(continueLineChoice(graph, 'e4')).toEqual({ source: 'B', target: 'J', current: true, unsaved: false })
    expect(continueLineChoice(graph, 'e5')).toBeNull()
  })

  it('follows a chosen continuing arrow, not the line numbers', () => {
    const graph = { ...graphOf(), lines: { ...graphOf().lines!, mainlines: [{ source: 'A', target: 'D' }] } }
    expect(continueLineChoice(graph, 'e3')?.current).toBe(true)
    expect(continueLineChoice(graph, 'e1')?.current).toBe(false)
  })

  it('offers nothing without lines and is disabled on a current or unsaved arrow', () => {
    const graph = graphOf()
    expect(continueLineChoice({ ...graph, lines: undefined }, 'e2')).toBeNull()
    const unsaved = { ...graph, edges: [...graph.edges, { id: 'tmp_9', source: 'A', target: 'Y', edgeClass: 'execution', editable: true }] }
    expect(continueLineChoice(unsaved, 'tmp_9')?.unsaved).toBe(true)
    const menu = (continueLine: 'available' | 'current' | 'unsaved' | null, lineEditable = true) => canvasMenu({
      target: { kind: 'edge', flowId: 'f1', edgeId: 'e2' },
      available: { editable: true, progressed: false, continueLine, lineEditable },
      connected: ['edge.disconnect', 'edge.continueLine'],
    })
    const item = (m: ReturnType<typeof menu>) => m.items.find((i) => i.kind === 'action' && i.command === 'edge.continueLine') as { disabled?: boolean } | undefined
    expect(item(menu('available'))?.disabled).toBe(false)
    expect(menu('available').request('edge.continueLine')?.command).toBe('edge.continueLine')
    expect(item(menu('current'))?.disabled).toBe(true)
    expect(item(menu('unsaved'))?.disabled).toBe(true)
    expect(item(menu('available', false))?.disabled).toBe(true)
    expect(item(menu(null))).toBeUndefined()
    expect(menu(null).items.map((i) => i.kind === 'action' ? i.command : i.kind)).toEqual(['edge.disconnect'])
  })

  it('takes a newer read\'s lines onto the shown Graph only', () => {
    const shown = graphOf()
    const read = graphOf()
    const renumbered: FlowGraph = {
      ...read,
      nodes: read.nodes.map((n) => (n.id === 'D' ? { ...n, line: { lineNo: 2, suffix: '_02', head: true, pinned: false }, x: 999 } : n)),
      edges: read.edges.map((e) => (e.id === 'e3' ? { ...e, lineNo: 2 } : e)),
    }
    const next = withLines({ ...shown, nodes: shown.nodes.map((n) => (n.id === 'D' ? { ...n, x: 5 } : n)) }, renumbered)
    const d = next.nodes.find((n) => n.id === 'D')!
    expect(d.line?.lineNo).toBe(2)
    expect(d.x).toBe(5)
    expect(next.edges.find((e) => e.id === 'e3')?.lineNo).toBe(2)
  })

  it('keeps the shown lines on a local edit of the draft', () => {
    const graph = graphOf()
    const model: DraftModel = {
      nodes: graph.nodes.filter((n) => n.definition).map((n) => ({
        key: n.id, isNew: false, nodeType: n.definition!.nodeType, docType: n.definition!.docType,
        paletteItemId: n.definition!.paletteItemId, label: n.definition!.label, assignee: null, kind: n.kind, x: n.x, y: n.y,
      })),
      edges: graph.edges.map((e) => ({ key: e.id, isNew: false, source: e.source, target: e.target })),
    } as unknown as DraftModel
    const shown = withDraft(graph, model)
    expect(shown.nodes.find((n) => n.id === 'C')?.line?.lineNo).toBe(2)
    expect(shown.nodes.find((n) => n.id === 'X')?.joinCardNeeded).toBe(true)
    expect(shown.edges.find((e) => e.id === 'e2')?.lineNo).toBe(2)
  })
})

describe('placement refusals and the join card placement', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('keeps a refused attach on screen with the server words and does not retry it', async () => {
    const saves: Array<(e: unknown) => void> = []
    const card = (key: string) => ({ key, isNew: false, nodeType: 'document', docType: 'T', paletteItemId: 'task', label: key, assignee: null, kind: 'task', x: 0, y: 0 })
    const editor = createDraftEditor({ nodes: [card('gn_2'), card('gn_7')], edges: [] }, 1, {
      save: () => new Promise((_resolve, reject) => saves.push(reject)),
      onKeys: () => {},
      onChange: () => {},
      delayMs: 10,
    })
    expect(editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_2', target: 'gn_7' } })).toBe(true)
    await vi.advanceTimersByTimeAsync(10)
    expect(saves).toHaveLength(1)
    const words = '이 카드는 다음 카드가 이미 실행돼서 붙일 수 없습니다. 붙일 수 있는 카드: #3, #6'
    saves[0](Object.assign(new Error(words), { code: 'graph_anchor_closed' }))
    await vi.advanceTimersByTimeAsync(60000)
    expect(editor.status()).toBe('error')
    expect(editor.errorCode()).toBe('graph_anchor_closed')
    expect(editor.errorMessage?.()).toBe(words)
    expect(saves).toHaveLength(1)                                   // never sent again by itself
    expect(PLACEMENT_REFUSALS.has('graph_join_card_required')).toBe(true)
  })

  it('tells the refusal in the server words, with the cards one may attach to', () => {
    const message = '이 카드는 다음 카드가 이미 실행돼서 붙일 수 없습니다. 붙일 수 있는 카드: #3, #6'
    const wrapper = mount(DraftActionNotice, {
      props: { notice: { kind: 'error', code: 'graph_anchor_closed', message } },
      global: { plugins: [i18n] },
    })
    expect(wrapper.get('[data-test="designer-draft-notice"]').text()).toBe(message)
    const plain = mount(DraftActionNotice, { props: { notice: { kind: 'error', code: 'x_failed' } }, global: { plugins: [i18n] } })
    expect(plain.text()).toContain('x_failed')
  })

  it('places the join card from the Canvas menu as a join node', () => {
    const t = (key: string) => i18n.global.t(key)
    const definition = placedPaletteDefinition(paletteItemDefinition(JOIN_PALETTE_ITEM, 'Join'), t)
    expect(definition.label).toBe(t('gui.designer.lines.join_card'))
    expect(paletteNodeSpec(definition)).toEqual({ nodeType: 'join', docType: null, paletteItemId: 'join', label: definition.label, kind: 'join' })
    const menu = canvasMenu({
      target: { kind: 'canvas', flowId: 'f1', screen: { x: 0, y: 0 }, canvas: { x: 10, y: 20 } },
      available: { editable: true, hasSaveTarget: true, canSelectAll: true, graphReady: true },
      connected: ['canvas.addCard'],
      definitions: [definition],
    })
    const add = menu.items.find((i) => i.kind === 'submenu') as { children: Array<{ key: string }> }
    expect(add.children.map((c) => c.key)).toEqual(['canvas.addCard:join'])
    expect(menu.request('canvas.addCard:join')?.definition?.itemId).toBe('join')
  })
})

describe('unmerged lines on the completed Flow', () => {
  it('says so, names each line with its branch and merges it with the branch merge', async () => {
    const graph = graphOf({ run: {
      run_id: 'r1', status: 'idle', revision_no: 1, has_unmerged_lines: true,
      unmerged_lines: [{ line_no: 3, suffix: '_03', branch: `${FLOW_BRANCH}_03`, head: 'abc', worktree: false }],
    } })
    const merge = vi.fn().mockResolvedValueOnce({ kind: 'conflict', mergeId: 42 }).mockResolvedValueOnce({ kind: 'merged' })
    const wrapper = mount(UnmergedLinesNotice, { props: { graph, merge }, global: { plugins: [i18n] } })
    expect(wrapper.get('[data-test="designer-unmerged-lines"]').text()).toContain(i18n.global.t('gui.designer.lines.unmerged.title'))
    const row = wrapper.get('[data-test="designer-unmerged-line"]')
    expect(row.attributes('data-line-no')).toBe('3')
    expect(row.text()).toContain(`${FLOW_BRANCH}_03`)
    await wrapper.get('[data-test="designer-unmerged-line-merge"]').trigger('click')
    await flushPromises()
    expect(merge).toHaveBeenCalledWith(3)
    expect(wrapper.get('[data-test="designer-unmerged-result"]').attributes('data-kind')).toBe('conflict')
    expect(wrapper.get('[data-test="designer-unmerged-result"]').text()).toContain('42')
    await wrapper.get('[data-test="designer-unmerged-line-merge"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="designer-unmerged-result"]').attributes('data-kind')).toBe('merged')
  })

  it('shows nothing while the run did not leave an unmerged line', () => {
    const running = graphOf({ run: { run_id: 'r1', status: 'running', revision_no: 1, has_unmerged_lines: false,
      unmerged_lines: [{ line_no: 2, suffix: '_02', branch: `${FLOW_BRANCH}_02`, head: 'abc', worktree: true }] } })
    const wrapper = mount(UnmergedLinesNotice, { props: { graph: running, merge: null }, global: { plugins: [i18n] } })
    expect(wrapper.find('[data-test="designer-unmerged-lines"]').exists()).toBe(false)
  })
})

describe('line refresh after draft saves keeps the latest lines (rework r1)', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  function deferred<T>() {
    let resolve!: (value: T) => void
    const promise = new Promise<T>((done) => { resolve = done })
    return { promise, resolve }
  }

  /** A Canvas read after a save: D (and its arrow e3) on line `lineNo`; line 2 also chose A -> D to continue. */
  function linesRead(lineNo: number): FlowGraph {
    const graph = graphOf()
    return {
      ...graph,
      nodes: graph.nodes.map((n) => (n.id === 'D' ? { ...n, line: { lineNo, suffix: `_0${lineNo}`, head: true, pinned: false } } : n)),
      edges: graph.edges.map((e) => (e.id === 'e3' ? { ...e, lineNo } : e)),
      lines: { ...graph.lines!, mainlines: lineNo === 2 ? [{ source: 'A', target: 'D' }] : [] },
    }
  }

  /** The first read answers at once; every later read waits until the test answers it (`reads`). */
  function setupSession() {
    const reads: Array<ReturnType<typeof deferred<FlowGraph>>> = []
    let first = true
    const source: FlowGraphSource = {
      isSample: false,
      loadGraph: vi.fn(() => {
        if (first) {
          first = false
          return Promise.resolve(graphOf())
        }
        const read = deferred<FlowGraph>()
        reads.push(read)
        return read.promise
      }),
      saveDraft: vi.fn(async (_p: string, _f: string, version: number, content: FlowDraftContent) => {
        const keyMap: Record<string, string> = {}
        content.nodes.filter((n) => n.isNew).forEach((n, i) => (keyMap[n.key] = `gn_new${version}${i}`))
        content.edges.filter((e) => e.isNew).forEach((e, i) => (keyMap[e.key] = `ge_new${version}${i}`))
        return { version: version + 1, keyMap }
      }),
      setLineMainline: vi.fn(async () => {}),
    }
    const center = createDesignerCenterSession({
      source,
      draftSaveDelayMs: 10,
      readDrop: () => paletteNodeSpec(paletteItemDefinition(DEFAULT_PALETTE_ITEMS.find((item) => item.id === 'task')!, 'T')),
    })
    center.setProject('p1')
    center.openFlow({ projectId: 'p1', flowId: 'f1', flowName: 'F1' })
    return { center, source, reads }
  }

  const drop = { getData: () => '' } as Pick<DataTransfer, 'getData'>

  function shownLines(center: ReturnType<typeof setupSession>['center']) {
    const load = center.state.graphs.f1
    if (load?.status !== 'ready') throw new Error('not ready')
    return {
      d: load.graph.nodes.find((n) => n.id === 'D')?.line?.lineNo,
      e3: load.graph.edges.find((e) => e.id === 'e3')?.lineNo,
      mainlines: load.graph.lines?.mainlines,
    }
  }

  it('drops the first save\'s refresh when it answers after the second save\'s refresh', async () => {
    const { center, reads } = setupSession()
    await vi.runAllTimersAsync()
    expect(shownLines(center).d).toBe(3)

    expect(center.dropOnCanvas('f1', drop as DataTransfer, 400, 300)).toBe(true)
    await vi.advanceTimersByTimeAsync(20)                     // first save stored -> its line refresh goes out
    const firstRefresh = reads[reads.length - 1]
    expect(firstRefresh).toBeDefined()

    expect(center.dropOnCanvas('f1', drop as DataTransfer, 600, 300)).toBe(true)
    await vi.advanceTimersByTimeAsync(20)                     // second save stored -> its line refresh goes out
    const secondRefresh = reads[reads.length - 1]
    expect(secondRefresh).not.toBe(firstRefresh)
    expect(center.state.edits.f1.status).toBe('idle')

    secondRefresh.resolve(linesRead(2))
    await vi.advanceTimersByTimeAsync(0)
    expect(shownLines(center)).toEqual({ d: 2, e3: 2, mainlines: [{ source: 'A', target: 'D' }] })

    firstRefresh.resolve(linesRead(3))                         // older answer, no save busy any more
    await vi.advanceTimersByTimeAsync(0)
    expect(shownLines(center)).toEqual({ d: 2, e3: 2, mainlines: [{ source: 'A', target: 'D' }] })
  })

  it('drops a refresh that went out before "continue the original line" changed the lines', async () => {
    const { center, source, reads } = setupSession()
    await vi.runAllTimersAsync()
    expect(center.dropOnCanvas('f1', drop as DataTransfer, 400, 300)).toBe(true)
    await vi.advanceTimersByTimeAsync(20)
    const staleRefresh = reads[reads.length - 1]
    expect(staleRefresh).toBeDefined()

    expect(await center.continueLine('f1', 'e3')).toBe(true)
    expect(source.setLineMainline).toHaveBeenCalledWith('p1', 'f1', 'A', 'D')
    const reread = reads[reads.length - 1]                     // the Flow read again after the line change
    expect(reread).not.toBe(staleRefresh)
    reread.resolve(linesRead(2))
    await vi.advanceTimersByTimeAsync(0)
    expect(shownLines(center).d).toBe(2)

    staleRefresh.resolve(linesRead(3))
    await vi.advanceTimersByTimeAsync(0)
    expect(shownLines(center)).toEqual({ d: 2, e3: 2, mainlines: [{ source: 'A', target: 'D' }] })
  })
})
