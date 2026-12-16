import { describe, expect, it, vi } from 'vitest'
import InspectorSlotList, { type InspectorSlotView } from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { VIEWER_SENTENCE } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardEditRefused'

const LINES: InspectorSlotView[] = [
  { key: 'instruction', name: '지시서', id: 'doc-t', open: 'enabled', blank: true, actions: [] },
  { key: 'report', name: '레포트', id: null, empty: true, cardSlot: 'report', actions: [{ key: 'write', state: 'enabled' }] },
]

const mountList = async (props: Record<string, unknown>) => (await mountApp(InspectorSlotList, { props: { slots: LINES, editable: true, ...props } })).wrapper

describe('InspectorSlotList (the shared line part) with the server’s refusals', () => {
  it('edit refused: the edit and write buttons are disabled with the reasons and emit nothing, however pressed', async () => {
    const w = await mountList({ editRefusal: '고칠 수 없음', writeRefusal: '쓸 수 없음' })
    const edit = w.get('[data-test="inspector-slot-edit"]')
    expect([edit.attributes('disabled') !== undefined, edit.attributes('title')]).toEqual([true, '고칠 수 없음'])
    const write = w.get('[data-test="inspector-slot-action"][data-action="write"]')
    expect([write.attributes('disabled') !== undefined, write.attributes('title')]).toEqual([true, '쓸 수 없음'])
    ;(edit.element as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    ;(write.element as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(w.emitted('edit')).toBeUndefined()
    expect(w.emitted('action')).toBeUndefined()
  })

  it('a document without a body opens in the editor, or in the viewer when editing is refused', async () => {
    const free = await mountList({})
    await free.get('[data-test="inspector-slot-name"]').trigger('click')
    expect(free.emitted('edit')).toHaveLength(1)
    expect(free.emitted('open')).toBeUndefined()
    const refused = await mountList({ editRefusal: '고칠 수 없음' })
    await refused.get('[data-test="inspector-slot-name"]').trigger('click')
    expect(refused.emitted('edit')).toBeUndefined()
    expect(refused.emitted('open')).toHaveLength(1)
  })

  it('a reviewer (edit refused, approve on): the edit button is off, the approve button is untouched', async () => {
    const decide = vi.fn()
    const decisions = {
      failure: { value: null },
      row: (slot: string) => ({ visible: slot === 'instruction', authoritative: true, state: 'pending_review', action: 'approve' as const, disabled: false, reason: null }),
      decide,
    }
    const w = await mountList({ editRefusal: VIEWER_SENTENCE.ko, decisions })
    expect(w.get('[data-test="inspector-slot-edit"]').attributes('disabled')).toBeDefined()
    const approve = w.get('[data-test="inspector-document-decision"]')
    expect(approve.attributes('disabled')).toBeUndefined()
    await approve.trigger('click')
    expect(decide).toHaveBeenCalledTimes(1)
  })
})
