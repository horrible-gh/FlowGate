import { describe, expect, it } from 'vitest'
import { documentDetailRead, documentErrorOf, documentRelationsRead, toDocumentDetail } from '@/features/document'
import { getRetryDelayMs } from '@shared/api'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError, networkError, notFound } from '@testkit/network/httpErrors'

// The documents tab's reads: the v0.1 document response (snake_case, rejection history and AI review extras)
// becomes a DocumentDetail, and superseded documents are read one by one, a failed one answered as missing
// without failing the others.

/** A rejected v0.1 document as the server sends it: the documents row plus workflow and review extras. */
const RESPONSE = {
  id: 912,
  doc_id: 'flowgate.v02.0048.0011-TR',
  project_id: 'flowgate',
  module: 'v02',
  group_id: 'flowgate.v02.0048',
  type_code: 'TR',
  seq: 11,
  title: '작업레포트 — T#1',
  status: 'open',
  target_id: 'flowgate.v02.0048.0010-T',
  triggered_by: 'flowgate.v02.0048.0001-R',
  superseded_by: null,
  doc_review_status: 'rejected',
  revision_no: 2,
  rejection_reason: '구조 검사 누락',
  rejection_history: [
    {
      rejection_id: 'rj_01',
      reason: '테스트 결과 누락',
      rejected_at: '2026-10-09T14:10:00+09:00',
      rejected_by: 'u1',
      ai_response: '테스트 결과를 추가했습니다.',
      responded_at: '2026-10-09T14:30:00+09:00',
      response_recorded_by: 'ai',
      response_revision_no: 1,
      rejection_provider: null,
      response_provider: null,
    },
    {
      rejection_id: 'rj_02',
      reason: '구조 검사 누락',
      rejected_at: '2026-10-09T15:00:00+09:00',
      rejected_by: 'u1',
      ai_response: null,
      responded_at: null,
      response_recorded_by: null,
      response_revision_no: null,
      review_id: 77,
      rejection_provider: { ai_run_id: 'run_9' },
      response_provider: null,
    },
  ],
  workflow_steps: ['R', 'WP', 'T', 'TR'],
  updated_at: '2026-10-09T15:00:00+09:00',
  download_available: true,
  ai_review: { id: 77, verdict: 'reject' },
  ai_review_history: [{ id: 77, verdict: 'reject' }],
  test_run: null,
  test_run_history: [],
  group_test_run: { active: false, run_id: null, doc_id: null, status: null },
}

// The shared GET retries a network failure once per delay of getRetryDelayMs; under fixedRandom the delays have no jitter.
const retryWait = (): number => [0, 1, 2, 3, 4].reduce((total, attempt) => total + getRetryDelayMs(attempt), 0)

describe('toDocumentDetail', () => {
  it('takes the header fields, the rejection history (as stored, oldest first) and AI review existence', () => {
    expect(toDocumentDetail(RESPONSE)).toEqual({
      docId: 'flowgate.v02.0048.0011-TR',
      projectId: 'flowgate',
      groupId: 'flowgate.v02.0048',
      typeCode: 'TR',
      seq: 11,
      title: '작업레포트 — T#1',
      status: 'open',
      docReviewStatus: 'rejected',
      revisionNo: 2,
      rejectionReason: '구조 검사 누락',
      supersededBy: null,
      updatedAt: '2026-10-09T15:00:00+09:00',
      rejectionHistory: [
        { rejectionId: 'rj_01', reviewId: null, reason: '테스트 결과 누락', reviewText: null, rejectedAt: '2026-10-09T14:10:00+09:00', rejectedBy: 'u1', aiResponse: '테스트 결과를 추가했습니다.' },
        { rejectionId: 'rj_02', reviewId: '77', reason: '구조 검사 누락', reviewText: null, rejectedAt: '2026-10-09T15:00:00+09:00', rejectedBy: 'u1', aiResponse: null },
      ],
      hasAiReview: true,
    })
  })

  it.each([
    ['no review at all', { ai_review: null, ai_review_history: [] }, false],
    ['history only', { ai_review: null, ai_review_history: [{ id: 1 }] }, true],
    ['latest only', { ai_review: { id: 1 } }, true],
    ['fields missing', {}, false],
    ['wrongly typed', { ai_review: 'yes', ai_review_history: 'many' }, false],
  ])('AI review existence when %s', (_label, extras, expected) => {
    expect(toDocumentDetail({ doc_id: 'd', ...extras }).hasAiReview).toBe(expected)
  })

  it('a history that is missing or not a list is empty; an item without a reason (or not an object) is dropped', () => {
    expect(toDocumentDetail({ doc_id: 'd' }).rejectionHistory).toEqual([])
    expect(toDocumentDetail({ doc_id: 'd', rejection_history: '[{"reason":"x"}]' }).rejectionHistory).toEqual([])
    expect(
      toDocumentDetail({ doc_id: 'd', rejection_history: [null, 'x', { reason: '' }, { reason: 3 }, { reason: '사유', rejected_at: 5 }] }).rejectionHistory,
    ).toEqual([{ rejectionId: null, reviewId: null, reason: '사유', reviewText: null, rejectedAt: null, rejectedBy: null, aiResponse: null }])
  })

  const FINDINGS = [{ locus: '§2', note: '테스트 누락' }, { note: '오타' }]
  it.each([
    ['the comment', 7, { id: 7, comment: '보완 필요', findings: FINDINGS }, '보완 필요'],
    ['the comment when the ids differ in type', '7', { id: 7, comment: '보완 필요', findings: [] }, '보완 필요'],
    ['the findings when there is no comment', 7, { id: 7, comment: null, findings: FINDINGS }, '§2 — 테스트 누락\n오타'],
    ['nothing when the read has no such review', 7, { id: 8, comment: '다른 검수' }, null],
  ])('a rejection without a reason is kept and carries what its review says: %s', (_label, reviewId, review, expected) => {
    const detail = toDocumentDetail({ doc_id: 'd', ai_review_history: [null, review], rejection_history: [{ rejection_id: 'r1', review_id: reviewId, reason: '' }] })
    expect(detail.rejectionHistory).toMatchObject([{ rejectionId: 'r1', reviewId: '7', reason: '', reviewText: expected }])
  })

  it('a response without doc_id is refused', () => {
    expect(() => toDocumentDetail({ title: 'x' })).toThrow('document response without doc_id')
    expect(() => toDocumentDetail(null)).toThrow()
  })
})

describe('documentDetailRead', () => {
  it('reads GET /api/v1/documents/{doc_id} (encoded) and normalizes the answer', async () => {
    const route = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok(RESPONSE))
    const detail = await documentDetailRead('flowgate.v02.0048.0011-TR')
    expect(route.requests[0]!.path).toBe('/api/v1/documents/flowgate.v02.0048.0011-TR')
    expect(detail.rejectionHistory).toHaveLength(2)

    const encoded = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ doc_id: 'a/b c' }))
    await documentDetailRead('a/b c')
    expect(encoded.requests[0]!.path).toBe('/api/v1/documents/a%2Fb%20c')
  })

  it.each([
    ['not_found', 404, notFound('x')],
    ['forbidden', 403, forbidden('x')],
    ['conflict', 409, httpError(409, { detail: { code: 'GROUP_DISPOSED' } })],
  ])('a failed read of kind %s is thrown as it is', async (kind, status, reply) => {
    apiFake.on('GET /api/v1/documents/:doc_id', reply)
    const thrown = await documentDetailRead('d').catch((failure: unknown) => failure)
    expect(thrown).toMatchObject({ response: { status } })
    expect(documentErrorOf(thrown)).toMatchObject({ kind, status })
  })

  it('a network failure is retried by the shared GET, then thrown as it is', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    apiFake.on('GET /api/v1/documents/:doc_id', networkError())
    const failure = documentDetailRead('d').catch((thrown: unknown) => thrown)
    await clock.advance(retryWait())
    await settle()
    const thrown = await failure
    expect(thrown).toMatchObject({ isAxiosError: true })
    expect(documentErrorOf(thrown)).toMatchObject({ kind: 'network', status: null })
    await restoreConnection(clock)
  })
})

describe('documentRelationsRead', () => {
  it('reads each id once, in the given order, and answers a failed read as missing with its error', async () => {
    const route = apiFake.on('GET /api/v1/documents/:doc_id', (request) => {
      const docId = decodeURIComponent(request.path.split('/').pop() ?? '')
      if (docId.endsWith('0007-TR')) return notFound('gone')
      return apiFake.ok({
        doc_id: docId,
        type_code: 'TR',
        seq: Number(docId.slice(-6, -3)),
        title: `rev of ${docId}`,
        doc_review_status: 'rejected',
      })
    })
    const relations = await documentRelationsRead(['flowgate.v02.0048.0005-TR', 'flowgate.v02.0048.0007-TR', 'flowgate.v02.0048.0005-TR', ''])
    expect(route.requests).toHaveLength(2)
    expect(relations.map((relation) => [relation.docId, relation.record?.title ?? null])).toEqual([
      ['flowgate.v02.0048.0005-TR', 'rev of flowgate.v02.0048.0005-TR'],
      ['flowgate.v02.0048.0007-TR', null],
    ])
    expect(relations[0]!.error).toBeNull()
    expect(documentErrorOf(relations[1]!.error)).toMatchObject({ kind: 'not_found', status: 404 })
    expect(relations[0]!.record).toMatchObject({ typeCode: 'TR', seq: 5, docReviewStatus: 'rejected' })
  })

  it('reads nothing for no ids', async () => {
    const route = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ doc_id: 'x' }))
    expect(await documentRelationsRead([])).toEqual([])
    expect(route.requests).toHaveLength(0)
  })

  it('never throws even when every read fails with a network error', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    apiFake.on('GET /api/v1/documents/:doc_id', networkError())
    apiFake.on('GET /auth/connection-check', networkError())
    const pending = documentRelationsRead(['a', 'b'])
    await clock.advance(retryWait() * 2)
    await settle()
    const relations = await pending
    expect(relations.map((relation) => [relation.docId, relation.record, documentErrorOf(relation.error).kind])).toEqual([
      ['a', null, 'network'],
      ['b', null, 'network'],
    ])
    await restoreConnection(clock)
  })
})
