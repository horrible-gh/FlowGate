// The Flow base branch dialog of the File menu on fake group and project reads, with the helpers its specs share.
import type { VueWrapper } from '@vue/test-utils'
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { setCurrentUser } from '@/core/auth/currentUser'
import FlowBaseBranchDialog from '@/features/designer/fileMenu/FlowBaseBranchDialog.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { branchOptions, OPTIONS_ROUTE } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

export { OPTIONS_ROUTE }
export const WORK_BASE_ROUTE = 'GET /api/v1/groups/:group/work-base'
export const PATCH_ROUTE = 'PATCH /api/v1/groups/:group/work-base'

/** The group's work base setting as the server answers it; a test overrides the fields it cares about. */
export const baseView = (overrides = {}) => ({
  group_id: 'p.m.1', project_id: 'p', git_enabled: true,
  work_base_ref: 'main', effective_work_base_ref: 'main', work_base_locked: false,
  lock_evidence: [], work_base_editable: true, reason: null, can_edit: true, ...overrides,
})

/** A server refusal; with a code the body carries the structured detail, without it the plain text. */
export const refused = (status: number, code?: string) => httpError(status, {
  detail: code ? { code, message: 'diagnostic', details: {} } : 'Forbidden',
})

/** Sign in as alice and answer the setting read, the branch options and the save like a healthy server. */
export function serveBase(): void {
  setCurrentUser({ username: 'alice', email: null, isAdmin: false })
  serveSeededUserRefresh()
  apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView()))
  apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions(['main', 'feature'], 'main')))
  apiFake.on(PATCH_ROUTE, apiFake.ok({ group_id: 'p.m.1' }))
}

/** Mount the dialog open on Flow p.m.1 of Project p. */
export function openBase(props: Record<string, unknown> = {}, locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  return mountApp(FlowBaseBranchDialog, { props: { open: true, projectId: 'p', groupId: 'p.m.1', ...props }, locale }).then(({ wrapper }) => wrapper)
}

export const el = <T extends HTMLElement = HTMLElement>(name: string) => document.querySelector<T>(`[data-test="flow-base-${name}"]`)
export const state = () => document.querySelector('[data-test="flow-base"]')?.getAttribute('data-state')

export async function choose(value = 'feature'): Promise<void> {
  const select = el<HTMLSelectElement>('choice')!
  select.value = value
  select.dispatchEvent(new Event('change', { bubbles: true }))
  await settle(3)
}

export async function click(name: string): Promise<void> {
  el(name)!.click()
  await settle(3)
}

const reads = (suffix: string) => apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith(suffix))
export const optionReads = () => reads('/work-base-options')
export const workBaseReads = () => reads('/work-base')
export const allReads = () => apiFake.requests.filter((request) => request.method === 'GET')
export const saves = () => apiFake.requests.filter((request) => request.method === 'PATCH')
