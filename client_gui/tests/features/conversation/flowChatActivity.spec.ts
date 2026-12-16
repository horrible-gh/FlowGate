import { describe, expect, it, onTestFinished } from 'vitest'
import { effectScope } from 'vue'
import { beginChatActivity, useFlowChatActivity } from '@/features/conversation/flowChatActivity'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { getRetryDelayMs } from '@shared/api'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const ACTIVE = 'GET /api/v1/ai-invoke/active'
/** Upper bound on the rounds spent waiting for resends, so a client that never stops fails the test instead of hanging it. */
const MAX_RETRY_ROUNDS = 50

/** Reads the activity of Flow "f" in project "p"; the reading stops when the test ends. */
function watchFlow() {
  const scope = effectScope()
  const states = scope.run(() => useFlowChatActivity(() => 'p', () => ['f']))!
  onTestFinished(() => scope.stop())
  return states
}

describe('the chat activity of a Flow', () => {
  it('shows local preparation and server chat activity, but ignores a live card run', async () => {
    let answer: Reply = apiFake.ok({ active: true, doc_ref: 'flow.0001-T', chat_runs: [] })
    const route = apiFake.on(ACTIVE, () => answer)
    const states = watchFlow()
    await settle()
    expect(route.requests.map((request) => request.query)).toEqual([{ group_id: 'f' }])
    expect(states.value.f).toBe(false)

    const finish = beginChatActivity('f')
    expect(states.value.f).toBe(true)
    await settle()

    answer = apiFake.ok({ chat_runs: [{ doc_ref: 'flow.other-CH' }] })
    finish()
    await settle()
    expect(states.value.f).toBe(true)

    answer = apiFake.ok({ chat_runs: [] })
    window.dispatchEvent(new Event('online'))
    await settle()
    expect(states.value.f).toBe(false)
  })

  it('reads again when completion arrives during a pending read and retains the state on a network error', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const first = apiFake.hold()
    const route = apiFake.on(ACTIVE, first.reply, apiFake.ok({ chat_runs: [{ doc_ref: 'flow-CH' }] }))
    const states = watchFlow()
    await settle()
    window.dispatchEvent(new Event('online'))
    first.release(apiFake.ok({ chat_runs: [] }))
    await settle()
    expect(route.requests).toHaveLength(2)
    expect(states.value.f).toBe(true)

    // A read that cannot reach the server is no evidence that the chat finished.
    const failing = apiFake.on(ACTIVE, networkError())
    window.dispatchEvent(new Event('online'))
    await settle()
    // The shared client sends a failed read again after the delay it reports for that attempt. Move the
    // clock by that delay each time until a delay passes with no new request: the retries are over.
    let sent = failing.requests.length
    let retriesOver = false
    for (let attempt = 0; attempt < MAX_RETRY_ROUNDS && !retriesOver; attempt += 1) {
      await clock.advance(getRetryDelayMs(attempt))
      await settle()
      retriesOver = failing.requests.length === sent
      sent = failing.requests.length
    }
    expect(retriesOver).toBe(true)
    expect(failing.requests.length).toBeGreaterThan(1)
    expect(states.value.f).toBe(true)
    await restoreConnection(clock)
  })
})
