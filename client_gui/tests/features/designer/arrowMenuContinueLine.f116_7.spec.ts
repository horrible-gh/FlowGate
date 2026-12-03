/**
 * F116-7 — the arrow menu's "continue the original line" (F116-1 requirement 3.6 / 3.8) as the Designer really shows it:
 * through the menu host (`createDesignerMenuHost().open`), not only `canvasMenu`.
 *
 * Cause fixed here: the host filters every opened menu again with its own connected list, and `edge.continueLine` (a
 * command outside the mockup's 40) was missing from it, so the item the Canvas built was dropped and a branch arrow
 * showed only "disconnect" — on a draft Flow and on a finished run alike.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import { continueLineChoice, continueLineMovesStarted } from '@/features/designer/center/canvas/lineBands'
import { canvasMenu } from '@/features/designer/contextMenu/canvasMenu'
import { CONNECTED_COMMANDS } from '@/features/designer/contextMenu/attach/designerMenuConnector'
import { createDesignerMenuHost } from '@/features/designer/contextMenu/host'
import type { MenuItemCommand } from '@/features/designer/contextMenu/types'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

afterEach(() => { document.body.innerHTML = '' })

/** A Canvas read of A -> B, A -> C (a branch: two lines) and B -> D (one arrow out: no branch). */
function rawCanvas() {
  const node = (key: string, line: Record<string, unknown>) => ({
    node_key: key, kind: 'task', doc_type: 'T', title: key, position: { x: 0, y: 0, source: 'auto' },
    editable: { move: true, structure: true },
    graph_node: { node_type: 'document', label: key, palette_item_id: 'task' },
    line, join_card_needed: false,
  })
  return {
    flow_id: 'f1', project_id: 'p1', ownership: { state: 'graph' }, projection: 'graph',
    nodes: [
      node('A', { line_no: 1, suffix: null, head: true, pinned: true }),
      node('B', { line_no: 1, suffix: null, head: false, pinned: false }),
      node('C', { line_no: 2, suffix: '_02', head: true, pinned: false }),
      node('D', { line_no: 1, suffix: null, head: false, pinned: false }),
    ],
    edges: [
      { edge_id: 'e1', edge_class: 'execution', source: 'A', target: 'B', line_no: 1, continues_line: true, editable: true },
      { edge_id: 'e2', edge_class: 'execution', source: 'A', target: 'C', line_no: 2, continues_line: false, editable: true },
      { edge_id: 'e3', edge_class: 'execution', source: 'B', target: 'D', line_no: 1, continues_line: true, editable: true },
    ],
    external_relations: [], identity: {}, collapsed: {},
    view: { mode: 'draft', revision_no: null, draft_version: 1 },
    graph: { draft: { draft_version: 1, confirmable: true }, latest_revision_no: 1 },
    run: null,
    lines: {
      flow_branch: null,
      lines: [
        { line_no: 1, suffix: null, head_node_key: 'A', pinned: true, edge_ids: ['e1', 'e3'], branch: null },
        { line_no: 2, suffix: '_02', head_node_key: 'C', pinned: false, edge_ids: ['e2'], branch: null },
      ],
      mainlines: [],
      violations: [],
    },
  }
}

/** The Canvas connected list the connector gives an arrow menu (its `CANVAS_CONNECTED` with a server). */
const CANVAS_CONNECTED: readonly MenuItemCommand[] = [...CONNECTED_COMMANDS, 'edge.continueLine']

/** The arrow menu as the connector builds it (`buildCanvas`, edge branch), opened through the menu host. */
function openArrowMenu(graph: FlowGraph, edgeId: string, lineEditable: boolean) {
  const choice = continueLineChoice(graph, edgeId)
  const model = canvasMenu({
    target: { kind: 'edge', flowId: 'f1', edgeId },
    available: {
      editable: lineEditable,
      progressed: false,
      continueLine: choice ? (choice.unsaved ? 'unsaved' : choice.current ? 'current' : 'available') : null,
      lineEditable,
    },
    connected: CANVAS_CONNECTED,
  })
  const host = createDesignerMenuHost()
  const generation = host.open(model, { x: 10, y: 20 })
  expect(generation).not.toBeNull()
  const shown = host.current.value!.model
  const item = shown.items.find((i) => i.kind === 'action' && i.command === 'edge.continueLine') as { disabled?: boolean; labelKey?: string } | undefined
  return { host, generation: generation!, shown, item }
}

describe('F116-7: the arrow menu shows "continue the original line" through the menu host', () => {
  const graph = toFlowGraph(toFlowCanvas(rawCanvas()))

  it('keeps the read lines on the Graph, so the branch arrow has a choice', () => {
    expect(graph.lines).toBeTruthy()
    expect(continueLineChoice(graph, 'e2')).toEqual({ source: 'A', target: 'C', current: false, unsaved: false })
  })

  it('shows it enabled on a branch arrow of an editable Flow, and choosing it requests the command', () => {
    const { host, generation, shown, item } = openArrowMenu(graph, 'e2', true)
    expect(item).toBeDefined()
    expect(item?.labelKey).toBe('continueLine')
    expect(item?.disabled).toBe(false)
    expect(shown.items.filter((i) => i.kind === 'action').map((i) => (i as { command: string }).command)).toEqual(['edge.continueLine', 'edge.disconnect'])
    expect(host.select('edge.continueLine', generation)?.command).toBe('edge.continueLine')
  })

  it('shows it disabled on a branch arrow of a Flow that cannot be edited (a finished run, a read-only view)', () => {
    const { host, generation, item } = openArrowMenu(graph, 'e2', false)
    expect(item).toBeDefined()
    expect(item?.disabled).toBe(true)
    expect(host.select('edge.continueLine', generation)).toBeNull()
  })

  it('shows it disabled on the arrow that already continues the line', () => {
    expect(openArrowMenu(graph, 'e1', true).item?.disabled).toBe(true)
  })

  it('offers nothing on an arrow that is no branch (one arrow out of its card)', () => {
    const { shown, item } = openArrowMenu(graph, 'e3', true)
    expect(item).toBeUndefined()
    expect(shown.items.map((i) => (i.kind === 'action' ? i.command : i.kind))).toEqual(['edge.disconnect'])
  })
})

describe('F116 retest: a card that has started never moves off its line', () => {
  const graph = toFlowGraph(toFlowCanvas(rawCanvas()))
  const choice = continueLineChoice(graph, 'e2')!

  it('is blocked when the card on the line now (B) or the arrow\'s own card (C) has started', () => {
    expect(continueLineMovesStarted(graph, choice, new Set(['A', 'B']))).toBe(true)
    expect(continueLineMovesStarted(graph, choice, new Set(['A', 'C']))).toBe(true)
  })

  it('stays open while only the branch card ran (A) or nothing ran', () => {
    expect(continueLineMovesStarted(graph, choice, new Set(['A']))).toBe(false)
    expect(continueLineMovesStarted(graph, choice, new Set())).toBe(false)
  })
})
