// Readers of the attachment requests the client sent, as the specs of the window and its host compare them.
import { apiFake } from '@testkit/network/apiFake'

const flowAndKey = (path: string) => {
  const parts = path.split('/')
  return { flow: decodeURIComponent(parts[4] ?? ''), key: decodeURIComponent(parts[6] ?? '') }
}

/** The delete requests sent so far: the Flow, the file key and the hash sent with it. */
export const deleteRequests = () => apiFake.requests
  .filter((request) => request.method === 'DELETE')
  .map((request) => ({ ...flowAndKey(request.path), hash: request.query.expected_sha256 }))

/** The upload requests sent so far: the Flow and the form fields (`file`, `conflict`, and `key` / `expected_sha256` for an overwrite). */
export const uploadRequests = () => apiFake.requests
  .filter((request) => request.method === 'POST' && request.path.endsWith('/attachments'))
  .map((request) => ({ flow: flowAndKey(request.path).flow, form: request.body as Record<string, unknown> }))

/** The ZIP requests sent so far: the Flow and the keys asked for. */
export const zipRequests = () => apiFake.requests
  .filter((request) => request.method === 'POST' && request.path.endsWith('/attachments-zip'))
  .map((request) => ({ flow: flowAndKey(request.path).flow, keys: (request.body as { keys: string[] }).keys }))

/** The single-file downloads sent so far: the Flow and the file key. */
export const downloadRequests = () => apiFake.requests
  .filter((request) => request.method === 'GET' && /^\/api\/v1\/flows\/[^/]+\/attachments\/[^/]+$/.test(request.path))
  .map((request) => flowAndKey(request.path))
