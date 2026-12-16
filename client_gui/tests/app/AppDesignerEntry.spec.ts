import { beforeEach, describe, expect, it } from 'vitest'
import {
  expectAppChrome,
  expectDesignerShell,
  openShellAt,
  startShellSession,
  waitForDesignerShell,
} from '@testkit/seed/app/shellEntryMount'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  startShellSession()
})

describe('the Designer entry points of the app shell', () => {
  it('opens the Designer Shell at /app/designer when the Sidebar designer entry is clicked', async () => {
    const { wrapper, router } = await openShellAt('/', { designer: true })

    await wrapper.get('[data-nav-key="designer"]').trigger('click')
    await waitForDesignerShell(wrapper)

    expect(router.currentRoute.value.fullPath).toBe('/designer')
    expect(router.currentRoute.value.name).toBe('designer')
    expect(window.location.pathname).toBe('/app/designer')
    expectDesignerShell(wrapper)
    expect(wrapper.find('.dash').exists()).toBe(false)
  })

  it('opens the Designer Shell when the Dashboard Designer card is clicked', async () => {
    const { wrapper, router } = await openShellAt('/', { designer: true })

    await wrapper.get('[data-card-key="designer"]').trigger('click')
    await waitForDesignerShell(wrapper)

    expect(router.currentRoute.value.fullPath).toBe('/designer')
    expectDesignerShell(wrapper)
  })

  it('renders the Shell and keeps the address when /designer is opened directly or refreshed', async () => {
    const { wrapper, router } = await openShellAt('/designer')

    expect(router.currentRoute.value.fullPath).toBe('/designer')
    expect(window.location.pathname).toBe('/app/designer')
    expectDesignerShell(wrapper)
  })

  it('keeps a deep designer address without a redirect and renders the same Shell', async () => {
    const { wrapper, router } = await openShellAt('/designer/x/y?tab=z')

    expect(router.currentRoute.value.fullPath).toBe('/designer/x/y?tab=z')
    expect(router.currentRoute.value.name).toBe('designer')
    expect(window.location.pathname + window.location.search).toBe('/app/designer/x/y?tab=z')
    expectDesignerShell(wrapper)
  })

  it('brings the Topbar and Sidebar back when the router leaves the Designer', async () => {
    const { wrapper, router } = await openShellAt('/designer')
    expectDesignerShell(wrapper)

    await router.push('/')
    await settle()
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expectAppChrome(wrapper)
    expect(wrapper.get('[data-nav-key="dashboard"]').classes()).toContain('active')

    await router.push('/designer/x')
    await settle()
    expectDesignerShell(wrapper)
  })
})
