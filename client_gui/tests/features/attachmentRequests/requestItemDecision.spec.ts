import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AttachmentRequestItem from '@/features/attachmentRequests/AttachmentRequestItem.vue'
import type { AttachmentRequest } from '@/features/document/api/attachmentRequests'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { DECISION_ROUTE, PENDING_RAW, REQUEST_ID, TARGET_DOC, requestOf } from '@testkit/seed/features/attachmentRequests/requestRows'
import { settle } from '@testkit/time/settle'

// The request row's decision flow: preview first, keep both by default, overwrite only when chosen, a changed target
// confirmed explicitly and never followed silently, and the locks the list puts on it.
const DECISION_PATH = `/api/v1/attachment-requests/${REQUEST_ID}/decision`

let wrapper: VueWrapper
async function mountItem(row: AttachmentRequest, props: Record<string, unknown> = {}): Promise<void> {
  ;({ wrapper } = await mountApp(AttachmentRequestItem, { props: { request: row, showTarget: true, ...props } }))
}
const find = (sel: string) => wrapper.find(`[data-test="${sel}"]`)
const decisions = () => apiFake.requests.map((request) => ({ method: request.method, path: request.path, body: request.body }))

describe('request row', () => {
  it('previews the text content as text before deciding', async () => {
    apiFake.on('GET /api/v1/attachment-requests/:id/preview', apiFake.ok({ ok: true, kind: 'text', content: '<b>not html</b>', truncated: false }))
    await mountItem(requestOf(PENDING_RAW))
    await find('ar-preview').trigger('click')
    await settle()
    expect(apiFake.sequence()).toEqual([`GET /api/v1/attachment-requests/${REQUEST_ID}/preview`])
    expect(find('ar-preview-text').text()).toBe('<b>not html</b>')
    expect(find('ar-preview-text').html()).not.toContain('<b>not')
  })

  it('approves with keep both against the shown document', async () => {
    apiFake.on(DECISION_ROUTE, apiFake.ok({ ok: true, request: { ...PENDING_RAW, status: 'approved', final_filename: 'report.md', decision: 'keep_both' } }))
    await mountItem(requestOf(PENDING_RAW))
    await find('ar-approve').trigger('click')
    await settle()
    expect(decisions()).toEqual([
      { method: 'POST', path: DECISION_PATH, body: { decision: 'approve', expected_doc_id: TARGET_DOC, conflict: 'keep_both' } },
    ])
    expect(find('ar-state').text()).toBe('승인됨')
    expect(wrapper.emitted('decided')).toHaveLength(1)
  })

  it('asks keep both or overwrite on a same-name attachment and sends the shown hash', async () => {
    apiFake.on(DECISION_ROUTE, apiFake.ok({ ok: true, request: { ...PENDING_RAW, status: 'approved', decision: 'overwrite' } }))
    await mountItem(requestOf(PENDING_RAW, { conflict: { doc_id: TARGET_DOC, filename: 'report.md', case_only: false, size: 9, content_sha256: 'c'.repeat(64) } }))
    await find('ar-approve').trigger('click')
    expect(find('ar-choice').exists()).toBe(true)
    expect((find('ar-keep-both').element as HTMLInputElement).checked).toBe(true)
    await find('ar-overwrite').setValue(true)
    await find('ar-confirm').trigger('click')
    await settle()
    expect(apiFake.requests[0].body).toEqual({
      decision: 'approve', expected_doc_id: TARGET_DOC, conflict: 'overwrite', expected_existing_sha256: 'c'.repeat(64),
    })
  })

  it('never follows a changed target silently: the person confirms the new document', async () => {
    apiFake.on(
      DECISION_ROUTE,
      httpError(409, { ok: false, error: { code: 'attachment_target_changed', details: { current_doc_id: 'fgp.v02.0001.0009-B', current_title: 'Moved' } } }),
      apiFake.ok({ ok: true, request: { ...PENDING_RAW, status: 'approved', final_doc_id: 'fgp.v02.0001.0009-B' } }),
    )
    await mountItem(requestOf(PENDING_RAW))
    await find('ar-approve').trigger('click')
    await settle()
    expect(find('ar-retarget').text()).toContain('Moved')
    await find('ar-retarget-approve').trigger('click')
    await settle()
    expect(apiFake.requests[1].body).toMatchObject({ decision: 'approve', expected_doc_id: 'fgp.v02.0001.0009-B', conflict: 'keep_both' })
  })

  it('rejects, and shows who was first when someone else decided', async () => {
    apiFake.on(DECISION_ROUTE, httpError(409, { ok: false, error: { code: 'attachment_request_already_decided' } }))
    await mountItem(requestOf(PENDING_RAW))
    await find('ar-reject').trigger('click')
    await settle()
    expect(decisions()).toEqual([{ method: 'POST', path: DECISION_PATH, body: { decision: 'reject' } }])
    expect(find('ar-error').text()).toBe('이미 다른 사람이 처리한 요청입니다.')
  })

  it('offers the decision buttons whatever the screen mode (no read-only switch)', async () => {
    await mountItem(requestOf(PENDING_RAW))
    expect(find('ar-approve').attributes('disabled')).toBeUndefined()
    expect(find('ar-reject').attributes('disabled')).toBeUndefined()
  })
})

describe('request row inside a list', () => {
  it('shows a tick box only when the list offers bulk decisions and it still waits', async () => {
    await mountItem(requestOf(PENDING_RAW), { selectable: true, selected: false })
    await find('ar-select').setValue(true)
    expect(wrapper.emitted('select')![0]).toEqual([REQUEST_ID, true])
    await wrapper.setProps({ request: requestOf(PENDING_RAW, { status: 'approved' }) })
    expect(find('ar-select').exists()).toBe(false)
  })

  it('locks its decisions and tick box when the list says so, not its preview', async () => {
    await mountItem(requestOf(PENDING_RAW), { selectable: true, selected: false, disabled: true })
    expect(find('ar-approve').attributes('disabled')).toBeDefined()
    expect(find('ar-reject').attributes('disabled')).toBeDefined()
    expect(find('ar-select').attributes('disabled')).toBeDefined()
    expect(find('ar-preview').attributes('disabled')).toBeUndefined()
  })
})
