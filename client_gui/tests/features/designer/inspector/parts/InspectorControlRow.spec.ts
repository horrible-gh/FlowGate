import { describe, expect, it } from 'vitest'
import { h } from 'vue'
import InspectorControlRow from '@/features/designer/inspector/parts/InspectorControlRow.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('InspectorControlRow', () => {
  it('shows the label with its hint and the control', async () => {
    const { wrapper: w } = await mountApp(InspectorControlRow, {
      props: { label: '지시 AI', hint: '지시서를 쓰는 AI' },
      slots: { default: () => h('select', { 'data-test': 'ctl' }) },
    })
    expect(w.get('[data-test="inspector-control-row"]').attributes('data-label')).toBe('지시 AI')
    expect(w.get('.inspector-control-label').attributes('title')).toBe('지시서를 쓰는 AI')
    expect(w.get('[data-test="ctl"]').exists()).toBe(true)
  })
})
