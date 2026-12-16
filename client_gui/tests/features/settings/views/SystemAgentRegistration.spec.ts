import { DOMWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import {
  bodiesOf, createAgent, expectAgentFamilyOnly, expectTokenOnlyInBox, pick, serveAgents, toastText, watchConsole, type AgentsServer,
} from '@testkit/seed/features/settings/views/agentsServer'
import { beginSession, click, endSession, open, type as typeInto, writes } from '@testkit/seed/features/settings/views/systemSession'

const AGENTS = '/settings/system/agents'
const CREATE = /^POST \/api\/v1\/system\/agents$/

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

describe('registering and editing a system agent', () => {
  it('new remote: POST with all required fields, then same-ID POST {} enrollment, then GET', async () => {
    const w = await open(AGENTS)
    await createAgent(w)
    expect(writes()).toEqual(['POST /api/v1/system/agents', 'POST /api/v1/system/agents/agt_new1/enrollments'])
    expect(bodiesOf(CREATE)).toEqual([{
      name: 'new-machine', remote_workdir: null, workspace_cleanup_enabled: true, workspace_cleanup_retention_hours: 24, max_concurrent_jobs: 4,
    }])
    const created = server.find('agt_new1')!
    expect(w.find('[data-testid="agent-create-form"]').exists()).toBe(false)
    expectTokenOnlyInBox(w, created.pending!.token, true)
    expect(w.get('[data-testid="enrollment-expiry"]').attributes('datetime')).toBe(created.pending!.expires_at)
    expect(w.get('[data-testid="enrollment-expiry"]').text()).toMatch(/까지$/)
  })

  it('registration saves capacity, workdir and cleanup in the same dialog', async () => {
    const host = await open(AGENTS, true)
    await click(host, '[data-testid="agent-new"]')
    const w = new DOMWrapper(document.body)
    expect(w.find('[data-location], [data-cap], [data-testid="agent-enabled"]').exists()).toBe(false)
    const dialog = w.get('.agent-settings-dialog').element
    await typeInto(w, '[data-testid="agent-name"]', 'new-machine')
    await typeInto(w, '[data-testid="agent-max-jobs"]', '8')
    await typeInto(w, '[data-testid="edit-remote-workdir"]', '/jobs')
    await typeInto(w, '[data-testid="edit-cleanup-hours"]', '48')
    await click(w, '[data-testid="agent-create-submit"]')
    // the same dialog stays on screen, it is not replaced
    expect(w.findAll('.agent-settings-dialog')).toHaveLength(1)
    expect(w.get('.agent-settings-dialog').element).toBe(dialog)
    expect(server.find('agt_new1')).toMatchObject({ enabled: true, location: 'remote', maxJobs: 8, hours: 48, remote_workdir: '/jobs/${AGENT_JOB_ID}' })
    await click(w, '[data-testid="edit-cancel"]')
    await pick(host, 'agt_new1')
    expect(w.find('[data-testid="enrollment-token"]').exists()).toBe(false)
    await click(w, '[data-testid="enrollment-retry"]')
    expect(server.tokens).toBe(2)
    expectTokenOnlyInBox(w, server.find('agt_new1')!.pending!.token, true)
  })

  it.each(['0', '33', '1.5', ''])('rejects capacity %j and preserves dirty input on close', async (value) => {
    const w = await open(AGENTS)
    await pick(w, 'agt_a_online')
    await typeInto(w, '[data-testid="agent-max-jobs"]', value)
    expect(w.get('[data-testid="edit-save"]').attributes('disabled')).toBeDefined()
    await click(w, '[data-testid="edit-cancel"]')
    expect(w.find('[data-testid="leave-confirm"]').exists()).toBe(true)
    expect(writes()).toEqual([])
  })

  it('saves capacity and enabled independently and requires saved enable before reissue', async () => {
    const w = await open(AGENTS)
    await pick(w, 'agt_e_new')
    await typeInto(w, '[data-testid="agent-max-jobs"]', '32')
    await click(w, '[data-testid="edit-save"]')
    expect(bodiesOf(/^PATCH /)).toEqual([{ max_concurrent_jobs: 32 }])
    await click(w, '[data-testid="edit-enabled"]')
    expect(w.get('[data-testid="edit-enabled"]').attributes('aria-checked')).toBe('false')
    await click(w, '[data-testid="edit-save"]')
    expect(w.find('[data-testid="enrollment-retry"]').exists()).toBe(false)
    await click(w, '[data-testid="edit-enabled"]')
    expect(w.find('[data-testid="enrollment-retry"]').exists()).toBe(false)
    await click(w, '[data-testid="edit-save"]')
    expect(w.find('[data-testid="enrollment-retry"]').exists()).toBe(true)
  })

  it('local and disabled agents remain editable, preserving hidden storage, enabled, location and executable path', async () => {
    Object.assign(server.agents[5], { enabled: false, configured: { ai_cli: true, ai_api: false, storage: true } })
    const w = await open(AGENTS)
    await pick(w, 'agt_f_local')
    await typeInto(w, '[data-testid="edit-name"]', 'local-renamed')
    await click(w, '[data-testid="edit-save"]')
    expect(bodiesOf(/^PATCH /)).toEqual([{ name: 'local-renamed' }])
    expect(server.find('agt_f_local')).toMatchObject({ enabled: false, location: 'local', connection_mode: null, local_executable_path: '/opt/flowgate-agent', configured: { storage: true } })
  })

  it('English strings have a real token label and a singular change count', () => {
    const en = (key: string, named: Record<string, unknown> = {}) => i18n.global.t(key, named, { locale: 'en' })
    expect(en('gui.agent_screen.retry_issue')).toBe('Reissue enrollment token')
    expect(en('gui.agent_capacity.changes_one')).toBe('1 unsaved change')
    expect(en('gui.agent_capacity.changes', { count: 2 })).toBe('2 unsaved changes')
  })

  it('registration header and a parent folder registered with /${AGENT_JOB_ID}', async () => {
    const w = await open(AGENTS)
    await click(w, '[data-testid="agent-new"]')
    expect(w.get('.agent-dialog-title h2').text()).toBe('새 에이전트 등록')
    expect(w.get('[data-testid="agent-status"]').text()).toBe('이름만 입력하면 바로 등록됩니다. 나머지는 나중에 바꿀 수 있습니다.')
    expect(w.find('[data-field="connection"]').exists()).toBe(false)
    expect(w.find('[data-testid="edit-enabled"]').exists()).toBe(false)
    await typeInto(w, '[data-testid="agent-name"]', 'win-pc')
    await typeInto(w, '[data-testid="edit-remote-workdir"]', 'D:\\fg\\')
    await typeInto(w, '[data-testid="edit-cleanup-hours"]', '')
    await click(w, '[data-testid="edit-cleanup-enabled"]')
    await click(w, '[data-testid="agent-create-submit"]')
    expect(bodiesOf(CREATE)).toEqual([{
      name: 'win-pc', remote_workdir: 'D:\\fg\\${AGENT_JOB_ID}', workspace_cleanup_enabled: false, workspace_cleanup_retention_hours: 24, max_concurrent_jobs: 4,
    }])
  })

  it('empty/long names send nothing; create 403 keeps the form and input without reporting success', async () => {
    const w = await open(AGENTS)
    await click(w, '[data-testid="agent-new"]')
    expect(w.findAll('[data-cap]').map((c) => c.attributes('data-cap'))).toEqual([])
    expect(w.find('[data-testid="agent-location"]').exists()).toBe(false)
    expect(w.find('[data-testid="agent-enabled"]').exists()).toBe(false)
    expect(w.find('[data-testid="agent-path"]').exists()).toBe(false)
    expect(w.get('[data-testid="agent-name"]').attributes('maxlength')).toBe('100')
    await click(w, '[data-testid="agent-create-submit"]')
    await typeInto(w, '[data-testid="agent-name"]', 'a'.repeat(101))
    expect(w.get('[data-testid="agent-create-submit"]').attributes('disabled')).toBeDefined()
    expect(writes()).toEqual([])
    await typeInto(w, '[data-testid="agent-name"]', 'kept-name')
    server.failNext(CREATE, 403, { detail: 'Forbidden' })
    await click(w, '[data-testid="agent-create-submit"]')
    expect(w.get('[data-testid="agent-form-error"]').text()).toBe('권한이 없습니다.')
    expect((w.get('[data-testid="agent-name"]').element as HTMLInputElement).value).toBe('kept-name')
    expect(w.find('[data-testid="agent-enrollment"]').exists()).toBe(false)
    expect(toastText(w)).toBe('')
  })
})
