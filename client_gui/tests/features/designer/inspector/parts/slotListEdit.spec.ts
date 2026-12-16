import { describe, expect, it } from 'vitest'
import InspectorSlotList, { type InspectorSlotView } from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { mountApp } from '@testkit/mount/mountApp'

const LINES: InspectorSlotView[] = [
  { key: 'instruction', name: '지시서', id: 'doc-t', open: 'enabled' },
  { key: 'report', name: '레포트', id: 'doc-tr', open: 'disabled', openReason: '아직 연결되지 않음' },
  { key: 'result', kind: 'result', name: '결과', empty: true },
]

const mountList = async (editable: boolean) => (await mountApp(InspectorSlotList, { props: { slots: LINES, editable } })).wrapper

describe('InspectorSlotList open and edit buttons', () => {
  it('labels the open button as open and never talks about a new tab, the old screen or signing in', async () => {
    const w = await mountList(true)
    const opens = w.findAll('[data-test="inspector-slot-open"]')
    expect(opens.map((button) => button.attributes('title'))).toEqual(['열기', '아직 연결되지 않음'])
    expect(w.html()).not.toMatch(/새 탭|v0\.1|로그인/)
  })

  it('draws the edit button only on the line whose open button is usable and emits edit with that line', async () => {
    const w = await mountList(true)
    const edits = w.findAll('[data-test="inspector-slot-edit"]')
    expect(edits).toHaveLength(1)
    expect(edits[0]!.attributes('title')).toBe('편집')
    expect(edits[0]!.text()).toBe('✎')
    await edits[0]!.trigger('click')
    expect(w.emitted('edit')).toEqual([[LINES[0]]])
    await w.get('[data-test="inspector-slot-open"]').trigger('click')
    expect(w.emitted('open')).toEqual([[LINES[0]]])
  })

  it('draws no edit button on a read-only Flow and keeps both open buttons', async () => {
    const w = await mountList(false)
    expect(w.findAll('[data-test="inspector-slot"]')).toHaveLength(3)
    expect(w.findAll('[data-test="inspector-slot-edit"]')).toHaveLength(0)
    expect(w.findAll('[data-test="inspector-slot-open"]')).toHaveLength(2)
  })
})
