import { afterEach, beforeEach } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'

// A test never reaches a real server: XHR and fetch are replaced by apiFake for every test, and a request
// that no test set a reply for fails that test.
beforeEach(() => {
  apiFake.install()
})

afterEach(() => {
  try {
    apiFake.assertNoUnmatched()
  } finally {
    apiFake.uninstall()
  }
})
