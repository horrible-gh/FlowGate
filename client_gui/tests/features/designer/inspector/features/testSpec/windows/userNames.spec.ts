import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import { personName, isInternalId, loadUserNames } from '@/features/designer/inspector/features/testSpec/windows/userNames'

describe('recorded user names', () => {
  it('keeps a recorded name as it is and recognises internal ids', () => {
    expect(personName('김철수')).toBe('김철수')
    expect(personName('  ')).toBe('')
    expect(personName(null)).toBe('')
    expect(isInternalId('usr_958121f11135407a')).toBe(true)
    expect(isInternalId('3f2b8c1e-0a4d-4c55-9a51-2f6a7c0d9e11')).toBe(true)
    expect(isInternalId('Hong Gil-dong')).toBe(false)
  })

  it('shows the member name after a project member read, but not an empty or unknown name', async () => {
    apiFake.on('GET /rbac/projects/proj-names/members', apiFake.ok([{ user_id: 'usr_a1', username: '김철수' }, { user_id: 'usr_b2', username: ' ' }]))
    expect(personName('usr_a1')).toBe('')
    await loadUserNames('proj-names')
    expect(personName('usr_a1')).toBe('김철수')
    expect(personName('usr_b2')).toBe('')
    expect(personName('usr_zz')).toBe('')
  })

  it('reads a project once, and tries again after a failed read', async () => {
    const route = apiFake.on('GET /rbac/projects/proj-retry/members', forbidden(), apiFake.ok([{ user_id: 'usr_retry', username: '김철수' }]))
    await loadUserNames('proj-retry')
    expect(personName('usr_retry')).toBe('')
    await loadUserNames('proj-retry')
    await loadUserNames('proj-retry')
    await loadUserNames(null)
    expect(route.requests).toHaveLength(2)
    expect(personName('usr_retry')).toBe('김철수')
  })
})
