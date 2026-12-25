import { beforeEach, describe, expect, it } from 'vitest'
import api from '@shared/api'
import { setCurrentUser } from '@/core/auth/currentUser'
import {
  parseCapabilities,
  projectCan,
  setProjectCapabilities,
  setSystemCapabilities,
  systemCan,
  useCapabilities,
} from '@shared/permissions/capabilities'
import { reportRequestLeaving } from '@shared/permissions/requestSignal'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { adminSystem, authMeBody, developerProject, nobodySystem, projectRow, viewerProject } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The server sends no permission version, so the first request after a change, however soon after the last answer, asks
// again: there is no waiting window. A grant turns buttons on and a loss turns them off without anyone pressing a
// disabled button; a request that leaves while a round is out queues exactly one more round.

const ME = 'GET /auth/me'
const PROJECT_LIST = 'GET /api/v1/projects'
const PROJECT_CAPABILITIES = 'GET /api/v1/projects/:id/capabilities'
const ROUND_PATH = '/api/v1/me/capabilities'

const alice = { username: 'alice', email: null, isAdmin: false }

/** What the server answers now; a test changes it to grant or take something away. */
let served: { system: unknown; project: unknown; list: unknown[] }

const readsOf = (path: string): RecordedRequest[] => apiFake.requests.filter((request) => request.method === 'GET' && request.path === path)
const rounds = (): RecordedRequest[] => readsOf(ROUND_PATH)
/** The projects' own capability reads, outside the round. */
const projectReads = (): string[] => apiFake.requests.map((request) => request.path).filter((path) => path.endsWith('/capabilities') && path !== ROUND_PATH)

/** A reply that never comes. */
const never = () => apiFake.hold().reply

/** The routes whose answers a round carries, answering what `served` holds at the moment the request arrives. */
function serveCurrentAnswers(): void {
  apiFake.on(ME, () => apiFake.ok(authMeBody('alice', served.system)))
  apiFake.on(PROJECT_LIST, () => apiFake.ok({ projects: served.list }))
  apiFake.on(PROJECT_CAPABILITIES, () => apiFake.ok({ capabilities: served.project }))
}

beforeEach(() => {
  resetCapabilities()
  setCurrentUser(alice)
  served = { system: nobodySystem(), project: viewerProject(), list: [] }
  serveCurrentAnswers()
  // The answers were taken in just now: no age has passed, which is what a build that waited out an age would miss.
  setSystemCapabilities(parseCapabilities(served.system))
  setProjectCapabilities('p1', parseCapabilities(served.project))
})

describe('the first request after a change asks for the answers again at once', () => {
  it('turns a button on for a grant that came a moment after the last answers', async () => {
    expect(projectCan('p1', 'project.run')).toBe(false)
    expect(systemCan('system.settings.manage')).toBe(false)
    served.project = developerProject()
    served.system = adminSystem()
    reportRequestLeaving('/api/v1/projects/p1/groups') // an ordinary request, no time has passed since the answers
    expect(projectCan('p1', 'project.run')).toBe(false) // the old answer stays on show while the new one is out
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(true) })
    await waitUntil(() => { expect(systemCan('system.settings.manage')).toBe(true) })
  })

  it('turns a button off for a loss at the very next request', async () => {
    served.project = developerProject()
    setProjectCapabilities('p1', parseCapabilities(developerProject()))
    expect(projectCan('p1', 'project.run')).toBe(true)
    served.project = viewerProject() // someone changed the role
    reportRequestLeaving('/api/v1/documents/d1')
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(false) })
    expect(projectCan('p1', 'project.view')).toBe(true)
    expect(useCapabilities(() => 'p1').refusal('project.run')).toMatchObject({ reason: 'role_limit' })
  })

  it('shows each change to the screen one after the other for a rise and then a fall', async () => {
    served.project = developerProject()
    reportRequestLeaving('/api/v1/x')
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(true) })
    served.project = viewerProject()
    reportRequestLeaving('/api/v1/y') // right after, again: no waiting window
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(false) })
    expect(rounds()).toHaveLength(2)
  })

  it('shares the round that is out between a burst of requests and queues exactly one more', async () => {
    const first = apiFake.hold()
    apiFake.on(PROJECT_CAPABILITIES, first.reply, () => apiFake.ok({ capabilities: served.project })) // the first round's read is held
    reportRequestLeaving('/api/v1/a')
    for (let n = 0; n < 8; n += 1) reportRequestLeaving(`/api/v1/b${n}`) // eight more while it is out
    await settle()
    expect(rounds()).toHaveLength(1) // still one question: they share it
    first.release(apiFake.ok({ capabilities: viewerProject() }))
    await waitUntil(() => { expect(rounds()).toHaveLength(2) }) // and one more round, not eight
    await settle(2)
    expect(rounds()).toHaveLength(2)
  })

  it('sees a change that lands while a round is out in the round the next request queued', async () => {
    const stale = apiFake.hold()
    apiFake.on(PROJECT_CAPABILITIES, stale.reply, () => apiFake.ok({ capabilities: served.project }))
    reportRequestLeaving('/api/v1/a') // round one asks; its answer is out
    await settle()
    expect(rounds()).toHaveLength(1)
    served.project = developerProject() // the role changes after round one's question left
    reportRequestLeaving('/api/v1/b') // the person's next request queues round two
    stale.release(apiFake.ok({ capabilities: viewerProject() })) // round one answers with what it saw
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(true) })
  })

  it('reads the projects on show with the list in the round and reads singly only a project the list left out', async () => {
    setProjectCapabilities('p2', parseCapabilities(viewerProject()))
    setProjectCapabilities('p3', parseCapabilities(viewerProject()))
    served.project = developerProject()
    served.list = [projectRow('p1', developerProject()), projectRow('p2', developerProject())] // p3 (archived, say) is not in the list
    reportRequestLeaving('/api/v1/x')
    await waitUntil(() => { expect(projectCan('p3', 'project.run')).toBe(true) })
    expect(projectCan('p1', 'project.run')).toBe(true)
    expect(projectCan('p2', 'project.run')).toBe(true)
    expect(rounds().map((request) => request.query)).toEqual([{ projects: 'true' }])
    expect(readsOf('/api/v1/projects')).toHaveLength(0)
    expect(projectReads()).toEqual(['/api/v1/projects/p3/capabilities'])
  })

  it('falls back to reading each project when the project list fails', async () => {
    setProjectCapabilities('p2', parseCapabilities(viewerProject()))
    served.project = developerProject()
    apiFake.on(PROJECT_LIST, serverError())
    reportRequestLeaving('/api/v1/x')
    await waitUntil(() => { expect(projectCan('p2', 'project.run')).toBe(true) })
    expect(projectCan('p1', 'project.run')).toBe(true)
    expect(rounds()).toHaveLength(1)
    expect(readsOf('/api/v1/projects')).toHaveLength(1)
    expect(projectReads().sort()).toEqual(['/api/v1/projects/p1/capabilities', '/api/v1/projects/p2/capabilities'])
  })

  it('does not start another round for the permission reads themselves', async () => {
    for (const path of ['/auth/me', ROUND_PATH, '/api/v1/projects/p1/capabilities', '/rbac/projects/p1/my-permissions', '/api/v1/workspaces', '/api/v1/projects?status=active']) {
      reportRequestLeaving(path)
    }
    await settle()
    expect(apiFake.requests).toEqual([])
    reportRequestLeaving('/api/v1/x') // an ordinary request does start one
    await waitUntil(() => { expect(rounds()).toHaveLength(1) })
  })

  it('does not feed a round from itself so that no further round starts after it ends', async () => {
    reportRequestLeaving('/api/v1/x')
    await waitUntil(() => { expect(rounds()).toHaveLength(1) })
    await settle(2)
    expect(apiFake.sequence()).toEqual(['GET /api/v1/me/capabilities'])
  })

  it('sends no permission read from a signed-out screen with nothing on show', async () => {
    setCurrentUser(null)
    resetCapabilities()
    reportRequestLeaving('/api/v1/x')
    await settle()
    expect(apiFake.requests).toEqual([])
  })

  it('keeps the answer on show when a re-ask fails', async () => {
    apiFake.on(ME, serverError())
    apiFake.on(PROJECT_CAPABILITIES, serverError())
    reportRequestLeaving('/api/v1/x')
    await waitUntil(() => { expect(projectReads()).toEqual(['/api/v1/projects/p1/capabilities']) })
    await settle(2)
    expect(rounds()).toHaveLength(1)
    expect(readsOf('/auth/me')).toHaveLength(1)
    expect(projectCan('p1', 'project.view')).toBe(true)
    expect(projectCan('p1', 'project.run')).toBe(false)
    expect(useCapabilities(() => 'p1').refusal('project.run')).toMatchObject({ reason: 'role_limit' })
  })

  it('asks again for the first request sent after the change through the real request interceptor', async () => {
    apiFake.on('GET /api/v1/projects/:id/groups/tree', apiFake.ok({}))
    apiFake.on('POST /api/v1/projects/:id/run', apiFake.ok({}))
    served.project = developerProject()
    await api.get('/api/v1/projects/p1/groups/tree')
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(true) })
    served.project = viewerProject()
    await api.post('/api/v1/projects/p1/run', {}) // a write is a request too
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(false) })
  })

  it('asks without any request when the person comes back to the window', async () => {
    served.project = developerProject()
    document.dispatchEvent(new Event('visibilitychange'))
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(true) })
  })
})
