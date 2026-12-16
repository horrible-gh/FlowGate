import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { activateCanvas, byTest, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

// The Toolbar's selection toggle and the Edit menu's select-all drive one selection on the open Flow's Canvas; the Inspector
// opens on a single card only.

const selectTool = (w: VueWrapper) => w.get('[data-test="designer-tool"][data-command="edit.select-mode"]')
const canvas = (w: VueWrapper) => byTest(w, 'designer-canvas')
const cards = (w: VueWrapper) => w.findAll('.vue-flow__node')
const cardIds = (w: VueWrapper) => cards(w).map((card) => card.attributes('data-id'))
const selectedCards = (w: VueWrapper) =>
  cards(w).filter((card) => card.find('.flow-node-card.is-selected').exists()).map((card) => card.attributes('data-id'))
const inspectorTarget = (w: VueWrapper) => byTest(w, 'designer-inspector').attributes('data-selected')

async function clickCard(w: VueWrapper, id: string | undefined): Promise<void> {
  await w.get(`.vue-flow__node[data-id="${id}"]`).trigger('click')
  await settle(6)
}

async function chooseEditCommand(w: VueWrapper, command: string): Promise<void> {
  await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
  await w.get('[data-test="designer-menu-pop"][data-menu="edit"]').get(`[data-command="${command}"]`).trigger('click')
  await settle(6)
}

beforeEach(() => {
  prepareShell()
})

describe('the selection mode and select-all of the Designer', () => {
  it('shows the selection tool with its on and off state, and the Canvas follows it', async () => {
    const w = await mountDesignerShell()
    expect(selectTool(w).attributes('disabled')).toBeDefined()
    await activateCanvas(w)
    expect(selectTool(w).text()).toBe('선택')
    expect(selectTool(w).attributes('disabled')).toBeUndefined()
    expect(selectTool(w).attributes('aria-pressed')).toBe('false')
    expect(canvas(w).attributes('data-select-mode')).toBe('false')

    await selectTool(w).trigger('click')
    await settle(6)
    expect(selectTool(w).attributes('aria-pressed')).toBe('true')
    expect(selectTool(w).classes()).toContain('is-on')
    expect(selectTool(w).attributes('title')).toContain('켜짐')
    expect(canvas(w).attributes('data-select-mode')).toBe('true')

    await selectTool(w).trigger('click')
    await settle(6)
    expect(selectTool(w).attributes('aria-pressed')).toBe('false')
    expect(canvas(w).attributes('data-select-mode')).toBe('false')
  })

  it('selects one card by a click while the mode is off, and the Inspector opens on it', async () => {
    const w = await mountDesignerShell()
    await activateCanvas(w)
    const [first, second] = cardIds(w)
    await clickCard(w, first)
    await clickCard(w, second)
    expect(selectedCards(w)).toEqual([second])
    expect(inspectorTarget(w)).toBe('true')
  })

  it('adds and removes cards by clicks while the mode is on, and two or more cards are no single Inspector target', async () => {
    const w = await mountDesignerShell()
    await activateCanvas(w)
    await selectTool(w).trigger('click')
    await settle(6)
    const [first, second] = cardIds(w)
    await clickCard(w, first)
    expect(selectedCards(w)).toEqual([first])
    expect(inspectorTarget(w)).toBe('true')

    await clickCard(w, second)
    expect(selectedCards(w)).toEqual([first, second])
    expect(canvas(w).attributes('data-selected-node-ids')).toBe(`${first} ${second}`)
    expect(inspectorTarget(w)).toBe('false')

    await clickCard(w, first)
    expect(selectedCards(w)).toEqual([second])
    expect(inspectorTarget(w)).toBe('true')
  })

  it('selects every card from the Edit menu in the same selection and lights the selection tool', async () => {
    const w = await mountDesignerShell()
    await activateCanvas(w)
    const ids = cardIds(w)
    expect(ids).toHaveLength(2)

    await chooseEditCommand(w, 'edit.select-all')
    expect(selectedCards(w)).toEqual(ids)
    expect(canvas(w).attributes('data-selected-node-ids')).toBe(ids.join(' '))
    expect(selectTool(w).attributes('aria-pressed')).toBe('true')
    expect(inspectorTarget(w)).toBe('false')

    // Turning the mode off only clears that selection.
    await selectTool(w).trigger('click')
    await settle(6)
    expect(selectedCards(w)).toEqual([])
    expect(cardIds(w)).toEqual(ids)
  })
})
