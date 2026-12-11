import { afterEach, describe, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { useSelfHeal } from '@shared/selfHeal'
import { pageVisibility } from '@testkit/seed/shared/pageVisibility'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const scopes: Array<ReturnType<typeof effectScope>> = []
afterEach(() => { scopes.splice(0).forEach((scope) => scope.stop()) })

/** A panel whose reads fail `failures` times and then succeed. A read lasts until the test calls `finishRead`. */
function panel(failures: number) {
  const failed = ref(false)
  const busy = ref(false)
  let left = failures
  let reading: Deferred | null = null
  const reload = vi.fn(() => {
    busy.value = true
    const read = deferred()
    reading = read
    void read.promise.then(() => {
      busy.value = false
      failed.value = left-- > 0
    })
  })
  const scope = effectScope()
  scopes.push(scope)
  const heal = scope.run(() => useSelfHeal({ failed: () => failed.value, busy: () => busy.value, reload }))!
  const finishRead = async () => {
    reading!.resolve()
    await settle()
  }
  return { failed, busy, reload, heal, scope, finishRead }
}

describe('useSelfHeal', () => {
  it('reads a failed panel again after 5 s, 10 s, 20 s and then every 30 s, and stops once it is healthy', async () => {
    const clock = fakeClock()
    const p = panel(4)

    p.failed.value = true
    // The expected waits are written out here on purpose: they must not come from the product constant.
    const waits = [5000, 10_000, 20_000, 30_000, 30_000]
    for (const [index, wait] of waits.entries()) {
      await clock.advance(wait - 1)
      expect(p.reload).toHaveBeenCalledTimes(index)
      await clock.advance(1)
      expect(p.reload).toHaveBeenCalledTimes(index + 1)
      await p.finishRead()
    }

    // The fifth read succeeds: nothing more.
    expect(p.failed.value).toBe(false)
    await clock.advance(10 * 60_000)
    expect(p.reload).toHaveBeenCalledTimes(5)
  })

  it('does nothing while the panel is healthy, and starts over at 5 s after the next failure', async () => {
    const clock = fakeClock()
    const p = panel(0)

    await clock.advance(10 * 60_000)
    expect(p.reload).not.toHaveBeenCalled()
    p.failed.value = true
    await clock.advance(5000)
    expect(p.reload).toHaveBeenCalledTimes(1)
    await p.finishRead()
    expect(p.failed.value).toBe(false)
    p.failed.value = true
    await clock.advance(4999)
    expect(p.reload).toHaveBeenCalledTimes(1)
    await clock.advance(1)

    expect(p.reload).toHaveBeenCalledTimes(2)
  })

  it('waits for a read in flight instead of sending another', async () => {
    const clock = fakeClock()
    const p = panel(0)

    p.failed.value = true
    p.busy.value = true
    await clock.advance(30_000)
    expect(p.reload).not.toHaveBeenCalled()
    p.busy.value = false
    await clock.advance(5000)

    expect(p.reload).toHaveBeenCalledTimes(1)
  })

  it('reads at once when the connection is back (fg:connection_recovered)', async () => {
    fakeClock()
    const p = panel(5)

    p.failed.value = true
    window.dispatchEvent(new Event('fg:connection_recovered'))
    expect(p.reload).toHaveBeenCalledTimes(1)
    // A signal during the read changes nothing.
    window.dispatchEvent(new Event('fg:connection_recovered'))
    expect(p.reload).toHaveBeenCalledTimes(1)
    await p.finishRead()
    window.dispatchEvent(new Event('fg:connection_recovered'))
    expect(p.reload).toHaveBeenCalledTimes(2)
    // 'online' is the panels' own signal (one signal, one read).
    await p.finishRead()
    window.dispatchEvent(new Event('online'))

    expect(p.reload).toHaveBeenCalledTimes(2)
  })

  it('waits while the page is hidden and reads as soon as it is shown again', async () => {
    const clock = fakeClock()
    const page = pageVisibility()
    const p = panel(5)

    page.hide()
    p.failed.value = true
    await clock.advance(5 * 60_000)
    expect(p.reload).not.toHaveBeenCalled()
    page.show()

    expect(p.reload).toHaveBeenCalledTimes(1)
  })

  it('is followed by the next read when a reload fails at once without ever being busy', async () => {
    const clock = fakeClock()
    const failed = ref(true)
    const reload = vi.fn()
    const scope = effectScope()
    scopes.push(scope)

    scope.run(() => useSelfHeal({ failed: () => failed.value, busy: () => false, reload }))
    await clock.advance(5000)
    expect(reload).toHaveBeenCalledTimes(1)
    await clock.advance(10000)

    expect(reload).toHaveBeenCalledTimes(2)
  })

  it('stops with its scope', async () => {
    const clock = fakeClock()
    const p = panel(5)

    p.failed.value = true
    p.scope.stop()
    window.dispatchEvent(new Event('fg:connection_recovered'))
    await clock.advance(5 * 60_000)

    expect(p.reload).not.toHaveBeenCalled()
  })
})
