import { describe, expect, it } from 'vitest'
import Toggle from '@/components/ui/Toggle.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('Toggle', () => {
  it('renders as an accessible switch reflecting its value', async () => {
    const { wrapper } = await mountApp(Toggle, { props: { modelValue: true, ariaLabel: 'Enabled' } })

    const el = wrapper.get('button')
    expect(el.attributes('role')).toBe('switch')
    expect(el.attributes('aria-checked')).toBe('true')
    expect(el.attributes('aria-label')).toBe('Enabled')
    expect(wrapper.classes()).toContain('is-on')
  })

  it('emits update:modelValue with the flipped value on click', async () => {
    const { wrapper } = await mountApp(Toggle, { props: { modelValue: false } })

    await wrapper.trigger('click')

    expect(wrapper.emitted('update:modelValue')).toEqual([[true]])
  })

  it('is keyboard-activatable through native button semantics', async () => {
    const { wrapper } = await mountApp(Toggle, { props: { modelValue: false } })

    expect(wrapper.get('button').element.tagName).toBe('BUTTON')
    expect(wrapper.get('button').attributes('disabled')).toBeUndefined()
  })

  it('does not emit when disabled', async () => {
    const { wrapper } = await mountApp(Toggle, { props: { modelValue: false, disabled: true } })

    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    await wrapper.trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })
})
