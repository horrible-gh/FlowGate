import { describe, expect, it } from 'vitest'
import LoadingState from '@/components/ui/LoadingState.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('LoadingState', () => {
  it('renders with the default label and md size', async () => {
    const { wrapper } = await mountApp(LoadingState)
    expect(wrapper.text()).toContain('Loading')
    expect(wrapper.classes()).toContain('ui-loading-state--md')
  })

  it('renders a custom label', async () => {
    const { wrapper } = await mountApp(LoadingState, { props: { label: 'Fetching projects' } })
    expect(wrapper.text()).toContain('Fetching projects')
  })

  it('applies the requested size', async () => {
    const { wrapper } = await mountApp(LoadingState, { props: { size: 'lg' } })
    expect(wrapper.classes()).toContain('ui-loading-state--lg')
  })

  it('supports an inline layout variant', async () => {
    const { wrapper } = await mountApp(LoadingState, { props: { inline: true } })
    expect(wrapper.classes()).toContain('ui-loading-state--inline')
  })

  it('exposes aria-busy and a polite status live region', async () => {
    const { wrapper } = await mountApp(LoadingState)
    expect(wrapper.attributes('role')).toBe('status')
    expect(wrapper.attributes('aria-busy')).toBe('true')
    expect(wrapper.attributes('aria-live')).toBe('polite')
  })

  it('has no props that fetch data or read a store itself', async () => {
    const { wrapper } = await mountApp(LoadingState, { props: { label: 'Loading projects' } })
    expect(wrapper.props()).toEqual({ label: 'Loading projects', size: 'md', inline: false })
  })
})
