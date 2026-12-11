import { describe, expect, it } from 'vitest'
import Alert from '@/components/ui/Alert.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'

describe('Alert', () => {
  it('renders the default info tone with title and message content', async () => {
    const { wrapper } = await mountApp(Alert, {
      props: { title: 'Heads up' },
      slots: { default: 'Please check your network connection.' },
    })
    expect(wrapper.classes()).toContain('ui-alert--info')
    expect(wrapper.find('.ui-alert-title').text()).toBe('Heads up')
    expect(wrapper.find('.ui-alert-message').text()).toBe('Please check your network connection.')
  })

  it('applies the requested tone', async () => {
    const { wrapper } = await mountApp(Alert, { props: { tone: 'danger' }, slots: { default: 'Failed' } })
    expect(wrapper.classes()).toContain('ui-alert--danger')
  })

  it('omits the title paragraph when no title is given', async () => {
    const { wrapper } = await mountApp(Alert, { slots: { default: 'Just a message' } })
    expect(wrapper.find('.ui-alert-message').text()).toBe('Just a message')
    expect(wrapper.find('.ui-alert-title').exists()).toBe(false)
  })

  it('shows no close control by default, and one when dismissible is true', async () => {
    const notDismissible = await mountApp(Alert, { slots: { default: 'Info' } })
    expect(notDismissible.wrapper.find('.ui-alert-message').text()).toBe('Info')
    expect(notDismissible.wrapper.find('.ui-alert-close').exists()).toBe(false)

    const dismissible = await mountApp(Alert, { props: { dismissible: true }, slots: { default: 'Info' } })
    expect(dismissible.wrapper.find('.ui-alert-close').exists()).toBe(true)
    await dismissible.wrapper.find('.ui-alert-close').trigger('click')
    expect(dismissible.wrapper.emitted('dismiss')).toHaveLength(1)
  })

  it('renders an optional action slot, owned entirely by the caller', async () => {
    const { wrapper } = await mountApp(Alert, {
      slots: { default: 'Network error', action: '<button class="retry-btn">Retry</button>' },
    })
    expect(wrapper.find('.retry-btn').exists()).toBe(true)
  })

  it('stays rendered on its own, never auto-removing itself the way Toast does', async () => {
    const clock = fakeClock()
    const { wrapper } = await mountApp(Alert, { slots: { default: 'Persistent notice' } })
    await clock.advance(10_000)
    expect(wrapper.classes()).toContain('ui-alert')
    expect(wrapper.emitted('dismiss')).toBeUndefined()
  })

  it('never renders as a blocking dialog, independent of AlertDialog', async () => {
    const { wrapper } = await mountApp(Alert, { slots: { default: 'Info' } })
    expect(wrapper.classes()).toContain('ui-alert')
    expect(wrapper.attributes('aria-modal')).toBeUndefined()
    expect(wrapper.attributes('role')).not.toBe('alertdialog')
  })
})
