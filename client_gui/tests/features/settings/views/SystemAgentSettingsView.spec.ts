import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  deleteRow, editName, expectAgentFamilyOnly, fixtures, focusWindow, pick, serveAgents, toastText, watchConsole, bodiesOf, type AgentsServer,
} from '@testkit/seed/features/settings/views/agentsServer'
import { waitForRoute } from '@testkit/seed/features/settings/settingsAccessFixtures'
import {
  ADMIN, beginSession, calls, click, endSession, go, open, start, type as typeInto, path, writes,
} from '@testkit/seed/features/settings/views/systemSession'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

const AGENTS = '/settings/system/agents'
const LIST = 'GET /api/v1/system/agents'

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

describe('system agents menu', () => {
  it('opens System Agents under System and exposes a separate personal entry', async () => {
    const w = await open(AGENTS)
    expect(w.get('.scope.open [data-scope]').attributes('data-scope')).toBe('system')
    const link = w.get('[data-subnav="agents"]')
    expect(link.text()).toBe('시스템 에이전트')
    expect(link.attributes('href')).toBe('/app/settings/system/agents')
    expect(link.attributes('aria-current')).toBe('page')
    await click(w, '.nav-home')
    await waitForRoute('/settings')
    expect(w.get('[data-scope-card="me"]').text()).toContain('에이전트')
    expect(w.get('[data-scope-card="system"]').text()).toContain('시스템 에이전트')
    await go(AGENTS)
    await click(w, '[data-subnav="agents"]')
    expect(path()).toBe(AGENTS)
    expect(w.find('[data-panel="system-agents"]').exists()).toBe(true)
    expect(writes()).toEqual([])
  })

  it.each([false, null])('removes system access and late data on privilege/session loss (%s)', async (admin) => {
    const out = server.hold('list')
    const w = await open(AGENTS)
    expect(w.get('[data-subnav="agents"]').text()).toBe('시스템 에이전트')
    setCurrentUserWithCaps(admin === null ? null : { ...ADMIN, isAdmin: false })
    await waitForRoute('/settings')
    out.release()
    await settle(5)
    expect(w.find('[data-panel="system-agents"]').exists()).toBe(false)
    expect(w.text()).not.toContain('build-online')
    expect(w.get('[data-scope-card="me"]').text()).toContain('에이전트')
    expect(w.find('a[href="/app/settings/system/agents"]').exists()).toBe(false)
    expect(calls()).toEqual([LIST])
    expect(writes()).toEqual([])
  })
})

describe('system agents list', () => {
  it('one GET; only names, states, last seen and two named icon actions, without the old table, counts, search or drawer', async () => {
    const w = await open(AGENTS)
    expect(calls()).toEqual([LIST])
    expect(w.get('[data-panel="system-agents"]').text()).toContain('등록된 시스템 에이전트')
    expect(w.get('[data-testid="agent-new"]').text()).toContain('에이전트 등록')
    const rows = w.findAll('.agent-row')
    expect(rows.map((r) => r.attributes('data-agent'))).toEqual(fixtures().map((r) => r.agent_id))
    expect(rows.map((r) => r.get('[data-runtime]').text())).toEqual(['온라인', '오프라인', '프로토콜 비호환', '자격 증명 해지', '등록 대기', '로컬 실행'])
    expect(rows[4].text()).toContain('최근 접속 연결 전')
    expect(rows[0].text()).not.toContain('linux')
    expect(rows[0].text()).not.toContain('amd64')
    expect(rows[0].text()).not.toContain('AI CLI')
    expect(rows[0].text()).not.toContain('상세')
    expect(w.find('input[type="search"], [data-testid="agent-stats"], [data-filter], table, .legend, .fgs-drawer').exists()).toBe(false)
    expect(rows[0].get('[data-edit-agent]').attributes('title')).toBe('수정')
    expect(rows[0].get('[data-edit-agent]').attributes('aria-label')).toBe('build-online 수정')
    expect(rows[0].findAll('button')).toHaveLength(2)
    expect(w.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))).toEqual(['general', 'connection', 'keys', 'logs', 'voice', 'tools', 'work', 'commands', 'env', 'agents'])
  })

  it('disabled takes priority; incompatible and revoked are never presented as online; edit has read-only status and OS', async () => {
    server.agents[0].enabled = false
    const w = await open(AGENTS)
    expect(w.get('[data-agent="agt_a_online"] [data-runtime]').text()).toBe('사용 중지')
    await pick(w, 'agt_c_incompat')
    expect(w.get('[data-field="connection"]').text()).toBe('프로토콜 비호환')
    expect(w.get('[data-field="platform"]').text()).toBe('linux / amd64')
    expect(w.find('[data-testid="agent-status"] input').exists()).toBe(false)
    expect(w.find('[data-edit-cap="storage"], [data-testid="edit-path"], [data-testid="agent-enable"], [data-testid="agent-revoke"]').exists()).toBe(false)
    expect(w.findAll('[data-edit-cap]').map((c) => c.attributes('data-edit-cap'))).toEqual([])
  })

  it.each([403, 500])('list GET %i is an error with GET-only retry, never an empty list', async (status) => {
    server.failListGet = status
    const w = await open(AGENTS)
    expect(w.find('[data-testid="agents-error"]').exists()).toBe(true)
    expect(w.find('[data-testid="agents-empty"]').exists()).toBe(false)
    server.failListGet = 0
    server.agents = []
    await click(w, '[data-testid="agents-retry"]')
    expect(w.find('[data-testid="agents-empty"]').exists()).toBe(true)
    expect(writes()).toEqual([])
  })

  it('a non-administrator cannot open the management view or send its GET', async () => {
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    const w = await open(AGENTS)
    expect(w.find('[data-panel="system-agents"]').exists()).toBe(false)
    expect(calls()).toEqual([])
  })
})

describe('system agents deletion and failed confirmation', () => {
  it('cancel sends nothing; confirm sends one DELETE and removes the row after GET', async () => {
    const w = await open(AGENTS)
    await deleteRow(w)
    await click(w, '[data-testid="agent-confirm-cancel"]')
    expect(writes()).toEqual([])
    await deleteRow(w)
    await click(w, '[data-testid="agent-confirm-ok"]')
    expect(writes()).toEqual(['DELETE /api/v1/system/agents/agt_e_new'])
    expect(w.find('[data-agent="agt_e_new"]').exists()).toBe(false)
    expect(calls().at(-1)).toBe(LIST)
  })

  it('registration history no longer disables delete; a registered row is deleted', async () => {
    const w = await open(AGENTS)
    for (const id of ['agt_a_online', 'agt_b_offline', 'agt_c_incompat', 'agt_d_revoked']) {
      expect(w.get(`[data-delete-agent="${id}"]`).attributes('disabled')).toBeUndefined()
      expect(w.get(`[data-delete-agent="${id}"]`).element.parentElement?.title).toBe('삭제')
    }
    await deleteRow(w, 'agt_d_revoked')
    expect(w.get('[data-testid="agent-confirm"]').text()).toContain('등록·실행 이력은 유지됩니다')
    await click(w, '[data-testid="agent-confirm-ok"]')
    expect(writes()).toEqual(['DELETE /api/v1/system/agents/agt_d_revoked'])
    expect(w.find('[data-agent="agt_d_revoked"]').exists()).toBe(false)
    expect(toastText(w)).toBeTruthy()
  })

  it('409 agent_has_active_jobs keeps the row and says to delete after the jobs finish', async () => {
    const w = await open(AGENTS)
    server.find('agt_a_online')!.activeJobs = true
    await deleteRow(w, 'agt_a_online')
    await click(w, '[data-testid="agent-confirm-ok"]')
    expect(w.get('[data-testid="agent-action-error"]').text()).toBe('진행 중인 작업이 있습니다. 작업이 끝난 뒤 삭제하세요.')
    expect(w.find('[data-agent="agt_a_online"]').exists()).toBe(true)
    expect(w.get('[data-delete-agent="agt_a_online"]').attributes('disabled')).toBeUndefined()
    expect(server.find('agt_a_online')).toBeDefined()
    expect(toastText(w)).toBe('')
  })

  it.each([403, 503])('PATCH and DELETE %i retain input and rows without success', async (status) => {
    const clock = fakeClock()
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'kept-input')
    server.failNext(/^PATCH /, status, { detail: 'refused' })
    await click(w, '[data-testid="edit-save"]')
    if (status === 503) await restoreConnection(clock)
    expect(editName(w)).toBe('kept-input')
    expect(server.find('agt_e_new')!.name).toBe('fresh-remote')
    expect(w.get('[data-testid="agent-action-error"]').text()).toBeTruthy()
    await click(w, '[data-testid="agent-editor-close"]')
    await click(w, '[data-testid="leave-discard"]')
    await deleteRow(w)
    server.failNext(/^DELETE /, status, { detail: 'refused' })
    await click(w, '[data-testid="agent-confirm-ok"]')
    if (status === 503) await restoreConnection(clock)
    expect(w.find('[data-agent="agt_e_new"]').exists()).toBe(true)
    expect(w.get('[data-testid="agent-action-error"]').text()).toBeTruthy()
    expect(toastText(w)).toBe('')
  })

  it('DELETE 204 followed by a failed GET is unconfirmed; retry sends GET only', async () => {
    const w = await open(AGENTS)
    await deleteRow(w)
    server.failListGet = 500
    await click(w, '[data-testid="agent-confirm-ok"]')
    expect(w.find('[data-agent="agt_e_new"]').exists()).toBe(true)
    expect(toastText(w)).toContain('결과를 확인하지 못했습니다')
    expect(toastText(w)).not.toContain('삭제됨')
    server.failListGet = 0
    await click(w, '[data-testid="agents-refresh-retry"]')
    expect(writes()).toEqual(['DELETE /api/v1/system/agents/agt_e_new'])
    expect(w.find('[data-agent="agt_e_new"]').exists()).toBe(false)
  })

  it('PATCH success with failed GET keeps the dialog unconfirmed and a retry does not repeat PATCH', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'saved-name')
    server.failListGet = 500
    await click(w, '[data-testid="edit-save"]')
    expect(w.find('[data-testid="edit-saved"]').exists()).toBe(false)
    expect(toastText(w)).toContain('결과를 확인하지 못했습니다')
    server.failListGet = 0
    await click(w, '[data-testid="agents-refresh-retry"]')
    expect(bodiesOf(/^PATCH /)).toEqual([{ name: 'saved-name' }])
    expect(editName(w)).toBe('saved-name')
  })
})

describe('system agents modals and unsaved edits', () => {
  it('backdrop preserves unsaved input; explicit close asks first and Escape still closes', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle(3)
    expect(w.find('[data-testid="agent-detail"]').exists()).toBe(false)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'unsaved')
    const overlay = w.get('.ui-modal-overlay')
    await overlay.trigger('mousedown')
    await overlay.trigger('mouseup')
    await settle(3)
    expect(w.find('[data-testid="agent-detail"]').exists()).toBe(true)
    expect(editName(w)).toBe('unsaved')
    expect(w.find('[data-testid="leave-confirm"]').exists()).toBe(false)
    await click(w, '[data-testid="agent-editor-close"]')
    await click(w, '[data-testid="leave-stay"]')
    expect(editName(w)).toBe('unsaved')
    await click(w, '[data-testid="agent-editor-close"]')
    await click(w, '[data-testid="leave-discard"]')
    await pick(w, 'agt_e_new')
    expect(editName(w)).toBe('fresh-remote')
    expect(writes()).toEqual([])
  })

  it('an unsaved route move is held; role loss never waits for confirmation', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'unsaved')
    const move = await start('/settings/manage/users')
    await click(w, '[data-testid="leave-stay"]')
    await move.done
    expect(path()).toBe(AGENTS)
    expect(editName(w)).toBe('unsaved')
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    await waitForRoute('/settings')
    expect(w.find('[data-testid="leave-confirm"]').exists()).toBe(false)
    expect(writes()).toEqual([])
  })
})

describe('system agents edit values follow the list; only touched fields are sent', () => {
  it('nothing typed: another administrator rename is shown without making the form dirty', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    server.find('agt_e_new')!.name = 'renamed-elsewhere'
    await focusWindow()
    expect(editName(w)).toBe('renamed-elsewhere')
    expect(w.get('[data-testid="edit-save"]').attributes('disabled')).toBeDefined()
    expect(writes()).toEqual([])
  })

  it('rebases untouched capacity and preserves a typed name', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'my-name')
    server.find('agt_e_new')!.maxJobs = 8
    await focusWindow()
    expect(editName(w)).toBe('my-name')
    expect((w.get('[data-testid="agent-max-jobs"]').element as HTMLInputElement).value).toBe('8')
    await click(w, '[data-testid="edit-save"]')
    expect(bodiesOf(/^PATCH /)).toEqual([{ name: 'my-name' }])
    expect(w.find('[data-testid="agent-detail"]').exists()).toBe(true)
  })

  it('waits for an in-flight GET before saving a typed capacity', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="agent-max-jobs"]', '8')
    const out = server.hold('list')
    await focusWindow()
    await click(w, '[data-testid="edit-save"]')
    expect(writes()).toEqual([])
    server.find('agt_e_new')!.name = 'other-name'
    out.release()
    await settle(5)
    expect(bodiesOf(/^PATCH /)).toEqual([{ max_concurrent_jobs: 8 }])
    expect(editName(w)).toBe('other-name')
  })

  it('a discarded edit stays discarded when switching to create and cancelling', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="edit-name"]', 'half-typed')
    await click(w, '[data-testid="agent-new"]')
    await click(w, '[data-testid="leave-stay"]')
    expect(editName(w)).toBe('half-typed')
    await click(w, '[data-testid="agent-new"]')
    await click(w, '[data-testid="leave-discard"]')
    await click(w, '[data-testid="agent-create-cancel"]')
    await pick(w, 'agt_e_new')
    expect(editName(w)).toBe('fresh-remote')
    expect(writes()).toEqual([])
  })
})
