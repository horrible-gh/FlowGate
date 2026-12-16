import { describe, expect, it, vi } from 'vitest'
import { createUndoQueue, UNDO_MS } from '@/features/flowAttachments/undo'
import { fakeClock } from '@testkit/time/fakeClock'

type Item = { key: string }
const newQueue = () => {
  const commit = vi.fn(async (_items: Item[]) => {})
  return { commit, queue: createUndoQueue<Item>(commit, () => {}) }
}

describe('undo queue of the attachment deletes', () => {
  it('sends nothing before the undo time and a row undo keeps that file only', async () => {
    const clock = fakeClock()
    const { commit, queue } = newQueue()
    queue.stage([{ key: 'a' }, { key: 'b' }])
    await clock.advance(UNDO_MS - 1)
    expect(commit).not.toHaveBeenCalled()
    queue.undoItem('a')
    await clock.advance(1)
    expect(commit.mock.calls).toEqual([[[{ key: 'b' }]]])
  })

  it('undoLast takes back the latest group and bulk is the latest group of more than one file', async () => {
    const clock = fakeClock()
    const { commit, queue } = newQueue()
    queue.stage([{ key: 'a' }, { key: 'b' }])
    queue.stage([{ key: 'c' }])
    expect(queue.bulk()?.items.map((item) => item.key)).toEqual(['a', 'b'])
    expect(queue.undoLast()).toBe(true)
    expect(queue.pending('c')).toBeUndefined()
    expect(queue.undoGroup(queue.bulk())).toBe(true)
    expect(queue.groups).toHaveLength(0)
    expect(queue.undoLast()).toBe(false)
    await clock.advance(UNDO_MS)
    expect(commit).not.toHaveBeenCalled()
  })

  it('clear cancels the countdown and a file staged twice joins one group only', async () => {
    const clock = fakeClock()
    const { commit, queue } = newQueue()
    queue.stage([{ key: 'same' }])
    queue.stage([{ key: 'same' }])
    expect(queue.groups).toHaveLength(1)
    queue.clear()
    await clock.advance(UNDO_MS)
    expect(commit).not.toHaveBeenCalled()
  })
})
