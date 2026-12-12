/** Alignment and equal distribution of the selected cards, and the menu availability by the selection size. */
import { describe, expect, it } from 'vitest'
import { arrangeMinimum, arrangeSelection, ARRANGE_KINDS, type ArrangeKind } from '@/features/designer/center/arrange/arrangeNodes'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { ALL_MENU_TARGETS, DESIGNER_ARRANGE_GROUPS, isMenuCommandEnabled } from '@/features/designer/top/designerTop'

const node = (id: string, x: number, y: number, extra: Partial<FlowGraphNode> = {}): FlowGraphNode => ({
  id, kind: 'design', title: id, x, y, movable: true, ...extra,
})

describe('Align / Distribute evenly of the selected cards', () => {
  const cards = [node('a', 40, 300), node('b', 300, 100), node('c', 130, 520), node('d', 900, 900)]
  const run = (kind: ArrangeKind, nodes = cards, selected = ['a', 'b', 'c']) =>
    Object.fromEntries(arrangeSelection(nodes, selected, kind).map((p) => [p.nodeId, [p.x, p.y]]))

  it('aligns the left / centre / right edges and the top / middle / bottom edges (d is not selected)', () => {
    expect(run('align-left')).toEqual({ a: [40, 300], b: [40, 100], c: [40, 520] })
    expect(run('align-center')).toEqual({ a: [170, 300], b: [170, 100], c: [170, 520] })
    expect(run('align-right')).toEqual({ a: [300, 300], b: [300, 100], c: [300, 520] })
    expect(run('align-top')).toEqual({ a: [40, 100], b: [300, 100], c: [130, 100] })
    expect(run('align-middle')).toEqual({ a: [40, 310], b: [300, 310], c: [130, 310] })
    expect(run('align-bottom')).toEqual({ a: [40, 520], b: [300, 520], c: [130, 520] })
  })

  it('distributes at equal steps between the first and the last card along the axis', () => {
    const row = [node('a', 0, 0), node('b', 100, 40), node('c', 600, 10), node('e', 250, 80)]
    const all = ['a', 'b', 'c', 'e']
    expect(run('distribute-horizontal', row, all)).toEqual({ a: [0, 0], b: [200, 40], e: [400, 80], c: [600, 10] })
    expect(run('distribute-vertical', row, all)).toEqual({ a: [0, 0], c: [600, 27], b: [100, 53], e: [250, 80] })
  })

  it('needs 2 selected cards to align and 3 to distribute', () => {
    expect(ARRANGE_KINDS.map(arrangeMinimum)).toEqual([2, 2, 2, 2, 2, 2, 3, 3])
    expect(run('align-left', cards, ['a'])).toEqual({})
    expect(run('distribute-horizontal', cards, ['a', 'b'])).toEqual({})
    expect(run('align-left', cards, ['a', 'b'])).toEqual({ a: [40, 300], b: [40, 100] })
  })

  it('a card that cannot move stays but still counts; the result never leaves the Canvas origin', () => {
    const fixed = [node('a', 40, 300, { movable: false }), node('b', 300, 100), node('c', 130, 520)]
    expect(run('align-left', fixed)).toEqual({ b: [40, 100], c: [40, 520] })
    const outside = [node('a', -20, 0, { movable: false }), node('b', 300, 100)]
    // b would go to x=-20: the moved cards are brought back inside as a whole.
    expect(run('align-left', outside, ['a', 'b'])).toEqual({ b: [0, 100] })
  })

  it('the Edit menu / Toolbar commands follow the selection size (2 for Align, 3 for Distribute evenly)', () => {
    const commands = DESIGNER_ARRANGE_GROUPS.flat()
    expect(commands.map((c) => c.slice('edit.'.length))).toEqual([...ARRANGE_KINDS])
    const enabled = (count: number) => commands.filter((c) => isMenuCommandEnabled(c, null, { ...ALL_MENU_TARGETS, selectedCount: count }))
    expect(enabled(0)).toEqual([])
    expect(enabled(1)).toEqual([])
    expect(enabled(2)).toEqual(commands.slice(0, 6))
    expect(enabled(3)).toEqual(commands)
    expect(isMenuCommandEnabled('edit.align-left', null, { project: true, group: false, flow: false, selectedCount: 5 })).toBe(false)
    // auto-layout (horizontal / vertical auto-align) needs the open Flow only.
    for (const command of ['edit.auto-layout-horizontal', 'edit.auto-layout-vertical'] as const) {
      expect(isMenuCommandEnabled(command, null, { ...ALL_MENU_TARGETS, selectedCount: 0 })).toBe(true)
      expect(isMenuCommandEnabled(command, null, { project: true, group: false, flow: false })).toBe(false)
    }
  })
})
