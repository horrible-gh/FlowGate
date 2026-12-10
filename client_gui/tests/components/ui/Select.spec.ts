import { describe, expect, it } from 'vitest'
import Select from '@/components/ui/Select.vue'
import { mountApp } from '@testkit/mount/mountApp'

const OPTIONS = [
  { value: 'a', label: 'Alpha' },
  { value: 'b', label: 'Beta', disabled: true },
]

describe('Select', () => {
  it('renders each option with its label', async () => {
    const { wrapper } = await mountApp(Select, { props: { options: OPTIONS, modelValue: 'a' } })

    const options = wrapper.findAll('option')
    expect(options.map((o) => o.text())).toEqual(['Alpha', 'Beta'])
    expect(options[1].attributes('disabled')).toBeDefined()
  })

  it('shows a disabled placeholder option when given one and nothing is selected', async () => {
    const { wrapper } = await mountApp(Select, { props: { options: OPTIONS, placeholder: 'Choose…' } })

    const first = wrapper.get('option')
    expect(first.text()).toBe('Choose…')
    expect(first.attributes('disabled')).toBeDefined()
  })

  it('emits update:modelValue on change, as a keyboard-selectable native control', async () => {
    const { wrapper } = await mountApp(Select, { props: { options: OPTIONS, modelValue: 'a' } })

    await wrapper.get('select').setValue('a')
    await wrapper.get('select').trigger('change')

    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['a'])
  })

  it('supports a disabled select', async () => {
    const { wrapper } = await mountApp(Select, { props: { options: OPTIONS, disabled: true } })

    expect(wrapper.get('select').attributes('disabled')).toBeDefined()
  })
})
