import { beforeEach, describe, expect, it } from 'vitest'
import { postRequest } from '@shared/api'
import { setCurrentUser, loadCurrentUser, useCurrentUser } from '@/core/auth/currentUser'
import { fetchActiveProjects } from '@/features/project/api'
import {
  ensureWorkspaceCapabilityList,
  invalidateCapabilities,
  loadProjectCapabilities,
  newProjectDecision,
  parseCapabilities,
  projectCan,
  refreshCapabilities,
  setProjectCapabilities,
  setSystemCapabilities,
  startCapabilityRead,
  systemCan,
} from '@shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { adminSystem, authMeBody, developerProject, nobodySystem, projectRow, viewerProject } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// Every path that publishes a capability answer (/auth/me, the project list, a project's own capabilities, the workspace
// list) belongs to the session that asked and to the order the reads were started in: an answer that leaves before a
// sign-out or an account switch cannot fill the next session's store, and two answers that arrive in the wrong order
// leave the newer one's.

const ME = 'GET /auth/me'
const PROJECT_LIST = 'GET /api/v1/projects'
const PROJECT_CAPABILITIES = 'GET /api/v1/projects/:id/capabilities'

const alice = { username: 'alice', email: null, isAdmin: false }

/** A reply that never comes: a read started after the sign-out stays open for the whole test. */
const never = () => apiFake.hold().reply

/**
 * A settled write makes the next read of the same address start a fresh call instead of joining the one still on the
 * wire. It is marked as background so that it does not start a permission round itself.
 */
async function startFreshReads(): Promise<void> {
  apiFake.on('POST /api/v1/other', apiFake.ok({}))
  await postRequest('/api/v1/other', {}, { background: true } as never)
}

beforeEach(() => {
  setCurrentUser(null)
  resetCapabilities()
})

describe('a read that left before sign-out or an account switch fills nothing', () => {
  it('drops the person and system block of the first /auth/me from the next session', async () => {
    const answer = apiFake.hold()
    apiFake.on(ME, answer.reply)
    const loading = loadCurrentUser()
    setCurrentUser(null) // signed out while /auth/me is still out
    answer.release(apiFake.ok(authMeBody('alice', adminSystem())))
    await loading
    expect(useCurrentUser().user.value).toBeNull()
    expect(systemCan('system.settings.manage')).toBe(false)
    expect(apiFake.sequence()).toEqual(['GET /auth/me'])
  })

  it('drops a background /auth/me answer after an account switch', async () => {
    setCurrentUser(alice)
    setSystemCapabilities(parseCapabilities(nobodySystem()))
    const answer = apiFake.hold()
    apiFake.on(ME, answer.reply, never())
    void refreshCapabilities() // the round carries the /auth/me answer to currentUser
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/me/capabilities'])
    setCurrentUser({ username: 'bob', email: null, isAdmin: false }) // another person signs in on this screen
    expect(systemCan('system.settings.manage')).toBe(false)
    answer.release(apiFake.ok(authMeBody('alice', adminSystem()))) // alice's answer comes late
    await settle()
    expect(useCurrentUser().user.value).toMatchObject({ username: 'bob' })
    expect(systemCan('system.settings.manage')).toBe(false) // alice's administrator block did not come back
  })

  it('keeps the newer answer when a round and a later /auth/me read arrive in the wrong order', async () => {
    setCurrentUser(alice)
    setSystemCapabilities(parseCapabilities(nobodySystem()))
    const older = apiFake.hold()
    const newer = apiFake.hold()
    apiFake.on(ME, older.reply, newer.reply, never())
    void refreshCapabilities() // the round, still out
    await settle()
    invalidateCapabilities() // currentUser reads /auth/me itself
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/me/capabilities', 'GET /auth/me'])
    newer.release(apiFake.ok(authMeBody('alice', adminSystem())))
    await settle()
    expect(systemCan('system.settings.manage')).toBe(true)
    older.release(apiFake.ok(authMeBody('alice', nobodySystem()))) // the older question's answer, late
    await settle()
    expect(systemCan('system.settings.manage')).toBe(true)
  })

  it('does not refill the permission store from a project list that answers after sign-out', async () => {
    const answer = apiFake.hold()
    apiFake.on(PROJECT_LIST, answer.reply)
    apiFake.on(PROJECT_CAPABILITIES, never())
    const listing = fetchActiveProjects()
    resetCapabilities() // sign-out
    answer.release(apiFake.ok({ projects: [projectRow('p1', developerProject())] }))
    const projects = await listing
    expect(projects.map((p) => p.id)).toEqual(['p1']) // the caller still gets its list
    expect(projectCan('p1', 'project.run')).toBe(false) // the store holds none of the earlier person's blocks
  })

  it('keeps the blocks of the newer list when two project lists arrive in the wrong order', async () => {
    const older = apiFake.hold()
    const newer = apiFake.hold()
    apiFake.on(PROJECT_LIST, older.reply, newer.reply)
    const first = fetchActiveProjects()
    await settle()
    await startFreshReads()
    const second = fetchActiveProjects()
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects', 'POST /api/v1/other', 'GET /api/v1/projects'])
    newer.release(apiFake.ok({ projects: [projectRow('p1', developerProject())] }))
    await second
    expect(projectCan('p1', 'project.run')).toBe(true)
    older.release(apiFake.ok({ projects: [projectRow('p1', viewerProject())] }))
    await first
    expect(projectCan('p1', 'project.run')).toBe(true) // the older list's viewer block is dropped
  })

  it('drops a project list answer older than a newer read of one project for that project only', async () => {
    const list = apiFake.hold()
    apiFake.on(PROJECT_LIST, list.reply)
    const listing = fetchActiveProjects()
    setProjectCapabilities('p1', parseCapabilities(developerProject()), startCapabilityRead()) // a newer read of p1
    list.release(apiFake.ok({ projects: [projectRow('p1', viewerProject()), projectRow('p2', viewerProject())] }))
    await listing
    expect(projectCan('p1', 'project.run')).toBe(true)
    expect(projectCan('p2', 'project.view')).toBe(true) // p2 had no newer answer: the list's block is taken
    expect(projectCan('p2', 'project.run')).toBe(false)
  })

  it('fills nothing from a project capabilities answer or a workspace list answer after sign-out', async () => {
    const projectAnswer = apiFake.hold()
    const workspaceAnswer = apiFake.hold()
    apiFake.on(PROJECT_CAPABILITIES, projectAnswer.reply, never())
    apiFake.on('GET /api/v1/workspaces', workspaceAnswer.reply, never())
    const project = loadProjectCapabilities('p1')
    const workspace = ensureWorkspaceCapabilityList()
    resetCapabilities()
    projectAnswer.release(apiFake.ok({ capabilities: developerProject() }))
    workspaceAnswer.release(apiFake.ok({ workspaces: [{ workspace_id: 'w', is_default: true, capabilities: wireBlock(['workspace.project.create'], 'workspace_admin') }] }))
    await Promise.all([project, workspace])
    expect(projectCan('p1', 'project.run')).toBe(false)
    expect(newProjectDecision().allowed).toBe(false)
  })
})
