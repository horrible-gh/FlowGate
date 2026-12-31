// The Designer's Help menu and the help line of the taskbar menu, as the real App handles them: pages of the help site in a
// new tab, and the version window.
import type { VueWrapper } from '@vue/test-utils'
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { apiFake } from '@testkit/network/apiFake'
import { openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { waitUntil } from '@testkit/time/waitUntil'

const inPage = (selector: string) => document.body.querySelector<HTMLElement>(selector)

async function choose(wrapper: VueWrapper, command: string): Promise<void> {
  await wrapper.get('[data-test="designer-menu"][data-menu="help"]').trigger('click')
  await wrapper.get(`[data-test="designer-menu-pop"][data-menu="help"] [data-command="${command}"]`).trigger('click')
}

async function openDesigner(): Promise<VueWrapper> {
  const { wrapper } = await openShellAt('/designer', { designer: true })
  await waitForDesignerShell(wrapper)
  return wrapper
}

// The first load of the Designer builds its modules; that time is not the tests' time.
beforeAll(async () => {
  await Promise.all([import('@/app/App.vue'), import('@/app/router/index'), import('@/features/designer')])
}, 60_000)

beforeEach(() => {
  startShellSession()
})

describe('the Help menu of the Designer', () => {
  it('opens the shortcuts page and the tutorial in new tabs, each in the language shown at the click', async () => {
    apiFake.on('GET /api/v1/system/help', apiFake.ok({ base_url: 'https://example.com/help/' }))
    const wrapper = await openDesigner()
    const opened = windowOpenCapture()
    await choose(wrapper, 'help.shortcuts')
    await waitUntil(() => opened.windows[0]?.location.href === 'https://example.com/help/ko/shortcuts/')
    // The app was loaded again for this test, so its language is the one of the module loaded now.
    const { default: i18n } = await import('@shared/i18n')
    i18n.global.locale.value = 'en'
    await choose(wrapper, 'help.guide')
    await waitUntil(() => opened.windows[1]?.location.href === 'https://example.com/help/en/tutorial/')
    expect(opened.calls).toHaveLength(2)
  })

  it('opens the home page of the help in a new tab from the taskbar menu', async () => {
    apiFake.on('GET /api/v1/system/help', apiFake.ok({ base_url: 'https://example.com/help/' }))
    const wrapper = await openDesigner()
    const opened = windowOpenCapture()
    await wrapper.get('[data-test="designer-taskbar"] .menu-trigger').trigger('click')
    await wrapper.get('[data-test="designer-taskbar"] [data-card="help"]').trigger('click')
    await waitUntil(() => opened.windows[0]?.location.href === 'https://example.com/help/ko/')
    expect(opened.calls).toHaveLength(1)
  })

  it('closes the empty tab and says so when the address cannot be read', async () => {
    const wrapper = await openDesigner()
    const opened = windowOpenCapture()
    await choose(wrapper, 'help.guide')
    await waitUntil(() => opened.windows[0]?.closed === true)
    await waitUntil(() => (inPage('.ui-toast-host')?.textContent ?? '').includes('도움말을 열지 못했습니다'))
  })

  it('shows the version and the build in a window of its own, without a new tab', async () => {
    apiFake.on('GET /api/v1/system/version', apiFake.ok({ app_version: '0.2.1', build_id: 'abc1234' }))
    const wrapper = await openDesigner()
    const opened = windowOpenCapture()
    await choose(wrapper, 'help.about')
    await waitUntil(() => inPage('[data-test="about-version"]')?.textContent === 'v0.2.1')
    expect([...inPage('[data-test="about-dialog"]')!.children].map((part) => part.textContent)).toEqual(['버전', 'v0.2.1', '빌드', 'abc1234'])
    expect(opened.calls).toEqual([])
    inPage('[data-test="about-close"]')!.click()
    await waitUntil(() => inPage('[data-test="about-dialog"]') === null)
  })

  it('shows no earlier version when the window opens again and the version cannot be read', async () => {
    const second = apiFake.hold()
    apiFake.on('GET /api/v1/system/version', apiFake.ok({ app_version: '0.2.1', build_id: 'abc1234' }), second.reply)
    const wrapper = await openDesigner()
    await choose(wrapper, 'help.about')
    await waitUntil(() => inPage('[data-test="about-version"]')?.textContent === 'v0.2.1')
    inPage('[data-test="about-close"]')!.click()
    await waitUntil(() => inPage('[data-test="about-dialog"]') === null)

    await choose(wrapper, 'help.about')
    await waitUntil(() => inPage('[data-test="about-version"]')?.textContent === '')
    expect(inPage('[data-test="about-build"]')!.textContent).toBe('')
    second.release(apiFake.ok(undefined, 500))
    await waitUntil(() => (inPage('.ui-toast-host')?.textContent ?? '').includes('버전을 불러오지 못했습니다'))
    expect(inPage('[data-test="about-version"]')!.textContent).toBe('')
  })
})
