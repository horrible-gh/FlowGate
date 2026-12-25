import { beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import {
  newProjectDecision,
  parseCapabilities,
  projectCan,
  refreshCapabilities,
  setProjectCapabilities,
  setSystemCapabilities,
  systemCan,
} from '@shared/permissions/capabilities'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { notFound, serverError, serviceUnavailable } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { adminSystem, authMeBody, developerProject, nobodySystem, viewerProject } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { grantNewProject, resetCapabilities, wireBlock, WORKSPACE_ACTIONS } from '@testkit/seed/shared/permissions/capabilities'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const ROUND = 'GET /api/v1/me/capabilities'
/** Longer than all the waits between the tries of a read that keeps answering 503. */
const RETRIES_OVER_MS = 10_000

interface Part {
  name: string
  /** The part's own route; the combined answer carries what this route answers. */
  route: string
  single: string
  /** The part's body that allows what `allowed` asks for, and the one that refuses it. */
  granted: unknown
  refused: unknown
  /** Puts an answer that allows it on show, as an earlier read would have. */
  showAllowed: () => void
  allowed: () => boolean
}

const workspaceList = (capabilities: unknown) => ({ workspaces: [{ workspace_id: 'ws_default', is_default: true, capabilities }] })

const PARTS: Part[] = [
  {
    name: 'user', route: 'GET /auth/me', single: 'GET /auth/me',
    granted: authMeBody('alice', adminSystem()), refused: authMeBody('alice', nobodySystem()),
    showAllowed: () => { setSystemCapabilities(parseCapabilities(adminSystem())) },
    allowed: () => systemCan('system.settings.manage'),
  },
  {
    name: 'project', route: 'GET /api/v1/projects/:id/capabilities', single: 'GET /api/v1/projects/p1/capabilities',
    granted: { capabilities: developerProject() }, refused: { capabilities: viewerProject() },
    showAllowed: () => { setProjectCapabilities('p1', parseCapabilities(developerProject())) },
    allowed: () => projectCan('p1', 'project.run'),
  },
  {
    name: 'workspace', route: 'GET /api/v1/workspaces', single: 'GET /api/v1/workspaces',
    granted: workspaceList(wireBlock(WORKSPACE_ACTIONS, 'workspace_admin')),
    refused: workspaceList(wireBlock(WORKSPACE_ACTIONS, 'member', { 'workspace.project.create': { reason: 'role_limit' } })),
    showAllowed: () => { grantNewProject(true) },
    allowed: () => newProjectDecision().allowed,
  },
]

const allowedParts = () => PARTS.filter((part) => part.allowed()).map((part) => part.name)
const ALL = PARTS.map((part) => part.name)
const without = (name: string) => ALL.filter((other) => other !== name)

// Everything on show is refused; the server now allows all of it.
beforeEach(() => {
  resetCapabilities()
  setCurrentUser({ username: 'alice', email: null, isAdmin: false })
  setSystemCapabilities(parseCapabilities(nobodySystem()))
  setProjectCapabilities('p1', parseCapabilities(viewerProject()))
  grantNewProject(false)
  for (const part of PARTS) apiFake.on(part.route, apiFake.ok(part.granted))
})

describe('the parts of one permission round', () => {
  it('brings the user, the project and the workspace in one request without a single read', async () => {
    expect(allowedParts()).toEqual([])
    await refreshCapabilities()
    await settle()
    expect(allowedParts()).toEqual(ALL)
    expect(apiFake.sequence()).toEqual([ROUND])
    expect(apiFake.requests[0]?.query).toEqual({ capability_project: 'p1', workspaces: 'true' })
  })

  it.each(PARTS)('takes the other parts at once while the $name part is late', async ({ name, route, granted }) => {
    const late = apiFake.hold()
    apiFake.on(route, late.reply)
    const round = refreshCapabilities()
    await waitUntil(() => { expect(allowedParts()).toEqual(without(name)) })
    late.release(apiFake.ok(granted))
    await round
    expect(allowedParts()).toEqual(ALL)
    expect(apiFake.sequence()).toEqual([ROUND])
  })

  it.each(PARTS)('keeps the answer on show for a failed $name part and reads only that part singly', async ({ name, route, single, refused, showAllowed }) => {
    // Only the part that fails is allowed on show, so an answer that was dropped would show.
    showAllowed()
    expect(allowedParts()).toEqual([name])
    const reread = apiFake.hold()
    apiFake.on(route, serverError(), reread.reply) // the round's part, then the part's own read
    void refreshCapabilities()
    await waitUntil(() => { expect(apiFake.sequence()).toEqual([ROUND, single]) })
    expect(allowedParts()).toEqual(ALL) // the other parts from the round, the failed one still as it was
    reread.release(apiFake.ok(refused))
    await waitUntil(() => { expect(allowedParts()).toEqual(without(name)) })
    expect(apiFake.sequence()).toEqual([ROUND, single])
  })
})

describe('a permission round that fails as a whole', () => {
  it('goes back to the single reads when the server does not have the combined route', async () => {
    apiFake.on(ROUND, notFound())
    void refreshCapabilities()
    await waitUntil(() => { expect(allowedParts()).toEqual(ALL) })
    const [first, ...singles] = apiFake.sequence()
    expect(first).toBe(ROUND)
    expect(singles.sort()).toEqual(PARTS.map((part) => part.single).sort())
  })

  it.each([
    ['500', serverError()],
    ['503', serviceUnavailable()],
  ])('keeps the answers on show and reads nothing singly after a %s', async (_status, reply) => {
    const clock = fakeClock()
    fixedRandom(0)
    // What is on show is allowed here, so an answer that was dropped would show.
    for (const part of PARTS) part.showAllowed()
    const route = apiFake.on(ROUND, reply)
    const round = refreshCapabilities()
    await clock.advance(RETRIES_OVER_MS)
    await round
    expect(allowedParts()).toEqual(ALL)
    expect(route.requests.length).toBeGreaterThan(0)
    expect(apiFake.sequence().filter((line) => PARTS.some((part) => part.single === line))).toEqual([])
    await restoreConnection(clock)
  })
})
