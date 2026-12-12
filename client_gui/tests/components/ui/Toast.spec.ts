import { describe, expect, it } from 'vitest'
import Toast from '@/components/ui/Toast.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'

// The auto-dismiss timer is armed on mount, so the fake clock is started before the toast is mounted.
async function mountToast(options: Parameters<typeof mountApp>[1]) {
  const clock = fakeClock()
  const mounted = await mountApp(Toast, options)
  return { ...mounted, clock }
}

describe('Toast', () => {
  it('renders the caller-supplied message with the default neutral tone', async () => {
    const { wrapper } = await mountToast({ slots: { default: 'Saved' } })
    expect(wrapper.text()).toContain('Saved')
    expect(wrapper.classes()).toContain('ui-toast--neutral')
  })

  it('applies the requested tone', async () => {
    const { wrapper } = await mountToast({ props: { tone: 'success' }, slots: { default: 'Copied' } })
    expect(wrapper.classes()).toContain('ui-toast--success')
  })

  it('emits dismiss when the close button is clicked', async () => {
    const { wrapper } = await mountToast({ slots: { default: 'Saved' } })
    await wrapper.find('.ui-toast-close').trigger('click')
    expect(wrapper.emitted('dismiss')).toHaveLength(1)
  })

  it('auto-dismisses after the default duration', async () => {
    const { wrapper, clock } = await mountToast({ slots: { default: 'Saved' } })
    // The toast is on screen before any "not dismissed yet" check, so an unrendered Toast cannot pass them.
    expect(wrapper.text()).toContain('Saved')
    expect(wrapper.classes()).toContain('ui-toast')
    expect(wrapper.emitted('dismiss')).toBeUndefined()
    await clock.advance(3999)
    expect(wrapper.emitted('dismiss')).toBeUndefined()
    await clock.advance(1)
    expect(wrapper.emitted('dismiss')).toHaveLength(1)
  })

  it('supports a controlled duration', async () => {
    const { wrapper, clock } = await mountToast({ props: { duration: 1000 }, slots: { default: 'Saved' } })
    expect(wrapper.text()).toContain('Saved')
    await clock.advance(999)
    expect(wrapper.emitted('dismiss')).toBeUndefined()
    await clock.advance(1)
    expect(wrapper.emitted('dismiss')).toHaveLength(1)
  })

  it('never auto-dismisses when duration is disabled with 0 or null', async () => {
    const zero = await mountToast({ props: { duration: 0 }, slots: { default: 'Pinned' } })
    const nullDuration = await mountApp(Toast, { props: { duration: null }, slots: { default: 'Pinned' } })
    expect(zero.wrapper.text()).toContain('Pinned')
    expect(nullDuration.wrapper.text()).toContain('Pinned')
    await zero.clock.advance(60_000)
    expect(zero.wrapper.text()).toContain('Pinned')
    expect(nullDuration.wrapper.text()).toContain('Pinned')
    expect(zero.wrapper.emitted('dismiss')).toBeUndefined()
    expect(nullDuration.wrapper.emitted('dismiss')).toBeUndefined()
  })

  it('uses role status and polite for regular tones and role alert and assertive for danger', async () => {
    const info = await mountToast({ props: { tone: 'info' }, slots: { default: 'Info' } })
    expect(info.wrapper.attributes('role')).toBe('status')
    expect(info.wrapper.attributes('aria-live')).toBe('polite')

    const danger = await mountApp(Toast, { props: { tone: 'danger', duration: 0 }, slots: { default: 'Failed' } })
    expect(danger.wrapper.attributes('role')).toBe('alert')
    expect(danger.wrapper.attributes('aria-live')).toBe('assertive')
  })

  it('never steals keyboard focus, including at auto-dismiss time', async () => {
    const trigger = document.createElement('button')
    document.body.appendChild(trigger)
    trigger.focus()
    expect(document.activeElement).toBe(trigger)

    const { wrapper, clock } = await mountToast({ slots: { default: 'Saved' } })
    expect(wrapper.text()).toContain('Saved')
    expect(document.activeElement).toBe(trigger)
    await clock.advance(4000)
    expect(wrapper.emitted('dismiss')).toHaveLength(1)
    expect(document.activeElement).toBe(trigger)
  })
})
