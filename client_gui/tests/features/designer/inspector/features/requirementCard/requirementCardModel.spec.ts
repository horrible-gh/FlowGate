import { describe, expect, it } from 'vitest'
import { requirementCardSlots } from '@/features/designer/inspector/features/requirementCard/requirementCardModel'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const REQ = targetOf(SELECTIONS.unassigned)

describe('requirementCardSlots', () => {
  it('names the line requirement for R and bug for B, and a line without a document has no write entry', () => {
    expect(requirementCardSlots(REQ)[0]).toMatchObject({ name: 'requirement', id: REQ.docId, open: 'enabled' })
    expect(requirementCardSlots(REQ)[0].state).toEqual({ key: 'slot_state.writing', raw: 'draft', tone: 'neutral' })
    expect(requirementCardSlots(withFacts(REQ, 'B'))[0].name).toBe('bug')
    expect(requirementCardSlots(withFacts(REQ, 'R', NO_DOCUMENT))).toEqual([
      { key: 'document', kind: 'document', name: 'requirement', id: null, empty: true, emptyKey: null, state: null, focus: false, open: 'none' },
    ])
  })
})
