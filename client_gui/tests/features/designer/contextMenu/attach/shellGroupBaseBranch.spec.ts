/** The Group base branch window in the real Designer Shell: menu, save, clear, refusal and the Explorer's mark. */
import { beforeEach, describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  explorerRow, flush, mountShell, mutations, SHELL_TREE, serveShell, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { choose } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { items, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'

const PATCH = 'PATCH /api/v1/projects/:project/modules/:module'
const OPTIONS = 'GET /api/v1/projects/:project/git/work-base-options'
const withBranch = (branch: string | null) => SHELL_TREE.map((node) => (node.id === 'module:p:ui' ? { ...node, work_base_ref: branch } : node))
const el = <T extends HTMLElement = HTMLElement>(name: string) => document.querySelector<T>(`[data-test="group-base-${name}"]`)!

let server: ShellServer
beforeEach(() => {
  server = serveShell()
  apiFake.on(OPTIONS, apiFake.ok({ git_enabled: true, base_branch: 'main', branches: [
    { name: 'main', is_project_base: true },
    { name: 'feature', is_project_base: false },
    { name: 'far', is_project_base: false, remote_only: true },
  ] }))
})

async function openMenu() {
  const w = await mountShell()
  rightClick(explorerRow(w, 'UI 개선').element)
  await flush()
  return w
}
async function openWindow() {
  const w = await openMenu()
  await choose('group.baseBranch')
  await flush()
  return w
}
async function pick(value: string) {
  el('choice').click()
  await flush()
  document.querySelector<HTMLElement>(`[data-test="group-base-choice-option"][data-value="${value}"]`)!.click()
  await flush()
}
const mark = (w: Awaited<ReturnType<typeof mountShell>>) => w.findAll('[data-test="project-explorer-group-base"]').map((found) => found.text())

describe('Group base branch in the Shell', () => {
  it('stores the chosen local branch and marks only that Group in the Explorer', async () => {
    apiFake.on(PATCH, () => {
      server.tree = withBranch('feature')
      return apiFake.ok({ ok: true })
    })
    const w = await openWindow()
    expect(el('current').textContent).toBe('지정 안 함')
    expect(el<HTMLButtonElement>('save').disabled).toBe(true)
    el('choice').click()
    await flush()
    expect([...el('choice-list').children].map((item) => item.textContent?.trim())).toEqual(['지정 안 함', 'main프로젝트 기본', 'feature'])
    el('choice').click()
    await pick('feature')
    el('save').click()
    await flush()
    expect(mutations()).toEqual([['PATCH', '/api/v1/projects/p/modules/ui', { work_base_ref: 'feature' }]])
    expect(el('current')).toBeNull()
    expect(mark(w)).toEqual(['⑂ feature'])
  })

  it('returns a Group to not set and removes its mark', async () => {
    server.tree = withBranch('feature')
    apiFake.on(PATCH, () => {
      server.tree = withBranch(null)
      return apiFake.ok({ ok: true })
    })
    const w = await openWindow()
    expect(el('current').textContent).toBe('feature')
    await pick('')
    el('save').click()
    await flush()
    expect(mutations()).toEqual([['PATCH', '/api/v1/projects/p/modules/ui', { work_base_ref: null }]])
    expect(mark(w)).toEqual([])
  })

  it('stays open and shows the words of the server when the save is refused', async () => {
    apiFake.on(PATCH, httpError(409, { ok: false, code: 'group_work_base_remote_only', error_message: 'feature is only on the remote' }))
    await openWindow()
    await pick('feature')
    el('save').click()
    await flush()
    expect(el('message').textContent).toBe('feature is only on the remote')
    expect(el('current')).not.toBeNull()
  })

})

describe('Group base branch item while the Project is not known to use Git', () => {
  const keys = () => items().map((entry) => entry.dataset.key)

  it('is not offered until the read answers yes, then joins the open menu', async () => {
    const held = apiFake.hold()
    apiFake.on(OPTIONS, held.reply)
    await openMenu()
    expect(keys()).toContain('group.rename')
    expect(keys()).not.toContain('group.baseBranch')
    held.release(apiFake.ok({ git_enabled: true, base_branch: 'main', branches: [] }))
    await flush()
    expect(keys().indexOf('group.baseBranch')).toBe(keys().indexOf('group.rename') + 1)
  })

  it('is never offered in a Project without Git, before or after the answer', async () => {
    const held = apiFake.hold()
    apiFake.on(OPTIONS, held.reply)
    await openMenu()
    expect(keys()).not.toContain('group.baseBranch')
    held.release(apiFake.ok({ git_enabled: false, base_branch: null, branches: [] }))
    await flush()
    expect(keys()).toContain('group.rename')
    expect(keys()).not.toContain('group.baseBranch')
  })

  it('stays out when the read fails, and the next menu asks again', async () => {
    apiFake.on(OPTIONS, httpError(500, { ok: false }))
    const w = await openMenu()
    expect(keys()).toContain('group.rename')
    expect(keys()).not.toContain('group.baseBranch')
    apiFake.on(OPTIONS, apiFake.ok({ git_enabled: true, base_branch: 'main', branches: [] }))
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    expect(keys()).toContain('group.baseBranch')
  })

  it('keeps the menu inside the viewport when the item joins it at the bottom edge', async () => {
    const held = apiFake.hold()
    apiFake.on(OPTIONS, held.reply)
    const w = await mountShell()
    rightClick(explorerRow(w, 'UI 개선').element, 40, window.innerHeight)
    await flush()
    const panel = document.querySelector<HTMLElement>('.designer-context-panel')!
    // jsdom measures nothing: this is the height of the panel once the item has joined it.
    const height = window.innerHeight - 40
    elementSize(panel, { width: 200, height })
    held.release(apiFake.ok({ git_enabled: true, base_branch: 'main', branches: [] }))
    await flush()
    expect(keys()).toContain('group.baseBranch')
    expect(Number.parseFloat(panel.style.top)).toBe(window.innerHeight - height - 8)
  })
})
