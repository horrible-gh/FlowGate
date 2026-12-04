import { extractApiErrorMessage } from '@shared/api'

export const projectGitPath = (projectId: string) => `/api/v1/projects/${encodeURIComponent(projectId)}/git`
export const groupGitPath = (projectId: string, groupId: string) =>
  `${projectGitPath(projectId)}/groups/${encodeURIComponent(groupId)}`

export const toSlashes = (path: string) => path.replace(/\\/g, '/')

// A branch name the server reported, trimmed; blank/missing is "unknown" (null). There is
// deliberately no default branch here — callers must treat null as unresolved.
export function branchOrNull(value: string | null | undefined): string | null {
  const trimmed = typeof value === 'string' ? value.trim() : ''
  return trimmed || null
}

export const countOrNull = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

// Keeps the transport error on the thrown one, so a consumer that has to tell a 403/404 or
// a network failure apart (the Designer Git part, 0033-D §4.5) can read the server code.
export function loadError(error: unknown, fallback: string): Error {
  const wrapped = new Error(extractApiErrorMessage(error, fallback)) as Error & { cause?: unknown }
  wrapped.cause = error
  return wrapped
}
