// Shared pieces of the Git action adapter (api.ts): paths, the error type, the envelope call and the value readers.
import { normalizeGitError, type NormalizedGitError } from '@shared/gitErrors'
import type {
  GitAbortFailure,
  GitConfigView,
  GitProvisionView,
  GitResolverAttempt,
} from './types'

export const API = '/api/v1'
export const groupGit = (groupId: string) => `${API}/groups/${encodeURIComponent(groupId)}/git`
export const mergePath = (groupId: string, mergeId: number) =>
  `${groupGit(groupId)}/merge/${encodeURIComponent(String(mergeId))}`
export const projectGit = (projectId: string) => `${API}/projects/${encodeURIComponent(projectId)}/git`

export const toSlashes = (path: string) => path.replace(/\\/g, '/')

/** A failed Git request: the normalized server code / HTTP status (no message text). */
export class GitRequestError extends Error {
  constructor(readonly error: NormalizedGitError) {
    super(error.code ?? (error.network ? 'network' : `http_${error.status ?? 'unknown'}`))
    this.name = 'GitRequestError'
  }
}

/**
 * The normalized Git error of anything a Git call (or a features/project loader, which keeps
 * the transport error as `cause`) threw.
 */
export function gitErrorOf(error: unknown): NormalizedGitError {
  if (error instanceof GitRequestError) return error.error
  const cause = (error as { cause?: unknown } | null)?.cause
  return normalizeGitError(cause ?? error)
}

export interface Envelope {
  ok?: boolean
  error?: unknown
}

// Both failure shapes count: a 4xx/5xx and an HTTP 200 `{ ok: false, error }` (§4.5).
export async function call<T extends Envelope>(request: () => Promise<{ data: T; status?: number }>): Promise<T> {
  let response
  try {
    response = await request()
  } catch (error) {
    throw new GitRequestError(normalizeGitError(error))
  }
  const data = (response.data ?? {}) as T
  if (data.ok === false && data.error) {
    throw new GitRequestError(normalizeGitError({ response: { status: response.status ?? 200, data } }))
  }
  return data
}

export const str = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value.trim() : null)
export const strList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string' && !!v).map(toSlashes) : []

export interface RawConflicts extends Envelope {
  merge_id?: number
  branch?: string | null
  base_branch?: string | null
  target_branch?: string | null
  kind?: string | null
  tr_conflict?: Record<string, unknown> | null
  files?: Array<{ path?: string; conflict_count?: number; content?: string | null }> | null
  resolved_paths?: string[] | null
  // the last failed abort / cleanup and the files resolved along with the session's own.
  abort_failure?: Record<string, unknown> | null
  resolver_attempt?: Record<string, unknown> | null
  companion_files?: Array<{ path?: unknown; source_path?: unknown }> | null
}

/** `abort_failure` of the server: {trigger, reason (git's line), returncode, at}; null when absent or not an object. */
export function abortFailureOf(raw: unknown): GitAbortFailure | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const row = raw as Record<string, unknown>
  return { trigger: str(row.trigger), reason: str(row.reason), returncode: num(row.returncode), at: str(row.at) }
}

/** `resolver_attempt` of the server; null when absent, not an object, or of an unknown state. */
export function resolverAttemptOf(raw: unknown): GitResolverAttempt | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const row = raw as Record<string, unknown>
  if (row.state !== 'rejected' && row.state !== 'failed') return null
  const lines = Array.isArray(row.lines) ? row.lines.filter((v): v is string => typeof v === 'string' && !!v) : []
  return {
    runId: str(row.run_id), state: row.state, code: str(row.code), path: str(row.path), lines,
    lineCount: typeof row.line_count === 'number' ? row.line_count : lines.length, provider: str(row.provider),
  }
}

/** git's own reason line of a refused request (`error.details.reason`, also `error.params.reason`), or null. */
export function gitReasonOf(error: NormalizedGitError): string | null {
  const fromDetails = error.details?.reason
  if (typeof fromDetails === 'string' && fromDetails.trim()) return fromDetails.trim()
  const fromParams = error.params?.reason
  return typeof fromParams === 'string' && fromParams.trim() ? fromParams.trim() : null
}

export const strOrNull = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

export interface RawConfig {
  repo_url?: string | null
  provider?: string | null
  username?: string | null
  base_branch?: string | null
  enabled?: boolean
  has_secret?: boolean
}

export type RawConfigAnswer = Envelope & { configured?: boolean; config?: RawConfig | null }

// The masked token the server also sends is not kept.
export function toConfigView(data: RawConfigAnswer): GitConfigView {
  const raw = data.config ?? null
  return {
    configured: data.configured === true && !!raw,
    repoUrl: str(raw?.repo_url) ?? '',
    provider: str(raw?.provider) ?? 'generic',
    username: str(raw?.username),
    baseBranch: str(raw?.base_branch) ?? 'main',
    enabled: raw?.enabled === true,
    hasSecret: raw?.has_secret === true,
  }
}

export interface RawProvisionView {
  configured?: boolean
  enabled?: boolean
  base_checkout_exists?: boolean
  last_attempt?: { result?: string | null } | null
}

export const toProvisionView = (raw: RawProvisionView | null | undefined): GitProvisionView | null =>
  raw && typeof raw === 'object'
    ? {
        configured: raw.configured === true,
        enabled: raw.enabled === true,
        baseCheckoutExists: raw.base_checkout_exists === true,
        lastAttemptResult: str(raw.last_attempt?.result),
      }
    : null


export const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)
export const flag = (value: unknown): boolean => value === true
export const flagOrNull = (value: unknown): boolean | null => (typeof value === 'boolean' ? value : null)
export const num = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null)
export const int = (value: unknown): number | null => (typeof value === 'number' && Number.isInteger(value) ? value : null)
export const idOrNull = (value: unknown): string | null =>
  typeof value === 'number' && Number.isFinite(value) ? String(value) : str(value)
export const pathOrNull = (value: unknown): string | null => (typeof value === 'string' && value ? toSlashes(value) : null)
export const records = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? value.filter(isRecord) : [])
export const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(str).filter((v): v is string => v !== null) : []

export function countMap(value: unknown): Record<string, number> {
  const out: Record<string, number> = {}
  if (!isRecord(value)) return out
  for (const [key, count] of Object.entries(value)) {
    const n = num(count)
    if (n !== null) out[key] = n
  }
  return out
}
