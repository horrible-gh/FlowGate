import { describe, expect, it } from 'vitest'
import { h } from 'vue'
import InspectorBlock from '@/features/designer/inspector/parts/InspectorBlock.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('InspectorBlock', () => {
  it('shows its title line (title, sub text, head slot) and dims its body when locked', async () => {
    const { wrapper: w } = await mountApp(InspectorBlock, {
      props: { title: '안전 한도', sub: '시스템 기본값', locked: true },
      slots: { head: () => h('button', { 'data-test': 'head' }, '고급'), default: () => h('p', { 'data-test': 'body' }, 'rows') },
    })
    expect(w.get('[data-test="inspector-block-title"]').text()).toBe('안전 한도')
    expect(w.get('[data-test="inspector-block-sub"]').text()).toBe('시스템 기본값')
    expect(w.get('[data-test="head"]').exists()).toBe(true)
    expect(w.get('[data-test="body"]').exists()).toBe(true)
    expect(w.get('[data-test="inspector-block"]').classes()).toContain('is-locked')
    expect(w.get('[data-test="inspector-block"]').attributes('aria-disabled')).toBe('true')
    const { wrapper: bare } = await mountApp(InspectorBlock, { slots: { default: () => 'x' } })
    expect(bare.get('[data-test="inspector-block"]').text()).toBe('x')
    expect(bare.find('.inspector-block-head').exists()).toBe(false)
  })
})
