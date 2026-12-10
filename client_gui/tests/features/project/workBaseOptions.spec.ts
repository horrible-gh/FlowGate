import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { createFlow, fetchWorkBaseOptions } from '@/features/project/api'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  CREATE_ROUTE, OPTIONS_ROUTE, account, branchOptions, createRequests, optionReads, serveFlowCreate,
} from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

let store: ReturnType<typeof useProjectStore>
beforeEach(() => {
  setActivePinia(createPinia())
  serveFlowCreate()
  store = useProjectStore()
})
afterEach(() => {
  setCurrentUser(null)
})

describe('option sharing and adapter contract', () => {
  it('coalesces concurrent reads, reuses success, separates projects and force-revalidates', async () => {
    const c = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, c.reply)
    const one = store.loadWorkBaseOptions('p')
    const two = store.loadWorkBaseOptions('p')
    await settle()
    expect(optionReads()).toHaveLength(1)
    c.release(apiFake.ok(branchOptions()))
    expect(await one).toEqual(await two)
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(1)
    await store.loadWorkBaseOptions('q')
    await store.loadWorkBaseOptions('p', { force: true })
    expect(optionReads()).toHaveLength(3)
    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
  })

  it('invalidates pending reads without allowing their late success to replace the new cache', async () => {
    const old = apiFake.hold()
    const fresh = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, old.reply, fresh.reply)
    const a = store.loadWorkBaseOptions('p').catch(() => 'stale')
    await settle()
    store.invalidateWorkBaseOptions('p')
    const b = store.loadWorkBaseOptions('p')
    await settle()
    fresh.release(apiFake.ok(branchOptions(['new'], 'new')))
    await b
    old.release(apiFake.ok(branchOptions()))
    expect(await a).toBe('stale')
    expect((await store.loadWorkBaseOptions('p')).baseBranch).toBe('new')
    expect(optionReads()).toHaveLength(2)
  })

  it('drops pending/cache on logout, account switch and permission refresh', async () => {
    const old = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, old.reply, apiFake.ok(branchOptions(['bob'], 'bob')))
    const a = store.loadWorkBaseOptions('p').catch(() => 'stale')
    await settle()
    setCurrentUser(null)
    account('bob')
    await store.loadWorkBaseOptions('p')
    old.release(apiFake.ok(branchOptions()))
    expect(await a).toBe('stale')
    account('bob') // new auth/me object: permission/admin refresh
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(3)
  })

  it('does not cache errors or accept malformed Git-disabled responses', async () => {
    apiFake.on(OPTIONS_ROUTE, serverError(), apiFake.ok({ branches: [] }), apiFake.ok(branchOptions()))
    await expect(store.loadWorkBaseOptions('p')).rejects.toThrow()
    await expect(store.loadWorkBaseOptions('p')).rejects.toThrow()
    expect((await store.loadWorkBaseOptions('p')).gitEnabled).toBe(true)
    expect(optionReads()).toHaveLength(3)
  })

  it('encodes the project, preserves exact selected ref and maps both returned refs', async () => {
    await fetchWorkBaseOptions('p/a')
    expect(optionReads().map((request) => request.path)).toEqual(['/api/v1/projects/p%2Fa/git/work-base-options'])
    expect(await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow', workBaseRef: 'feature' })).toEqual({
      id: 'p.m.1', title: 'Flow', workBaseRef: 'feature', effectiveWorkBaseRef: 'feature',
    })
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'legacy' })
    expect(createRequests()[1]).not.toHaveProperty('work_base_ref')
  })

  it('invalidates options after successful creation and keeps failed creation cache', async () => {
    apiFake.on(CREATE_ROUTE, serverError('failed'), apiFake.ok({ group_id: 'p.m.1', work_base_ref: 'feature', effective_work_base_ref: 'feature' }))
    await store.loadWorkBaseOptions('p')
    await expect(store.createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow' })).rejects.toThrow()
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(1)
    await store.createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow' })
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(2)
  })
})

describe('the requirement card is made by the server on create', () => {
  it('createFlow sends with_requirement only for withRequirement: true', async () => {
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow', withRequirement: true })
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow', withRequirement: false })
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow' })
    expect(createRequests()[0]).toEqual(expect.objectContaining({ with_requirement: true }))
    expect(createRequests()[1]).not.toHaveProperty('with_requirement')
    expect(createRequests()[2]).not.toHaveProperty('with_requirement')
  })
})
