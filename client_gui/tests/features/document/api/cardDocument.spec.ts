import { describe, expect, it } from 'vitest'
import {
  cardDocumentPath,
  cardDocumentRead,
  cardDocumentRevise,
  cardDocumentRevisionPath,
  cardDocumentStructuredRead,
  cardDocumentConfirmRevision,
  toCardDocumentSnapshot,
  type CardDocumentContext,
} from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'

// The card document transport: the /api/v2 card coordinates, the exact request bodies (whole body, TS cases, TS brief),
// the validated success and the structured read. No v1 path is ever used.

const CTX: CardDocumentContext = {
  projectId: 'flowgate',
  flowId: 'flowgate.v02.0127',
  nodeKey: 'gn a/1',
  ownerSlot: 'instruction',
  openedDocId: 'flowgate.v02.0127.0030-TS',
}
const BASE = '/api/v2/flows/flowgate.v02.0127/nodes/gn%20a%2F1/slots/instruction/document'
const BASE_ROUTE = '/api/v2/flows/:flow/nodes/:node/slots/:slot/document'

describe('paths and bodies', () => {
  it('every call goes to the card coordinates under /api/v2, escaped', () => {
    expect(cardDocumentPath(CTX)).toBe(BASE)
    expect(cardDocumentRevisionPath(CTX)).toBe(BASE + '/revisions')
    expect(cardDocumentRevisionPath(CTX, { kind: 'ts_spec', cases: [] })).toBe(BASE + '/test-spec/revisions')
    expect(cardDocumentRevisionPath(CTX, { kind: 'ts_brief', text: '' })).toBe(BASE + '/test-brief/revisions')
    expect(cardDocumentPath(CTX)).not.toContain('/api/v1')
  })

  it('reads the snapshot: an empty string stays a readable body, an unreadable body carries no text', async () => {
    const route = apiFake.on(`GET ${BASE_ROUTE}`, apiFake.ok({ ok: true, doc_id: 'd', revision_no: 3, updated_at: 'u', body_state: 'readable', content: '', line: { slot: 'instruction' } }))
    await expect(cardDocumentRead(CTX)).resolves.toMatchObject({ docId: 'd', revisionNo: 3, content: '', bodyState: 'readable' })
    expect(route.requests[0]!.path).toBe(BASE)
    expect(toCardDocumentSnapshot({ doc_id: 'd', revision_no: 1, body_state: 'read_error', content: 'ignored' }).content).toBeNull()
    expect(() => toCardDocumentSnapshot({ doc_id: 'd', revision_no: '1', body_state: 'readable', content: '' })).toThrow()
    expect(() => toCardDocumentSnapshot({ doc_id: 'd', revision_no: 1, body_state: 'readable', content: 5 })).toThrow()
  })

  it('whole-body revise sends exactly expected_doc_id / expected_revision / content / idempotency_key', async () => {
    const route = apiFake.on(`POST ${BASE_ROUTE}/revisions`, apiFake.ok({ ok: true }))
    await cardDocumentRevise(CTX, { expectedDocId: 'd', expectedRevision: 5, content: '본문', idempotencyKey: 'k-1' })
    expect(route.requests[0]!.path).toBe(BASE + '/revisions')
    expect(route.requests[0]!.body).toEqual({ expected_doc_id: 'd', expected_revision: 5, idempotency_key: 'k-1', content: '본문' })
  })

  it('TS cases send the cases array with title / intro / locale only when present; the brief sends text', async () => {
    const spec = apiFake.on(`POST ${BASE_ROUTE}/test-spec/revisions`, apiFake.ok({ ok: true }))
    const brief = apiFake.on(`POST ${BASE_ROUTE}/test-brief/revisions`, apiFake.ok({ ok: true }))
    await cardDocumentRevise(CTX, { expectedDocId: 'd', expectedRevision: 5, idempotencyKey: 'k-2', command: { kind: 'ts_spec', cases: [{ case_id: 'TC-1' }], title: 'Keep H1' } })
    await cardDocumentRevise(CTX, { expectedDocId: 'd', expectedRevision: 6, idempotencyKey: 'k-3', command: { kind: 'ts_spec', cases: [] } })
    await cardDocumentRevise(CTX, { expectedDocId: 'd', expectedRevision: 6, idempotencyKey: 'k-4', command: { kind: 'ts_brief', text: '지시' } })
    expect(spec.requests.map((request) => request.body)).toEqual([
      { expected_doc_id: 'd', expected_revision: 5, idempotency_key: 'k-2', cases: [{ case_id: 'TC-1' }], title: 'Keep H1' },
      { expected_doc_id: 'd', expected_revision: 6, idempotency_key: 'k-3', cases: [] },
    ])
    expect(brief.requests[0]!.body).toEqual({ expected_doc_id: 'd', expected_revision: 6, idempotency_key: 'k-4', text: '지시' })
  })

  it('the structured read is the same snapshot plus the server projection (null when unreadable)', async () => {
    const brief = apiFake.on(`GET ${BASE_ROUTE}/test-brief`, apiFake.ok({ doc_id: 'd', revision_no: 2, body_state: 'readable', content: 'x', line: {}, projection: { text: 'brief' } }))
    await expect(cardDocumentStructuredRead(CTX, 'ts_brief')).resolves.toMatchObject({ revisionNo: 2, projection: { text: 'brief' } })
    expect(brief.requests[0]!.path).toBe(BASE + '/test-brief')

    const spec = apiFake.on(`GET ${BASE_ROUTE}/test-spec`, apiFake.ok({ doc_id: 'd', revision_no: 2, body_state: 'file_not_found', content: null, line: {}, projection: null }))
    await expect(cardDocumentStructuredRead(CTX, 'ts_spec')).resolves.toMatchObject({ content: null, projection: null })
    expect(spec.requests[0]!.path).toBe(BASE + '/test-spec')
  })
})

describe('a success is judged by its fields, not by the HTTP status', () => {
  const ok = { ok: true, doc_id: 'd', revision_no: 6, updated_at: 'u', replayed: false, line: {} }

  it('accepts exactly expected+1 of the same document with updated_at, replayed and line', () => {
    expect(cardDocumentConfirmRevision(ok, 'd', 5)).toEqual({ docId: 'd', revisionNo: 6, updatedAt: 'u', replayed: false, line: {} })
    expect(cardDocumentConfirmRevision({ ...ok, replayed: true }, 'd', 5)?.replayed).toBe(true)
  })

  it('accepts an unchanged save at the expected revision itself, only when it says unchanged', () => {
    expect(cardDocumentConfirmRevision({ ...ok, revision_no: 5, unchanged: true }, 'd', 5))
      .toEqual({ docId: 'd', revisionNo: 5, updatedAt: 'u', replayed: false, line: {}, unchanged: true })
    expect(cardDocumentConfirmRevision({ ...ok, revision_no: 5 }, 'd', 5)).toBeNull()
    expect(cardDocumentConfirmRevision({ ...ok, unchanged: true }, 'd', 5)).toBeNull()
  })

  it.each([
    ['not ok', { ...ok, ok: false }], ['another document', { ...ok, doc_id: 'e' }], ['revision +2', { ...ok, revision_no: 7 }],
    ['revision as a string', { ...ok, revision_no: '6' }], ['no updated_at', { ...ok, updated_at: '' }],
    ['replayed not a boolean', { ...ok, replayed: 1 }], ['no line', { ...ok, line: undefined }], ['empty body', {}], ['not an object', 'ok'],
  ])('refuses a success whose %s', (_name, raw) => {
    expect(cardDocumentConfirmRevision(raw, 'd', 5)).toBeNull()
  })
})
