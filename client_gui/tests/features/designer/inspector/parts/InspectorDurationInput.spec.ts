import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import InspectorDurationInput from '@/features/designer/inspector/parts/InspectorDurationInput.vue'
import InspectorRunSettings from '@/features/designer/inspector/parts/InspectorRunSettings.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

const mountInput = (props: Record<string, unknown>) => mountApp(InspectorDurationInput, { props: { min: 60, max: 1800, testId: 'd', ...props } })

/** types into the box without leaving it (no change event). */
async function type(box: ReturnType<VueWrapper<any>['get']>, text: string) {
  (box.element as HTMLInputElement).value = text; await box.trigger('input')
}

describe('InspectorDurationInput', () => {
  it('Esc puts the shown value back; Enter takes the number', async () => {
    const { wrapper: w } = await mountInput({ modelValue: 120 })
    const box = w.get('[data-test="d-amount"]')
    await type(box, '7'); await box.trigger('keydown', { key: 'Escape' }); await settle(2)
    expect((box.element as HTMLInputElement).value).toBe('2')
    expect(w.emitted('update:modelValue')).toBeUndefined()
    await type(box, '7'); await box.trigger('keydown', { key: 'Enter' })
    expect(w.emitted('update:modelValue')).toEqual([[420]])
  })

  it('a number typed above the range is moved to the highest value and said so; one inside it clears the line', async () => {
    const { wrapper: w } = await mountInput({ modelValue: 120 })
    const box = w.get('[data-test="d-amount"]')
    await type(box, '45'); await box.trigger('keydown', { key: 'Enter' }); await settle(2)
    expect(w.emitted('update:modelValue')).toEqual([[1800]])
    expect(w.get('[data-test="d-note"]').attributes('data-clamped')).toBe('max')
    await w.setProps({ modelValue: 1800 }); await settle(2)
    expect((box.element as HTMLInputElement).value).toBe('30')
    await type(box, '10'); await box.trigger('focusout'); await settle(2)
    expect(w.emitted('update:modelValue')!.at(-1)).toEqual([600])
    expect(w.find('[data-test="d-note"]').exists()).toBe(false)
  })

  it('typing a number and then picking a unit keeps the number: [4][hour] → 90 → minute sends 5400 once, in the real focus order', async () => {
    const { wrapper: w } = await mountInput({ modelValue: 14400, min: 1800, max: 14400 })
    const box = w.get('[data-test="d-amount"]').element as HTMLInputElement
    const unit = w.get('[data-test="d-unit"]').element as HTMLSelectElement
    box.focus()
    box.value = '90'; box.dispatchEvent(new Event('input', { bubbles: true }))
    // what a browser does on a click on the unit box: the number box's change, then focus moves (blur / focusout with
    // the unit box as relatedTarget), then the unit box's change
    box.dispatchEvent(new Event('change', { bubbles: true }))
    unit.focus()
    expect(document.activeElement).toBe(unit)
    await settle(2)
    expect(w.emitted('update:modelValue')).toBeUndefined()
    expect(box.value).toBe('90')
    unit.value = 'minute'; unit.dispatchEvent(new Event('change', { bubbles: true })); await settle(2)
    expect(w.emitted('update:modelValue')).toEqual([[5400]])
    await w.setProps({ modelValue: 5400 }); await settle(2)
    expect([box.value, unit.value]).toEqual(['90', 'minute'])
    expect(w.find('[data-test="d-note"]').exists()).toBe(false)
    // leaving the pair from the unit box without another pick sends nothing more
    unit.blur(); await settle(2)
    expect(w.emitted('update:modelValue')).toEqual([[5400]])
  })

  it('a number typed, focus moved to the unit box and then out of the pair: taken once in the shown unit', async () => {
    const outside = document.createElement('button'); document.body.appendChild(outside)
    try {
      const { wrapper: w } = await mountInput({ modelValue: 120 })
      const box = w.get('[data-test="d-amount"]').element as HTMLInputElement
      const unit = w.get('[data-test="d-unit"]').element as HTMLSelectElement
      box.focus(); box.value = '5'; box.dispatchEvent(new Event('input', { bubbles: true }))
      unit.focus(); await settle(2)
      expect(w.emitted('update:modelValue')).toBeUndefined()
      outside.focus(); await settle(2)
      expect(w.emitted('update:modelValue')).toEqual([[300]])
    } finally { outside.remove() }
  })

  it('a negative whole number is moved to the lowest value and said so', async () => {
    const { wrapper: w } = await mountInput({ modelValue: 120 })
    const box = w.get('[data-test="d-amount"]')
    await type(box, '-1'); await box.trigger('keydown', { key: 'Enter' }); await settle(2)
    expect(w.emitted('update:modelValue')).toEqual([[60]])
    expect(w.get('[data-test="d-note"]').attributes('data-clamped')).toBe('min')
    expect(w.get('[data-test="d-note"]').text()).toBe('최소값 1분에 맞췄습니다')
  })

  it('no value gives an empty box; disabled sends nothing', async () => {
    const { wrapper: w } = await mountInput({ modelValue: null, disabled: true })
    expect((w.get('[data-test="d-amount"]').element as HTMLInputElement).value).toBe('')
    await w.get('[data-test="d-amount"]').setValue('5'); await w.get('[data-test="d-amount"]').trigger('focusout')
    expect(w.emitted('update:modelValue')).toBeUndefined()
  })

  it('the legacy run block draws a field given with duration as the boxes and sends seconds text', async () => {
    const { wrapper: w } = await mountApp(InspectorRunSettings, { props: { fields: { time_limit_sec: { value: '14400', options: [], duration: { min: 1800, max: 14400 } } }, advancedOpen: true } })
    expect((w.get('[data-test="inspector-run-settings-time_limit_sec-amount"]').element as HTMLInputElement).value).toBe('4')
    await w.get('[data-test="inspector-run-settings-time_limit_sec-amount"]').setValue('3')
    await w.get('[data-test="inspector-run-settings-time_limit_sec-amount"]').trigger('focusout')
    expect(w.emitted('update:field')).toEqual([['time_limit_sec', '10800']])
  })
})
