/**
 * flowgate.v02test.0090 F90-33 (0064-T): the Designer's left Project Explorer and its list request.
 *
 * Report "the left project list is empty and no list request leaves" (F90 chat seq 191). Code trail:
 *  - The explorer reads only the current Project's tree (`projectStore.fetchGroupTree`, ProjectExplorer.vue `load`).
 *    With no current Project, `load` returns before any request — the confirmed v02.0040 entry rule
 *    (DesignerEntrySelection.0039 / ProjectExplorer.0023): no tree until the person presses 열기. Q 659 (o3) adds only
 *    the guide '프로젝트를 여세요' and a [프로젝트 열기] button that opens the existing project window; still no request.
 *  - The current Project is set only by 열기 / Recent / the F5 restore (store.ts), never by a permission round or a
 *    `user` watch, so the F90-28 changes (`publish` keeping the same object, `setSystemCapabilities`, background reads)
 *    sit on no path that starts this read.
 * Mounted with the real ProjectExplorer, project store, currentUser and capability store; only `@shared/api` is mocked.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { ProjectDialog, useProjectStore } from '@/features/project'
import { projectWindowUi } from '@/features/project/windowState'
import { ProjectExplorer } from '@/features/designer'
import { loadCurrentUser, useCurrentUser } from '@/core/auth/currentUser'
import { refreshCapabilities, resetCapabilities } from '@shared/permissions/capabilities'

const getRequest = vi.hoisted(() => vi.fn())
vi.mock('@shared/api', () => ({
  getRequest,
  postRequest: vi.fn(),
  extractApiErrorMessage: (_error: unknown, fallback: string) => fallback,
}))

registerAppMessages(i18n)

const PROJECT = 'opa1128'
const n = (partial: Record<string, unknown>) => ({ type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial })
const TREE = [
  n({ id: `project:${PROJECT}`, parent_id: null, node_type: 'project', label: 'OPA 1128' }),
  n({ id: `module:${PROJECT}:ui`, parent_id: `project:${PROJECT}`, node_type: 'module', label: 'ui', title: 'UI' }),
  n({ id: `${PROJECT}.ui.0001`, parent_id: `module:${PROJECT}:ui`, node_type: 'group', label: 'Explorer', number: '0001' }),
]
const ME = {
  username: 'viewer1128',
  email: null,
  is_admin: false,
  capabilities: { role: null, sources: [], actions: { 'system.settings.manage': { allowed: false, reason: 'system_admin_only' } } },
  teams: [],
  projects: [{ project_id: PROJECT, role: 'role_viewer', sources: ['direct'], grants: { direct: 'role_viewer' } }],
}

function answer(url: string) {
  if (url === '/auth/me') return { data: ME }
  if (url === `/api/v1/projects/${PROJECT}/groups/tree`) return { data: { data: { nodes: TREE } } }
  if (url === `/api/v1/projects/${PROJECT}/capabilities`) return { data: { capabilities: { role: 'role_viewer', sources: [], actions: {} } } }
  if (url === '/api/v1/projects') return { data: { projects: [{ project_id: PROJECT, project_name: 'OPA 1128', description: '', is_active: 1, modules: [] }] } }
  if (url === '/api/v1/workspaces') return { data: { workspaces: [] } }
  return Promise.reject(Object.assign(new Error('not_found'), { response: { status: 404 } }))
}

const calls = (url: string) => getRequest.mock.calls.filter(([u]) => u === url).length
const treeCalls = () => calls(`/api/v1/projects/${PROJECT}/groups/tree`)

let wrapper: VueWrapper<any> | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  resetCapabilities()
  getRequest.mockReset()
  getRequest.mockImplementation(async (url: string) => answer(url))
  i18n.global.locale.value = 'ko'
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  projectWindowUi.open = false
  document.body.innerHTML = ''
})

describe('Designer left Project Explorer: list request on entry and after 열기 (F90-33)', () => {
  it('sends no list or tree request before a Project is opened (v02.0040 entry rule)', async () => {
    wrapper = mount(ProjectExplorer, { attachTo: document.body, global: { plugins: [i18n] } })
    await flushPromises()
    expect(getRequest).not.toHaveBeenCalled()
    expect(wrapper.findAll('[data-explorer-row]')).toHaveLength(0)
  })

  it("the guide's [프로젝트 열기] opens the project window, and 열기 there reads the tree once (Q 659)", async () => {
    // The Designer's left panel next to the app's single ProjectDialog (App.vue mounts it once).
    const Host = defineComponent({ setup: () => () => [h(ProjectExplorer), h(ProjectDialog)] })
    wrapper = mount(Host, { attachTo: document.body, global: { plugins: [i18n] } })
    await flushPromises()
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
    await flushPromises()
    await flushPromises()
    expect(store.dialogOpen).toBe(true)
    expect(store.dialogAsWindow).toBe(true)
    expect(document.querySelector('[data-test="project-window"]')).not.toBeNull()
    expect(document.querySelectorAll('[data-test="project-window"] .project-row')).toHaveLength(1)
    expect(calls('/api/v1/projects')).toBe(1)
    expect(treeCalls()).toBe(0)

    // The row's [열기]: the window closes, the tree is read exactly once and replaces the guide.
    ;(document.querySelector(`[data-project-id="${PROJECT}"] .project-row-open`) as HTMLButtonElement).click()
    await flushPromises()
    await flushPromises()
    expect(store.currentProjectId).toBe(PROJECT)
    expect(store.dialogOpen).toBe(false)
    expect(treeCalls()).toBe(1)
    expect(calls('/api/v1/projects')).toBe(1)
    expect(wrapper.find('[data-test="project-explorer-no-project"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="project-explorer-label"]').map((l) => l.text())).toEqual(['OPA 1128', 'UI'])
    expect(wrapper.find('[data-explorer-row][aria-selected="true"]').exists()).toBe(true)
  })

  it('reads the tree once after 열기, fills it, and a same-person /auth/me re-read does not read it again', async () => {
    await loadCurrentUser()
    const firstUser = useCurrentUser().user.value
    expect(firstUser?.username).toBe('viewer1128')

    wrapper = mount(ProjectExplorer, { attachTo: document.body, global: { plugins: [i18n] } })
    await flushPromises()
    expect(treeCalls()).toBe(0)

    // 열기 in the project window: the Project becomes current and the one-shot explicit-open signal is raised.
    const store = useProjectStore()
    store.setCurrentProject({ id: PROJECT, name: 'OPA 1128', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [] })
    store.requestExplicitOpen(PROJECT)
    await flushPromises()

    expect(treeCalls()).toBe(1)
    const labels = wrapper.findAll('[data-test="project-explorer-label"]').map((l) => l.text())
    expect(labels).toEqual(['OPA 1128', 'UI'])
    expect(wrapper.find('[data-explorer-row][aria-selected="true"]').exists()).toBe(true)

    // Permission rounds that re-read /auth/me with the same answer (F90-28: the user object is kept).
    const meBefore = calls('/auth/me')
    await refreshCapabilities()
    await flushPromises()
    await refreshCapabilities()
    await flushPromises()
    expect(calls('/auth/me')).toBe(meBefore + 2)
    expect(useCurrentUser().user.value).toBe(firstUser)
    expect(treeCalls()).toBe(1)
    expect(calls('/api/v1/projects')).toBe(0)
    expect(wrapper.findAll('[data-test="project-explorer-label"]').map((l) => l.text())).toEqual(['OPA 1128', 'UI'])
  })
})
