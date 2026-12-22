// The command card (Graph node type `exec`, shown as Run): the commands a person registers on a card and the record
// of each time the server ran them. The card is for follow-up work after a task (copying or backing up files, moving
// a built executable); its result feeds no self-check, review or approval. Every call takes a person's access token
// only — an AI at work can neither register a command nor start a run.
//
//   read     GET  /api/v1/flows/{flow_id}/nodes/{node_key}/commands       -> 200 { commands, version, editable, running, last_run }
//   replace  PUT  /api/v1/flows/{flow_id}/nodes/{node_key}/commands       { commands: [command…], expected_version } -> 200 (the read)
//   runs     GET  /api/v1/flows/{flow_id}/nodes/{node_key}/command-runs   -> 200 { runs: [run…] } (newest first)
//   run now  POST /api/v1/flows/{flow_id}/nodes/{node_key}/command-runs   -> 202 { run }
//
//   command = { command, cwd, timeout_seconds, on_failure: stop | continue }
//   run     = { command_run_id, run_no, status: running | succeeded | partial | failed | interrupted, total, succeeded,
//               stopped_at, current, trigger: manual | flow, started_at, finished_at, results: [result…] }
//   result  = { index, command, cwd, timeout_seconds, on_failure, status: pending | running | succeeded | failed | timed_out |
//               skipped, exit_code, started_at, finished_at, duration_ms, output_tail, output_truncated }
//
// Refusals are the Graph envelope `{ ok: false, error: { code, message, params } }`, thrown as they are
// (cardCommandsErrorOf): 422 invalid_request (params.errors[0] { field: commands[i].command · …, reason }), 409
// commands_running / commands_changed / node_not_command_card / command_cards_unavailable, 404 node_not_found, 403.
import { normalizeApiError } from '@shared/apiErrors'
import { getRequest, postRequest, putRequest } from '@shared/api'

const API = '/api/v1'

type Raw = Record<string, unknown>

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const whole = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? Math.trunc(value) : null)
const record = (value: unknown): Raw => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : {})

/** The server's limits. */
export const cardCommandsMaxCount = 50
export const cardCommandsMaxLength = 2000
export const cardCommandsTimeoutMin = 1
export const cardCommandsTimeoutMax = 3600
export const cardCommandsTimeoutDefault = 300

export type CardCommandOnFailure = 'stop' | 'continue'

export interface CardCommand {
  readonly command: string
  /** A folder inside the Flow's work folder (`.` = the work folder itself). */
  readonly cwd: string
  readonly timeoutSeconds: number
  readonly onFailure: CardCommandOnFailure
}

/** The short form of a run: what the Canvas card and the Inspector line show. */
export interface CardCommandRunSummary {
  readonly commandRunId: string
  readonly runNo: number
  /** `running` | `succeeded` | `partial` | `failed` | `interrupted` (open key). */
  readonly status: string
  readonly total: number
  readonly succeeded: number
  /** The 1-based command the run stopped at, or null. */
  readonly stoppedAt: number | null
  /** The 1-based command running now, or null. */
  readonly current: number | null
  readonly trigger: string
  readonly startedAt: string | null
  readonly finishedAt: string | null
}

export interface CardCommandResult {
  readonly index: number
  readonly command: string
  /** The list entry as it was when the run started. */
  readonly cwd: string
  readonly timeoutSeconds: number | null
  readonly onFailure: CardCommandOnFailure
  /** `pending` | `running` | `succeeded` | `failed` | `timed_out` | `skipped` (open key). */
  readonly status: string
  readonly exitCode: number | null
  readonly startedAt: string | null
  readonly finishedAt: string | null
  readonly durationMs: number | null
  readonly outputTail: string
  /** The output was longer than the end kept in `outputTail` (false on a record made before the server told it). */
  readonly outputTruncated: boolean
}

export interface CardCommandRun extends CardCommandRunSummary {
  readonly results: readonly CardCommandResult[]
}

export interface CardCommands {
  readonly commands: readonly CardCommand[]
  readonly version: number
  /** The reader may change the list and start a run. */
  readonly editable: boolean
  readonly running: boolean
  readonly lastRun: CardCommandRunSummary | null
}

export function toCardCommand(raw: unknown): CardCommand | null {
  const row = record(raw)
  const command = text(row.command)
  if (command === null) return null
  return {
    command,
    cwd: text(row.cwd) ?? '.',
    timeoutSeconds: whole(row.timeout_seconds) ?? cardCommandsTimeoutDefault,
    onFailure: row.on_failure === 'continue' ? 'continue' : 'stop',
  }
}

export function toCardCommandRunSummary(raw: unknown): CardCommandRunSummary | null {
  const row = record(raw)
  const commandRunId = text(row.command_run_id)
  if (commandRunId === null) return null
  return {
    commandRunId,
    runNo: whole(row.run_no) ?? 0,
    status: text(row.status) ?? 'failed',
    total: whole(row.total) ?? 0,
    succeeded: whole(row.succeeded) ?? 0,
    stoppedAt: whole(row.stopped_at),
    current: whole(row.current),
    trigger: text(row.trigger) ?? 'manual',
    startedAt: text(row.started_at),
    finishedAt: text(row.finished_at),
  }
}

function toResult(raw: unknown): CardCommandResult {
  const row = record(raw)
  return {
    index: whole(row.index) ?? 0,
    command: typeof row.command === 'string' ? row.command : '',
    cwd: text(row.cwd) ?? '.',
    timeoutSeconds: whole(row.timeout_seconds),
    onFailure: row.on_failure === 'continue' ? 'continue' : 'stop',
    status: text(row.status) ?? 'pending',
    exitCode: whole(row.exit_code),
    startedAt: text(row.started_at),
    finishedAt: text(row.finished_at),
    durationMs: whole(row.duration_ms),
    outputTail: typeof row.output_tail === 'string' ? row.output_tail : '',
    outputTruncated: row.output_truncated === true,
  }
}

export function toCardCommandRun(raw: unknown): CardCommandRun | null {
  const summary = toCardCommandRunSummary(raw)
  if (!summary) return null
  const results = record(raw).results
  return { ...summary, results: Array.isArray(results) ? results.map(toResult) : [] }
}

export function toCardCommands(raw: unknown): CardCommands {
  const row = record(raw)
  return {
    commands: Array.isArray(row.commands) ? row.commands.flatMap((item) => toCardCommand(item) ?? []) : [],
    version: whole(row.version) ?? 0,
    editable: row.editable === true,
    running: row.running === true,
    lastRun: toCardCommandRunSummary(row.last_run),
  }
}

const commandsPath = (flowId: string, nodeKey: string) => `${API}/flows/${encodeURIComponent(flowId)}/nodes/${encodeURIComponent(nodeKey)}/commands`
const runsPath = (flowId: string, nodeKey: string) => `${API}/flows/${encodeURIComponent(flowId)}/nodes/${encodeURIComponent(nodeKey)}/command-runs`

/** Reads a card's command list and its last run. */
export async function cardCommandsRead(flowId: string, nodeKey: string): Promise<CardCommands> {
  const response = await getRequest<unknown>(commandsPath(flowId, nodeKey))
  return toCardCommands(response.data)
}

/** The request body of a replace, in the server's names. */
export function cardCommandsPayload(commands: readonly CardCommand[], expectedVersion: number | null): Raw {
  return {
    commands: commands.map((item) => ({
      command: item.command,
      cwd: item.cwd,
      timeout_seconds: item.timeoutSeconds,
      on_failure: item.onFailure,
    })),
    ...(expectedVersion !== null ? { expected_version: expectedVersion } : {}),
  }
}

/** Replaces a card's command list; answers the list as it is now. */
export async function cardCommandsWrite(flowId: string, nodeKey: string, commands: readonly CardCommand[], expectedVersion: number | null): Promise<CardCommands> {
  const response = await putRequest<unknown>(commandsPath(flowId, nodeKey), cardCommandsPayload(commands, expectedVersion))
  return toCardCommands(response.data)
}

/** Reads a card's runs, newest first. */
export async function cardCommandsRuns(flowId: string, nodeKey: string): Promise<CardCommandRun[]> {
  const response = await getRequest<unknown>(runsPath(flowId, nodeKey))
  const runs = record(response.data).runs
  return Array.isArray(runs) ? runs.flatMap((item) => toCardCommandRun(item) ?? []) : []
}

/** Starts a run of the card's commands; answers its record (still running). */
export async function cardCommandsRun(flowId: string, nodeKey: string): Promise<CardCommandRun> {
  const response = await postRequest<unknown>(runsPath(flowId, nodeKey), {})
  const run = toCardCommandRun(record(response.data).run)
  if (!run) throw new Error('command run answer without a run')
  return run
}

export interface CardCommandsError {
  readonly code: string | null
  readonly status: number | null
  readonly network: boolean
  readonly message: string
  /** 422: the field and the reason of the first error. */
  readonly field: string | null
  readonly reason: string | null
}

/** What a failed command card call threw: code, status, the server's message and the first 422 error. */
export function cardCommandsErrorOf(error: unknown): CardCommandsError {
  const normalized = normalizeApiError(error)
  const source = normalized.source as Raw
  const errors = Array.isArray(record(source.params).errors) ? (record(source.params).errors as unknown[]) : []
  const first = record(errors.find((entry) => entry && typeof entry === 'object'))
  return {
    code: normalized.code,
    status: normalized.status,
    network: normalized.network,
    message: typeof source.message === 'string' ? source.message.trim() : '',
    field: text(first.field),
    reason: text(first.reason),
  }
}
