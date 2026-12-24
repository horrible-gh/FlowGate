// Tool installation replies: the rows the server sends for every tool, install jobs, logins, and the routes that serve them.
import { apiFake } from '@testkit/network/apiFake'

export const TOOLS_READ = 'GET /api/v1/system/tools'
export const TOOLS_INSTALL = 'POST /api/v1/system/tools/installs'
export const TOOLS_JOB = 'GET /api/v1/system/tools/installs/:id'
export const TOOLS_CANCEL = 'DELETE /api/v1/system/tools/installs/:id'
export const TOOLS_REMOVE = 'DELETE /api/v1/system/tools/:tool'
export const LOGIN_START = 'POST /api/v1/system/tools/logins'
export const LOGIN_READ = 'GET /api/v1/system/tools/logins/:id'
export const LOGIN_CODE = 'POST /api/v1/system/tools/logins/:id/code'
export const LOGIN_CANCEL = 'DELETE /api/v1/system/tools/logins/:id'
export const PROVIDER_TEST = 'POST /api/v1/system/ai-settings/test-provider'

type Fields = Record<string, unknown>

const NAMES = ['git', 'node', 'claude', 'codex', 'gemini', 'excel', 'libreoffice', 'browser'] as const
const AI_TOOLS: readonly string[] = ['claude', 'codex', 'gemini']

export const MISSING = { state: 'missing', can_install: true }
export const installed = (tool: string, extra: Fields = {}): Fields => ({
  state: 'installed', managed: true, version: '2.1.0', path: `/data/tools/${tool}/bin/${tool}`, can_install: true, can_remove: true, ...extra,
})
export const onSystem = (tool: string, extra: Fields = {}): Fields => ({ state: 'system', version: '2.47.3', path: `/usr/bin/${tool}`, ...extra })

/** A tool that cannot be installed from the screen, and what the server says about it. */
export const guided = (reason: string, guide: Fields = {}, extra: Fields = {}): Fields => ({
  state: 'missing', can_install: false, guide: { reason, command: null, url: null, server: 'Alpine Linux', ...guide }, ...extra,
})

const provider = (kind: string) => ({ id: `aip_${kind}`, name: kind, kind, exec_type: 'cli', cli_command: `${kind} -p` })

/** An installed AI CLI with its provider. */
export const installedCli = (tool: string, extra: Fields = {}): Fields =>
  installed(tool, { provider: provider(tool), ...extra })

function rowWire(tool: string, extra: Fields = {}): Fields {
  return {
    tool, state: 'missing', version: null, path: null, managed: false, can_install: true,
    can_remove: false, update_version: null, skipped: false, error: null, guide: null,
    ...(AI_TOOLS.includes(tool) ? { provider: null } : {}), ...extra,
  }
}

/** The whole answer; `rows` holds the fields that differ per tool. */
export function toolsWire(rows: Partial<Record<(typeof NAMES)[number], Fields>> = {}, extra: Fields = {}): Fields {
  return {
    ok: true, data_dir: '/data', tools_dir: '/data/tools', in_container: false, install: null, startup_errors: [],
    tools: NAMES.map((tool) => rowWire(tool, rows[tool])), ...extra,
  }
}

export function itemWire(tool: string, extra: Fields = {}): Fields {
  return { tool, stage: 'waiting', state: 'waiting', received: null, total: null, error: null, log_tail: [], ...extra }
}

export function jobWire(items: Fields[], extra: Fields = {}): Fields {
  return { ok: true, id: 'job-one', state: 'running', cancellable: true, items, ...extra }
}

/** One login as the server answers it; its id tells the logins of a test apart. */
export function loginWire(tool: 'claude' | 'codex' | 'gemini', state: string, extra: Fields = {}): Fields {
  const shown = state === 'starting' ? { url: null, user_code: null }
    : { url: `https://login.example/${tool}`, user_code: tool === 'codex' ? 'ABCD-12345' : null }
  return { ok: true, id: `${tool}-login`, tool, state, error: null, detail: null, ...shown, ...extra }
}

export const serveTools = (...answers: Fields[]) => apiFake.on(TOOLS_READ, ...answers.map((answer) => apiFake.ok(answer)))
