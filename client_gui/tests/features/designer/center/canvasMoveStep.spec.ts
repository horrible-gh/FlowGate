/**
 * The move step of the layout density (pure): the one table of steps, the dragged card on its nearest step point, one offset
 * for a dragged group, the group pushed back inside the Canvas origin in whole steps, and the Canvas dot grid that draws the step.
 */
import { describe, expect, it } from 'vitest'
import {
  AUTO_STACK_DY,
  AUTO_X_STEP,
  COLLISION_DY,
  DRAFT_ROW_Y_DOCUMENTS,
  FREE_DOC_ROW_GAP_GRAPH,
  FREE_DOC_ROW_Y_SEQUENCE,
} from '@/features/designer/center/arrange/autoLayout'
import {
  CANVAS_GRID_MIN_SCREEN_GAP,
  CANVAS_MAX_ZOOM,
  CANVAS_MIN_ZOOM,
  canvasDotGrid,
  clampGroupToCanvas,
  stepGroupMove,
} from '@/features/designer/center/canvasView'
import { DENSITY_MOVE_STEP, DESIGNER_DENSITIES } from '@/features/designer/top/designerTop'

describe('move step of the density', () => {
  it('is one constant: Coarse 40, Normal 20, Fine 10 (coarse to fine) and none for Freeform', () => {
    expect(Object.keys(DENSITY_MOVE_STEP)).toEqual([...DESIGNER_DENSITIES])
    expect(DENSITY_MOVE_STEP).toEqual({ wide: 40, normal: 20, narrow: 10, free: null })
  })

  it('keeps a card the server placed on the server placement lattice (20)', () => {
    for (const spacing of [AUTO_X_STEP, AUTO_STACK_DY, FREE_DOC_ROW_Y_SEQUENCE, DRAFT_ROW_Y_DOCUMENTS, FREE_DOC_ROW_GAP_GRAPH, COLLISION_DY]) {
      expect(spacing % 20).toBe(0)
    }
    for (const step of [DENSITY_MOVE_STEP.wide!, DENSITY_MOVE_STEP.normal!]) expect(step % 20).toBe(0)
    expect(20 % DENSITY_MOVE_STEP.narrow!).toBe(0)
  })

  const card = (nodeId: string, x: number, y: number) => ({ nodeId, x, y })

  it('puts the dragged card on the nearest step point (the dot lattice), the same each way', () => {
    const start = (nodeId: string) => (nodeId === 'a' ? { x: 0, y: 0 } : null)
    expect(stepGroupMove([card('a', 29, -31)], start, 20)).toEqual([card('a', 20, -40)])
    expect(stepGroupMove([card('a', -29, 31)], start, 20)).toEqual([card('a', -20, 40)])
    expect(stepGroupMove([card('a', 10, -10)], start, 20)).toEqual([card('a', 20, -20)])
    expect(stepGroupMove([card('a', 9, -9)], start, 20)).toEqual([card('a', 0, 0)])
    expect(stepGroupMove([card('a', 47, 23)], start, 40)).toEqual([card('a', 40, 40)])
    expect(stepGroupMove([card('a', 47, 23)], start, 10)).toEqual([card('a', 50, 20)])
  })

  it('takes a card that started off the lattice onto it (the place is stepped, not the offset)', () => {
    const start = () => ({ x: 13, y: 7 })
    // Dragged by (29, -31) to (42, -24): on the 20 lattice at (40, -20) — an offset in whole steps would leave (33, -33).
    expect(stepGroupMove([card('a', 42, -24)], start, 20)).toEqual([card('a', 40, -20)])
    expect(stepGroupMove([card('a', 42, -24)], start, 40)).toEqual([card('a', 40, -40)])
    expect(stepGroupMove([card('a', 42, -24)], start, 10)).toEqual([card('a', 40, -20)])
    // Not dragged far enough to reach another point: the nearest one, also when that is not where it started.
    expect(stepGroupMove([card('a', 14, 8)], start, 20)).toEqual([card('a', 20, 0)])
  })

  it('moves a dragged group by one offset (the anchor card\'s), so the cards keep their relative layout', () => {
    const starts: Record<string, { x: number; y: number }> = { a: { x: 13, y: 7 }, b: { x: 108, y: 44 }, c: { x: 5, y: 301 } }
    const moved = [card('a', 13 + 27, 7 + 12), card('b', 108 + 27, 44 + 12), card('c', 5 + 27, 301 + 12)]
    const stepped = stepGroupMove(moved, (id) => starts[id], 20, 'b')
    // b (under the pointer) at (135, 56) goes to the step point (140, 60); a and c move by its offset (32, 16).
    expect(stepped).toEqual([card('a', 45, 23), card('b', 140, 60), card('c', 37, 317)])
    // Relative layout as before the drag; the cards are not snapped onto a grid one by one.
    expect([stepped[1].x - stepped[0].x, stepped[1].y - stepped[0].y]).toEqual([95, 37])
    expect([stepped[2].x - stepped[0].x, stepped[2].y - stepped[0].y]).toEqual([-8, 294])
  })

  it('pushes a group back inside the Canvas origin in whole steps, so a card on the lattice stays on it', () => {
    const at = (x: number, y: number) => ({ x, y })
    expect(clampGroupToCanvas([at(-40, 20), at(-7, 60)], 20)).toEqual([at(0, 20), at(33, 60)])
    // The left-most card is off the lattice: the push is 20, not 7, so the first card stays on the 20 lattice.
    expect(clampGroupToCanvas([at(20, 0), at(-7, -3)], 20)).toEqual([at(40, 20), at(13, 17)])
    expect(clampGroupToCanvas([at(-7, -3)], 40)).toEqual([at(33, 37)])
    // Inside the origin: unchanged; without a step: the plain push as before.
    expect(clampGroupToCanvas([at(20, 0), at(7, 3)], 20)).toEqual([at(20, 0), at(7, 3)])
    expect(clampGroupToCanvas([at(20, 0), at(-7, -3)], null)).toEqual([at(27, 3), at(0, 0)])
  })

  it('leaves every position as dragged without a step (Freeform) or without a known start', () => {
    const moved = [card('a', 12.5, 7.25), card('b', 300.75, 41)]
    const starts: Record<string, { x: number; y: number }> = { a: { x: 0, y: 0 }, b: { x: 288, y: 34 } }
    expect(stepGroupMove(moved, (id) => starts[id], null)).toEqual(moved)
    expect(stepGroupMove(moved, (id) => starts[id], undefined)).toEqual(moved)
    expect(stepGroupMove(moved, (id) => (id === 'a' ? starts.a : null), 20)).toEqual(moved)
    expect(stepGroupMove([], (id) => starts[id], 20)).toEqual([])
  })
})

describe('Canvas dot grid of the move step', () => {
  it('draws the step itself: Coarse 40, Normal 20, Fine 10 apart; Freeform (no step) draws no grid', () => {
    const view = { x: 37, y: -12, zoom: 1 }
    expect(canvasDotGrid(view, DENSITY_MOVE_STEP.wide)).toEqual({ gap: 40, size: 40, x: 37, y: -12 })
    expect(canvasDotGrid(view, DENSITY_MOVE_STEP.normal)).toEqual({ gap: 20, size: 20, x: 37, y: -12 })
    expect(canvasDotGrid(view, DENSITY_MOVE_STEP.narrow)).toEqual({ gap: 10, size: 10, x: 37, y: -12 })
    expect(canvasDotGrid(view, DENSITY_MOVE_STEP.free)).toBeNull()
    expect(canvasDotGrid(view, undefined)).toBeNull()
  })

  it('scales with the zoom and moves with the pan: the Graph origin is a dot at the Viewport translation', () => {
    expect(canvasDotGrid({ x: 120.5, y: 64, zoom: 1.15 }, 20)).toEqual({ gap: 20, size: 23, x: 120.5, y: 64 })
    expect(canvasDotGrid({ x: -300, y: 41, zoom: 2 }, 40)).toEqual({ gap: 40, size: 80, x: -300, y: 41 })
    expect(canvasDotGrid({ x: 0, y: 0, zoom: 0.5 }, 10)).toEqual({ gap: 10, size: 5, x: 0, y: 0 })
  })

  it('far zoomed out draws every second step only while the step would be closer than the screen minimum', () => {
    expect(CANVAS_GRID_MIN_SCREEN_GAP).toBe(4)
    expect(canvasDotGrid({ x: 0, y: 0, zoom: CANVAS_MIN_ZOOM }, 10)).toEqual({ gap: 20, size: 5, x: 0, y: 0 })
    expect(canvasDotGrid({ x: 0, y: 0, zoom: CANVAS_MIN_ZOOM }, 20)).toEqual({ gap: 20, size: 5, x: 0, y: 0 })
    expect(canvasDotGrid({ x: 0, y: 0, zoom: CANVAS_MIN_ZOOM }, 40)).toEqual({ gap: 40, size: 10, x: 0, y: 0 })
    // Every zoom of the Canvas range: the dots are lattice points of the step, never closer than the minimum.
    for (let zoom = CANVAS_MIN_ZOOM; zoom <= CANVAS_MAX_ZOOM; zoom += 0.05) {
      for (const step of [40, 20, 10]) {
        const grid = canvasDotGrid({ x: 0, y: 0, zoom }, step)!
        expect(grid.gap % step).toBe(0)
        expect(grid.size).toBeGreaterThanOrEqual(CANVAS_GRID_MIN_SCREEN_GAP)
        if (step * zoom >= CANVAS_GRID_MIN_SCREEN_GAP) expect(grid.gap).toBe(step)
      }
    }
  })
})
