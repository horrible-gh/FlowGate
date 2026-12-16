import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { serverError } from '@testkit/network/httpErrors'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { nameConflict, refusedWith, shotAndNotes } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const DELETE_ROUTE = 'DELETE /api/v1/flows/:flow/attachments/:key'
const REFUSAL = 'The file changed.'

/**
 * Stage a delete, close the window before the undo time is over and let the delete fail on the server. The next delete
 * of the same route succeeds. The fake clock is back to the real one when this returns.
 */
async function failDeleteWhileClosed(message?: string) {
  const clock = fakeClock()
  apiFake.on(DELETE_ROUTE, message ? refusedWith(message) : serverError(), apiFake.ok({}))
  const { wrapper, screen } = await mountWindow()
  await screen.control('delete').trigger('click')
  wrapper.unmount()
  await clock.advance(UNDO_MS)
  await settle(2)
  clock.restore()
}

describe('failures kept with the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('brings the row back with the reason when a delete fails', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    apiFake.on(DELETE_ROUTE, refusedWith('The file changed. Check it again.'), apiFake.ok({}))
    const { wrapper, screen } = await mountWindow()
    await screen.control('delete').trigger('click')
    await clock.advance(UNDO_MS)
    await settle(2)
    expect(wrapper.get('[role="alert"]').text()).toContain('The file changed')
    expect(screen.rowKeys()).toEqual(['a', 'b'])
  })

  it('shows a failure of a closed window as the red line on top when it opens again with the file back in the list', async () => {
    attachmentServer(shotAndNotes())
    await failDeleteWhileClosed(REFUSAL)
    const { wrapper, screen } = await mountWindow()
    const line = wrapper.get('[data-test="flow-attachment-error"]')
    expect(line.attributes('role')).toBe('alert')
    expect(line.text()).toContain('삭제하지 못한 파일: shot.png')
    expect(line.text()).toContain(REFUSAL)
    expect(screen.rowKeys()).toEqual(['a', 'b'])
    // The red line is above the list.
    const html = wrapper.html()
    expect(html.indexOf('flow-attachment-errors')).toBeLessThan(html.indexOf('flow-attachment-list'))
  })

  it('has an accessible close button that removes the line while closing and reopening the window does not', async () => {
    attachmentServer(shotAndNotes())
    await failDeleteWhileClosed(REFUSAL)
    const first = await mountWindow()
    first.wrapper.unmount()
    const { wrapper } = await mountWindow()
    expect(wrapper.find('[data-test="flow-attachment-error"]').exists()).toBe(true)
    const close = wrapper.get('[data-test="flow-attachment-error-close"]')
    expect(close.element.tagName).toBe('BUTTON')
    expect(close.attributes('type')).toBe('button')
    expect(close.attributes('aria-label')).toBe('오류 닫기')
    await close.trigger('click')
    expect(wrapper.find('[data-test="flow-attachment-error"]').exists()).toBe(false)
  })

  it.each([
    ['en', 'Could not delete: shot.png', 'Could not complete the operation'],
    ['ja', '削除できなかったファイル: shot.png', '操作を完了できませんでした'],
  ] as const)('writes a failure without a server message in the language of the window that shows it (%s)', async (locale, lead, generic) => {
    attachmentServer(shotAndNotes())
    await failDeleteWhileClosed()
    const { wrapper } = await mountWindow({}, { locale })
    const text = wrapper.get('[data-test="flow-attachment-error"]').text()
    expect(text).toContain(lead)
    expect(text).toContain(generic)
  })

  it('tells the files cancelled for their name in the same red area and clears them with its close button', async () => {
    attachmentServer(shotAndNotes())
    apiFake.on('POST /api/v1/flows/:flow/attachments', nameConflict('k', 'h'), apiFake.ok({}))
    const first = await mountWindow()
    first.view.add([new File(['x'], 'notes.md')])
    // Closed while the name question would be asked: that file is cancelled.
    first.wrapper.unmount()
    await settle(2)
    const { wrapper } = await mountWindow()
    expect(wrapper.get('[data-test="flow-attachment-errors"]').text()).toContain('이름이 같아 취소된 파일: notes.md')
    await wrapper.get('[data-test="flow-attachment-error-close"]').trigger('click')
    expect(wrapper.find('[data-test="flow-attachment-errors"]').exists()).toBe(false)
  })

  it('removes the old red line by itself when a later delete succeeds', async () => {
    attachmentServer(shotAndNotes())
    await failDeleteWhileClosed(REFUSAL)
    const clock = fakeClock()
    const { wrapper, screen } = await mountWindow()
    expect(wrapper.find('[data-test="flow-attachment-error"]').exists()).toBe(true)
    await screen.control('delete').trigger('click')
    await clock.advance(UNDO_MS)
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-error"]').exists()).toBe(false)
  })
})
