/**
 * Delete Flow in the real Designer Shell is the existing dispose: its window (one line, a reason is required), the one
 * POST it sends, the refusals it shows without changing the screen, and the re-check of the Flow right before the request.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import {
  explorerRow, flush, labels, mountShell, mutations, openFlow, SHELL_TREE, serveShell, tabNames, treeReads,
  type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import {
  choose, dialog, q, submitButton, type,
} from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { item, menuEl, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'
import { useProjectStore } from '@/features/project'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
})

const DISPOSED = { status: 'success', group_id: 'p.ui.0002', project: 'p', doc_id: 'p.ui.0002.0003-DC' }
const withoutCanvas = () => SHELL_TREE.filter((node) => node.id !== 'p.ui.0002')

async function openDispose(w: VueWrapper, label = 'Canvas') {
  rightClick(explorerRow(w, label).element)
  await flush()
  expect(item('flow.delete').classList.contains('danger')).toBe(true)
  await choose('flow.delete')
}

describe('Delete Flow in the Shell is the existing dispose', () => {
  it('names the right-clicked Flow, says one line without bullets, and never runs without a reason; cancel calls nothing', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await openDispose(w)
    expect(dialog()?.dataset.kind).toBe('flow.delete')
    expect(dialog()!.closest('[role]')?.getAttribute('role')).toBe('alertdialog')
    expect(q('dma-fact-target')!.textContent).toContain('Canvas')
    expect(q('dma-fact-id')!.textContent).toContain('p.ui.0002')
    // The Group delete's look: the red badge above the title, one sentence, the Flow in its box, two points; no standing help.
    expect(q('dma-badge')!.dataset.icon).toBe('trash')
    expect(document.querySelector('.dma-head')!.getAttribute('data-look')).toBe('hero')
    expect(q('dma-dispose-note')!.textContent).toBe('이 플로우를 목록에서 제거합니다.')
    expect(Array.from(q('dma-dispose-points')!.querySelectorAll('li')).map((li) => li.textContent))
      .toEqual(['기록은 그대로 남습니다.', '플로우 목록에서는 더 이상 보이지 않습니다.'])
    expect(q('dma-dispose-effects')).toBeNull()
    expect(q('dma-reason-required')).toBeNull()
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    type('dma-reason', '   ')
    await flush()
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    await flush()
    // The input error shows only once the reason was typed in and left empty.
    expect(q('dma-reason-required')).not.toBeNull()
    expect(mutations()).toEqual([])
    q('dma-cancel')!.click()
    await flush()
    expect(dialog()).toBeNull()
    expect(mutations()).toEqual([])
    expect(tabNames(w)).toEqual(['F2Canvas'])
  })

  it('a reason chip fills the reason, still editable, and turns the button on; the request carries that reason', async () => {
    apiFake.on('POST /api/v1/groups/:group/dispose', apiFake.ok(DISPOSED))
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await openDispose(w)
    expect(Array.from(q('dma-reason-chips')!.querySelectorAll('button')).map((b) => b.textContent)).toEqual(['중복', '테스트용', '더 이상 안 씀', '잘못 만듦'])
    expect(submitButton().disabled).toBe(true)
    q('dma-reason-chips')!.querySelector<HTMLButtonElement>('[data-chip="test"]')!.click()
    await flush()
    expect(q<HTMLTextAreaElement>('dma-reason')!.value).toBe('테스트용')
    expect(submitButton().disabled).toBe(false)
    expect(mutations()).toEqual([])
    type('dma-reason', '테스트용 — 데모 끝')
    await flush()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['POST', '/api/v1/groups/p.ui.0002/dispose', { reason_detail: '테스트용 — 데모 끝' }]])
  })

  it('with a reason only the dispose request is sent, once; then the tree re-reads and the recent Flow and the open tab go', async () => {
    apiFake.on('POST /api/v1/groups/:group/dispose', () => {
      server.tree = withoutCanvas()
      return apiFake.ok(DISPOSED)
    })
    const w = await mountShell()
    await openFlow(w, 'Designer v0.2')
    await openFlow(w, 'Canvas')
    expect(useProjectStore().recentFlows.map((flow) => flow.id)).toContain('p.ui.0002')
    await openDispose(w)
    type('dma-reason', '중복 플로우')
    await flush()
    expect(submitButton().disabled).toBe(false)
    const reads = treeReads()
    const beforeDispose = apiFake.requests.length
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['POST', '/api/v1/groups/p.ui.0002/dispose', { reason_detail: '중복 플로우' }]])
    // Activating the remaining tab reloads its conversation list, but nothing is read or deleted on the disposed Flow.
    expect(apiFake.requests.slice(beforeDispose).filter((request) => /branches|documents|delete/.test(request.path)).map(({ method, path, query }) => ({ method, path, query }))).toEqual([
      { method: 'GET', path: '/api/v1/documents', query: { project_id: 'p', group_id: 'p.ui.0001', limit: '200', type_code: 'CH' } },
    ])
    expect(dialog()).toBeNull()
    expect(treeReads()).toBeGreaterThan(reads)
    expect(labels(w)).not.toContain('Canvas')
    expect(w.find('[data-test="designer-flow-tab"][data-flow-id="p.ui.0002"]').exists()).toBe(false)
    expect(tabNames(w)).toEqual(['F1Designer v0.2'])
    expect(useProjectStore().recentFlows.map((flow) => flow.id)).not.toContain('p.ui.0002')
  })

  it.each([
    ['already disposed', apiFake.ok({ status: 'error', message: 'Group is already disposed: p.ui.0002' }), 'disposed', '이미 폐기된'],
    ['gone', apiFake.ok({ status: 'error', message: 'Group not found: p.ui.0002' }), 'not_found', '대상이 없습니다'],
    ['no permission', forbidden('project.group.manage permission required.'), 'forbidden', '권한이 없습니다'],
  ])('a dispose refusal (%s) is shown and the screen does not change: tab, tree, recent list', async (_name, reply, reason, words) => {
    apiFake.on('POST /api/v1/groups/:group/dispose', reply)
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await openDispose(w)
    type('dma-reason', '정리')
    await flush()
    const reads = treeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toHaveLength(1)
    expect(q('dma-refusal')?.dataset.reason).toBe(reason)
    expect(q('dma-refusal')!.textContent).toContain(words)
    expect(dialog()).not.toBeNull()
    expect(tabNames(w)).toEqual(['F2Canvas'])
    expect(treeReads()).toBe(reads)
    expect(labels(w)).toContain('Canvas')
    expect(useProjectStore().recentFlows.map((flow) => flow.id)).toContain('p.ui.0002')
  })

  it('a Flow gone after the menu opened closes the menu and runs nothing; gone after the window opened, the window runs nothing', async () => {
    const w = await mountShell()
    await openFlow(w, 'Designer v0.2')
    // (1) The menu is open when a tree re-read drops the Flow.
    rightClick(explorerRow(w, 'Canvas').element)
    await flush()
    const stale = item('flow.delete')
    server.tree = withoutCanvas()
    await w.get('[data-test="project-explorer-refresh"]').trigger('click')
    await flush()
    expect(menuEl()).toBeNull()
    stale.click()
    await flush()
    expect(dialog()).toBeNull()
    // (2) The window is open when the Flow goes.
    server.tree = SHELL_TREE
    await w.get('[data-test="project-explorer-refresh"]').trigger('click')
    await flush()
    await openDispose(w)
    type('dma-reason', '정리')
    await flush()
    server.tree = withoutCanvas()
    await w.get('[data-test="project-explorer-refresh"]').trigger('click')
    await flush()
    expect(q('dma-stale')).not.toBeNull()
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([])
  })
})
