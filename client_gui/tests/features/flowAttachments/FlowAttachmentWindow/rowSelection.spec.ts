import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { datedFiles } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { downloadRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The rows are listed newest first: k4, k5, k2, k3, k1, k6.
describe('row selection of the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('toggles a row with a press anywhere on it', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k2').trigger('click')
    expect(screen.checkedKeys()).toEqual(['k2'])
    await screen.row('k2').get('.fa-glyph').trigger('click')
    expect(screen.checkedKeys()).toEqual([])
    await screen.row('k3').get('.fa-size').trigger('click')
    await screen.row('k1').get('.fa-name').trigger('click')
    expect(screen.checkedKeys()).toEqual(['k3', 'k1'])
    expect(screen.row('k3').classes()).toContain('selected')
  })

  it('keeps the own action of the row buttons and does not select', async () => {
    // The page revokes the download link one second later; the fake clock keeps that timer from running after the test.
    fakeClock()
    attachmentServer(datedFiles())
    apiFake.on('GET /api/v1/flows/:flow/attachments/:key', apiFake.ok(new Blob(['content'])))
    const capture = downloadCapture()
    const { screen } = await mountWindow()
    await screen.row('k2').get('[data-test="flow-attachment-download"]').trigger('click')
    await settle(2)
    expect(downloadRequests()).toEqual([{ flow: 'A', key: 'k2' }])
    expect(capture.downloads.map((download) => download.filename)).toEqual(['beta.png'])
    expect(screen.checkedKeys()).toEqual([])
  })

  it('toggles once when the checkbox is pressed and not again from the row', async () => {
    attachmentServer(datedFiles())
    const { wrapper, screen } = await mountWindow()
    await screen.row('k4').get('input').trigger('click')
    expect(screen.selectedKeys()).toEqual(['k4'])
    expect(screen.checkedKeys()).toEqual(['k4'])
    expect(wrapper.get('.fa-selected').text()).toBe('1개 선택')
    await screen.row('k4').get('input').trigger('click')
    expect(screen.selectedKeys()).toEqual([])
    expect(screen.checkedKeys()).toEqual([])
  })

  it('selects from the last pressed row to the row pressed with Shift', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k5').trigger('click')
    await screen.row('k1').trigger('click', { shiftKey: true })
    expect(screen.checkedKeys()).toEqual(['k5', 'k2', 'k3', 'k1'])
    // The anchor stays: Shift+click upwards from it.
    await screen.row('k4').trigger('click', { shiftKey: true })
    expect(screen.checkedKeys()).toEqual(['k4', 'k5', 'k2', 'k3', 'k1'])
  })

  it('selects the range with Shift on the checkbox too', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k4').get('input').trigger('click')
    await screen.row('k2').get('input').trigger('click', { shiftKey: true })
    expect(screen.selectedKeys()).toEqual(['k4', 'k5', 'k2'])
    expect(screen.checkedKeys()).toEqual(['k4', 'k5', 'k2'])
  })

  it('runs the range over the rows shown now and skips rows hidden by the search', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.control('search').setValue('md')
    expect(screen.rowKeys()).toEqual(['k4', 'k5', 'k1'])
    await screen.row('k4').trigger('click')
    await screen.row('k1').trigger('click', { shiftKey: true })
    expect(screen.checkedKeys()).toEqual(['k4', 'k5', 'k1'])
    await screen.control('search').setValue('')
    expect(screen.checkedKeys()).toEqual(['k4', 'k5', 'k1'])
  })

  it('treats Shift+click as a plain toggle when the anchor is hidden by the chip', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k4').trigger('click')
    await screen.control('filter-ai').trigger('click')
    await screen.row('k2').trigger('click', { shiftKey: true })
    expect(screen.checkedKeys()).toEqual(['k2'])
  })
})
