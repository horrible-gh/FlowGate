import { describe, expect, it, vi } from 'vitest'
import { createConnectionRecovery } from '@shared/connectionRecovery'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('createConnectionRecovery', () => {
  it('uses 5, 10, 20, 30 and 30 second delays and ignores a late completion after stop', async () => {
    const clock = fakeClock()
    const probe = vi.fn().mockRejectedValue(new Error('down'))
    const recovered = vi.fn()
    const loop = createConnectionRecovery(probe, recovered)

    loop.start()
    loop.start()
    for (const [index, delay] of [5000, 10000, 20000, 30000, 30000].entries()) {
      await clock.advance(delay - 1)
      expect(probe).toHaveBeenCalledTimes(index)
      await clock.advance(1)
      expect(probe).toHaveBeenCalledTimes(index + 1)
    }
    const late = deferred()
    probe.mockImplementationOnce(() => late.promise)
    await clock.advance(30000)
    loop.success()
    late.resolve()
    await settle()

    expect(recovered).toHaveBeenCalledTimes(1)
    await clock.advance(100000)
    expect(probe).toHaveBeenCalledTimes(6)
  })

  it('reports its loop starting and ending', async () => {
    const clock = fakeClock()
    const onActive = vi.fn()
    const recovered = vi.fn()
    const probe = vi.fn().mockRejectedValueOnce(new Error('down')).mockResolvedValue({})
    const loop = createConnectionRecovery(probe, recovered, onActive)

    loop.start()
    loop.start()
    expect(onActive.mock.calls).toEqual([[true]])
    await clock.advance(5000 + 10000)

    expect(recovered).toHaveBeenCalledTimes(1)
    expect(onActive.mock.calls).toEqual([[true], [false]])
    loop.stop()
    expect(onActive).toHaveBeenCalledTimes(2)
  })
})
