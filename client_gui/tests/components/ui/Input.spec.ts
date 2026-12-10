import { describe, expect, it } from 'vitest'
import Input from '@/components/ui/Input.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('Input', () => {
  it('renders the bound value and placeholder', async () => {
    const { wrapper } = await mountApp(Input, { props: { modelValue: 'hello', placeholder: 'Search…' } })

    const el = wrapper.get('input')
    expect((el.element as HTMLInputElement).value).toBe('hello')
    expect(el.attributes('placeholder')).toBe('Search…')
  })

  it('emits update:modelValue when typed into', async () => {
    const { wrapper } = await mountApp(Input, { props: { modelValue: '' } })

    await wrapper.get('input').setValue('flow')

    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['flow'])
  })

  it('supports disabled and readonly states', async () => {
    const disabled = await mountApp(Input, { props: { disabled: true } })
    expect(disabled.wrapper.get('input').attributes('disabled')).toBeDefined()

    const readonly = await mountApp(Input, { props: { readonly: true } })
    expect(readonly.wrapper.get('input').attributes('readonly')).toBeDefined()
  })

  it('marks invalid state with aria-invalid', async () => {
    const { wrapper } = await mountApp(Input, { props: { invalid: true } })

    expect(wrapper.get('input').attributes('aria-invalid')).toBe('true')
    expect(wrapper.classes()).toContain('is-invalid')
  })

  it('forwards the type prop', async () => {
    const { wrapper } = await mountApp(Input, { props: { type: 'search' } })

    expect(wrapper.get('input').attributes('type')).toBe('search')
  })
})
