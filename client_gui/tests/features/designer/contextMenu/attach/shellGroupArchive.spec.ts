/**
 * Archive Group and Restore Group in the real Designer Shell, from the ⋯ button and from the right-click menu: the
 * display-only archive hides a Group with its Flows, "include archived" shows it dimmed, and Restore brings it back.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  doubleClick, explorerRow, flush, labels, mountShell, mutations, SHELL_TREE, serveShell, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { choose, dialog, q, submitButton } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { item, rightClick, states } from '@testkit/seed/features/designer/contextMenu/menuDom'

const ARCHIVED_AT = '2026-11-15T00:00:00Z'
let server: ShellServer
/** The server's state: the "ui" Group (with its Flows) is in the default tree only while it is not archived. */
let uiArchived = false

function serveArchive() {
  const inUi = (node: Record<string, unknown>) => node.id === 'module:p:ui' || node.parent_id === 'module:p:ui'
  server.readTree = (query) => {
    if (!uiArchived) return SHELL_TREE
    if (query.include_archived === 'true') {
      return SHELL_TREE.map((node) => (node.id === 'module:p:ui' ? { ...node, archived: true, archived_at: ARCHIVED_AT, archived_by: 'alice' } : node))
    }
    return SHELL_TREE.filter((node) => !inUi(node))
  }
  const answer = (archived: boolean) => () => {
    uiArchived = archived
    return apiFake.ok({ ok: true, name: 'ui', archived, archived_at: archived ? ARCHIVED_AT : null })
  }
  apiFake.on('POST /api/v1/projects/:project/modules/:module/archive', answer(true))
  apiFake.on('POST /api/v1/projects/:project/modules/:module/restore', answer(false))
}

beforeEach(() => {
  server = serveShell()
  uiArchived = false
})

const menuButton = (w: VueWrapper, label: string) =>
  explorerRow(w, label).find('[data-test="project-explorer-group-menu"]').element as HTMLButtonElement

describe('Archive Group and Restore Group in the Shell', () => {
  it('the ⋯ button opens the same Group menu without selecting or toggling; Archive Group asks, then hides the Group and its Flows', async () => {
    serveArchive()
    const w = await mountShell()
    const ui = () => explorerRow(w, 'UI 개선')
    expect(ui().attributes('aria-expanded')).toBe('false')
    menuButton(w, 'UI 개선').click()
    await flush()
    expect(states()).toEqual([['group.newFlow', 'false', ''], ['group.rename', 'false', ''], ['group.baseBranch', 'false', ''], ['group.archive', 'false', ''], ['group.delete', 'false', '']])
    expect(item('group.archive').textContent).toContain('그룹 아카이브')
    expect(ui().attributes('aria-expanded')).toBe('false')
    expect(ui().attributes('aria-selected')).toBe('false')

    await choose('group.archive')
    expect(dialog()?.dataset.kind).toBe('group.archive')
    expect(q('dma-group-archive-note')!.textContent).toBe('기록은 보존하고 기본 목록에서 숨깁니다.')
    expect(q('dma-fact-target')!.textContent).toContain('UI 개선')
    expect(mutations()).toEqual([])  // nothing runs before the confirmation
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['POST', '/api/v1/projects/p/modules/ui/archive', {}]])
    expect(dialog()).toBeNull()
    expect(labels(w)).not.toContain('UI 개선')
    expect(labels(w)).toContain('서버')
  })

  it('"include archived" shows the archived Group dimmed with Restore Group, which needs no window and brings it back as it was', async () => {
    serveArchive()
    uiArchived = true
    const w = await mountShell('서버')
    expect(labels(w)).not.toContain('UI 개선')
    await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
    await flush()
    expect(explorerRow(w, 'UI 개선').classes()).toContain('is-archived')
    expect(explorerRow(w, '서버').classes()).not.toContain('is-archived')
    // Its Flows are listed under it.
    await doubleClick(w, 'UI 개선')
    expect(labels(w)).toEqual(expect.arrayContaining(['Designer v0.2', 'Canvas']))

    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    expect(states()).toEqual([['group.newFlow', 'false', ''], ['group.rename', 'false', ''], ['group.baseBranch', 'false', ''], ['group.restore', 'false', ''], ['group.delete', 'false', '']])
    expect(item('group.restore').textContent).toContain('그룹 복원')
    await choose('group.restore')
    expect(dialog()).toBeNull()
    expect(mutations()).toEqual([['POST', '/api/v1/projects/p/modules/ui/restore', {}]])
    expect(explorerRow(w, 'UI 개선').classes()).not.toContain('is-archived')
    await w.get('[data-test="project-explorer-include-archived"]').setValue(false)
    await flush()
    expect(labels(w)).toContain('UI 개선')
  })

  it('a refused archive stays in its window and nothing on screen changes', async () => {
    serveArchive()
    apiFake.on('POST /api/v1/projects/:project/modules/:module/archive', httpError(409, { ok: false, code: 'already_archived', error_message: 'x' }))
    const w = await mountShell()
    menuButton(w, 'UI 개선').click()
    await flush()
    await choose('group.archive')
    submitButton().click()
    await flush()
    expect(q('dma-refusal-text')!.textContent).toBe('이미 아카이브된 그룹입니다.')
    expect(dialog()?.dataset.kind).toBe('group.archive')
    expect(labels(w)).toContain('UI 개선')
  })
})
