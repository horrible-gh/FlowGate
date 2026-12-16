import { describe, expect, it } from 'vitest'
import { taskCardSlots } from '@/features/designer/inspector/features/taskCard/taskCardModel'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)

describe('taskCardSlots', () => {
  it('fills the instruction line with T and T2 and the report line with TR and TR2', () => {
    expect(taskCardSlots(withFacts(SEQUENCE_TR, 'T2'))[0]).toMatchObject({ key: 'instruction', id: SEQUENCE_TR.docId })
    expect(taskCardSlots(withFacts(SEQUENCE_TR, 'TR2'))[1]).toMatchObject({ key: 'report', id: SEQUENCE_TR.docId, focus: true })
    expect(taskCardSlots(SEQUENCE_TR)[0]).toMatchObject({ empty: true, emptyKey: 'empty.unconnected' })
  })
})
