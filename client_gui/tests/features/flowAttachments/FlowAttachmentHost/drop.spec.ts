import { beforeEach, describe, expect, it, vi } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import type { VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'
import FlowAttachmentWindow from '@/features/flowAttachments/FlowAttachmentWindow.vue'
import { fileDrag } from '@testkit/browser/fileDrag'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { mountHost } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { uploadRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { settle } from '@testkit/time/settle'

// A file dragged onto the Designer must never be opened by the browser. The host takes every drag that carries files,
// holds a drop while the archive state of the Flow is still being read, and says "cannot upload here" before the drop
// where nothing can be uploaded.
const overlayOf = (wrapper: VueWrapper) => wrapper.find('[data-test="flow-attachment-drop-overlay"]')
const blockedOf = (wrapper: VueWrapper) => wrapper.find('[data-test="flow-attachment-drop-blocked"]')

describe('file drop on the attachment host', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('holds a drop while the archive state is read and uploads it once the Flow is not archived', async () => {
    attachmentServer()
    const archived = ref<boolean | null>(null)
    const { wrapper } = await mountHost({ isReadOnly: () => archived.value !== false, isArchived: () => archived.value })
    const drag = fileDrag()
    const file = new File(['x'], 'shot.png', { type: 'image/png' })
    const over = drag.dragover()
    expect(over.event.defaultPrevented).toBe(true)
    expect(over.transfer.dropEffect).toBe('copy')
    await settle()
    expect(overlayOf(wrapper).text()).toContain('Flow A')
    expect(wrapper.find('[data-test="flow-attachment-drop-checking"]').text()).toContain('확인')
    const drop = drag.drop([file])
    expect(drop.event.defaultPrevented).toBe(true)
    await settle()
    expect(overlayOf(wrapper).exists()).toBe(false)
    expect(uploadRequests()).toEqual([])
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(0)
    archived.value = false
    await settle(3)
    expect(wrapper.findAllComponents(FlowAttachmentWindow).map((win) => win.props('flowId'))).toEqual(['A'])
    expect(uploadRequests()).toEqual([{ flow: 'A', form: { file, conflict: 'ask' } }])
  })

  it('tells why nothing was uploaded when a held drop turns out to be of an archived Flow', async () => {
    attachmentServer()
    const archived = ref<boolean | null>(null)
    const { wrapper } = await mountHost({ isReadOnly: () => archived.value !== false, isArchived: () => archived.value })
    fileDrag().drop([new File(['x'], 'notes.md')])
    await settle()
    archived.value = true
    await settle()
    expect(uploadRequests()).toEqual([])
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(0)
    expect(wrapper.text()).toContain('파일을 올리지 않았습니다: 보관된 플로우입니다')
  })

  it('sends a held drop to the Flow it was dropped on even after the user moved to another tab', async () => {
    attachmentServer()
    const states = ref<Record<string, boolean | null>>({ A: null, B: false })
    const { wrapper } = await mountHost({
      isReadOnly: (id: string) => states.value[id] !== false,
      isArchived: (id: string) => states.value[id] ?? null,
    })
    const file = new File(['x'], 'a.txt')
    fileDrag().drop([file])
    await wrapper.setProps({ flowId: 'B', title: 'Flow B' })
    states.value = { ...states.value, A: false }
    await settle(3)
    expect(uploadRequests()).toEqual([{ flow: 'A', form: { file, conflict: 'ask' } }])
    expect(wrapper.findAllComponents(FlowAttachmentWindow).map((win) => win.props('title'))).toEqual(['Flow A'])
  })

  it('says it cannot upload into an archived Flow before the drop and uploads nothing', async () => {
    attachmentServer()
    const { wrapper } = await mountHost({ isReadOnly: () => true, isArchived: () => true })
    const drag = fileDrag()
    const over = drag.dragover()
    expect(over.event.defaultPrevented).toBe(true)
    expect(over.transfer.dropEffect).toBe('none')
    await settle()
    expect(overlayOf(wrapper).exists()).toBe(false)
    expect(blockedOf(wrapper).attributes('data-reason')).toBe('archived')
    expect(blockedOf(wrapper).text()).toBe('여기에는 올릴 수 없음: 보관된 플로우입니다')
    expect(drag.drop([new File(['x'], 'a.png')]).event.defaultPrevented).toBe(true)
    await settle()
    expect(blockedOf(wrapper).exists()).toBe(false)
    expect(uploadRequests()).toEqual([])
    expect(wrapper.text()).toContain('보관된 플로우입니다')
  })

  it('says it cannot upload when no Flow is open and uploads nothing', async () => {
    attachmentServer()
    const { wrapper } = await mountHost({ flowId: null, title: '', isReadOnly: () => false, isArchived: () => false })
    const drag = fileDrag()
    for (const record of [drag.dragenter(), drag.dragover()]) {
      expect(record.event.defaultPrevented).toBe(true)
      expect(record.transfer.dropEffect).toBe('none')
    }
    await settle()
    expect(blockedOf(wrapper).attributes('data-reason')).toBe('noFlow')
    expect(blockedOf(wrapper).text()).toBe('여기에는 올릴 수 없음: 열린 플로우가 없습니다')
    expect(drag.drop([new File(['x'], 'a.png')]).event.defaultPrevented).toBe(true)
    await settle()
    expect(uploadRequests()).toEqual([])
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(0)
  })

  it('says the Flow is read-only, with or without a known archive state, and uploads nothing', async () => {
    attachmentServer()
    const first = await mountHost({ isReadOnly: () => true, isArchived: () => false })
    const drag = fileDrag()
    const over = drag.dragover()
    expect(over.event.defaultPrevented).toBe(true)
    expect(over.transfer.dropEffect).toBe('none')
    await settle()
    expect(blockedOf(first.wrapper).attributes('data-reason')).toBe('readOnly')
    expect(blockedOf(first.wrapper).text()).toBe('여기에는 올릴 수 없음: 읽기 전용입니다')
    expect(drag.drop([new File(['x'], 'a.png')]).event.defaultPrevented).toBe(true)
    await settle()
    expect(uploadRequests()).toEqual([])
    first.wrapper.unmount()
    const second = await mountHost({ isReadOnly: () => true })
    expect(drag.dragover().event.defaultPrevented).toBe(true)
    await settle()
    expect(blockedOf(second.wrapper).attributes('data-reason')).toBe('readOnly')
  })

  it('does not stop a blocked drop so an element under the pointer still receives it', async () => {
    attachmentServer()
    await mountHost({ flowId: null, isReadOnly: () => false, isArchived: () => false })
    const seen = vi.fn()
    document.body.addEventListener('drop', seen)
    fileDrag().drop([new File(['x'], 'a.png')])
    document.body.removeEventListener('drop', seen)
    expect(seen).toHaveBeenCalledTimes(1)
  })

  it('leaves drags without files alone', async () => {
    attachmentServer()
    const { wrapper } = await mountHost({ isReadOnly: () => true, isArchived: () => null })
    const drag = fileDrag()
    expect(drag.dragover([], ['text/plain']).event.defaultPrevented).toBe(false)
    expect(drag.drop([], ['text/plain']).event.defaultPrevented).toBe(false)
    await settle()
    expect(overlayOf(wrapper).exists()).toBe(false)
    expect(blockedOf(wrapper).exists()).toBe(false)
  })
})
