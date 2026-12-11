import { describe, expect, it } from 'vitest'
import { probeTimeout } from '@testkit/seed/shared/timeoutProbe'
import { fakeClock } from '@testkit/time/fakeClock'

// Only the exact start of a Flow run (a POST to the runs path of one Flow) gets 130 seconds. Each case sends the request to
// a server that never answers and checks, on the fake clock, that it is given up exactly at the limit.

const ON_TIME = { giveUpBeforeLimit: false, giveUpAtLimit: true }

describe('the time limit of a Flow run request', () => {
  it.each([
    ['post', '/api/v1/flows/f/runs', 130_000],
    ['POST', '/api/v1/flows/f/runs?mode=step', 130_000],
    ['get', '/api/v1/flows/f/runs', 30_000],
    ['get', '/api/v1/flows/f/runs/current', 30_000],
    ['get', '/api/v1/flows/f/runs/commands/cid', 30_000],
    ['post', '/api/v1/flows/f/runs/commands/cid/void', 30_000],
    ['post', '/api/v1/runs/r/pause', 30_000],
    ['post', '/api/v1/runs/r/resume', 30_000],
    ['post', '/api/v1/runs/r/stop', 30_000],
    ['post', '/api/v1/flows/f/runs/child', 30_000],
    ['post', '/prefix/api/v1/flows/f/runs', 30_000],
  ])('gives %s %s a limit of %i ms', async (method, url, limit) => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method, url, data: {} }, limit)).toEqual(ON_TIME)
  })

  it('respects a limit set by the caller', async () => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'post', url: '/api/v1/flows/f/runs', data: {}, timeout: 1_000 }, 1_000))
      .toEqual(ON_TIME)
  })
})
