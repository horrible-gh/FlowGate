import { defineComponent, h } from 'vue'
import { describe, expect, it } from 'vitest'
import InspectorSlotList, { type InspectorSlotView } from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { mountApp } from '@testkit/mount/mountApp'

// The slot list draws the `io` group of a line before the line's buttons, only on a line that stands for a document of its own, and a
// caller that gives no group keeps its lines as they were.

const Probe = defineComponent({
  props: { docId: { type: String, required: true } },
  setup: (props) => () => h('span', { 'data-test': 'io-probe', 'data-doc': props.docId }),
})

const LINES: InspectorSlotView[] = [
  { key: 'instruction', name: '지시서', id: 'd.1', open: 'enabled' },
  { key: 'blank', name: '레포트', id: 'd.2', open: 'enabled', blank: true },
  { key: 'missing', name: '빈 줄', id: null, empty: true, open: 'none' },
  { key: 'result', kind: 'result', name: '확인 결과', id: 'd.3', open: 'enabled' },
  { key: 'nav', name: '전개', id: 'd.4', open: 'enabled', nav: { label: 'Git' } },
]

async function mountList(withIo: boolean) {
  const { wrapper } = await mountApp(InspectorSlotList, {
    props: { slots: LINES, editable: true },
    slots: withIo ? { io: ({ docId }: { docId: string }) => h(Probe, { docId }) } : {},
  })
  return wrapper
}

describe('the slot list io slot', () => {
  it('draws the group on a document line and a blank one, not on an empty, result or nav line', async () => {
    const wrapper = await mountList(true)
    const rows = wrapper.findAll('[data-test="inspector-slot"]')
    const probe = (row: (typeof rows)[number]) => row.find('[data-test="io-probe"]')
    expect(rows.map((row) => (probe(row).exists() ? probe(row).attributes('data-doc') : null))).toEqual(['d.1', 'd.2', null, null, null])
  })

  it("puts the group in its own column right before the line's buttons, which keep their order", async () => {
    const wrapper = await mountList(true)
    const row = wrapper.findAll('[data-test="inspector-slot"]')[0]
    const children = [...row.element.children].map((node) => node.getAttribute('data-test') ?? node.className)
    expect(children.slice(-2)).toEqual(['inspector-slot-io', 'inspector-slot-buttons'])
    expect(row.classes()).toContain('has-io')
    expect(row.get('[data-test="inspector-slot-buttons"]').findAll('button').map((button) => button.attributes('data-test'))).toEqual([
      'inspector-slot-history',
      'inspector-slot-open',
      'inspector-slot-edit',
    ])
  })

  it('keeps the lines of a caller without the io slot as they were', async () => {
    const wrapper = await mountList(false)
    expect(wrapper.find('[data-test="inspector-slot-io"]').exists()).toBe(false)
    expect(wrapper.findAll('.has-io')).toHaveLength(0)
  })
})
