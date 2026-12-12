// F172-17: a person recorded by internal id is shown by name (looked up from the project's members), never as the id.
import { beforeEach, describe, expect, it, vi } from 'vitest'

const members = vi.hoisted(() => ({ listProjectMembers: vi.fn() }))
vi.mock('@/features/settings/api', () => members)

async function fresh() {
  vi.resetModules()
  return import('@/features/designer/inspector/features/testSpec/windows/userNames')
}

describe('F172-17 userNames', () => {
  beforeEach(() => { vi.clearAllMocks() })

  it('keeps a recorded name as it is and recognises internal ids', async () => {
    const { personName, isInternalId } = await fresh()
    expect(personName('김철수')).toBe('김철수')
    expect(personName('  ')).toBe('')
    expect(personName(null)).toBe('')
    expect(isInternalId('usr_958121f11135407a')).toBe(true)
    expect(isInternalId('3f2b8c1e-0a4d-4c55-9a51-2f6a7c0d9e11')).toBe(true)
    expect(isInternalId('Hong Gil-dong')).toBe(false)
  })

  it('shows the member name for a usr_ id once the project members are read; before that, and for an unknown id, nothing', async () => {
    members.listProjectMembers.mockResolvedValue([{ user_id: 'usr_a1', username: '김철수' }, { user_id: 'usr_b2', username: ' ' }])
    const { loadUserNames, personName } = await fresh()
    expect(personName('usr_a1')).toBe('')
    await loadUserNames('proj-1')
    expect(personName('usr_a1')).toBe('김철수')
    expect(personName('usr_b2')).toBe('')
    expect(personName('usr_zz')).toBe('')
  })

  it('reads a project once, and tries again after a failed read', async () => {
    members.listProjectMembers.mockRejectedValueOnce(new Error('403')).mockResolvedValue([{ user_id: 'usr_a1', username: '김철수' }])
    const { loadUserNames, personName } = await fresh()
    await loadUserNames('proj-1')
    expect(personName('usr_a1')).toBe('')
    await loadUserNames('proj-1'); await loadUserNames('proj-1'); await loadUserNames(null)
    expect(members.listProjectMembers).toHaveBeenCalledTimes(2)
    expect(personName('usr_a1')).toBe('김철수')
  })
})
