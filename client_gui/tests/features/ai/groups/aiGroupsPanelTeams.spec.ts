import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import AiGroupsPanel from '@/features/ai/groups/AiGroupsPanel.vue'
import type { AiGroup, ProviderItem } from '@/features/ai/types'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

type Locale = 'ko' | 'en' | 'ja'

const providers: ProviderItem[] = [
  { id: 'p1', name: 'Claude Sonnet 5', exec_type: 'cli', kind: 'claude', enabled: true },
  { id: 'p2', name: 'GPT-4o', exec_type: 'api', kind: 'openai', enabled: true },
  { id: 'p3', name: 'Gemini Pro', exec_type: 'api', kind: 'gemini', enabled: true },
]

const teamA: AiGroup = {
  ai_group_id: 'g1',
  name: '개발팀 A',
  description: '범용 개발 팀',
  enabled: true,
  is_default: true,
  status: 'attention',
  member_count: 2,
  role_count: 1,
  members: [
    {
      member_id: 'm1', provider_id: 'p1', provider_name: 'Claude Sonnet 5', is_available: true, status: 'available',
      role_ids: ['r1'], latest_evaluation: { evaluation_id: 'ev-1', total_score: 86, finished_at: null }, fit_score: 80,
    },
    {
      member_id: 'm2', provider_id: 'p2', provider_name: 'GPT-4o', is_available: false, status: 'unavailable',
      role_ids: [], latest_evaluation: null, fit_score: null,
    },
  ],
  roles: [{ role_id: 'r1', name: '리뷰어', description: null, criteria: [], position: 0, member_ids: ['m1'] }],
  supervisor: { member_id: 'm2', provider_id: 'p2', provider_name: 'GPT-4o', is_available: false, status: 'unavailable' },
}

const teamB: AiGroup = {
  ...teamA,
  ai_group_id: 'g2',
  name: '문서팀',
  description: '문서 작성',
  is_default: false,
  status: 'ok',
  members: [],
  roles: [],
  supervisor: null,
  member_count: 0,
  role_count: 0,
}

function mountPanel(locale: Locale = 'ko', groups: AiGroup[] = [teamA, teamB]) {
  return mountApp(AiGroupsPanel, {
    props: { providers, initialGroups: groups },
    locale,
  })
}

describe('AiGroupsPanel team index and actions', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
  })

  afterEach(() => {
    setCurrentUserWithCaps(null)
  })

  it('renders the team index with the default star and attention mark, and the selected team detail', async () => {
    const { wrapper } = await mountPanel()

    const items = wrapper.findAll('.group-index-item')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('개발팀 A')
    expect(items[0].find('.star').exists()).toBe(true)
    expect(items[0].find('.warn-dot').exists()).toBe(true)
    expect(items[1].find('.warn-dot').exists()).toBe(false)

    expect(wrapper.find('.group-detail-head h2').text()).toBe('개발팀 A')
    // Supervisor first, then members in the order they were added.
    const rows = wrapper.findAll('.member-row')
    expect(rows.map((row) => row.find('.name-line b').text())).toEqual(['GPT-4o', 'Claude Sonnet 5'])
    expect(rows[0].find('.supervisor-tag').exists()).toBe(true)
    expect(rows[0].text()).toContain('사용 불가')
    expect(rows[1].text()).toContain('평가 8.6')
    expect(rows[1].find('.role-chip').text()).toContain('리뷰어')
  })

  it('filters the team index by search query and switches the detail on selection', async () => {
    const { wrapper } = await mountPanel()

    const search = wrapper.find('.group-index .detail-search input')
    await search.setValue('nonexistent')
    expect(wrapper.findAll('.group-index-item')).toHaveLength(0)

    await search.setValue('문서')
    const items = wrapper.findAll('.group-index-item')
    expect(items).toHaveLength(1)
    await items[0].trigger('click')
    expect(wrapper.find('.group-detail-head h2').text()).toBe('문서팀')
  })

  it('keeps a shared group read-only for a non-administrator, who can still create their own', async () => {
    setCurrentUserWithCaps({ username: 'member', email: null, isAdmin: false })
    const { wrapper } = await mountPanel()

    // Everyone signed in may create a group of their own; the shared groups stay read-only.
    expect(wrapper.find('.detail-actions button').exists()).toBe(true)
    expect(wrapper.find('.head-actions .danger-icon').exists()).toBe(false)
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(false)
    expect(wrapper.find('.member-row .crown').exists()).toBe(false)
    expect(wrapper.find('.member-row .role-chip').attributes('disabled')).toBeDefined()
  })

  it('offers only AI that are not members yet when adding a member', async () => {
    const add = apiFake.on('POST /api/v1/ai-groups/:id/members', apiFake.ok(teamA))
    const { wrapper } = await mountPanel()

    const addButton = wrapper.findAll('.block-head .block-action')[0]
    await addButton.trigger('click')
    const options = Array.from(document.querySelectorAll('.menu-item b')).map((el) => el.textContent)
    expect(options).toEqual(['Gemini Pro'])

    ;(document.querySelector('.menu-item') as HTMLButtonElement).click()
    await settle()
    expect(add.requests).toHaveLength(1)
    expect(add.requests[0].path).toBe('/api/v1/ai-groups/g1/members')
    expect(add.requests[0].body).toEqual({ provider_id: 'p3' })
  })

  it('deletes a team after the confirm dialog', async () => {
    const remove = apiFake.on('DELETE /api/v1/ai-groups/:id', apiFake.ok())
    const { wrapper } = await mountPanel()

    await wrapper.find('.head-actions .danger-icon').trigger('click')
    const confirmBtn = document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement
    expect(confirmBtn).toBeTruthy()
    confirmBtn.click()
    await settle()

    expect(remove.requests.map((request) => request.path)).toEqual(['/api/v1/ai-groups/g1'])
    expect(wrapper.findAll('.group-index-item').map((item) => item.find('b').text())).toEqual(['문서팀'])
  })
})

// The team and role delete confirms name their actions in the current locale; cancel sends no request.
describe('AiGroupsPanel delete confirms', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
  })
  afterEach(() => {
    setCurrentUserWithCaps(null)
  })
  const buttons = () => Array.from(document.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions .ui-btn')).map((b) => b.textContent?.trim())

  it.each([
    ['ko', '삭제', '취소'],
    ['ja', '削除', 'キャンセル'],
    ['en', 'Delete', 'Cancel'],
  ] as const)('the team and role delete confirms name their actions in the %s locale and cancel deletes nothing', async (locale, del, cancel) => {
    const deleteGroup = apiFake.on('DELETE /api/v1/ai-groups/:id', apiFake.ok())
    const deleteRole = apiFake.on('DELETE /api/v1/ai-groups/:id/roles/:roleId', apiFake.ok(teamA))
    const { wrapper } = await mountPanel(locale)

    await wrapper.find('.head-actions .danger-icon').trigger('click')
    expect(buttons()).toEqual([cancel, del])
    ;(document.querySelector('.ui-confirm-actions .ui-btn--secondary') as HTMLButtonElement).click()
    await settle()
    expect(deleteGroup.requests).toHaveLength(0)

    await wrapper.get('.role-card-actions .danger-icon').trigger('click')
    expect(buttons()).toEqual([cancel, del])
    ;(document.querySelector('.ui-confirm-actions .ui-btn--secondary') as HTMLButtonElement).click()
    await settle()
    expect(deleteRole.requests).toHaveLength(0)
  })
})
