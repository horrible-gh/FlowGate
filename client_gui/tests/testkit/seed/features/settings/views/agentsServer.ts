// System agents server: the registry the way the server keeps it (credentials, one pending enrollment per agent, route errors), switches for failing or holding a call, and the screen helpers around it.
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { consoleCapture, type ConsoleCapture } from '@testkit/browser/consoleCapture'
import { httpError } from '@testkit/network/httpErrors'
import { calls, click, type as typeInto } from '@testkit/seed/features/settings/views/systemSession'
import { settle } from '@testkit/time/settle'

type Caps = { ai_cli: boolean; ai_api: boolean; storage: boolean }

export interface Rec {
  agent_id: string
  name: string
  enabled: boolean
  location: 'local' | 'remote'
  connection_mode: 'agent_pull' | null
  local_executable_path: string | null
  remote_workdir?: string | null
  maxJobs?: number
  /** Workspace cleanup policy (server default ON / 24 h). */
  cleanup?: boolean
  hours?: number
  /** A started job leased by it, or a new job only it can take. */
  activeJobs?: boolean
  configured: Caps
  reported: Caps | null
  credentialActive: boolean
  credentialHistory: boolean
  pending: { token: string; expires_at: string } | null
  fresh: boolean
  last_seen_at: string | null
  agent_version: string | null
  protocol_version: number | null
  protocol_compatibility: 'unknown' | 'compatible' | 'incompatible'
  last_rejected_protocol_version: number | null
  last_protocol_rejection_at: string | null
  os: string | null
  architecture: string | null
}

export interface AgentsServer {
  agents: Rec[]
  /** Agents created so far. */
  seq: number
  /** Enrollment tokens issued so far. */
  tokens: number
  /** Answer the list read with this status. */
  failListGet: number
  find: (id: string) => Rec | undefined
  /** Answer the next call matching `call` ("METHOD path") with this error. */
  failNext: (call: RegExp, status: number, data: unknown) => void
  /** Hold the next write, the next list read or the next call matching a pattern until `release`. */
  hold: (what: 'write' | 'list' | RegExp) => { release: () => void }
}

export const CAPS_OFF: Caps = { ai_cli: false, ai_api: false, storage: false }

export function rec(id: string, name: string, extra: Partial<Rec> = {}): Rec {
  return {
    agent_id: id, name, enabled: true, location: 'remote', connection_mode: 'agent_pull', local_executable_path: null,
    configured: { ai_cli: true, ai_api: false, storage: true }, reported: null, credentialActive: false, credentialHistory: false,
    pending: null, fresh: false, last_seen_at: null, agent_version: null, protocol_version: null, protocol_compatibility: 'unknown',
    last_rejected_protocol_version: null, last_protocol_rejection_at: null, os: null, architecture: null, ...extra,
  }
}

export const registered = (extra: Partial<Rec> = {}): Partial<Rec> => ({
  credentialActive: true, credentialHistory: true, reported: { ai_cli: true, ai_api: true, storage: false },
  last_seen_at: '2026-10-20T04:00:00Z', agent_version: '1.4.2', protocol_version: 1, protocol_compatibility: 'compatible',
  os: 'linux', architecture: 'amd64', ...extra,
})

/** The status fixtures: online, offline, incompatible, revoked, a never-registered remote and a local. */
export function fixtures(): Rec[] {
  return [
    rec('agt_a_online', 'build-online', registered({ fresh: true })),
    rec('agt_b_offline', 'build-offline', registered({ fresh: false, last_seen_at: '2026-10-19T22:00:00Z' })),
    rec('agt_c_incompat', 'build-incompatible', registered({
      fresh: true, protocol_compatibility: 'incompatible', last_rejected_protocol_version: 2, last_protocol_rejection_at: '2026-10-20T04:01:00Z',
    })),
    rec('agt_d_revoked', 'build-revoked', registered({ credentialActive: false, fresh: false })),
    rec('agt_e_new', 'fresh-remote', { configured: { ...CAPS_OFF } }),
    rec('agt_f_local', 'local-runner', { location: 'local', connection_mode: null, local_executable_path: '/opt/flowgate-agent', configured: { ai_cli: true, ai_api: false, storage: false } }),
  ]
}

const CAP_KEYS = ['ai_cli', 'ai_api', 'storage']
const LIST = 'GET /api/v1/system/agents'

const agentError = (status: number, code: string, message: string, details: Record<string, unknown> = {}): Reply =>
  httpError(status, { ok: false, error: { code, message, details } })
const invalid = (field: string, reason: string): Reply => agentError(422, 'validation_failed', 'Invalid Agent field', { field, reason })

const detail = (r: Rec) => ({
  agent_id: r.agent_id,
  name: r.name,
  enabled: r.enabled,
  location: r.location,
  connection_mode: r.connection_mode,
  local_executable_path: r.local_executable_path,
  remote_workdir: r.remote_workdir ?? null,
  max_concurrent_jobs: r.maxJobs ?? 4, running_jobs: 0, queued_jobs: 0,
  workspace_cleanup_enabled: r.cleanup ?? true,
  workspace_cleanup_retention_hours: r.hours ?? 24,
  configured_capabilities: { ...r.configured },
  reported_capabilities: r.reported ? { ...r.reported } : { ai_cli: null, ai_api: null, storage: null },
  effective_capabilities: {
    ai_cli: r.configured.ai_cli && r.reported?.ai_cli === true,
    ai_api: r.configured.ai_api && r.reported?.ai_api === true,
    storage: r.configured.storage && r.reported?.storage === true,
  },
  registration_status: r.credentialActive ? 'registered' : r.credentialHistory ? 'revoked' : 'unregistered',
  credential_status: r.credentialActive ? 'active' : r.credentialHistory ? 'revoked' : 'none',
  has_registration_history: r.credentialHistory,
  enrollment_status: r.pending ? 'pending' : 'none',
  enrollment_expires_at: r.pending?.expires_at ?? null,
  online_status: r.location === 'local' ? 'not_applicable'
    : r.enabled && r.credentialActive && r.protocol_compatibility === 'compatible' && r.fresh ? 'online' : 'offline',
  last_seen_at: r.last_seen_at,
  agent_version: r.agent_version,
  protocol_version: r.protocol_version,
  protocol_compatibility: r.protocol_compatibility,
  last_rejected_protocol_version: r.last_rejected_protocol_version,
  last_protocol_rejection_at: r.last_protocol_rejection_at,
  os: r.os,
  architecture: r.architecture,
})

interface Taken {
  hold: Hold
  compute?: () => Reply
}

export function serveAgents(): AgentsServer {
  let failure: { call: RegExp; status: number; data: unknown } | null = null
  const armed: { what: 'write' | 'list' | RegExp; taken: Taken | null }[] = []
  const server: AgentsServer = {
    agents: fixtures(),
    seq: 0,
    tokens: 0,
    failListGet: 0,
    find: (id) => server.agents.find((a) => a.agent_id === id),
    failNext: (call, status, data) => { failure = { call, status, data } },
    hold: (what) => {
      const slot = { what, taken: null as Taken | null }
      armed.push(slot)
      return { release: () => slot.taken!.hold.release(slot.taken!.compute!()) }
    },
  }

  const missing = (): Reply => agentError(404, 'agent_not_found', 'Agent not found')

  /** class Empty(Strict): a body is required and it carries nothing. */
  const emptyBody = (body: unknown): Reply | null => {
    if (body === undefined || body === null) return invalid('body', 'missing')
    if (typeof body !== 'object' || Object.keys(body).length) return invalid('body', 'extra_forbidden')
    return null
  }

  function create(body: Record<string, unknown>): Reply {
    const fields = ['name', 'remote_workdir', 'workspace_cleanup_enabled', 'workspace_cleanup_retention_hours', 'max_concurrent_jobs']
    const extra = Object.keys(body).filter((k) => !fields.includes(k))
    if (extra.length) return invalid(extra[0], 'extra_forbidden')
    const name = String(body.name)
    if (!name.trim() || name.length > 100) return invalid('name', 'invalid')
    server.seq += 1
    const r = rec(`agt_new${server.seq}`, name.trim(), {
      remote_workdir: body.remote_workdir as string | null, cleanup: body.workspace_cleanup_enabled as boolean,
      hours: body.workspace_cleanup_retention_hours as number, maxJobs: body.max_concurrent_jobs as number,
      configured: { ai_cli: true, ai_api: true, storage: false },
    })
    server.agents.push(r)
    server.agents.sort((a, b) => a.agent_id.localeCompare(b.agent_id))
    return apiFake.ok(detail(r), 201)
  }

  function patch(id: string, body: Record<string, unknown>): Reply {
    const fields = ['name', 'enabled', 'location', 'connection_mode', 'local_executable_path', 'remote_workdir',
      'workspace_cleanup_enabled', 'workspace_cleanup_retention_hours', 'max_concurrent_jobs']
    const extra = Object.keys(body).filter((k) => !fields.includes(k))
    if (extra.length) return invalid(extra[0], 'extra_forbidden')
    if (!Object.keys(body).length) return invalid('body', 'required')
    if ('location' in body) return invalid('location', 'immutable')
    const r = server.find(id)
    if (!r) return missing()
    const mode = 'connection_mode' in body ? body.connection_mode : r.connection_mode
    const path = 'local_executable_path' in body ? body.local_executable_path : r.local_executable_path
    if ((r.location === 'remote' && (mode !== 'agent_pull' || path !== null)) || (r.location === 'local' && mode !== null)) {
      return invalid('connection_mode', 'invalid_combination')
    }
    if ('workspace_cleanup_enabled' in body && typeof body.workspace_cleanup_enabled !== 'boolean') return invalid('workspace_cleanup_enabled', 'invalid_type')
    const hours = body.workspace_cleanup_retention_hours
    if ('workspace_cleanup_retention_hours' in body && (typeof hours !== 'number' || !Number.isInteger(hours) || hours < 1 || hours > 720)) {
      return invalid('workspace_cleanup_retention_hours', 'out_of_range')
    }
    if ('max_concurrent_jobs' in body) r.maxJobs = Number(body.max_concurrent_jobs)
    if ('name' in body) r.name = String(body.name).trim()
    if ('enabled' in body) r.enabled = Boolean(body.enabled)
    r.connection_mode = mode as Rec['connection_mode']
    r.local_executable_path = path as string | null
    if ('configured_capabilities' in body) {
      const c = body.configured_capabilities as Record<string, unknown>
      if (!c || typeof c !== 'object' || Object.keys(c).sort().join() !== [...CAP_KEYS].sort().join() || !CAP_KEYS.every((k) => typeof c[k] === 'boolean')) {
        return invalid('configured_capabilities', 'invalid')
      }
      r.configured = { ai_cli: c.ai_cli as boolean, ai_api: c.ai_api as boolean, storage: c.storage as boolean }
    }
    if ('remote_workdir' in body) r.remote_workdir = String(body.remote_workdir ?? '').trim() || null
    if ('workspace_cleanup_enabled' in body) r.cleanup = body.workspace_cleanup_enabled as boolean
    if ('workspace_cleanup_retention_hours' in body) r.hours = hours as number
    return apiFake.ok(detail(r))
  }

  const idOf = (request: RecordedRequest) => decodeURIComponent(request.path.split('/')[5])

  function remove(id: string): Reply {
    const r = server.find(id)
    if (!r) return missing()
    // registration history no longer blocks deleting; jobs in progress do.
    if (r.activeJobs) return agentError(409, 'agent_has_active_jobs', 'Agent has Jobs in progress; delete it after they finish')
    server.agents = server.agents.filter((a) => a !== r)
    return apiFake.ok('', 204)
  }

  function action(request: RecordedRequest): Reply {
    const refused = emptyBody(request.body)
    if (refused) return refused
    const r = server.find(idOf(request))
    if (!r) return missing()
    if (request.path.endsWith('/enrollments')) {
      if (r.location !== 'remote' || !r.enabled) return agentError(409, 'enrollment_not_allowed', 'Enrollment requires an enabled Remote Agent')
      server.tokens += 1
      r.pending = { token: `enroll-secret-${server.tokens}-0f3a9c71d2`, expires_at: new Date(Date.now() + 600_000).toISOString() }
      return apiFake.ok({ agent_id: r.agent_id, enrollment_token: r.pending.token, expires_at: r.pending.expires_at }, 201)
    }
    if (r.credentialActive) r.credentialHistory = true
    r.credentialActive = false
    r.pending = null
    return apiFake.ok(detail(r))
  }

  /** Register a route; a held call is answered when released, from the state at that moment. */
  function serve(route: string, compute: (request: RecordedRequest) => Reply): void {
    apiFake.on(route, (request) => {
      const call = `${request.method} ${request.path}`
      const run = (): Reply => {
        if (failure?.call.test(call)) {
          const f = failure
          failure = null
          return httpError(f.status, f.data)
        }
        return compute(request)
      }
      const slot = armed.find((a) => !a.taken && (a.what === 'write' ? request.method !== 'GET' : a.what === 'list' ? call === LIST : a.what.test(call)))
      if (!slot) return run()
      const hold = apiFake.hold()
      slot.taken = { hold, compute: run }
      armed.splice(armed.indexOf(slot), 1)
      return hold.reply
    })
  }

  serve(LIST, () => server.failListGet
    ? httpError(server.failListGet, { detail: server.failListGet === 403 ? 'Forbidden' : 'boom' })
    : apiFake.ok({ agents: server.agents.map(detail) }))
  serve('POST /api/v1/system/agents', (request) => create(request.body as Record<string, unknown>))
  serve('GET /api/v1/system/agents/:id', (request) => { const r = server.find(idOf(request)); return r ? apiFake.ok(detail(r)) : missing() })
  serve('PATCH /api/v1/system/agents/:id', (request) => patch(idOf(request), request.body as Record<string, unknown>))
  serve('DELETE /api/v1/system/agents/:id', (request) => remove(idOf(request)))
  serve('POST /api/v1/system/agents/:id/enrollments', action)
  serve('POST /api/v1/system/agents/:id/credential/revoke', action)
  // The Users screen (moving away and back in the tests); its own behaviour is pinned elsewhere.
  apiFake.on('GET /api/v1/system/users', apiFake.ok({ users: [], workspaces: [], summary: { total: 0, active: 0, invited: 0, disabled: 0, admins: 0, tfa_missing: 0, tfa_enabled: 0, no_workspace: 0 } }))
  return server
}

// ---- screen helpers -------------------------------------------------------------------------------------------------

let console_: ConsoleCapture | null = null

/** Record every console call of the test, so the token can be checked against them. */
export function watchConsole(): void {
  console_ = consoleCapture(['log', 'info', 'warn', 'error', 'debug'])
}

export const bodiesOf = (pattern: RegExp): unknown[] =>
  apiFake.requests.filter((r) => pattern.test(`${r.method} ${r.path}`)).map((r) => r.body)

export const toastText = (w: VueWrapper | DOMWrapper<Element>): string => w.findAll('.ui-toast-host').map((t) => t.text()).join(' ')
export const editName = (w: VueWrapper): string => (w.get('[data-testid="edit-name"]').element as HTMLInputElement).value
export const fieldValue = (w: VueWrapper, selector: string): string => (w.get(selector).element as HTMLInputElement).value

export const pick = (w: VueWrapper, id: string) => click(w, `[data-edit-agent="${id}"]`)
export const deleteRow = (w: VueWrapper, id = 'agt_e_new') => click(w, `[data-delete-agent="${id}"]`)

/** Register a new remote agent by name; the enrollment follows. */
export async function createAgent(w: VueWrapper, name = 'new-machine'): Promise<void> {
  await click(w, '[data-testid="agent-new"]')
  await typeInto(w, '[data-testid="agent-name"]', name)
  await click(w, '[data-testid="agent-create-submit"]')
}

/** The window regains focus: the screen reads the list again. */
export async function focusWindow(): Promise<void> {
  window.dispatchEvent(new Event('focus'))
  await settle(3)
}

/** The token may exist in exactly one place: the one-time box, never storage / URL / log / toast. */
export function expectTokenOnlyInBox(w: VueWrapper | DOMWrapper<Element>, token: string, shown: boolean): void {
  const html = w.html()
  expect(html.split(token).length - 1).toBe(shown ? 1 : 0)
  if (shown) expect(w.get('[data-testid="enrollment-token"]').text()).toBe(token)
  expect(toastText(w)).not.toContain(token)
  expect(window.location.href).not.toContain(token)
  for (const store of [window.sessionStorage, window.localStorage]) {
    for (let i = 0; i < store.length; i += 1) expect(store.getItem(store.key(i)!) ?? '').not.toContain(token)
  }
  for (const entry of console_?.entries ?? []) expect(JSON.stringify(entry.args)).not.toContain(token)
}

/** Only the /system/agents management family is used, never the agent runtime, and no PATCH carries location or connection mode. */
export function expectAgentFamilyOnly(): void {
  for (const call of calls().filter((r) => r !== 'GET /api/v1/system/users')) {
    expect(call).toMatch(/^(GET|POST|PATCH|DELETE) \/api\/v1\/system\/agents(\/[^/]+(\/enrollments|\/credential\/revoke)?)?$/)
  }
  expect(calls().some((r) => r.includes('/api/v1/agent/'))).toBe(false)
  for (const body of bodiesOf(/^PATCH /)) {
    expect(Object.keys(body as object)).not.toContain('location')
    expect(Object.keys(body as object)).not.toContain('connection_mode')
  }
  for (const body of bodiesOf(/\/(enrollments|credential\/revoke)$/)) expect(body).toEqual({})
}
