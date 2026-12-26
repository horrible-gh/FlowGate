/**
 * The Designer's left Project Explorer and its list request: with no current Project it reads nothing and only
 * guides to the project window; the Project is current only after Open, which reads the tree once.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { loadCurrentUser, setCurrentUser, useCurrentUser } from '@/core/auth/currentUser'
import { ProjectDialog, useProjectStore } from '@/features/project'
import ProjectExplorer from '@/features/project/explorer/ProjectExplorer.vue'
import { projectWindowUi } from '@/features/project/windowState'
import { refreshCapabilities, resetCapabilities } from '@shared/permissions/capabilities'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { rawNode, treeBody } from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

const PROJECT = 'opa1128'
const TREE = [
  rawNode({ id: `project:${PROJECT}`, parent_id: null, node_type: 'project', label: 'OPA 1128' }),
  rawNode({ id: `module:${PROJECT}:ui`, parent_id: `project:${PROJECT}`, node_type: 'module', label: 'ui', title: 'UI' }),
  rawNode({ id: `${PROJECT}.ui.0001`, parent_id: `module:${PROJECT}:ui`, node_type: 'group', label: 'Explorer', number: '0001' }),
]
const ME = {
  username: 'viewer1128',
  email: null,
  is_admin: false,
  capabilities: { role: null, sources: [], actions: { 'system.settings.manage': { allowed: false, reason: 'system_admin_only' } } },
  teams: [],
  projects: [{ project_id: PROJECT, role: 'role_viewer', sources: ['direct'], grants: { direct: 'role_viewer' } }],
}

const calls = (path: string) => apiFake.requests.filter((request) => request.path === path).length
const treeCalls = () => calls(`/api/v1/projects/${PROJECT}/groups/tree`)
const treeLabels = (w: { findAll: (selector: string) => { text: () => string }[] }) =>
  w.findAll('[data-test="project-explorer-label"]').map((l) => l.text())

beforeEach(() => {
  resetCapabilities()
  apiFake.on('* /*', notFound())
  apiFake.on('GET /auth/me', apiFake.ok(ME))
  apiFake.on('GET /api/v1/projects/:project/groups/tree', apiFake.ok(treeBody(TREE)))
  apiFake.on('GET /api/v1/projects/:project/capabilities', apiFake.ok({ capabilities: { role: 'role_viewer', sources: [], actions: {} } }))
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [{ project_id: PROJECT, project_name: 'OPA 1128', description: '', is_active: 1, modules: [] }] }))
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ workspaces: [] }))
})

afterEach(() => {
  projectWindowUi.open = false
  setCurrentUser(null)
})

describe('Designer left Project Explorer: list request on entry and after Open', () => {
  it('sends no list or tree request before a Project is opened (entry rule)', async () => {
    const { wrapper } = await mountApp(ProjectExplorer)
    await settle(3)
    expect(apiFake.requests).toEqual([])
    expect(wrapper.findAll('[data-explorer-row]')).toHaveLength(0)
  })

  it("the guide's [Open project] opens the project window, and Open there reads the tree once", async () => {
    // The Designer's left panel next to the app's single ProjectDialog.
    const Host = defineComponent({ setup: () => () => [h(ProjectExplorer), h(ProjectDialog)] })
    const { wrapper } = await mountApp(Host)
    await settle(3)
    const store = useProjectStore()

    // Entry: the guide and the button; no list and no tree request, no window yet.
    expect(wrapper.get('[data-test="project-explorer-no-project"]').text()).toContain('프로젝트를 여세요')
    expect(wrapper.get('[data-test="project-explorer-open-project"]').text()).toBe('프로젝트 열기')
    expect(wrapper.findAll('[data-explorer-row]')).toHaveLength(0)
    expect(calls('/api/v1/projects')).toBe(0)
    expect(treeCalls()).toBe(0)
    expect(store.dialogOpen).toBe(false)
    expect(document.querySelector('[data-test="project-window"]')).toBeNull()

    // The button opens the existing project window (the taskbar's form); the window reads the list once.
    await wrapper.get('[data-test="project-explorer-open-project"]').trigger('click')
    await settle(3)
    expect(store.dialogOpen).toBe(true)
    expect(store.dialogAsWindow).toBe(true)
    expect(document.querySelector('[data-test="project-window"]')).not.toBeNull()
    expect(document.querySelectorAll('[data-test="project-window"] .project-row')).toHaveLength(1)
    expect(calls('/api/v1/projects')).toBe(1)
    expect(treeCalls()).toBe(0)

    // The row's [열기]: the window closes, the tree is read exactly once and replaces the guide.
    ;(document.querySelector(`[data-project-id="${PROJECT}"] .project-row-open`) as HTMLButtonElement).click()
    await settle(3)
    expect(store.currentProjectId).toBe(PROJECT)
    expect(store.dialogOpen).toBe(false)
    expect(treeCalls()).toBe(1)
    expect(calls('/api/v1/projects')).toBe(1)
    expect(wrapper.find('[data-test="project-explorer-no-project"]').exists()).toBe(false)
    expect(treeLabels(wrapper)).toEqual(['OPA 1128', 'UI'])
    expect(wrapper.find('[data-explorer-row][aria-selected="true"]').exists()).toBe(true)
  })

  it('reads the tree once after Open, fills it, and a same-person /auth/me re-read does not read it again', async () => {
    await loadCurrentUser()
    const firstUser = useCurrentUser().user.value
    expect(firstUser?.username).toBe('viewer1128')

    const { wrapper } = await mountApp(ProjectExplorer)
    await settle(3)
    expect(treeCalls()).toBe(0)

    // Open in the project window: the Project becomes current and the one-shot explicit-open signal is raised.
    const store = useProjectStore()
    store.setCurrentProject({ id: PROJECT, name: 'OPA 1128', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [] })
    store.requestExplicitOpen(PROJECT)
    await settle(3)

    expect(treeCalls()).toBe(1)
    expect(treeLabels(wrapper)).toEqual(['OPA 1128', 'UI'])
    expect(wrapper.find('[data-explorer-row][aria-selected="true"]').exists()).toBe(true)

    // Permission rounds that carry the same /auth/me answer: the user object is kept.
    const roundsBefore = calls('/api/v1/me/capabilities')
    await refreshCapabilities()
    await settle(3)
    await refreshCapabilities()
    await settle(3)
    expect(calls('/api/v1/me/capabilities')).toBe(roundsBefore + 2)
    expect(calls('/auth/me')).toBe(1)
    expect(useCurrentUser().user.value).toBe(firstUser)
    expect(treeCalls()).toBe(1)
    expect(calls('/api/v1/projects')).toBe(0)
    expect(treeLabels(wrapper)).toEqual(['OPA 1128', 'UI'])
  })
})
