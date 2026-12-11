/**
 * Delete Group in the real Designer Shell: only an empty Group is deleted, a Group that still has Flows (archived ones
 * count) is only told why, and a live Group can be archived instead. The server has the last word.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  explorerRow, flush, labels, mountShell, mutations, SHELL_TREE, serveShell, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { choose, dialog, q, submitButton } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { item, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'

const ARCHIVED_AT = '2026-11-15T00:00:00Z'
let server: ShellServer
let deleted: string[] = []
let archived: string[] = []
let deleteAnswer: Reply | null = null

/**
 * The server: "ui" has 3 Flows (one archived, so the default tree lists 2) and "api" (server) none. A deleted Group leaves
 * every tree read; an archived one leaves the default read.
 */
function serveDelete(totals: Record<string, number> = { ui: 3, api: 0 }) {
  const moduleOf = (node: Record<string, unknown>) => String(node.node_type === 'module' ? node.id : node.parent_id ?? '').replace('module:p:', '')
  server.readTree = (query) => SHELL_TREE
    .filter((node) => !deleted.includes(moduleOf(node)))
    .filter((node) => query.include_archived === 'true' || !archived.includes(moduleOf(node)))
    .map((node) => {
      if (node.node_type !== 'module') return node
      const key = String(node.label)
      return { ...node, flow_total: totals[key] ?? 0, ...(archived.includes(key) ? { archived: true, archived_at: ARCHIVED_AT, archived_by: 'alice' } : {}) }
    })
  apiFake.on('DELETE /api/v1/projects/:project/modules/:module', (request) => {
    if (deleteAnswer) return deleteAnswer
    const name = request.path.split('/')[6]!
    deleted.push(name)
    return apiFake.ok({ ok: true, deleted: true, name })
  })
  apiFake.on('POST /api/v1/projects/:project/modules/:module/archive', (request) => {
    const name = request.path.split('/')[6]!
    archived.push(name)
    return apiFake.ok({ ok: true, name, archived: true, archived_at: ARCHIVED_AT })
  })
}

beforeEach(() => {
  server = serveShell()
  deleted = []
  archived = []
  deleteAnswer = null
})

const menuButton = (w: VueWrapper, label: string) =>
  explorerRow(w, label).find('[data-test="project-explorer-group-menu"]').element as HTMLButtonElement
const hintOf = (key: string) => item(key).querySelector('[data-test="designer-context-hint"]')?.textContent ?? null
const NOT_EMPTY = (count: number) => httpError(409, { ok: false, http_status: 409, code: 'module_not_empty', flow_count: count, error_message: 'x' })

describe('Delete Group in the Shell', () => {
  it('an empty Group: the menu shows Delete Group on one line; the window confirms, one DELETE runs and the Group leaves the tree', async () => {
    serveDelete()
    const w = await mountShell()
    menuButton(w, '서버').click()
    await flush()
    expect(item('group.delete').classList.contains('danger')).toBe(true)
    expect(item('group.delete').getAttribute('aria-disabled')).toBe('false')
    expect(item('group.delete').querySelector('.designer-context-label')!.textContent).toBe('그룹 삭제')
    expect(hintOf('group.delete')).toBeNull()  // one line: the item name only
    await choose('group.delete')
    expect(dialog()?.dataset.kind).toBe('group.delete')
    expect(q('dma-group-delete-note')).not.toBeNull()
    expect(q('dma-group-delete-blocked')).toBeNull()
    expect(q('dma-fact-target')!.textContent).toContain('서버')
    expect(q('dma-archive-instead')).toBeNull()
    expect(mutations()).toEqual([])  // nothing runs before the confirmation
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['DELETE', '/api/v1/projects/p/modules/api', null]])
    expect(dialog()).toBeNull()
    expect(labels(w)).not.toContain('서버')
    expect(labels(w)).toContain('UI 개선')
  })

  it('a Group with Flows (archived ones count): no hint line in the menu, the window refuses without a DELETE and Archive instead archives it', async () => {
    serveDelete()
    const w = await mountShell()
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    // The window's 3 comes from the server although the tree lists only 2 Flows of it.
    expect(hintOf('group.delete')).toBeNull()
    await choose('group.delete')
    expect(dialog()?.dataset.kind).toBe('group.delete')
    expect(q('dma-group-delete-blocked')!.textContent!.trim()).toBe('Flow 3개가 남아 있어 삭제할 수 없습니다. 먼저 아카이브하세요.')
    expect(q('dma-submit')).toBeNull()
    expect(mutations()).toEqual([])
    q<HTMLButtonElement>('dma-archive-instead')!.click()
    await flush()
    expect(mutations()).toEqual([['POST', '/api/v1/projects/p/modules/ui/archive', {}]])
    expect(dialog()).toBeNull()
    expect(labels(w)).not.toContain('UI 개선')
    expect(labels(w)).toContain('서버')
  })

  it('the server has the last word: an "empty" Group that has a Flow by now is refused (409) and nothing changes', async () => {
    serveDelete()
    deleteAnswer = NOT_EMPTY(1)
    const w = await mountShell()
    menuButton(w, '서버').click()
    await flush()
    await choose('group.delete')
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['DELETE', '/api/v1/projects/p/modules/api', null]])
    expect(dialog()?.dataset.kind).toBe('group.delete')
    expect(q('dma-group-delete-blocked')!.textContent!.trim()).toBe('Flow 1개가 남아 있어 삭제할 수 없습니다. 먼저 아카이브하세요.')
    expect(q('dma-refusal')).toBeNull()
    expect(q('dma-archive-instead')).not.toBeNull()
    expect(labels(w)).toContain('서버')
  })

  it('an archived Group follows the same rule: with Flows it is only told why; empty it is deleted', async () => {
    serveDelete({ ui: 2, api: 0 })
    archived = ['ui', 'api']
    const w = await mountShell('Alpha')
    expect(labels(w)).not.toContain('UI 개선')
    expect(labels(w)).not.toContain('서버')
    await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
    await flush()
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    expect(hintOf('group.delete')).toBeNull()
    await choose('group.delete')
    expect(q('dma-group-delete-blocked')!.textContent!.trim()).toBe('Flow 2개가 남아 있어 삭제할 수 없습니다.')
    expect(q('dma-archive-instead')).toBeNull()
    q<HTMLButtonElement>('dma-cancel')!.click()
    await flush()
    rightClick(explorerRow(w, '서버').element)
    await flush()
    await choose('group.delete')
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['DELETE', '/api/v1/projects/p/modules/api', null]])
    expect(labels(w)).not.toContain('서버')
  })

  it('a refused DELETE of another kind stays in the window as a sentence when the Group is gone elsewhere', async () => {
    serveDelete()
    deleteAnswer = httpError(404, { ok: false, code: 'module_not_found', error_message: 'x' })
    const w = await mountShell()
    menuButton(w, '서버').click()
    await flush()
    await choose('group.delete')
    submitButton().click()
    await flush()
    expect(q('dma-refusal')!.dataset.code).toBe('module_not_found')
    expect(q('dma-group-delete-blocked')).toBeNull()
    expect(dialog()?.dataset.kind).toBe('group.delete')
  })
})
