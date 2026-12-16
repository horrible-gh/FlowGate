import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import ForbiddenNotice from '@/app/components/ForbiddenNotice.vue'
import { dismissForbidden, reportForbidden, useForbidden } from '@shared/permissions/forbidden'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const blank = { render: () => null }

async function mountNotice(locale: 'ko' | 'en' | 'ja' = 'ko') {
  const { wrapper, router } = await mountApp(ForbiddenNotice, {
    route: '/designer',
    routes: [{ path: '/', component: blank }, { path: '/designer', component: blank }],
    locale,
  })
  return { wrapper, router: router! }
}

beforeEach(dismissForbidden)
afterEach(dismissForbidden)

describe('ForbiddenNotice, the one "no permission" box', () => {
  it('is not drawn until a 403 is reported', async () => {
    const { wrapper } = await mountNotice()
    await settle()

    expect(wrapper.find('[data-test="forbidden-notice"]').exists()).toBe(false)
  })

  it('shows the title, the explanation and the refused path instead of a blank screen', async () => {
    const { wrapper } = await mountNotice()
    reportForbidden('/api/v1/projects/p2/groups?x=1', 'project_access_denied')
    await settle()

    expect(wrapper.get('[data-test="forbidden-notice"]').attributes('role')).toBe('alert')
    expect(wrapper.get('[data-test="forbidden-title"]').text()).toBe('권한 없음 (403)')
    expect(wrapper.get('[data-test="forbidden-body"]').text()).toContain('프로젝트 관리자')
    expect(wrapper.get('[data-test="forbidden-detail"]').text()).toContain('/api/v1/projects/p2/groups')
    expect(wrapper.get('[data-test="forbidden-detail"]').text()).not.toContain('x=1')
  })

  it('closes on the back button and leaves the refused screen for the dashboard', async () => {
    const { wrapper, router } = await mountNotice()
    reportForbidden('/api/v1/projects/p2/groups', null)
    await settle()
    await wrapper.get('[data-test="forbidden-back"]').trigger('click')
    await settle()

    expect(router.currentRoute.value.path).toBe('/')
    expect(useForbidden().event.value).toBeNull()
    expect(wrapper.find('[data-test="forbidden-notice"]').exists()).toBe(false)
  })

  it('only closes on the close button and stays on the refused screen', async () => {
    const { wrapper, router } = await mountNotice()
    reportForbidden('/api/v1/x', null)
    await settle()
    await wrapper.get('[data-test="forbidden-close"]').trigger('click')
    await settle()

    expect(router.currentRoute.value.path).toBe('/designer')
    expect(wrapper.find('[data-test="forbidden-notice"]').exists()).toBe(false)
  })

  it.each([
    ['ko', '권한 없음 (403)'],
    ['en', 'No permission (403)'],
    ['ja', '権限がありません (403)'],
  ] as const)('speaks %s', async (locale, title) => {
    const { wrapper } = await mountNotice(locale)
    reportForbidden('/api/v1/x', null)
    await settle()

    expect(wrapper.get('[data-test="forbidden-title"]').text()).toBe(title)
    for (const part of ['forbidden-body', 'forbidden-back', 'forbidden-close']) {
      expect(wrapper.get(`[data-test="${part}"]`).text()).not.toContain('gui.permissions')
    }
  })
})
