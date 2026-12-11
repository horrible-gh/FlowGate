import { useVueFlow, type GraphNode } from '@testkit/seed/features/designer/vueFlowAccess'
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import {
  canvasEl, canvasReads, cardsAt, chooseDensity, disabled, editCommand, editMenu, flowTree, openArrange, openFlow, shownDensity,
  startShellScene, storedPositions, tool, waitSaves,
} from '@testkit/seed/features/designer/shell/shellScene'
import { settle } from '@testkit/time/settle'

/** Three movable document cards where the user left them; p.ui.0003 is a v0.1 Flow (no editable draft). */
function canvasResponse(flowId: string) {
  const legacy = flowId === 'p.ui.0003'
  const card = (seq: number, type: string, kind: string, x: number, y: number) => ({
    node_key: `doc:${flowId}.000${seq}-${type}`, identity_source: 'document', origin: 'document', kind, doc_type: type,
    title: `${type} card`, state: 'done', position: { x, y, source: 'saved' }, editable: { move: true, structure: false },
    document: null, slot: null, graph_node: null, node_run: null,
  })
  return {
    ok: true,
    flow_id: flowId,
    project_id: 'p',
    ownership: { state: legacy ? 'v01' : 'unassigned', sequence_root_doc_id: null, graph_revision_no: null, assigned_at: null },
    projection: legacy ? 'sequence' : 'documents',
    view: null,
    graph: { draft: null, latest_revision_no: null, root_binding: null },
    nodes: [card(1, 'R', 'requirement', 0, 0), card(2, 'N', 'research', 300, 120), card(3, 'D', 'design', 90, 400)],
    edges: [],
    external_relations: [],
    viewport: null,
    run: null,
    identity: { sequence_tag: null, rematched: false, retired_node_keys: [] },
    collapsed: { applied: [], ignored_keys: [], hidden_counts: {} },
  }
}

const R = 'doc:p.ui.0002.0001-R'
const N = 'doc:p.ui.0002.0002-N'
const D = 'doc:p.ui.0002.0003-D'
const ALL = [R, N, D]

function startScene() {
  return startShellScene({
    tree: flowTree([['p.ui.0002', 'Canvas'], ['p.ui.0003', 'Legacy']]),
    canvas: (flowId) => apiFake.ok(canvasResponse(flowId)),
  })
}

describe('Designer Shell arrange, layout density and their undo', () => {
  it('Align / Layout ▾ waits for enough selected cards, then aligns them on the Canvas; one Undo brings them back', async () => {
    const w = await startScene().mount()
    await openFlow(w, 'Canvas')
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 120], [90, 400]])
    let menu = await openArrange(w)
    const items = () => menu.findAll('[data-test="designer-arrange-item"]')
    // No card selected: only auto-layout (horizontal / vertical auto-align) can be chosen.
    expect(items().filter((el) => !disabled(el)).map((el) => el.attributes('data-arrange'))).toEqual(['edit.auto-layout-horizontal', 'edit.auto-layout-vertical'])
    await w.get('[data-tool="arrange"]').trigger('click')
    expect(w.find('[data-test="designer-arrange-menu"]').exists()).toBe(false)

    await editCommand(w, 'edit.select-all')
    menu = await openArrange(w)
    expect(items().every((el) => !disabled(el))).toBe(true)
    expect(disabled(tool(w, 'edit.undo'))).toBe(true)
    await menu.get('[data-arrange="edit.align-top"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="designer-arrange-menu"]').exists()).toBe(false)
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 0], [90, 0]])
    expect(disabled(tool(w, 'edit.undo'))).toBe(false)

    await tool(w, 'edit.undo').trigger('click')
    await settle(3)
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 120], [90, 400]])
    expect(disabled(tool(w, 'edit.redo'))).toBe(false)
    await tool(w, 'edit.redo').trigger('click')
    await settle(3)
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 0], [90, 0]])
    await waitSaves()
    expect(storedPositions()).toEqual({ [N]: [300, 0], [D]: [90, 0] })
  })

  it('Edit › Align / Layout is the same: Distribute evenly and Center alignment act on the selection, each one Undo', async () => {
    const w = await startScene().mount()
    await openFlow(w, 'Canvas')
    const sub = async () => {
      await (await editMenu(w)).get('[data-test="designer-menu-sub"][data-sub="arrange"]').trigger('click')
      return w.get('[data-test="designer-menu-subpop"][data-sub="arrange"]')
    }
    expect((await sub()).findAll('[data-command]').filter((el) => !el.attributes('data-command')!.startsWith('edit.auto-layout-')).every(disabled)).toBe(true)
    await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
    await editCommand(w, 'edit.select-all')
    await (await sub()).get('[data-command="edit.distribute-horizontal"]').trigger('click')
    await settle(3)
    // Along x: R 0, D 90, N 300 -> D goes halfway.
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 120], [150, 400]])
    await (await sub()).get('[data-command="edit.align-center"]').trigger('click')
    await settle(3)
    expect(cardsAt(w, ALL)).toEqual([[150, 0], [150, 120], [150, 400]])
    await editCommand(w, 'edit.undo')
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 120], [150, 400]])
    await editCommand(w, 'edit.undo')
    expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 120], [90, 400]])
  })

  // The density is the step a card drag moves in; choosing it lays nothing out.
  it('Layout density moves no card: no Auto layout, no save, no Undo, no zoom change; Toolbar and View menu show one value', async () => {
    const w = await startScene().mount()
    await openFlow(w, 'Canvas')
    const left = [[0, 0], [300, 120], [90, 400]]
    const reads = canvasReads().length
    const zoom = w.get('[data-test="designer-tool-zoom"]').attributes('data-zoom')
    expect(await shownDensity(w)).toEqual(['normal', 'normal'])
    for (const [level, from] of [
      ['wide', 'toolbar'], ['normal', 'menu'], ['free', 'toolbar'], ['narrow', 'menu'], ['wide', 'menu'], ['free', 'menu'],
    ] as const) {
      await chooseDensity(w, level, from)
      expect(cardsAt(w, ALL)).toEqual(left)
      expect(await shownDensity(w)).toEqual([level, level])
      expect(disabled(tool(w, 'edit.undo'))).toBe(true)
      expect(w.get('[data-test="designer-tool-zoom"]').attributes('data-zoom')).toBe(zoom)
    }
    expect(canvasReads().length).toBe(reads)
    await waitSaves()
    expect(storedPositions()).toEqual({})
  })

  // The three documents carry no document number, so their order is their title (D, N, R card); one row of free
  // documents (horizontal) or one column (vertical).
  it('Auto layout (Toolbar ▾ and Edit menu) lays the cards out at the directional layout spacing whatever the density', async () => {
    const w = await startScene().mount()
    await openFlow(w, 'Canvas')
    // Directional layout: fallback card sizes 176×108, with an 84-point flow gap.
    const LAID = { horizontal: [[520, 0], [260, 0], [0, 0]], vertical: [[0, 384], [0, 192], [0, 0]] }
    for (const [level, from, dir] of [
      ['wide', 'menu', 'horizontal'], ['free', 'toolbar', 'vertical'], ['normal', 'menu', 'vertical'], ['narrow', 'toolbar', 'horizontal'],
    ] as const) {
      await chooseDensity(w, level, from === 'menu' ? 'toolbar' : 'menu')
      if (from === 'menu') await editCommand(w, `edit.auto-layout-${dir}`)
      else {
        await (await openArrange(w)).get(`[data-arrange="edit.auto-layout-${dir}"]`).trigger('click')
        await settle(3)
      }
      expect(cardsAt(w, ALL)).toEqual(LAID[dir])
      expect(await shownDensity(w)).toEqual([level, level])
      await tool(w, 'edit.undo').trigger('click')
      await settle(3)
      expect(cardsAt(w, ALL)).toEqual([[0, 0], [300, 120], [90, 400]])
    }
  })

  it('a drop of several cards is one Undo, also by Ctrl+Z on a Flow with no editable draft', async () => {
    const w = await startScene().mount()
    await openFlow(w, 'Legacy')
    const ids = ['doc:p.ui.0003.0001-R', 'doc:p.ui.0003.0002-N', 'doc:p.ui.0003.0003-D']
    expect(canvasEl(w).attributes('data-editable')).toBe('false')
    const flow = useVueFlow('designer-canvas:p.ui.0003')
    // Dropped by (100, 60): whole steps of the default density normal, so the drop lands as dragged.
    const dropped = ids.slice(0, 2).map((id) => {
      const node = flow.findNode(id)!
      return { ...node, position: { x: node.position.x + 100, y: node.position.y + 60 } } as GraphNode
    })
    flow.emits.nodeDragStop({ event: new MouseEvent('mouseup'), node: dropped[0], nodes: dropped, intersections: undefined } as never)
    await settle(3)
    expect(cardsAt(w, ids)).toEqual([[100, 60], [400, 180], [90, 400]])
    expect(disabled(tool(w, 'edit.undo'))).toBe(false)
    await canvasEl(w).trigger('keydown', { key: 'z', ctrlKey: true })
    await settle(3)
    expect(cardsAt(w, ids)).toEqual([[0, 0], [300, 120], [90, 400]])
    expect(disabled(tool(w, 'edit.undo'))).toBe(true)
    await editCommand(w, 'edit.redo')
    expect(cardsAt(w, ids)).toEqual([[100, 60], [400, 180], [90, 400]])
    await waitSaves()
    expect(storedPositions()).toEqual({ [ids[0]]: [100, 60], [ids[1]]: [400, 180] })
  })
})
