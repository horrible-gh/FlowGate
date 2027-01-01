/** The New Group dialog's base branch field: not set by default, local branches only, optional. */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import DesignerGroupCreateDialog from '@/features/designer/fileMenu/DesignerGroupCreateDialog.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { account } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

const OPTIONS = 'GET /api/v1/projects/:project/git/work-base-options'
const CREATE = 'POST /api/v1/projects/:project/modules'
const branches = (enabled = true) => ({ git_enabled: enabled, base_branch: 'main', branches: [
  { name: 'main', is_project_base: true },
  { name: 'feature', is_project_base: false },
  { name: 'far', is_project_base: false, remote_only: true },
] })
const el = <T extends HTMLElement = HTMLElement>(name: string) => document.querySelector<T>(`[data-test="designer-group-create-${name}"]`)!
const created = () => apiFake.requests.filter((request) => request.method === 'POST').map((request) => request.body)

async function open() {
  const { wrapper } = await mountApp(DesignerGroupCreateDialog, { props: { open: true, projectId: 'p' } })
  await settle(3)
  return wrapper
}
async function type(name: string, value: string) {
  const node = el<HTMLInputElement>(name)
  node.value = value
  node.dispatchEvent(new Event('input', { bubbles: true }))
  await settle()
}
async function pick(value: string) {
  el('base').click()
  await settle()
  document.querySelector<HTMLElement>(`[data-test="designer-group-create-base-option"][data-value="${value}"]`)!.click()
  await settle()
}
async function submit() {
  // The key first: a typed key stops the name from asking for a suggestion.
  await type('name', 'rel')
  await type('title', 'Release')
  el('submit').click()
  await settle(3)
}

beforeEach(() => {
  account()
  apiFake.on(OPTIONS, apiFake.ok(branches()))
  apiFake.on(CREATE, apiFake.ok({ ok: true, name: 'rel', title: 'Release' }))
})
afterEach(() => {
  setCurrentUser(null)
})

describe('New Group: base branch', () => {
  it('starts as not set, lists local branches only, and creates without a branch', async () => {
    await open()
    expect(el('base').textContent?.trim()).toBe('지정 안 함')
    expect(el<HTMLButtonElement>('import').disabled).toBe(true)
    el('base').click()
    await settle()
    expect([...el('base-list').children].map((item) => item.textContent?.trim())).toEqual(['지정 안 함', 'main프로젝트 기본', 'feature'])
    await submit()
    expect(created()).toEqual([{ name: 'rel', title: 'Release' }])
  })

  it('sends the chosen branch', async () => {
    await open()
    await pick('feature')
    await submit()
    expect(created()).toEqual([{ name: 'rel', title: 'Release', work_base_ref: 'feature' }])
  })

  it('reads the branches again and returns to not set when the Project changes', async () => {
    const wrapper = await open()
    await pick('feature')
    await wrapper.setProps({ projectId: 'q' })
    await settle(3)
    expect(el('base').textContent?.trim()).toBe('지정 안 함')
    expect(apiFake.requests.filter((request) => request.path.endsWith('/work-base-options')).map((request) => request.path))
      .toEqual(['/api/v1/projects/p/git/work-base-options', '/api/v1/projects/q/git/work-base-options'])
  })

  it('has no field in a Project without Git', async () => {
    apiFake.on(OPTIONS, apiFake.ok(branches(false)))
    await open()
    expect(el('base-field')).toBeNull()
    await submit()
    expect(created()).toEqual([{ name: 'rel', title: 'Release' }])
  })

  it('still creates as not set when the branches cannot be read', async () => {
    apiFake.on(OPTIONS, serverError())
    await open()
    expect(el('base').textContent?.trim()).toBe('지정 안 함')
    await submit()
    expect(created()).toEqual([{ name: 'rel', title: 'Release' }])
  })

  it('stays open and shows the words of the server when it refuses', async () => {
    apiFake.on(CREATE, httpError(404, { ok: false, code: 'group_work_base_not_found', error_message: 'Branch feature was not found' }))
    const wrapper = await open()
    await pick('feature')
    await submit()
    expect(el('error').textContent).toContain('Branch feature was not found')
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(el('base').textContent?.trim()).toBe('feature')
  })
})
