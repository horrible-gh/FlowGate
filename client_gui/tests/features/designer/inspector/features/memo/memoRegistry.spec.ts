import { describe, expect, it } from 'vitest'
import { contributionsFor, inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

describe('the header memo in the registry', () => {
  // A Graph card's memo is a card memo; a Node without a document keeps the Frame's own disabled memo button.
  it.each([
    { name: 'a document of a v0.1 Flow', selection: SELECTIONS.sequence, key: 'memo' },
    { name: 'a Graph gate card', selection: SELECTIONS.graphGate, key: 'cardMemo' },
    { name: 'a v0.1 Node without a document', selection: SELECTIONS.sequenceNoDocument, key: null },
  ])('puts the memo of $name on the part $key', ({ selection, key }) => {
    expect(contributionsFor(inspectorRegistry, targetOf(selection)).find((entry) => entry.headerMemo)?.key ?? null).toBe(key)
  })
})
