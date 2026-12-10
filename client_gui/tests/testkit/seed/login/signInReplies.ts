// Server answers, request readers and the form fill-in of the sign-in screen and its store.
import type { VueWrapper } from '@vue/test-utils'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

export interface TokenAnswerOptions {
  /** The person must set a new password before the first use: the server says so beside the tokens, not on the person. */
  firstLogin?: boolean
}

/**
 * The body of a sign-in that is complete, in the shape the server sends: both tokens, `first_login_required` beside them
 * and the person. `n` numbers the tokens (`access-n`, `refresh-n`).
 */
export function tokenAnswer(n: number, options: TokenAnswerOptions = {}) {
  return {
    access_token: `access-${n}`,
    refresh_token: `refresh-${n}`,
    token_type: 'bearer',
    first_login_required: options.firstLogin ?? false,
    user: { user_id: '1', username: 'alice', email: 'alice@example.com', auth_source: 'local' },
  }
}

/** The 423 answer of a locked account, in the shape the server sends: the unlock time sits inside `detail`. */
export function lockedAnswer(lockedUntil: string): Reply {
  return httpError(423, { detail: { code: 'account_locked', locked_until: lockedUntil } })
}

/**
 * The reads every sign-in starts with: which sign-in methods the server offers, and the permission read that follows a
 * sign-in. Register the sign-in posts of the test after this.
 */
export function serveSignIn(options: { osLogin?: boolean } = {}): void {
  apiFake.on('GET /auth/login-options', apiFake.ok({ os_login: options.osLogin ?? false }))
  apiFake.on('GET /auth/me', apiFake.ok({ is_admin: false, roles: [] }))
}

/** The requests with this verb and path, oldest first. */
export function sentRequests(method: string, path: string): RecordedRequest[] {
  return apiFake.requests.filter((request) => request.method === method && request.path === path)
}

/** The bodies of the requests with this verb and path, oldest first. */
export function sentBodies(method: string, path: string): unknown[] {
  return sentRequests(method, path).map((request) => request.body)
}

/** Fill the two fields of the sign-in form, send it and wait for the answer. */
export async function signIn(wrapper: VueWrapper, username = 'alice', password = 'secret'): Promise<void> {
  await wrapper.get('#fg-login-username').setValue(username)
  await wrapper.get('#fg-login-password').setValue(password)
  await wrapper.get('form').trigger('submit')
  await settle(2)
}

/** Where a finished sign-in sends the browser when no `next` was asked for. */
export const landingUrl = (path = '/app'): string => `${window.location.origin}${path}`
