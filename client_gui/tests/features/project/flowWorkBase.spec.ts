import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { fetchFlowWorkBase, updateFlowWorkBase } from '@/features/project/api'
import { apiFake } from '@testkit/network/apiFake'
import { TREE_ROUTE } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { PATCH_ROUTE, WORK_BASE_ROUTE, baseView, saves, serveBase } from '@testkit/seed/features/designer/fileMenu/flowBaseBranchDialog'
import { settle } from '@testkit/time/settle'

let store: ReturnType<typeof useProjectStore>
beforeEach(() => {
  setActivePinia(createPinia())
  serveBase()
  store = useProjectStore()
})
afterEach(() => {
  setCurrentUser(null)
})

describe('Flow work base in the project store', () => {
  it('tree invalidation fences an older in-flight tree and drops both cached variants', async () => {
    const old = apiFake.hold()
    apiFake.on(TREE_ROUTE, old.reply)
    const before = store.fetchGroupTree('p')
    await settle()
    await store.saveFlowWorkBase('p', 'p.m.1', { workBaseRef: 'feature', expectedWorkBaseRef: 'main' })
    apiFake.on(TREE_ROUTE, apiFake.ok({ data: { nodes: [] } }))
    await store.fetchGroupTree('p', { includeTerminal: true })
    old.release(apiFake.ok({ data: { nodes: [{ id: 'stale', node_type: 'group', label: 'old' }] } }))
    await before
    expect(store.getCachedGroupTree('p')).toBeUndefined()
    await store.fetchGroupTree('p')
    expect(store.getCachedGroupTree('p')).toEqual([])
    await store.saveFlowWorkBase('p', 'p.m.1', { workBaseRef: 'main', expectedWorkBaseRef: 'feature' })
    expect(store.getCachedGroupTree('p')).toBeUndefined()
    expect(store.getCachedGroupTree('p', true)).toBeUndefined()
  })

  it('invalidating Git knowledge returns the menu to unknown and fences an older setting response', async () => {
    const pending = apiFake.hold()
    apiFake.on(WORK_BASE_ROUTE, pending.reply)
    const read = store.loadFlowWorkBase('p.m.1')
    await settle()
    store.invalidateWorkBaseOptions('p')
    pending.release(apiFake.ok(baseView({ git_enabled: false })))
    await read
    expect(store.knownGitEnabled.p).toBeUndefined()
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ git_enabled: false })))
    await store.loadFlowWorkBase('p.m.1')
    expect(store.knownGitEnabled.p).toBe(false)
    store.invalidateWorkBaseOptions('p')
    expect(store.knownGitEnabled.p).toBeUndefined()
  })

  it('encodes group id and preserves null without ever using the old /git/work-base API', async () => {
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ group_id: 'p/m.1' })))
    expect((await fetchFlowWorkBase('p/m.1')).groupId).toBe('p/m.1')
    expect(apiFake.requests.map((request) => request.path)).toEqual(['/api/v1/groups/p%2Fm.1/work-base'])
    apiFake.on(PATCH_ROUTE, apiFake.ok({}))
    await updateFlowWorkBase('p/m.1', { workBaseRef: 'feature', expectedWorkBaseRef: null })
    expect(saves().map((request) => [request.path, request.body])).toEqual([
      ['/api/v1/groups/p%2Fm.1/work-base', { work_base_ref: 'feature', expected_work_base_ref: null }],
    ])
  })
})
