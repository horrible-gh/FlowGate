import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  bodiesOf, expectAgentFamilyOnly, fieldValue, pick, serveAgents, watchConsole, type AgentsServer,
} from '@testkit/seed/features/settings/views/agentsServer'
import { beginSession, click, endSession, open, type as typeInto, writes } from '@testkit/seed/features/settings/views/systemSession'

const AGENTS = '/settings/system/agents'
const WORKDIR = '[data-testid="edit-remote-workdir"]'
const STATE = '[data-testid="edit-state"]'
const SAVE = '[data-testid="edit-save"]'
const HOURS = '[data-testid="edit-cleanup-hours"]'
const CLEANUP = '[data-testid="edit-cleanup-enabled"]'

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

describe('system agent work folder and cleanup', () => {
  it('the work folder location takes the parent folder and saves it with /${AGENT_JOB_ID}', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    const dialog = w.get('[data-testid="agent-detail"]')
    expect(w.get('.agent-dialog-title h2').text()).toBe('build-online')
    expect(w.get('[data-field="connection"]').text()).toBe('온라인')
    expect(dialog.text()).not.toContain('나중에 바꿀 수 있습니다')
    expect(dialog.text()).not.toContain('heartbeat로 보고한')
    const field = dialog.get(WORKDIR)
    expect(dialog.get('label[for="agent-dialog-workdir"]').text()).toBe('작업 폴더 위치')
    expect(field.attributes('placeholder')).toBe('/data/flowgate')
    expect(w.get('[data-testid="edit-workdir-empty"]').text()).toContain('비어 있으면 작업을 받을 수 없습니다')
    expect(w.get(STATE).text()).toBe('변경 사항 없음')
    await typeInto(w, WORKDIR, '/tmp/flowgate/')
    expect(w.get('[data-testid="edit-workdir-preview"]').text()).toBe('작업마다 /tmp/flowgate/job_… 폴더를 새로 만듭니다.')
    expect(w.get(STATE).text()).toBe('저장하지 않은 변경 1개')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /)).toEqual([{ remote_workdir: '/tmp/flowgate/${AGENT_JOB_ID}' }])
    expect(server.find('agt_a_online')!.remote_workdir).toBe('/tmp/flowgate/${AGENT_JOB_ID}')
    expect(w.get('[data-testid="edit-saved"]').text()).toBe('변경을 저장했습니다.')

    // Opening a saved value shows the parent only, and opening alone changes nothing.
    await click(w, '[data-testid="edit-cancel"]')
    await pick(w, 'agt_a_online')
    expect(fieldValue(w, WORKDIR)).toBe('/tmp/flowgate')
    expect(w.get(STATE).text()).toBe('변경 사항 없음')
    expect(w.get(SAVE).attributes('disabled')).toBeDefined()
    await click(w, '[data-testid="edit-cancel"]')
    expect(w.find('[data-testid="leave-confirm"]').exists()).toBe(false)

    // A Windows path gets a backslash.
    await pick(w, 'agt_a_online')
    await typeInto(w, WORKDIR, 'C:\\flowgate')
    expect(w.get('[data-testid="edit-workdir-preview"]').text()).toBe('작업마다 C:\\flowgate\\job_… 폴더를 새로 만듭니다.')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /).at(-1)).toEqual({ remote_workdir: 'C:\\flowgate\\${AGENT_JOB_ID}' })
    await pick(w, 'agt_a_online')
    expect(fieldValue(w, WORKDIR)).toBe('C:\\flowgate')

    // Empty clears the setting.
    await typeInto(w, WORKDIR, '  ')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /).at(-1)).toEqual({ remote_workdir: null })
    await pick(w, 'agt_f_local')
    expect(w.find(WORKDIR).exists()).toBe(false)
  })

  it('a variable in the middle stays as written; a typed variable is never doubled', async () => {
    server.find('agt_a_online')!.remote_workdir = 'C:\\fg\\${AGENT_JOB_ID}\\w'
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    expect(fieldValue(w, WORKDIR)).toBe('C:\\fg\\${AGENT_JOB_ID}\\w')
    expect(w.get('[data-testid="edit-workdir-preview"]').text()).toBe('작업마다 C:\\fg\\job_…\\w 폴더를 새로 만듭니다.')
    expect(w.get(SAVE).attributes('disabled')).toBeDefined()
    await typeInto(w, WORKDIR, '/srv/fg/${AGENT_JOB_ID}')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /)).toEqual([{ remote_workdir: '/srv/fg/${AGENT_JOB_ID}' }])
    await pick(w, 'agt_a_online')
    expect(fieldValue(w, WORKDIR)).toBe('/srv/fg')
    expect(w.get(SAVE).attributes('disabled')).toBeDefined()
  })

  it('an older fixed folder is shown as shared and gets per-job folders once edited', async () => {
    server.find('agt_a_online')!.remote_workdir = '/legacy/fixed'
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    expect(fieldValue(w, WORKDIR)).toBe('/legacy/fixed')
    expect(w.get('[data-testid="edit-workdir-shared"]').text()).toContain('모든 작업이 /legacy/fixed 폴더 하나를 같이 씁니다')
    expect(w.find('[data-testid="edit-workdir-preview"]').exists()).toBe(false)
    expect(w.get(STATE).text()).toBe('변경 사항 없음')
    await typeInto(w, WORKDIR, '/legacy/fixed')
    expect(w.get('[data-testid="edit-workdir-preview"]').text()).toBe('작업마다 /legacy/fixed/job_… 폴더를 새로 만듭니다.')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /)).toEqual([{ remote_workdir: '/legacy/fixed/${AGENT_JOB_ID}' }])
    expect(fieldValue(w, WORKDIR)).toBe('/legacy/fixed')
    expect(w.get(SAVE).attributes('disabled')).toBeDefined()
  })

  it('work folder auto cleanup ON/OFF and the keep time are shown, sent as changed fields only and read back', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    const group = w.get('[data-testid="edit-workspace-cleanup"]')
    expect(group.text()).toContain('작업 폴더 자동 정리')
    expect(group.text()).toContain('작업이 끝나고')
    expect(group.text()).toContain('시간 뒤 폴더를 지웁니다 (1~720).')
    expect(w.get(HOURS).attributes('aria-label')).toBe('완료 후 보관 시간(시간)')
    expect(w.get(CLEANUP).attributes('aria-checked')).toBe('true')
    expect(fieldValue(w, HOURS)).toBe('24')
    await typeInto(w, HOURS, '48')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /)).toEqual([{ workspace_cleanup_retention_hours: 48 }])
    expect(server.find('agt_a_online')!.hours).toBe(48)
    // only the changed field was sent
    expect(server.find('agt_a_online')!.cleanup).toBeUndefined()
    await pick(w, 'agt_a_online')
    await click(w, CLEANUP)
    expect(w.find(HOURS).exists()).toBe(false)
    expect(w.get('[data-testid="edit-workspace-cleanup"]').text()).not.toContain('시간 뒤 폴더를 지웁니다')
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /).at(-1)).toEqual({ workspace_cleanup_enabled: false })
    expect(server.find('agt_a_online')).toMatchObject({ cleanup: false, hours: 48 })
    await pick(w, 'agt_a_online')
    expect(w.get(CLEANUP).attributes('aria-checked')).toBe('false')
    expect(w.find(HOURS).exists()).toBe(false)
    await click(w, CLEANUP)
    expect(fieldValue(w, HOURS)).toBe('48')
    await click(w, CLEANUP)
    await pick(w, 'agt_f_local')
    expect(w.find('[data-testid="edit-workspace-cleanup"]').exists()).toBe(false)
  })

  it('layout: sections, one status chip, change count, hidden hours not checked', async () => {
    Object.assign(server.agents[0], { reported: { ai_cli: false, ai_api: true, storage: false } })
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    // hairlines only, no section headings
    expect(w.findAll('.agent-sec-h')).toHaveLength(0)
    expect(w.find('[data-testid="edit-enabled-off"]').exists()).toBe(false)
    expect(w.get('[data-testid="agent-max-jobs-tip"]').attributes('title')).toBe('채팅과 카드 작업을 합친 수이며, 넘는 작업은 순서대로 대기합니다.')
    expect(w.findAll('[data-field="connection"]')).toHaveLength(1)
    expect(w.get('[data-testid="agent-status"]').text()).toContain('linux / amd64 · 최근 접속')
    expect(w.get('[data-testid="agent-cli-missing"]').text()).toContain('설치하면 다음 접속부터')
    expect(w.get('[data-testid="agent-running"]').text()).toBe('지금 0개 실행 중')
    expect(w.find('input[type="checkbox"]').exists()).toBe(false)
    await typeInto(w, '[data-testid="agent-max-jobs"]', '40')
    await typeInto(w, '[data-testid="edit-name"]', 'renamed')
    expect(w.get(STATE).text()).toBe('저장하지 않은 변경 2개')
    expect(w.get(SAVE).attributes('disabled')).toBeDefined()
    await typeInto(w, '[data-testid="agent-max-jobs"]', '4')
    await typeInto(w, HOURS, '0')
    expect(w.get('[data-testid="edit-cleanup-hours-invalid"]').exists()).toBe(true)
    await click(w, CLEANUP)
    expect(w.find('[data-testid="edit-cleanup-hours-invalid"]').exists()).toBe(false)
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /)).toEqual([{ name: 'renamed', workspace_cleanup_enabled: false }])
  })

  it.each(['0', '721', '1.5', ''])('keep time %j is refused on screen and nothing is sent', async (value) => {
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    await typeInto(w, HOURS, value)
    expect(w.get('[data-testid="edit-cleanup-hours-invalid"]').text()).toBe('보관 시간은 1~720 사이의 정수로 입력하세요.')
    expect(w.get(SAVE).attributes('disabled')).toBeDefined()
    await click(w, SAVE)
    expect(writes()).toEqual([])
    await typeInto(w, HOURS, '720')
    expect(w.find('[data-testid="edit-cleanup-hours-invalid"]').exists()).toBe(false)
    await click(w, SAVE)
    expect(bodiesOf(/^PATCH /)).toEqual([{ workspace_cleanup_retention_hours: 720 }])
  })
})
