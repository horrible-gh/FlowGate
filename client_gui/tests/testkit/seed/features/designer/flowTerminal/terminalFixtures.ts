// Terminal server routes, answers and lookups shared by the flow terminal specs.
import type { VueWrapper } from '@vue/test-utils'
import type { FakeWebSocket } from '@testkit/browser/webSocketFake'
import { httpError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { grantSystemAdmin, grantSystemNothing } from '@testkit/seed/shared/permissions/capabilities'
import type { TerminalSession, TerminalStatus } from '@/features/designer/flowTerminal/api'

export const STATUS_ROUTE = 'GET /api/v1/terminal/status'
export const SESSIONS_ROUTE = 'POST /api/v1/terminal/sessions'
export const CLOSE_ROUTE = 'DELETE /api/v1/terminal/sessions/:id'

export const status = (over: Partial<TerminalStatus> = {}): TerminalStatus => ({
  enabled: true, allowed: true, reason: null, max_sessions: 3, active_sessions: 0, flow_session_id: null, ...over,
})
export const NOT_ADMIN = status({ allowed: false, reason: 'not_admin' })
export const session = (id = 's1'): TerminalSession => ({
  session_id: id, cwd: 'C:/work/p/0001', ticket: `t-${id}`, ticket_expires_in: 30,
})

/** A refusal of the server: a 409 whose `detail.code` is one of the contract codes. */
export const refusal = (code: string) => httpError(409, { detail: { code } })

/** Signs the person in and gives the shared capability store the answer the server would send. */
export function signInAs(admin: boolean): void {
  signedIn({ admin })
  if (admin) grantSystemAdmin()
  else grantSystemNothing()
}

export const standinOf = (w: VueWrapper, flowId: string) =>
  w.find(`[data-test="terminal-standin"][data-flow-id="${flowId}"]`)
export const standinsOf = (w: VueWrapper) => w.findAll('[data-test="terminal-standin"]')

/** The frames the screen sent over its socket, parsed. */
export const framesOf = (socket: FakeWebSocket): Record<string, unknown>[] =>
  socket.sent.map((raw) => JSON.parse(String(raw)) as Record<string, unknown>)
