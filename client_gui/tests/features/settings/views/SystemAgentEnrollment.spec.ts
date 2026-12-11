import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import {
  createAgent, expectAgentFamilyOnly, expectTokenOnlyInBox, focusWindow, pick, registered, serveAgents, toastText, watchConsole, type AgentsServer,
} from '@testkit/seed/features/settings/views/agentsServer'
import { waitForRoute } from '@testkit/seed/features/settings/settingsAccessFixtures'
import {
  ADMIN, beginSession, calls, click, endSession, forgetWrapper, go, open, start, type as typeInto, writes,
} from '@testkit/seed/features/settings/views/systemSession'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { settle } from '@testkit/time/settle'

const AGENTS = '/settings/system/agents'
const LIST = 'GET /api/v1/system/agents'
const ENROLL = 'POST /api/v1/system/agents/agt_new1/enrollments'
const RETRY = '[data-testid="enrollment-retry"]'
const TOKEN_BOX = '[data-testid="enrollment-token"]'
const NOW = '2026-10-20T05:00:00Z'

let server: AgentsServer

beforeEach(async () => {
  await beginSession()
  server = serveAgents()
  watchConsole()
})
afterEach(() => {
  endSession()
  expectAgentFamilyOnly()
})

const pendingToken = () => server.find('agt_new1')!.pending!.token

const REFUSALS = [
  { status: 403, data: { detail: 'Forbidden' }, text: '권한이 없습니다.' },
  { status: 409, data: { ok: false, error: { code: 'enrollment_not_allowed', message: 'x', details: {} } }, text: '사용 중인 원격 에이전트만 등록 토큰을 발급할 수 있습니다.' },
  { status: 503, data: { ok: false, error: { code: 'temporarily_unavailable', message: 'x', details: {} } }, text: '서버에 에이전트 비밀키(FLOWGATE_AGENT_PEPPER)가 설정되어 있지 않습니다. 다시 시도해도 해결되지 않으니 서버 관리자에게 비밀 설정 확인과 서버 재시작을 요청하세요.' },
]

describe('system agent enrollment', () => {
  it.each(REFUSALS)('issuance $status retains the created ID; retry issues only, never creates a duplicate', async ({ status, data, text }) => {
    const clock = fakeClock(NOW)
    const w = await open(AGENTS)
    server.failNext(/enrollments$/, status, data)
    await createAgent(w)
    if (status === 503) await restoreConnection(clock)
    expect(w.get('[data-testid="enrollment-error"]').text()).toBe(text)
    expect(w.find(TOKEN_BOX).exists()).toBe(false)
    expect(calls().at(-1)).toBe(LIST)
    expect(toastText(w)).toBe('')
    await click(w, RETRY)
    expect(writes()).toEqual(['POST /api/v1/system/agents', ENROLL, ENROLL])
    expect(server.agents.filter((a) => a.name === 'new-machine')).toHaveLength(1)
    expectTokenOnlyInBox(w, pendingToken(), true)
  })

  it('cancelling registration sends nothing, while repeated submit during issuance sends exactly one create and one issue', async () => {
    const w = await open(AGENTS)
    await click(w, '[data-testid="agent-new"]')
    await click(w, '[data-testid="agent-create-cancel"]')
    expect(writes()).toEqual([])
    const out = server.hold(/enrollments$/)
    await createAgent(w)
    expect(w.find('[data-testid="agent-create-submit"]').exists()).toBe(false)
    await click(w, '[data-testid="agent-new"]')
    expect(writes()).toHaveLength(2)
    out.release()
    await settle(5)
    expectTokenOnlyInBox(w, pendingToken(), true)
  })

  it('an issuance failure and failed confirmation GET still retain the same ID for retry', async () => {
    const clock = fakeClock(NOW)
    const w = await open(AGENTS)
    server.failNext(/enrollments$/, 503, { detail: 'boom' })
    server.failListGet = 500
    await createAgent(w)
    await restoreConnection(clock)
    expect(w.find(RETRY).exists()).toBe(true)
    expect(w.find('[data-testid="agents-refresh-error"]').exists()).toBe(true)
    server.failListGet = 0
    await click(w, RETRY)
    expect(server.seq).toBe(1)
    expectTokenOnlyInBox(w, pendingToken(), true)
  })

  it('issuance succeeds but confirmation fails: retain the only token and retry only GET', async () => {
    const w = await open(AGENTS)
    server.failListGet = 500
    await createAgent(w)
    const token = pendingToken()
    expectTokenOnlyInBox(w, token, true)
    expect(toastText(w)).toContain('결과를 확인하지 못했습니다')
    server.failListGet = 0
    const before = writes().length
    await click(w, '[data-testid="agents-refresh-retry"]')
    expect(writes()).toHaveLength(before)
    expectTokenOnlyInBox(w, token, true)
  })

  it('the token expires at the server expiry (600 seconds) and is discarded, and retry invalidates the old pending token', async () => {
    const clock = fakeClock(NOW)
    const w = await open(AGENTS)
    await createAgent(w)
    const token = pendingToken()
    await clock.advance(599_000)
    await settle(3)
    expectTokenOnlyInBox(w, token, true)
    await clock.advance(1000)
    await settle(3)
    expectTokenOnlyInBox(w, token, false)
    expect(w.find(TOKEN_BOX).exists()).toBe(false)
    expect(w.find('[data-testid="enrollment-expired"]').exists()).toBe(true)
    await click(w, RETRY)
    expect(server.seq).toBe(1)
    expect(pendingToken()).not.toBe(token)
    expectTokenOnlyInBox(w, pendingToken(), true)
  })

  it('close, another agent and screen re-entry never restore a token from GET', async () => {
    const w = await open(AGENTS)
    await createAgent(w)
    const token = pendingToken()
    await click(w, '[data-testid="agent-editor-close"]')
    expect(w.find(TOKEN_BOX).exists()).toBe(false)
    await pick(w, 'agt_new1')
    expectTokenOnlyInBox(w, token, false)
    await click(w, '[data-testid="agent-editor-close"]')
    await go('/settings/manage/users')
    await go(AGENTS)
    expect(calls().at(-1)).toBe(LIST)
    await pick(w, 'agt_new1')
    expectTokenOnlyInBox(w, token, false)
  })

  it('an account change discards the displayed token', async () => {
    const w = await open(AGENTS)
    await createAgent(w)
    const token = pendingToken()
    setCurrentUserWithCaps({ ...ADMIN, username: 'other-admin' })
    await settle(5)
    expect(w.find(TOKEN_BOX).exists()).toBe(false)
    expect(w.find('[data-testid="agent-enrollment"]').exists()).toBe(false)
    expectTokenOnlyInBox(w, token, false)
  })

  it('focus and polling refresh GET without overlap; registration clears the consumed token; close/unmount clear timers', async () => {
    const clock = fakeClock(NOW)
    const w = await open(AGENTS)
    await createAgent(w)
    const token = pendingToken()
    const out = server.hold('list')
    const before = calls().length
    await focusWindow()
    await focusWindow()
    await clock.advance(15_000)
    expect(calls().length).toBe(before + 1)
    Object.assign(server.find('agt_new1')!, registered({ fresh: true, pending: null }))
    out.release()
    await settle(5)
    expectTokenOnlyInBox(w, token, false)
    expect(w.get('[data-field="connection"]').text()).toBe('온라인')
    await click(w, '[data-testid="edit-cancel"]')
    const closed = calls().length
    await clock.advance(20_000)
    expect(calls().length).toBe(closed)
    w.unmount()
    forgetWrapper()
    await focusWindow()
    await clock.advance(20_000)
    expect(calls().length).toBe(closed)
  })

  it('a retry waiting for a GET does not issue another token after the machine has enrolled', async () => {
    const clock = fakeClock(NOW)
    const w = await open(AGENTS)
    server.failNext(/enrollments$/, 503, { detail: 'retry' })
    await createAgent(w)
    await restoreConnection(clock)
    const out = server.hold('list')
    await focusWindow()
    await click(w, RETRY)
    Object.assign(server.find('agt_new1')!, registered({ fresh: true, pending: null }))
    out.release()
    await settle(5)
    expect(writes()).toEqual(['POST /api/v1/system/agents', ENROLL])
    expect(w.get('[data-field="connection"]').text()).toBe('온라인')
    expect(w.find('[data-testid="enrollment-error"]').exists()).toBe(false)
  })

  it('copy reports only a generic result, never a token in toast, URL, storage or console', async () => {
    const clipboard = clipboardFake()
    const w = await open(AGENTS)
    await createAgent(w)
    const token = pendingToken()
    await click(w, '[data-testid="enrollment-copy"]')
    expect(clipboard.writes).toEqual([token])
    expect(toastText(w)).toContain('복사했습니다')
    expectTokenOnlyInBox(w, token, true)
  })
})

describe('system agent answers that arrive late', () => {
  it.each(['close', 'route', 'role', 'account', 'token'] as const)('issuance out, %s changes: no token or post-issuance re-read', async (change) => {
    const w = await open(AGENTS)
    const out = server.hold(/enrollments$/)
    await createAgent(w)
    if (change === 'close') await click(w, '[data-testid="agent-editor-close"]')
    if (change === 'route') await go('/settings/manage/users')
    if (change === 'role') {
      setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
      await waitForRoute('/settings')
    }
    if (change === 'account') {
      setCurrentUserWithCaps({ ...ADMIN, username: 'other-admin' })
      await settle(5)
    }
    if (change === 'token') {
      delete window.__accessToken__
      sessionStorage.removeItem('fg_access_token')
    }
    const before = calls().length
    out.release()
    await settle(5)
    expect(calls().slice(before)).toEqual([])
    expect(w.find(TOKEN_BOX).exists()).toBe(false)
    expect(toastText(w)).toBe('')
    expectTokenOnlyInBox(w, pendingToken(), false)
  })

  it('PATCH out, leave without saving: the late answer neither re-reads nor reports', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'late-name')
    const out = server.hold('write')
    await click(w, '[data-testid="edit-save"]')
    const move = await start('/settings/manage/users')
    expect(w.find('[data-testid="leave-saving"]').exists()).toBe(true)
    await click(w, '[data-testid="leave-discard"]')
    await move.done
    const before = calls().length
    out.release()
    await settle(5)
    expect(calls().slice(before)).toEqual([])
    expect(w.find('[data-testid="edit-saved"]').exists()).toBe(false)
    expect(w.find('[data-testid="agent-action-error"]').exists()).toBe(false)
  })

  it('post-PATCH re-read out, role loss: the late list is not applied and no success is reported', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'late-name')
    const out = server.hold('list')
    await click(w, '[data-testid="edit-save"]')
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    await waitForRoute('/settings')
    const before = calls().length
    out.release()
    await settle(5)
    expect(calls().slice(before)).toEqual([])
    expect(w.text()).not.toContain('build-online')
    expect(toastText(w)).toBe('')
  })
})
