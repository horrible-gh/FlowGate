import { describe, expect, it } from 'vitest'
import { testSpecSlots, type TestSpecViewFacts } from '@/features/designer/inspector/features/testSpec/testSpecModel'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)
const GRAPH_TS = targetOf(SELECTIONS.graph)

describe('testSpecSlots', () => {
  const view: TestSpecViewFacts = {
    docId: GRAPH_TS.docId!,
    kind: 'TS',
    contractVersion: 2,
    tsDocId: GRAPH_TS.docId,
    tsReviewStatus: 'approved',
    tsrDocId: null,
    tsrReviewStatus: null,
    cases: [{ caseId: 'c1', executionMode: 'automated', required: true }],
    caseCapabilities: { c1: 'case_selectable' },
    specErrors: 0,
    latest: null,
    activeRun: null,
    lastExecution: null,
    history: [],
    effective: null,
    basisValid: null,
    basisState: null,
    gate: null,
  }

  it('shows a TS view as the scenario line with its state and tally and the report line as not run yet, with no instruction line', () => {
    const slots = testSpecSlots(view, GRAPH_TS)
    expect(slots.map((slot) => slot.key)).toEqual(['scenario', 'report'])
    const [scenario, report] = slots
    expect(scenario).toMatchObject({ key: 'scenario', id: GRAPH_TS.docId, empty: false, summary: 'tally', open: 'enabled' })
    expect(scenario.state).toMatchObject({ raw: 'approved', tone: 'success' })
    expect(report).toMatchObject({ key: 'report', kind: 'document', empty: true, emptyKey: 'empty.after_run' })
  })

  it('fills the report line with the selected TSR when there is no view yet and leaves the scenario without a document', () => {
    const slots = testSpecSlots(null, withFacts(SEQUENCE_TR, 'TSR'))
    expect(slots.map((slot) => slot.key)).toEqual(['scenario', 'report'])
    const [scenario, report] = slots
    expect(scenario).toMatchObject({ empty: true, emptyKey: 'empty.after_run' })
    expect(report).toMatchObject({ id: SEQUENCE_TR.docId, empty: false, open: 'enabled' })
    expect(report.state).toMatchObject({ raw: 'pending_review', tone: 'warning' })
  })
})
