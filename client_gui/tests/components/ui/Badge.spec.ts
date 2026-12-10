import { describe, expect, it } from 'vitest'
import Badge from '@/components/ui/Badge.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('Badge', () => {
  it('renders the slot label with the default neutral and md classes', async () => {
    const { wrapper } = await mountApp(Badge, { slots: { default: '준비 중' } })

    expect(wrapper.text()).toBe('준비 중')
    expect(wrapper.classes()).toContain('ui-badge--neutral')
    expect(wrapper.classes()).toContain('ui-badge--md')
  })

  it('applies the requested tone and size', async () => {
    const { wrapper } = await mountApp(Badge, { props: { tone: 'danger', size: 'sm' }, slots: { default: 'Conflict' } })

    expect(wrapper.classes()).toContain('ui-badge--danger')
    expect(wrapper.classes()).toContain('ui-badge--sm')
  })

  it('renders an optional icon slot', async () => {
    const { wrapper } = await mountApp(Badge, { slots: { icon: '<svg data-testid="icon" />', default: 'Info' } })

    expect(wrapper.find('[data-testid="icon"]').exists()).toBe(true)
  })

  it('has no props that carry a domain meaning, only label and presentation', async () => {
    const { wrapper } = await mountApp(Badge, { props: { tone: 'success' }, slots: { default: 'Done' } })
    // The badge maps nothing from a Git, approval or document status; that mapping belongs to the caller.
    expect(wrapper.props()).toEqual({ tone: 'success', size: 'md' })
  })
})
