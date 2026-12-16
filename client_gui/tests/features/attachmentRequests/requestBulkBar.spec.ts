import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AttachmentRequestBulkBar from '@/features/attachmentRequests/AttachmentRequestBulkBar.vue'
import type { AttachmentRequest } from '@/features/document/api/attachmentRequests'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { BULK_ROUTE, PENDING_RAW, TARGET_DOC, requestOf } from '@testkit/seed/features/attachmentRequests/requestRows'
import { settle } from '@testkit/time/settle'

// Approve all / reject all / the selected ones: shown from two waiting requests up, one server call with one result per
// request, a same-name request left to its own row, and the rows locked while a confirm is open or a call runs.
const IDS = ['aur_000000000000000000000001', 'aur_000000000000000000000002', 'aur_000000000000000000000003']
const BULK_PATH = '/api/v1/attachment-requests/decisions'
const CONFLICT = { doc_id: TARGET_DOC, filename: 'f0.md', case_only: false, size: 1, content_sha256: 'c'.repeat(64) }

const rows = (extra: Record<string, unknown>[] = []): AttachmentRequest[] =>
  IDS.map((id, index) => requestOf(PENDING_RAW, { request_id: id, filename: `f${index}.md`, ...(extra[index] ?? {}) }))
const done = (id: string, status: string) => ({ request_id: id, outcome: 'done', request: { ...PENDING_RAW, request_id: id, status } })

let wrapper: VueWrapper
async function mountBar(props: Record<string, unknown>): Promise<void> {
  ;({ wrapper } = await mountApp(AttachmentRequestBulkBar, { props: { selected: [], ...props } }))
}
const find = (sel: string) => wrapper.find(`[data-test="${sel}"]`)

describe('bulk approve / reject', () => {
  it('appears from two waiting requests up', async () => {
    await mountBar({ requests: rows().slice(0, 1) })
    expect(find('ar-bulk').exists()).toBe(false)
    wrapper.unmount()
    await mountBar({ requests: rows() })
    expect(find('ar-bulk-approve').text()).toBe('전체 승인 (3)')
    expect(find('ar-bulk-reject').text()).toBe('전체 반려 (3)')
  })

  it('approves all with keep both in one call, leaving a same-name request to its row', async () => {
    apiFake.on(BULK_ROUTE, apiFake.ok({ ok: true, decision: 'approve', results: [done(IDS[1], 'approved'), done(IDS[2], 'approved')], counts: { done: 2, skipped: 0, failed: 0 } }))
    await mountBar({ requests: rows([{ conflict: CONFLICT }]), expectedDocId: 'live-doc' })
    expect(find('ar-bulk-approve').text()).toBe('전체 승인 (2)')
    expect(find('ar-bulk-excluded').text()).toBe('같은 이름 1건 제외')
    await find('ar-bulk-approve').trigger('click')
    await settle()
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0].method).toBe('POST')
    expect(apiFake.requests[0].path).toBe(BULK_PATH)
    expect(apiFake.requests[0].body).toEqual({
      decision: 'approve',
      items: [{ request_id: IDS[1], expected_doc_id: 'live-doc' }, { request_id: IDS[2], expected_doc_id: 'live-doc' }],
    })
    expect(find('ar-bulk-result').text()).toBe('2건 승인')
    const [summary] = wrapper.emitted('decided')![0] as [{ done: number; results: { request: AttachmentRequest | null }[] }]
    expect(summary.done).toBe(2)
    expect(summary.results[0].request?.status).toBe('approved')
  })

  it('acts on the ticked rows only, and asks once before rejecting', async () => {
    apiFake.on(BULK_ROUTE, apiFake.ok({
      ok: true,
      decision: 'reject',
      results: [done(IDS[0], 'rejected'), { request_id: IDS[2], outcome: 'skipped', ok: false, error: { code: 'attachment_request_already_decided' } }],
    }))
    await mountBar({ requests: rows(), selected: [IDS[0], IDS[2]] })
    expect(find('ar-bulk-approve').text()).toBe('선택 승인 (2)')
    await find('ar-bulk-reject').trigger('click')
    await settle()
    expect(apiFake.requests).toEqual([])
    expect(find('ar-bulk-confirm').text()).toContain('2건을 반려할까요?')
    await find('ar-bulk-reject-yes').trigger('click')
    await settle()
    expect(apiFake.requests[0].body).toEqual({ decision: 'reject', items: [{ request_id: IDS[0] }, { request_id: IDS[2] }] })
    expect(find('ar-bulk-result').text()).toBe('1건 반려 · 1건은 개별 확인 필요')
    expect(wrapper.emitted('update:selected')!.at(-1)).toEqual([[]])
  })

  it('selects all through the header box', async () => {
    await mountBar({ requests: rows() })
    await find('ar-bulk-all').setValue(true)
    expect(wrapper.emitted('update:selected')![0]).toEqual([IDS])
  })

  it('never claims a result when the call itself failed', async () => {
    apiFake.on(BULK_ROUTE, serverError())
    await mountBar({ requests: rows() })
    await find('ar-bulk-approve').trigger('click')
    await settle()
    expect(find('ar-bulk-result').text()).toBe('처리 결과를 확인하지 못했습니다. 목록을 다시 확인해 주세요.')
    expect(wrapper.emitted('decided')![0]).toEqual([null])
  })

  it('keeps the requests the reject confirm named, whatever is ticked meanwhile', async () => {
    apiFake.on(BULK_ROUTE, apiFake.ok({ ok: true, decision: 'reject', results: [done(IDS[0], 'rejected')] }))
    await mountBar({ requests: rows(), selected: [IDS[0]] })
    await find('ar-bulk-reject').trigger('click')
    expect(find('ar-bulk-confirm').text()).toContain('1건을 반려할까요?')
    await wrapper.setProps({ selected: [] })
    expect(find('ar-bulk-confirm').text()).toContain('1건을 반려할까요?')
    await find('ar-bulk-reject-yes').trigger('click')
    await settle()
    expect(apiFake.requests[0].body).toEqual({ decision: 'reject', items: [{ request_id: IDS[0] }] })
  })

  it('locks the rows while its confirm is open, and frees them on cancel', async () => {
    await mountBar({ requests: rows() })
    expect(wrapper.emitted('update:locked')!.at(-1)).toEqual([false])
    await find('ar-bulk-reject').trigger('click')
    expect(wrapper.emitted('update:locked')!.at(-1)).toEqual([true])
    expect(find('ar-bulk-all').attributes('disabled')).toBeDefined()
    await find('ar-bulk-reject-no').trigger('click')
    expect(wrapper.emitted('update:locked')!.at(-1)).toEqual([false])
  })

  it('keeps its result shown after the list emptied', async () => {
    apiFake.on(BULK_ROUTE, apiFake.ok({ ok: true, decision: 'approve', results: IDS.map((id) => done(id, 'approved')) }))
    await mountBar({ requests: rows() })
    await find('ar-bulk-approve').trigger('click')
    await settle()
    await wrapper.setProps({ requests: [] })
    expect(find('ar-bulk-result').text()).toBe('3건 승인')
    expect(wrapper.emitted('update:visible')!.at(-1)).toEqual([true])
  })
})
