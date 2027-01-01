/**
 * Rename Group and Rename Flow in the real Designer Shell: the window, the one PATCH / PUT it sends (display name and
 * identifier), the refusals it shows, and the re-check of its row right before the request.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { conflict, forbidden, httpError } from '@testkit/network/httpErrors'
import {
  activeTab, explorerRow, flush, labels, mountShell, mutations, openFlow, SHELL_TREE, serveShell, tabNames, treeReads,
  type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import {
  choose, dialog, q, submitButton, type,
} from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { items, rightClick, states } from '@testkit/seed/features/designer/contextMenu/menuDom'
import { useProjectStore } from '@/features/project'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
})

const GROUP_ROUTE = 'PATCH /api/v1/projects/:project/modules/:module'
const renameGroupUi = async () => {
  const w = await mountShell()
  rightClick(explorerRow(w, 'UI 개선').element)
  await flush()
  await choose('group.rename')
  return w
}

describe('Rename Group and Rename Flow in the Shell: Group', () => {
  it('the Group row offers Rename; its window asks only for the name and identifier, sends one PATCH with the title, and the tree re-reads', async () => {
    apiFake.on(GROUP_ROUTE, () => {
      server.tree = SHELL_TREE.map((node) => (node.id === 'module:p:ui' ? { ...node, title: 'UI 리뉴얼' } : node))
      return apiFake.ok({ ok: true })
    })
    const w = await mountShell()
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    // The Shell also connects the Group's base branch, and Archive Group and Delete Group (each after its separator).
    expect(states()).toEqual([['group.newFlow', 'false', ''], ['group.rename', 'false', ''], ['group.baseBranch', 'false', ''], ['group.archive', 'false', ''], ['group.delete', 'false', '']])
    await choose('group.rename')
    expect(dialog()?.dataset.kind).toBe('group.rename')
    // Only the name and identifier inputs: no facts, note or hint, and no message before typing.
    for (const test of ['dma-fact-target', 'dma-fact-id', 'dma-ident-hint', 'dma-input-error', 'dma-ident-error']) expect(q(test)).toBeNull()
    expect(dialog()!.querySelector('.dma-note')).toBeNull()
    expect(q<HTMLInputElement>('dma-input')!.value).toBe('UI 개선')
    expect(q<HTMLInputElement>('dma-ident')!.value).toBe('ui')
    // The same name or no name does not run.
    expect(submitButton().disabled).toBe(true)
    type('dma-input', '   ')
    await flush()
    expect(submitButton().disabled).toBe(true)
    type('dma-input', 'UI 리뉴얼')
    await flush()
    const reads = treeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['PATCH', '/api/v1/projects/p/modules/ui', { title: 'UI 리뉴얼' }]])
    expect(dialog()).toBeNull()
    expect(treeReads()).toBeGreaterThan(reads)
    expect(labels(w)).toContain('UI 리뉴얼')
    expect(labels(w)).not.toContain('UI 개선')
  })

  it('changing only the identifier keeps the name; the PATCH carries title and name; bad identifiers do not run', async () => {
    apiFake.on(GROUP_ROUTE, apiFake.ok({ ok: true }))
    await renameGroupUi()
    expect(q<HTMLInputElement>('dma-ident')!.value).toBe('ui')
    expect(submitButton().disabled).toBe(true)
    type('dma-ident', 'UI2')
    await flush()
    expect(q('dma-ident-error')).not.toBeNull()
    expect(submitButton().disabled).toBe(true)
    type('dma-ident', 'none')
    await flush()
    expect(submitButton().disabled).toBe(true)
    type('dma-ident', 'ui2')
    await flush()
    expect(q('dma-ident-error')).toBeNull()
    expect(submitButton().disabled).toBe(false)
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['PATCH', '/api/v1/projects/p/modules/ui', { title: 'UI 개선', name: 'ui2' }]])
    expect(dialog()).toBeNull()
  })

  it.each([
    ['module_identifier_taken', 409, '"v0.2.test" 그룹이 쓰는 식별자입니다.', { holder: { kind: 'group', module: 'ui2', title: 'v0.2.test' } }],
    ['module_rename_busy', 409, '실행 중인 작업이 있어 식별자를 바꿀 수 없습니다: p.ui.0001', { busy: [{ group_id: 'p.ui.0001', reason: 'flow_run_active' }] }],
    ['module_title_too_long', 422, '이름은 100자 이하여야 합니다.', undefined],
  ] as const)('a Group rename refused with %s says why instead of the general sentence', async (code, status, words, details) => {
    apiFake.on(GROUP_ROUTE, httpError(status, { ok: false, code, error_message: 'refused', ...(details ? { details } : {}) }))
    await renameGroupUi()
    type('dma-ident', 'ui2')
    await flush()
    submitButton().click()
    await flush()
    expect(q('dma-refusal')?.dataset.code).toBe(code)
    expect(q('dma-refusal-text')!.textContent).toContain(words)
    expect(q('dma-refusal-text')!.textContent).not.toContain('서버가 요청을 거절했습니다')
    expect(dialog()).not.toBeNull()
  })

  it.each([
    ['busy tasks include their reasons and cap the list at five', 'module_rename_busy', {
      busy: [
        { group_id: 'flowgate.v02test.0036', reason: 'flow_run_active' },
        { group_id: 'flowgate.v02test.0029', reason: 'ai_lease_active' },
        { group_id: 'g3', reason: 'ai_run_active' }, { group_id: 'g4', reason: 'merge_session_open' },
        { group_id: 'g5', reason: 'test_run_active' }, { group_id: 'g6', reason: 'git_job_active' },
      ],
    }, 'flowgate.v02test.0036', '플로우 실행 중', '외 1건'],
    ['an archived holder explains how to find it', 'module_identifier_taken', {
      holder: { kind: 'group', module: 'ui2', title: 'v0.2.chat', group_id: 'g1', archived: true },
    }, '보관된 그룹', 'v0.2.chat', '보관 포함'],
    ['a large group explains the document count and limit', 'module_rename_too_large', {
      documents: 6049, groups: 1, limit: 1000,
    }, '문서가 6049건', '한도 1000건'],
  ] as const)('a Group rename refusal details: %s', async (_label, code, details, ...expected) => {
    apiFake.on(GROUP_ROUTE, httpError(409, { ok: false, code, error_message: 'refused', details }))
    await renameGroupUi()
    type('dma-ident', 'ui2')
    await flush()
    submitButton().click()
    await flush()
    const shown = q('dma-refusal-text')!.textContent ?? ''
    for (const word of expected) expect(shown).toContain(word)
    expect(dialog()).not.toBeNull()
  })

  it('an identifier change refused after the title was saved says the display name was saved', async () => {
    apiFake.on(GROUP_ROUTE, httpError(409, {
      ok: false, code: 'module_identifier_taken', error_message: 'refused', title_changed: true,
      details: { holder: { kind: 'group', module: 'ui2', title: 'v0.2.test' } },
    }))
    await renameGroupUi()
    type('dma-ident', 'ui2')
    await flush()
    submitButton().click()
    await flush()
    expect(q('dma-title-saved')!.textContent).toContain('표시명은 저장되었습니다')
    expect(q('dma-refusal-text')!.textContent).toContain('v0.2.test')
  })

  it('a Group name over 100 characters is flagged in the window and does not run', async () => {
    await renameGroupUi()
    type('dma-input', 'x'.repeat(101))
    await flush()
    expect(q('dma-input-error')!.textContent).toContain('100자')
    expect(submitButton().disabled).toBe(true)
  })

  it('a Group rename refused for permission (403) is shown in the window; nothing is re-read and the name stays', async () => {
    apiFake.on(GROUP_ROUTE, forbidden('Forbidden'))
    const w = await mountShell()
    rightClick(explorerRow(w, '서버').element)
    await flush()
    await choose('group.rename')
    type('dma-input', 'Server')
    await flush()
    const reads = treeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toHaveLength(1)
    expect(q('dma-refusal')?.dataset.reason).toBe('forbidden')
    expect(q('dma-refusal')!.textContent).toContain('권한이 없습니다')
    expect(dialog()).not.toBeNull()
    expect(treeReads()).toBe(reads)
    expect(labels(w)).toContain('서버')
  })
})

describe('Rename Group and Rename Flow in the Shell: Flow', () => {
  it('the Flow row sends one PUT with the title; the open tab takes the name, the active tab stays, the recent Flow is renamed', async () => {
    apiFake.on('PUT /api/v1/groups/:group', () => {
      server.tree = SHELL_TREE.map((node) => (node.id === 'p.ui.0002' ? { ...node, label: 'Canvas 2' } : node))
      return apiFake.ok({ group_id: 'p.ui.0002', updated_at: 'now', graph_execution_limit: 4 })
    })
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await openFlow(w, 'Designer v0.2')
    expect(activeTab(w)).toBe('F1Designer v0.2')
    rightClick(explorerRow(w, 'Canvas').element)
    await flush()
    expect(states()).toEqual([['flow.rename', 'false', ''], ['flow.baseBranch', 'false', ''], ['flow.archive', 'true', '확인 완료된 플로우만 아카이브할 수 있습니다.'], ['flow.delete', 'false', '']])
    await choose('flow.rename')
    expect(q('dma-fact-target')!.textContent).toContain('Canvas')
    expect(q('dma-fact-id')!.textContent).toContain('p.ui.0002')
    type('dma-input', 'Canvas 2')
    await flush()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['PUT', '/api/v1/groups/p.ui.0002', { title: 'Canvas 2' }]])
    expect(tabNames(w)).toEqual(['F2Canvas 2', 'F1Designer v0.2'])
    expect(activeTab(w)).toBe('F1Designer v0.2')
    expect(labels(w)).toContain('Canvas 2')
    expect(useProjectStore().recentFlows.find((flow) => flow.id === 'p.ui.0002')?.name).toBe('Canvas 2')
  })

  it('a disposed Flow refuses its rename (409): the window says so and the tab name stays', async () => {
    apiFake.on('PUT /api/v1/groups/:group', conflict('group_disposed: p.ui.0002 has been disposed'))
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    rightClick(explorerRow(w, 'Canvas').element)
    await flush()
    await choose('flow.rename')
    type('dma-input', 'Canvas 2')
    await flush()
    submitButton().click()
    await flush()
    expect(q('dma-refusal')?.dataset.reason).toBe('disposed')
    expect(tabNames(w)).toEqual(['F2Canvas'])
  })
})

describe('Rename Group and Rename Flow in the Shell: re-check', () => {
  it.each([
    ['group.rename', '서버', 'module:p:api'],
    ['flow.rename', 'Canvas', 'p.ui.0002'],
  ] as const)('%s: the row gone from a tree re-read while the window is open is stale and nothing is sent', async (key, label, id) => {
    const w = await mountShell()
    await openFlow(w, 'Designer v0.2')
    rightClick(explorerRow(w, label).element)
    await flush()
    await choose(key)
    type('dma-input', `${label} 2`)
    await flush()
    expect(submitButton().disabled).toBe(false)
    server.tree = SHELL_TREE.filter((node) => node.id !== id && node.parent_id !== id)
    await w.get('[data-test="project-explorer-refresh"]').trigger('click')
    await flush()
    expect(q('dma-stale')).not.toBeNull()
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([])
  })
})

describe('Rename Group and Rename Flow in the Shell: no info command', () => {
  it('neither the Project menu nor the Group menu lists an info command, and opening them requests nothing', async () => {
    const w = await mountShell()
    rightClick(explorerRow(w, 'Alpha').element)
    await flush()
    expect(items().length).toBeGreaterThan(0)
    expect(items().map((entry) => entry.dataset.key)).not.toContain('project.info')
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    expect(items().map((entry) => entry.dataset.key)).toContain('group.rename')
    expect(items().map((entry) => entry.dataset.key)).not.toContain('group.info')
    expect(items().some((entry) => entry.title === '미구현')).toBe(false)
    expect(dialog()).toBeNull()
    expect(mutations()).toEqual([])
  })
})
