import { describe, expect, it, onTestFinished } from 'vitest'
import i18n from '@shared/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import DesignerHeader from '@/features/designer/top/DesignerHeader.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { openTopBand, prepareTopBand } from '@testkit/seed/features/designer/top/topBandScreen'

describe('DesignerHeader', () => {
  it('shows the brand, the bell, the search, the language switch and the account button', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const header = byTest(wrapper, 'designer-header')
    expect(header.get('[data-test="designer-header-product"]').text()).toBe('FlowGate · Designer')
    expect(header.get('[data-test="designer-header-notifications"]').attributes('aria-label')).toBe('알림')
    expect(header.find('[data-test="designer-header-ai"]').exists()).toBe(false)
    expect(header.get('[data-test="designer-search-input"]').attributes('placeholder')).toBe('프로젝트 전체에서 검색...')
    expect(header.findAll('[data-test="designer-header-locale"] button').map((button) => button.text())).toEqual(['KO', 'EN', 'JA'])
    // The settings button is gone: the person's account menu replaces it.
    expect(header.find('[data-test="designer-header-settings"]').exists()).toBe(false)
    expect(header.get('[data-test="designer-header-user"]').text()).toContain('test')
  })

  it('shows the same name with no project open', async () => {
    prepareTopBand()
    const wrapper = await mountDesignerShell(null)
    expect(byTest(wrapper, 'designer-header-product').text()).toBe('FlowGate · Designer')
  })

  it('switches the shared locale and remembers it the way the other language switches do', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await byTest(wrapper, 'designer-header-locale').get('[data-locale="en"]').trigger('click')
    expect(i18n.global.locale.value).toBe('en')
    expect(localStorage.getItem('preferred_locale')).toBe('en')
    expect(wrapper.findAll('[data-test="designer-menu"]').map((menu) => menu.text())).toEqual(['File', 'Edit', 'Run', 'View', 'Window', 'Help'])
    expect(byTest(wrapper, 'designer-header-locale').get('[aria-pressed="true"]').text()).toBe('EN')
  })

  it('emits the bell and account commands and hands out the scoped query on Enter', async () => {
    setCurrentUser({ username: 'test', email: null, isAdmin: false })
    onTestFinished(() => { setCurrentUser(null) })
    apiFake.on('GET /api/v1/*', apiFake.ok({ items: [] })) // The bell's own reads.
    const { wrapper: header } = await mountApp(DesignerHeader)
    await header.get('[data-test="designer-header-notifications"]').trigger('click')
    await header.get('[data-test="designer-header-user"]').trigger('click')
    expect(header.emitted('command')).toEqual([['header.notifications'], ['header.user']])
    // The account button opens the shared account menu.
    expect(header.find('[data-test="account-logout"]').exists()).toBe(true)

    await header.get('[data-test="designer-search-input"]').trigger('focus')
    await header.get('[data-scope="document"]').trigger('click')
    await header.get('[data-test="designer-search-input"]').setValue('  0675 ')
    await header.get('[data-test="designer-search-input"]').trigger('keydown', { key: 'Enter' })
    expect(header.emitted('search')).toEqual([[{ scope: 'document', query: '0675' }]])
  })
})
