// The Flow create dialog of the File menu on fake project reads: base branch options, the group tree and the create request.
import type { VueWrapper } from '@vue/test-utils'
import { setCurrentUser } from '@/core/auth/currentUser'
import DesignerFlowCreateDialog from '@/features/designer/fileMenu/DesignerFlowCreateDialog.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

export const OPTIONS_ROUTE = 'GET /api/v1/projects/:project/git/work-base-options'
export const TREE_ROUTE = 'GET /api/v1/projects/:project/groups/tree'
export const CREATE_ROUTE = 'POST /api/v1/groups'
export const IMPORT_ROUTE = 'POST /api/v1/projects/:project/git/branches/import'

export const branchOptions = (names = ['main', 'feature'], base: string | null = 'main', enabled = true) =>
  ({ git_enabled: enabled, base_branch: base, branches: names.map((name) => ({ name, is_project_base: name === base })) })

export const projectTree = (pid: string) => ({ data: { nodes: [
  { id: `project:${pid}`, parent_id: null, node_type: 'project', label: pid },
  { id: `module:${pid}:m`, parent_id: `project:${pid}`, node_type: 'module', label: 'm' },
] } })

export const projectOf = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/')[4] ?? '')

export const account = (username = 'alice') => setCurrentUser({ username, email: null, isAdmin: false })

/** Answer the three reads and the create of the dialog like a healthy server; a test registers its own route over one of them. */
export function serveFlowCreate(): void {
  account()
  apiFake.on(TREE_ROUTE, (request) => apiFake.ok(projectTree(projectOf(request))))
  apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions()))
  apiFake.on(CREATE_ROUTE, apiFake.ok({ group_id: 'p.m.1', work_base_ref: 'feature', effective_work_base_ref: 'feature' }))
}

/** Mount the dialog open on Project p. */
export function openDialog(props: Record<string, unknown> = {}, locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  return mountApp(DesignerFlowCreateDialog, { props: { open: true, projectId: 'p', ...props }, locale }).then(({ wrapper }) => wrapper)
}

export const el = <T extends HTMLElement = HTMLElement>(name: string) => document.querySelector<T>(`[data-test="designer-flow-create-${name}"]`)!
export const disabled = () => el<HTMLButtonElement>('submit').disabled

/** The branch is a listbox opened from its trigger, not a native select. */
export async function pickBase(value: string): Promise<void> {
  if (!document.querySelector('[data-test="designer-flow-create-base-list"]')) el('base').click()
  await settle()
  document.querySelector<HTMLElement>(`[data-test="designer-flow-create-base-option"][data-value="${value}"]`)!.click()
  await settle()
}

export async function input(name: string, value: string): Promise<void> {
  if (name === 'base') return pickBase(value)
  const node = el<HTMLInputElement>(name)
  node.value = value
  node.dispatchEvent(new Event(name === 'title' ? 'input' : 'change', { bubbles: true }))
  await settle()
}

export async function click(name: string): Promise<void> {
  el(name).click()
  await settle()
}

export const optionReads = () => apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith('/git/work-base-options'))
export const treeReads = () => apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith('/groups/tree'))
/** The bodies of the create requests sent so far. */
export const createRequests = () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === '/api/v1/groups').map((request) => request.body)
