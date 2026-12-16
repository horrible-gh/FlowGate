import { describe, expect, it } from 'vitest'
import {
  REFRESH_LOCK_NAME,
  REFRESH_MUTEX_KEY,
  SHARED_REFRESH_KEY,
  publishSharedRefresh,
  readSharedRefresh,
  refreshIsShared,
  shouldReuseSiblingRefresh,
  withRefreshLock,
  withStorageRefreshMutex,
} from '@shared/apiRefreshLock'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { webLocksFake } from '@testkit/browser/webLocksFake'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'

// With "remember me" the refresh token lives in shared local storage, so two tabs that both find the token expired would
// each send the same refresh token. The server treats the second as a reuse and ends every session. The refresh is
// therefore serialized across tabs, and the tab that waits reuses the result of the tab that went first.

describe('sharing the refresh result between tabs', () => {
  it('treats the session as shared only when the refresh token is in local storage', () => {
    expect(refreshIsShared()).toBe(false)
    sessionStorage.setItem('fg_refresh_token', 'sess')
    expect(refreshIsShared()).toBe(false)
    localStorage.setItem('fg_refresh_token', 'remembered')
    expect(refreshIsShared()).toBe(true)
  })

  it('publishes the shared result only for a remember-me login', () => {
    publishSharedRefresh('acc1', 'ref1')
    expect(readSharedRefresh()).toBeNull()

    localStorage.setItem('fg_refresh_token', 'remembered')
    publishSharedRefresh('acc2', 'ref2')
    const shared = readSharedRefresh()
    expect(shared?.access).toBe('acc2')
    expect(shared?.refresh).toBe('ref2')
    expect(typeof shared?.ts).toBe('number')
  })

  it('reads a malformed shared result as nothing', () => {
    localStorage.setItem(SHARED_REFRESH_KEY, '{not json')
    expect(readSharedRefresh()).toBeNull()
  })
})

describe('reusing the refresh of a sibling tab', () => {
  const startedAt = 1_000

  it('reuses a fresh result published by a sibling for the current refresh token', () => {
    const shared = { access: 'acc', refresh: 'rotated', ts: startedAt }
    expect(shouldReuseSiblingRefresh(shared, 'rotated', startedAt)).toBe(true)
  })

  it('does not reuse a result published before this refresh began', () => {
    const shared = { access: 'acc', refresh: 'rotated', ts: startedAt - 1 }
    expect(shouldReuseSiblingRefresh(shared, 'rotated', startedAt)).toBe(false)
  })

  it('does not reuse a result when the stored refresh token no longer matches', () => {
    const shared = { access: 'acc', refresh: 'someoneElse', ts: startedAt }
    expect(shouldReuseSiblingRefresh(shared, 'rotated', startedAt)).toBe(false)
  })

  it('does not reuse a missing result or one without an access token', () => {
    expect(shouldReuseSiblingRefresh(null, 'rotated', startedAt)).toBe(false)
    expect(shouldReuseSiblingRefresh({ access: '', refresh: 'rotated', ts: startedAt }, 'rotated', startedAt)).toBe(false)
  })
})

describe('the cross-tab refresh lock', () => {
  it('runs the work under the Web Lock of the refresh when the browser has Web Locks', async () => {
    const locks = webLocksFake()
    let heldDuringWork: string[] = []

    const result = await withRefreshLock(async () => {
      heldDuringWork = locks.held()
      return 'done'
    })

    expect(result).toBe('done')
    expect(locks.requested).toEqual([REFRESH_LOCK_NAME])
    expect(heldDuringWork).toEqual([REFRESH_LOCK_NAME])
    expect(locks.held()).toEqual([])
  })

  it('lets only one holder run its critical section at a time', async () => {
    const locks = webLocksFake()
    let active = 0
    let maxActive = 0
    let entered = 0
    const critical = async () => {
      entered += 1
      active += 1
      maxActive = Math.max(maxActive, active)
      await Promise.resolve()
      active -= 1
    }

    await Promise.all([withRefreshLock(critical), withRefreshLock(critical), withRefreshLock(critical)])

    expect(locks.requested).toEqual([REFRESH_LOCK_NAME, REFRESH_LOCK_NAME, REFRESH_LOCK_NAME])
    expect(entered).toBe(3)
    expect(maxActive).toBe(1)
  })

  it('runs the work inline when the browser has no Web Locks', async () => {
    expect(navigator.locks).toBeUndefined()

    await expect(withRefreshLock(async () => 'inline')).resolves.toBe('inline')
  })
})

describe('the local storage mutex used without Web Locks', () => {
  it('runs the critical sections of two owners one after the other', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const gates = { a: deferred(), b: deferred() }
    const entered: string[] = []
    let active = 0
    let maxActive = 0
    const critical = (owner: 'a' | 'b') => async () => {
      entered.push(owner)
      active += 1
      maxActive = Math.max(maxActive, active)
      await gates[owner].promise
      active -= 1
    }

    const first = withStorageRefreshMutex(critical('a'), 'tab-a')
    const second = withStorageRefreshMutex(critical('b'), 'tab-b')
    await clock.advance(1_000)
    expect(entered).toEqual(['a'])

    gates.a.resolve()
    await clock.advance(1_000)
    expect(entered).toEqual(['a', 'b'])

    gates.b.resolve()
    await Promise.all([first, second])
    expect(maxActive).toBe(1)
    expect(localStorage.getItem(REFRESH_MUTEX_KEY)).toBeNull()
  })

  it('takes over a claim left by a tab that died mid-refresh once it has expired', async () => {
    const clock = fakeClock()
    localStorage.setItem(REFRESH_MUTEX_KEY, JSON.stringify({ owner: 'dead-tab', exp: clock.now() - 1 }))

    const run = withStorageRefreshMutex(async () => 'ran', 'tab-a')
    await clock.advance(200)

    await expect(run).resolves.toBe('ran')
    expect(localStorage.getItem(REFRESH_MUTEX_KEY)).toBeNull()
  })

  it('needs no mutex for a session-only login whose refresh token belongs to one tab', async () => {
    sessionStorage.setItem('fg_refresh_token', 'per-tab')
    const seen: (string | null)[] = []

    await withRefreshLock(async () => {
      seen.push(localStorage.getItem(REFRESH_MUTEX_KEY))
    })

    expect(seen).toEqual([null])
  })
})
