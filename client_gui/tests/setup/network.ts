import { afterAll, afterEach, beforeEach } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

// Never expose the real transport between tests. An asynchronous callback from a finished test
// must be reported as an unserved request, not reach the live server.
apiFake.install()

beforeEach(() => {
  try {
    apiFake.assertNoUnmatched()
  } finally {
    apiFake.reset()
    apiFake.install()
  }
})

afterEach(async () => {
  // Allow the unmount and its final promise callbacks to finish against their own routes.
  await settle()
  try {
    apiFake.assertNoUnmatched()
  } finally {
    apiFake.reset()
  }
})

afterAll(async () => {
  await settle()
  try {
    apiFake.assertNoUnmatched()
  } finally {
    apiFake.reset()
  }
})
