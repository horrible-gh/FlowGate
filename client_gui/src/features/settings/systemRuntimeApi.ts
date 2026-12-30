// System › AI run, Connection and logs, Server start settings: the three screens that
// replace editing the server's environment by hand.
//
// - /system/runtime-settings: values that apply the moment they are saved.
// - /system/startup-settings: values written to the system environment, applied by a restart.
// A refused value answers 422 {"detail": {code, key, reason, params}}; `reason` is the message key.

import { downloadBlobRequest, getRequest, patchRequest, postRequest } from '@shared/api'
import { normalizeApiError } from '@shared/apiErrors'
import { saveBlob } from './format'

const API = '/api/v1/system'

export type RuntimeValue = number | boolean | string

/** A group of the Self-check deny list; `locked` = none of its names can be unblocked. */
export interface DenyGroup {
  id: string
  locked: boolean
  names: string[]
}

/** Names refused by a chat in execute mode only; they are not on the deny list and cannot be unblocked. */
export interface ExecuteGroup {
  id: string
  names: string[]
}

/** How execute mode treats a listed name: refused although unblocked, git reads only, runs although blocked. */
export type ExecuteMark = 'always_blocked' | 'read_only' | 'always_runs'

export interface RuntimeItem {
  key: string
  /** `names` = program names as "a,b,c" (selfcheck_unblocked); `choice` = one of fixed words; `url` = an http(s) address or ''. */
  kind: 'int' | 'bool' | 'origin' | 'names' | 'choice' | 'url'
  value: RuntimeValue
  default: RuntimeValue
  min: number | null
  max: number | null
  /** selfcheck_unblocked only: the whole deny list, and the names that fetch and run a package once unblocked. */
  groups?: DenyGroup[]
  fetch_and_run?: string[]
  /** selfcheck_unblocked only: what a chat in execute mode does beside that list. */
  execute_groups?: ExecuteGroup[]
  execute_marks?: Record<string, ExecuteMark>
}

export interface StartupItem {
  key: string
  kind: string
  /** In force in the running server. */
  applied: string
  /** What the input shows: the value saved for the next start, else `applied`. */
  value: string
  pending: boolean
  /** What applies when nothing is set (the ↺ target); null = the line has no reset. */
  default: string | null
}

export interface StartupKey {
  key: string
  set: boolean
  pending: boolean
}

export interface StartupView {
  items: StartupItem[]
  keys: StartupKey[]
  pending_count: number
  restart_supported: boolean
  interrupted: { ai_runs: number | null; self_checks: number | null }
  agent_count: number | null
}

/** A save the server refused. `reason` names the rule; null = not a value problem (network, 5xx). */
export class SettingSaveError extends Error {
  constructor(
    readonly reason: string | null,
    readonly key: string | null,
    readonly params: Readonly<Record<string, unknown>>,
    readonly status: number | null,
  ) {
    super(reason ?? 'save_failed')
    this.name = 'SettingSaveError'
  }
}

function refused(error: unknown): SettingSaveError {
  const { source, params, status } = normalizeApiError(error)
  const reason = typeof source.reason === 'string' ? source.reason : null
  const key = typeof source.key === 'string' ? source.key : null
  return new SettingSaveError(reason, key, params, status)
}

async function send<T>(request: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await request()).data
  } catch (error) {
    throw refused(error)
  }
}

export const getRuntimeSettings = async () =>
  (await send(() => getRequest<{ items: RuntimeItem[] }>(`${API}/runtime-settings`))).items

export const saveRuntimeSettings = async (updates: Record<string, RuntimeValue | null>) =>
  (await send(() => patchRequest<{ items: RuntimeItem[] }>(`${API}/runtime-settings`, { updates }))).items

export interface HelpDownload {
  /** 'building' = the server is making it right now; 'not_built' = this server has no built help to give. */
  result: 'saved' | 'building' | 'not_built' | 'failed'
  /** 'not_built' only: what the server's build stopped at, '' when unknown. */
  reason: string
}

/** Saves the built help site as a file. */
export async function downloadHelpFile(filename: string): Promise<HelpDownload> {
  try {
    saveBlob(filename, (await downloadBlobRequest(`${API}/help/download`)).data)
    return { result: 'saved', reason: '' }
  } catch (error) {
    const { status } = normalizeApiError(error)
    if (status !== 404) return { result: 'failed', reason: '' }
    const { code, source } = normalizeApiError(await refusalInFile(error))
    if (code === 'help_building') return { result: 'building', reason: '' }
    return { result: 'not_built', reason: typeof source.reason === 'string' ? source.reason : '' }
  }
}

/** A refused download comes as a file too: its body, read as the JSON it holds. */
async function refusalInFile(error: unknown): Promise<unknown> {
  const data = (error as { response?: { data?: unknown } }).response?.data
  if (!(data instanceof Blob)) return error
  try {
    return JSON.parse(await data.text())
  } catch {
    return {}
  }
}

export const getStartupSettings = () => send(() => getRequest<StartupView>(`${API}/startup-settings`))

export const saveStartupSettings = (updates: Record<string, string | boolean>) =>
  send(() => patchRequest<StartupView>(`${API}/startup-settings`, { updates }))

/** `value` null = the server generates the key. The key is never sent back. */
export const replaceStartupKey = (key: string, value: string | null) =>
  send(() => postRequest<StartupView>(`${API}/startup-settings/keys/${encodeURIComponent(key)}`, { value }))

export const restartServer = () => send(() => postRequest<{ restarting: boolean }>(`${API}/restart`, {}))

/** True once the server answers again (used to wait out a restart). */
export async function serverAnswers(): Promise<boolean> {
  try {
    await getRequest(`${API}/startup-settings`)
    return true
  } catch (error) {
    // 401/403 also mean "it is up"; only a missing answer or a gateway error means "not yet".
    const { status, network } = normalizeApiError(error)
    return !network && status !== null && status < 500
  }
}

// ── System › Command execution: command execution limits ─────────────────────────
// GET/PATCH /system/command-limits answer the same body (each value is a RuntimeItem); the status
// is read on its own and only for display (running / waiting / 7-day peak, the budget held now).

export type CommandLine = 'selfcheck' | 'ai' | 'card'

/** Can a RAM ceiling be put on a command here; `reason` names why not (cgroup_not_delegated, …). */
export interface RamLimitState {
  enforced: boolean
  mechanism: 'cgroup_v2' | 'job_object' | null
  reason: string | null
}

export interface CommandLineLimits {
  line: CommandLine
  cpu: RuntimeItem
  /** MiB */
  ram_mb: RuntimeItem
  /** 0 = not allowed, 1 = one at a time */
  concurrency: RuntimeItem
}

export interface CommandLimitsView {
  lines: CommandLineLimits[]
  /** `value` is the saved budget (0 = automatic); `effective_mb` is what applies. Both
   *  `effective_mb` (automatic, nothing saved) and `auto_mb` are null when the server cannot read
   *  its RAM: then no budget applies and commands never wait for one. */
  budget: RuntimeItem & { effective_mb: number | null; source: 'auto' | 'saved'; auto_mb: number | null }
  wait_sec: RuntimeItem
  selfcheck: { serial_reserve: RuntimeItem; queue_wait_sec: RuntimeItem; unblocked: RuntimeItem }
  ram_limit: RamLimitState
  processors: number
}

export interface CommandLineStatus {
  line: CommandLine
  cpu: number
  ram_mb: number
  concurrency: number
  running: number
  waiting: number
  /** MiB, null = nothing recorded in the last 7 days */
  peak_7d_mb: number | null
  /** the waiting and running requests of this line, oldest first */
  queue?: CommandQueue
}

/** One request in the execution queue. `summary` is null for a command that took its slot directly. */
export interface CommandQueueItem {
  request_id: string
  line: CommandLine
  summary: string | null
  status: 'queued' | 'running'
  /** ISO time */
  enqueued_at: string | null
  started_at: string | null
}

export interface CommandQueue {
  waiting: CommandQueueItem[]
  running: CommandQueueItem[]
}

export interface CommandLimitsStatus {
  ram_limit: RamLimitState
  budget: {
    /** null = unknown (RAM unreadable, nothing saved): no budget wait */
    value_mb: number | null
    source: 'auto' | 'saved'
    auto_mb: number | null
    /** held by the commands running now, every instance of the server */
    reserved_mb: number
    /** Σ RAM × concurrency */
    limit_total_mb: number
    /** false = the budget is not used (no RAM ceiling here) */
    applied: boolean
    physical_mb: number | null
  }
  lines: CommandLineStatus[]
  processors: number
}

export const getCommandLimits = () => send(() => getRequest<CommandLimitsView>(`${API}/command-limits`))

export const saveCommandLimits = (updates: Record<string, RuntimeValue | null>) =>
  send(() => patchRequest<CommandLimitsView>(`${API}/command-limits`, { updates }))

export const getCommandLimitsStatus = () => send(() => getRequest<CommandLimitsStatus>(`${API}/command-limits/status`))

/** [강제종료] on one row of the queue table: the server ends that request now, whatever holds it. */
export const forceEndCommand = (line: CommandLine, requestId: string) =>
  send(() => postRequest<{ ended: boolean }>(
    `${API}/command-limits/queue/${encodeURIComponent(line)}/${encodeURIComponent(requestId)}/force-end`, {}))
