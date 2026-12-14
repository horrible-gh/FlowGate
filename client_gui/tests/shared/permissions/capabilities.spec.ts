import { beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope } from 'vue'
import {
  anyProjectCan,
  ensureProjectCapabilityList,
  invalidateCapabilities,
  loadProjectCapabilities,
  newProjectDecision,
  onCapabilitiesInvalidated,
  parseCapabilities,
  projectCan,
  projectRefusal,
  setSystemCapabilities,
  systemCan,
  useCapabilities,
} from '@shared/permissions/capabilities'
import { reportForbidden } from '@shared/permissions/forbidden'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  grantNewProject,
  grantProject,
  grantSystemAdmin,
  grantSystemNothing,
  resetCapabilities,
  wireBlock,
} from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The screens read one store of the server's capability answers. Only the network is replaced; the answer shapes are the server's.

const PROJECT_CAPABILITIES = 'GET /api/v1/projects/:id/capabilities'

/** A reply that never comes: the read stays open for the whole test. */
const never = () => apiFake.hold().reply

beforeEach(() => {
  resetCapabilities()
})

describe('parseCapabilities', () => {
  it('reads allowed, reason, minimum role, rule and the sources', () => {
    const block = parseCapabilities({
      role: 'role_viewer',
      sources: [{ kind: 'team', role: 'role_viewer', name: 'QA' }, { kind: 'none' }],
      actions: {
        'project.view': { allowed: true },
        'project.run': { allowed: false, reason: 'role_limit', minimum_role: 'role_developer' },
        'project.document.update': { allowed: false, reason: 'context_rule', rule: 'document_editable' },
      },
    })!
    expect(block.role).toBe('role_viewer')
    expect(block.sources).toEqual([{ kind: 'team', role: 'role_viewer', teamName: 'QA' }, { kind: 'none', role: null, teamName: null }])
    expect(block.actions['project.view']).toMatchObject({ allowed: true, reason: null })
    expect(block.actions['project.run']).toMatchObject({ allowed: false, reason: 'role_limit', minimumRole: 'role_developer' })
    expect(block.actions['project.document.update']).toMatchObject({ allowed: false, reason: 'context_rule', rule: 'document_editable' })
  })

  it('gives null for anything that is not a block instead of a guess', () => {
    for (const bad of [null, undefined, 'x', 3, [], {}, { actions: 'x' }, { role: 'role_admin' }]) expect(parseCapabilities(bad)).toBeNull()
  })

  it('refuses an action that says allowed false without a reason', () => {
    expect(parseCapabilities({ actions: { 'project.run': { allowed: false } } })!.actions['project.run']).toMatchObject({ allowed: false, reason: 'role_limit' })
  })
})

describe('system block', () => {
  it('allows nothing until the server has answered', () => {
    expect(systemCan('system.user.read')).toBe(false)
  })

  it('reads the action the server allowed one at a time without looking at a role', () => {
    setSystemCapabilities(parseCapabilities(wireBlock(['system.user.read', 'system.settings.manage'], null, { 'system.settings.manage': { reason: 'system_admin_only' } })))
    expect(systemCan('system.user.read')).toBe(true)
    expect(systemCan('system.settings.manage')).toBe(false)
    expect(systemCan('system.user.create')).toBe(false)
  })

  it('matches the two kinds of person with the grant helpers', () => {
    grantSystemAdmin()
    expect(systemCan('system.user.disable')).toBe(true)
    grantSystemNothing()
    expect(systemCan('system.user.disable')).toBe(false)
  })
})

describe('project block', () => {
  it('is false for projectCan and null for projectRefusal while nothing is known, so a missing answer does not turn a button off', async () => {
    const pending = apiFake.hold()
    apiFake.on(PROJECT_CAPABILITIES, pending.reply)
    expect(projectCan('p1', 'project.run')).toBe(false)
    expect(projectRefusal('p1', 'project.run')).toBeNull()
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects/p1/capabilities'])
    const read = loadProjectCapabilities('p1')
    pending.release(serverError())
    await read
  })

  it('gives a known no as a refusal with its reason and a known yes as none', () => {
    grantProject('p1', 'role_viewer', { 'project.run': { reason: 'role_limit', minimum_role: 'role_developer' } })
    expect(projectRefusal('p1', 'project.run')).toMatchObject({ allowed: false, reason: 'role_limit', minimumRole: 'role_developer' })
    expect(projectRefusal('p1', 'project.view')).toBeNull()
    expect(projectCan('p1', 'project.view')).toBe(true)
    expect(projectCan('p1', 'project.run')).toBe(false)
  })

  it('asks for the capabilities of a project once at a time and remembers the answer', async () => {
    apiFake.on(PROJECT_CAPABILITIES, apiFake.ok({ project_id: 'p 1', capabilities: wireBlock(['project.run'], 'role_developer') }))
    await Promise.all([loadProjectCapabilities('p 1'), loadProjectCapabilities('p 1')])
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'GET', path: '/api/v1/projects/p%201/capabilities' })
    expect(projectCan('p 1', 'project.run')).toBe(true)
    await loadProjectCapabilities('p 1')
    await settle()
    expect(apiFake.requests).toHaveLength(1)
  })

  it('treats a failed read as not known instead of refused', async () => {
    apiFake.on(PROJECT_CAPABILITIES, serverError())
    await loadProjectCapabilities('p1')
    expect(apiFake.requests).toHaveLength(1)
    expect(projectRefusal('p1', 'project.run')).toBeNull()
    expect(projectCan('p1', 'project.run')).toBe(false)
  })

  it('asks for the project it is given and follows it', async () => {
    apiFake.on(PROJECT_CAPABILITIES, apiFake.ok({ capabilities: wireBlock(['project.run', 'project.git.write'], 'role_reviewer', { 'project.run': { reason: 'role_limit', minimum_role: 'role_developer' } }) }))
    const scope = effectScope()
    const caps = scope.run(() => useCapabilities(() => 'p9'))!
    expect(caps.ready.value).toBe(false)
    await waitUntil(() => { expect(caps.ready.value).toBe(true) })
    expect(apiFake.requests[0]).toMatchObject({ path: '/api/v1/projects/p9/capabilities' })
    expect(caps.role.value).toBe('role_reviewer')
    expect(caps.can('project.git.write')).toBe(true)
    expect(caps.refusal('project.run')).toMatchObject({ reason: 'role_limit' })
    expect(caps.refusal('project.git.write')).toBeNull()
    scope.stop()
  })
})

describe('invalidation after permissions may have changed', () => {
  it('drops every project answer so the next read asks the server again and tells the listeners', async () => {
    const heard = vi.fn()
    const off = onCapabilitiesInvalidated(heard)
    grantProject('p1', 'role_viewer', { 'project.run': { reason: 'role_limit' } })
    expect(projectRefusal('p1', 'project.run')).not.toBeNull()
    apiFake.on(PROJECT_CAPABILITIES, apiFake.ok({ capabilities: wireBlock(['project.run'], 'role_developer') }))
    invalidateCapabilities()
    expect(heard).toHaveBeenCalledTimes(1)
    expect(projectRefusal('p1', 'project.run')).toBeNull() // asks again, no old answer is left
    await waitUntil(() => { expect(projectCan('p1', 'project.run')).toBe(true) })
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects/p1/capabilities'])
    off()
  })

  it('drops an answer that arrives after an invalidation because it belongs to an older question', async () => {
    const older = apiFake.hold()
    apiFake.on(PROJECT_CAPABILITIES, older.reply, never())
    const first = loadProjectCapabilities('p1')
    invalidateCapabilities()
    older.release(apiFake.ok({ capabilities: wireBlock(['project.run'], 'role_admin') }))
    await first
    expect(projectCan('p1', 'project.run')).toBe(false)
  })

  it('invalidates on a 403 from any request, once per burst', async () => {
    const heard = vi.fn()
    const off = onCapabilitiesInvalidated(heard)
    reportForbidden('/api/v1/x', 'no', { silent: true })
    reportForbidden('/api/v1/y', 'no', { silent: true })
    reportForbidden('/api/v1/z', 'no', { silent: true })
    await settle()
    expect(heard).toHaveBeenCalledTimes(1)
    off()
  })
})

describe('lists with their own blocks', () => {
  it('reads the project list once and fills each project from its row', async () => {
    apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [
      { project_id: 'a', capabilities: wireBlock(['project.settings.read'], 'role_admin') },
      { project_id: 'b', capabilities: wireBlock(['project.settings.read'], 'role_viewer', { 'project.settings.read': { reason: 'role_limit' } }) },
    ] }))
    await Promise.all([ensureProjectCapabilityList(), ensureProjectCapabilityList()])
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'GET', path: '/api/v1/projects', query: { status: 'active' } })
    expect(projectCan('a', 'project.settings.read')).toBe(true)
    expect(projectCan('b', 'project.settings.read')).toBe(false)
    expect(anyProjectCan('project.settings.read')).toBe(true)
    expect(anyProjectCan('project.settings.edit')).toBe(false)
  })

  it('follows the default workspace for a new project and does not know until the list is in', async () => {
    apiFake.on('GET /api/v1/workspaces', never())
    expect(newProjectDecision()).toMatchObject({ allowed: false, reason: 'unknown' })
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/workspaces'])
    grantNewProject(true)
    expect(newProjectDecision().allowed).toBe(true)
    grantNewProject(false)
    expect(newProjectDecision()).toMatchObject({ allowed: false, reason: 'role_limit' })
  })
})
