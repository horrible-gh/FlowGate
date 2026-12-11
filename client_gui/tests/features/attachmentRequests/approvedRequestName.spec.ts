import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AttachmentRequestItem from '@/features/attachmentRequests/AttachmentRequestItem.vue'
import { attachmentFileKey } from '@/features/attachmentRequests/registeredFile'
import type { AttachmentRequest } from '@/features/document/api/attachmentRequests'
import { registerAttachmentFocus } from '@/features/flowAttachments/focus'
import { mountApp } from '@testkit/mount/mountApp'
import { APPROVED_RAW, FLOW_ID, TARGET_DOC, requestOf } from '@testkit/seed/features/attachmentRequests/requestRows'
import { settle } from '@testkit/time/settle'

// The file name of an APPROVED request row goes to that file in the Flow attachment window: focusAttachment(flowId, key)
// with the key the row put on the name. Any other state has no file: a plain name.
const KEY = attachmentFileKey(TARGET_DOC, 'report (2).md')

let handler = vi.fn(async (_flowId: string, _key: string) => true)
let unregister: (() => void) | null = null
let wrapper: VueWrapper

beforeEach(() => {
  handler = vi.fn(async (_flowId: string, _key: string) => true)
  unregister = registerAttachmentFocus(handler)
})

afterEach(() => {
  unregister?.()
  unregister = null
})

async function mountItem(row: AttachmentRequest): Promise<void> {
  ;({ wrapper } = await mountApp(AttachmentRequestItem, { props: { request: row, showTarget: true } }))
}
const name = () => wrapper.get('[data-test="ar-name"]')
const approved = (extra: Record<string, unknown> = {}) => requestOf(APPROVED_RAW, extra)

describe('the file name of an approved request row', () => {
  it('is a button that shows the registered file in the Flow attachment window', async () => {
    await mountItem(approved())
    expect(name().element.tagName).toBe('BUTTON')
    expect(name().attributes('type')).toBe('button')
    expect(name().text()).toBe('report.md')
    expect(name().attributes('data-attachment-key')).toBe(KEY)
    // the tooltip names the file as it was registered ("Keep both" renamed it).
    expect(name().attributes('title')).toBe('첨부파일 창에서 보기: report (2).md')
    await name().trigger('click')
    await settle()
    expect(handler.mock.calls).toEqual([[FLOW_ID, KEY]])
  })

  it('changes nothing when the window cannot show the file, or when no Designer is there', async () => {
    handler.mockResolvedValue(false)
    await mountItem(approved())
    await name().trigger('click')
    await settle()
    expect(wrapper.find('[data-test="ar-error"]').exists()).toBe(false)
    unregister?.()
    await name().trigger('click')
    await settle()
    expect(handler).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-test="ar-error"]').exists()).toBe(false)
  })

  it('stays a plain name while the request waits, and for a rejected / expired / failed one', async () => {
    for (const status of ['pending', 'approving', 'rejected', 'expired', 'failed']) {
      await mountItem(approved({ status, final_doc_id: null, final_filename: null }))
      expect(name().element.tagName, status).toBe('SPAN')
      expect(name().attributes('data-attachment-key'), status).toBeUndefined()
      await name().trigger('click')
      wrapper.unmount()
    }
    // approved, but the server gave no registered file: nothing to go to.
    await mountItem(approved({ final_doc_id: null, final_filename: null }))
    expect(name().element.tagName).toBe('SPAN')
    await name().trigger('click')
    await settle()
    expect(handler).not.toHaveBeenCalled()
  })

  it('does not ask for a file without a Flow on the request', async () => {
    await mountItem(approved({ flow_id: null }))
    await name().trigger('click')
    await settle()
    expect(handler).not.toHaveBeenCalled()
  })

  it('becomes the link right after this row approved the request', async () => {
    await mountItem(approved({ status: 'pending', final_doc_id: null, final_filename: null }))
    expect(name().element.tagName).toBe('SPAN')
    await wrapper.setProps({ request: approved() })
    expect(name().element.tagName).toBe('BUTTON')
    await name().trigger('click')
    await settle()
    expect(handler.mock.calls).toEqual([[FLOW_ID, KEY]])
  })
})
