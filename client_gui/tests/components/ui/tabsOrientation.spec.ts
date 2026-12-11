import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import Tabs from '@/components/ui/Tabs.vue'

// v02test.0096 ④: the tabs move with ↑ ↓ when vertical and keep ← → for the default row.
describe('ui Tabs orientation (v02test.0096, item 4)', () => {
  it('moves with up and down when vertical and keeps left and right for the default row', async () => {
    const tabs = [{ key: 'a', label: 'A' }, { key: 'b', label: 'B' }]
    const { wrapper: v } = await mountApp(Tabs, { props: { tabs, modelValue: 'a', orientation: 'vertical' } })
    await v.findAll('button')[0].trigger('keydown', { key: 'ArrowRight' })
    expect(v.emitted('update:modelValue')).toBeUndefined()
    await v.findAll('button')[0].trigger('keydown', { key: 'ArrowDown' })
    expect(v.emitted('update:modelValue')?.[0]).toEqual(['b'])
    const { wrapper: h } = await mountApp(Tabs, { props: { tabs, modelValue: 'a' } })
    expect(h.get('[role="tablist"]').attributes('aria-orientation')).toBe('horizontal')
    await h.findAll('button')[0].trigger('keydown', { key: 'ArrowRight' })
    expect(h.emitted('update:modelValue')?.[0]).toEqual(['b'])
    await settle()
  })
})
