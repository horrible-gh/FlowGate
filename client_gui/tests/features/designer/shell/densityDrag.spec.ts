import { describe, expect, it } from 'vitest'
import {
  ALL, D, LEFT, N, R, miniMap, moved, openCanvasFlow, shownZoom, startDensityScene,
} from '@testkit/seed/features/designer/shell/densityScene'
import {
  canvasEl, cardMap, chooseDensity, disabled, dragCards, editCommand, layoutPuts, tool, waitSaves,
} from '@testkit/seed/features/designer/shell/shellScene'
import { settle } from '@testkit/time/settle'

const FLOW = 'p.ui.0002'

describe('Designer Shell Layout density is the card drag step', () => {
  // A drag of R by (47, 23), halfway at (23.5, 11.5): each density's step, from the Toolbar or the View menu.
  const CASES = [
    ['wide', 'toolbar', '40', [40, 0], [40, 40]],
    ['normal', 'menu', '20', [20, 20], [40, 20]],
    ['narrow', 'toolbar', '10', [20, 10], [50, 20]],
    ['free', 'menu', '', [23.5, 11.5], [47, 23]],
  ] as const

  it.each(CASES)('%s (%s): a dragged card moves in its step while dragged and where dropped', async (level, from, step, halfway, end) => {
    const scene = startDensityScene()
    const w = await scene.mount()
    await openCanvasFlow(w)
    expect(cardMap(w, ALL)).toEqual(LEFT)
    await chooseDensity(w, level, from)
    expect(canvasEl(w).attributes('data-move-step')).toBe(step)
    expect(cardMap(w, ALL)).toEqual(LEFT)
    const edgesBefore = miniMap(w).edges
    expect(edgesBefore).toHaveLength(1)

    const shown = await dragCards(w, FLOW, [R], [47, 23])
    expect(shown.halfway[R]).toEqual(halfway)
    expect(shown.end[R]).toEqual(end)
    expect(cardMap(w, ALL)).toEqual({ ...LEFT, [R]: end })
    expect(miniMap(w).nodes[R]).toEqual(end)
    // The Edge R → N follows R on the MiniMap (its R end moves by R's offset).
    expect(miniMap(w).edges).not.toEqual(edgesBefore)

    // One drop is one 실행 취소 / 다시 실행.
    await tool(w, 'edit.undo').trigger('click')
    await settle(3)
    expect(cardMap(w, ALL)).toEqual(LEFT)
    await tool(w, 'edit.redo').trigger('click')
    await settle(3)
    expect(cardMap(w, ALL)).toEqual({ ...LEFT, [R]: end })
    await waitSaves()
    expect(scene.saved).toEqual({ [R]: end })
  })

  it('the four densities move the same drag by visibly different steps; Freeform forces none', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    const ends: Record<string, [number, number]> = {}
    for (const [level, from] of [['wide', 'menu'], ['normal', 'toolbar'], ['narrow', 'menu'], ['free', 'toolbar']] as const) {
      await chooseDensity(w, level, from)
      ends[level] = (await dragCards(w, FLOW, [N], [-47, 23])).end[N]
      await tool(w, 'edit.undo').trigger('click')
      await settle(3)
      expect(cardMap(w, ALL)).toEqual(LEFT)
    }
    // N from (300, 120) dragged to (253, 143): the nearest point of each lattice (40: x 240, not 300 - 40 = 260).
    expect(ends).toEqual({ wide: [240, 160], normal: [260, 140], narrow: [250, 140], free: [253, 143] })
  })

  it('a dragged selection moves by one step offset and keeps its layout; one Undo brings it all back', async () => {
    const scene = startDensityScene()
    const w = await scene.mount()
    await openCanvasFlow(w)
    await editCommand(w, 'edit.select-all')
    expect(canvasEl(w).attributes('data-selected-node-ids')!.split(' ').sort()).toEqual([...ALL].sort())
    await chooseDensity(w, 'normal', 'toolbar')

    // N under the pointer, dragged by (67, 31): normal (20) moves every card by (60, 40).
    const shown = await dragCards(w, FLOW, [N, R, D], [67, 31])
    expect(shown.halfway).toEqual(moved([40, 20], [N, R, D]))
    expect(cardMap(w, ALL)).toEqual(moved([60, 40]))
    expect(miniMap(w).nodes).toEqual(moved([60, 40]))

    await editCommand(w, 'edit.undo')
    expect(cardMap(w, ALL)).toEqual(LEFT)
    await editCommand(w, 'edit.redo')
    expect(cardMap(w, ALL)).toEqual(moved([60, 40]))
    await waitSaves()
    expect(scene.saved).toEqual(moved([60, 40]))
  })

  it('choosing a density changes no card, Edge, MiniMap, saved position or zoom', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    await chooseDensity(w, 'wide', 'toolbar')
    await dragCards(w, FLOW, [R], [47, 23])
    await waitSaves()
    const cards = cardMap(w, ALL)
    const map = miniMap(w)
    const saves = layoutPuts().length
    const zoom = shownZoom(w)
    expect(map.edges).toHaveLength(1)
    expect(canvasEl(w).findAll('.vue-flow__edge')).toHaveLength(1)
    for (const [level, from] of [['free', 'menu'], ['narrow', 'toolbar'], ['normal', 'menu'], ['wide', 'menu']] as const) {
      await chooseDensity(w, level, from)
      expect(cardMap(w, ALL)).toEqual(cards)
      expect(miniMap(w)).toEqual(map)
      expect(shownZoom(w)).toBe(zoom)
      expect(disabled(tool(w, 'edit.redo'))).toBe(true)
    }
    await waitSaves()
    expect(layoutPuts().length).toBe(saves)
    // Still one 실행 취소 entry: the drag, not the density choices.
    await tool(w, 'edit.undo').trigger('click')
    await settle(3)
    expect(cardMap(w, ALL)).toEqual(LEFT)
    expect(disabled(tool(w, 'edit.undo'))).toBe(true)
  })

  it('the stepped positions are what is saved and come back when the Designer is opened again', async () => {
    const scene = startDensityScene()
    let w = await scene.mount()
    await openCanvasFlow(w)
    await chooseDensity(w, 'wide', 'menu')
    await dragCards(w, FLOW, [R], [47, 23])
    await chooseDensity(w, 'normal', 'toolbar')
    await dragCards(w, FLOW, [D], [-31, 18])
    const cards = cardMap(w, ALL)
    // D from (90, 400), not on the 20 lattice, dragged to (59, 418) lands on the 20 point (60, 420).
    expect(cards).toEqual({ ...LEFT, [R]: [40, 40], [D]: [60, 420] })
    const map = miniMap(w)
    await waitSaves()
    expect(scene.saved).toEqual({ [R]: [40, 40], [D]: [60, 420] })

    w.unmount()
    w = await scene.mount()
    await openCanvasFlow(w)
    expect(cardMap(w, ALL)).toEqual(cards)
    expect(miniMap(w)).toEqual(map)
    // The density is screen state only: a new Designer starts at normal (20).
    expect(w.get('[data-test="designer-tool-density"] [aria-checked="true"]').attributes('data-density')).toBe('normal')
    expect(canvasEl(w).attributes('data-move-step')).toBe('20')
  })
})
