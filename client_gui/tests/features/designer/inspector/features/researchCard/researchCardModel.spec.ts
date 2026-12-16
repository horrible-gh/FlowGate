import { describe, expect, it } from 'vitest'
import { researchCardSlots, researchDocumentState } from '@/features/designer/inspector/features/researchCard/researchCardModel'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)
const GRAPH_TS = targetOf(SELECTIONS.graph)

describe('researchCardSlots', () => {
  it('shows a bound N as the instruction line with its state and the report line as not run yet', () => {
    const [instruction, report] = researchCardSlots(withFacts(SEQUENCE_TR, 'N', { docReviewStatus: 'approved', docStatus: 'closed' }))
    expect(instruction).toMatchObject({ key: 'instruction', id: SEQUENCE_TR.docId, empty: false, open: 'enabled', focus: false })
    expect(instruction.state).toEqual({ key: 'review_status.approved', raw: 'approved', tone: 'success' })
    expect(report).toMatchObject({ key: 'report', empty: true, emptyKey: 'empty.after_run', open: 'none' })
  })

  it('shows a bound NR under review as the line to look at and leaves the instruction unlinked', () => {
    const [instruction, report] = researchCardSlots(withFacts(SEQUENCE_TR, 'NR'))
    expect(instruction).toMatchObject({ empty: true, emptyKey: 'empty.unconnected', open: 'none' })
    expect(report).toMatchObject({ id: SEQUENCE_TR.docId, focus: true, open: 'enabled' })
    expect(report.state).toMatchObject({ raw: 'pending_review', tone: 'warning' })
  })

  it('names the result document on the report line of a Graph N whose run produced one, without reading its state', () => {
    const nodeRun = { status: 'completed', openedAt: null, finishedAt: null, resultDocId: 'flowgate.v02.0049.0008-NR' }
    const [, report] = researchCardSlots(withFacts(GRAPH_TS, 'N', { nodeRun }))
    expect(report).toMatchObject({ id: 'flowgate.v02.0049.0008-NR', empty: false, state: null, open: 'enabled' })
  })

  it('keeps both lines without a document on a Node with no document or card lines, with no write entry', () => {
    const [instruction, report] = researchCardSlots(withFacts(SEQUENCE_TR, 'N', NO_DOCUMENT))
    expect(instruction).toMatchObject({ empty: true, emptyKey: null, open: 'none' })
    expect(report).toMatchObject({ empty: true, emptyKey: 'empty.after_run' })
    expect(instruction).not.toHaveProperty('write')
  })
})

describe('researchDocumentState', () => {
  it('takes the review status first, else the document status, and passes unknown values through as sent', () => {
    expect(researchDocumentState(null, null)).toBeNull()
    // A document being written is a neutral state: the line draws no badge for it.
    expect(researchDocumentState(null, 'draft')).toEqual({ key: 'slot_state.writing', raw: 'draft', tone: 'neutral' })
    expect(researchDocumentState(null, 'closed')).toEqual({ key: 'slot_state.closed', raw: 'closed', tone: 'neutral' })
    expect(researchDocumentState('rejected', 'open')).toEqual({ key: 'review_status.rejected', raw: 'rejected', tone: 'danger' })
    expect(researchDocumentState('wf_done', 'open')).toEqual({ key: 'review_status.wf_done', raw: 'wf_done', tone: 'neutral' })
  })
})
