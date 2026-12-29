import { flushTreeReports, newTreeReportId, reportTreeFailure } from './treeReadReports'
import { addRunStartReport, flushRunStartReports, type RunStartReport } from './runStartReports'
import axios, {
  AxiosError,
  type AxiosInstance,
  type AxiosRequestConfig,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from 'axios'
import i18n from './i18n'
import { resolveApiErrorWithFallbackText } from './apiErrors'
import { resolveSafeReturnPath } from './auth'
import { announceAuthSessionEnded } from './authSessionSignal'
import {
  beginVisibilityRecoveryTick,
  recordVisibilityRecovery,
} from './diagnostics/runtimeDiagnostics'

interface RefreshResponse {
  access_token: string
  refresh_token: string
  token_type?: string
}

import { notifyGetRetry } from './requestRecovery'
import { createConnectionRecovery } from './connectionRecovery'
import { connectionLost, setConnectionLost } from './connectionStatus'
import { createConnectionGate } from './connectionGate'
import { SUPPRESS_FORBIDDEN_FLAG, isQuietForbiddenPath, reportForbidden } from './permissions/forbidden'
import { reportRequestLeaving } from './permissions/requestSignal'
import {
  SHARED_REFRESH_KEY,
  publishSharedRefresh,
  readSharedRefresh,
  refreshIsShared,
  shouldReuseSiblingRefresh,
  sleep,
  withRefreshLock,
} from './apiRefreshLock'
import { DEFAULT_TIMEOUT_MS, slowRequestTimeout } from './apiTimeouts'

// The cross-tab refresh coordination (Finding C, B6) lives in shared/apiRefreshLock.ts and the per-path timeouts in
// shared/apiTimeouts.ts; both are re-exported here so callers and tests keep importing from '@shared/api'.
export {
  REFRESH_LOCK_NAME,
  REFRESH_MUTEX_KEY,
  SHARED_REFRESH_KEY,
  publishSharedRefresh,
  readSharedRefresh,
  refreshIsShared,
  shouldReuseSiblingRefresh,
  withRefreshLock,
  withStorageRefreshMutex,
} from './apiRefreshLock'
export type { SharedRefreshResult } from './apiRefreshLock'
export { GIT_APPROVAL_TIMEOUT_MS } from './apiTimeouts'
// For the API files that find a 403 inside a combined answer: it is reported like the 403 of a request of its own.
export { reportForbidden } from './permissions/forbidden'

interface RetryableRequestConfig extends InternalAxiosRequestConfig {
  _retry?: boolean
  /** B4: how many times this GET was already re-sent after a transient failure. */
  _getRetryCount?: number
  /** This call shows its own refusal: the common "no permission" box is not raised for its 403. */
  fgSuppressForbidden?: boolean
  /** 401 answers that are this call's own refusal, not a session end: every 401 (`true`) or those whose `detail` is listed. */
  fgBusinessUnauthorized?: BusinessUnauthorized
}

export type BusinessUnauthorized = true | readonly string[]

/** Request config declaring which 401 answers the caller handles itself; they are handed back without a refresh. */
export const businessUnauthorized = (codes: BusinessUnauthorized): AxiosRequestConfig => {
  const config: AxiosRequestConfig & Pick<RetryableRequestConfig, 'fgBusinessUnauthorized'> = { fgBusinessUnauthorized: codes }
  return config
}

const isBusinessUnauthorized = (config: RetryableRequestConfig, data: unknown): boolean => {
  const declared = config.fgBusinessUnauthorized
  if (declared === true) return true
  if (!declared) return false
  const detail = data && typeof data === 'object' ? (data as { detail?: unknown }).detail : undefined
  return typeof detail === 'string' && declared.includes(detail)
}

export const getBaseUrl = (): string =>
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8088/flowgate'

const getRefreshTokenStorage = (): Storage | null => {
  if (localStorage.getItem('fg_refresh_token')) {
    return localStorage
  }
  if (sessionStorage.getItem('fg_refresh_token')) {
    return sessionStorage
  }
  return null
}

const getStoredRefreshToken = (): string | null =>
  getRefreshTokenStorage()?.getItem('fg_refresh_token') ?? null

const storeRefreshToken = (token: string) => {
  const storage = getRefreshTokenStorage() ?? sessionStorage
  localStorage.removeItem('fg_refresh_token')
  sessionStorage.removeItem('fg_refresh_token')
  storage.setItem('fg_refresh_token', token)
}

const clearStoredAuth = () => {
  // the session's unsent work (Flow attachment deletes) goes with the tokens.
  announceAuthSessionEnded()
  clearProactiveRefresh()
  delete window.__accessToken__
  sessionStorage.removeItem('fg_access_token')
  localStorage.removeItem('fg_refresh_token')
  sessionStorage.removeItem('fg_refresh_token')
  localStorage.removeItem(SHARED_REFRESH_KEY)
}

const tokenChannel: BroadcastChannel | null =
  typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('fg_auth') : null

const adoptRotatedToken = (token: string) => {
  if (token === window.__accessToken__) return
  window.__accessToken__ = token
  sessionStorage.setItem('fg_access_token', token)
  // Reuse the 0021 rotation signal: the project event hub (projectEvents.ts) replaces a stream that is not open with
  // one carrying the new token.
  window.dispatchEvent(new CustomEvent('fg:access_token_refreshed', { detail: { token } }))
}

tokenChannel?.addEventListener('message', (event: MessageEvent) => {
  // Only react while this tab shares the session (remember-me); never overwrite or drop an
  // independent session-only login that happens to live in another tab of the same origin.
  if (!refreshIsShared()) return
  const msg = event.data as { type?: string; access?: string } | null
  if (msg?.type === 'token' && typeof msg.access === 'string') {
    adoptRotatedToken(msg.access)
  } else if (msg?.type === 'logout') {
    clearStoredAuth()
  }
})

const api: AxiosInstance = axios.create({
  baseURL: getBaseUrl(),
  headers: { 'Content-Type': 'application/json' },
  timeout: DEFAULT_TIMEOUT_MS,
})

type TreeTiming = { start: number; id: string; owner: string; project: string; screen: 'full_tree' | 'designer_tree' }
const treeTimings = new WeakMap<object, TreeTiming>()
function reportOwner(): string {
  try {
    const token = window.__accessToken__ || sessionStorage.getItem('fg_access_token') || ''
    const payload = token.split('.')[1] ?? ''
    return String(JSON.parse(atob(payload.replace(/-/g, '+').replace(/_/g, '/'))).sub || '')
  } catch { return '' }
}
// Bare transport: a diagnostic failure must not refresh auth, redirect, retry or emit diagnostics.
const sendClientReport = async (owner: string, kind: 'tree-read-failed' | 'run-start-trouble', report: unknown) => {
  if (!owner || owner !== reportOwner()) throw new Error('report owner changed')
  return axios.post(`${getBaseUrl()}/api/v1/client-reports/${kind}`, report, {
    headers: { Authorization: `Bearer ${window.__accessToken__ || sessionStorage.getItem('fg_access_token') || ''}` },
    timeout: 10_000,
  })
}
const sendTreeReportFor = (owner: string) => (report: import('./treeReadReports').TreeReport) => sendClientReport(owner, 'tree-read-failed', report)
const sendRunStartReportFor = (owner: string) => (body: Record<string, unknown>) => sendClientReport(owner, 'run-start-trouble', body)
export const reportRunStart = (report: RunStartReport) => {
  const owner = reportOwner()
  return addRunStartReport(owner, report, sendRunStartReportFor(owner))
}
export const flushPendingRunStartReports = () => {
  const owner = reportOwner()
  return flushRunStartReports(owner, sendRunStartReportFor(owner))
}
export const flushPendingTreeReports = () => {
  const owner = reportOwner()
  return flushTreeReports(owner, sendTreeReportFor(owner))
}
// 0060 (22:09): while the connection is lost, GETs wait for it in shared/connectionGate instead of going out.
const connectionGate = createConnectionGate(() => connectionLost.value)

// Failed without being sent: the same error a dropped connection gives, which every caller already handles.
const heldGetError = (config: InternalAxiosRequestConfig) =>
  new AxiosError('Network Error', AxiosError.ERR_NETWORK, config)

api.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  if (config.method?.toLowerCase() === 'get') {
    // A re-send (B4) of a GET that already failed, reaching here after another GET found the connection lost:
    // the probe checks the connection now, so it fails at once instead of waiting.
    if ((config as RetryableRequestConfig)._getRetryCount && connectionLost.value) {
      return Promise.reject(heldGetError(config))
    }
    const verdict = connectionGate.admit(config.signal as Parameters<typeof connectionGate.admit>[0])
    if (verdict !== 'send') {
      return verdict.then((v) => {
        if (v === 'fail') throw heldGetError(config)
        return authorizeRequest(config)
      })
    }
  }
  return authorizeRequest(config)
})

/**
 * Prepares a request and, when its access token has expired, holds it until the token is renewed. After a sleep or an
 * outage every open screen asks again at once: without this each of those requests goes out only to be answered 401.
 */
function authorizeRequest(
  config: InternalAxiosRequestConfig,
): InternalAxiosRequestConfig | Promise<InternalAxiosRequestConfig> {
  prepareRequest(config)
  const renewal = renewExpiredAccessToken()
  if (renewal === null) return config
  return renewal.then(
    (token) => {
      config.headers.Authorization = `Bearer ${token}`
      return config
    },
    (error: AxiosError) => {
      // The server cannot be reached: this request fails the same way, so the usual re-send and recovery apply to it.
      if (isConnectionFailure(error)) {
        throw new AxiosError(error.message, error.code, config, error.request, error.response)
      }
      // The server refused the renewal. The request goes out as it is, and its own answer decides what happens to the
      // session (the response interceptor); a route that needs no session still works.
      return config
    },
  )
}

/**
 * A read the person did not start — a timer or a pushed event refreshing something already on show
 * (the designer bell's 5-second poll). It goes out like any other GET but is not reported as a request leaving, so it
 * does not start a permission round: the round is for "whatever the person does first after a change"
 * (shared/permissions/requestSignal.ts), and a timer firing is not something the person did. Without this, every poll
 * tick re-read /auth/me and the workspace list for as long as a project stayed open.
 */
export interface BackgroundReadOption { background?: boolean }

function prepareRequest(config: InternalAxiosRequestConfig): InternalAxiosRequestConfig {
  // The next request after the permission answers have grown old asks for them again (shared/permissions/capabilities).
  if (!(config as InternalAxiosRequestConfig & BackgroundReadOption).background) {
    try { reportRequestLeaving(config.url || "") } catch { /* a listener must never hold a request back */ }
  }
  const match = /^\/api\/v1\/projects\/([^/?]+)\/(groups\/tree|git\/groups\/[^/?]+\/tree)$/.exec((config.url || '').split('?')[0]!)
  try {
  if (config.method?.toLowerCase() === 'get' && match) {
    const id = newTreeReportId()
    config.headers['X-Request-ID'] = id
    treeTimings.set(config, { start: Date.now(), id, owner: reportOwner(), project: decodeURIComponent(match[1]!),
      screen: match[2] === 'groups/tree' ? 'full_tree' : 'designer_tree' })
  }
  } catch { /* diagnostics must never reject the tree request */ }
  if (window.__accessToken__) {
    config.headers.Authorization = `Bearer ${window.__accessToken__}`
  }
  // Raise the ceiling for known-slow endpoints unless the caller set its own timeout (shared/apiTimeouts.ts).
  if (config.timeout === DEFAULT_TIMEOUT_MS) {
    const raised = slowRequestTimeout(config.method, config.url || '', config.data)
    if (raised !== null) config.timeout = raised
  }
  // Forward the locale currently rendered by the UI. The i18n instance already
  // normalizes stored/browser values and also changes immediately on a runtime switch.
  config.headers['X-Locale'] = String(i18n.global.locale.value)
  return config
}

// A single in-flight rotation shared by every caller (concurrent reactive 401 retries AND
// the proactive timer). Coalescing onto one promise guarantees we never POST the refresh
// token twice, which would trip the server's reuse detection and revoke all sessions.
let refreshPromise: Promise<string> | null = null

// Perform one token rotation: reuse a sibling tab's freshly published result when available,
// otherwise POST /auth/refresh. Stores the new access+refresh tokens and notifies token-bound
// long-lived connections (the SSE EventSource, which pins the token into its URL) that the
// token rotated.
const runRefresh = async (): Promise<string> => {
  const intendedRefreshToken = getStoredRefreshToken()
  if (!intendedRefreshToken) {
    throw new AxiosError('No refresh token available', 'ERR_NO_REFRESH_TOKEN')
  }
  const refreshStartedAt = Date.now()

  // Finding C: hold a cross-tab lock so only one tab rotates the shared
  // refresh token; siblings adopt that tab's result instead of re-POSTing a token the server
  // has already retired (which would revoke every session).
  const newToken = await withRefreshLock(async () => {
    const currentRefreshToken = getStoredRefreshToken()
    const shared = readSharedRefresh()
    if (shouldReuseSiblingRefresh(shared, currentRefreshToken, refreshStartedAt)) {
      // Another tab rotated while we waited for the lock — reuse its fresh token.
      window.__accessToken__ = shared!.access
      sessionStorage.setItem('fg_access_token', shared!.access)
      return shared!.access
    }

    // Bare `axios`, not `api` — deliberately, to skip the auth interceptor. That also
    // skips the instance default, so set the timeout explicitly: a rotation that hangs
    // forever holds the cross-tab refresh lock and blocks every queued caller.
    const { data } = await axios.post<RefreshResponse>(`${getBaseUrl()}/auth/refresh`, {
      refresh_token: currentRefreshToken ?? intendedRefreshToken,
    }, { timeout: DEFAULT_TIMEOUT_MS })
    window.__accessToken__ = data.access_token
    sessionStorage.setItem('fg_access_token', data.access_token)
    clockRunsAhead = looksExpired(data.access_token)
    storeRefreshToken(data.refresh_token)
    publishSharedRefresh(data.access_token, data.refresh_token)
    if (refreshIsShared()) {
      tokenChannel?.postMessage({ type: 'token', access: data.access_token })
    }
    return data.access_token
  })

  if (typeof window !== 'undefined') {
    window.dispatchEvent(
      new CustomEvent('fg:access_token_refreshed', { detail: { token: newToken } }),
    )
  }
  return newToken
}

// @internal — coalesce every concurrent caller onto the single in-flight rotation, and re-arm
// the proactive timer off the new token on success (whether the rotation was proactive or a
// reactive 401 retry).
const ensureFreshToken = (): Promise<string> => {
  if (!refreshPromise) {
    refreshPromise = runRefresh()
      .then((token) => {
        proactiveFailures = 0
        scheduleProactiveRefresh()
        return token
      })
      .finally(() => {
        refreshPromise = null
      })
  }
  return refreshPromise
}

// --- proactive token refresh ----------------------------------------
// The access-token lifetime is intentionally short on this deployment (operator .env, e.g.
// 1 minute — deliberately NOT widened to 30m per the earlier implementation). A purely reactive 401→refresh loop
// then means (a) every expiry surfaces at least one 401 in the browser console, and (b) the
// SSE stream can sit pinned to a dead token until the next user action ("[Workflow Decision] not
// refreshing"). We instead rotate the token slightly BEFORE it expires, so live requests
// never carry an expired token. A timer that could not run in time (sleep, a throttled tab, an outage) is covered by
// renewExpiredAccessToken, which a request waits for; the reactive interceptor below stays as a safety net.
// ①: the token reaches the SSE stream through fg:access_token_refreshed, which the project
// event hub (features/project/projectEvents.ts) listens to — it replaces a stream that is not open (one still
// connecting, or a closed one waiting to reopen) with one carrying the new token. An open stream is kept:
// the server checks the token only when the stream connects.
const REFRESH_SKEW_MS = 15000
const MIN_REFRESH_DELAY_MS = 2000
let proactiveTimer: ReturnType<typeof setTimeout> | null = null
let autoRefreshStarted = false

// ④: a proactive rotation that failed without a verdict (network error, timeout, 5xx — the
// server restarting) used to stop the timer, and only a focus / visibility return, or the next request's 401, tried
// again. A screen watched without leaving it went on to an expired token. It is now tried again on its own, the wait
// doubling from PROACTIVE_RETRY_BASE_MS up to PROACTIVE_RETRY_MAX_DELAY_MS, at most PROACTIVE_RETRY_MAX times; the
// browser going online again tries at once (and starts a new series). A refresh the server rejected (401/403, no
// refresh token) is not retried: the existing login path stays. Every try goes through ensureFreshToken — the one
// in-flight rotation and the cross-tab rotation lock.
export const PROACTIVE_RETRY_BASE_MS = 5_000
export const PROACTIVE_RETRY_MAX_DELAY_MS = 60_000
export const PROACTIVE_RETRY_MAX = 6
let proactiveFailures = 0

const currentAccessToken = (): string | null =>
  window.__accessToken__ || sessionStorage.getItem('fg_access_token') || null

const decodeExpMs = (token: string): number | null => {
  try {
    const payload = JSON.parse(atob(token.split('.')[1]))
    return typeof payload.exp === 'number' ? payload.exp * 1000 : null
  } catch {
    return null
  }
}

// A token this close to its expiry may run out on the way to the server.
const EXPIRY_MARGIN_MS = 2_000
// A token the server has only just issued already looks expired: this computer's clock is ahead of the server's. The
// clock then says nothing about an expiry, and renewing by it would send a rotation before every single request.
let clockRunsAhead = false

const looksExpired = (token: string): boolean => {
  const expMs = decodeExpMs(token)
  return expMs !== null && expMs - Date.now() <= EXPIRY_MARGIN_MS
}

/**
 * Renews the access token when it has expired, through the one rotation in flight. Null when there is nothing to wait
 * for: the token is still good, its expiry cannot be told, the session has no refresh token, or a logout is under way.
 * Used before a request and before the project event stream connects, so neither presents an expired token.
 */
export const renewExpiredAccessToken = (): Promise<string> | null => {
  const token = currentAccessToken()
  if (!token || clockRunsAhead || !looksExpired(token)) return null
  if (!getStoredRefreshToken() || sessionStorage.getItem('fg_logout_in_progress')) return null
  return ensureFreshToken()
}

function clearProactiveRefresh() {
  if (proactiveTimer !== null) {
    clearTimeout(proactiveTimer)
    proactiveTimer = null
  }
}

/** The wait before proactive retry number `failures` (1-based): doubling, capped. */
// @internal — exported for the retry tests.
export const proactiveRetryDelayMs = (failures: number): number =>
  Math.min(PROACTIVE_RETRY_BASE_MS * 2 ** Math.max(failures - 1, 0), PROACTIVE_RETRY_MAX_DELAY_MS)

/** ④: a rotation started by the timer, a visibility return or `online`; a failure without a verdict retries. */
function refreshInBackground(): void {
  ensureFreshToken().catch((error) => retryProactiveRefresh(error))
}

function retryProactiveRefresh(error: unknown) {
  clearProactiveRefresh()
  // A rejected refresh is a verdict: leave it to the login path (the next request's 401). Logged out: nothing.
  if (!autoRefreshStarted || isAuthRejection(error) || !getStoredRefreshToken()) {
    proactiveFailures = 0
    return
  }
  // Exhausted: focus / visibility, `online` and the reactive 401 refresh are left.
  if (proactiveFailures >= PROACTIVE_RETRY_MAX) return
  proactiveFailures += 1
  proactiveTimer = setTimeout(() => {
    proactiveTimer = null
    refreshInBackground()
  }, proactiveRetryDelayMs(proactiveFailures))
}

function scheduleProactiveRefresh() {
  if (typeof window === 'undefined') return
  clearProactiveRefresh()
  const token = currentAccessToken()
  // Without a refresh token we cannot rotate; leave recovery to the login/router guards.
  if (!token || !getStoredRefreshToken()) return
  const expMs = decodeExpMs(token)
  if (expMs === null) return
  const delay = Math.max(expMs - Date.now() - REFRESH_SKEW_MS, MIN_REFRESH_DELAY_MS)
  proactiveTimer = setTimeout(() => {
    proactiveTimer = null
    // ④: a failure without a verdict is tried again (bounded backoff); a rejection stops the chain.
    refreshInBackground()
  }, delay)
}

// `recordRecovery` distinguishes an actual hidden->visible transition (the visibilitychange
// listener below, which only reaches this point once `document.visibilityState` has just
// become 'visible') from a plain window focus that never left the tab hidden (rev3 finding
// 3) — e.g. clicking the address bar while already visible. Both still rotate/reschedule the
// token identically; only the diagnostics attribution differs, so this is diagnostics-only
// and changes no token-refresh behavior.
const onVisibilityRefresh = (recordRecovery: boolean) => {
  if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return
  if (!getStoredRefreshToken()) return
  const token = currentAccessToken()
  const expMs = token ? decodeExpMs(token) : null
  // setTimeout is throttled/parked while the tab is hidden or the machine sleeps, so on regain
  // the token may already be (near) expired — rotate now to keep the next request and the SSE
  // reconnect off an expired token.
  const nearExpiry = expMs !== null && expMs - Date.now() <= REFRESH_SKEW_MS
  if (recordRecovery) {
    // this module's own independent visibility-recovery listener — diagnostics
    // only, coalesced under the same generation as the SSE/AI-run recovery entries via the
    // shared tick. Recorded only for a genuine hidden->visible recovery (see above), not
    // every focus, so a same-state focus cannot manufacture a duplicate token recovery entry
    // or generation for a recovery that never actually happened.
    const generation = beginVisibilityRecoveryTick()
    recordVisibilityRecovery('token', generation, { action: nearExpiry ? 'refreshed' : 'rescheduled' })
  }
  if (nearExpiry) {
    refreshInBackground()
  } else if (proactiveFailures === 0 || proactiveTimer === null) {
    scheduleProactiveRefresh()
  }
  // else: a retry of a failed rotation is waiting; rescheduling off the old token would drop it.
}
const onVisibilityChangeRefresh = () => onVisibilityRefresh(true)
const onFocusRefresh = () => onVisibilityRefresh(false)

// ④: back online — a rotation that failed while offline (or a token that expired meanwhile) is done now, as a
// new bounded series; a healthy schedule is kept.
const onOnlineRefresh = () => {
  if (!getStoredRefreshToken()) return
  const token = currentAccessToken()
  const expMs = token ? decodeExpMs(token) : null
  const failedBefore = proactiveFailures > 0
  proactiveFailures = 0
  if (failedBefore || expMs === null || expMs - Date.now() <= REFRESH_SKEW_MS) {
    clearProactiveRefresh()
    refreshInBackground()
  } else if (proactiveTimer === null) {
    scheduleProactiveRefresh()
  }
}

/**
 * Start the proactive refresh loop. Called by the app shell (main.ts) once a valid session
 * exists. Idempotent. Stopped by stopTokenAutoRefresh() on logout.
 */
export const startTokenAutoRefresh = () => {
  if (typeof window === 'undefined') return
  if (!autoRefreshStarted) {
    autoRefreshStarted = true
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChangeRefresh)
    }
    window.addEventListener('focus', onFocusRefresh)
    window.addEventListener('online', onOnlineRefresh)
  }
  scheduleProactiveRefresh()
}

/** Stop the proactive refresh loop and detach its listeners (logout). */
export const stopTokenAutoRefresh = () => {
  autoRefreshStarted = false
  proactiveFailures = 0
  clearProactiveRefresh()
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', onVisibilityChangeRefresh)
  }
  if (typeof window !== 'undefined') {
    window.removeEventListener('focus', onFocusRefresh)
    window.removeEventListener('online', onOnlineRefresh)
  }
}

/**
 * Ensure the in-memory access token is valid before the first authenticated request of a page
 * load. If it is missing/expired/near-expiry and a refresh token exists, rotate up-front so the
 * startup /auth/me never has to eat a 401. Returns false only when no usable session remains.
 */
export const ensureValidAccessToken = async (): Promise<boolean> => {
  const token = currentAccessToken()
  if (!getStoredRefreshToken()) return !!token
  const expMs = token ? decodeExpMs(token) : null
  if (!token || expMs === null || expMs - Date.now() <= REFRESH_SKEW_MS) {
    try {
      await ensureFreshToken()
      return true
    } catch {
      return false
    }
  }
  return true
}

// delegates to the common resolver so a registered code
// renders its i18n message; otherwise the caller's fallback is returned verbatim. Raw
// response.data.detail/error.message text is never returned here anymore.
export const extractApiErrorMessage = (error: unknown, fallback: string): string =>
  resolveApiErrorWithFallbackText(error, i18n.global.t, fallback)

export const localizeApiError = (error: AxiosError): AxiosError => {
  const data = error.response?.data
  const record = data && typeof data === 'object' ? data as Record<string, any> : null
  const code = record?.error?.code ?? record?.code ?? record?.detail?.error?.code
  if (error.response?.status !== 423 && code !== 'GROUP_AI_RUN_LOCKED') return error
  // An account lock is not a run lock: the sign-in page reads its unlock time from detail.
  if (record?.detail?.code === 'account_locked') return error

  // The in-progress message is only true when the lease's OWN run
  // is still live. A lease left behind by a dead process gets a sentence that tells the
  // user what to do about it instead of asking them to wait for something that will never
  // finish. run_live is absent on any 423 this build doesn't recognize -- default to the
  // old wait message, same fail-toward-safe choice mutation_policy makes server-side.
  const runLive = record?.error?.run_live
  const detail = String(i18n.global.t(
    runLive === false
      ? 'main.review_action_bar.ai_lease_orphaned_hint'
      : 'main.review_action_bar.ai_running_hint',
  ))
  if (record) {
    // Preserve the structured server contract for programmatic callers while keeping the
    // legacy detail field consumed by existing UI error surfaces during the transition.
    record.detail = detail
    if (record.error && typeof record.error === 'object') record.error.message = detail
  } else if (error.response) {
    error.response.data = { detail, error: { code: 'GROUP_AI_RUN_LOCKED', message: detail } }
  }
  return error
}

// (rework, last rejection): on refresh failure the browser goes back to the
// sign-in page. client_gui's bootstrap (main.ts) hits this exact path — a stale access token
// plus a missing/invalid refresh token — when /auth/me 401s and the retried refresh also
// fails, before installAuthGuard's /login?next=/app/... logic gets a chance to run, so the
// requested /app deep link is carried here as `next` (same allow-list as the guard and the
// sign-in page, resolveSafeReturnPath). Every other location goes to
// plain /login (v0.1's '/' is now the same sign-in page, but /login says what it is).
// @internal — exported for the refresh-failure redirect regression tests.
export const buildRefreshFailureRedirect = (): string => {
  if (typeof window === 'undefined' || !window.location) return '/login'
  const current = `${window.location.pathname}${window.location.search}`
  const safeNext = resolveSafeReturnPath(current)
  return safeNext ? `/login?next=${encodeURIComponent(safeNext)}` : '/login'
}

// B1/B2: only a definitive answer from the server ends the session — the
// refresh/identity request was answered 401/403, or there is no refresh token at all. A network
// error, a timeout or a 5xx (server restarting, proxy hiccup) says nothing about the session,
// so the tokens are kept and the caller just sees the failed request.
// @internal — exported for main.ts (bootstrap) and the refresh-failure tests.
export const isAuthRejection = (error: unknown): boolean => {
  const e = error as { code?: unknown; response?: { status?: unknown } } | null | undefined
  if (!e || typeof e !== 'object') return false
  if (e.code === 'ERR_NO_REFRESH_TOKEN') return true
  const status = e.response?.status
  return status === 401 || status === 403
}

// --- Bounded retry of idempotent GETs ------------------------------
// A dropped connection, a server restart or a gateway error used to surface at once as a
// list or refresh error that stayed until the user pressed retry. GETs are re-sent a few times with a short exponential backoff. Only GET:
// writes are never re-sent here (a POST may have been applied; POST /auth/refresh in particular
// would be reuse) — callers that need it resend with their own idempotency key. A timeout is
// re-sent once only, since each attempt already waited the full path timeout. The re-sent request
// goes through the request interceptor again with its already-raised timeout, so the per-path
// ceiling (30s / 130s / 330s) is kept.
const GET_RETRY_MAX = 5
const GET_RETRY_MAX_AFTER_TIMEOUT = 1
const GET_RETRY_BASE_MS = 500
const GET_RETRY_MAX_DELAY_MS = 3_000
const GET_RETRY_STATUSES = new Set([502, 503, 504])

const isTimeoutError = (error: AxiosError): boolean =>
  error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT'

// @internal — exported for the retry tests.
export const getRetryDelayMs = (attempt: number): number =>
  Math.min(GET_RETRY_BASE_MS * 2 ** attempt, GET_RETRY_MAX_DELAY_MS) + Math.floor(Math.random() * 100)

// @internal — whether this failed request may be re-sent once more.
export const shouldRetryGet = (error: AxiosError): boolean => {
  const config = error.config as RetryableRequestConfig | undefined
  if (!config || config.method?.toLowerCase() !== 'get') return false
  if (error.code === 'ERR_CANCELED' || config.signal?.aborted) return false
  // 0060: while the connection is lost the recovery probe checks it; a GET is not re-sent on top of it.
  if (connectionLost.value) return false
  const count = config._getRetryCount ?? 0
  if (error.response) {
    return GET_RETRY_STATUSES.has(error.response.status) && count < GET_RETRY_MAX
  }
  if (isTimeoutError(error)) return count < GET_RETRY_MAX_AFTER_TIMEOUT
  return error.code === 'ERR_NETWORK' && count < GET_RETRY_MAX
}

// Keep probe retries in the recovery loop, but share the normal token rotation lock.
// The endpoint performs an uncached-per-request DB read even when auth caches are warm.
const connectionRecovery = createConnectionRecovery(
  async signal => {
    try {
      await renewExpiredAccessToken()
    } catch (error) {
      // A refused renewal is settled below, by the refusal of the check itself.
      if (!isAuthRejection(error)) throw error
    }
    const check = () => axios.get(`${getBaseUrl()}/auth/connection-check`, {
      signal, timeout: 5000,
      headers: { Authorization: `Bearer ${currentAccessToken() || ''}` },
    })
    try {
      return await check()
    } catch (error) {
      if (signal.aborted || (error as AxiosError).response?.status !== 401) throw error
      if (sessionStorage.getItem('fg_logout_in_progress')) {
        connectionRecovery.stop()
        throw error
      }
      try {
        await ensureFreshToken()
      } catch (refreshError) {
        if (!signal.aborted && isAuthRejection(refreshError)) {
          connectionRecovery.stop()
          if (refreshIsShared()) tokenChannel?.postMessage({ type: 'logout' })
          clearStoredAuth()
          window.location.href = buildRefreshFailureRedirect()
        }
        throw refreshError
      }
      // An ordinary GET may have recovered (and stopped this probe) during rotation.
      if (signal.aborted) throw error
      return check()
    }
  },
  () => window.dispatchEvent(new Event('fg:connection_recovered')),
  (active) => {
    setConnectionLost(active)
    if (active) connectionGate.lost()
    else connectionGate.open()
  },
)

/** The server was not reached, or a gateway answered in its place. */
const isConnectionFailure = (error: AxiosError): boolean =>
  error.response ? GET_RETRY_STATUSES.has(error.response.status)
    : isTimeoutError(error) || error.code === 'ERR_NETWORK'

const isRecoveryFailure = (error: AxiosError): boolean => {
  const config = error.config
  if (!config || config.signal?.aborted || error.code === 'ERR_CANCELED') return false
  return isConnectionFailure(error)
}

api.interceptors.response.use(
  (response: AxiosResponse) => {
    if (response.config.method?.toLowerCase() === 'get') connectionRecovery.success()
    else forgetInflightGets()
    if (treeTimings.has(response.config)) void flushPendingTreeReports()
    return response
  },
  async (error: AxiosError) => {
    if (error.config && error.config.method?.toLowerCase() !== 'get') forgetInflightGets()
    const timing = error.config && treeTimings.get(error.config)
    if (timing) {
      void reportTreeFailure(timing.owner, { id: newTreeReportId(), project_id: timing.project, screen: timing.screen,
        status: error.response?.status ?? 'no_response', elapsed_ms: Math.min(86400000, Math.max(0, Date.now() - timing.start)),
        occurred_at: new Date().toISOString(), request_id: String(error.response?.headers?.['x-request-id'] || timing.id).slice(0, 64) }, sendTreeReportFor(timing.owner))
    }
    localizeApiError(error)
    const originalRequest = error.config as RetryableRequestConfig | undefined

    if (originalRequest && shouldRetryGet(error)) {
      const attempt = originalRequest._getRetryCount ?? 0
      originalRequest._getRetryCount = attempt + 1
      notifyGetRetry(originalRequest.url ?? '', originalRequest.params)
      await sleep(getRetryDelayMs(attempt))
      return api(originalRequest)
    }

    if (isRecoveryFailure(error)) connectionRecovery.start()

    // A 403 is the server saying "not you": the permission answers this screen holds may be stale, and the
    // person must see that instead of an empty list or a spinner. Raised once here for every caller; a call
    // that words its own refusal sets `fgSuppressForbidden`, and a few probes are quiet by nature.
    if (error.response?.status === 403) {
      const path = originalRequest?.url ?? ''
      const body = error.response.data as { detail?: unknown } | undefined
      reportForbidden(path, body?.detail, {
        silent: originalRequest?.[SUPPRESS_FORBIDDEN_FLAG] === true || isQuietForbiddenPath(path),
      })
    }

    if (error.response?.status !== 401 || !originalRequest || originalRequest._retry) {
      return Promise.reject(error)
    }

    if (isBusinessUnauthorized(originalRequest, error.response?.data)) {
      return Promise.reject(error)
    }

    // Skip refresh during active logout to prevent token re-issue
    if (sessionStorage.getItem('fg_logout_in_progress')) {
      return Promise.reject(error)
    }

    // Mark BEFORE retrying so that a retry which STILL 401s rejects instead of looping into
    // another refresh — which, against an already-rotated token, would trip server reuse
    // detection and revoke every session. This is the latent cause of the intermittent
    // "approve fails with Token has expired" in the earlier change. (req 4)
    originalRequest._retry = true

    try {
      const newToken = await ensureFreshToken()
      originalRequest.headers.Authorization = `Bearer ${newToken}`
      return api(originalRequest)
    } catch (refreshError) {
      // B1: the refresh could not reach a verdict (network error, timeout,
      // 5xx — e.g. the server is restarting). The session may well be valid: keep every token,
      // stay on this screen and fail only this request. The next request, the proactive timer or
      // a visibility return refreshes again once the server answers.
      if (!isAuthRejection(refreshError)) {
        return Promise.reject(refreshError)
      }
      // Refresh rejected (token expired/revoked or reuse detected): drop the session and, if it
      // was shared, tell sibling tabs to do the same, then bounce to login. (Finding C)
      if (refreshIsShared()) {
        tokenChannel?.postMessage({ type: 'logout' })
      }
      clearStoredAuth()
      window.location.href = buildRefreshFailureRedirect()
      return Promise.reject(refreshError)
    }
  },
)

// `config` (optional, the earlier change S3): per-request extras such as the Canvas tab id header.
// Without it the call is exactly the previous one.
export const postRequest = async <T>(path: string, data: unknown, config?: AxiosRequestConfig): Promise<AxiosResponse<T>> =>
  config ? api.post<T>(path, data, config) : api.post<T>(path, data)

// the screen-load SQL log showed the client running the
// same GET series twice (racing mounts / duplicated event listeners), roughly
// doubling the server's per-load query work. Coalesce identical in-flight GETs
// onto one network call: a caller issuing a GET whose (path, params) twin is
// still pending gets that pending promise. The entry is dropped as soon as the
// request settles, so sequential refetches (e.g. re-reading status right after
// a finalize POST) always hit the server.
// `reported`: whether this network call has already been reported as a request leaving (prepareRequest). A call
// started by a background read is not; see getRequest for the person's request that joins it.
type InflightGet = { request: Promise<AxiosResponse<unknown>>; reported: boolean }
const inflightGets = new Map<string, InflightGet>()

// A write (POST/PUT/PATCH/DELETE) that has settled may have changed what any GET still on the wire will
// answer. Such a GET can have been read by the server before the write committed — e.g. the workspace list the
// permission round re-reads in the same tick as a DELETE — so a caller that re-reads after the write must not join
// it. Called from the response interceptor for every settled non-GET call, success or failure. GETs already waiting
// still answer their own callers; only later callers start a fresh call.
function forgetInflightGets(): void {
  inflightGets.clear()
}

const getRequestKey = (path: string, params: Record<string, unknown>): string => {
  const keys = Object.keys(params).sort()
  // Query params are flat key/value pairs; a sorted-key stringify makes the
  // dedupe key insensitive to caller-side property order.
  return keys.length ? `${path}?${JSON.stringify(params, keys)}` : path
}

// `config` (optional) carries per-request extras such as headers (the Canvas
// tab id header). It is not part of the dedupe key: a caller sends the same extras for the same GET.
// `background: true` marks a read the person did not start (see BackgroundReadOption).
export const getRequest = async <T>(
  path: string,
  params: Record<string, unknown> = {},
  config: Omit<AxiosRequestConfig, 'params'> & BackgroundReadOption = {},
): Promise<AxiosResponse<T>> => {
  const key = getRequestKey(path, params)
  const background = config.background === true
  const inflight = inflightGets.get(key)
  if (inflight) {
    // The person asks for a GET whose twin a background read (the bell's poll) already has on the
    // wire. The answer is still shared, but the person's request must give the same signal it gives when it goes
    // out itself — prepareRequest never runs for it — so the permission round starts as it always did.
    if (!background && !inflight.reported) {
      inflight.reported = true
      try { reportRequestLeaving(path) } catch { /* a listener must never hold a request back */ }
    }
    return inflight.request as Promise<AxiosResponse<T>>
  }
  const request: Promise<AxiosResponse<T>> = api.get<T>(path, { ...config, params }).finally(() => {
    // Only drop our own entry: after a write cleared the map, a newer call for the same key may own it.
    if (inflightGets.get(key)?.request === request) inflightGets.delete(key)
  })
  inflightGets.set(key, { request: request as Promise<AxiosResponse<unknown>>, reported: !background })
  return request
}

/**
 * Server logout API call.
 * Calls POST /auth/logout with refresh_token in the request body.
 * Returns regardless of server response success/failure; on failure, handled with console.warn.
 * Sets the fg_logout_in_progress flag to suppress automatic 401 refresh.
 */
export const serverLogout = async (): Promise<void> => {
  sessionStorage.setItem('fg_logout_in_progress', '1')
  stopTokenAutoRefresh()
  try {
    const refreshToken = getStoredRefreshToken()
    const headers: Record<string, string> = { 'Content-Type': 'application/json' }
    if (window.__accessToken__) {
      headers['Authorization'] = `Bearer ${window.__accessToken__}`
    }
    await axios.post(
      `${getBaseUrl()}/auth/logout`,
      { refresh_token: refreshToken },
      { headers, timeout: DEFAULT_TIMEOUT_MS },
    )
  } catch (e) {
    console.warn('[serverLogout] Server logout call failed:', e)
  } finally {
    sessionStorage.removeItem('fg_logout_in_progress')
  }
}

export const patchRequest = async <T>(path: string, data: unknown, config?: AxiosRequestConfig): Promise<AxiosResponse<T>> =>
  config ? api.patch<T>(path, data, config) : api.patch<T>(path, data)

export const putRequest = async <T>(path: string, data: unknown, config?: AxiosRequestConfig): Promise<AxiosResponse<T>> =>
  config ? api.put<T>(path, data, config) : api.put<T>(path, data)

export const deleteRequest = async <T>(path: string, config?: AxiosRequestConfig): Promise<AxiosResponse<T>> =>
  config ? api.delete<T>(path, config) : api.delete<T>(path)

export const postFormRequest = async <T>(path: string, formData: FormData): Promise<AxiosResponse<T>> =>
  api.post<T>(path, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })

export const downloadBlobRequest = async (
  path: string,
  params: Record<string, unknown> = {},
): Promise<AxiosResponse<Blob>> =>
  api.get<Blob>(path, { params, responseType: 'blob' })

export const postUrlEncoded = async <T>(path: string, params: Record<string, string>): Promise<AxiosResponse<T>> =>
  api.post<T>(path, new URLSearchParams(params), {
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
  })

export default api
