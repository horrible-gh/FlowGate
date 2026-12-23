// The terminal server contract shared with the "Terminal server" card (Server·Shared screen conventions). The screen never puts
// the login token in a URL: POST /sessions returns a one-time ticket and only that goes into the WebSocket address.
import { deleteRequest, getBaseUrl, getRequest, postRequest } from '@shared/api'
import { normalizeApiError } from '@shared/apiErrors'
import type { EndReason } from './protocol'

// the terminal has no on/off setting — administrators can always open it. The server still sends
// `enabled: true` for older screens; nothing here reads it.
export type TerminalDenyReason = 'not_admin'
export interface TerminalStatus {
  enabled?: boolean
  allowed: boolean
  reason: TerminalDenyReason | null
  max_sessions: number
  active_sessions: number
  flow_session_id: string | null
}
export interface TerminalSession {
  session_id: string
  cwd: string
  ticket: string
  ticket_expires_in: number
  /** true: the Flow's running shell; false: a new one. */
  resumed: boolean
}
/** What POST /sessions takes about the screen that asks. */
export interface TerminalSessionRequest {
  /** One browser tab (clientId.ts). */
  clientId: string
  /** false = leave the shell where it is when another screen is connected to it. */
  takeOver: boolean
  /** Sent only to reattach: this shell or none (the server never starts a new one for it). */
  sessionId?: string
}
/** One live shell of the person who asks. */
export interface TerminalSessionSummary {
  session_id: string
  flow_id: string
  flow_name: string
  busy: boolean
  attached: boolean
  /** ISO 8601 UTC of the last input or output. */
  last_used_at: string
}
export interface TerminalSessionList {
  max_sessions: number
  sessions: TerminalSessionSummary[]
}

const BASE = '/api/v1/terminal'

export async function readTerminalStatus(flowId: string): Promise<TerminalStatus> {
  return (await getRequest<TerminalStatus>(`${BASE}/status`, { flow_id: flowId })).data
}
export async function openTerminalSession(flowId: string, cols: number, rows: number, screen: TerminalSessionRequest): Promise<TerminalSession> {
  return (await postRequest<TerminalSession>(`${BASE}/sessions`, {
    flow_id: flowId, cols, rows, client_id: screen.clientId, take_over: screen.takeOver,
    ...(screen.sessionId ? { session_id: screen.sessionId } : {}),
  })).data
}
export async function listTerminalSessions(): Promise<TerminalSessionList> {
  return (await getRequest<TerminalSessionList>(`${BASE}/sessions`)).data
}
/** Ends the shell and everything under it. A shell that is already gone (404) counts as ended. */
export async function closeTerminalSession(sessionId: string): Promise<void> {
  try {
    await deleteRequest(`${BASE}/sessions/${encodeURIComponent(sessionId)}`)
  } catch (error) {
    if (normalizeApiError(error).status !== 404) throw error
  }
}

/** ws(s)://<api base>/api/v1/terminal/ws?ticket=… — the scheme follows the API base (https → wss). A relative base
 *  (e.g. "/flowgate") is read against the page address. */
export function terminalSocketUrl(ticket: string, base: string = getBaseUrl(), page: string = location.href): string {
  const url = new URL(`${base.replace(/\/+$/, '')}${BASE}/ws`, page)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.search = `?ticket=${encodeURIComponent(ticket)}`
  return url.toString()
}

/** Why POST /sessions was refused, by the contract's codes; anything else is `failed`. */
export type OpenFailure = 'limit' | 'in_use' | 'ended' | 'not_admin' | 'no_cwd' | 'failed'
export function openFailureOf(error: unknown): OpenFailure {
  const { code } = normalizeApiError(error)
  if (code === 'terminal_session_limit') return 'limit'
  if (code === 'terminal_session_in_use') return 'in_use'
  if (code === 'terminal_session_ended') return 'ended'
  if (code === 'terminal_not_admin') return 'not_admin'
  // no worktree and no branch checkout on the server — retrying will not help, so say so.
  if (code === 'terminal_cwd_unavailable') return 'no_cwd'
  return 'failed'
}

const END_REASONS: readonly string[] = ['reboot', 'shell_exit', 'closed', 'error']

/** `details` of a `terminal_session_ended` refusal: why the shell is over and its exit code. */
export function endedShellOf(error: unknown): { reason: EndReason; code: number | null } {
  const details = (normalizeApiError(error).source.details ?? {}) as { reason?: unknown; exit_code?: unknown }
  const known = typeof details.reason === 'string' && END_REASONS.includes(details.reason)
  return {
    reason: known ? details.reason as EndReason : 'closed',
    code: typeof details.exit_code === 'number' ? details.exit_code : null,
  }
}
