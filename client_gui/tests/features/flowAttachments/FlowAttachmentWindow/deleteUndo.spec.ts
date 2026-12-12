import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { shotAndNotes } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { deleteRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('delete and undo in the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('strikes the row and shows the undo in its place, and the undo keeps the file while waiting out the time deletes it', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const { screen } = await mountWindow()
    await screen.control('delete').trigger('click')
    const row = screen.row('a')
    expect(row.classes()).toContain('gone')
    expect(row.find('[data-test="flow-attachment-undo"] .fa-ring').exists()).toBe(true)
    expect(row.find('[data-test="flow-attachment-delete"]').exists()).toBe(false)
    expect(screen.control('count').text()).toBe('1개')
    await row.get('[data-test="flow-attachment-undo"]').trigger('click')
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
    await screen.control('delete').trigger('click')
    await clock.advance(UNDO_MS)
    await settle(2)
    expect(deleteRequests()).toEqual([{ flow: 'A', key: 'a', hash: 'sha-a' }])
    expect(screen.rowKeys()).toEqual(['b'])
  })

  it('turns the delete of a selection into a numbered undo that brings all back and takes the last delete back with Ctrl+Z', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const { wrapper, screen } = await mountWindow()
    await screen.control('select-all').setValue(true)
    expect(wrapper.get('.fa-selected').text()).toBe('2개 선택')
    await screen.control('bulk-delete').trigger('click')
    const bulk = screen.control('bulk-undo')
    expect(bulk.get('.fa-undo-badge').text()).toBe('2')
    expect(screen.goneKeys()).toEqual(['a', 'b'])
    await bulk.trigger('click')
    expect(screen.goneKeys()).toEqual([])
    await screen.control('delete').trigger('click')
    expect(screen.goneKeys()).toEqual(['a'])
    await screen.control('window').trigger('keydown', { key: 'z', ctrlKey: true })
    expect(screen.goneKeys()).toEqual([])
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
  })

  it('drops the unsent delete when the window turns read-only and does not bring it back when it is writable again', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const { wrapper, screen } = await mountWindow()
    await screen.control('delete').trigger('click')
    expect(screen.goneKeys()).toEqual(['a'])
    await wrapper.setProps({ readOnly: true })
    await wrapper.setProps({ readOnly: false })
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
    expect(screen.goneKeys()).toEqual([])
  })

  it('keeps a staged delete when a window opens read-only because the archive state is not known yet', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const first = await mountWindow()
    await first.screen.control('delete').trigger('click')
    first.wrapper.unmount()
    await mountWindow({ readOnly: true })
    await clock.advance(UNDO_MS)
    await settle(2)
    expect(deleteRequests()).toEqual([{ flow: 'A', key: 'a', hash: 'sha-a' }])
  })
})
