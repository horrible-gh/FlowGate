import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { loadCurrentUser, setCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import {
  TREE_ROUTE, account, click, createRequests, el, input, openDialog, optionReads, projectOf, serveFlowCreate,
  treeReads,
} from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

const groupTree = (pid = 'p') => ({ data: { nodes: [
  { id: `project:${pid}`, parent_id: null, node_type: 'project', label: pid },
  { id: 'G_FALLBACK', parent_id: `project:${pid}`, node_type: 'module', label: 'fallback-module', title: 'Fallback group' },
  { id: 'G_MENU', parent_id: `project:${pid}`, node_type: 'module', label: 'menu-module', title: 'Menu group' },
  { id: 'G_PICKED', parent_id: `project:${pid}`, node_type: 'module', label: 'picked-module', title: 'Picked group' },
] } })
const selected = () => el<HTMLSelectElement>('group').value

beforeEach(() => {
  serveFlowCreate()
  apiFake.on(TREE_ROUTE, (request) => apiFake.ok(groupTree(projectOf(request))))
})
afterEach(() => {
  setCurrentUser(null)
})

describe('context-menu group selection', () => {
  it('uses the calling group when open and groupId are assigned together, including the create payload', async () => {
    const pending = apiFake.hold()
    apiFake.on(TREE_ROUTE, pending.reply)
    const w = await openDialog({ open: false, groupId: 'G_FALLBACK' })
    await w.setProps({ open: true, groupId: 'G_MENU' })
    pending.release(apiFake.ok(groupTree()))
    await settle(3)
    expect(selected()).toBe('G_MENU')
    expect(el<HTMLSelectElement>('group').selectedOptions[0].textContent).toBe('Menu group')
    await input('title', 'Menu flow')
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ project_id: 'p', module: 'menu-module' })])
  })

  it.each(['user', 'userStatus'])('preserves a direct group choice through %s refresh and submits its module', async (refresh) => {
    await openDialog({ groupId: 'G_MENU' })
    await settle()
    await input('group', 'G_PICKED')
    await input('title', 'Keep selection')
    await input('base', 'feature')
    if (refresh === 'user') {
      account()
    } else {
      const auth = apiFake.hold()
      apiFake.on('GET /auth/me', auth.reply)
      const pending = loadCurrentUser()
      await settle()
      expect(selected()).toBe('G_PICKED')
      auth.release(apiFake.ok({ username: 'alice', is_admin: false }))
      await pending
    }
    await settle(3)
    expect(selected()).toBe('G_PICKED')
    expect(el<HTMLInputElement>('title').value).toBe('Keep selection')
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ module: 'picked-module', work_base_ref: 'feature' })])
  })

  it('does not overwrite a direct choice when the calling group prop changes', async () => {
    const w = await openDialog({ groupId: 'G_MENU' })
    await settle()
    await input('group', 'G_PICKED')
    await w.setProps({ groupId: 'G_FALLBACK' })
    await settle()
    expect(selected()).toBe('G_PICKED')
    expect(treeReads()).toHaveLength(1)
    expect(optionReads()).toHaveLength(1)
  })

  it.each(['G_MENU', 'G_MISSING'])('validates a late calling group (%s) without reloading or resetting other inputs', async (groupId) => {
    const w = await openDialog({ groupId: 'G_FALLBACK' })
    await settle()
    await input('title', 'Preserved title')
    await input('base', 'feature')
    await w.setProps({ groupId })
    await settle()
    expect(selected()).toBe(groupId === 'G_MENU' ? 'G_MENU' : '')
    expect(el<HTMLInputElement>('title').value).toBe('Preserved title')
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    expect(treeReads()).toHaveLength(1)
    expect(optionReads()).toHaveLength(1)
    await click('submit')
    if (groupId === 'G_MISSING') {
      expect(document.querySelector('#dfc-group-error')).not.toBeNull()
      expect(createRequests()).toEqual([])
    } else {
      expect(createRequests()).toEqual([expect.objectContaining({ module: 'menu-module' })])
    }
  })

  it('leaves a missing calling group empty and blocks creation with the existing group error', async () => {
    await openDialog({ groupId: 'G_MISSING' })
    await settle()
    expect(selected()).toBe('')
    await input('title', 'Missing group')
    await click('submit')
    expect(document.querySelector('#dfc-group-error')).not.toBeNull()
    expect(el('group').getAttribute('aria-invalid')).toBe('true')
    expect(createRequests()).toEqual([])
  })

  it.each([true, false])('an archived calling group is kept, alone among the archived ones, only when asked (%s)', async (keepArchivedGroup) => {
    const archived = (id: string) => ({ id, parent_id: 'project:p', node_type: 'module', label: id, title: id, archived_at: '2026-01-01T00:00:00Z' })
    apiFake.on(TREE_ROUTE, (request) => apiFake.ok({ data: { nodes: [
      ...groupTree().data.nodes, ...(request.query.include_archived === 'true' ? [archived('G_OLD'), archived('G_OLDER')] : []),
    ] } }))
    await openDialog({ groupId: 'G_OLD', keepArchivedGroup })
    await settle(3)
    expect(selected()).toBe(keepArchivedGroup ? 'G_OLD' : '')
    const listed = Array.from(el<HTMLSelectElement>('group').options).map((option) => option.value).filter((value) => value.startsWith('G_'))
    expect(listed).toEqual(['G_FALLBACK', 'G_MENU', 'G_PICKED', ...(keepArchivedGroup ? ['G_OLD'] : [])])
  })

  it.each([null, undefined])('keeps the first-group default when no calling group is supplied (%s)', async (groupId) => {
    await openDialog({ groupId })
    await settle()
    expect(selected()).toBe('G_FALLBACK')
  })

  it('resets direct selection on consecutive opens and cancellation followed by reopen', async () => {
    const w = await openDialog({ groupId: 'G_MENU' })
    await settle()
    expect(selected()).toBe('G_MENU')
    await input('group', 'G_PICKED')
    await w.setProps({ open: false })
    await w.setProps({ open: true, groupId: 'G_FALLBACK' })
    await settle()
    expect(selected()).toBe('G_FALLBACK')
    await input('group', 'G_PICKED')
    await click('cancel')
    expect(w.emitted('close')).toHaveLength(1)
    await w.setProps({ open: false })
    await w.setProps({ open: true, groupId: 'G_MENU' })
    await settle()
    expect(selected()).toBe('G_MENU')
  })

  it('resets direct selection on project change and accepts the next calling group', async () => {
    const w = await openDialog({ groupId: 'G_MENU' })
    await settle()
    await input('group', 'G_PICKED')
    await w.setProps({ projectId: 'q' })
    await settle()
    expect(selected()).toBe('G_MENU')
    await w.setProps({ groupId: 'G_FALLBACK' })
    await settle()
    expect(selected()).toBe('G_FALLBACK')
    await input('title', 'New project')
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ project_id: 'q', module: 'fallback-module' })])
  })
})
