import { describe, expect, it } from 'vitest'
import ErrorState from '@/components/ui/ErrorState.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('ErrorState', () => {
  it('renders the caller-supplied title and message with the default danger tone', async () => {
    const { wrapper } = await mountApp(ErrorState, { props: { title: 'Failed to load', message: 'Please try again.' } })
    expect(wrapper.find('.ui-error-state-title').text()).toBe('Failed to load')
    expect(wrapper.find('.ui-error-state-message').text()).toBe('Please try again.')
    expect(wrapper.classes()).toContain('ui-error-state--danger')
  })

  it('applies the warning tone', async () => {
    const { wrapper } = await mountApp(ErrorState, { props: { title: 'Partial result', tone: 'warning' } })
    expect(wrapper.classes()).toContain('ui-error-state--warning')
  })

  it('renders optional details and action slots, both owned by the caller', async () => {
    const { wrapper } = await mountApp(ErrorState, {
      props: { title: 'Failed to load' },
      slots: {
        details: '<pre class="raw-details">Timeout</pre>',
        action: '<button class="retry-btn">Retry</button>',
      },
    })
    expect(wrapper.find('.raw-details').exists()).toBe(true)
    expect(wrapper.find('.retry-btn').exists()).toBe(true)
  })

  it('applies compact density', async () => {
    const { wrapper } = await mountApp(ErrorState, { props: { title: 'Failed to load', compact: true } })
    expect(wrapper.classes()).toContain('ui-error-state--compact')
  })

  it('is announced via role alert', async () => {
    const { wrapper } = await mountApp(ErrorState, { props: { title: 'Failed to load' } })
    expect(wrapper.attributes('role')).toBe('alert')
  })

  it('has no props for API, router or store access, so retry stays entirely the caller action slot', async () => {
    const { wrapper } = await mountApp(ErrorState, { props: { title: 'Failed to load' } })
    expect(wrapper.props()).toEqual({ title: 'Failed to load', message: undefined, tone: 'danger', compact: false })
  })
})
