import { describe, expect, it } from 'vitest'
import InspectorSegment from '@/features/designer/inspector/parts/InspectorSegment.vue'
import { mountApp } from '@testkit/mount/mountApp'

const OPTIONS = [
  { value: 'use', label: '사용' },
  { value: 'skip', label: '생략' },
]

const mountSegment = async (props: Record<string, unknown>) => (await mountApp(InspectorSegment, { props: { options: OPTIONS, modelValue: 'use', ...props } })).wrapper

describe('InspectorSegment', () => {
  it('is a radio group with the on option checked and emits update:modelValue only for another option', async () => {
    const w = await mountSegment({ ariaLabel: '지시서' })
    expect(w.get('[role="radiogroup"]').attributes('aria-label')).toBe('지시서')
    const [use, skip] = w.findAll('[data-test="inspector-segment-option"]')
    expect(use!.attributes('aria-checked')).toBe('true')
    expect(skip!.attributes('aria-checked')).toBe('false')
    await use!.trigger('click')
    expect(w.emitted('update:modelValue')).toBeUndefined()
    await skip!.trigger('click')
    expect(w.emitted('update:modelValue')).toEqual([['skip']])
  })

  it('keeps the look when disabled and refuses changes', async () => {
    const w = await mountSegment({ disabled: true })
    for (const option of w.findAll('[data-test="inspector-segment-option"]')) expect(option.attributes('disabled')).toBeDefined()
    await w.findAll('[data-test="inspector-segment-option"]')[1]!.trigger('click')
    expect(w.emitted('update:modelValue')).toBeUndefined()
  })

  it('shows the option in flight with a spinner over its kept label, marks it busy and refuses changes meanwhile', async () => {
    const w = await mountSegment({ loading: 'skip' })
    const [use, skip] = w.findAll('[data-test="inspector-segment-option"]')
    expect(skip!.attributes('aria-busy')).toBe('true')
    expect(skip!.classes()).toContain('is-loading')
    expect(skip!.find('[data-test="inspector-segment-spinner"]').exists()).toBe(true)
    expect(skip!.text()).toBe('생략')
    expect(use!.attributes('aria-busy')).toBeUndefined()
    expect(use!.find('[data-test="inspector-segment-spinner"]').exists()).toBe(false)
    await skip!.trigger('click')
    expect(w.emitted('update:modelValue')).toBeUndefined()
    await w.setProps({ loading: null })
    expect(w.find('[data-test="inspector-segment-spinner"]').exists()).toBe(false)
    await w.findAll('[data-test="inspector-segment-option"]')[1]!.trigger('click')
    expect(w.emitted('update:modelValue')).toEqual([['skip']])
  })
})
