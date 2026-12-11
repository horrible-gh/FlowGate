/**
 * Alignment · layout (blank Canvas) and alignment (multi-selected card) of the Designer context menu in the real Designer
 * Shell: the same commands, words, enabled state and path as Edit › alignment / layout. The cards move as the Edit menu
 * moves them, one undo brings them back, the selection and select mode stay, a selection change after opening runs
 * nothing, and the unimplemented items of the multi-selection menu change nothing.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import {
  doubleClick, flush, mountShell, mutations, serveShell, SHELL_TREE,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { closeWithEscape, hover, item, items as panelItems, menuEl, press, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'

/** Three movable document cards where the user left them. */
function canvasResponse(flowId: string) {
  const card = (seq: number, type: string, kind: string, x: number, y: number) => ({
    node_key: `doc:${flowId}.000${seq}-${type}`, identity_source: 'document', origin: 'document', kind, doc_type: type,
    title: `${type} card`, state: 'done', position: { x, y, source: 'saved' }, editable: { move: true, structure: false },
    document: null, slot: null, graph_node: null, node_run: null,
  })
  return {
    ok: true,
    flow_id: flowId,
    project_id: 'p',
    ownership: { state: 'unassigned', sequence_root_doc_id: null, graph_revision_no: null, assigned_at: null },
    projection: 'documents',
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

beforeEach(() => {
  const server = serveShell()
  server.tree = SHELL_TREE.filter((node) => node.id !== 'module:p:api' && node.id !== 'p.ui.0001')
  server.fileNodes = []
  server.canvas = canvasResponse
})

const R = 'doc:p.ui.0002.0001-R'
const N = 'doc:p.ui.0002.0002-N'
const D = 'doc:p.ui.0002.0003-D'
function cardAt(w: VueWrapper, id: string): [number, number] {
  const style = w.get(`.vue-flow__node[data-id="${id}"]`).attributes('style') ?? ''
  const match = /translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/.exec(style)
  if (!match) throw new Error(`no position for ${id}: ${style}`)
  return [Number(match[1]), Number(match[2])]
}
const cardsAt = (w: VueWrapper) => [R, N, D].map((id) => cardAt(w, id))
const selectedCards = (w: VueWrapper) => w.findAll('.vue-flow__node').filter((node) => node.find('.flow-node-card.is-selected').exists()).length
const tool = (w: VueWrapper, command: string) => w.get(`[data-test="designer-tool"][data-command="${command}"]`)
const isDisabled = (el: { attributes: (name: string) => string | undefined }) => el.attributes('disabled') !== undefined

async function openCanvasFlow(w: VueWrapper) {
  await doubleClick(w, 'UI 개선')
  await doubleClick(w, 'Canvas')
}
async function editCommand(w: VueWrapper, command: string) {
  await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
  await w.get(`[data-test="designer-menu-item"][data-command="${command}"]`).trigger('click')
  await flush()
}
/** The Edit menu's own alignment / layout submenu: [command, words, disabled] of each item. */
async function editArrange(w: VueWrapper) {
  await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
  await w.get('[data-test="designer-menu-sub"][data-sub="arrange"]').trigger('click')
  const pop = w.get('[data-test="designer-menu-subpop"][data-sub="arrange"]')
  // The Edit menu also has an automatic layout group; compare the unchanged manual groups.
  const entries = pop.findAll('[data-command]')
  const automatic = entries.filter((el) => el.attributes('data-command')!.startsWith('edit.auto-layout-'))
  expect(automatic.map((el) => el.attributes('data-command'))).toEqual(['edit.auto-layout-horizontal', 'edit.auto-layout-vertical'])
  const rows = entries.filter((el) => !automatic.includes(el)).map((el) => [el.attributes('data-command'), el.text().trim(), isDisabled(el)])
  const separators = pop.findAll('[role="separator"]').length - 1
  await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
  return { rows, separators }
}
const itemAt = (key: string, level = 0) => panelItems(level).find((entry) => entry.dataset.key === key)!
/** The context submenu as [Edit command, words, disabled], to set beside the Edit menu's. */
const contextArrange = (parent: string) => ({
  rows: panelItems(1).map((entry) => [entry.dataset.key!.slice(parent.length + 1), entry.querySelector('.designer-context-label')!.textContent!.trim(), entry.getAttribute('aria-disabled') === 'true']),
  separators: document.querySelectorAll('[data-designer-context-menu] [data-level="1"] [role="separator"]').length,
})
async function openSub(target: Element, parent: string) {
  rightClick(target)
  await flush()
  hover(item(parent))
  await flush()
}
const posts = () => mutations().filter(([method]) => method === 'POST')

describe('Designer context menu in the Shell: alignment equals the Edit menu alignment', () => {
  it('blank Canvas: disabled with no selection like the Edit menu; with the cards selected the same 8 items, words and state', async () => {
    const w = await mountShell()
    await openCanvasFlow(w)
    const pane = () => w.get('.vue-flow__pane').element
    rightClick(pane())
    await flush()
    expect(itemAt('canvas.arrange').getAttribute('aria-disabled')).toBe('true')
    expect((await editArrange(w)).rows.every(([, , off]) => off)).toBe(true)
    await closeWithEscape()

    await editCommand(w, 'edit.select-all')
    const edit = await editArrange(w)
    expect(edit.rows).toHaveLength(8)
    await openSub(pane(), 'canvas.arrange')
    expect(contextArrange('canvas.arrange')).toEqual(edit)
    expect(edit.separators).toBe(2)
  })

  it('choosing align top moves the selected cards as the Edit menu does; one undo brings them back; selection and mode stay', async () => {
    const w = await mountShell()
    await openCanvasFlow(w)
    expect(cardsAt(w)).toEqual([[0, 0], [300, 120], [90, 400]])
    await editCommand(w, 'edit.select-all')
    expect(selectedCards(w)).toBe(3)
    expect(isDisabled(tool(w, 'edit.undo'))).toBe(true)
    await openSub(w.get('.vue-flow__pane').element, 'canvas.arrange')
    itemAt('canvas.arrange:edit.align-top', 1).click()
    await flush()
    expect(menuEl()).toBeNull()
    expect(cardsAt(w)).toEqual([[0, 0], [300, 0], [90, 0]])
    expect(selectedCards(w)).toBe(3)
    expect(w.get('[data-test="designer-canvas"]').attributes('data-select-mode')).toBe('true')
    expect(isDisabled(tool(w, 'edit.undo'))).toBe(false)
    await tool(w, 'edit.undo').trigger('click')
    await flush()
    expect(cardsAt(w)).toEqual([[0, 0], [300, 120], [90, 400]])
    expect(isDisabled(tool(w, 'edit.undo'))).toBe(true)
    expect(posts()).toEqual([])
  })

  it('a multi-selected card: align runs equal horizontal distribution on the selection (as the Edit menu); its unimplemented items change nothing', async () => {
    const w = await mountShell()
    await openCanvasFlow(w)
    await editCommand(w, 'edit.select-all')
    const card = () => w.get(`.vue-flow__node[data-id="${D}"]`).element
    const event = rightClick(card())
    await flush()
    expect(event.defaultPrevented).toBe(true)
    expect(panelItems(0).map((entry) => [entry.dataset.key, entry.getAttribute('aria-disabled'), entry.title])).toEqual([
      ['multi.editSettings', 'true', '미구현'], ['multi.copy', 'true', '미구현'], ['multi.arrange', 'false', ''], ['multi.delete', 'true', '미구현'],
    ])
    for (const key of ['multi.editSettings', 'multi.copy', 'multi.delete']) press(itemAt(key))
    await flush()
    expect(menuEl()).not.toBeNull()
    expect(cardsAt(w)).toEqual([[0, 0], [300, 120], [90, 400]])
    expect(w.findAll('.vue-flow__node')).toHaveLength(3)
    expect(isDisabled(tool(w, 'edit.undo'))).toBe(true)
    await closeWithEscape()

    const edit = await editArrange(w)
    await openSub(card(), 'multi.arrange')
    expect(contextArrange('multi.arrange')).toEqual(edit)
    itemAt('multi.arrange:edit.distribute-horizontal', 1).click()
    await flush()
    // Along x: R 0, D 90, N 300 -> D goes halfway (as Edit › alignment / layout › equal horizontal distribution).
    expect(cardsAt(w)).toEqual([[0, 0], [300, 120], [150, 400]])
    expect(selectedCards(w)).toBe(3)
    await tool(w, 'edit.undo').trigger('click')
    await flush()
    expect(cardsAt(w)).toEqual([[0, 0], [300, 120], [90, 400]])
    expect(posts()).toEqual([])
  })

  it('a selection change after opening (select mode off) closes the menu; the chosen alignment runs nothing', async () => {
    const w = await mountShell()
    await openCanvasFlow(w)
    await editCommand(w, 'edit.select-all')
    await openSub(w.get(`.vue-flow__node[data-id="${N}"]`).element, 'multi.arrange')
    const stale = itemAt('multi.arrange:edit.align-left', 1)
    // The Toolbar select off: select mode ends and the multi-selection is emptied (the menu's open selection is gone).
    await tool(w, 'edit.select-mode').trigger('click')
    await flush()
    expect(menuEl()).toBeNull()
    expect(selectedCards(w)).toBe(0)
    stale.click()
    await flush()
    expect(cardsAt(w)).toEqual([[0, 0], [300, 120], [90, 400]])
    expect(isDisabled(tool(w, 'edit.undo'))).toBe(true)
  })
})
