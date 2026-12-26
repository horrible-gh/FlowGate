import { h } from 'vue'
import { describe, expect, it, onTestFinished } from 'vitest'
import { PaneScope } from '@/core/overlay/panes'
import { closeLicenseWindow, LICENSE_PROJECT_TAB, licenseWindowState } from '@/features/licenses'
import SettingsNav from '@/features/settings/components/SettingsNav.vue'
import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { mountApp } from '@testkit/mount/mountApp'

const ABOUT = '[data-testid="settings-about"]'
const mountIn = (pane: string) => mountApp({ render: () => h(PaneScope, { pane }, () => h(SettingsNav, { current: null })) }, { route: '/settings' })

describe('the version and the open-source notices of the settings list', () => {
  it('are in the Settings tab, and open the license window', async () => {
    onTestFinished(() => closeLicenseWindow())
    const { wrapper } = await mountIn('settings')
    expect(wrapper.get(ABOUT).text()).toContain('test-build')
    await wrapper.get('[data-testid="settings-notices"]').trigger('click')
    expect([licenseWindowState.open, licenseWindowState.tab]).toEqual([true, LICENSE_PROJECT_TAB])
  })

  it('are not on the settings pages of the dashboard or in another tab', async () => {
    const { wrapper } = await mountApp(SettingsNav, { route: '/settings', props: { current: null } })
    expect(wrapper.find('.nav-home').exists()).toBe(true)
    expect(wrapper.find(ABOUT).exists()).toBe(false)
    const project = await mountIn('project')
    expect(project.wrapper.find('.nav-home').exists()).toBe(true)
    expect(project.wrapper.find(ABOUT).exists()).toBe(false)
  })
})

describe('the settings list in the Settings tab', () => {
  it('leaves the page at its top when a screen opens', async () => {
    const scroll = scrollIntoViewCapture()
    const { wrapper } = await mountIn('settings')
    expect(wrapper.get('.nav-home').attributes('aria-current')).toBe('page')
    expect(scroll.calls).toEqual([])
  })
})
