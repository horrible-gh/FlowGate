import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import Select from '@/components/ui/Select.vue'
import AiRoleMatrix from '@/features/ai/groups/AiRoleMatrix.vue'
import AiRoleSelect from '@/features/ai/roles/AiRoleSelect.vue'
import type { AiRoleProfiles } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The AI model pickers opt into `appearance: base-select`; nothing else does. jsdom has no layout or pseudo-element
// engine, so computed styles are not asserted here: the class wiring is.

const ADMIN = { username: 'admin', email: null, isAdmin: true }

describe('class wiring and unchanged behaviour', () => {
  beforeEach(() => {
    setCurrentUserWithCaps(ADMIN)
    serveSeededUserRefresh()
  })
  afterEach(() => {
    setCurrentUserWithCaps(null)
  })

  it('AiRoleSelect renders a native select with the class and still emits the chosen AI', async () => {
    const { wrapper } = await mountApp(AiRoleSelect, {
      props: { modelValue: null, providers: [{ id: 'a', name: 'Model A' }, { id: 'b', name: 'Model B' }], label: 'role' },
    })
    const select = wrapper.get('select')
    expect(select.classes()).toEqual(expect.arrayContaining(['ui-select', 'ai-base-select']))
    expect(select.findAll('option').map(option => option.text())).toContain('Model B')
    await select.setValue('assigned:b')
    expect(wrapper.emitted('update:modelValue')).toEqual([[{ kind: 'assigned', providerId: 'b' }]])
  })

  it('AiRoleMatrix model and review-count selects carry the class, the add-kind select does not, and a pick still saves', async () => {
    const saved: AiRoleProfiles = { ai_group_id: 'g', items: [{ type_key: 'common', position: 0, roles: { instruction: { kind: 'unset' }, execution: { kind: 'unset' }, review: { kind: 'unset' } } }] }
    apiFake.on('GET /api/v1/ai-groups/g/role-profiles', apiFake.ok(saved))
    apiFake.on('GET /api/v1/ai-groups/g/role-profile-options', apiFake.ok({ types: [], providers: [{ provider_id: 'p1', provider_name: 'Model One' }] }))
    const set = apiFake.on('PUT /api/v1/ai-groups/g/role-profiles/common/roles/execution', apiFake.ok(saved))
    const { wrapper } = await mountApp(AiRoleMatrix, { props: { groupId: 'g', canEdit: true } })
    await settle()
    const cells = wrapper.findAll('select.role-select')
    // Three AI cells plus the review-count cell: one row, one look.
    expect(cells).toHaveLength(4)
    expect(cells.map(cell => cell.attributes('data-role'))).toEqual(['instruction', 'execution', 'review', 'review_count'])
    cells.forEach(cell => expect(cell.classes()).toContain('ai-base-select'))
    expect(wrapper.get('select.add-kind-select').classes()).not.toContain('ai-base-select')
    await wrapper.get('[data-role="execution"]').setValue('provider:p1')
    await settle()
    expect(set.requests).toHaveLength(1)
    expect(set.requests[0]!.body).toEqual({ kind: 'assigned', provider_id: 'p1' })
  })

  it('the shared Select renders without the opt-in class', async () => {
    const { wrapper } = await mountApp(Select, { props: { modelValue: 'a', options: [{ value: 'a', label: 'A' }] } })
    expect(wrapper.get('select').classes()).not.toContain('ai-base-select')
  })
})
