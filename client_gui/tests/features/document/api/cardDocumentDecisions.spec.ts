import { describe, expect, it } from 'vitest'
import { cardDocumentDecisionsRead, cardDocumentDecisionWrite } from '@/features/document/api/cardDocumentDecisions'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// The Graph decision routes: encoded flow and node identities, and the opaque compare-and-set context preserved verbatim.

it('uses the Graph decision routes with encoded identities and preserves the opaque CAS context', async () => {
  const current = {
    flow_id: 'f/1',
    node_key: 'gn a',
    context: { run_id: null, documents: { report: { body_event_id: 17 } } },
    decision_version: 2,
    documents: {},
    capabilities: {},
  }
  const read = apiFake.on('GET /api/v1/flows/:flow/nodes/:node/documents/decisions', apiFake.ok(current))
  expect(await cardDocumentDecisionsRead('f/1', 'gn a')).toEqual(current)
  expect(read.requests[0]!.path).toBe('/api/v1/flows/f%2F1/nodes/gn%20a/documents/decisions')

  const request = {
    action: 'approve' as const,
    doc_id: 'doc',
    expected_revision: 3,
    expected_decision_version: 2,
    expected_context: current.context,
    request_key: 'row:1',
  }
  const write = apiFake.on('POST /api/v1/flows/:flow/nodes/:node/documents/:slot/decision', apiFake.ok({ ...current, decision_version: 3 }))
  expect((await cardDocumentDecisionWrite('f/1', 'gn a', 'report', request)).decision_version).toBe(3)
  expect(write.requests[0]!.path).toBe('/api/v1/flows/f%2F1/nodes/gn%20a/documents/report/decision')
  expect(write.requests[0]!.body).toEqual(request)
  expect(write.requests[0]!.body).not.toHaveProperty('actor_id')
})

it('throws server failures without manufacturing a successful decision', async () => {
  apiFake.on('POST /api/v1/flows/:flow/nodes/:node/documents/:slot/decision', httpError(409, { error: { code: 'document_decision_context_changed' } }))
  await expect(
    cardDocumentDecisionWrite('f', 'n', 'report', {
      action: 'reject',
      doc_id: 'd',
      expected_revision: 1,
      expected_decision_version: 2,
      expected_context: {},
      request_key: 'key',
    }),
  ).rejects.toMatchObject({ response: { status: 409, data: { error: { code: 'document_decision_context_changed' } } } })
})
