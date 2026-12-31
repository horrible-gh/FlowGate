import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import AgentDownloadDialog from '@/features/settings/components/AgentDownloadDialog.vue'
import { detectDevice, preferredTarget, programSize } from '@/features/settings/agentPrograms'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const provider: ProviderItem = { id: 'r1', name: 'Typed name', exec_type: 'cli', exec_location: 'remote', kind: 'custom', enabled: true, cli_command: 'fake-cli', target_agent_id: 'a' }
const agent = (id: string, over: Record<string, unknown> = {}) => ({
  agent_id: id, name: `Agent ${id}`, enabled: true, location: 'remote', connection_mode: 'agent_pull',
  local_executable_path: null, configured_capabilities: { ai_cli: true, ai_api: false, storage: false },
  reported_capabilities: { ai_cli: true, ai_api: null, storage: null },
  effective_capabilities: { ai_cli: true, ai_api: false, storage: false },
  registration_status: 'registered', credential_status: 'active', has_registration_history: true,
  enrollment_status: 'none', online_status: 'online', ...over,
})
const at = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T
const press = async (selector: string) => { at<HTMLElement>(selector).click(); await settle(5) }
const enter = async (selector: string, value: string, event = 'input') => {
  const field = at<HTMLInputElement>(selector)
  field.value = value
  field.dispatchEvent(new Event(event))
  await settle(5)
}
const device = (userAgent: string, maxTouchPoints = 0, architecture?: string) => detectDevice({
  userAgent, maxTouchPoints,
  userAgentData: architecture ? { getHighEntropyValues: async () => ({ architecture, bitness: '64' }) } : undefined,
} as unknown as Navigator)

/** My Agents (only `a` at first) plus what registering one more reads and writes. */
function serveRegistration() {
  setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
  signedIn()
  const agents = [agent('a')]
  const created = agent('new', { name: 'Office', credential_status: 'none', registration_status: 'pending', enrollment_status: 'pending', online_status: 'offline', remote_workdir: null })
  apiFake.on('GET /api/v1/me/agents', () => apiFake.ok({ agents: [...agents] }))
  apiFake.on('POST /api/v1/me/agents', () => { agents.push(created); return apiFake.ok(created, 201) })
  apiFake.on('POST /api/v1/me/agents/new/enrollments', apiFake.ok({ agent_id: 'new', enrollment_token: 'enr-test', expires_at: new Date(Date.now() + 600_000).toISOString() }, 201))
  // The Agent screen's menu reads these while it is set up.
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ workspaces: [] }))
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  return agents
}

async function registerOffice() {
  await press('[data-testid="provider-agent-register"]')
  await waitUntil(() => expect(at('[data-testid="agent-name"]')).not.toBeNull())
  await enter('[data-testid="agent-name"]', 'Office')
  await press('[data-testid="agent-create-submit"]')
}

// The dialog loads this screen on demand: loaded here, it opens without waiting for the file.
beforeAll(async () => { await import('@/features/settings/views/SystemAgentSettingsView.vue') })

beforeEach(() => {
  serveSeededUserRefresh()
  cliPresetAnswers()
})

describe('agent program preselection', () => {
  const programs = ['windows-amd64', 'windows-arm64', 'darwin-arm64', 'darwin-amd64', 'linux-amd64', 'linux-arm64']
    .map((target) => ({ target, filename: 'f', size: 1 }))

  it.each([
    ['Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 0, undefined, 'windows-amd64'],
    ['Mozilla/5.0 (Windows NT 10.0; Win64; x64)', 0, 'arm', 'windows-arm64'],
    ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 0, undefined, 'darwin-arm64'],
    ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 0, 'x86', 'darwin-amd64'],
    ['Mozilla/5.0 (X11; Linux aarch64)', 0, undefined, 'linux-arm64'],
    ['Mozilla/5.0 (Linux; Android 14)', 5, undefined, 'windows-amd64'],
    ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 5, undefined, 'windows-amd64'],
  ])('%s (touch %i, cpu %s) picks %s', async (ua, touch, cpu, expected) => {
    expect(preferredTarget(programs, await device(ua, touch, cpu))).toBe(expected)
  })

  it('shows the size in MB', () => expect(programSize(8 * 1024 * 1024)).toBe('8.0MB'))
})

describe('the download dialog', () => {
  it('tells how to run an unsigned program on Windows and macOS only', async () => {
    const programs = ['windows-amd64', 'darwin-arm64', 'linux-amd64'].map((target) => ({ target, filename: 'flowgate-agent', size: 1 }))
    apiFake.on('GET /api/v1/me/agent-programs', apiFake.ok({ programs }))
    await mountApp(AgentDownloadDialog, { route: '/' })
    await settle(5)
    const noteFor = async (target: string) => {
      await enter('select[data-testid="agent-download-target"]', target, 'change')
      return at('[data-testid="agent-download-run-note"]')?.textContent ?? null
    }

    expect(await noteFor('windows-amd64')).toContain('추가 정보')
    expect(await noteFor('darwin-arm64')).toContain('chmod +x')
    expect(await noteFor('linux-amd64')).toBeNull()
  })
})

describe('registering an Agent from the AI dialog', () => {
  it('keeps what was typed and picked, lists the new Agent, and downloads from the dialog link', async () => {
    serveRegistration()
    apiFake.on('GET /api/v1/me/agent-programs', apiFake.ok({ programs: [{ target: 'linux-amd64', filename: 'flowgate-agent', size: 8 * 1024 * 1024 }] }))
    apiFake.on('GET /api/v1/me/agent-programs/linux-amd64', apiFake.ok('bytes'))
    // The test DOM has no object URLs: saveBlob's two calls are stood in.
    const createUrl = vi.fn(() => 'blob:x')
    Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: vi.fn() })

    // The registration dialog is the Agent screen's own, which reads the route as it does in the app.
    await mountApp(AiProviderEditDialog, { props: { open: true, provider }, route: '/' })
    await settle()
    await registerOffice()

    expect(at('[data-testid="enrollment-token"]').textContent).toBe('enr-test')
    // No working folder yet: the settings stay open.
    expect(at<HTMLDetailsElement>('[data-testid="agent-settings"]').open).toBe(true)
    await press('[data-testid="agent-program-link"]')
    expect(at<HTMLSelectElement>('select[data-testid="agent-download-target"]').textContent).toContain('Linux 일반 PC·서버 · 8.0MB')
    await press('[data-testid="agent-download-start"]')
    expect(createUrl).toHaveBeenCalled()
    await press('[data-testid="agent-download-close"]')
    expect(at('[data-testid="agent-download"]')).toBeNull()
    expect(at('[data-testid="enrollment-token"]').textContent).toBe('enr-test')

    await press('[data-testid="agent-editor-close"]')
    expect(at('[data-testid="enrollment-token"]')).toBeNull()
    expect(at<HTMLInputElement>('#provider-name').value).toBe('Typed name')
    expect(at<HTMLSelectElement>('#provider-agent').value).toBe('a')
    expect(at('#provider-agent').textContent).toContain('Office')
  })

  it.each([
    ['keeps the pick while the list still has it', false, 'a'],
    ['drops a pick the new list no longer has', true, ''],
  ])('on a new AI %s', async (_title, pickedIsGone, expected) => {
    const agents = serveRegistration()
    await mountApp(AiProviderEditDialog, { props: { open: true, provider: null }, route: '/' })
    await settle()
    await enter('#provider-exec', 'remote_cli', 'change')
    await enter('#provider-name', 'Typed name')
    await enter('#provider-agent', 'a', 'change')
    await registerOffice()
    if (pickedIsGone) agents.shift()

    await press('[data-testid="agent-editor-close"]')
    expect(at<HTMLInputElement>('#provider-name').value).toBe('Typed name')
    expect(at('#provider-agent').textContent).toContain('Office')
    expect(at<HTMLSelectElement>('#provider-agent').value).toBe(expected)
  })

  it('on a new AI keeps the pick showing when the list cannot be read again', async () => {
    serveRegistration()
    await mountApp(AiProviderEditDialog, { props: { open: true, provider: null }, route: '/' })
    await settle()
    await enter('#provider-exec', 'remote_cli', 'change')
    await enter('#provider-agent', 'a', 'change')
    await registerOffice()
    apiFake.on('GET /api/v1/me/agents', serverError())

    await press('[data-testid="agent-editor-close"]')
    expect(at<HTMLSelectElement>('#provider-agent').value).toBe('a')
    expect(document.body.textContent).toContain('에이전트 목록을 불러오지 못했습니다.')
  })
})
