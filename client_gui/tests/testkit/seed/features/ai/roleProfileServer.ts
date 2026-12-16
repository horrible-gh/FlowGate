// Stateful answers of an AI role group's role profiles (read, add, remove, write a cell) and the group records they sit in.
import { apiFake, type RecordedRequest, type ReplyInput } from '@testkit/network/apiFake'
import type { AiGroup, AiRoleProfile, AiRoleProfiles } from '@/features/ai/types'

export const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value))

export const profile = (type_key: string): AiRoleProfile => ({
  type_key,
  position: type_key === 'common' ? 0 : 1,
  roles: Object.fromEntries(['instruction', 'execution', 'review'].map((role) => [role, { kind: type_key === 'common' ? 'unset' : 'inherit' }])) as AiRoleProfile['roles'],
})

/** The profiles of a new role group: only the common row. */
export const initialProfiles = (id = 'roles'): AiRoleProfiles => ({ ai_group_id: id, items: [profile('common')] })

export const CHOICES = {
  types: [{ type_key: 'T', label: '작업' }, { type_key: 'D', label: '기본 설계' }],
  providers: [{ provider_id: 'p1', provider_name: 'Model One' }, { provider_id: 'p2', provider_name: 'Model Two' }],
}

export const team = (id: string, group_type: 'general' | 'role'): AiGroup => ({
  ai_group_id: id, group_type, name: id, description: 'preserved', enabled: true, is_default: false, members: [], roles: [],
  supervisor: null, member_count: 0, role_count: 0, status: 'empty',
} as AiGroup)

/** The path segment at `index` of a role-profile request: 4 the group, 6 the row, 8 the role. */
export const segment = (request: RecordedRequest, index: number): string => decodeURIComponent(request.path.split('/')[index] ?? '')

/** Answers a read of the profiles with `saved` for the group the request names. */
export function readProfiles(saved: AiRoleProfiles): ReplyInput {
  return (request) => apiFake.ok({ ...copy(saved), ai_group_id: segment(request, 4) })
}

/** Registers the role-profile routes of every group on `saved`: read, options, add, remove and write a cell. */
export function roleProfileServer(saved: AiRoleProfiles): AiRoleProfiles {
  apiFake.on('GET /api/v1/ai-groups/:id/role-profiles', readProfiles(saved))
  apiFake.on('GET /api/v1/ai-groups/:id/role-profile-options', apiFake.ok(copy(CHOICES)))
  apiFake.on('PUT /api/v1/ai-groups/:id/role-profiles/:key', (request) => {
    saved.items.push(profile(segment(request, 6)))
    return apiFake.ok(copy(saved))
  })
  apiFake.on('DELETE /api/v1/ai-groups/:id/role-profiles/:key', (request) => {
    const key = segment(request, 6)
    saved.items = saved.items.filter((row) => row.type_key !== key)
    return apiFake.ok(copy(saved))
  })
  apiFake.on('PUT /api/v1/ai-groups/:id/role-profiles/:key/roles/:role', (request) => {
    const row = saved.items.find((item) => item.type_key === segment(request, 6))!
    row.roles[segment(request, 8) as keyof AiRoleProfile['roles']] = request.body as never
    return apiFake.ok(copy(saved))
  })
  return saved
}
