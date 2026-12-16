// Brings the app back to a connected state after a test made the connection check fail.
import { expect } from 'vitest'
import { connectionLost } from '@shared/connectionStatus'
import { apiFake } from '@testkit/network/apiFake'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

/** Lets the recovery probe succeed and advances the clock until the app is connected again. A no-op when it is connected. */
export async function restoreConnection(clock: FakeClock): Promise<void> {
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  for (let waited = 0; connectionLost.value && waited < 60_000; waited += 5_000) await clock.advance(5_000)
  await settle()
  expect(connectionLost.value).toBe(false)
}
