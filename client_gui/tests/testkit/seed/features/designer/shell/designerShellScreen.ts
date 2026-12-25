// The Designer shell on screen: the Vue Flow environment jsdom lacks, the replies of the project tree, git status and the
// badge reads the header makes, and the Explorer clicks that open a Flow.
import { mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h, nextTick } from 'vue'
import { onTestFinished } from 'vitest'
import { DesignerShell } from '@/features/designer'
import { useProjectStore, type Project } from '@/features/project'
import { SettingsWindows } from '@/features/settings'
import i18n from '@shared/i18n'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

/** A project the way the project store keeps it. */
export function shellProject(id: string, name: string): Project {
  return { id, name, description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [] }
}

/** One node of the group tree read, with the empty fields the server sends. */
export function groupNode(partial: Record<string, unknown>) {
  return { type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial }
}

/** The group tree of the projects `p` (Alpha: module ui with Designer v0.2 and Canvas) and `q` (Beta: module m). */
export const PROJECT_TREES: Record<string, unknown[]> = {
  p: [
    groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
    groupNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
    groupNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer v0.2', number: '0001' }),
    groupNode({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
  ],
  q: [
    groupNode({ id: 'project:q', parent_id: null, node_type: 'project', label: 'Beta' }),
    groupNode({ id: 'module:q:m', parent_id: 'project:q', node_type: 'module', label: 'm' }),
    groupNode({ id: 'q.m.0001', parent_id: 'module:q:m', node_type: 'group', label: 'Beta Flow', number: '0001' }),
  ],
}

/** The file tree of a Flow branch: `src/app.ts`. */
export const FILE_NODES = [
  { id: 'n:src', parent_id: null, type: 'folder', name: 'src', label: 'src', path: 'src', permissions: ['read'] },
  { id: 'n:src/app.ts', parent_id: 'n:src', type: 'file', name: 'app.ts', label: 'app.ts', path: 'src/app.ts', permissions: ['read'] },
]

export interface ShellProjectReplies {
  /** Group tree nodes by project id; defaults to `PROJECT_TREES`. */
  trees?: Record<string, unknown[]>
  /** File tree nodes of a Flow branch; defaults to `FILE_NODES`. */
  fileNodes?: unknown[]
}

/**
 * Register the replies the shell reads for any project: group tree, git status, the file tree and changes of a Flow
 * branch, and the badge reads of the header (no AI activity, no open questions). It registers no Flow canvas read; add
 * `flowCanvasReplies()` or a reply of your own for that.
 */
export function serveShellProject(replies: ShellProjectReplies = {}): void {
  const trees = replies.trees ?? PROJECT_TREES
  apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) =>
    apiFake.ok({ data: { nodes: trees[decodeURIComponent(request.path.split('/')[4] ?? '')] ?? [] } }))
  apiFake.on('GET /api/v1/projects/:project/git/status',
    apiFake.ok({ ok: true, status: { enabled: true, base_branch: 'v0.2', base_branch_configured: true, slots: [] } }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/tree',
    apiFake.ok({ data: { branch: 'flow', commit: 'c0ffee', nodes: replies.fileNodes ?? FILE_NODES } }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/changes', (request) => apiFake.ok({
    data: {
      group_id: decodeURIComponent(request.path.split('/')[7] ?? ''),
      branch: 'flow',
      commit: 'c0ffee',
      base_branch: request.query.base ?? 'v0.2',
      changes: [],
    },
  }))
  apiFake.on('GET /api/v1/ai-invoke/active', (request) => apiFake.ok({ ok: true, active: false, group_id: request.query.group_id }))
  apiFake.on('GET /api/v1/ai-invoke/project-activity', apiFake.ok({ ok: true, flows: [] }))
  apiFake.on('GET /api/v1/ai-invoke/active-all', apiFake.ok({ runs: [], paused: [] }))
  apiFake.on('GET /api/v1/ai-invoke/flow-activity', apiFake.ok({ ok: true, runs: [], flows: [] }))
  apiFake.on('GET /api/v1/q', apiFake.ok({ ok: true, items: [] }))
}

/**
 * The environment Vue Flow needs in jsdom: a resize observer the test controls, every element 800 wide and 600 high
 * (offset size only), and the pane above the nodes. Everything is put back when the test ends.
 */
export function canvasEnvironment(): ResizeObserverFake {
  const observers = resizeObserverFake()
  const names = ['offsetWidth', 'offsetHeight'] as const
  const originals = names.map((name) => Object.getOwnPropertyDescriptor(HTMLElement.prototype, name))
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 800 })
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, get: () => 600 })
  const paneStyle = document.createElement('style')
  paneStyle.textContent = '.vue-flow__pane { z-index: 1; }'
  document.head.appendChild(paneStyle)
  onTestFinished(() => {
    names.forEach((name, index) => {
      const original = originals[index]
      if (original) Object.defineProperty(HTMLElement.prototype, name, original)
      else delete (HTMLElement.prototype as unknown as Record<string, unknown>)[name]
    })
    paneStyle.remove()
  })
  return observers
}

/**
 * Mount the real Designer shell for a project that is already the current one (`null`: no current project), with the
 * settings windows the App mounts beside it. Wait until the first reads are answered.
 */
export async function mountDesignerShell(projectId: string | null = 'p', locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  const Host = defineComponent({
    setup() {
      if (projectId) useProjectStore().setCurrentProject(shellProject(projectId, projectId === 'p' ? 'Alpha' : 'Beta'))
      return () => h(DesignerShell)
    },
  })
  const { wrapper, pinia } = await mountApp(Host, { locale })
  mount(SettingsWindows, { attachTo: document.body, global: { plugins: [pinia, i18n] } })
  await settle(6)
  return wrapper
}

/** The element with the `data-test` attribute; fails when it is not on the screen. */
export const byTest = (wrapper: VueWrapper, test: string) => wrapper.get(`[data-test="${test}"]`)

/** The names of the open Flow tabs. */
export const tabNames = (wrapper: VueWrapper): string[] =>
  wrapper.findAll('[data-test="designer-flow-tab"] [role="tab"]').map((tab) => tab.text())

/** The selected Flow tab, or an empty wrapper when none is selected. */
export const activeTab = (wrapper: VueWrapper) =>
  wrapper.find('[data-test="designer-flow-tab"] [role="tab"][aria-selected="true"]')

/** Whether the element is not hidden by `display: none`. */
export const isShown = (element: Element): boolean => (element as HTMLElement).style.display !== 'none'

/** The clickable row of the Project Explorer with this label. */
export function explorerRow(wrapper: VueWrapper, label: string) {
  const found = wrapper
    .findAll('[data-explorer-row]')
    .find((row) => row.find('[data-test="project-explorer-label"]').text() === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found.find('.explorer-row')
}

/** A real browser double click on an Explorer row: click(detail=1), click(detail=2), dblclick. */
export async function doubleClick(wrapper: VueWrapper, label: string): Promise<void> {
  for (const [type, detail] of [['click', 1], ['click', 2], ['dblclick', 2]] as const) {
    explorerRow(wrapper, label).element.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail }))
    await nextTick()
  }
  await settle(6)
}

/** Open the Flow named Canvas of the first module of Alpha. */
export async function activateCanvas(wrapper: VueWrapper): Promise<void> {
  await doubleClick(wrapper, 'UI 개선')
  await doubleClick(wrapper, 'Canvas')
}

/** Switch the left dock to the explorer mode with this tab label. */
export async function selectMode(wrapper: VueWrapper, label: string): Promise<void> {
  const tab = wrapper.findAll('[data-test="designer-explorer-mode-tabs"] [role="tab"]').find((button) => button.text() === label)
  if (!tab) throw new Error(`tab not rendered: ${label}`)
  await tab.trigger('click')
  await settle(6)
}
