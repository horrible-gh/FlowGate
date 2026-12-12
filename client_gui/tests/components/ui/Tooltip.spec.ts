import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import Tooltip from '@/components/ui/Tooltip.vue'
import { mountApp } from '@testkit/mount/mountApp'

const BUBBLE = '.ui-tooltip'

// The bubble is teleported to <body>, so it is looked up on the document rather than inside the mounted wrapper.
function mountTooltip(props: Record<string, unknown>, trigger: () => ReturnType<typeof h>) {
  return mountApp(Tooltip, { props, slots: { default: trigger } })
}

describe('Tooltip', () => {
  it('shows the bubble on mouseenter and hides it on mouseleave', async () => {
    const { wrapper } = await mountTooltip({ text: '알림 (준비 중)' }, () => h('button', 'bell'))

    // The trigger is on screen before the "no bubble yet" check, so an unrendered Tooltip cannot pass it.
    expect(wrapper.get('.ui-tooltip-wrap').exists()).toBe(true)
    expect(wrapper.get('button').text()).toBe('bell')
    expect(document.querySelector(BUBBLE)).toBeNull()

    await wrapper.get('.ui-tooltip-wrap').trigger('mouseenter')
    expect(document.querySelector(BUBBLE)?.textContent).toBe('알림 (준비 중)')

    await wrapper.get('.ui-tooltip-wrap').trigger('mouseleave')
    expect(document.querySelector(BUBBLE)).toBeNull()
  })

  it('shows on focus and hides on blur, so it is keyboard accessible', async () => {
    const { wrapper } = await mountTooltip({ text: '설명' }, () => h('button', 'x'))

    await wrapper.get('.ui-tooltip-wrap').trigger('focusin')
    expect(document.querySelector(BUBBLE)?.textContent).toBe('설명')

    await wrapper.get('.ui-tooltip-wrap').trigger('focusout')
    expect(document.querySelector(BUBBLE)).toBeNull()
  })

  it('hides on Escape', async () => {
    const { wrapper } = await mountTooltip({ text: '설명' }, () => h('button', 'x'))

    await wrapper.get('.ui-tooltip-wrap').trigger('mouseenter')
    expect(document.querySelector(BUBBLE)).not.toBeNull()

    await wrapper.get('.ui-tooltip-wrap').trigger('keydown', { key: 'Escape' })
    expect(document.querySelector(BUBBLE)).toBeNull()
  })

  it('never shows a bubble when no text is given', async () => {
    const { wrapper } = await mountTooltip({}, () => h('button', 'x'))

    expect(wrapper.find('.ui-tooltip-wrap').exists()).toBe(true)
    expect(wrapper.get('button').text()).toBe('x')
    await wrapper.get('.ui-tooltip-wrap').trigger('mouseenter')
    expect(document.querySelector(BUBBLE)).toBeNull()
  })

  it('connects the trigger to the bubble via aria-describedby so a screen reader on the focused control finds it', async () => {
    const { wrapper } = await mountTooltip({ text: '알림 (준비 중)' }, () => h('button', 'bell'))

    const trigger = wrapper.get('button')
    expect(trigger.text()).toBe('bell')
    expect(trigger.attributes('aria-describedby')).toBeUndefined()

    await wrapper.get('.ui-tooltip-wrap').trigger('focusin')
    const bubble = document.querySelector(BUBBLE)
    expect(bubble).not.toBeNull()
    expect(bubble?.id).toBeTruthy()
    expect(trigger.attributes('aria-describedby')).toBe(bubble?.id)

    await wrapper.get('.ui-tooltip-wrap').trigger('focusout')
    expect(trigger.attributes('aria-describedby')).toBeUndefined()
  })

  it('preserves a pre-existing aria-describedby on the trigger and only removes its own id', async () => {
    const { wrapper } = await mountTooltip({ text: '알림 (준비 중)' }, () =>
      h('button', { 'aria-describedby': 'external-hint' }, 'bell'),
    )

    const trigger = wrapper.get('button')
    expect(trigger.attributes('aria-describedby')).toBe('external-hint')

    await wrapper.get('.ui-tooltip-wrap').trigger('focusin')
    const bubble = document.querySelector(BUBBLE)
    const tokens = trigger.attributes('aria-describedby')?.split(/\s+/) ?? []
    expect(tokens).toContain('external-hint')
    expect(tokens).toContain(bubble?.id)

    await wrapper.get('.ui-tooltip-wrap').trigger('focusout')
    expect(trigger.attributes('aria-describedby')).toBe('external-hint')
  })

  it('does not change the trigger layout because the wrapper renders no box of its own', async () => {
    const { wrapper } = await mountTooltip({ text: 'x' }, () => h('button', 'x'))

    expect(wrapper.get('.ui-tooltip-wrap').element.tagName).toBe('SPAN')
  })
})
