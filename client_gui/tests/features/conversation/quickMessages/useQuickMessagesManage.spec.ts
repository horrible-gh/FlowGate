import { describe, expect, it, vi } from 'vitest'
import { deferred } from '@testkit/time/deferred'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'
import { loadStickyIds, stickyStorageKey, useQuickMessages } from '@/features/conversation/quickMessages/useQuickMessages'

const PROJECT = 'p'
const qm = (id: number, title: string, message: string, kind: 'sticky' | 'once', sortOrder = id): QuickMessage =>
  ({ id, title, message, kind, sortOrder })
const LIST = [qm(1, '근거', '근거를 붙여 주세요.', 'sticky'), qm(2, '짧게', '짧게 답해 주세요.', 'once'), qm(3, '표로', '표로 정리해 주세요.', 'once')]

describe('useQuickMessages management', () => {
  const make = (extra: Partial<Parameters<typeof useQuickMessages>[0]> = {}, list = LIST, canEdit = true) =>
    useQuickMessages({
      projectId: () => PROJECT,
      userId: () => 'u1',
      fetch: async () => list,
      canEdit: async () => canEdit,
      create: async (_p, input, sortOrder) => ({ id: 20, ...input, sortOrder }),
      update: async (_p, id, input) => ({ id, ...input, sortOrder: list.find((i) => i.id === id)?.sortOrder ?? 0 }),
      remove: async () => undefined,
      saveOrder: async () => undefined,
      restoreOrder: async () => undefined,
      ...extra,
    })

  it('offers management only with the edit permission', async () => {
    const q = make({}, LIST, false)
    await q.load()
    expect(q.canEdit.value).toBe(false)
    q.setEditing(true)
    expect(q.editing.value).toBe(false)
    expect(await q.create({ title: 'a', message: 'b', kind: 'once' })).toBe(false)
    expect(await q.remove(1)).toBe(false)
    expect(await q.move(1, 2)).toBe('denied')
  })

  it('does not turn buttons on or off while editing and leaves edit mode on a reload', async () => {
    const q = make()
    await q.load()
    q.setEditing(true)
    q.toggle(2)
    expect(q.toggleAt(0)).toBe(true)
    expect(q.active.value).toEqual([])
    await q.load()
    expect(q.editing.value).toBe(false)
    q.toggle(2)
    expect(q.active.value.map((i) => i.id)).toEqual([2])
  })

  it('a changed kind drops the old on-state; a deleted once button drops out of the next send', async () => {
    const q = make({ update: async (_p, id, input) => ({ id, ...input, sortOrder: id }) })
    await q.load()
    q.toggle(1)
    q.toggle(2)
    expect(await q.update(1, { title: '근거', message: '근거를 붙여 주세요.', kind: 'once' })).toBe(true)
    expect(q.items.value.find((i) => i.id === 1)?.kind).toBe('once')
    expect(q.active.value.map((i) => i.id)).toEqual([2])
    expect(loadStickyIds('u1', PROJECT)).toEqual([])
    expect(await q.remove(2)).toBe(true)
    expect(q.active.value).toEqual([])
    expect(q.items.value.map((i) => i.id)).toEqual([1, 3])
  })

  it('a failed create / update / delete changes nothing', async () => {
    const boom = async () => { throw new Error('server') }
    const q = make({ create: boom, update: boom, remove: boom })
    await q.load()
    q.toggle(1)
    expect(await q.create({ title: 'a', message: 'b', kind: 'once' })).toBe(false)
    expect(await q.update(1, { title: 'a', message: 'b', kind: 'once' })).toBe(false)
    expect(await q.remove(1)).toBe(false)
    expect(q.items.value).toEqual(LIST)
    expect(q.active.value.map((i) => i.id)).toEqual([1])
  })

  it('moves a button, saves the order, and puts the old order back after a failed save', async () => {
    const saveOrder = vi.fn(async () => undefined)
    const q = make({ saveOrder })
    await q.load()
    expect(await q.move(3, 0)).toBe('moved')
    expect(q.items.value.map((i) => i.id)).toEqual([3, 1, 2])
    expect(q.items.value.map((i) => i.sortOrder)).toEqual([1, 2, 3])
    expect(saveOrder).toHaveBeenCalledWith(PROJECT, LIST, [3, 1, 2])
    const failing = make({ saveOrder: async () => { throw new Error('server') } })
    await failing.load()
    expect(await failing.move(1, 2)).toBe('restored')
    expect(failing.items.value.map((i) => i.id)).toEqual([1, 2, 3])
  })

  // A small stand-in for the server: rows keep their sort_order, a PATCH writes one of them.
  const fakeServer = (rows: readonly QuickMessage[] = LIST) => {
    const stored = new Map(rows.map((r) => [r.id, r.sortOrder]))
    const view = () => rows.map((r) => ({ ...r, sortOrder: stored.get(r.id)! })).sort((a, b) => a.sortOrder - b.sortOrder || a.id - b.id)
    return { stored, view, ids: () => view().map((r) => r.id) }
  }

  it('ignores a move made while the previous order is still being saved, so the server ends with the order shown', async () => {
    const server = fakeServer()
    const gate = deferred<void>()
    const calls: number[][] = []
    const q = make({
      fetch: async () => server.view(),
      saveOrder: async (_p, _before, order) => {
        calls.push([...order])
        await gate.promise
        order.forEach((id, index) => server.stored.set(id, index + 1))
      },
    })
    await q.load()
    const first = q.move(1, 2)
    expect(q.ordering.value).toBe(true)
    expect(await q.move(1, 0)).toBe('busy')
    expect(q.items.value.map((i) => i.id)).toEqual([2, 3, 1])
    gate.resolve()
    expect(await first).toBe('moved')
    expect(q.ordering.value).toBe(false)
    expect(calls).toEqual([[2, 3, 1]])
    expect(q.items.value.map((i) => i.id)).toEqual(server.ids())
    // once the save is done the next move is taken and ends in the same order on both sides
    expect(await q.move(1, 0)).toBe('moved')
    expect(q.items.value.map((i) => i.id)).toEqual([1, 2, 3])
    expect(server.ids()).toEqual([1, 2, 3])
  })

  it('after a save that stored only some rows, writes the old order back to the server and shows it', async () => {
    const server = fakeServer()
    const q = make({
      fetch: async () => server.view(),
      // rows 3 and 2 are stored, then the save fails (row 1 never gets its new position)
      saveOrder: async (_p, _before, order) => {
        server.stored.set(order[0], 1)
        server.stored.set(order[1], 2)
        throw new Error('server')
      },
      restoreOrder: async (_p, before) => { before.forEach((item) => server.stored.set(item.id, item.sortOrder)) },
    })
    await q.load()
    expect(await q.move(3, 0)).toBe('restored')
    expect(server.stored.get(3)).toBe(3)
    expect(server.ids()).toEqual([1, 2, 3])
    expect(q.items.value.map((i) => i.id)).toEqual(server.ids())
    expect(q.items.value.map((i) => i.sortOrder)).toEqual([1, 2, 3])
    expect(q.ordering.value).toBe(false)
  })

  it('when the old order cannot be written back either, shows what the server has instead of the old order', async () => {
    const server = fakeServer()
    const q = make({
      fetch: async () => server.view(),
      saveOrder: async (_p, _before, order) => {
        server.stored.set(order[0], 1)
        server.stored.set(order[1], 2)
        throw new Error('server')
      },
      restoreOrder: async () => { throw new Error('server') },
    })
    await q.load()
    expect(await q.move(3, 0)).toBe('unrestored')
    expect(q.items.value.map((i) => i.id)).toEqual(server.ids())
    expect(server.ids()).not.toEqual([1, 2, 3])
    expect(q.ordering.value).toBe(false)
    // and the row can be moved again afterwards
    expect(await q.move(1, 0)).toBe('unrestored')
  })

  it('a move that does not change anything is not saved', async () => {
    const saveOrder = vi.fn(async () => undefined)
    const q = make({ saveOrder })
    await q.load()
    expect(await q.move(2, 1)).toBe('moved')
    expect(saveOrder).not.toHaveBeenCalled()
  })

  it('forgets a stored sticky button whose message no longer exists', async () => {
    localStorage.setItem(stickyStorageKey('u1', PROJECT), JSON.stringify([1, 99]))
    const q = make()
    await q.load()
    expect(q.active.value.map((i) => i.id)).toEqual([1])
    expect(loadStickyIds('u1', PROJECT)).toEqual([1])
  })
})
