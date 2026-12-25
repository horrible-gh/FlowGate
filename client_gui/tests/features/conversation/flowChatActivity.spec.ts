import { describe, expect, it, onTestFinished } from 'vitest'
import { defineComponent } from 'vue'
import { beginChatActivity, useFlowChatActivity } from '@/features/conversation/flowChatActivity'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { getRetryDelayMs } from '@shared/api'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const ACTIVITY = 'GET /api/v1/ai-invoke/project-activity'
const answer = (...flows: unknown[]): Reply => apiFake.ok({ ok: true, flows })
/** Upper bound on the rounds spent waiting for resends, so a client that never stops fails the test instead of hanging it. */
const MAX_RETRY_ROUNDS = 50

/** Reads the activity of Flow "p.f" in project "p"; the reading stops when the test ends. */
async function watchFlow() {
  let states!: ReturnType<typeof useFlowChatActivity>
  const { wrapper } = await mountApp(defineComponent({
    setup() {
      states = useFlowChatActivity(() => 'p', () => ['p.f'])
      return () => null
    },
  }))
  onTestFinished(() => wrapper.unmount())
  return states
}

describe('the chat activity of a Flow', () => {
  it('shows local preparation and server chat activity, but ignores a live card run', async () => {
    let activity = answer({ group_id: 'p.f', run_status: 'running', chat_running: false })
    const route = apiFake.on(ACTIVITY, () => activity)
    const states = await watchFlow()
    await settle()
    expect(route.requests.map((request) => request.query)).toEqual([{ project_id: 'p' }])
    expect(states.value['p.f']).toBe(false)

    const finish = beginChatActivity('p.f')
    expect(states.value['p.f']).toBe(true)
    await settle()

    activity = answer({ group_id: 'p.f', run_status: null, chat_running: true })
    finish()
    await settle()
    expect(states.value['p.f']).toBe(true)

    activity = answer()
    window.dispatchEvent(new Event('online'))
    await settle()
    expect(states.value['p.f']).toBe(false)
  })

  it('reads again when completion arrives during a pending read and retains the state on a network error', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const first = apiFake.hold()
    const route = apiFake.on(ACTIVITY, first.reply, answer({ group_id: 'p.f', run_status: null, chat_running: true }))
    const states = await watchFlow()
    await settle()
    window.dispatchEvent(new Event('online'))
    first.release(answer())
    await settle()
    expect(route.requests).toHaveLength(2)
    expect(states.value['p.f']).toBe(true)

    // A read that cannot reach the server is no evidence that the chat finished.
    const failing = apiFake.on(ACTIVITY, networkError())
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
    expect(states.value['p.f']).toBe(true)
    await restoreConnection(clock)
  })
})
