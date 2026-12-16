import { beforeEach, describe, expect, it } from 'vitest'
import FlowAttachmentWindow from '@/features/flowAttachments/FlowAttachmentWindow.vue'
import { disposeFlowAttachmentOperations, getFlowState } from '@/features/flowAttachments/operations'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { UNDO_MS } from '@/features/flowAttachments/undo'
import { fileDrag } from '@testkit/browser/fileDrag'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { nameConflict, shotAndNotes } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountHost } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { deleteRequests, uploadRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const POST_UPLOAD = 'POST /api/v1/flows/:flow/attachments'
const uploadedNames = () => uploadRequests().map((request) => (request.form.file as File).name)

describe('windows and uploads of the attachment host', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('keeps one window per Flow and opens the next Flow window too while one is open', async () => {
    attachmentServer(shotAndNotes())
    const { wrapper, host } = await mountHost()
    await host.open()
    await host.open()
    await settle(2)
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(1)
    expect(flowAttachmentUi.currentOpen).toBe(true)
    await wrapper.setProps({ flowId: 'B', title: 'Flow B' })
    await settle(2)
    const windows = wrapper.findAllComponents(FlowAttachmentWindow)
    expect(windows.map((win) => win.props('flowId'))).toEqual(['A', 'B'])
    expect(windows.map((win) => win.props('current'))).toEqual([false, true])
    expect(windows[1]!.props('focused')).toBe(true)
    const file = new File(['data'], 'sample.txt')
    await host.open([file])
    await settle(2)
    expect(uploadRequests()).toEqual([{ flow: 'B', form: { file, conflict: 'ask' } }])
    await windows[1]!.find('[data-test="flow-attachment-close"]').trigger('click')
    expect(flowAttachmentUi.currentOpen).toBe(false)
  })

  it('shows the drop card for a file dropped anywhere and sends it to the open Flow', async () => {
    attachmentServer(shotAndNotes())
    const { wrapper } = await mountHost()
    const file = new File(['x'], 'drop.txt')
    const drag = fileDrag()
    drag.dragover([file])
    await settle()
    expect(wrapper.find('[data-test="flow-attachment-drop-overlay"]').text()).toContain('Flow A')
    drag.drop([file])
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-drop-overlay"]').exists()).toBe(false)
    expect(uploadRequests()).toEqual([{ flow: 'A', form: { file, conflict: 'ask' } }])
  })

  it('takes back only the own Flow with Ctrl+Z while the row and numbered undo keep working', async () => {
    const clock = fakeClock()
    attachmentServer(shotAndNotes())
    const { wrapper, host } = await mountHost()
    await host.open()
    await settle(2)
    await wrapper.setProps({ flowId: 'B', title: 'Flow B' })
    await settle(2)
    const [windowA, windowB] = wrapper.findAllComponents(FlowAttachmentWindow)
    await windowA!.find('[data-test="flow-attachment-delete"]').trigger('click')
    await windowB!.find('[data-test="flow-attachment-select-all"]').setValue(true)
    await windowB!.find('[data-test="flow-attachment-bulk-delete"]').trigger('click')
    expect(windowA!.findAll('.fa-row.gone')).toHaveLength(1)
    expect(windowB!.findAll('.fa-row.gone')).toHaveLength(2)
    // Ctrl+Z in the window of A takes back the latest group of A only.
    await windowA!.find('[data-test="flow-attachment-window"]').trigger('keydown', { key: 'z', ctrlKey: true })
    expect(windowA!.findAll('.fa-row.gone')).toHaveLength(0)
    expect(windowB!.findAll('.fa-row.gone')).toHaveLength(2)
    // Ctrl+Z inside the search box is the text's own undo.
    await windowB!.find('[data-test="flow-attachment-search"]').trigger('keydown', { key: 'z', ctrlKey: true })
    expect(windowB!.findAll('.fa-row.gone')).toHaveLength(2)
    await windowB!.find('[data-test="flow-attachment-bulk-undo"]').trigger('click')
    expect(windowB!.findAll('.fa-row.gone')).toHaveLength(0)
    await clock.advance(UNDO_MS)
    expect(deleteRequests()).toEqual([])
  })

  it('shows the file being uploaded and the files waiting when the window is opened again', async () => {
    attachmentServer(shotAndNotes())
    const held = apiFake.hold()
    apiFake.on(POST_UPLOAD, held.reply, apiFake.ok({}))
    const { wrapper, host } = await mountHost()
    await host.open([new File(['a'], 'first.txt'), new File(['b'], 'second.txt')])
    await settle(2)
    await wrapper.find('[data-test="flow-attachment-close"]').trigger('click')
    await host.open()
    await settle(2)
    const progress = wrapper.find('[data-test="flow-attachment-progress"]')
    expect(progress.text()).toContain('first.txt')
    expect(progress.text()).toContain('1')
    held.release(apiFake.ok({}))
    await waitUntil(() => { expect(uploadedNames()).toEqual(['first.txt', 'second.txt']) })
    await waitUntil(() => { expect(wrapper.find('[data-test="flow-attachment-progress"]').exists()).toBe(false) })
  })

  it('sends a drop to the Flow it was dropped on, taken before the next tick, even if the host unmounts', async () => {
    attachmentServer(shotAndNotes())
    const { wrapper } = await mountHost()
    const file = new File(['a'], 'drop.txt')
    fileDrag(document).drop([file])
    const switching = wrapper.setProps({ flowId: 'B', projectId: 'q' })
    wrapper.unmount()
    await switching
    await settle(2)
    expect(uploadRequests()).toEqual([{ flow: 'A', form: { file, conflict: 'ask' } }])
  })

  it('cancels only the active name question when the host unmounts and goes on with the remaining uploads', async () => {
    attachmentServer(shotAndNotes())
    apiFake.on(POST_UPLOAD, nameConflict(), apiFake.ok({}))
    const { wrapper, host } = await mountHost()
    await host.open()
    await host.open([new File(['a'], 'a.txt'), new File(['b'], 'b.txt')])
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-conflict"]').exists()).toBe(true)
    wrapper.unmount()
    await settle(2)
    expect(uploadedNames()).toEqual(['a.txt', 'b.txt'])
  })

  it('closes the window with the real close button while a name question is open and cancels only the asked file', async () => {
    attachmentServer(shotAndNotes())
    apiFake.on(POST_UPLOAD, nameConflict(), apiFake.ok({}))
    const { wrapper, host } = await mountHost()
    await host.open()
    await host.open([new File(['a'], 'a.txt'), new File(['b'], 'b.txt'), new File(['c'], 'c.txt')])
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-conflict"]').exists()).toBe(true)
    // The header button, not a button of the question card.
    const close = wrapper.find('[data-test="flow-attachment-close"]')
    expect(close.exists()).toBe(true)
    expect(close.element.closest('.fa-conflict')).toBeNull()
    await close.trigger('click')
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-window"]').exists()).toBe(false)
    expect(uploadedNames()).toEqual(['a.txt', 'b.txt', 'c.txt'])
    const state = getFlowState({ projectId: 'p', flowId: 'A' })
    expect(state.cancelledUploads).toEqual(['a.txt'])
    expect(state.collision).toBeNull()
  })
})
