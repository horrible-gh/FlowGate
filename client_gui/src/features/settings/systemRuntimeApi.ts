// System › AI run, Connection and logs, Server start settings (F113): the three screens that
// replace editing the server's environment by hand.
//
// - /system/runtime-settings: values that apply the moment they are saved.
// - /system/startup-settings: values written to the system environment, applied by a restart.
// A refused value answers 422 {"detail": {code, key, reason, params}}; `reason` is the message key.

import { getRequest, patchRequest, postRequest } from '@shared/api'
import { normalizeApiError } from '@shared/apiErrors'

const API = '/api/v1/system'

export type RuntimeValue = number | boolean | string

/** A group of the Self-check deny list; `locked` = none of its names can be unblocked. */
export interface DenyGroup {
  id: string
  locked: boolean
  names: string[]
}

export interface RuntimeItem {
  key: string
  /** `names` = program names as "a,b,c" (selfcheck_unblocked). */
  kind: 'int' | 'bool' | 'origin' | 'names'
  value: RuntimeValue
  default: RuntimeValue
  min: number | null
  max: number | null
  /** selfcheck_unblocked only: the whole deny list, and the names that fetch and run a package once unblocked. */
  groups?: DenyGroup[]
  fetch_and_run?: string[]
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
