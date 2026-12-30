import { describe, expect, it } from 'vitest'
import {
  reviewActivityRead,
  reviewApprove,
  reviewDocumentRead,
  reviewErrorOf,
  reviewGroupParts,
  reviewReject,
  reviewRunStart,
  toReviewActivity,
  toReviewTransitionResult,
} from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// The header actions' calls, all existing endpoints: the approve and reject transitions, the single AI run start, the
// group's live run, and the document's review state. Refusals are read by kind, status and code and thrown as they are.

const DOC = 'flowgate.v02.0048.0011-TR'
const TRANSITION = 'POST /api/v1/documents/:doc_id/review_transitions/:action'

/** The documents row as review_transitions returns it under `document` (trimmed). */
const ROW = {
  id: 912,
  doc_id: DOC,
  project_id: 'flowgate',
  group_id: 'flowgate.v02.0048',
  type_code: 'TR',
  seq: 11,
  title: '작업레포트 — T#1',
  status: 'open',
  doc_review_status: 'approved',
  revision_no: 2,
  rejection_reason: null,
  superseded_by: null,
  updated_at: '2026-10-09T18:00:00+09:00',
}

describe('review_transitions approve and reject', () => {
  it('approve posts to the document path with an empty body and reads the document and the TR commit', async () => {
    const route = apiFake.on(TRANSITION, apiFake.ok({
      document: ROW,
      tr_commit: { committed: true, commit: '0123456789abcdef', subject: 'feat(x): y', skipped_reason: null, artifacts: [] },
    }))
    const result = await reviewApprove(DOC)
    expect(route.requests[0]!.path).toBe('/api/v1/documents/flowgate.v02.0048.0011-TR/review_transitions/approve')
    expect(route.requests[0]!.body).toEqual({})
    expect(result.document).toMatchObject({ docId: DOC, docReviewStatus: 'approved', typeCode: 'TR', revisionNo: 2 })
    expect(result.trCommit).toEqual({ committed: true, commit: '0123456789abcdef', subject: 'feat(x): y', skippedReason: null })
  })

  it('a non-TR approval has no tr_commit key', async () => {
    apiFake.on(TRANSITION, apiFake.ok({ document: { ...ROW, type_code: 'D' } }))
    expect((await reviewApprove(DOC)).trCommit).toBeNull()
  })

  it('a skipped TR commit keeps the server reason', () => {
    const result = toReviewTransitionResult({ document: ROW, tr_commit: { committed: false, commit: null, subject: null, skipped_reason: 'git_inactive' } })
    expect(result.trCommit).toEqual({ committed: false, commit: null, subject: null, skippedReason: 'git_inactive' })
  })

  it('reject posts the reason as comment', async () => {
    const route = apiFake.on(TRANSITION, apiFake.ok({ document: { ...ROW, doc_review_status: 'rejected', rejection_reason: '근거 부족' } }))
    const result = await reviewReject(DOC, '근거 부족')
    expect(route.requests[0]!.path).toBe('/api/v1/documents/flowgate.v02.0048.0011-TR/review_transitions/reject')
    expect(route.requests[0]!.body).toEqual({ comment: '근거 부족' })
    expect(result.document).toMatchObject({ docReviewStatus: 'rejected', rejectionReason: '근거 부족' })
  })

  it('encodes the doc_id in the path', async () => {
    const route = apiFake.on(TRANSITION, apiFake.ok({ document: { ...ROW, doc_id: 'p.m.0001-R' } }))
    await reviewApprove('p.m.0001-R')
    await reviewApprove('a b/c')
    expect(route.requests.map((request) => request.path)).toEqual([
      '/api/v1/documents/p.m.0001-R/review_transitions/approve',
      '/api/v1/documents/a%20b%2Fc/review_transitions/approve',
    ])
  })

  it('throws the transport error as it is', async () => {
    apiFake.on(TRANSITION, httpError(409, { detail: 'Invalid review transition' }))
    await expect(reviewReject(DOC, 'x')).rejects.toMatchObject({ response: { status: 409, data: { detail: 'Invalid review transition' } } })
  })

  it('an answer without a document is an error', () => {
    expect(() => toReviewTransitionResult({ ok: true })).toThrow()
  })
})

describe('ai-invoke start and active', () => {
  it('splits the Flow id into project / module / group', () => {
    expect(reviewGroupParts('flowgate.v02.0048')).toEqual({ project: 'flowgate', module: 'v02', group: '0048' })
    expect(reviewGroupParts('test2.default.0042')).toEqual({ project: 'test2', module: 'default', group: '0042' })
    expect(reviewGroupParts('flowgate')).toBeNull()
    expect(reviewGroupParts('a..b')).toBeNull()
  })

  it.each(['edit', 'rework'] as const)('run start (%s) sends one single run on the document', async (scope) => {
    const route = apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'run_42', status: 'running', group_id: 'flowgate.v02.0048', doc_ref: DOC }))
    const run = await reviewRunStart({ groupId: 'flowgate.v02.0048', docId: DOC, scope })
    expect(route.requests[0]!.body).toEqual({
      project: 'flowgate',
      module: 'v02',
      group: '0048',
      doc_ref: DOC,
      action_scope: scope,
      mode: 'single',
    })
    expect(run).toEqual({ runId: 'run_42', status: 'running' })
  })

  it('run start refuses a Flow id that is not a group id, without a request', async () => {
    const route = apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true }))
    await expect(reviewRunStart({ groupId: 'flowgate', docId: DOC, scope: 'edit' })).rejects.toThrow()
    expect(route.requests).toHaveLength(0)
  })

  it('active reads the group run', async () => {
    const route = apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ ok: true, run_id: 'run_42', status: 'running', active: true, group_id: 'flowgate.v02.0048', doc_ref: DOC }))
    const activity = await reviewActivityRead('flowgate.v02.0048')
    expect(route.requests[0]!.query).toEqual({ group_id: 'flowgate.v02.0048' })
    expect(activity).toEqual({ active: true, runId: 'run_42', status: 'running', docRef: DOC, actionScope: null, mutationLocked: false })
  })

  it('no run, or a finished one, is not active', () => {
    expect(toReviewActivity({ ok: true, active: false, group_id: 'g' })).toEqual({ active: false, runId: null, status: null, docRef: null, actionScope: null, mutationLocked: false })
    expect(toReviewActivity({ active: true, run_id: 'r', status: 'finished' }).active).toBe(false)
    expect(toReviewActivity(null).active).toBe(false)
  })

  it('the write lock is the server mutation_locked, apart from a live run', () => {
    expect(toReviewActivity({ active: true, status: 'running', doc_ref: 'g.0009-CH', mutation_locked: false })).toMatchObject({ active: true, mutationLocked: false })
    expect(toReviewActivity({ active: false, mutation_locked: true }).mutationLocked).toBe(true)
    expect(toReviewActivity({ active: true, status: 'running', mutation_locked: 'yes' }).mutationLocked).toBe(false)
  })

  it.each(['new', 'edit', 'rework', 'review', 'chat'])('retains activity action scope %s', (scope) => {
    expect(toReviewActivity({ active: true, status: 'running', doc_ref: DOC, action_scope: scope }).actionScope).toBe(scope)
  })
})

describe('document review state', () => {
  it('reads the document and its group_disposed flag', async () => {
    const route = apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ ...ROW, doc_review_status: 'pending_review', group_disposed: true, is_editable: false }))
    const read = await reviewDocumentRead(DOC)
    expect(route.requests[0]!.path).toBe('/api/v1/documents/flowgate.v02.0048.0011-TR')
    expect(read.record).toMatchObject({ docId: DOC, docReviewStatus: 'pending_review' })
    expect(read.groupDisposed).toBe(true)
  })

  it('a live group (or no flag) is not disposed', async () => {
    apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ ...ROW, group_disposed: false }), apiFake.ok(ROW))
    expect((await reviewDocumentRead(DOC)).groupDisposed).toBe(false)
    expect((await reviewDocumentRead(DOC)).groupDisposed).toBe(false)
  })
})

describe('the documents a kind change handed over', () => {
  it.each([
    ['in the order sent', ['p.m.0001.0002-B', 'p.m.0001.0001-R'], ['p.m.0001.0002-B', 'p.m.0001.0001-R']],
    ['without what is not an id', ['p.m.0001.0001-R', null, 3, ''], ['p.m.0001.0001-R']],
    ['none when the server sends none', undefined, []],
  ])('reads them %s', async (_label, sent, read) => {
    apiFake.on('GET /api/v1/documents/:doc_id', apiFake.ok({ ...ROW, converted_predecessors: sent }))
    expect((await reviewDocumentRead(DOC)).predecessorDocIds).toEqual(read)
  })
})

describe('reviewErrorOf', () => {
  const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })

  it.each([
    ['423 mutation policy envelope (AI run owns the group)', axiosError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'x', run_live: true } }), { kind: 'running', status: 423, code: 'GROUP_AI_RUN_LOCKED' }],
    ['423 without a code (locked group)', axiosError(423, { detail: 'locked' }), { kind: 'running', status: 423, code: null }],
    ['409 ai-invoke flat run_in_progress', axiosError(409, { code: 'run_in_progress', message: 'x' }), { kind: 'running', status: 409, code: 'run_in_progress' }],
    ['409 group_disposed detail string', axiosError(409, { detail: 'group_disposed: d belongs to a disposed group' }), { kind: 'disposed', status: 409, code: null }],
    ['409 transition detail string', axiosError(409, { detail: "Invalid review transition: doc_review_status='approved' + action='approve'" }), { kind: 'conflict', status: 409, code: null }],
    ['409 ai-invoke flat other code', axiosError(409, { code: 'no_enabled_provider', message: 'x' }), { kind: 'conflict', status: 409, code: 'no_enabled_provider' }],
    ['403', axiosError(403, { detail: 'Insufficient permissions' }), { kind: 'forbidden', status: 403, code: null }],
    ['403 ai-invoke permission_denied', axiosError(403, { code: 'permission_denied' }), { kind: 'forbidden', status: 403, code: 'permission_denied' }],
    ['404', axiosError(404, { detail: 'Document not found' }), { kind: 'not_found', status: 404, code: null }],
    ['422 validation_failed', axiosError(422, { code: 'validation_failed', errors: [] }), { kind: 'invalid', status: 422, code: 'validation_failed' }],
    ['400', axiosError(400, { detail: 'Comment required' }), { kind: 'invalid', status: 400, code: null }],
    ['500', axiosError(500, {}), { kind: 'other', status: 500, code: null }],
    ['no answer', { isAxiosError: true, message: 'Network Error' }, { kind: 'network', status: null, code: null }],
    ['not a transport error', new Error('not a group id'), { kind: 'other', status: null, code: null }],
  ])('%s', (_label, error, expected) => {
    expect(reviewErrorOf(error)).toEqual(expected)
  })
})
