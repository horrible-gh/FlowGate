import { Position } from '@testkit/seed/features/designer/vueFlowAccess'
import { describe, expect, it } from 'vitest'
import { NODE_CARD_HEIGHT, NODE_CARD_WIDTH, edgeAnchors, facingSide, nodeRect } from '@/features/designer/center/canvas/edgeGeometry'

describe('edge sides from the card positions', () => {
  const rect = (x: number, y: number) => ({ x, y, width: NODE_CARD_WIDTH, height: NODE_CARD_HEIGHT })

  it('runs sideways when the cards lie apart more in x than in y, else up or down', () => {
    expect(facingSide(rect(0, 0), rect(300, 40))).toBe(Position.Right)
    expect(facingSide(rect(300, 40), rect(0, 0))).toBe(Position.Left)
    expect(facingSide(rect(0, 0), rect(40, 300))).toBe(Position.Bottom)
    expect(facingSide(rect(40, 300), rect(0, 0))).toBe(Position.Top)
    // Wide cards choose top/bottom on equal centre distances; a proportional tie goes sideways.
    expect(facingSide(rect(0, 0), rect(100, 100))).toBe(Position.Bottom)
    expect(facingSide(rect(0, 0), rect(176, 108))).toBe(Position.Right)
    expect(facingSide(rect(0, 0), rect(0, 0))).toBe(Position.Right)
  })

  it('anchors at the middle of the facing side and enters the opposite side of the target', () => {
    expect(edgeAnchors(rect(0, 0), rect(300, 40))).toEqual({
      sourceX: 176, sourceY: 54, sourcePosition: Position.Right, targetX: 300, targetY: 94, targetPosition: Position.Left,
    })
    expect(edgeAnchors(rect(0, 0), rect(40, 300))).toEqual({
      sourceX: 88, sourceY: 108, sourcePosition: Position.Bottom, targetX: 128, targetY: 300, targetPosition: Position.Top,
    })
    expect(edgeAnchors(rect(40, 300), rect(0, 0))).toEqual({
      sourceX: 128, sourceY: 300, sourcePosition: Position.Top, targetX: 88, targetY: 108, targetPosition: Position.Bottom,
    })
    expect(edgeAnchors(rect(300, 40), rect(0, 0))).toMatchObject({ sourcePosition: Position.Left, sourceX: 300, targetPosition: Position.Right, targetX: 176 })
  })

  it('takes a Vue Flow node as its absolute rectangle, the card size until it is measured', () => {
    expect(nodeRect({ computedPosition: { x: 10, y: 20 }, dimensions: { width: 0, height: 0 } })).toEqual({ x: 10, y: 20, width: 176, height: 108 })
    expect(nodeRect({ computedPosition: { x: 10, y: 20 }, dimensions: { width: 200, height: 100 } })).toEqual({ x: 10, y: 20, width: 200, height: 100 })
  })
})
