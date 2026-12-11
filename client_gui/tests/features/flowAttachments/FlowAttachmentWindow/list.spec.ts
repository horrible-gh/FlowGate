import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { SORT_STORAGE_KEY } from '@/features/flowAttachments/listView'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { datedFiles, shotAndNotes } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { zipRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('file list of the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('draws the header, count, type tiles, source tags and time', async () => {
    attachmentServer(shotAndNotes())
    const { wrapper, screen } = await mountWindow({ title: '파일 첨부' })
    expect(wrapper.find('.fa-title').text()).toBe('첨부파일')
    expect(wrapper.find('.fa-flow').text()).toBe('파일 첨부')
    expect(screen.control('count').text()).toBe('2개')
    expect(wrapper.find('.fa-add').text()).toContain('파일 추가')
    const rows = wrapper.findAll('[data-test="flow-attachment-row"]')
    expect(rows[0]!.find('.fa-glyph').classes()).toContain('image')
    expect(rows[1]!.find('.fa-glyph').classes()).toContain('text')
    expect(rows[0]!.find('.fa-tag').text()).toBe('AI 첨부 승인')
    expect(rows[1]!.find('.fa-tag').text()).toBe('요구사항 카드')
    expect(rows[0]!.find('.fa-source').text()).toContain('09:03')
    expect(rows[0]!.find('.fa-size').text()).toBe('178 KB')
    // Delete and undo are icons only; their words are in the tooltip.
    expect(screen.control('delete').text()).toBe('')
  })

  it('draws the undo ring time as a style variable of the window set from the undo time', async () => {
    attachmentServer(shotAndNotes())
    const { screen } = await mountWindow()
    expect(screen.control('window').attributes('style')).toContain('--fa-undo-ms: 5000ms')
  })

  it('lists the newest upload or approval first and undated files last', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    expect(screen.rowKeys()).toEqual(['k4', 'k5', 'k2', 'k3', 'k1', 'k6'])
    expect((screen.control('sort').element as HTMLSelectElement).value).toBe('newest')
  })

  it('switches the order to oldest first and by name and remembers the choice for the next window', async () => {
    attachmentServer(datedFiles())
    const first = await mountWindow()
    await first.screen.control('sort').setValue('oldest')
    expect(first.screen.rowKeys()).toEqual(['k1', 'k3', 'k2', 'k5', 'k4', 'k6'])
    await first.screen.control('sort').setValue('name')
    expect(first.screen.rowKeys()).toEqual(['k1', 'k2', 'k4', 'k5', 'k3', 'k6'])
    expect(localStorage.getItem(SORT_STORAGE_KEY)).toBe('name')
    first.wrapper.unmount()
    const second = await mountWindow()
    expect((second.screen.control('sort').element as HTMLSelectElement).value).toBe('name')
    expect(second.screen.rowKeys()[0]).toBe('k1')
  })

  it('shows origin chips with counts and a chip keeps only its files', async () => {
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    expect(['all', 'ai', 'upload'].map((chip) => screen.control(`filter-${chip}`).text())).toEqual(['전체6', 'AI 첨부2', '직접 업로드3'])
    expect(screen.control('filter-all').attributes('aria-pressed')).toBe('true')
    await screen.control('filter-ai').trigger('click')
    expect(screen.control('filter-ai').attributes('aria-pressed')).toBe('true')
    expect(screen.rowKeys()).toEqual(['k5', 'k2'])
    expect(screen.control('count').text()).toBe('2개')
    await screen.control('filter-upload').trigger('click')
    expect(screen.rowKeys()).toEqual(['k3', 'k1', 'k6'])
  })

  it('makes the chip counts follow the search and applies the chip and the search together', async () => {
    attachmentServer(datedFiles())
    const { wrapper, screen } = await mountWindow()
    await screen.control('search').setValue('md')
    expect([screen.chipCount('all'), screen.chipCount('ai'), screen.chipCount('upload')]).toEqual(['3', '1', '1'])
    await screen.control('filter-ai').trigger('click')
    expect(screen.rowKeys()).toEqual(['k5'])
    await screen.control('search').setValue('nothing-like-this')
    expect([screen.chipCount('all'), screen.chipCount('ai'), screen.chipCount('upload')]).toEqual(['0', '0', '0'])
    expect(wrapper.find('.fa-empty').text()).toContain('검색 결과 없음')
  })

  it('selects all, counts and downloads the files the chip shows only', async () => {
    // The page revokes the download link one second later; the fake clock keeps that timer from running after the test.
    fakeClock()
    const capture = downloadCapture()
    attachmentServer(datedFiles())
    apiFake.on('POST /api/v1/flows/:flow/attachments-zip', apiFake.ok(new Blob(['zip'])))
    const { wrapper, screen } = await mountWindow()
    await screen.control('filter-upload').trigger('click')
    await screen.control('select-all').setValue(true)
    expect(wrapper.get('.fa-selected').text()).toBe('3개 선택')
    await screen.control('zip').trigger('click')
    await settle(2)
    expect(zipRequests()).toEqual([{ flow: 'A', keys: ['k3', 'k1', 'k6'] }])
    expect(capture.downloads.map((download) => download.filename)).toEqual(['A_attachments.zip'])
    await screen.control('filter-all').trigger('click')
    expect(screen.checkedKeys()).toEqual(['k3', 'k1', 'k6'])
  })

  it('does not count a row struck through for delete in its chip', async () => {
    fakeClock()
    attachmentServer(datedFiles())
    const { screen } = await mountWindow()
    await screen.row('k5').get('[data-test="flow-attachment-delete"]').trigger('click')
    expect(screen.goneKeys()).toEqual(['k5'])
    expect(screen.chipCount('ai')).toBe('1')
    expect(screen.chipCount('all')).toBe('5')
  })
})
