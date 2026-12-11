import { useVueFlow } from '@testkit/seed/features/designer/vueFlowAccess'
import { describe, expect, it } from 'vitest'
import { CANVAS_GRID_MIN_SCREEN_GAP } from '@/features/designer/center/canvasView'
import { DENSITY_MOVE_STEP } from '@/features/designer/top/designerTop'
import {
  ALL, D, FLOW, LEFT, N, R, gridOf, onDot, openCanvasFlow, startDensityScene, viewMenuCommand, viewOf, zoomTo,
} from '@testkit/seed/features/designer/shell/densityScene'
import { cardMap, chooseDensity, dragCards, editCommand, tool, waitSaves } from '@testkit/seed/features/designer/shell/shellScene'
import { settle } from '@testkit/time/settle'

describe('Designer Shell Canvas dot grid is the density step lattice', () => {
  it('each density shows its own dot spacing (Coarse 40, Normal 20, Fine 10, Freeform none) and moves no card', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    expect(viewOf().zoom).toBe(1)
    // A new Designer starts at normal (20).
    expect(gridOf(w)).toMatchObject({ gap: 20, size: 20, backgroundSize: '20px 20px' })
    const seen: Record<string, number | null> = {}
    for (const [level, from] of [['wide', 'toolbar'], ['normal', 'menu'], ['narrow', 'toolbar'], ['free', 'menu'], ['wide', 'menu']] as const) {
      await chooseDensity(w, level, from)
      const grid = gridOf(w)
      seen[level] = grid?.gap ?? null
      if (grid) {
        expect(grid.size).toBe(grid.gap)
        expect(grid.backgroundSize).toBe(`${grid.gap}px ${grid.gap}px`)
      }
      expect(cardMap(w, ALL)).toEqual(LEFT)
    }
    expect(seen).toEqual({ wide: 40, normal: 20, narrow: 10, free: null })
  })

  it('the dots fall on the Graph origin and every whole step, where Vue Flow draws the Graph points', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    const flow = useVueFlow(`designer-canvas:${FLOW}`)
    // Panned right and down (the pan bound keeps the Graph origin from leaving the top-left: x, y <= 0).
    await flow.setViewport({ x: -37, y: -53, zoom: 1 })
    await settle(3)
    expect(viewOf()).toEqual({ x: -37, y: -53, zoom: 1 })
    for (const level of ['wide', 'normal', 'narrow'] as const) {
      await chooseDensity(w, level, 'toolbar')
      const step = DENSITY_MOVE_STEP[level]!
      // Origin at (-37, -53) on screen: the first tile starts half a step before it, so its dot is the origin itself.
      expect(gridOf(w)).toMatchObject({ gap: step, x: -37, y: -53, backgroundPosition: `${-37 - step / 2}px ${-53 - step / 2}px` })
      expect(onDot(w, [0, 0])).toBe(true)
      expect(onDot(w, [step * 3, step * 7])).toBe(true)
      expect(onDot(w, [step / 2, 0])).toBe(false)
    }
    // R (0, 0) and N (300, 120) are on the 20 / 10 lattices; D (90, 400) only on the 10 one.
    await chooseDensity(w, 'normal', 'menu')
    expect([onDot(w, LEFT[R]), onDot(w, LEFT[N]), onDot(w, LEFT[D])]).toEqual([true, true, false])
    await chooseDensity(w, 'narrow', 'menu')
    expect([onDot(w, LEFT[R]), onDot(w, LEFT[N]), onDot(w, LEFT[D])]).toEqual([true, true, true])
  })

  it('a dropped card sits on a dot at every density, also zoomed (115% / 200% / 25%) and panned', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    const flow = useVueFlow(`designer-canvas:${FLOW}`)
    const views = [
      { x: 0, y: 0, zoom: 1.15 },
      { x: -211.5, y: -87.25, zoom: 2 },
      { x: -143, y: -61, zoom: 0.25 },
    ]
    for (const view of views) {
      await flow.setViewport(view)
      await settle(3)
      expect(viewOf()).toEqual(view)
      for (const level of ['wide', 'normal', 'narrow'] as const) {
        await chooseDensity(w, level, 'toolbar')
        const step = DENSITY_MOVE_STEP[level]!
        const grid = gridOf(w)!
        // The grid follows the pan and the zoom: origin at the translation, step x zoom apart (far out: 2 steps).
        expect([grid.x, grid.y]).toEqual([view.x, view.y])
        expect(grid.size).toBeCloseTo(grid.gap * view.zoom, 9)
        expect(grid.gap).toBe(step * view.zoom >= CANVAS_GRID_MIN_SCREEN_GAP ? step : step * 2)
        // D from (90, 400), off the 40 / 20 lattices, dragged by (-31, 18) in Canvas units (the same at any zoom).
        const { end } = await dragCards(w, FLOW, [D], [-31, 18])
        expect(end[D][0] % step).toBe(0)
        expect(end[D][1] % step).toBe(0)
        expect(cardMap(w, ALL)[D]).toEqual(end[D])
        // On a dot of the drawn grid (far out the narrow grid shows every second 10 point: 60 / 420 are on it).
        expect(onDot(w, end[D])).toBe(true)
        await tool(w, 'edit.undo').trigger('click')
        await settle(3)
        expect(cardMap(w, ALL)).toEqual(LEFT)
      }
    }
  })

  it('zooming from the Toolbar and the View menu rescales the grid; the dots stay on the dropped cards', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    await chooseDensity(w, 'normal', 'toolbar')
    await dragCards(w, FLOW, [N], [-47, 23])
    expect(cardMap(w, ALL)[N]).toEqual([260, 140])
    for (const percent of ['50', '150', '200', '25', '100']) {
      await zoomTo(w, percent)
      expect(viewOf().zoom).toBeCloseTo(Number(percent) / 100, 9)
      const grid = gridOf(w)!
      expect(grid.size).toBeCloseTo(grid.gap * viewOf().zoom, 9)
      expect([grid.x, grid.y]).toEqual([viewOf().x, viewOf().y])
      expect([onDot(w, cardMap(w, ALL)[R]), onDot(w, cardMap(w, ALL)[N])]).toEqual([true, true])
    }
    await tool(w, 'view.zoom-in').trigger('click')
    await settle(3)
    expect(onDot(w, cardMap(w, ALL)[N])).toBe(true)
    await viewMenuCommand(w, 'view.zoom-out')
    expect(onDot(w, cardMap(w, ALL)[N])).toBe(true)
    await viewMenuCommand(w, 'view.fit')
    expect(gridOf(w)!.size).toBeCloseTo(gridOf(w)!.gap * viewOf().zoom, 9)
    expect([gridOf(w)!.x, gridOf(w)!.y]).toEqual([viewOf().x, viewOf().y])
    expect(onDot(w, cardMap(w, ALL)[N])).toBe(true)
  })

  it('a dragged selection: the card under the pointer lands on a dot and the group keeps its layout, also pushed back inside the origin', async () => {
    const scene = startDensityScene()
    const w = await scene.mount()
    await openCanvasFlow(w)
    await editCommand(w, 'edit.select-all')
    await chooseDensity(w, 'normal', 'toolbar')
    // D under the pointer, dragged by (-97, 11) to (-7, 411): its point (0, 420), offset (-90, 20) for all. R would be
    // at x -90, so the group is pushed back by 100 (whole steps; 90 would leave D at x 90, off the 20 lattice).
    await dragCards(w, FLOW, [D, R, N], [-97, 11])
    expect(cardMap(w, ALL)).toEqual({ [R]: [10, 20], [N]: [310, 140], [D]: [100, 420] })
    expect(onDot(w, cardMap(w, ALL)[D])).toBe(true)
    await waitSaves()
    expect(scene.saved).toEqual({ [R]: [10, 20], [N]: [310, 140], [D]: [100, 420] })
  })

  it('Freeform: no grid and no step, the card stays where it is dropped; a density again shows its grid and moves nothing', async () => {
    const w = await startDensityScene().mount()
    await openCanvasFlow(w)
    await chooseDensity(w, 'free', 'toolbar')
    expect(gridOf(w)).toBeNull()
    expect((await dragCards(w, FLOW, [D], [-31, 18])).end[D]).toEqual([59, 418])
    await chooseDensity(w, 'wide', 'menu')
    expect(gridOf(w)).toMatchObject({ gap: 40 })
    expect(cardMap(w, ALL)[D]).toEqual([59, 418])
  })
})
