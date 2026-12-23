import { describe, expect, it } from 'vitest'
import {
  DOCUMENTS_OPERATION_KINDS,
  documentsAvailability,
  documentsErrorKey,
  documentsPrevious,
  documentsRejections,
  documentsReviewTone,
  documentsRun,
  documentsSlot,
  documentsTime,
  documentsView,
  type DocumentsDetailInput,
} from '@/features/designer/inspector/features/documents/documentsModel'
import { INSPECTOR_CARD_KINDS, INSPECTOR_OWNERSHIPS, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

// What the documents tab shows for the sequence, graph, unassigned and conflict selections before and after the read.

/** The sequence selection's document as the server answered the read. */
const SEQUENCE_DETAIL: DocumentsDetailInput = {
  docId: 'flowgate.v02.0048.0011-TR',
  typeCode: 'TR',
  seq: 11,
  title: '작업레포트 — T#1',
  status: 'open',
  docReviewStatus: 'rejected',
  revisionNo: 2,
  rejectionReason: '구조 검사 누락',
  rejectionHistory: [
    { rejectionId: 'rj_01', reason: '테스트 결과 누락', rejectedAt: '2026-10-09T14:10:00+09:00', aiResponse: '추가했습니다.' },
    { rejectionId: 'rj_02', reason: '구조 검사 누락', rejectedAt: '2026-10-09T15:00:00+09:00', aiResponse: null },
  ],
  hasAiReview: true,
}

const record = (docId: string, fields: Partial<DocumentsDetailInput> = {}) => ({
  docId,
  typeCode: 'TR',
  seq: 9,
  title: '이전 레포트',
  status: 'closed',
  docReviewStatus: 'rejected',
  revisionNo: 1,
  rejectionReason: null,
  ...fields,
})

describe('documentsView', () => {
  it('shows the Canvas values, the slot rows and the pending superseded id before the read answers', () => {
    expect(documentsView(targetOf(SELECTIONS.sequence), null, null)).toEqual({
      current: {
        docId: 'flowgate.v02.0048.0011-TR',
        typeCode: 'TR',
        seq: null,
        title: 'T#1 결과 레포트',
        reviewStatus: 'pending_review',
        reviewTone: 'warning',
        status: 'open',
        revisionNo: null,
        hasAiReview: null,
        rejectionReason: null,
      },
      slot: {
        rows: [
          { key: 'order', value: '4' },
          { key: 'type', value: 'TR' },
          { key: 'label', value: 'T#1 결과' },
          { key: 'derived_status', value: 'in_progress' },
          { key: 'wp_card', value: 'c_t1' },
        ],
        protected: false,
      },
      run: null,
      rejections: [],
      previous: [
        { docId: 'flowgate.v02.0048.0009-TR', state: 'pending', typeCode: null, seq: null, title: null, reviewStatus: null, reviewTone: 'neutral' },
      ],
    })
  })

  it('lets the read values win and lists rejections newest first once the read answers', () => {
    const view = documentsView(targetOf(SELECTIONS.sequence), SEQUENCE_DETAIL, [{ docId: 'flowgate.v02.0048.0009-TR', record: record('flowgate.v02.0048.0009-TR') }])
    expect(view?.current).toEqual({
      docId: 'flowgate.v02.0048.0011-TR',
      typeCode: 'TR',
      seq: 11,
      title: '작업레포트 — T#1',
      reviewStatus: 'rejected',
      reviewTone: 'danger',
      status: 'open',
      revisionNo: 2,
      hasAiReview: true,
      rejectionReason: '구조 검사 누락',
    })
    expect(view?.rejections).toEqual([
      { key: 'rj_02', reason: '구조 검사 누락', rejectedAt: '2026-10-09 15:00', aiResponse: null },
      { key: 'rj_01', reason: '테스트 결과 누락', rejectedAt: '2026-10-09 14:10', aiResponse: '추가했습니다.' },
    ])
    expect(view?.previous).toEqual([
      { docId: 'flowgate.v02.0048.0009-TR', state: 'ready', typeCode: 'TR', seq: 9, title: '이전 레포트', reviewStatus: 'rejected', reviewTone: 'danger' },
    ])
  })

  it('shows no slot and the node run rows on a graph card whose result is the bound document', () => {
    const view = documentsView(targetOf(SELECTIONS.graph), null, null)
    expect(view?.current).toMatchObject({ docId: 'flowgate.v02.0049.0007-TS', typeCode: 'TS', reviewStatus: 'approved', reviewTone: 'success', status: 'closed' })
    expect(view?.slot).toBeNull()
    expect(view?.run).toEqual({
      rows: [
        { key: 'status', value: 'completed' },
        { key: 'opened_at', value: '2026-10-09 01:00' },
        { key: 'finished_at', value: '2026-10-09 01:20' },
        { key: 'result_doc', value: 'flowgate.v02.0049.0007-TS' },
      ],
      resultDocId: null,
    })
    expect(view?.previous).toEqual([])
  })

  it('shows the document as the Canvas gives it and takes the last rejection reason from the read', () => {
    expect(documentsView(targetOf(SELECTIONS.unassigned), null, null)?.current).toMatchObject({ typeCode: 'R', reviewStatus: null, reviewTone: 'neutral', status: 'draft' })
    const conflict = targetOf(SELECTIONS.conflict)
    expect(documentsView(conflict, null, null)?.current).toMatchObject({ reviewStatus: 'rejected', rejectionReason: null })
    const read = { ...SEQUENCE_DETAIL, docId: conflict.docId!, typeCode: 'D', rejectionReason: null }
    expect(documentsView(conflict, read, [])?.current.rejectionReason).toBe('구조 검사 누락')
  })

  it('has no view for a node without a document', () => {
    expect(documentsView(targetOf(SELECTIONS.sequenceNoDocument), null, null)).toBeNull()
    expect(documentsView(targetOf(SELECTIONS.graphGate), null, null)).toBeNull()
  })

  it('does not show a read of another document as the target’s', () => {
    const view = documentsView(targetOf(SELECTIONS.graph), SEQUENCE_DETAIL, [])
    expect(view?.current).toMatchObject({ docId: 'flowgate.v02.0049.0007-TS', title: '테스트 지시', seq: null, hasAiReview: null })
    expect(view?.rejections).toEqual([])
    expect(view?.previous).toEqual([])
  })

  it.each([
    ['approved with an old reason', 'approved', '옛 사유', null],
    ['pending with an old reason', 'pending_review', '옛 사유', null],
    ['rejected with a reason', 'rejected', '사유', '사유'],
    ['rejected, blank reason, no history', 'rejected', '  ', null],
  ])('rejection reason: %s', (_label, status, reason, expected) => {
    const read = { ...SEQUENCE_DETAIL, docReviewStatus: status, rejectionReason: reason, rejectionHistory: [] }
    expect(documentsView(targetOf(SELECTIONS.sequence), read, [])?.current.rejectionReason).toBe(expected)
  })

  it('shows what the review says as the reason of a rejection without one', () => {
    const read = {
      ...SEQUENCE_DETAIL,
      rejectionReason: null,
      rejectionHistory: [{ rejectionId: 'rj_03', reviewId: '7', reason: '', reviewText: '보완 필요', rejectedAt: null, aiResponse: null }],
    }
    const view = documentsView(targetOf(SELECTIONS.sequence), read, [])
    expect(view?.current.rejectionReason).toBe('보완 필요')
    expect(view?.rejections).toEqual([{ key: 'rj_03', reason: '보완 필요', rejectedAt: null, aiResponse: null }])
  })

  it('falls back to the node title when the read title is empty', () => {
    expect(documentsView(targetOf(SELECTIONS.sequence), { ...SEQUENCE_DETAIL, title: ' ' }, [])?.current.title).toBe('T#1 결과 레포트')
  })
})

describe('slot, run, rejection and previous rows', () => {
  it.each([
    ['all fields', { itemId: 1, itemSeq: 2, order: 0, type: 'D', label: '설계', derivedStatus: 'done', protected: true, sourceWpCardId: 'c1' }, ['order:0', 'type:D', 'label:설계', 'derived_status:done', 'wp_card:c1'], true],
    ['empty fields dropped', { itemId: 1, itemSeq: null, order: 3, type: ' ', label: null, derivedStatus: '', protected: false, sourceWpCardId: null }, ['order:3'], false],
  ])('slot: %s', (_label, slot, rows, isProtected) => {
    const view = documentsSlot(slot)
    expect(view?.rows.map((item) => `${item.key}:${item.value}`)).toEqual(rows)
    expect(view?.protected).toBe(isProtected)
  })

  it('has no slot on a graph node', () => {
    expect(documentsSlot(null)).toBeNull()
  })

  it.each([
    ['no run', null, 'd', null],
    ['an empty run', { status: null, openedAt: null, finishedAt: null, resultDocId: null }, 'd', null],
    ['running, no result yet', { status: 'running', openedAt: '2026-10-09T01:00:00Z', finishedAt: null, resultDocId: null }, 'd', { rows: ['status:running', 'opened_at:2026-10-09 01:00'], resultDocId: null }],
    ['a result other than the bound document', { status: 'completed', openedAt: null, finishedAt: null, resultDocId: 'r2' }, 'd', { rows: ['status:completed', 'result_doc:r2'], resultDocId: 'r2' }],
  ])('run: %s', (_label, run, docId, expected) => {
    const view = documentsRun(run, docId)
    expect(view && { rows: view.rows.map((item) => `${item.key}:${item.value}`), resultDocId: view.resultDocId }).toEqual(expected)
  })

  it('lists rejections newest first, drops blank reasons and keeps keys stable without a rejection id', () => {
    expect(
      documentsRejections([
        { rejectionId: null, reason: '첫 사유', rejectedAt: 'yesterday', aiResponse: ' ' },
        { rejectionId: null, reason: ' ', rejectedAt: null, aiResponse: null },
        { rejectionId: 'r3', reason: ' 셋째 ', rejectedAt: null, aiResponse: '응답' },
      ]),
    ).toEqual([
      { key: 'r3', reason: '셋째', rejectedAt: null, aiResponse: '응답' },
      { key: '#0', reason: '첫 사유', rejectedAt: 'yesterday', aiResponse: null },
    ])
    expect(documentsRejections(null)).toEqual([])
  })

  it('keeps a rejection that came from a review even when neither has a text, and its own reason wins over the review', () => {
    expect(
      documentsRejections([
        { rejectionId: 'r1', reviewId: '7', reason: '', reviewText: null, rejectedAt: null, aiResponse: '응답' },
        { rejectionId: 'r2', reviewId: '8', reason: '고친 사유', reviewText: '검수 의견', rejectedAt: null, aiResponse: null },
      ]).map((item) => [item.key, item.reason]),
    ).toEqual([
      ['r2', '고친 사유'],
      ['r1', ''],
    ])
  })

  it('lists previous documents newest first: pending before the read, ready or missing after it', () => {
    const ids = ['p1', 'p2', 'p1']
    expect(documentsPrevious(ids, null).map((item) => `${item.docId}:${item.state}`)).toEqual(['p2:pending', 'p1:pending'])
    expect(
      documentsPrevious(ids, [
        { docId: 'p1', record: record('p1', { title: '첫 판', docReviewStatus: 'revised' }) },
        { docId: 'p2', record: null },
      ]).map((item) => [item.docId, item.state, item.title, item.reviewTone]),
    ).toEqual([
      ['p2', 'missing', null, 'neutral'],
      ['p1', 'ready', '첫 판', 'info'],
    ])
  })
})

describe('review tone, time and error key', () => {
  it.each([
    ['pending_review', 'warning'],
    ['approved', 'success'],
    ['rejected', 'danger'],
    ['revised', 'info'],
    ['wf_done', 'neutral'],
    [null, 'neutral'],
  ])('review status %s has tone %s', (status, tone) => {
    expect(documentsReviewTone(status)).toBe(tone)
  })

  it.each([
    ['2026-10-09T15:00:00+09:00', '2026-10-09 15:00'],
    ['2026-10-09T01:20:59Z', '2026-10-09 01:20'],
    ['어제', '어제'],
    ['', null],
    [null, null],
  ])('time %s is shown as %s', (value, shown) => {
    expect(documentsTime(value)).toBe(shown)
  })

  it.each([
    ['not_found', 'error.not_found'],
    ['forbidden', 'error.forbidden'],
    ['network', 'error.network'],
    ['conflict', 'error.other'],
    ['other', 'error.other'],
    [null, 'error.other'],
  ])('error kind %s has key %s', (kind, key) => {
    expect(documentsErrorKey(kind)).toBe(key)
  })
})

// The tab only views, so opening a document is a query that stays enabled on every row.

function targetWith(fields: Partial<InspectorTarget>): InspectorTarget {
  return { ...targetOf(SELECTIONS.sequence), ...fields }
}

const KIND_TYPE: Record<string, string> = {
  requirement: 'R',
  research: 'NR',
  task: 'TR',
  design: 'D',
  test: 'TSR',
  check: 'AC',
  other: 'M',
}

const OPEN_ENABLED = { open: { visible: true, enabled: true, reason: null } }

describe('documentsAvailability', () => {
  it('treats opening a document as a query operation', () => {
    expect(DOCUMENTS_OPERATION_KINDS).toEqual({ open: 'query' })
  })

  it.each(INSPECTOR_CARD_KINDS.flatMap((cardKind) => INSPECTOR_OWNERSHIPS.map((ownership) => [cardKind, ownership] as const)))(
    'card %s with ownership %s: open is enabled',
    (cardKind, ownership) => {
      expect(documentsAvailability(targetWith({ cardKind, docType: KIND_TYPE[cardKind], ownership, readOnly: ownership === 'conflict' ? 'conflict' : null }))).toEqual(OPEN_ENABLED)
    },
  )

  it.each([
    ['graph revision view (read only)', { ownership: 'graph', viewMode: 'revision', readOnly: 'revision' as const }],
    ['graph draft', { ownership: 'graph', viewMode: 'draft', readOnly: null }],
    ['unassigned revision view', { ownership: 'unassigned', viewMode: 'revision', readOnly: 'revision' as const }],
    ['unassigned draft', { ownership: 'unassigned', viewMode: 'draft', readOnly: null }],
    ['conflict revision view', { ownership: 'conflict', viewMode: 'revision', readOnly: 'conflict' as const }],
  ])('read only rows, %s: a query stays enabled with no reason', (_label, fields) => {
    expect(documentsAvailability(targetWith(fields))).toEqual(OPEN_ENABLED)
  })

  it('hides open when there is no document or no target', () => {
    const hidden = { open: { visible: false, enabled: false, reason: null } }
    expect(documentsAvailability(targetOf(SELECTIONS.sequenceNoDocument))).toEqual(hidden)
    expect(documentsAvailability(null)).toEqual(hidden)
  })
})
