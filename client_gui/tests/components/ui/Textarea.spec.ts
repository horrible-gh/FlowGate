import { describe, expect, it } from 'vitest'
import Textarea from '@/components/ui/Textarea.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('Textarea', () => {
  it('renders the bound value and placeholder', async () => {
    const { wrapper } = await mountApp(Textarea, { props: { modelValue: 'notes', placeholder: 'Write…' } })

    const el = wrapper.get('textarea')
    expect((el.element as HTMLTextAreaElement).value).toBe('notes')
    expect(el.attributes('placeholder')).toBe('Write…')
  })

  it('emits update:modelValue when typed into', async () => {
    const { wrapper } = await mountApp(Textarea, { props: { modelValue: '' } })

    await wrapper.get('textarea').setValue('line one')

    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['line one'])
  })

  it('supports disabled and readonly states', async () => {
    const disabled = await mountApp(Textarea, { props: { disabled: true } })
    expect(disabled.wrapper.get('textarea').attributes('disabled')).toBeDefined()

    const readonly = await mountApp(Textarea, { props: { readonly: true } })
    expect(readonly.wrapper.get('textarea').attributes('readonly')).toBeDefined()
  })

  it('applies the requested rows', async () => {
    const { wrapper } = await mountApp(Textarea, { props: { rows: 8 } })

    expect(wrapper.get('textarea').attributes('rows')).toBe('8')
  })

  it('marks invalid state with aria-invalid', async () => {
    const { wrapper } = await mountApp(Textarea, { props: { invalid: true } })

    expect(wrapper.get('textarea').attributes('aria-invalid')).toBe('true')
  })
})
