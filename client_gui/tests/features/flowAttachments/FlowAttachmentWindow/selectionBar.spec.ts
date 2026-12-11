import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { datedFiles } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { deleteRequests, downloadRequests, zipRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The rows are listed newest first: k4, k5, k2, k3, k1, k6.
describe('selection bar of the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('stays down with nothing selected and comes up with a selection', async () => {
    attachmentServer(datedFiles())
    const { wrapper, screen } = await mountWindow()
    expect(screen.barOpen()).toBe(false)
    expect(screen.control('bar').attributes('aria-hidden')).toBe('true')
    await screen.row('k2').trigger('click')
    expect(screen.barOpen()).toBe(true)
    expect(screen.control('bar').attributes('aria-hidden')).toBeUndefined()
    expect(screen.control('bar-count').text()).toBe('1개 선택')
    // The top line keeps the select-all box and the count only.
    expect(wrapper.find('.fa-selection [data-test="flow-attachment-zip"]').exists()).toBe(false)
    expect(wrapper.find('.fa-selection [data-test="flow-attachment-bulk-delete"]').exists()).toBe(false)
  })

  it('downloads the original file for one selected file and no ZIP', async () => {
    // The page revokes the download link one second later; the fake clock keeps that timer from running after the test.
    fakeClock()
    const capture = downloadCapture()
    attachmentServer(datedFiles())
    apiFake.on('GET /api/v1/flows/:flow/attachments/:key', apiFake.ok(new Blob(['content'])))
    const { wrapper, screen } = await mountWindow()
    await screen.row('k3').trigger('click')
    expect(wrapper.find('[data-test="flow-attachment-zip"]').exists()).toBe(false)
    const one = screen.control('download-selected')
    expect(one.text()).toContain('다운로드')
    await one.trigger('click')
    await settle(2)
    expect(downloadRequests()).toEqual([{ flow: 'A', key: 'k3' }])
    expect(capture.downloads.map((download) => download.filename)).toEqual(['gamma.txt'])
    expect(zipRequests()).toEqual([])
  })

  it('offers a ZIP download of the selected keys in the shown order for several files', async () => {
    fakeClock()
    const capture = downloadCapture()
    attachmentServer(datedFiles())
    apiFake.on('POST /api/v1/flows/:flow/attachments-zip', apiFake.ok(new Blob(['zip'])))
    const { wrapper, screen } = await mountWindow()
    await screen.row('k1').trigger('click')
    await screen.row('k4').trigger('click')
    expect(screen.control('bar-count').text()).toBe('2개 선택')
    expect(wrapper.find('[data-test="flow-attachment-download-selected"]').exists()).toBe(false)
    expect(screen.control('zip').text()).toContain('ZIP 다운로드')
    await screen.control('zip').trigger('click')
    await settle(2)
    expect(zipRequests()).toEqual([{ flow: 'A', keys: ['k4', 'k1'] }])
    expect(capture.downloads.map((download) => download.filename)).toEqual(['A_attachments.zip'])
  })

  it('puts the numbered undo in the place of delete and brings the files back with it', async () => {
    const clock = fakeClock()
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k1').trigger('click')
    await screen.row('k4').trigger('click')
    await screen.control('bulk-delete').trigger('click')
    expect(screen.goneKeys()).toEqual(['k4', 'k1'])
    expect(screen.barOpen()).toBe(true)
    expect(screen.control('bulk-undo').get('.fa-undo-badge').text()).toBe('2')
    expect(screen.control('bulk-undo').find('.fa-ring').exists()).toBe(true)
    await screen.control('bulk-undo').trigger('click')
    expect(screen.goneKeys()).toEqual([])
    expect(screen.barOpen()).toBe(false)
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
  })

  it('sends the deletes after the undo time when delete is left alone', async () => {
    const clock = fakeClock()
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k2').trigger('click')
    await screen.row('k3').trigger('click')
    await screen.control('bulk-delete').trigger('click')
    await clock.advance(UNDO_MS - 1)
    expect(deleteRequests()).toEqual([])
    await clock.advance(1)
    await settle()
    expect(deleteRequests()).toEqual([
      { flow: 'A', key: 'k2', hash: 'sha-k2' },
      { flow: 'A', key: 'k3', hash: 'sha-k3' },
    ])
  })

  it('clears the selection and brings the bar down with the clear button', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k1').trigger('click')
    await screen.row('k2').trigger('click')
    expect(screen.checkedKeys()).toEqual(['k2', 'k1'])
    await screen.control('clear-selection').trigger('click')
    expect(screen.checkedKeys()).toEqual([])
    expect(screen.barOpen()).toBe(false)
  })

  it('clears the selection with Esc inside the window', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k1').trigger('click')
    await screen.row('k2').trigger('click')
    expect(screen.checkedKeys()).toEqual(['k2', 'k1'])
    await screen.control('window').trigger('keydown', { key: 'Escape' })
    expect(screen.checkedKeys()).toEqual([])
    expect(screen.barOpen()).toBe(false)
  })

  it('leaves Esc alone when nothing is selected', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    expect(screen.checkedKeys()).toEqual([])
    const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    screen.control('window').element.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(false)
  })
})
