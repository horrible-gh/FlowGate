import type { VueWrapper } from '@vue/test-utils'
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import MobileMorePane from '@/app/mobile/panes/MobileMorePane.vue'
import { holdPane, usePane } from '@/core/overlay/panes'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { waitUntil } from '@testkit/time/waitUntil'

const part = (name: string) => ({ template: `<div data-part="${name}" />` })
const stubs = {
  MeThemePanel: part('theme'), MeAccountSettingsView: part('account'), MeSecuritySettingsView: part('security'),
  SystemAgentSettingsView: part('agents'), AiProvidersPanel: part('ai'), QuestionPolicyPanel: part('policy'), MoreNotifications: part('notifications'),
  AiOtherSettingsPanel: part('other'), AiPolicyPanel: part('ai-policy'),
}

// the screens are loaded on demand; the waits below count turns, not the time a module takes
beforeAll(async () => { await Promise.all([import('@/app/mobile/panes/more/MoreSettings.vue'), import('@/app/mobile/panes/more/MoreAi.vue')]) }, 60_000)

beforeEach(() => { apiFake.on('GET /api/v1/*', apiFake.ok({})) })

const mountPane = async () => (await mountApp(MobileMorePane, { route: '/', props: { active: true }, stubs })).wrapper
const labels = (wrapper: VueWrapper) => wrapper.findAll('.mrow-label').map((row) => row.text())
const title = (wrapper: VueWrapper) => wrapper.get('h1').text()
async function open(wrapper: VueWrapper, test: string, shown: string) {
  await wrapper.get(`[data-test="${test}"]`).trigger('click')
  await waitUntil(() => wrapper.find(shown).exists())
}
const back = (wrapper: VueWrapper) => wrapper.get('.mhead-back').trigger('click')

describe('mobile More', () => {
  it('lists its rows in four blocks', async () => {
    const wrapper = await mountPane()
    expect(wrapper.findAll('.mrows').map((block) => block.findAll('.mrow-label').map((row) => row.text()))).toEqual([
      ['알림'], ['프로젝트', 'AI 관리', '설정'], ['테마', '내 AI', '에이전트'], ['PC 화면으로 보기', '오픈소스 라이선스', '로그아웃'],
    ])
  })

  it.each([
    ['mobile-more-notifications', 'notifications', '알림'],
    ['mobile-more-open-theme', 'theme', '테마'],
    ['mobile-more-open-ai', 'ai', '내 AI'],
    ['mobile-more-open-agents', 'agents', '에이전트'],
  ])('%s opens its screen and goes back', async (row, name, heading) => {
    const wrapper = await mountPane()
    await open(wrapper, row, `[data-part="${name}"]`)
    expect(title(wrapper)).toBe(heading)
    await back(wrapper)
    expect(title(wrapper)).toBe('더보기')
  })

  it('settings opens a scope, then a screen, and goes back one level at a time', async () => {
    const wrapper = await mountPane()
    await open(wrapper, 'mobile-more-open-settings', '[data-scope-card="me"]')
    expect(title(wrapper)).toBe('설정')
    for (const [key, name, part] of [['account', '계정 · 화면', 'account'], ['security', '보안 · 세션', 'security']]) {
      await wrapper.get('[data-scope-card="me"]').trigger('click')
      await waitUntil(() => wrapper.find('[data-scope="me"]').exists())
      expect(title(wrapper)).toBe('내 설정')
      expect(labels(wrapper)).toContain(name)
      expect(labels(wrapper).slice(-2)).toEqual(['내 카드 관리', '환경설정'])
      await open(wrapper, `mobile-more-open-${key}`, `[data-part="${part}"]`)
      expect(title(wrapper)).toBe(name)
      await back(wrapper)
      await waitUntil(() => title(wrapper) === '내 설정')
      await back(wrapper)
      await waitUntil(() => wrapper.find('[data-scope-card="me"]').exists())
      expect(title(wrapper)).toBe('설정')
    }
    await back(wrapper)
    expect(title(wrapper)).toBe('더보기')
  })

  it('asks about unsaved edits before the way back leaves the screen', async () => {
    let leave = false
    const editing = { template: '<div data-part="agents" />', setup() { holdPane(usePane()!, () => true, async () => leave) } }
    const { wrapper } = await mountApp(MobileMorePane, { route: '/', props: { active: true }, stubs: { ...stubs, SystemAgentSettingsView: editing } })
    await open(wrapper, 'mobile-more-open-agents', '[data-part="agents"]')
    await back(wrapper)
    await waitUntil(() => title(wrapper) === '에이전트')
    leave = true
    await back(wrapper)
    await waitUntil(() => title(wrapper) === '더보기')
  })

  it('opens AI management on its list, switches its parts with the buttons and goes back', async () => {
    const wrapper = await mountPane()
    await open(wrapper, 'mobile-more-open-ai_manage', '[data-part="ai"]')
    expect(title(wrapper)).toBe('AI 관리')
    expect(wrapper.findAll('.mchips [role="tab"]').map((tab) => tab.text())).toEqual(['목록', '평가', '그룹', '기타 설정', '방침'])
    for (const [key, name] of [['other', 'other'], ['policy', 'ai-policy']]) {
      await wrapper.get(`.mchips [data-tab="${key}"]`).trigger('click')
      await waitUntil(() => wrapper.find(`[data-part="${name}"]`).exists())
      expect(title(wrapper)).toBe('AI 관리')
    }
    await back(wrapper)
    expect(title(wrapper)).toBe('더보기')
  })

  it('opens the Projects screen and goes back', async () => {
    const wrapper = await mountPane()
    await open(wrapper, 'mobile-more-open-project', '[data-test="mobile-more-project"]')
    expect(title(wrapper)).toBe('프로젝트')
    await back(wrapper)
    expect(title(wrapper)).toBe('더보기')
  })
})
