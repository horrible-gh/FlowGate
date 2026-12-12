import { beforeEach, describe, expect, it } from 'vitest'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { createLayoutSaveQueue } from '@/features/designer/center/layoutSaveQueue'
import type { FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'

let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
})

describe('layout save queue', () => {
  it('batches per Flow, keeps the last position per Node and sends once after the quiet time', async () => {
    const sent: Array<[string, FlowLayoutChange]> = []
    const queue = createLayoutSaveQueue((flowId, change) => { sent.push([flowId, change]) }, 100)
    queue.queuePosition('f1', 'a', 1, 1)
    await clock.advance(60)
    queue.queuePosition('f1', 'a', 5, 6)
    queue.queuePosition('f1', 'b', 7, 8)
    queue.queueViewport('f1', { x: 1, y: 2, zoom: 0.5 })
    queue.queuePosition('f2', 'z', 0, 0)
    await clock.advance(99)
    expect(sent).toEqual([])
    await clock.advance(1)
    expect(sent).toEqual([
      ['f1', { positions: [{ nodeId: 'a', x: 5, y: 6 }, { nodeId: 'b', x: 7, y: 8 }], viewport: { x: 1, y: 2, zoom: 0.5 } }],
      ['f2', { positions: [{ nodeId: 'z', x: 0, y: 0 }], viewport: null }],
    ])
    queue.flushAll()
    expect(sent).toHaveLength(2)
  })
})

describe('layout save queue — one save per Flow on the wire', () => {
  it('holds a newer batch during a running save and retries the newest values after backoff', async () => {
    const sent: Array<[string, FlowLayoutChange]> = []
    const answers: Array<{ ok: () => void; fail: () => void }> = []
    const idle: string[] = []
    const queue = createLayoutSaveQueue((flowId, change) => {
      sent.push([flowId, change])
      return new Promise<void>((ok, fail) => answers.push({ ok, fail: () => fail(new Error('network')) }))
    }, 100, (flowId) => idle.push(flowId))
    queue.queuePosition('f1', 'a', 1, 1)
    await clock.advance(100)
    queue.queuePosition('f1', 'a', 2, 2)
    queue.queueViewport('f1', { x: 3, y: 3, zoom: 1 })
    await clock.advance(100)
    queue.queuePosition('f1', 'a', 4, 4)
    queue.flush('f1')
    queue.queuePosition('f2', 'z', 0, 0)
    queue.flush('f2')
    // The second f1 batch waits for the first; another Flow is not held back.
    expect(sent.map(([flowId]) => flowId)).toEqual(['f1', 'f2'])
    expect(queue.busy('f1')).toBe(true)
    answers[0].fail()
    await clock.advance(999)
    expect(sent).toHaveLength(2)
    expect(queue.busy('f1')).toBe(true)
    await clock.advance(1)
    expect(sent[2]).toEqual(['f1', { positions: [{ nodeId: 'a', x: 4, y: 4 }], viewport: { x: 3, y: 3, zoom: 1 } }])
    expect(idle).toEqual([])
    answers[1].ok()
    answers[2].ok()
    await clock.advance(0)
    expect(idle.sort()).toEqual(['f1', 'f2'])
    expect([queue.busy('f1'), queue.busy('f2'), sent.length]).toEqual([false, false, 3])
  })
})
