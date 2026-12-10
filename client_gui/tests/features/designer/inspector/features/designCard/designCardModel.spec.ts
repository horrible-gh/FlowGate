import { describe, expect, it } from 'vitest'
import { designCardSlots } from '@/features/designer/inspector/features/designCard/designCardModel'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const DESIGN_CONFLICT = targetOf(SELECTIONS.conflict)
const DESIGN_NO_DOCUMENT = targetOf(SELECTIONS.sequenceNoDocument)

describe('designCardSlots', () => {
  it('shows instruction and report lines like research and task: a bound D fills the report and a DS the instruction', () => {
    const [instruction, report] = designCardSlots(DESIGN_CONFLICT)
    expect(instruction).toMatchObject({ key: 'instruction', empty: true, emptyKey: 'empty.unconnected', open: 'none' })
    expect(report).toMatchObject({ key: 'report', id: DESIGN_CONFLICT.docId, focus: true, open: 'enabled' })
    expect(report.state).toMatchObject({ raw: 'rejected', tone: 'danger' })
    expect(designCardSlots(withFacts(DESIGN_CONFLICT, 'DS'))[0]).toMatchObject({ key: 'instruction', id: DESIGN_CONFLICT.docId })
    expect(designCardSlots(DESIGN_NO_DOCUMENT)).toEqual([
      { key: 'instruction', kind: 'document', id: null, empty: true, emptyKey: null, state: null, focus: false, open: 'none' },
      { key: 'report', kind: 'document', id: null, empty: true, emptyKey: 'empty.after_run', state: null, focus: false, open: 'none' },
    ])
  })
})
