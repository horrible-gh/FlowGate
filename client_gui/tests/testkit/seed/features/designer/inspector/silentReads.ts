// Answers "not found" to every read of the API that a spec has not set up, so an Inspector part that reads on its own stays quiet.
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'

/** Register the quiet answers first; a route registered later for one path wins over them. */
export function answerReadsNotFound(): RouteHandle[] {
  return [apiFake.on('GET /api/v1/*', notFound()), apiFake.on('GET /api/v2/*', notFound())]
}
