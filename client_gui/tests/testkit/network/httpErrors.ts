import type { Reply } from '@testkit/network/apiFake'

// Named server error replies for `apiFake.on(...)`.

/** An error status with a body. The default body is `{ detail: <status text> }`. */
export function httpError(status: number, body?: unknown): Reply {
  return { kind: 'response', status, data: body ?? { detail: `HTTP ${status}` } }
}

export const unauthorized = (detail = 'Token has expired'): Reply => httpError(401, { detail })
export const forbidden = (detail = 'Not allowed'): Reply => httpError(403, { detail })
export const notFound = (detail = 'Not found'): Reply => httpError(404, { detail })
export const conflict = (detail = 'Conflict'): Reply => httpError(409, { detail })
export const unprocessable = (detail = 'Unprocessable'): Reply => httpError(422, { detail })
export const serverError = (detail = 'Internal error'): Reply => httpError(500, { detail })
export const badGateway = (detail = 'Bad gateway'): Reply => httpError(502, { detail })
export const serviceUnavailable = (detail = 'Service unavailable'): Reply => httpError(503, { detail })
export const gatewayTimeout = (detail = 'Gateway timeout'): Reply => httpError(504, { detail })

/** No answer at all: the connection dropped (axios reports `ERR_NETWORK`). */
export const networkError = (): Reply => ({ kind: 'networkError' })
