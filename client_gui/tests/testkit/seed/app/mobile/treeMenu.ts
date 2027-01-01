// Mounts the mobile Flow picker or Conversation on fake server replies, and reads and drives their row menus (⋯).
import { defineComponent, h, type Component } from 'vue'
import { onTestFinished } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { useMobileContext } from '@/app/mobile/mobileContext'
import { loadCurrentUser, setCurrentUser } from '@/core/auth/currentUser'
import type { projectTreeMenu } from '@/features/designer/contextMenu/projectTreeMenu'
import { contextMenuMessages } from '@/features/designer/contextMenu/messages'
// The screens load these windows on demand; loading them here makes a window open within the turns a spec waits.
import '@/features/designer/contextMenu/attach/DesignerMenuActions.vue'
import '@/features/designer/fileMenu/DesignerFlowCreateDialog.vue'
import '@/features/designer/fileMenu/DesignerGroupCreateDialog.vue'
import '@/features/designer/fileMenu/FlowBaseBranchDialog.vue'
import '@/features/designer/fileMenu/DesignerGroupBaseBranchDialog.vue'
import { useProjectStore } from '@/features/project'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { settle } from '@testkit/time/settle'

const node = (partial: Record<string, unknown>) =>
  ({ type_code: null, number: null, filename: null, has_md: false, md_path: null, ...partial })
const ARCHIVED = { archived: true, archived_at: '2026-01-01T00:00:00Z' }

/** Project Alpha: Groups UI (two Flows and an archived one), API (empty), Old (archived) and the bucket of ungrouped Flows. */
export const MOBILE_TREE: Array<Record<string, unknown>> = [
  node({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  node({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI', flow_total: 3 }),
  node({ id: 'module:p:api', parent_id: 'project:p', node_type: 'module', label: 'api', title: 'API', flow_total: 0 }),
  node({ id: 'module:p:old', parent_id: 'project:p', node_type: 'module', label: 'old', title: 'Old', flow_total: 0, ...ARCHIVED }),
  node({ id: 'module:p:none', parent_id: 'project:p', node_type: 'module', label: 'none', title: 'All', flow_total: 0 }),
  node({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001' }),
  node({ id: 'p.ui.0002', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0002' }),
  node({ id: 'p.ui.0003', parent_id: 'module:p:ui', node_type: 'group', label: 'Draft', number: '0003', ...ARCHIVED }),
]

/** What the fake server answers now; a test changes the fields. */
export interface MobileTreeServer {
  tree: Array<Record<string, unknown>>
  archive: (flowId: string) => Record<string, unknown>
  /** The run status of each Flow that has a run. */
  runs: Record<string, string>
}

export function serveMobileTree(options: { admin?: boolean } = {}): MobileTreeServer {
  const server: MobileTreeServer = {
    tree: MOBILE_TREE,
    archive: (flowId) => (flowId === 'p.ui.0003' ? { archived: true, eligible: false } : { archived: false, eligible: true, completed: true }),
    runs: {},
  }
  eventSourceFake()
  apiFake.on('* /*', notFound())
  signedIn({ admin: options.admin ?? true })
  apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => apiFake.ok({
    data: { nodes: server.tree.filter((entry) => request.query.include_archived === 'true' || !entry.archived) },
  }))
  apiFake.on('GET /api/v1/ai-invoke/project-activity', () => apiFake.ok({
    ok: true, flows: Object.entries(server.runs).map(([group_id, run_status]) => ({ group_id, run_status, chat_running: false })),
  }))
  apiFake.on('GET /api/v1/flows/:flow/archive', (request) => apiFake.ok({ ok: true, ...server.archive(request.path.split('/')[4]!) }))
  apiFake.on('GET /api/v1/flows/:flow/runs/current', (request) => {
    const status = server.runs[request.path.split('/')[4]!]
    return apiFake.ok({ ok: true, run: status ? { run_id: 'r1', status, nodes: [] } : null })
  })
  return server
}

/** Mount a mobile screen with Project Alpha open. `prepare` runs once the store exists, before the screen is made. */
export async function mountMobile(
  screen: Component, options: { props?: Record<string, unknown>; stubs?: Record<string, unknown>; prepare?: () => void } = {},
): Promise<VueWrapper> {
  const ctx = useMobileContext()
  ctx.keepFlowOf(null)
  ctx.showHome('flows')
  const host = defineComponent({
    setup() {
      useProjectStore().setCurrentProject({
        id: 'p', name: 'Alpha', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [],
      })
      options.prepare?.()
      return () => h(screen, options.props)
    },
  })
  onTestFinished(() => { setCurrentUser(null) })
  await loadCurrentUser()
  const { wrapper } = await mountApp(host, { stubs: options.stubs })
  await settle(3)
  return wrapper
}

const byTest = <T extends HTMLElement = HTMLElement>(test: string) => document.querySelector<T>(`[data-test="${test}"]`)
export const sheet = () => byTest('mobile-action-sheet')
export const sheetItem = (key: string) => byTest<HTMLButtonElement>(`mobile-action-${key}`)

export function treeRow(w: VueWrapper, label: string) {
  const found = w.findAll('[data-explorer-row]').find((row) => row.find('[data-test="project-explorer-label"]').text() === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found
}

/** Press a row's ⋯, unfolding the Group UI first for one of its Flows. */
export async function openRowMenu(w: VueWrapper, kind: 'project' | 'group' | 'flow', label: string): Promise<void> {
  if (kind === 'flow' && treeRow(w, 'UI').attributes('aria-expanded') !== 'true') {
    await treeRow(w, 'UI').get('.explorer-row').trigger('click')
  }
  await treeRow(w, label).get(`[data-test="project-explorer-${kind}-menu"]`).trigger('click')
  await settle(3)
}

/** Choose an item of the open sheet and wait for what it opens. */
export async function chooseItem(key: string): Promise<void> {
  sheetItem(key)!.click()
  await settle(3)
}

export interface ShownItem { key: string; icon: string; label: string; disabled: boolean; danger: boolean; reason: string }

/** The open sheet as it is drawn: each item, and '|' for a separator. The phone's Cancel button is left out. */
export function shownItems(): Array<ShownItem | '|'> {
  return Array.from(sheet()?.querySelector('.mas-items')?.children ?? [])
    .filter((entry) => !entry.classList.contains('mas-cancel'))
    .map((entry) => (entry.getAttribute('role') === 'separator' ? '|' as const : {
      key: entry.getAttribute('data-test')!.replace('mobile-action-', ''),
      icon: entry.querySelector('.mas-icon')?.textContent ?? '',
      label: entry.querySelector('.mas-label')?.textContent ?? '',
      disabled: (entry as HTMLButtonElement).disabled,
      danger: entry.classList.contains('is-danger'),
      reason: entry.querySelector('.mas-reason')?.textContent ?? '',
    }))
}

/** The same menu as `projectTreeMenu()` gives it, in the shape of `shownItems()`. */
export function menuItems(model: ReturnType<typeof projectTreeMenu>): Array<ShownItem | '|'> {
  const words = contextMenuMessages.ko as unknown as Record<string, string>
  return model.items.map((item) => (item.kind === 'separator' ? '|' as const : {
    key: item.key, icon: item.icon, label: words[item.labelKey ?? ''] ?? '', disabled: !!item.disabled, danger: !!item.danger, reason: item.tooltip ?? '',
  }))
}

export const writes = () => apiFake.requests.filter((request) => request.method !== 'GET').map((request) => [request.method, request.path, request.body])
