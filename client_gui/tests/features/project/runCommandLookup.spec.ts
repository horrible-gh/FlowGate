import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { commandIdentityOf, lookupFlowRunCommand, voidFlowRunCommand } from '@/features/project/flowRunApi'
import {
  bareRefusal, expiredSession, getRetryWaitMs, LOOKUP_ROUTE, refused, VOID_ROUTE, X,
} from '@testkit/seed/features/project/runFixtures'

let clock: FakeClock

beforeEach(() => {
  fixedRandom(0)
  clock = fakeClock()
})

afterEach(async () => {
  await restoreConnection(clock)
  clock.restore()
})

describe('run command lookup contract and deployment detection', () => {
  it.each([404, 405])('a %i without an envelope means a legacy server, and an enveloped one is a failed lookup', async (status) => {
    apiFake.on(LOOKUP_ROUTE, bareRefusal(status))
    expect((await lookupFlowRunCommand('f', X)).kind).toBe('legacy')
    apiFake.on(LOOKUP_ROUTE, refused(status))
    expect((await lookupFlowRunCommand('f', X)).kind).toBe('failed')
    apiFake.on(VOID_ROUTE, bareRefusal(status))
    expect((await voidFlowRunCommand('f', X)).kind).toBe('legacy')
  })

  it.each([401, 403, 408, 422, 500, 503])('HTTP %i is a failed lookup, never a legacy one', async (status) => {
    if (status === 401) expiredSession()
    apiFake.on(LOOKUP_ROUTE, refused(status))
    const lookup = lookupFlowRunCommand('f', X)
    await settle()
    // Only 502 to 504 are re-sent; the wait is the same for every row and no other status leaves a timer.
    await clock.advance(getRetryWaitMs())
    expect((await lookup).kind).toBe('failed')
  })

  it('only an enveloped flow_not_found clears the flow, and a malformed 200 stays failed', async () => {
    apiFake.on(LOOKUP_ROUTE, refused(404, 'flow_not_found'))
    expect((await lookupFlowRunCommand('f', X)).kind).toBe('flow_gone')
    for (const data of [{}, { found: true, run_id: 'run_1', command_seq: 0 }, { found: true, run_id: 'bad/path', command_seq: 1 }, { found: false, voided: 'true' }]) {
      apiFake.on(LOOKUP_ROUTE, apiFake.ok(data))
      expect((await lookupFlowRunCommand('f', X)).kind).toBe('failed')
    }
  })

  it('validates the command identity strictly', () => {
    const valid = { command_request_id: X, run_id: 'run_1', command_seq: 2, replayed: true }
    expect(commandIdentityOf(valid)).toMatchObject({ commandRequestId: X, commandSeq: 2 })
    for (const change of [{ command_request_id: 'bad' }, { run_id: '../bad' }, { command_seq: 0 }, { command_seq: 1.1 }, { replayed: 'true' }]) {
      expect(commandIdentityOf({ ...valid, ...change })).toBeUndefined()
    }
  })
})
