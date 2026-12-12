import { describe, expect, it, vi } from 'vitest'
import { type QuickMessage } from '@/features/conversation/quickMessages/api'
import { loadStickyIds, stickyStorageKey, useQuickMessages } from '@/features/conversation/quickMessages/useQuickMessages'

const PROJECT = 'p'

const qm = (id: number, title: string, message: string, kind: 'sticky' | 'once', sortOrder = id): QuickMessage =>
  ({ id, title, message, kind, sortOrder })
const LIST = [qm(1, '근거', '근거를 붙여 주세요.', 'sticky'), qm(2, '짧게', '짧게 답해 주세요.', 'once'), qm(3, '표로', '표로 정리해 주세요.', 'once')]

const make = (fetch: (projectId: string) => Promise<QuickMessage[]> = async () => LIST) =>
  useQuickMessages({ projectId: () => PROJECT, userId: () => 'u1', fetch, canEdit: async () => false })

describe('useQuickMessages', () => {
  it('toggles sticky and once buttons; only on buttons are active, in row order', async () => {
    const q = make()
    await q.load()
    expect(q.visible.value).toBe(true)
    q.toggle(3)
    q.toggle(1)
    expect(q.active.value.map((i) => i.id)).toEqual([1, 3])
    q.toggle(3)
    expect(q.active.value.map((i) => i.id)).toEqual([1])
  })

  it('keeps sticky buttons on across a reload (F5) per user and project; once buttons start off', async () => {
    const q = make()
    await q.load()
    q.toggle(1)
    q.toggle(2)
    expect(loadStickyIds('u1', PROJECT)).toEqual([1])
    const again = make()
    await again.load()
    expect(again.active.value.map((i) => i.id)).toEqual([1])
    const other = useQuickMessages({ projectId: () => PROJECT, userId: () => 'u2', fetch: async () => LIST, canEdit: async () => false })
    await other.load()
    expect(other.active.value).toEqual([])
  })

  it('consume turns off only the once buttons that were sent', async () => {
    const q = make()
    await q.load()
    q.toggle(1)
    q.toggle(2)
    const sent = q.active.value
    q.toggle(3)
    q.consume(sent)
    expect(q.active.value.map((i) => i.id)).toEqual([1, 3])
  })

  it('a failed load hides the row, adds nothing and leaves the stored sticky state alone', async () => {
    localStorage.setItem(stickyStorageKey('u1', PROJECT), JSON.stringify([1]))
    const q = make(vi.fn(async () => { throw Object.assign(new Error('forbidden'), { response: { status: 403 } }) }))
    await q.load()
    expect(q.status.value).toBe('hidden')
    expect(q.active.value).toEqual([])
    expect(q.toggleAt(0)).toBe(false)
    expect(loadStickyIds('u1', PROJECT)).toEqual([1])
    const later = make()
    await later.load()
    expect(later.active.value.map((i) => i.id)).toEqual([1])
  })
})
