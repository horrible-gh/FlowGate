import { describe, expect, it } from 'vitest'
import Tabs from '@/components/ui/Tabs.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const TABS = [
  { key: 'a', label: 'A' },
  { key: 'b', label: 'B' },
  { key: 'c', label: 'C', disabled: true },
]

const mountTabs = (props: Record<string, unknown> = {}) => mountApp(Tabs, { props: { tabs: TABS, modelValue: 'a', ...props } })

describe('Tabs', () => {
  it('marks the active tab through aria-selected and a class, purely from the modelValue it is given', async () => {
    const { wrapper } = await mountTabs({ modelValue: 'b' })

    const buttons = wrapper.findAll('button')
    expect(buttons.map((b) => b.attributes('aria-selected'))).toEqual(['false', 'true', 'false'])
    expect(buttons[1].classes()).toContain('is-active')
  })

  it('emits update:modelValue and change when a tab is clicked', async () => {
    const { wrapper } = await mountTabs()

    await wrapper.findAll('button')[1].trigger('click')

    expect(wrapper.emitted('update:modelValue')).toEqual([['b']])
    expect(wrapper.emitted('change')).toEqual([['b']])
  })

  it('never selects a disabled tab', async () => {
    const { wrapper } = await mountTabs()

    const disabledTab = wrapper.findAll('button')[2]
    expect(disabledTab.attributes('disabled')).toBeDefined()
    await disabledTab.trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  it('moves the selection with ArrowRight and ArrowLeft, skipping the disabled tab', async () => {
    const { wrapper } = await mountTabs()

    await wrapper.findAll('button')[0].trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['b'])

    await wrapper.findAll('button')[0].trigger('keydown', { key: 'ArrowLeft' })
    // From the first tab ArrowLeft wraps to the last enabled tab, which is 'b' because the disabled 'c' is skipped.
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual(['b'])
  })

  it('moves DOM focus to the newly selected tab on ArrowRight and ArrowLeft, not only the emitted value', async () => {
    const { wrapper } = await mountTabs()

    const buttons = wrapper.findAll('button')
    buttons[0].element.focus()
    expect(document.activeElement).toBe(buttons[0].element)

    await buttons[0].trigger('keydown', { key: 'ArrowRight' })
    await settle()
    expect(document.activeElement).toBe(buttons[1].element)

    await buttons[1].trigger('keydown', { key: 'ArrowLeft' })
    await settle()
    // The disabled 'c' is outside the enabled cycle, so ArrowLeft from 'b' moves back to 'a'.
    expect(document.activeElement).toBe(buttons[0].element)
  })

  it('carries no router or feature-state dependency, so only tabs and modelValue drive it', async () => {
    const { wrapper, router } = await mountTabs({ ariaLabel: 'Sections' })

    expect(router).toBeNull()
    expect(wrapper.get('[role="tablist"]').attributes('aria-label')).toBe('Sections')
  })
})
