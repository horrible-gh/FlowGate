import { describe, expect, it } from 'vitest'
import AiSettingsView from '@/features/ai/AiSettingsView.vue'
import { useProjectStore } from '@/features/project'
import type { ProviderItem } from '@/features/ai/types'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// AI management as one screen: one list of AI, evaluations and groups. It needs no current project.

const systemProviders: ProviderItem[] = [
  { id: 'p1', name: 'Enabled Sonnet', exec_type: 'cli', kind: 'claude', enabled: true },
  { id: 'p2-off', name: 'Disabled GPT', exec_type: 'api', kind: 'openai', enabled: false },
  { id: 'p3', name: 'Enabled Gemini', exec_type: 'api', kind: 'gemini', enabled: true },
]

/** The answers the list and the evaluation / group tabs read. */
function answerAiScreen() {
  apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: systemProviders, default_provider_id: 'p1' }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
  apiFake.on('GET /api/v1/ai-evaluations/groups', apiFake.ok({ items: [], next_cursor: null }))
  apiFake.on('GET /api/v1/ai-groups', apiFake.ok({ items: [] }))
}

async function mountView() {
  const { wrapper } = await mountApp(AiSettingsView, {
    route: '/ai',
    routes: [{ path: '/ai/:rest(.*)*', name: 'ai', component: { render: () => null } }],
  })
  await settle()
  return wrapper
}

type View = Awaited<ReturnType<typeof mountView>>
const tabs = (wrapper: View) => wrapper.findAll('.ui-tab')

describe('AiSettingsView', () => {
  it('opens on the AI list with the AI Management tabs and needs no current project', async () => {
    answerAiScreen()
    const wrapper = await mountView()
    expect(useProjectStore().currentProject).toBeFalsy()
    expect(tabs(wrapper).map((tab) => tab.text())).toEqual(['AI 목록', 'AI 평가', 'AI 그룹', '기타 설정', '방침'])
    expect(wrapper.findComponent({ name: 'AiProvidersPanel' }).exists()).toBe(true)
    expect(wrapper.find('.no-project-box').exists()).toBe(false)
    // The AI list loads its own data; evaluation/group data waits for those tabs.
    expect(apiFake.sequence()).not.toContain('GET /api/v1/ai-groups')
    wrapper.unmount()
  })

  it('switches tabs and shows the evaluation and group panels', async () => {
    answerAiScreen()
    const wrapper = await mountView()
    await tabs(wrapper)[1].trigger('click')
    await settle()
    expect(wrapper.findComponent({ name: 'AiEvaluationPanel' }).exists()).toBe(true)
    await tabs(wrapper)[2].trigger('click')
    await settle()
    expect(wrapper.findComponent({ name: 'AiGroupsPanel' }).exists()).toBe(true)
    wrapper.unmount()
  })

  it('shows an error with retry on the groups tab instead of an empty list when groups fail to load', async () => {
    answerAiScreen()
    // The first read fails, the retry answers with no groups.
    apiFake.on('GET /api/v1/ai-groups',
      httpError(500, { detail: 'Internal server error loading groups' }),
      apiFake.ok({ items: [] }))
    const wrapper = await mountView()
    await tabs(wrapper)[2].trigger('click')
    await settle()
    expect(wrapper.findComponent({ name: 'AiGroupsPanel' }).exists()).toBe(false)
    expect(wrapper.find('.view-error').text()).toContain('AI 그룹을 불러오지 못했습니다.')
    expect(wrapper.find('.view-error').text()).not.toContain('Internal server error loading groups')
    const retry = wrapper.find('.view-error button')
    expect(retry.text()).toContain('다시 시도')
    await retry.trigger('click')
    await settle()
    expect(wrapper.findComponent({ name: 'AiGroupsPanel' }).exists()).toBe(true)
    wrapper.unmount()
  })

  it('passes only enabled system AI to the evaluation and group panels', async () => {
    answerAiScreen()
    const wrapper = await mountView()
    await tabs(wrapper)[1].trigger('click')
    await settle()
    const evalProviders = wrapper.findComponent({ name: 'AiEvaluationPanel' }).props('providers') as ProviderItem[]
    expect(evalProviders.map((p) => p.id)).toEqual(['p1', 'p3'])
    await tabs(wrapper)[2].trigger('click')
    await settle()
    const groupProviders = wrapper.findComponent({ name: 'AiGroupsPanel' }).props('providers') as ProviderItem[]
    expect(groupProviders.map((p) => p.id)).toEqual(['p1', 'p3'])
    wrapper.unmount()
  })
})
