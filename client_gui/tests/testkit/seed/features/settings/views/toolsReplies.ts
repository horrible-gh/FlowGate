// Tool installation replies: the rows the server sends for every tool, install jobs, and the routes that serve them.
import { apiFake } from '@testkit/network/apiFake'

export const TOOLS_READ = 'GET /api/v1/system/tools'
export const TOOLS_INSTALL = 'POST /api/v1/system/tools/installs'
export const TOOLS_JOB = 'GET /api/v1/system/tools/installs/:id'
export const TOOLS_CANCEL = 'DELETE /api/v1/system/tools/installs/:id'
export const TOOLS_REMOVE = 'DELETE /api/v1/system/tools/:tool'
export const PROVIDER_TEST = 'POST /api/v1/system/ai-settings/test-provider'

type Fields = Record<string, unknown>

const NAMES = ['git', 'node', 'claude', 'codex', 'gemini'] as const

export const MISSING = { state: 'missing', can_install: true }
export const installed = (tool: string, extra: Fields = {}): Fields => ({
  state: 'installed', managed: true, version: '2.1.0', path: `/data/tools/${tool}/bin/${tool}`, can_install: true, can_remove: true, ...extra,
})
export const onSystem = (tool: string, extra: Fields = {}): Fields => ({ state: 'system', version: '2.47.3', path: `/usr/bin/${tool}`, ...extra })

const provider = (kind: string) => ({ id: `aip_${kind}`, name: kind, kind, exec_type: 'cli', cli_command: `${kind} -p` })

/** An installed AI CLI with its provider and login command. */
export const installedCli = (tool: string, extra: Fields = {}): Fields =>
  installed(tool, { provider: provider(tool), login_command: `/data/tools/${tool}/bin/${tool} login`, ...extra })

function rowWire(tool: string, extra: Fields = {}): Fields {
  return {
    tool, state: tool === 'gemini' ? 'manual' : 'missing', version: null, path: null, managed: false, can_install: tool !== 'gemini',
    can_remove: false, update_version: null, skipped: false, error: null, manual_command: null, login_command: null,
    ...(tool === 'claude' || tool === 'codex' ? { provider: null } : {}), ...extra,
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

export const serveTools = (...answers: Fields[]) => apiFake.on(TOOLS_READ, ...answers.map((answer) => apiFake.ok(answer)))
