import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import AiRoleMatrix from '@/features/ai/groups/AiRoleMatrix.vue'
import type { AiRoleProfile, AiRoleProfiles, RoleProfileReviewCount } from '@/features/ai/types'
import { serveSeededUserRefresh, setCurrentUserWithCaps as setCurrentUser } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { serverError, httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const copy = <T,>(value: T): T => JSON.parse(JSON.stringify(value))
const profile = (type_key: string): AiRoleProfile => ({ type_key, position: type_key === 'common' ? 0 : 1,
  roles: Object.fromEntries(['instruction', 'execution', 'review'].map(role => [role, { kind: type_key === 'common' ? 'unset' : 'inherit' }])) as AiRoleProfile['roles'] })
const choices = { types: [{ type_key: 'T', label: '작업' }, { type_key: 'D', label: '기본 설계' }],
  providers: [{ provider_id: 'p1', provider_name: 'Model One' }], review_count_choices: [0, 1, 2, 3], review_count_default: 0 }

// A tiny stand-in for the server: stores the raw value and answers the effective one the way the API contract says
// (type value, else common value, else 0; a stored value outside the current choices is effective 0 / default).
let stored: Record<string, number | null>
let maxChoice: number
const inChoices = (n: number | null) => n !== null && (n === -1 || (n >= 0 && n <= maxChoice))
function effective(key: string): RoleProfileReviewCount {
  const own = stored[key] ?? null, shared = stored.common ?? null
  const pick = key === 'common' ? own : (own ?? shared)
  const source = key !== 'common' && own !== null ? 'type' : pick !== null ? 'common' : 'default'
  if (pick === null || !inChoices(pick)) return { review_count: own, effective_review_count: 0, source: 'default' }
  return { review_count: own, effective_review_count: pick, source: key === 'common' && pick !== null ? 'common' : source }
}
const snapshot = (id = 'roles'): AiRoleProfiles => ({ ai_group_id: id, items: Object.keys(stored).map(profile),
  review_counts: Object.fromEntries(Object.keys(stored).map(key => [key, effective(key)])) })
const optionsNow = () => ({ ...copy(choices), review_count_choices: Array.from({ length: maxChoice + 1 }, (_, n) => n) })

// Paths: /api/v1/ai-groups/<group>/role-profiles/<type>/review-count
const groupOf = (request: RecordedRequest) => request.path.split('/')[4]!
const typeOf = (request: RecordedRequest) => request.path.split('/')[6]!

/** The server's routes for the matrix, answered from the stand-in above; registered before each test. */
function serverRoutes() {
  apiFake.on('GET /api/v1/ai-groups/:group/role-profiles', (request) => apiFake.ok(snapshot(groupOf(request))))
  apiFake.on('GET /api/v1/ai-groups/:group/role-profile-options', () => apiFake.ok(optionsNow()))
  apiFake.on('PUT /api/v1/ai-groups/:group/role-profiles/:type/review-count', (request) => {
    stored[typeOf(request)] = (request.body as { review_count: number | null }).review_count
    return apiFake.ok(snapshot(groupOf(request)))
  })
  apiFake.on('PUT /api/v1/ai-groups/:group/role-profiles/:type/roles/:role', () => apiFake.ok(snapshot()))
}

const reviewSaves = () => apiFake.requests
  .filter((request) => request.method === 'PUT' && request.path.endsWith('/review-count'))
  .map((request) => [typeOf(request), (request.body as { review_count: number | null }).review_count])
const cellSaves = () => apiFake.requests.filter((request) => request.method === 'PUT' && !request.path.endsWith('/review-count'))

async function matrix(id = 'roles', canEdit = true, locale: 'ko' | 'en' | 'ja' = 'ko') {
  const { wrapper } = await mountApp(AiRoleMatrix, { props: { groupId: id, canEdit }, locale })
  await settle()
  return wrapper
}
type Matrix = Awaited<ReturnType<typeof matrix>>
const select = (wrapper: Matrix, type: string) => wrapper.get(`[data-type="${type}"] [data-role="review_count"]`)
const value = (wrapper: Matrix, type: string) => (select(wrapper, type).element as HTMLSelectElement).value
const labels = (wrapper: Matrix, type: string) => select(wrapper, type).findAll('option').map(o => o.text())

beforeEach(() => {
  setCurrentUser({ username: 'admin', email: null, isAdmin: true })
  serveSeededUserRefresh()
  stored = { common: null, T: null }
  maxChoice = 3
  serverRoutes()
})

describe('role table review-count column', () => {
  it('adds one column to the existing table with the Inspector choices and no -1', async () => {
    const wrapper = await matrix()
    expect(wrapper.findAll('.role-matrix-head span').map(s => s.text())).toEqual(['카드 유형', '지시 AI', '실행 AI', '검수 AI', '검수 횟수'])
    expect(wrapper.findAll('[data-type="T"] select')).toHaveLength(4)
    expect(labels(wrapper, 'common')).toEqual(['기본 · 안 함', '안 함', '1회', '2회', '3회'])
    expect(labels(wrapper, 'T')).toEqual(['공용 · 안 함', '안 함', '1회', '2회', '3회'])
    expect(value(wrapper, 'common')).toBe('unset')
    expect(value(wrapper, 'T')).toBe('inherit')
    expect(select(wrapper, 'common').find('option[value="count:-1"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('saves, rereads and survives a reload for common and a type row, and returns a type row to inherit', async () => {
    const wrapper = await matrix()
    await select(wrapper, 'common').setValue('count:2')
    await settle()
    expect(reviewSaves().at(-1)).toEqual(['common', 2])
    expect(value(wrapper, 'common')).toBe('count:2')
    expect(labels(wrapper, 'T')[0]).toBe('공용 · 2회')
    await select(wrapper, 'T').setValue('count:3')
    await settle()
    expect(reviewSaves().at(-1)).toEqual(['T', 3])
    expect(value(wrapper, 'T')).toBe('count:3')
    // A fresh mount reads the stored values back.
    const again = await matrix()
    expect(value(again, 'common')).toBe('count:2')
    expect(value(again, 'T')).toBe('count:3')
    await select(again, 'T').setValue('inherit')
    await settle()
    expect(reviewSaves().at(-1)).toEqual(['T', null])
    expect(value(again, 'T')).toBe('inherit')
    expect(stored.T).toBeNull()
    const reloaded = await matrix()
    expect(value(reloaded, 'T')).toBe('inherit')
    // 0 is an explicit "안 함", not the same as inheriting.
    await select(reloaded, 'T').setValue('count:0')
    await settle()
    expect(reviewSaves().at(-1)).toEqual(['T', 0])
    expect(value(reloaded, 'T')).toBe('count:0')
    await select(reloaded, 'common').setValue('unset')
    await settle()
    expect(reviewSaves().at(-1)).toEqual(['common', null])
    expect(cellSaves()).toHaveLength(0)
    wrapper.unmount(); again.unmount(); reloaded.unmount()
  })

  it('keeps a stored -1 shown without offering it to other rows', async () => {
    stored = { common: -1, T: null }
    const wrapper = await matrix()
    expect(value(wrapper, 'common')).toBe('count:-1')
    expect(select(wrapper, 'common').find('option[value="count:-1"]').text()).toBe('통과할 때까지')
    expect(labels(wrapper, 'T')[0]).toBe('공용 · 통과할 때까지')
    expect(select(wrapper, 'T').find('option[value="count:-1"]').exists()).toBe(false)
    expect(reviewSaves()).toHaveLength(0)
    wrapper.unmount()
  })

  it('shows the effective value, not the stale stored one, when the maximum drops below it', async () => {
    maxChoice = 3
    stored = { common: 3, T: null }
    const wrapper = await matrix()
    expect(value(wrapper, 'common')).toBe('count:3')
    maxChoice = 2
    const lowered = await matrix()
    // Common row and the inheriting type row agree: a new card gets 0.
    expect(value(lowered, 'common')).toBe('count:0')
    expect(labels(lowered, 'common')).not.toContain('3회')
    expect(labels(lowered, 'T')[0]).toBe('공용 · 안 함')
    expect(select(lowered, 'T').find('option[value="count:3"]').exists()).toBe(false)
    // A type row with its own out-of-range value shows 0 as well.
    stored = { common: null, T: 5 }
    const own = await matrix()
    expect(value(own, 'T')).toBe('count:0')
    expect(labels(own, 'T')).not.toContain('5회')
    expect(stored.T).toBe(5)
    wrapper.unmount(); lowered.unmount(); own.unmount()
  })

  it('offers more counts when the server maximum is higher', async () => {
    maxChoice = 5
    const wrapper = await matrix()
    expect(labels(wrapper, 'common')).toEqual(['기본 · 안 함', '안 함', '1회', '2회', '3회', '4회', '5회'])
    wrapper.unmount()
  })

  it('restores the last confirmed value and reports the error when saving fails', async () => {
    stored = { common: 1, T: null }
    apiFake.on('PUT /api/v1/ai-groups/roles/role-profiles/common/review-count', httpError(422, { error: { code: 'ai_role_profile_review_count_invalid', message: 'ai_role_profile_review_count_invalid' } }))
    const wrapper = await matrix()
    await select(wrapper, 'common').setValue('count:3')
    await settle()
    expect(value(wrapper, 'common')).toBe('count:1')
    expect(wrapper.get('[role="alert"]').text()).toContain('ai_role_profile_review_count_invalid')
    expect(stored.common).toBe(1)
    wrapper.unmount()
  })

  it('distinguishes a committed save from a failed confirmation and retries only the read', async () => {
    // The mount reads once, the confirmation after the save fails, and the retry reads again.
    apiFake.on('GET /api/v1/ai-groups/roles/role-profiles',
      (request) => apiFake.ok(snapshot(groupOf(request))),
      serverError('read failed'),
      (request) => apiFake.ok(snapshot(groupOf(request))))
    const wrapper = await matrix()
    await select(wrapper, 'common').setValue('count:2')
    await settle()
    expect(wrapper.get('[role="alert"]').text()).toContain('저장 확인 실패')
    expect(value(wrapper, 'common')).toBe('count:2')
    await wrapper.get('[role="alert"] button').trigger('click')
    await settle()
    expect(reviewSaves()).toHaveLength(1)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('does not let a late answer for another group overwrite the current group', async () => {
    const hold = apiFake.hold()
    apiFake.on('GET /api/v1/ai-groups/old/role-profiles', hold.reply)
    const wrapper = await matrix('old')
    stored = { common: 1, T: null }
    await wrapper.setProps({ groupId: 'new' })
    await settle()
    expect(value(wrapper, 'common')).toBe('count:1')
    hold.release(apiFake.ok({ ai_group_id: 'old', items: [profile('common'), profile('T')],
      review_counts: { common: { review_count: 3, effective_review_count: 3, source: 'common' }, T: { review_count: 2, effective_review_count: 2, source: 'type' } } }))
    await settle()
    expect(value(wrapper, 'common')).toBe('count:1')
    expect(value(wrapper, 'T')).toBe('inherit')
    wrapper.unmount()
  })

  it('does not apply a late save answer after the group changed', async () => {
    const hold = apiFake.hold()
    const wrapper = await matrix('old')
    apiFake.on('PUT /api/v1/ai-groups/old/role-profiles/common/review-count', hold.reply)
    await select(wrapper, 'common').setValue('count:3')
    await settle()
    await wrapper.setProps({ groupId: 'new' })
    await settle()
    hold.release(apiFake.ok({ ai_group_id: 'old', items: [profile('common')], review_counts: { common: { review_count: 3, effective_review_count: 3, source: 'common' } } }))
    await settle()
    expect(value(wrapper, 'common')).toBe('unset')
    expect(wrapper.find('[data-type="T"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('is read-only for a non-administrator', async () => {
    const wrapper = await matrix('roles', false)
    expect(select(wrapper, 'common').attributes('disabled')).toBeDefined()
    expect(select(wrapper, 'T').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it.each([['en', 'Review rounds', ['Common · None', 'None', '2 time(s)']], ['ja', '検収回数', ['共通 · しない', 'しない', '2回']]] as const)(
    'has the column text in %s', async (language, header, texts) => {
      stored = { common: 2, T: null }
      const wrapper = await matrix('roles', true, language)
      expect(wrapper.findAll('.role-matrix-head span').at(-1)!.text()).toBe(header)
      expect(labels(wrapper, 'T')[0]).toBe(texts[0].replace('None', '2 time(s)').replace('しない', '2回'))
      expect(labels(wrapper, 'common')).toContain(texts[1])
      expect(labels(wrapper, 'common')).toContain(texts[2])
      wrapper.unmount()
    })
})
