import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import type { Raw } from '@testkit/seed/features/git/stationHistoryData'
import { act, branch, config, menu, movedOn, openStation, popup, press, reads, sent, submit, toast } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station and origin: fetch, push and import, and a project without a remote.
const refuse = (code: string, status = 409, details: Raw = {}): Reply => apiFake.ok({ ok: false, error: { code, details } }, status)
/** The base and a branch of a project whose origin was never read, or is still empty. */
const UNREAD = { base: { remote_tip: null, ahead: null, behind: null }, branches: [branch('main', 'base'), branch('topic', 'local')] }

beforeEach(() => resetCapabilities())

describe('Git station and origin', () => {
  it('pushes the base after showing which commits go, and not while origin is ahead', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/push', refuse('push_rejected'))
    let changes = 0
    const w = await openStation({ changed: () => { changes += 1 } })
    expect(w.find('[data-test=station-push]').text()).toBe('main푸시13')
    await press(w, '[data-test=station-push]')
    expect(popup(w).text()).toContain('main → 원격')
    expect(w.findAll('[data-test=push-list] li').map((row) => row.text())).toEqual(['do m2'])
    expect(w.find('[data-test=popup-submit]').text()).toBe('커밋 13개 푸시')
    expect(sent('POST', '/push')).toEqual([])
    const before = reads()
    await submit(w)
    expect(sent('POST', '/push')).toEqual([{}])
    expect(w.find('[data-test=popup-error]').text()).not.toBe('')
    expect(reads()).toBe(before + 1)
    expect(changes).toBe(1)
    w.unmount()
    const behind = await openStation({ base: { behind: 2 } })
    expect(behind.find<HTMLButtonElement>('[data-test=station-push]').element.disabled).toBe(true)
    expect(behind.find('[data-test=station-push]').attributes('title')).toBe('먼저 받아오기')
    await menu(behind, 'main')
    expect(behind.find('[data-popup=menu] [data-op=push] small').text()).toBe('먼저 받아오기')
    expect(behind.find('[data-test=station-fetch]').text()).toBe('main받아오기2')
  })

  it('fetches at once, says how many commits came, and nothing when none did', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/fetch', apiFake.ok({ ok: true, result: { fetched: true, advanced: true, base_branch: 'main', ahead_count: 0, behind_count: 0 } }))
    const w = await openStation({ base: { ahead: 0 } })
    expect(w.find('[data-test=station-fetch]').text()).toBe('main받아오기')
    expect(w.find('[data-test=station-push]').text()).toBe('main푸시')
    expect(w.find<HTMLButtonElement>('[data-test=station-push]').element.disabled).toBe(true)
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(sent('POST', '/fetch')).toHaveLength(1)
    expect(toast()).toBeUndefined()
    apiFake.on('GET /api/v1/projects/:id/git/history', movedOn())
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(toast()).toBe('main 커밋 1개 받아옴')
    expect(popup(w).exists()).toBe(false)
  })

  it('shows both numbers when both sides have new commits and the base could not move', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/fetch', apiFake.ok({ ok: true, result: { fetched: true, advanced: false, base_branch: 'main', ahead_count: 13, behind_count: 4 } }))
    const w = await openStation()
    await press(w, '[data-test=station-fetch]')
    await settle(3)
    expect(popup(w).text()).toContain('↑ 13')
    expect(popup(w).text()).toContain('↓ 4')
    expect(popup(w).text()).toContain('받아올 수 없음')
  })

  it('imports a remote branch at once and shows a refusal beside the button', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/import', refuse('git_busy', 409, { queued: true }))
    const w = await openStation()
    await act(w, 'old', 'import')
    await settle(3)
    expect(sent('POST', '/branches/import')).toEqual([{ name: 'old' }])
    expect(popup(w).attributes('data-popup')).toBe('refused')
    expect(popup(w).text()).toContain('대기 중')
  })

  it('has no fetch and no push without a remote, but its base', async () => {
    const w = await openStation({ ...UNREAD, settings: config('') })
    expect(w.find('[data-test=station-fetch]').exists()).toBe(false)
    expect(w.find('[data-test=station-push]').exists()).toBe(false)
    expect(w.find('[data-test=station-no-remote]').text()).toBe('원격 없음')
    await press(w, '[data-test=station-base-pick]')
    expect(w.findAll('[data-popup=base] [data-base]').map((row) => row.text())).toEqual(['main'])
    await menu(w, 'main')
    expect(w.findAll('[data-popup=menu] small').map((reason) => reason.text())).toEqual(['원격 없음', '원격 없음'])
    await act(w, 'topic', 'merge')
    await w.find('[data-way=out] input').setValue()
    expect(w.find('[data-test=merge-push]').exists()).toBe(false)
  })

  it('has none of them once the address is removed, though branches of origin are left', async () => {
    const w = await openStation({ settings: config('') })
    expect(w.find('[data-test=station-fetch]').exists()).toBe(false)
    expect(w.find('[data-test=station-push]').exists()).toBe(false)
    await act(w, 'feat/topic', 'merge')
    await w.find('[data-way=out] input').setValue()
    expect(w.find('[data-test=merge-push]').exists()).toBe(false)
  })

  it('keeps the settings it has read when a later read fails', async () => {
    const w = await openStation({ settings: config('') })
    apiFake.on('GET /api/v1/projects/:id/git/config', apiFake.ok({ ok: false, error: { code: 'git_error' } }, 500))
    const before = reads()
    await press(w, '[data-test=graph-refresh]')
    await settle(3)
    expect(reads()).toBe(before + 1)
    expect(w.find('[data-test=station-fetch]').exists()).toBe(false)
    expect(toast()).toBe('새로고침 완료')
  })

  it('has fetch, push and the push of a merge with a configured remote that was never read', async () => {
    const w = await openStation(UNREAD)
    expect(w.find<HTMLButtonElement>('[data-test=station-fetch]').element.disabled).toBe(false)
    expect(w.find<HTMLButtonElement>('[data-test=station-push]').element.disabled).toBe(false)
    await act(w, 'topic', 'merge')
    await w.find('[data-way=out] input').setValue()
    expect(w.find('[data-test=merge-push]').exists()).toBe(true)
  })

  it('goes by the branches of origin when the settings cannot be read', async () => {
    const w = await openStation({ settings: apiFake.ok({ ok: false, error: { code: 'git_error' } }, 500) })
    expect(w.find('[data-test=station-fetch]').exists()).toBe(true)
    expect(w.find('[data-test=station-push]').exists()).toBe(true)
  })
})
