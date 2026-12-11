import { describe, expect, it } from 'vitest'
import IconButton from '@/components/ui/IconButton.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('IconButton', () => {
  it('requires an accessible label and renders it as aria-label', async () => {
    const { wrapper } = await mountApp(IconButton, { props: { label: '알림' }, slots: { default: '<svg />' } })

    const el = wrapper.get('button')
    expect(el.attributes('aria-label')).toBe('알림')
    expect(el.attributes('type')).toBe('button')
  })

  it('does not render a native title unless one is explicitly given', async () => {
    const withoutTitle = await mountApp(IconButton, { props: { label: '알림' } })
    expect(withoutTitle.wrapper.get('button').attributes('aria-label')).toBe('알림')
    expect(withoutTitle.wrapper.get('button').attributes('title')).toBeUndefined()

    const withTitle = await mountApp(IconButton, { props: { label: '알림', title: '알림 (준비 중)' } })
    expect(withTitle.wrapper.get('button').attributes('title')).toBe('알림 (준비 중)')
  })

  it('emits a click when enabled', async () => {
    const { wrapper } = await mountApp(IconButton, { props: { label: '닫기' } })

    await wrapper.trigger('click')

    expect(wrapper.emitted('click')).toHaveLength(1)
  })

  it('is disabled and blocks click when disabled', async () => {
    const { wrapper } = await mountApp(IconButton, { props: { label: '닫기', disabled: true } })

    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    await wrapper.trigger('click')
    expect(wrapper.emitted('click')).toBeUndefined()
  })

  it('applies the requested size and variant classes', async () => {
    const { wrapper } = await mountApp(IconButton, { props: { label: '설정', size: 'lg', variant: 'secondary' } })

    expect(wrapper.classes()).toContain('ui-icon-btn--lg')
    expect(wrapper.classes()).toContain('ui-icon-btn--secondary')
  })
})
