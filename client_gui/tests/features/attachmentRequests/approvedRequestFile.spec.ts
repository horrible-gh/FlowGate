import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AttachmentRequestItem from '@/features/attachmentRequests/AttachmentRequestItem.vue'
import { attachmentFileKey } from '@/features/attachmentRequests/registeredFile'
import type { AttachmentRequest } from '@/features/document/api/attachmentRequests'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { APPROVED_RAW, DECISION_ROUTE, REQUEST_ID, TARGET_DOC, WAITING_FIELDS, requestOf } from '@testkit/seed/features/attachmentRequests/requestRows'
import { settle } from '@testkit/time/settle'

// An approved request row keeps [preview] and [download] after the approval, now from the attachment it became on the
// target document (its staged copy is gone, the server answers 410 for a closed request). A rejected, expired or failed
// row has no file, so no buttons.
const REGISTERED = `/api/v1/documents/${TARGET_DOC}/attachments/${encodeURIComponent('report (2).md')}`
const READ_ROUTE = 'GET /api/v1/documents/:doc/attachments/:name/read'
const FILE_ROUTE = 'GET /api/v1/documents/:doc/attachments/:name'

let wrapper: VueWrapper
async function mountItem(row: AttachmentRequest): Promise<void> {
  ;({ wrapper } = await mountApp(AttachmentRequestItem, { props: { request: row, showTarget: true } }))
}
const find = (sel: string) => wrapper.find(`[data-test="${sel}"]`)
const approved = (extra: Record<string, unknown> = {}) => requestOf(APPROVED_RAW, extra)
const waiting = () => requestOf(APPROVED_RAW, WAITING_FIELDS)
const base64Url = (text: string) => btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')

describe('an approved request row keeps preview and download', () => {
  it('shows both buttons once approved', async () => {
    await mountItem(approved())
    expect(find('ar-state').text()).toBe('승인됨')
    expect(find('ar-preview').exists()).toBe(true)
    expect(find('ar-download').exists()).toBe(true)
    expect(find('ar-approve').exists()).toBe(false)
  })

  it('keeps them on the row that has just been approved here', async () => {
    apiFake.on(DECISION_ROUTE, apiFake.ok({ ok: true, request: { ...APPROVED_RAW } }))
    await mountItem(waiting())
    expect(find('ar-preview').exists()).toBe(true)
    await find('ar-approve').trigger('click')
    await settle()
    expect(find('ar-state').text()).toBe('승인됨')
    expect(find('ar-preview').exists()).toBe(true)
    expect(find('ar-download').exists()).toBe(true)
  })

  it('previews text from the registered attachment, never from the closed request', async () => {
    apiFake.on(READ_ROUTE, apiFake.ok({ data: { kind: 'text', content: '<b>not html</b>', truncated: false } }))
    await mountItem(approved())
    await find('ar-preview').trigger('click')
    await settle()
    expect(apiFake.sequence()).toEqual([`GET ${REGISTERED}/read`])
    expect(apiFake.requests[0].query).toEqual({ mode: 'auto' })
    expect(apiFake.requests[0].path).not.toContain('/attachment-requests/')
    expect(find('ar-preview-text').text()).toBe('<b>not html</b>')
    expect(find('ar-preview-text').html()).not.toContain('<b>not')
  })

  it('shows an image from the registered attachment bytes', async () => {
    downloadCapture()
    apiFake.on(FILE_ROUTE, apiFake.ok(new Blob(['x'], { type: 'image/png' })))
    await mountItem(approved({ filename: 'shot.png', final_filename: 'shot.png', content_type: 'image/png', preview: 'image' }))
    await find('ar-preview').trigger('click')
    await settle()
    expect(apiFake.sequence()).toEqual([`GET /api/v1/documents/${TARGET_DOC}/attachments/shot.png`])
    expect(find('ar-preview-image').attributes('src')).toBe('blob:http://localhost/1')
  })

  it('opens the image preview large under its registered name, and closes back to the row', async () => {
    const page = new DOMWrapper(document.body)
    downloadCapture()
    apiFake.on(FILE_ROUTE, apiFake.ok(new Blob(['x'], { type: 'image/png' })))
    await mountItem(approved({ filename: 'shot.png', final_filename: 'shot (2).png', content_type: 'image/png', preview: 'image' }))
    await find('ar-preview').trigger('click')
    await settle()
    await find('preview-image-enlarge').trigger('click')
    await settle()
    expect(page.get('[data-test="tl-image-full"]').attributes('src')).toBe(find('ar-preview-image').attributes('src'))
    expect(page.get('[data-test="tl-image-download"]').attributes('download')).toBe('shot (2).png')
    for (const event of ['pointerdown', 'pointerup', 'click']) await page.get('[data-test="tl-image-viewer"]').trigger(event)
    await settle()
    expect(page.find('[data-test="tl-image-viewer"]').exists()).toBe(false)
    expect(find('ar-preview-image').exists()).toBe(true)
  })

  it('says it cannot be previewed (download only) for a file the server will not read inline', async () => {
    apiFake.on(READ_ROUTE, httpError(413))
    await mountItem(approved({ filename: 'big.bin', final_filename: 'big.bin', preview: null }))
    await find('ar-preview').trigger('click')
    await settle()
    expect(find('ar-preview-binary').exists()).toBe(true)
  })

  it('shows a failed read as failed, not as an empty preview', async () => {
    apiFake.on(READ_ROUTE, serverError())
    await mountItem(approved())
    await find('ar-preview').trigger('click')
    await settle()
    expect(find('ar-preview-text').exists()).toBe(false)
    expect(find('ar-preview-body').text()).toContain('미리보기')
  })

  it('downloads the registered attachment under its final (kept-both) name', async () => {
    const capture = downloadCapture()
    apiFake.on(FILE_ROUTE, apiFake.ok(new Blob(['x'])))
    await mountItem(approved())
    await find('ar-download').trigger('click')
    await settle()
    expect(apiFake.sequence()).toEqual([`GET ${REGISTERED}`])
    expect(capture.downloads.map((download) => download.filename)).toEqual(['report (2).md'])
  })

  it('carries the attachment window file key on the file name for the later link', async () => {
    await mountItem(approved())
    const key = find('ar-name').attributes('data-attachment-key')
    expect(key).toBe(base64Url(`${TARGET_DOC}\nreport (2).md`))
    expect(key).toBe(attachmentFileKey(TARGET_DOC, 'report (2).md'))
    expect(key).not.toMatch(/[+/=]/)
  })

  it('has no key on a waiting row (no attachment yet)', async () => {
    await mountItem(waiting())
    expect(find('ar-name').attributes('data-attachment-key')).toBeUndefined()
  })
})

describe('a request without a real file has no buttons', () => {
  it.each(['rejected', 'expired', 'failed'])('hides preview and download on a %s row', async (status) => {
    await mountItem(approved({ ...WAITING_FIELDS, status }))
    expect(find('ar-preview').exists()).toBe(false)
    expect(find('ar-download').exists()).toBe(false)
  })

  it('hides them on an approved row that names no registered file', async () => {
    await mountItem(approved({ final_doc_id: null, final_filename: null }))
    expect(find('ar-preview').exists()).toBe(false)
    expect(find('ar-download').exists()).toBe(false)
  })
})

describe('a waiting request still reads its staged copy', () => {
  it('previews from the request endpoint', async () => {
    apiFake.on('GET /api/v1/attachment-requests/:id/preview', apiFake.ok({ ok: true, kind: 'text', content: 'hello', truncated: false }))
    await mountItem(waiting())
    await find('ar-preview').trigger('click')
    await settle()
    expect(apiFake.sequence()).toEqual([`GET /api/v1/attachment-requests/${REQUEST_ID}/preview`])
    expect(find('ar-preview-text').text()).toBe('hello')
  })

  it('downloads from the request endpoint under the requested name', async () => {
    const capture = downloadCapture()
    apiFake.on('GET /api/v1/attachment-requests/:id/content', apiFake.ok(new Blob(['x'])))
    await mountItem(waiting())
    await find('ar-download').trigger('click')
    await settle()
    expect(apiFake.sequence()).toEqual([`GET /api/v1/attachment-requests/${REQUEST_ID}/content`])
    expect(capture.downloads.map((download) => download.filename)).toEqual(['report.md'])
  })
})
