/**
 * Project store: the Designer Git display read of a Flow's work base. It returns the answer and writes no shared state.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { settle } from '@testkit/time/settle'
import { fakeClock } from '@testkit/time/fakeClock'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { TREE, treeBody, workBaseBody, workBaseOptionsBody } from '@testkit/seed/features/project/storeFixtures'
import { getRetryDelayMs } from '@shared/api'
import { setCurrentUser, toCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'

const OPTIONS_P = 'GET /api/v1/projects/p/git/work-base-options'
const OPTIONS_Q = 'GET /api/v1/projects/q/git/work-base-options'
const WORK_BASE = 'GET /api/v1/groups/p.m.1/work-base'
const PERMISSION_PATHS = ['/auth/me', '/api/v1/me/capabilities']
const WORK_BASE_PATH = /\/groups\/[^/]+\/work-base$/

let store: ReturnType<typeof useProjectStore>

beforeEach(() => {
  setActivePinia(createPinia())
  const actor = signedIn({ username: 'alice', admin: false })
  setCurrentUser(toCurrentUser(actor.me))
  apiFake.on(OPTIONS_P, apiFake.ok(workBaseOptionsBody(true)))
  apiFake.on(OPTIONS_Q, apiFake.ok(workBaseOptionsBody(false)))
  apiFake.on(TREE, apiFake.ok(treeBody([])))
  apiFake.on(WORK_BASE, apiFake.ok(workBaseBody()))
  store = useProjectStore()
})

// The shared state of two projects the display read must leave as it is.
async function seedShared() {
  const pOptions = await store.loadWorkBaseOptions('p')
  const qOptions = await store.loadWorkBaseOptions('q')
  const tree = await store.fetchGroupTree('p')
  const trees = await Promise.all([
    store.fetchGroupTree('p', { includeTerminal: true }),
    store.fetchGroupTree('q'),
    store.fetchGroupTree('q', { includeTerminal: true }),
  ])
  await settle()
  return {
    known: { ...store.knownGitEnabled },
    tree,
    trees,
    pOptions,
    qOptions,
    mark: apiFake.requests.length,
  }
}

type Seed = Awaited<ReturnType<typeof seedShared>>

async function expectSharedUnchanged(seed: Seed, expectPermissionRefresh = false) {
  await settle()
  expect(store.knownGitEnabled).toEqual(seed.known)
  expect(store.knownGitEnabled).toEqual({ p: true, q: false })
  expect(store.getCachedGroupTree('p')).toBe(seed.tree)
  expect(store.getCachedGroupTree('p', true)).toBe(seed.trees[0])
  expect(store.getCachedGroupTree('q')).toBe(seed.trees[1])
  expect(store.getCachedGroupTree('q', true)).toBe(seed.trees[2])
  // The options of both projects still answer from the cache: nothing is sent for them.
  const sent = apiFake.requests.length
  expect(await store.loadWorkBaseOptions('p')).toBe(seed.pOptions)
  expect(await store.loadWorkBaseOptions('q')).toBe(seed.qOptions)
  await settle()
  expect(apiFake.requests.length).toBe(sent)
  // No business-data reads other than work-base; a server 403 may refresh the signed-in actor.
  const requests = apiFake.requests.slice(seed.mark)
  const auth = requests.filter((request) => PERMISSION_PATHS.includes(request.path))
  if (expectPermissionRefresh) expect(auth.length).toBeGreaterThan(0)
  else expect(auth).toHaveLength(0)
  expect(auth.every((request) => request.method === 'GET')).toBe(true)
  expect(requests.filter((request) => !PERMISSION_PATHS.includes(request.path)).every((request) => WORK_BASE_PATH.test(request.path))).toBe(true)
}

describe('project store readFlowWorkBaseForDisplay', () => {
  it('a pending display read and its delayed answer preserve both projects and both tree variants', async () => {
    const seed = await seedShared()
    const held = apiFake.hold()
    apiFake.on(WORK_BASE, held.reply)
    const read = store.readFlowWorkBaseForDisplay('p.m.1')
    await expectSharedUnchanged(seed)
    held.release(apiFake.ok(workBaseBody({ project_id: 'q', git_enabled: true })))
    await read
    await expectSharedUnchanged(seed)
  })

  it('returns the existing work-base answer through the same GET, uncached', async () => {
    const seed = await seedShared()
    const first = await store.readFlowWorkBaseForDisplay('p.m.1')
    expect(first).toMatchObject({ groupId: 'p.m.1', projectId: 'p', effectiveWorkBaseRef: 'feature/v0.2.0' })
    await store.readFlowWorkBaseForDisplay('p.m.1')
    await settle()
    expect(apiFake.sequence().slice(seed.mark)).toEqual([
      'GET /api/v1/groups/p.m.1/work-base',
      'GET /api/v1/groups/p.m.1/work-base',
    ])
    await expectSharedUnchanged(seed)
  })

  it('a Git-off answer does not mark the project Git off', async () => {
    const seed = await seedShared()
    apiFake.on(WORK_BASE, apiFake.ok(workBaseBody({ git_enabled: false, work_base_ref: null, effective_work_base_ref: null })))
    const answer = await store.readFlowWorkBaseForDisplay('p.m.1')
    expect(answer).toMatchObject({ gitEnabled: false, effectiveWorkBaseRef: null })
    await expectSharedUnchanged(seed)
  })

  it('an answer of another project changes nothing of that project either', async () => {
    const seed = await seedShared()
    apiFake.on(WORK_BASE, apiFake.ok(workBaseBody({ project_id: 'q', git_enabled: true })))
    const answer = await store.readFlowWorkBaseForDisplay('p.m.1')
    // The store hands the answer back as it is; the Git session decides what to do with it.
    expect(answer.projectId).toBe('q')
    expect(store.knownGitEnabled.q).toBe(false)
    await expectSharedUnchanged(seed)
  })

  it('a late answer after the options were invalidated refills nothing', async () => {
    const seed = await seedShared()
    const held = apiFake.hold()
    apiFake.on(WORK_BASE, held.reply)
    const read = store.readFlowWorkBaseForDisplay('p.m.1')
    await settle()
    store.invalidateWorkBaseOptions('p')
    held.release(apiFake.ok(workBaseBody({ git_enabled: false })))
    await read
    expect(store.knownGitEnabled).toEqual({ q: false })
    expect(seed.known).toEqual({ p: true, q: false })
  })

  it('the settings loader still writes the known Git state of its project', async () => {
    apiFake.on(WORK_BASE, apiFake.ok(workBaseBody({ git_enabled: false })), apiFake.ok(workBaseBody({ git_enabled: true })))
    await store.loadFlowWorkBase('p.m.1')
    expect(store.knownGitEnabled.p).toBe(false)
    store.invalidateWorkBaseOptions('p')
    expect(store.knownGitEnabled.p).toBeUndefined()
    await store.readFlowWorkBaseForDisplay('p.m.1')
    expect(store.knownGitEnabled.p).toBeUndefined()
  })

  // Kept last: a network failure starts the connection recovery, and a lost connection holds the later requests of this module.
  it('a group mismatch, a malformed answer, 403 / 404 and a network failure reject and change nothing', async () => {
    const seed = await seedShared()
    apiFake.on(
      WORK_BASE,
      apiFake.ok(workBaseBody({ group_id: 'p.m.2' })),
      apiFake.ok(workBaseBody({ effective_work_base_ref: 7 })),
      httpError(403, { detail: { code: 'refused', message: 'x' } }),
      httpError(404, { detail: { code: 'refused', message: 'x' } }),
      apiFake.ok(workBaseBody()),
    )
    await expect(store.readFlowWorkBaseForDisplay('p.m.1')).rejects.toBeInstanceOf(Error)
    await expect(store.readFlowWorkBaseForDisplay('p.m.1')).rejects.toBeInstanceOf(Error)
    await expect(store.readFlowWorkBaseForDisplay('p.m.1')).rejects.toBeInstanceOf(Error)
    await expect(store.readFlowWorkBaseForDisplay('p.m.1')).rejects.toBeInstanceOf(Error)
    await expect(store.readFlowWorkBaseForDisplay('p.m.1')).resolves.toMatchObject({ groupId: 'p.m.1' })

    // A network failure is retried with the shared backoff; fixed jitter makes the total wait exact.
    fixedRandom()
    const clock = fakeClock()
    apiFake.on(WORK_BASE, networkError())
    const retryWait = [0, 1, 2, 3, 4].reduce((total, attempt) => total + getRetryDelayMs(attempt), 0)
    const failed = store.readFlowWorkBaseForDisplay('p.m.1').then(() => null, (error: unknown) => error)
    await settle()
    await clock.advance(retryWait)
    await settle()
    expect(await failed).toBeInstanceOf(Error)
    await expectSharedUnchanged(seed, true)
    await restoreConnection(clock)
  })
})
