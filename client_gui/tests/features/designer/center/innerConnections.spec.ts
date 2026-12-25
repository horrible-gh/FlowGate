import { describe, expect, it } from 'vitest'
import { checkConnection } from '@/features/designer/center/edit/connectionRules'
import type { DraftModel } from '@/features/designer/center/edit/draftModel'
import { applyCommands } from '@/features/designer/center/edit/graphEditCommands'
import { cutBy, planAfterCut, planInnerConnect } from '@/features/designer/center/edit/innerConnections'

const model = (cards: string, ...arrows: string[]): DraftModel => ({
  nodes: ['S', ...cards, 'E'].map((key) => ({
    key, isNew: false, nodeType: key === 'S' ? 'subflow_start' : key === 'E' ? 'subflow_end' : 'document',
    docType: null, paletteItemId: null, label: key, assignee: null, kind: 'task', x: 0, y: 0,
  })),
  edges: arrows.map((arrow) => ({ key: arrow, isNew: false, source: arrow[0]!, target: arrow[1]! })),
})

function rulesOf(cut: string[] = [], closed = false) {
  let made = 0
  return { cut: new Set(cut), discarded: () => false, newKey: () => `tmp_${(made += 1)}`, closed }
}

const drawnArrows = (edited: DraftModel | null) => edited!.edges.map((edge) => edge.source + edge.target).sort()

const connect = (before: DraftModel, source: string, target: string, cut: string[] = []): string[] =>
  drawnArrows(applyCommands(before, planInnerConnect(before, source, target, rulesOf(cut))))

/** The arrows after a person cut one (named by its two cards), and the card remembered as cut from the end. */
const cutting = (before: DraftModel, arrow: string, closed = false) =>
  [drawnArrows(applyCommands(before, [{ type: 'disconnect', key: arrow }, ...planAfterCut(before, arrow, rulesOf([], closed))])), cutBy(before, arrow)]

describe('the arrows inside a subflow', () => {
  it('drops the arrow a connection makes needless and leads the new last cards to the end', () => {
    expect(connect(model('AB', 'SA', 'AE'), 'A', 'B')).toEqual(['AB', 'BE', 'SA'])
    expect(connect(model('ABC', 'SE', 'AB', 'AC'), 'S', 'A')).toEqual(['AB', 'AC', 'BE', 'CE', 'SA'])
    // Not on a way from the start yet.
    expect(connect(model('AB', 'SE'), 'A', 'B')).toEqual(['AB', 'SE'])
  })

  it('leaves a cut last card as it is, until a person connects it', () => {
    expect(connect(model('AB', 'SA', 'AE'), 'A', 'B', ['B'])).toEqual(['AB', 'SA'])
    expect(connect(model('A', 'SA'), 'A', 'E', ['A'])).toEqual(['AE', 'SA'])
  })

  it('leads the card a cut leaves last to the end, and remembers only a cut arrow to the end', () => {
    expect(cutting(model('AB', 'SA', 'AB', 'BE'), 'AB')).toEqual([['AE', 'BE', 'SA'], null])
    expect(cutting(model('AB', 'SA', 'AB', 'BE'), 'BE')).toEqual([['AB', 'SA'], 'B'])
    // It still goes on to another card, is not on a way from the start, is the start itself, or the end takes nothing more.
    expect(cutting(model('ABC', 'SA', 'AB', 'AC', 'BE', 'CE'), 'AB')).toEqual([['AC', 'BE', 'CE', 'SA'], null])
    expect(cutting(model('ABC', 'SC', 'CE', 'AB'), 'AB')).toEqual([['CE', 'SC'], null])
    expect(cutting(model('A', 'SA', 'AE'), 'SA')).toEqual([['AE'], null])
    expect(cutting(model('AB', 'SA', 'AB', 'BE'), 'AB', true)).toEqual([['BE', 'SA'], null])
  })

  it('refuses what the start and the end allow no arrow for', () => {
    const drawn = model('ABC', 'SA', 'AE')
    const taken = (source: string, target: string) => checkConnection(drawn, source, target).ok
    expect([taken('E', 'B'), taken('B', 'S'), taken('A', 'E'), taken('S', 'A'), taken('S', 'E')]).toEqual([false, false, false, false, false])
    expect([taken('B', 'E'), taken('S', 'B'), taken('A', 'B')]).toEqual([true, true, true])
  })
})
