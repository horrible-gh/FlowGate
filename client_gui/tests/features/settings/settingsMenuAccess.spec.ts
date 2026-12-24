import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { loadSettingsAccess, resetSettingsAccess } from '@/features/settings/capabilities'
import { useSettingsMenu } from '@/features/settings/settingsMenu'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { block, callLog, serveAccessLists, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

const SYSTEM_ACTIONS = ['system.settings.read', 'system.settings.manage', 'system.user.read', 'system.user.create', 'system.user.update', 'system.user.disable', 'system.user.assign_admin', 'system.workspace.create']
const WORKSPACE_ACTIONS = ['workspace.view', 'workspace.member.manage', 'workspace.team.manage', 'workspace.admin', 'workspace.project.create']

const ADMIN = { username: 'admin', email: null, isAdmin: true, capabilities: block(SYSTEM_ACTIONS, SYSTEM_ACTIONS) }
const PROJECT_ADMIN = { username: 'pa', email: null, isAdmin: false, capabilities: block(SYSTEM_ACTIONS, []) }

registerAppMessages(i18n)

/** The workspace and project lists answered for this person: `workspaceAllowed` and `projectAllowed` are the actions they may do. */
function serve(workspaceAllowed: string[], projectAllowed: string[], workspaces = 1) {
  serveAccessLists(
    Array.from({ length: workspaces }, (_, i) => ({
      workspace_id: `w${i + 1}`, name: `WS ${i + 1}`, status: 'active', is_default: i === 0, member_count: 1, project_count: 1, ai_policy_mode: 'off',
      owner: null, my_role: 'member', can_manage: false, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, workspaceAllowed),
    })),
    [
      { project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: block(['project.settings.read', 'project.member.read', 'project.member.manage'], projectAllowed) },
      { project_id: '__SYSTEM__', project_name: 'sys', is_active: 1 },
    ],
  )
}

const Probe = defineComponent({
  setup() {
    const menu = useSettingsMenu()
    return () => h('ul', menu.value.map((page) => h('li', { 'data-page': `${page.scope}:${page.key}`, 'data-path': page.path, 'data-label': page.labelKey })))
  },
})

/** Mounts the menu on the settings route and lets the two lists answer. */
async function render() {
  const { wrapper } = await mountApp(Probe, { route: '/settings', routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()] })
  await settle(3)
  return wrapper
}
const pages = (w: Awaited<ReturnType<typeof render>>) => w.findAll('li').map((li) => li.attributes('data-page'))
const listReads = () => callLog().filter((call) => /^GET \/api\/v1\/(workspaces|projects)/.test(call))

describe('the settings menu', () => {
  beforeEach(() => {
    i18n.global.locale.value = 'ko'
    resetSettingsAccess()
    setCurrentUser(null)
  })
  afterEach(() => {
    resetSettingsAccess()
    setCurrentUser(null)
  })

  it('a system administrator sees every scope', async () => {
    serve(WORKSPACE_ACTIONS, ['project.settings.read', 'project.member.read', 'project.member.manage'], 2)
    setCurrentUser(ADMIN)
    const w = await render()
    expect(pages(w)).toEqual([
      'me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security',
      'manage:users', 'manage:teams', 'manage:workspace', 'project:project',
      'system:general', 'system:connection', 'system:keys', 'system:logs', 'system:voice', 'system:tools', 'system:work', 'system:commands', 'system:env', 'system:agents',
    ])
    expect(w.get('[data-page="manage:workspace"]').attributes('data-path')).toBe('/settings/workspaces') // two workspaces: the list
  })

  it('a project administrator who may only view the workspace sees the me scope and the project screen', async () => {
    serve(['workspace.view'], ['project.settings.read', 'project.member.read', 'project.member.manage'])
    setCurrentUser(PROJECT_ADMIN)
    const w = await render()
    expect(pages(w)).toEqual(['me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security', 'project:project'])
  })

  it('a view-only member is not offered the workspace settings entry', async () => {
    serve(['workspace.view'], ['project.member.read'])
    setCurrentUser(PROJECT_ADMIN)
    const w = await render()
    expect(pages(w)).not.toContain('manage:workspace')
    expect(pages(w).some((page) => page?.startsWith('manage:'))).toBe(false)
  })

  it('a workspace manager with one workspace gets the workspace settings entry directly', async () => {
    serve(['workspace.view', 'workspace.member.manage'], ['project.member.read'])
    setCurrentUser(PROJECT_ADMIN)
    const w = await render()
    expect(pages(w)).toContain('manage:workspace')
    const entry = w.get('[data-page="manage:workspace"]')
    expect(entry.attributes('data-path')).toBe('/settings/workspaces/w1')
    expect(entry.attributes('data-label')).toBe('gui.settings.manage_nav.workspace_settings')
  })

  it('system.user.read alone offers the users entry and nothing of the system scope', async () => {
    serve(['workspace.view'], [])
    setCurrentUser({ ...PROJECT_ADMIN, capabilities: block(SYSTEM_ACTIONS, ['system.user.read']) })
    const w = await render()
    expect(pages(w)).toEqual(['me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security', 'manage:users'])
    expect(w.get('[data-page="manage:users"]').attributes('data-path')).toBe('/settings/manage/users')
  })

  it('without system.user.read there is no users entry, even for a person who manages workspace members', async () => {
    serve(['workspace.view', 'workspace.member.manage'], ['project.member.read'])
    setCurrentUser(PROJECT_ADMIN)
    const w = await render()
    expect(pages(w)).not.toContain('manage:users')
    expect(pages(w)).toContain('manage:teams')
  })

  it('system.settings.manage without being an administrator does not offer teams', async () => {
    serve(['workspace.view'], ['project.member.read'])
    setCurrentUser({ ...PROJECT_ADMIN, capabilities: block(SYSTEM_ACTIONS, ['system.settings.manage']) })
    expect(pages(await render())).not.toContain('manage:teams')
  })

  it('a person who may manage workspace members sees teams', async () => {
    serve(['workspace.view', 'workspace.member.manage'], ['project.member.read'])
    setCurrentUser(PROJECT_ADMIN)
    expect(pages(await render())).toContain('manage:teams')
  })

  it('a non-member sees the me scope only, because the lists are empty', async () => {
    serveAccessLists([], [])
    setCurrentUser(PROJECT_ADMIN)
    expect(pages(await render())).toEqual(['me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security'])
  })

  it('a failed read of the lists offers nothing beyond the me scope', async () => {
    serveAccessLists('refused', [])
    setCurrentUser(PROJECT_ADMIN)
    expect(pages(await render())).toEqual(['me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security'])
  })

  it('an older server keeps the old menu and reads no lists', async () => {
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    const w = await render()
    expect(pages(w)).toEqual(['me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security', 'manage:users', 'project:project', 'system:general', 'system:connection', 'system:keys', 'system:logs', 'system:voice', 'system:tools', 'system:work', 'system:commands', 'system:env', 'system:agents'])
    expect(listReads()).toEqual([])
    resetSettingsAccess()
    setCurrentUser({ username: 'kim', email: null, isAdmin: false })
    expect(pages(await render())).toEqual(['me:account', 'me:theme', 'me:agents', 'me:card_run', 'me:security'])
  })

  it('the two lists are read once however many menus ask', async () => {
    serve(['workspace.view'], ['project.member.read'])
    setCurrentUser(PROJECT_ADMIN)
    await render()
    await render()
    await loadSettingsAccess()
    expect(listReads().filter((call) => call.startsWith('GET /api/v1/workspaces'))).toHaveLength(1)
    expect(listReads().filter((call) => call === 'GET /api/v1/projects?status=all')).toHaveLength(1)
    expect(listReads().filter((call) => call === 'GET /api/v1/projects?status=active')).toHaveLength(1)
  })
})
