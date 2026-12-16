/**
 * Project group tree: the API read, the store's cache of it, and the group and Flow creates that drop the cache.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { RAW_TREE, TREE, treeBody } from '@testkit/seed/features/project/storeFixtures'
import { fetchProjectGroupTree } from '@/features/project/api'
import { useProjectStore } from '@/features/project/store'

describe('fetchProjectGroupTree (api)', () => {
  it('requests the flat tree and normalizes it, skipping unknown node kinds', async () => {
    apiFake.on(TREE, apiFake.ok(treeBody(RAW_TREE)))
    const nodes = await fetchProjectGroupTree('p', { includeTerminal: false, force: true })
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]?.path).toBe('/api/v1/projects/p/groups/tree')
    expect(apiFake.requests[0]?.query).toEqual({ include_terminal: 'false', include_archived: 'false', force: 'true' })
    expect(nodes).toEqual([
      { id: 'project:p', parentId: null, kind: 'project', label: 'Alpha', title: null, number: null },
      { id: 'module:p:ui', parentId: 'project:p', kind: 'module', label: 'ui', title: 'UI 개선', number: null },
      { id: 'p.ui.0001', parentId: 'module:p:ui', kind: 'group', label: 'Designer', title: null, number: '0001' },
      { id: 'p.ui.0001.0001-R', parentId: 'p.ui.0001', kind: 'document', label: 'Spec', title: null, number: null },
    ])
  })

  // The Error carries only the server's own words; without them it is empty and the screen
  // shows its localized load_failed instead of an English default from the adapter.
  it('throws a plain Error on failure, empty when the server said nothing', async () => {
    apiFake.on(TREE, httpError(500, {}))
    const error = await fetchProjectGroupTree('p', { includeTerminal: true, force: false }).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toBe('')
  })
})

describe('useProjectStore().fetchGroupTree', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('caches per project and variant and answers later reads from the cache', async () => {
    const store = useProjectStore()
    apiFake.on(TREE, apiFake.ok(treeBody(RAW_TREE)), apiFake.ok(treeBody(RAW_TREE.slice(0, 1))))
    const pruned = await store.fetchGroupTree('p')
    expect(await store.fetchGroupTree('p')).toBe(pruned)
    expect(store.getCachedGroupTree('p')).toBe(pruned)
    await settle()
    expect(apiFake.requests).toHaveLength(1)

    // The include_terminal variant is a different list and never answers for the pruned one.
    const full = await store.fetchGroupTree('p', { includeTerminal: true })
    expect(apiFake.requests).toHaveLength(2)
    expect(apiFake.requests[1]?.query).toEqual({ include_terminal: 'true', include_archived: 'false', force: 'false' })
    expect(full).toHaveLength(1)
    expect(store.getCachedGroupTree('p')).toBe(pruned)
  })

  it('force bypasses the cache and replaces it', async () => {
    const store = useProjectStore()
    apiFake.on(TREE, apiFake.ok(treeBody(RAW_TREE)), apiFake.ok(treeBody(RAW_TREE.slice(0, 2))))
    await store.fetchGroupTree('p')
    const fresh = await store.fetchGroupTree('p', { force: true })
    expect(apiFake.requests).toHaveLength(2)
    expect(fresh).toHaveLength(2)
    expect(store.getCachedGroupTree('p')).toBe(fresh)
  })

  it('joins an in-flight read; a forced read does not join a non-forced one', async () => {
    const store = useProjectStore()
    const held = apiFake.hold()
    apiFake.on(TREE, held.reply, apiFake.ok(treeBody(RAW_TREE.slice(0, 2))))
    const a = store.fetchGroupTree('p')
    const b = store.fetchGroupTree('p')
    await settle()
    expect(apiFake.requests).toHaveLength(1)
    const forced = store.fetchGroupTree('p', { force: true })
    await settle()
    expect(apiFake.requests).toHaveLength(2)
    held.release(apiFake.ok(treeBody(RAW_TREE)))
    expect(await a).toBe(await b)
    expect(await forced).toHaveLength(2)
  })

  it('a stale response that finishes last never overwrites a fresher cached tree', async () => {
    const store = useProjectStore()
    const held = apiFake.hold()
    apiFake.on(TREE, held.reply, apiFake.ok(treeBody(RAW_TREE.slice(0, 2))))
    const older = store.fetchGroupTree('p')
    await settle()
    const newer = await store.fetchGroupTree('p', { force: true })
    held.release(apiFake.ok(treeBody(RAW_TREE)))
    // The older caller still gets its own answer.
    expect(await older).toHaveLength(4)
    // The cache keeps the newer tree.
    expect(store.getCachedGroupTree('p')).toBe(newer)
  })

  it('keeps the last good tree when a read fails', async () => {
    const store = useProjectStore()
    apiFake.on(TREE, apiFake.ok(treeBody(RAW_TREE)), serverError('down'))
    const good = await store.fetchGroupTree('p')
    await expect(store.fetchGroupTree('p', { force: true })).rejects.toThrow()
    expect(store.getCachedGroupTree('p')).toBe(good)
  })

  it('exposes the current project id without needing the project list', () => {
    const store = useProjectStore()
    expect(store.currentProjectId).toBeNull()
    store.setCurrentProject({
      id: 'p', name: 'P', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [],
    })
    expect(store.currentProjectId).toBe('p')
    expect(store.currentProject).toBeNull()
  })
})

describe('useProjectStore().createGroup / createFlow', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('call the API and drop the cached group tree of that Project', async () => {
    const store = useProjectStore()
    apiFake.on(TREE, apiFake.ok(treeBody([{ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }])))
    apiFake.on('POST /api/v1/projects/p/modules', apiFake.ok({ ok: true, module_id: 'module:p:infra', name: 'infra', title: 'Infra' }))
    await store.fetchGroupTree('p')
    await store.fetchGroupTree('p', { includeTerminal: true })
    await store.fetchGroupTree('q')
    expect(store.getCachedGroupTree('p')).toBeDefined()

    await expect(store.createGroup('p', { name: 'infra', title: 'Infra' })).resolves.toEqual({ id: 'module:p:infra', name: 'infra', title: 'Infra' })
    await settle()
    expect(apiFake.requests.find((r) => r.method === 'POST')?.path).toBe('/api/v1/projects/p/modules')
    expect(apiFake.requests.find((r) => r.method === 'POST')?.body).toEqual({ name: 'infra', title: 'Infra' })
    expect(store.getCachedGroupTree('p')).toBeUndefined()
    expect(store.getCachedGroupTree('p', true)).toBeUndefined()
    expect(store.getCachedGroupTree('q')).toBeDefined()

    await store.fetchGroupTree('q')
    apiFake.on('POST /api/v1/groups', apiFake.ok({ group_id: 'q.m.0002', work_base_ref: null, effective_work_base_ref: null }))
    await expect(store.createFlow({ projectId: 'q', moduleName: 'm', title: 'Flow' })).resolves.toEqual({
      id: 'q.m.0002', title: 'Flow', workBaseRef: null, effectiveWorkBaseRef: null,
    })
    await settle()
    expect(apiFake.requests.find((r) => r.path === '/api/v1/groups')?.body).toEqual({
      project_id: 'q', title: 'Flow', module: 'm', parent_id: null, priority: null,
    })
    expect(store.getCachedGroupTree('q')).toBeUndefined()
  })

  it('a failed create leaves the cache alone and rethrows', async () => {
    const store = useProjectStore()
    apiFake.on(TREE, apiFake.ok(treeBody([])))
    // The module endpoint uses this legacy conflict envelope; unregistered raw messages are not surfaced by the common error resolver.
    apiFake.on('POST /api/v1/projects/p/modules', httpError(409, { ok: false, http_status: 409, error_message: "Module 'x' already exists" }))
    const cached = await store.fetchGroupTree('p')
    await expect(store.createGroup('p', { name: 'x', title: 'X' })).rejects.toThrow()
    expect(apiFake.requests.find((r) => r.method === 'POST')?.body).toEqual({ name: 'x', title: 'X' })
    expect(store.getCachedGroupTree('p')).toBe(cached)
  })

  it('suggestSlug reuses the identifier suggestion', async () => {
    apiFake.on('POST /api/v1/slug/romanize', apiFake.ok({ suggested: 'infra' }))
    await expect(useProjectStore().suggestSlug('Infra')).resolves.toBe('infra')
    await settle()
    expect(apiFake.requests.find((r) => r.path === '/api/v1/slug/romanize')?.body).toEqual({ text: 'Infra' })
  })
})

// F188: a tree already on screen re-reads on `archiveRevision`, whichever screen archived or restored (the mobile
// Conversation header's ⋯ too, not only the tree's own ⋯). A refused change leaves it alone.
describe('useProjectStore().archiveRevision', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('goes up after a Flow or Group archive / restore the server took, and not after a refusal', async () => {
    const store = useProjectStore()
    const state = (archived: boolean) => apiFake.ok({ ok: true, archived, archived_at: archived ? '2026-12-15T00:00:00Z' : null, archived_by: null, eligible: true, reason: null })
    apiFake.on('POST /api/v1/flows/:flow/archive', state(true), httpError(409, { ok: false, code: 'run_active', error_message: 'x' }))
    apiFake.on('POST /api/v1/flows/:flow/restore', state(false))
    const group = (archived: boolean) => apiFake.ok({ ok: true, name: 'ui', archived, archived_at: archived ? '2026-12-15T00:00:00Z' : null })
    apiFake.on('POST /api/v1/projects/:project/modules/:module/archive', group(true))
    apiFake.on('POST /api/v1/projects/:project/modules/:module/restore', group(false))
    expect(store.archiveRevision).toBe(0)

    await store.setFlowArchived('p', 'p.ui.0001', true)
    expect(store.archiveRevision).toBe(1)
    await store.setFlowArchived('p', 'p.ui.0001', false)
    expect(store.archiveRevision).toBe(2)
    await store.setGroupArchived('p', 'ui', true)
    expect(store.archiveRevision).toBe(3)
    await store.setGroupArchived('p', 'ui', false)
    expect(store.archiveRevision).toBe(4)

    await expect(store.setFlowArchived('p', 'p.ui.0001', true)).rejects.toThrow()
    expect(store.archiveRevision).toBe(4)
  })
})
