import { describe, expect, it } from 'vitest'
import {
  ATTACHMENT_REQUEST_BULK_MAX,
  attachmentRequestDecideMany,
  attachmentRequestsErrorOf,
  toAttachmentRequest,
  toAttachmentRequestGroups,
} from '@/features/document/api/attachmentRequests'
import { apiFake } from '@testkit/network/apiFake'
import { BULK_ROUTE, PENDING_RAW, requestOf } from '@testkit/seed/features/attachmentRequests/requestRows'

// AI attachment upload requests on the wire: the normalization of a request and its chat group, the refusal kinds, and the
// size of one bulk call.
describe('attachment request wire normalization and refusals', () => {
  it('reads a request, its conflict and a chat group', () => {
    const row = requestOf(PENDING_RAW, { conflict: { doc_id: 'd', filename: 'Report.md', case_only: true, size: 3, content_sha256: 'b'.repeat(64) } })
    expect(row.filename).toBe('report.md')
    expect(row.conflict).toEqual({ docId: 'd', filename: 'Report.md', caseOnly: true, size: 3, sha256: 'b'.repeat(64) })
    const [group] = toAttachmentRequestGroups([{ id: 'run-1', run_id: 'run-1', anchor_seq: 7, anchor_position: 'after', anchor_state: 'reply', pending: 1, requests: [PENDING_RAW] }])
    expect(group.anchorSeq).toBe(7)
    expect(group.requests[0].id).toBe(PENDING_RAW.request_id)
    expect(toAttachmentRequest({ request_id: 'x' })).toBeNull()
  })

  it('maps refusals to kinds, with the changed target carried', () => {
    const error = { isAxiosError: true, response: { status: 409, data: { ok: false, error: { code: 'attachment_target_changed', message: 'm', details: { current_doc_id: 'new-doc', current_title: 'New' } } } } }
    expect(attachmentRequestsErrorOf(error)).toMatchObject({ kind: 'target_changed', currentDocId: 'new-doc', currentTitle: 'New' })
    const decided = { isAxiosError: true, response: { status: 409, data: { ok: false, error: { code: 'attachment_request_already_decided' } } } }
    expect(attachmentRequestsErrorOf(decided).kind).toBe('already_decided')
    expect(attachmentRequestsErrorOf({ isAxiosError: true, response: { status: 403, data: {} } }).kind).toBe('forbidden')
  })

  it('sends large selections in chunks the server accepts', async () => {
    apiFake.on(BULK_ROUTE, apiFake.ok({ ok: true, results: [] }))
    const items = Array.from({ length: ATTACHMENT_REQUEST_BULK_MAX + 20 }, (_, index) => ({ id: `aur_${String(index).padStart(24, '0')}` }))
    await attachmentRequestDecideMany('reject', items)
    expect(apiFake.requests).toHaveLength(2)
    expect((apiFake.requests[0].body as { items: unknown[] }).items).toHaveLength(ATTACHMENT_REQUEST_BULK_MAX)
    expect((apiFake.requests[1].body as { items: unknown[] }).items).toHaveLength(20)
  })
})
