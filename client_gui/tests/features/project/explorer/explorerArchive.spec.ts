import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import {
  NODES, TREE_ROUTE, doubleClickRow, expandGroup, labels, mountExplorer, row, serveTree, treeBody, treeReads,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

describe('archive visibility and independent tree caches', () => {
  it('hides archives from search, reveals them dimmed with the toggle, then restores into the normal tree', async () => {
    let archived = true
    apiFake.on(TREE_ROUTE, (request) => apiFake.ok(treeBody(NODES
      .filter((node) => node.id !== 'p.ui.0002' || !archived || request.query.include_archived === 'true')
      .map((node) => (node.id === 'p.ui.0002' ? { ...node, archived_at: archived ? '2026-01-01' : null } : node)))))
    apiFake.on('POST /api/v1/flows/:flow/restore', () => {
      archived = false
      return apiFake.ok({ ok: true, archived: false, archived_at: null, archived_by: null, eligible: true, reason: null })
    })
    const w = await mountExplorer()
    await expandGroup(w, 'UI 개선')
    expect(labels(w, 'flow')).not.toContain('Canvas')
    await w.get('input[type="text"]').setValue('Canvas')
    expect(labels(w, 'flow')).toEqual([])
    await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
    await settle(3)
    expect(labels(w, 'flow')).toEqual(['Canvas'])
    expect(row(w, 'Canvas').classes()).toContain('is-archived')
    await doubleClickRow(w, 'Canvas')
    expect(w.emitted('activate-flow')?.at(-1)?.[0]).toMatchObject({ flowId: 'p.ui.0002' })
    await row(w, 'Canvas').trigger('keydown', { key: 'Enter' })
    expect(w.emitted('activate-flow')).toHaveLength(2)
    await useProjectStore().setFlowArchived('p', 'p.ui.0002', false)
    expect(apiFake.requests.filter((request) => request.method === 'POST').map((request) => request.path)).toEqual(['/api/v1/flows/p.ui.0002/restore'])
    await w.get('[data-test="project-explorer-include-archived"]').setValue(false)
    await settle(3)
    expect(labels(w, 'flow')).toEqual(['Canvas'])
    expect(treeReads().at(-1)?.query).toMatchObject({ include_terminal: 'false', include_archived: 'false', force: 'true' })
  })

  it('keeps all four cache variants distinct and invalidates all of them after a restore', async () => {
    setActivePinia(createPinia())
    serveTree()
    const store = useProjectStore()
    for (const includeTerminal of [false, true]) {
      for (const includeArchived of [false, true]) await store.fetchGroupTree('p', { includeTerminal, includeArchived })
    }
    expect(treeReads()).toHaveLength(4)
    await store.fetchGroupTree('p', { includeTerminal: true, includeArchived: true })
    expect(treeReads()).toHaveLength(4)
    store.invalidateGroupTree('p')
    for (const t of [false, true]) {
      for (const a of [false, true]) expect(store.getCachedGroupTree('p', t, a)).toBeUndefined()
    }
  })
})
