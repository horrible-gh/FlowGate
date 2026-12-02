// Cross-tab coordination of the token refresh (Finding C, B6), moved out of shared/api.ts.
// shared/api.ts re-exports everything here, so callers and tests keep importing from '@shared/api'.

// Finding C: shared with shared/api.ts's clearStoredAuth.
export const REFRESH_LOCK_NAME = 'fg_token_refresh'
export const SHARED_REFRESH_KEY = 'fg_refresh_result'

// --- the earlier change / the review Finding C: cross-tab refresh coordination -----------------
// Symptom: "occasionally" every session is force-logged-out. Root cause: with "remember me" the
// refresh token lives in shared localStorage, so two tabs that both hit 401 after an idle
// period read the SAME refresh token and each POST /auth/refresh. The server rotates the
// token on the first call and treats the second (now-retired jti) as token reuse, which
// revokes EVERY session (auth_api.py reuse detection) -> both tabs bounce to login. The
// in-tab single rotation (shared/api.ts refreshPromise) only serializes within a single tab.
//
// Fix: serialize the refresh across tabs with the Web Locks API. The lock holder performs
// the single network rotation and publishes the result (shared cache + BroadcastChannel)
// so sibling tabs adopt the fresh access token instead of calling /auth/refresh again with
// a token the server has already retired. The lock and channel degrade gracefully (older
// browsers / jsdom): without them we fall back to the prior in-tab behaviour, which is no
// worse than before. The shared cache is written only for the remember-me (localStorage)
// case, so session-only logins never get their access token widened into localStorage.

export interface SharedRefreshResult {
  access: string
  refresh: string
  ts: number
}

type LockGrantedCallback = () => Promise<unknown>
interface MinimalLockManager {
  request: (name: string, cb: LockGrantedCallback) => Promise<unknown>
}

// @internal — exported for the Finding C cross-tab coordination tests.
export const refreshIsShared = (): boolean =>
  localStorage.getItem('fg_refresh_token') !== null

const getLockManager = (): MinimalLockManager | null => {
  const nav = navigator as unknown as { locks?: MinimalLockManager }
  return nav?.locks && typeof nav.locks.request === 'function' ? nav.locks : null
}

// --- the earlier change B6: cross-tab refresh without Web Locks ---------------------
// `navigator.locks` exists only in a secure context (HTTPS, localhost). Opened over plain HTTP
// on a LAN address, the Web Lock above is missing and two remember-me tabs whose proactive
// timers fire together (they adopted the same access token, so the same expiry) both POST the
// same refresh token; the server rotates on the first and treats the second as reuse, revoking
// every session. Without Web Locks we therefore take a small localStorage mutex: claim the key
// with this tab's id, wait a moment, and only proceed if the claim is still ours (the last
// writer wins, so of two near-simultaneous claims exactly one survives the re-read). The
// waiting tab polls until the holder releases (or its claim expires), then runs the critical
// section, which finds the sibling's published rotation and reuses it instead of POSTing.
// Only used for the remember-me (shared localStorage) case; session-only logins keep their own
// refresh token per tab and need no coordination.
export const REFRESH_MUTEX_KEY = 'fg_refresh_mutex'
// The holder's POST /auth/refresh times out at DEFAULT_TIMEOUT_MS; a claim older than that plus
// a margin belongs to a tab that died mid-refresh and may be taken over.
const REFRESH_MUTEX_TTL_MS = 35_000
const REFRESH_MUTEX_SETTLE_MS = 75
const REFRESH_MUTEX_POLL_MS = 100
const REFRESH_MUTEX_WAIT_MAX_MS = REFRESH_MUTEX_TTL_MS + 5_000

const TAB_ID = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

interface RefreshMutexRecord {
  owner: string
  exp: number
}

export const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

const readRefreshMutex = (): RefreshMutexRecord | null => {
  try {
    const raw = localStorage.getItem(REFRESH_MUTEX_KEY)
    const parsed = raw ? (JSON.parse(raw) as RefreshMutexRecord) : null
    return parsed && typeof parsed.owner === 'string' && typeof parsed.exp === 'number' ? parsed : null
  } catch {
    return null
  }
}

const tryClaimRefreshMutex = async (owner: string): Promise<boolean> => {
  const held = readRefreshMutex()
  if (held && held.owner !== owner && held.exp > Date.now()) return false
  try {
    localStorage.setItem(
      REFRESH_MUTEX_KEY,
      JSON.stringify({ owner, exp: Date.now() + REFRESH_MUTEX_TTL_MS } satisfies RefreshMutexRecord),
    )
  } catch {
    return true // storage unavailable: no coordination possible, behave as before
  }
  await sleep(REFRESH_MUTEX_SETTLE_MS)
  return readRefreshMutex()?.owner === owner
}

const releaseRefreshMutex = (owner: string) => {
  try {
    if (readRefreshMutex()?.owner === owner) localStorage.removeItem(REFRESH_MUTEX_KEY)
  } catch {
    // nothing to release
  }
}

// @internal — exported for the B6 tests; `owner` defaults to this tab.
export const withStorageRefreshMutex = async <T>(fn: () => Promise<T>, owner: string = TAB_ID): Promise<T> => {
  const deadline = Date.now() + REFRESH_MUTEX_WAIT_MAX_MS
  while (!(await tryClaimRefreshMutex(owner))) {
    // A claim always expires, so this ends; the deadline only guards against a clock jump.
    if (Date.now() > deadline) break
    await sleep(REFRESH_MUTEX_POLL_MS + Math.floor(Math.random() * 50))
  }
  try {
    return await fn()
  } finally {
    releaseRefreshMutex(owner)
  }
}

// @internal — runs `fn` under a cross-tab Web Lock when available; without Web Locks a shared
// (remember-me) session falls back to the localStorage mutex (B6); otherwise inline.
export const withRefreshLock = async <T>(fn: () => Promise<T>): Promise<T> => {
  const locks = getLockManager()
  if (locks) {
    return locks.request(REFRESH_LOCK_NAME, fn as LockGrantedCallback) as Promise<T>
  }
  if (refreshIsShared()) {
    return withStorageRefreshMutex(fn)
  }
  return fn()
}

// @internal — whether a sibling tab's published rotation can be reused instead of POSTing
// our (now possibly retired) refresh token again. True only when a result was published
// after we began this refresh AND it matches the refresh token currently in storage.
export const shouldReuseSiblingRefresh = (
  shared: SharedRefreshResult | null,
  currentRefreshToken: string | null,
  refreshStartedAt: number,
): boolean =>
  !!shared &&
  !!shared.access &&
  shared.ts >= refreshStartedAt &&
  shared.refresh === currentRefreshToken

// @internal
export const readSharedRefresh = (): SharedRefreshResult | null => {
  try {
    const raw = localStorage.getItem(SHARED_REFRESH_KEY)
    return raw ? (JSON.parse(raw) as SharedRefreshResult) : null
  } catch {
    return null
  }
}

// @internal
export const publishSharedRefresh = (access: string, refresh: string) => {
  if (!refreshIsShared()) return
  try {
    localStorage.setItem(
      SHARED_REFRESH_KEY,
      JSON.stringify({ access, refresh, ts: Date.now() } satisfies SharedRefreshResult),
    )
  } catch {
    // localStorage may be unavailable/full; the lock alone still prevents the race.
  }
}
