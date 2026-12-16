import { beforeEach, describe, expect, it } from 'vitest'
import FlowAttachmentWindow from '@/features/flowAttachments/FlowAttachmentWindow.vue'
import { disposeFlowAttachmentOperations, pendingGroup, startFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { shotAndNotes } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountHost } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { deleteRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const SCOPE = { projectId: 'p', flowId: 'A' }
const DELETED_A = [{ flow: 'A', key: 'a', hash: 'sha-a' }]

// A delete staged in a window belongs to the Flow, not to the window: it goes out when its time runs out whether the
// window is closed, the host is mounted again or the Designer is left.
describe('staged deletes while the attachment window is closed', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('still sends the delete after the undo time when the window is closed at once, and a reopened window no longer lists it', async () => {
    const clock = fakeClock()
    const server = attachmentServer(shotAndNotes())
    const { wrapper, host, screen } = await mountHost()
    await host.open()
    await settle(2)
    await screen.control('delete').trigger('click')
    await screen.control('close').trigger('click')
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(0)
    await clock.advance(UNDO_MS - 1)
    expect(deleteRequests()).toEqual([])
    await clock.advance(1)
    await settle()
    expect(deleteRequests()).toEqual(DELETED_A)
    server.files = [shotAndNotes()[1]!]
    await host.open()
    await settle(2)
    expect(screen.rowKeys()).toEqual(['b'])
    expect(deleteRequests()).toHaveLength(1)
  })

  it('shows the row struck through with the ring going on from the time left when the window is reopened in time', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const { host, screen } = await mountHost()
    await host.open()
    await settle(2)
    await screen.control('delete').trigger('click')
    const start = pendingGroup(SCOPE, 'a')?.start
    expect(start).toBeTypeOf('number')
    await screen.control('close').trigger('click')
    await clock.advance(2000)
    await host.open()
    await settle(2)
    const row = screen.row('a')
    expect(row.classes()).toContain('gone')
    expect(row.find('[data-test="flow-attachment-undo"] .fa-ring rect').attributes('style')).toContain('animation-delay: -2000ms')
    // Reopening neither restarts the countdown nor moves its start.
    expect(pendingGroup(SCOPE, 'a')?.start).toBe(start)
    await row.get('[data-test="flow-attachment-undo"]').trigger('click')
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
    expect(screen.row('a').classes()).not.toContain('gone')
  })

  it('keeps the undo of a staged row that the latest list no longer has until its time runs out', async () => {
    const clock = fakeClock()
    const server = attachmentServer(shotAndNotes())
    const { host, screen } = await mountHost()
    await host.open()
    await settle(2)
    await screen.control('delete').trigger('click')
    await screen.control('close').trigger('click')
    server.files = [shotAndNotes()[1]!]
    await host.open()
    await settle(2)
    expect(screen.row('a').classes()).toContain('gone')
    await clock.advance(UNDO_MS)
    await settle()
    expect(deleteRequests()).toEqual(DELETED_A)
  })

  it('follows the definite archive state of the Designer while the window is closed', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const { wrapper, host, screen } = await mountHost({ isArchived: (id: string) => (id === 'A' ? false : null) })
    await host.open()
    await settle(2)
    await screen.control('delete').trigger('click')
    expect(screen.goneKeys()).toEqual(['a'])
    await screen.control('close').trigger('click')
    await wrapper.setProps({ isArchived: (id: string) => (id === 'A' ? true : null) })
    await clock.advance(UNDO_MS)
    await settle()
    expect(deleteRequests()).toEqual([])
    expect(pendingGroup(SCOPE, 'a')).toBeUndefined()
  })

  it('keeps following the archive of the first Project after another Project is opened and the Designer is left', async () => {
    const clock = fakeClock()
    const sources = eventSourceFake()
    attachmentServer(shotAndNotes())
    apiFake.on('GET /api/v1/flows/:flow/archive', apiFake.ok({ ok: true, archived: true, eligible: true }))
    // The manager loads the archive api on its first archive read; load it first so the wait below is short.
    await import('@/features/project/flowArchiveApi')
    startFlowAttachmentOperations()
    const { wrapper, host, screen } = await mountHost({ isArchived: () => false })
    await host.open()
    await settle(2)
    await screen.control('delete').trigger('click')
    await screen.control('close').trigger('click')
    await wrapper.setProps({ projectId: 'q', flowId: 'Z', title: 'Flow Z' })
    wrapper.unmount()
    await clock.advance(1000)
    const stream = sources.connections.find((connection) => connection.url.includes('project=p'))
    expect(stream).toBeDefined()
    expect(stream!.closed).toBe(false)
    // Another session archives Flow A.
    stream!.emit({}, { event: 'group_view_refresh' })
    await waitUntil(() => { expect(pendingGroup(SCOPE, 'a')).toBeUndefined() })
    expect(apiFake.sequence().filter((line) => line === 'GET /api/v1/flows/A/archive')).toHaveLength(1)
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
    // No work is left, so the watch of the Project is gone.
    expect(stream!.closed).toBe(true)
  })

  it('keeps the countdown when the host is mounted again in the same session', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const first = await mountHost()
    await first.host.open()
    await settle(2)
    await first.screen.control('delete').trigger('click')
    first.wrapper.unmount()
    await mountHost()
    await clock.advance(UNDO_MS)
    await settle()
    expect(deleteRequests()).toEqual(DELETED_A)
  })
})
