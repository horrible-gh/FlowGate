import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { apiFake } from '@testkit/network/apiFake'
import { openShellAt, startShellSession, visitLoggedOut } from '@testkit/seed/app/shellEntryMount'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

function activeKeys(wrapper: VueWrapper): string[] {
  return wrapper.findAll('.gui-nav-item.active').map((item) => item.attributes('data-nav-key') ?? '')
}

beforeEach(() => {
  startShellSession()
})

describe('the Sidebar navigation of the app shell', () => {
  it('lists the six screens in order with their /app destinations', async () => {
    const { wrapper } = await openShellAt('/')

    const items = wrapper.findAll('.gui-sidebar-nav a.gui-nav-item')
    expect(items.map((item) => item.find('.gui-nav-title').text())).toEqual([
      '대시보드',
      '프로젝트',
      '디자이너',
      'Git',
      'AI 관리',
      '환경 설정',
    ])
    expect(items.map((item) => item.find('.gui-nav-sub').text())).toEqual([
      '홈으로 돌아가기',
      '프로젝트 관리',
      '그룹 · 플로우 설계',
      '저장소 관리',
      'AI 목록 · 평가 · 그룹',
      '워크스페이스 설정',
    ])
    expect(items.map((item) => item.attributes('href'))).toEqual([
      '/app/',
      '/app/projects',
      '/app/designer',
      '/app/git',
      '/app/ai',
      '/app/settings',
    ])
    expect(wrapper.get('.gui-sidebar-nav').attributes('aria-label')).toBe('주요 화면')
  })

  it('marks the Dashboard active with the class and aria-current on /app and renders it', async () => {
    const { wrapper } = await openShellAt('/')

    expect(activeKeys(wrapper)).toEqual(['dashboard'])
    expect(wrapper.get('[data-nav-key="dashboard"]').attributes('aria-current')).toBe('page')
    expect(wrapper.find('[data-nav-key="projects"]').attributes('aria-current')).toBeUndefined()
    expect(wrapper.find('.gui-route-content .dash').exists()).toBe(true)
  })

  it('moves the active state when a Sidebar link is clicked without leaving the single-page app', async () => {
    const { wrapper, router } = await openShellAt('/')

    await wrapper.get('[data-nav-key="git"]').trigger('click')
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/git')
    expect(window.location.pathname).toBe('/app/git')
    expect(activeKeys(wrapper)).toEqual(['git'])
    expect(wrapper.find('.dash').exists()).toBe(false)
    expect(wrapper.get('.gui-coming-soon h1').text()).toBe('Git')
  })

  it.each([
    ['/projects', 'projects', '프로젝트'],
    ['/git', 'git', 'Git'],
  ])('renders an explicit placeholder with its section active when %s is opened directly', async (url, key, title) => {
    const { wrapper, router } = await openShellAt(url)

    expect(router.currentRoute.value.fullPath).toBe(url)
    expect(activeKeys(wrapper)).toEqual([key])
    const placeholder = wrapper.get('.gui-coming-soon')
    expect(placeholder.attributes('data-nav-key')).toBe(key)
    expect(placeholder.get('h1').text()).toBe(title)
    expect(placeholder.get('.gui-coming-soon-badge').text()).toBe('준비 중')
    expect(placeholder.text()).toContain('아직 구현되지 않았습니다')
    // The earlier GUI generation is gone, so the placeholder no longer points at its screens.
    expect(placeholder.text()).not.toContain('v0.1')
    expect(placeholder.get('a.gui-coming-soon-back').attributes('href')).toBe('/app/')
    expect(wrapper.find('iframe').exists()).toBe(false)
  })

  it('renders the settings hub with its section active when /settings is opened directly', async () => {
    const { wrapper, router } = await openShellAt('/settings')

    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(activeKeys(wrapper)).toEqual(['settings'])
    expect(wrapper.find('.settings-hub').exists()).toBe(true)
    expect(wrapper.find('.gui-coming-soon').exists()).toBe(false)
  })

  it('renders the AI settings view with its section active when /ai is opened directly', async () => {
    const { wrapper, router } = await openShellAt('/ai')

    expect(router.currentRoute.value.fullPath).toBe('/ai')
    expect(activeKeys(wrapper)).toEqual(['ai'])
    expect(wrapper.find('.ai-settings-view').exists()).toBe(true)
  })

  it('keeps a deep path under a section, as a refresh does, and keeps the section highlighted', async () => {
    const { wrapper, router } = await openShellAt('/projects/abc/def?tab=x')

    expect(router.currentRoute.value.fullPath).toBe('/projects/abc/def?tab=x')
    expect(window.location.pathname + window.location.search).toBe('/app/projects/abc/def?tab=x')
    expect(activeKeys(wrapper)).toEqual(['projects'])
  })

  it('renders a not-found screen in place for an unknown /app path with no section active', async () => {
    const { wrapper, router } = await openShellAt('/projectsx')

    expect(router.currentRoute.value.name).toBe('not-found')
    expect(window.location.pathname).toBe('/app/projectsx')
    expect(activeKeys(wrapper)).toEqual([])
    expect(wrapper.get('.gui-not-found h1').text()).toBe('화면을 찾을 수 없습니다')
    expect(wrapper.get('.gui-not-found').text()).toContain('/app/projectsx')
  })

  it('opens the first help page of the shown language in a new tab from the help entry, and shows the version block', async () => {
    apiFake.on('GET /api/v1/system/help', apiFake.ok({ base_url: '/help/' }))
    const { wrapper } = await openShellAt('/')
    const opened = windowOpenCapture()

    const help = wrapper.get('.gui-sidebar-bottom button.gui-help')
    expect(help.text()).toContain('도움말')
    expect(help.find('[data-icon="external"]').exists()).toBe(true)
    await help.trigger('click')
    await waitUntil(() => opened.windows[0]?.location.href === `${window.location.origin}/help/ko/`)
    // The app was loaded again for this test, so its language is the one of the module loaded now.
    const { default: i18n } = await import('@shared/i18n')
    i18n.global.locale.value = 'ja'
    await help.trigger('click')
    await waitUntil(() => opened.windows[1]?.location.href === `${window.location.origin}/help/ja/`)
    i18n.global.locale.value = 'ko'
    await settle()
    expect(wrapper.get('.gui-version').text()).toBe('FlowGate v0.2Build test-build')
  })
})

describe('the auth guard under the screen routes', () => {
  it('blocks a logged-out placeholder deep link before any screen renders', async () => {
    const { failure, navigations, origin } = await visitLoggedOut('/git')

    expect(isNavigationFailure(failure, NavigationFailureType.aborted)).toBe(true)
    expect(navigations).toEqual([{ kind: 'href', url: `${origin}/login?next=${encodeURIComponent('/app/git')}` }])
  })
})
