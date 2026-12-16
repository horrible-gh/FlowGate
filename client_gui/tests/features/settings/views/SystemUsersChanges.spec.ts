import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { serveUsers, person, type UsersServer } from '@testkit/seed/features/settings/views/usersServer'
import {
  beginSession, bodyOf, calls, click, endSession, expectNoForeignWrites, open, type as typeInto, writes,
} from '@testkit/seed/features/settings/views/systemSession'

const USERS = '/settings/manage/users'
const LIST = 'GET /api/v1/system/users'
const DETAIL = 'GET /api/v1/system/users/u2'
const CONFIRM = '[data-testid="confirm-ok"]'
const DRAWER = '[data-testid="user-drawer"]'
const REFRESH_ERROR = '[data-testid="users-refresh-error"]'

let server: UsersServer

beforeEach(async () => {
  await beginSession()
  server = serveUsers()
})
afterEach(() => {
  endSession()
  expectNoForeignWrites()
})

const fillCreateForm = async (w: Awaited<ReturnType<typeof open>>) => {
  await click(w, '[data-testid="user-create"]')
  await typeInto(w, '[data-testid="new-user-name"]', 'Han Seojun')
  await typeInto(w, '[data-testid="new-user-email"]', 'han@example.com')
}

describe('system users screen: workspace UI gone, guards kept', () => {
  it('no workspace tile / filter / column / drawer chips / create picker; no disabled "Preparing" row', async () => {
    const w = await open(USERS)
    expect(calls()).toEqual([LIST])
    expect(w.find('[data-testid="tile-nows"]').exists()).toBe(false)
    // The screen sits under Manage, whose heading names workspaces: look inside the users panel.
    expect(w.get('[data-panel="users"]').text()).not.toContain('워크스페이스')
    expect(w.text()).not.toContain('FlowGate Workspace')
    expect(w.find('a[href*="/settings/workspaces"]').exists()).toBe(false)
    await click(w, '[data-user="u2"]')
    expect(w.get(DRAWER).text()).not.toContain('워크스페이스')
    expect(w.get(DRAWER).text()).not.toContain('준비 중')
    expect(w.find(`${DRAWER} button[disabled][title]`).exists()).toBe(false)
    await click(w, '[data-testid="user-create"]')
    expect(w.find('[data-testid="new-user-ws"]').exists()).toBe(false)
  })

  it('create sends no workspace_id at all, then the list is re-read', async () => {
    const w = await open(USERS)
    await fillCreateForm(w)
    await click(w, '[data-testid="user-create-confirm"]')
    const body = bodyOf('POST /api/v1/system/users') as Record<string, unknown>
    expect(body).toEqual({ name: 'Han Seojun', email: 'han@example.com', start: 'invite', is_admin: false })
    expect('workspace_id' in body).toBe(false)
    expect(calls()).toEqual([LIST, 'POST /api/v1/system/users', LIST])
    expect(w.get('[data-testid="credential-value"]').text()).toContain('/login?invite=tok0076')
  })

  it('the last administrator: admin switch and disable are locked in the drawer, no request', async () => {
    const w = await open(USERS)
    await click(w, '[data-user="u1"]')
    expect(w.get('[data-testid="drawer-admin"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="drawer-disable"]').attributes('disabled')).toBeDefined()
    expect(writes()).toEqual([])
  })

  it('disabling oneself (not the last admin) is refused by the server: the 409 message, no success, state unchanged', async () => {
    server.users.push(person('u4', 'Choi Yuna', { is_admin: true }))
    const w = await open(USERS)
    await click(w, '[data-user="u1"]')
    await click(w, '[data-testid="drawer-disable"]')
    await click(w, CONFIRM)
    expect(writes()).toEqual(['POST /api/v1/system/users/u1/disable'])
    expect(w.text()).toContain('자신의 계정은 비활성화할 수 없습니다.')
    expect(w.text()).not.toContain('비활성화됨')
    expect(server.users.find((u) => u.user_id === 'u1')!.state).toBe('active')
    expect(w.get('[data-user="u1"]').text()).toContain('활성')
  })

  it('another user: disable after confirming, the re-read list shows it; enable again', async () => {
    const w = await open(USERS)
    await click(w, '[data-user="u2"]')
    await click(w, '[data-testid="drawer-disable"]')
    await click(w, CONFIRM)
    expect(calls()).toEqual([LIST, DETAIL, 'POST /api/v1/system/users/u2/disable', LIST])
    expect(w.get('[data-user="u2"]').classes()).toContain('dim')
    await click(w, '[data-testid="drawer-enable"]')
    expect(calls().slice(-2)).toEqual(['POST /api/v1/system/users/u2/enable', LIST])
    expect(w.get('[data-user="u2"]').classes()).not.toContain('dim')
    // Memberships are the server's; the screen never touched them.
    expect(server.users.find((u) => u.user_id === 'u2')!.workspaces).toEqual([{ workspace_id: 'ws_default', name: 'FlowGate Workspace', role: 'member' }])
  })

  it('every users call goes to /api/v1/system/users…, never the legacy /users/{uid}', async () => {
    const w = await open(USERS)
    await click(w, '[data-user="u2"]')
    await click(w, '[data-testid="drawer-password"]')
    await click(w, CONFIRM)
    await click(w, '[data-testid="drawer-admin"]')
    await click(w, CONFIRM)
    expect(writes()).toEqual(['POST /api/v1/system/users/u2/password-reset', 'PUT /api/v1/system/users/u2/admin'])
    expect(calls().every((r) => r.includes('/api/v1/system/users'))).toBe(true)
  })
})

describe('system users screen: a re-read that fails after a change is not a success', () => {
  it.each([403, 500])('disable 200 then GET /system/users %s: error shown over the old list, no success, modal and drawer closed; retry is GET only', async (status) => {
    const w = await open(USERS)
    await click(w, '[data-user="u2"]')
    await click(w, '[data-testid="drawer-disable"]')
    server.failUsersGet = status
    await click(w, CONFIRM)
    expect(calls()).toEqual([LIST, DETAIL, 'POST /api/v1/system/users/u2/disable', LIST])
    expect(w.find(REFRESH_ERROR).exists()).toBe(true)
    expect(w.text()).toContain('사용자 목록을 다시 불러오지 못했습니다')
    expect(w.text()).toContain('결과를 확인하지 못했습니다')
    expect(w.text()).not.toContain('비활성화됨')
    // the change cannot be sent again from here
    expect(w.find(CONFIRM).exists()).toBe(false)
    expect(w.get(DRAWER).classes()).not.toContain('on')

    server.failUsersGet = 0
    await click(w, '[data-testid="users-refresh-retry"]')
    expect(calls().slice(-1)).toEqual([LIST])
    // never re-sent
    expect(writes()).toEqual(['POST /api/v1/system/users/u2/disable'])
    expect(w.find(REFRESH_ERROR).exists()).toBe(false)
    expect(w.get('[data-user="u2"]').classes()).toContain('dim')
    expect(w.text()).not.toContain('비활성화됨')
  })

  it.each([
    ['admin', 'drawer-admin', true, 'PUT /api/v1/system/users/u2/admin', '권한 변경됨'],
    ['tfa-reset', 'drawer-tfa-reset', true, 'POST /api/v1/system/users/u2/tfa-reset', '2단계 인증 초기화됨'],
    ['password-reset', 'drawer-password', true, 'POST /api/v1/system/users/u2/password-reset', ''],
    ['enable', 'drawer-enable', false, 'POST /api/v1/system/users/u2/enable', '다시 활성화됨'],
  ])('%s 200 then the re-read 500: no success notice, one write, the unconfirmed warning', async (_name, button, confirm, write, success) => {
    server.users[1] = { ...server.users[1], tfa_enabled: true, state: button === 'drawer-enable' ? 'disabled' : 'active' }
    const w = await open(USERS)
    await click(w, '[data-user="u2"]')
    // re-enabling runs at once, without a confirmation
    if (!confirm) server.failUsersGet = 500
    await click(w, `[data-testid="${button}"]`)
    server.failUsersGet = 500
    if (confirm) await click(w, CONFIRM)
    expect(writes()).toEqual([write])
    expect(calls().slice(-1)).toEqual([LIST])
    expect(w.find(REFRESH_ERROR).exists()).toBe(true)
    expect(w.text()).toContain('결과를 확인하지 못했습니다')
    if (success) expect(w.text()).not.toContain(success)
    expect(w.get(DRAWER).classes()).not.toContain('on')
  })

  it('create 201 then the re-read 500: the invite link (shown once) stays, no "Created", the error stays over the list', async () => {
    const w = await open(USERS)
    await fillCreateForm(w)
    server.failUsersGet = 500
    await click(w, '[data-testid="user-create-confirm"]')
    expect(writes()).toEqual(['POST /api/v1/system/users'])
    expect(w.get('[data-testid="credential-value"]').text()).toContain('/login?invite=tok0076')
    expect(w.text()).not.toContain('Han Seojun 생성됨')
    expect(w.find(REFRESH_ERROR).exists()).toBe(true)
    expect(w.text()).toContain('결과를 확인하지 못했습니다')
  })

  it('the re-read succeeding is what lets the success notice show', async () => {
    const w = await open(USERS)
    await click(w, '[data-user="u2"]')
    await click(w, '[data-testid="drawer-disable"]')
    await click(w, CONFIRM)
    expect(w.text()).toContain('비활성화됨')
    expect(w.find(REFRESH_ERROR).exists()).toBe(false)
  })
})
