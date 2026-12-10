import { describe, expect, it } from 'vitest'
import Button from '@/components/ui/Button.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('Button', () => {
  it('renders slot content as a real button with the default variant and size classes', async () => {
    const { wrapper } = await mountApp(Button, { slots: { default: 'Save' } })

    const el = wrapper.get('button')
    expect(el.text()).toBe('Save')
    expect(el.attributes('type')).toBe('button')
    expect(el.classes()).toContain('ui-btn--secondary')
    expect(el.classes()).toContain('ui-btn--md')
  })

  it('applies the requested variant and size classes', async () => {
    const { wrapper } = await mountApp(Button, { props: { variant: 'primary', size: 'lg' }, slots: { default: 'Go' } })

    expect(wrapper.classes()).toContain('ui-btn--primary')
    expect(wrapper.classes()).toContain('ui-btn--lg')
  })

  it('emits a click when enabled', async () => {
    const { wrapper } = await mountApp(Button, { slots: { default: 'Click' } })

    await wrapper.trigger('click')

    expect(wrapper.emitted('click')).toHaveLength(1)
  })

  it('is disabled and does not emit click when disabled', async () => {
    const { wrapper } = await mountApp(Button, { props: { disabled: true }, slots: { default: 'Click' } })

    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    await wrapper.trigger('click')
    expect(wrapper.emitted('click')).toBeUndefined()
  })

  it('is disabled while loading, and shows a busy state', async () => {
    const { wrapper } = await mountApp(Button, { props: { loading: true }, slots: { default: 'Save' } })

    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    expect(wrapper.get('button').attributes('aria-busy')).toBe('true')
    expect(wrapper.find('.ui-btn-spinner').exists()).toBe(true)
  })

  it('is keyboard-focusable when enabled, with no tabindex removing it from the tab order', async () => {
    const { wrapper } = await mountApp(Button, { slots: { default: 'Focus me' } })

    // The button is on screen with its label before the "no tabindex, not disabled" checks.
    const el = wrapper.get('button')
    expect(el.text()).toBe('Focus me')
    expect(el.classes()).toContain('ui-btn--secondary')
    expect(el.attributes('tabindex')).toBeUndefined()
    expect(el.attributes('disabled')).toBeUndefined()
  })

  it('forwards the submit type', async () => {
    const { wrapper } = await mountApp(Button, { props: { type: 'submit' }, slots: { default: 'Submit' } })

    expect(wrapper.get('button').attributes('type')).toBe('submit')
  })
})
