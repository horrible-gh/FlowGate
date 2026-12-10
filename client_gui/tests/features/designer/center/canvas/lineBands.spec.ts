import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { FLOW_BRANCH, graphOf, rawCanvas } from '@testkit/seed/features/designer/center/canvas/lineBandGraphs'
import { toVueFlowEdges, toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { LINE_COLORS, continueLineChoice, focusedLine, hasBranchLines, lineBand, lineColor, lineFocus, withLines } from '@/features/designer/center/canvas/lineBands'
import { withDraft, type DraftModel } from '@/features/designer/center/edit/draftModel'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'
import { canvasMenu } from '@/features/designer/contextMenu/canvasMenu'
import { JOIN_PALETTE_ITEM, paletteItemDefinition, paletteNodeSpec, placedPaletteDefinition } from '@/features/palette/paletteCatalog'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

describe('the Canvas read carries the lines into the graph model', () => {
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
})

describe('lines, arrows and the join card in the mapping', () => {
  it('keeps the line of every card (number, color, git branch) for its data mark only', () => {
    const nodes = toVueFlowNodes(graphOf(), null)
    const of = (id: string) => nodes.find((n) => n.id === id)!.data
    expect(of('A').line).toEqual({ lineNo: 1, suffix: null, branch: FLOW_BRANCH, color: null, head: true, pinned: true })
    expect(of('C').line).toMatchObject({ lineNo: 2, suffix: '_02', branch: `${FLOW_BRANCH}_02`, color: lineColor(2) })
    expect(of('D').line?.color).toBe(lineColor(3))
    expect(of('Y').line).toBeUndefined()
    expect(of('J').join).toBe(true)
    expect(of('A').join).toBeUndefined()
    expect(new Set([lineColor(2), lineColor(3)]).size).toBe(2)
  })

  it('reads the same lines and join card without git, only with no branch name', () => {
    const graph = graphOf({ git: false })
    const nodes = toVueFlowNodes(graph, null)
    const of = (id: string) => nodes.find((n) => n.id === id)!.data
    expect(of('C').line).toMatchObject({ lineNo: 2, suffix: '_02', branch: null, color: lineColor(2) })
    expect(of('J').join).toBe(true)
    expect(lineBand(graph, graph.nodes.find((n) => n.id === 'A')!)?.branch).toBeNull()
  })

  it('draws the arrows of line 2 on in the color of their line and line 1 in the run state colors', () => {
    const edges = toVueFlowEdges(graphOf())
    const data = (id: string) => edges.find((e) => e.id === id)!.data as { lineColor?: string; lineNo?: number }
    expect(data('e1')).not.toHaveProperty('lineColor')
    expect(data('e4')).not.toHaveProperty('lineNo')
    expect(data('e2')).toMatchObject({ lineNo: 2, lineColor: LINE_COLORS[0] })
    expect(data('e5').lineColor).toBe(LINE_COLORS[0])
    expect(data('e6')).toMatchObject({ lineNo: 3, lineColor: LINE_COLORS[1] })
  })

  it('takes 5 colors in turn from line 2, apart from the run state colors, with lines next in number never alike', () => {
    expect(LINE_COLORS).toEqual(['#b48cff', '#f472b6', '#a3e635', '#facc15', '#f43f5e'])
    expect(lineColor(1)).toBeNull()
    expect(lineColor(null)).toBeNull()
    expect(lineColor(7)).toBe(LINE_COLORS[0])
    for (let n = 2; n < 32; n++) expect(lineColor(n)).not.toBe(lineColor(n + 1))
  })
})

describe('a click focuses one line and the other lines fade', () => {
  it('focuses the line of the one selected card, else of the selected arrow', () => {
    const graph = graphOf()
    expect(hasBranchLines(graph)).toBe(true)
    expect(focusedLine(graph, ['C'], null)).toBe(2)
    expect(focusedLine(graph, ['A'], null)).toBe(1)
    expect(focusedLine(graph, [], 'e6')).toBe(3)
    expect(focusedLine(graph, ['A', 'C'], null)).toBeNull()
    expect(focusedLine(graph, ['Y'], null)).toBeNull()
    expect(focusedLine(graph, [], null)).toBeNull()
  })

  it('never focuses on a Flow of one line so that nothing fades', () => {
    const raw = rawCanvas() as Record<string, any>
    raw.nodes = raw.nodes.filter((n: any) => ['A', 'B'].includes(n.node_key))
    raw.edges = raw.edges.filter((e: any) => e.edge_id === 'e1')
    raw.lines.lines = raw.lines.lines.slice(0, 1)
    raw.lines.violations = []
    const graph = toFlowGraph(toFlowCanvas(raw))
    expect(hasBranchLines(graph)).toBe(false)
    expect(focusedLine(graph, ['A'], null)).toBeNull()
  })

  it('keeps the arrows and cards of the line with the card it branches from and the join it ends in, and fades the rest', () => {
    const graph = graphOf()
    const focus = lineFocus(graph, 2)
    expect([...focus.edgeIds].sort()).toEqual(['e2', 'e5'])
    expect([...focus.nodeIds].sort()).toEqual(['A', 'C', 'J'])
    const nodes = toVueFlowNodes(graph, 'C', new Map(), { focusLine: focus })
    const node = (id: string) => nodes.find((n) => n.id === id)!
    expect(node('C').data.lineDimmed).toBeUndefined()
    expect(node('A').class).toBe('')
    expect(node('B').data.lineDimmed).toBe(true)
    expect(node('B').class).toBe('is-line-dimmed')
    expect(node('Y').class).toBe('is-line-dimmed')
    const edges = toVueFlowEdges(graph, new Map(), null, undefined, focus)
    const edge = (id: string) => edges.find((e) => e.id === id)!
    expect(edge('e5').class).toBe('')
    expect(edge('e1').class).toBe('is-line-dimmed')
    expect((edge('e6').data as { lineDimmed?: boolean }).lineDimmed).toBe(true)
    expect(toVueFlowNodes(graph, 'C').some((n) => n.class)).toBe(false)
    expect(toVueFlowEdges(graph).some((e) => e.class)).toBe(false)
  })
})

describe('the arrow menu: continue the original line', () => {
  it('offers it on branch arrows only and marks the arrow already continuing', () => {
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

  it('takes the lines of a newer read onto the shown graph only', () => {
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
    expect(shown.edges.find((e) => e.id === 'e2')?.lineNo).toBe(2)
  })
})

describe('the join card placement', () => {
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
