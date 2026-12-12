import { describe, expect, it } from 'vitest'
import { designCardSlots } from '@/features/designer/inspector/features/designCard/designCardModel'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { cardLine } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

describe('designCardSlots with a design instruction document', () => {
  it('keeps the existing instruction document openable independently of its report, including when the execution omits it', () => {
    const facts = withFacts(targetOf(SELECTIONS.conflict), 'D', {
      docId: 'design-report',
      docReviewStatus: null,
      docStatus: 'open',
      nodeRun: null,
      cardDocuments: [
        cardLine('instruction', 'DS', 'design-instruction', { status: 'open', docReviewStatus: 'approved' }),
        cardLine('report', 'D', 'design-report', { status: 'open', docReviewStatus: null }),
      ],
    })
    for (const omitted of [false, true]) {
      expect(designCardSlots(facts, omitted).map(({ key, id, open }) => ({ key, id, open }))).toEqual([
        { key: 'instruction', id: 'design-instruction', open: 'enabled' },
        { key: 'report', id: 'design-report', open: 'enabled' },
      ])
    }
  })
})
