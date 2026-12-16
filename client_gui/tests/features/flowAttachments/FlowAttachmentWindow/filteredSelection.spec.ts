import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer, flowFile, type AttachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { dozenFiles } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { deleteRequests, uploadRequests, zipRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// Twelve files, seven of them match "opus". A search narrows what the counts, the select-all box and the bar act on,
// while the selection of the hidden files is kept.
describe('selection of filtered attachments', () => {
  const dozen = dozenFiles()
  const sevenKeys = dozen.slice(0, 7).map((file) => file.key)
  const hiddenKeys = dozen.slice(7).map((file) => file.key)
  let server: AttachmentServer
  let clock: FakeClock
  let mounted: Awaited<ReturnType<typeof mountWindow>>

  beforeEach(async () => {
    disposeFlowAttachmentOperations()
    // The page revokes a download link one second later; the fake clock keeps that timer from running after the test.
    clock = fakeClock()
    server = attachmentServer(dozenFiles())
    mounted = await mountWindow()
  })

  const control = (name: string) => mounted.screen.control(name)
  const allBox = () => control('select-all').element as HTMLInputElement
  const searchFor = (text: string) => control('search').setValue(text)

  it('counts and selects seven matches and returns to the twelve-file scope', async () => {
    await searchFor(' OPUS ')
    expect(control('count').text()).toBe('7개')
    expect(mounted.wrapper.findAll('.fa-row')).toHaveLength(7)
    await control('select-all').setValue(true)
    expect(mounted.screen.checkedKeys()).toEqual(sevenKeys)
    expect(mounted.wrapper.get('.fa-selected').text()).toBe('7개 선택')
    expect(allBox().checked).toBe(true)
    expect(allBox().indeterminate).toBe(false)
    await searchFor('')
    expect(control('count').text()).toBe('12개')
    expect(mounted.screen.checkedKeys()).toEqual(sevenKeys)
    expect(allBox().checked).toBe(false)
    expect(allBox().indeterminate).toBe(true)
    await control('select-all').setValue(true)
    expect(mounted.screen.checkedKeys()).toHaveLength(12)
  })

  it('zips only the visible selected keys and keeps the hidden selections', async () => {
    const capture = downloadCapture()
    apiFake.on('POST /api/v1/flows/:flow/attachments-zip', apiFake.ok(new Blob(['zip'])))
    await control('select-all').setValue(true)
    await searchFor('opus')
    await control('zip').trigger('click')
    await settle(2)
    expect(zipRequests()).toEqual([{ flow: 'A', keys: sevenKeys }])
    expect(capture.downloads).toHaveLength(1)
    await searchFor('')
    expect(mounted.screen.checkedKeys()).toHaveLength(12)
  })

  it('deletes only the seven visible files after the undo time and keeps the other five', async () => {
    await control('select-all').setValue(true)
    await searchFor('opus')
    await control('bulk-delete').trigger('click')
    expect(mounted.screen.goneKeys()).toHaveLength(7)
    expect(control('bulk-undo').find('.fa-undo-badge').text()).toBe('7')
    expect(control('count').text()).toBe('0개')
    expect(allBox().disabled).toBe(true)
    expect(allBox().checked).toBe(false)
    expect(allBox().indeterminate).toBe(false)
    expect(control('zip').attributes('disabled')).toBeDefined()
    expect(deleteRequests()).toEqual([])
    await clock.advance(UNDO_MS)
    await settle(2)
    expect(deleteRequests().map((request) => [request.flow, request.key])).toEqual(sevenKeys.map((key) => ['A', key]))
    await searchFor('')
    expect(control('count').text()).toBe('5개')
    expect(mounted.screen.checkedKeys()).toEqual(hiddenKeys)
  })

  it('adds and removes only visible selections and disables the actions for hidden-only or no matches', async () => {
    await searchFor('other')
    await control('select-all').setValue(true)
    await searchFor('opus')
    expect(mounted.wrapper.get('.fa-selected').text()).toBe('0개 선택')
    expect(allBox().checked).toBe(false)
    expect(allBox().indeterminate).toBe(false)
    expect(control('zip').attributes('disabled')).toBeDefined()
    expect(control('bulk-delete').attributes('disabled')).toBeDefined()
    await control('select-all').setValue(true)
    await control('select-all').setValue(false)
    await searchFor('missing')
    expect(control('count').text()).toBe('0개')
    expect(allBox().disabled).toBe(true)
    expect(allBox().checked).toBe(false)
    expect(allBox().indeterminate).toBe(false)
    expect(control('zip').attributes('disabled')).toBeDefined()
    expect(control('bulk-delete').attributes('disabled')).toBeDefined()
    await searchFor('')
    expect(mounted.screen.checkedKeys()).toEqual(hiddenKeys)
  })

  it('keeps pending rows visible and restores the counts with the row, keyboard and bulk undo', async () => {
    await control('select-all').setValue(true)
    await searchFor('opus')
    await control('bulk-delete').trigger('click')
    await mounted.wrapper.get('[data-test="flow-attachment-undo"]').trigger('click')
    expect(control('count').text()).toBe('1개')
    expect(mounted.wrapper.get('.fa-selected').text()).toBe('0개 선택')
    await control('window').trigger('keydown', { key: 'z', ctrlKey: true })
    expect(control('count').text()).toBe('7개')
    await control('select-all').setValue(true)
    await control('bulk-delete').trigger('click')
    await control('bulk-undo').trigger('click')
    expect(control('count').text()).toBe('7개')
    await searchFor('')
    expect(mounted.screen.checkedKeys()).toEqual(hiddenKeys)
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
  })

  it('keeps hidden selections through a reload and an upload and removes only the keys that are gone', async () => {
    await control('select-all').setValue(true)
    await searchFor('opus')
    const withoutLast = dozenFiles().filter((file) => file.key !== 'file-11')
    server.files = withoutLast
    await mounted.view.reload()
    server.files = [...withoutLast, flowFile('new', { display_name: 'other-new.txt' })]
    mounted.view.add([new File(['new'], 'other-new.txt')])
    await waitUntil(() => { expect(uploadRequests()).toHaveLength(1) })
    await settle(3)
    await searchFor('')
    expect(control('count').text()).toBe('12개')
    expect(mounted.screen.checkedKeys()).toEqual(dozen.slice(0, 11).map((file) => file.key))
    expect((mounted.wrapper.get('[data-key="new"] input').element as HTMLInputElement).checked).toBe(false)
  })
})
