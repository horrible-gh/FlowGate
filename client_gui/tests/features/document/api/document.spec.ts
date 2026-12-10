import { describe, expect, it } from 'vitest'
import { documentErrorOf, documentRead, toDocumentRecord } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'

// The single document read and the common error reading of the document feature: the v0.1 document response
// (snake_case, the documents row plus workflow and review extras) becomes a DocumentRecord, a read goes to the
// v0.1 document path, a failed read is thrown as it is, and a failed call is read as status, code and kind only.

/** A v0.1 document response as the server sends it: the documents row plus the workflow extras. */
const RESPONSE = {
  id: 912,
  doc_id: 'flowgate.v02.0048.0011-TR',
  project_id: 'flowgate',
  module: 'v02',
  group_id: 'flowgate.v02.0048',
  sub_group_id: null,
  type_code: 'TR',
  seq: 11,
  title: '작업레포트 — T#1',
  file_path: 'documents/flowgate/main/v02/0048/0011-TR_document.md',
  status: 'open',
  owner_id: '4d96c7c2-c0be-4f4e-8594-bd65d2a8fa39',
  target_id: 'flowgate.v02.0048.0010-T',
  triggered_by: 'flowgate.v02.0048.0001-R',
  superseded_by: null,
  doc_review_status: 'rejected',
  revision_no: 1,
  rejection_reason: '구조 검사 누락',
  rejection_history: [{ reason: '구조 검사 누락', rejected_at: '2026-10-09T15:00:00+09:00' }],
  workflow_steps: ['R', 'WP', 'T', 'TR'],
  created_at: '2026-10-09T14:00:00+09:00',
  updated_at: '2026-10-09T15:00:00+09:00',
  download_available: true,
  ai_review: null,
  ai_review_history: [],
  test_run: null,
  test_run_history: [],
  group_test_run: null,
}

describe('toDocumentRecord', () => {
  it('takes the header fields of the real response, camelCase', () => {
    expect(toDocumentRecord(RESPONSE)).toEqual({
      docId: 'flowgate.v02.0048.0011-TR',
      projectId: 'flowgate',
      groupId: 'flowgate.v02.0048',
      typeCode: 'TR',
      seq: 11,
      title: '작업레포트 — T#1',
      status: 'open',
      docReviewStatus: 'rejected',
      revisionNo: 1,
      rejectionReason: '구조 검사 누락',
      supersededBy: null,
      updatedAt: '2026-10-09T15:00:00+09:00',
    })
  })

  it('missing, empty or wrongly typed fields are null (an unknown status stays as sent)', () => {
    expect(
      toDocumentRecord({ doc_id: 'd', title: 7, seq: '3', revision_no: 1.5, status: '', doc_review_status: 'wf_done', group_id: null }),
    ).toEqual({
      docId: 'd',
      projectId: null,
      groupId: null,
      typeCode: null,
      seq: null,
      title: '',
      status: null,
      docReviewStatus: 'wf_done',
      revisionNo: null,
      rejectionReason: null,
      supersededBy: null,
      updatedAt: null,
    })
  })

  it('a response without doc_id is refused', () => {
    expect(() => toDocumentRecord({ title: 'x' })).toThrow()
    expect(() => toDocumentRecord(null)).toThrow()
    expect(() => toDocumentRecord('<html>')).toThrow()
  })
})

describe('documentRead', () => {
  it('GETs the v0.1 document path with the doc id encoded and normalizes the answer', async () => {
    const route = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok(RESPONSE))
    await expect(documentRead('flowgate.v02.0048.0011-TR')).resolves.toMatchObject({
      docId: 'flowgate.v02.0048.0011-TR',
      docReviewStatus: 'rejected',
    })
    expect(route.requests.map((request) => request.path)).toEqual(['/api/v1/documents/flowgate.v02.0048.0011-TR'])

    const encoded = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ ...RESPONSE, doc_id: 'a b/c' }))
    await documentRead('a b/c')
    expect(encoded.requests.map((request) => request.path)).toEqual(['/api/v1/documents/a%20b%2Fc'])
  })

  it('throws the transport error as it is', async () => {
    apiFake.on('GET /api/v1/documents/:doc_id', notFound('Document not found: x'))
    const thrown = await documentRead('x').catch((failure: unknown) => failure)
    expect(thrown).toMatchObject({ response: { status: 404, data: { detail: 'Document not found: x' } } })
    expect(documentErrorOf(thrown)).toMatchObject({ kind: 'not_found', status: 404 })
  })
})

describe('documentErrorOf', () => {
  const http = (status: number, data: unknown = {}) => ({ isAxiosError: true, response: { status, data } })

  it.each([
    [http(409, { detail: { code: 'DOCUMENT_NOT_MUTABLE', message: 'AI 실행 중' } }), { kind: 'conflict', status: 409, code: 'DOCUMENT_NOT_MUTABLE' }],
    [http(409, { error: { code: 'GROUP_AI_RUN_LOCKED' } }), { kind: 'conflict', status: 409, code: 'GROUP_AI_RUN_LOCKED' }],
    [http(403, { detail: 'Permission denied' }), { kind: 'forbidden', status: 403, code: null }],
    [http(404, { detail: 'Document not found: x' }), { kind: 'not_found', status: 404, code: null }],
    [http(500), { kind: 'other', status: 500, code: null }],
    [{ isAxiosError: true, request: {} }, { kind: 'network', status: null, code: null }],
    [new Error('document response without doc_id'), { kind: 'other', status: null, code: null }],
  ])('maps a failed call to its kind, status and code (case %#: %j)', (error, expected) => {
    expect(documentErrorOf(error)).toEqual(expected)
  })
})
