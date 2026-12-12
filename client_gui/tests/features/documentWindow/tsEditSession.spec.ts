// The TS card's revisions, sent through the real transport: a draft's pinned base, the own-ACK base, 401 / 403 /
// key-reuse handling, the one unresolved request per document (shared with uploads and windows through the real
// registry), owner-only release, the original-context resend and the submitted bytes carried by an ACK.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { CardDocumentContext } from '@/features/document'
import {
  documentIoConflict,
  documentIoHasUnresolved,
  documentIoMarkUnresolved,
  documentIoUnresolvedOwner,
  resetDocumentEditRegistry,
} from '@/features/documentWindow/documentEditRegistry'
import {
  resetTsEditSessions,
  reviseTs,
  tsConfigCorrected,
  tsHasUnresolved,
  tsOwnerOf,
  tsStartNewIntent,
  type TsBase,
} from '@/features/documentWindow/tsEditSession'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'

// A failed POST starts the transport's connection probe on a timer; the fake clock keeps that timer away from the other tests.
const LOGOUT_FLAG = 'fg_logout_in_progress'
const DOC = 'doc_ts'
const FLOW = 'flow_ts'
const SLOT_PATH = `/api/v2/flows/${FLOW}/nodes/ts/slots/instruction/document`
const REVISE = `${SLOT_PATH}/revisions`
const SPEC = `${SLOT_PATH}/test-spec/revisions`
const BRIEF = `${SLOT_PATH}/test-brief/revisions`
const CTX: CardDocumentContext = { projectId: 'project_ts', flowId: FLOW, nodeKey: 'ts', ownerSlot: 'instruction', openedDocId: DOC }
const CTX_B: CardDocumentContext = { ...CTX, nodeKey: 'ts-b' }

const base = (revisionNo: number, ctx: CardDocumentContext = CTX): TsBase => ({ docId: DOC, revisionNo, ctx })
const ownerRaw = (ctx: CardDocumentContext = CTX) => tsOwnerOf('raw', ctx, DOC)
const ack = (revision: number, replayed = false) =>
  apiFake.ok({ ok: true, doc_id: DOC, revision_no: revision, updated_at: 'u', replayed, line: {} })
const reject = (status: number, code: string, params: Record<string, unknown> = {}) =>
  httpError(status, { ok: false, error: { code, params } })
const posts = (): RecordedRequest[] => apiFake.requests.filter((request) => request.method === 'POST')
const sent = (n: number) => {
  const request = posts()[n]
  if (!request) throw new Error(`no POST number ${n}`)
  return { path: request.path, body: request.body as Record<string, unknown> }
}

beforeEach(() => {
  fakeClock()
  resetDocumentEditRegistry()
  resetTsEditSessions()
})

afterEach(() => {
  sessionStorage.removeItem(LOGOUT_FLAG)
  resetTsEditSessions()
  resetDocumentEditRegistry()
})

describe('a request is frozen from the draft base and judged by its own answer', () => {
  it('raw text goes to the revisions route with the pinned revision; the own ACK is the confirmed N+1 and carries the submitted text', async () => {
    apiFake.on(`POST ${REVISE}`, ack(5))
    const result = await reviseTs(ownerRaw(), base(4), { raw: '---\na: 1\n---\n전체 원문' })
    expect(result).toMatchObject({
      ok: true,
      confirmed: { docId: DOC, revisionNo: 5, replayed: false },
      resent: false,
      submitted: { text: '---\na: 1\n---\n전체 원문', command: null },
    })
    expect(sent(0).path).toBe(REVISE)
    expect(sent(0).body).toMatchObject({ expected_doc_id: DOC, expected_revision: 4, content: '---\na: 1\n---\n전체 원문' })
    expect(String(sent(0).body.idempotency_key)).toMatch(/^[0-9a-f-]{36}$/)
    expect(tsHasUnresolved(DOC)).toBe(false)
    expect(documentIoHasUnresolved(DOC)).toBe(false)
  })

  it('cases and brief use their structured routes on the draft base, never the raw content field', async () => {
    apiFake.on(`POST ${SPEC}`, ack(5))
    apiFake.on(`POST ${BRIEF}`, ack(6))
    const spec = await reviseTs(tsOwnerOf('cases', CTX, DOC), base(4), {
      command: { kind: 'ts_spec', cases: [{ case_id: 'TC-1' }], title: 'H1' },
    })
    expect(spec).toMatchObject({ ok: true, submitted: { text: null, command: { kind: 'ts_spec', title: 'H1' } } })
    expect(sent(0).path).toBe(SPEC)
    expect(sent(0).body).toMatchObject({ expected_revision: 4, cases: [{ case_id: 'TC-1' }], title: 'H1' })
    expect(sent(0).body).not.toHaveProperty('content')
    await reviseTs(tsOwnerOf('brief', CTX, DOC), base(5), { command: { kind: 'ts_brief', text: '지시' } })
    expect(sent(1).path).toBe(BRIEF)
    expect(sent(1).body).toMatchObject({ expected_revision: 5, text: '지시' })
  })

  it('a replay answer is the same ACK; a damaged or mismatching success is uncertain, never a success', async () => {
    apiFake.on(`POST ${REVISE}`, ack(5, true))
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: true, confirmed: { replayed: true } })

    apiFake.on(`POST ${REVISE}`, apiFake.ok({}))
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: false, kind: 'uncertain' })
    resetTsEditSessions()
    resetDocumentEditRegistry()

    apiFake.on(`POST ${REVISE}`, apiFake.ok({ ok: true, doc_id: DOC, revision_no: 9, updated_at: 'u', replayed: false, line: {} }))
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: false, kind: 'uncertain' })
    resetTsEditSessions()
    resetDocumentEditRegistry()
  })

  it('no card connection sends nothing', async () => {
    expect(await reviseTs(ownerRaw(), null, { raw: 'x' })).toMatchObject({ ok: false, kind: 'no_context' })
    expect(posts()).toHaveLength(0)
  })
})

describe("the document's one request is shared with uploads and windows (single_inflight)", () => {
  it('INFLIGHT is visible to the registry while the request is sent', async () => {
    const gate = apiFake.hold()
    apiFake.on(`POST ${REVISE}`, gate.reply)
    const pending = reviseTs(ownerRaw(), base(4), { raw: 'x' })
    expect(documentIoHasUnresolved(DOC)).toBe(true)
    expect(documentIoConflict(DOC)).toBe(true)
    // a second TS request of another draft is refused while it flies
    expect(await reviseTs(tsOwnerOf('brief', CTX, DOC), base(4), { command: { kind: 'ts_brief', text: 'y' } }))
      .toMatchObject({ ok: false, kind: 'busy' })
    gate.release(ack(5))
    expect(await pending).toMatchObject({ ok: true })
    expect(documentIoHasUnresolved(DOC)).toBe(false)
    expect(posts()).toHaveLength(1)
  })

  it("an upload's uncertain lock stops the TS request and is not cleared by it", async () => {
    documentIoMarkUnresolved(DOC, true) // the upload's own lock
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: false, kind: 'busy' })
    expect(posts()).toHaveLength(0)
    expect(documentIoUnresolvedOwner(DOC)).toBe('upload')
    // even a TS rejection of another document state never clears the upload's lock
    documentIoMarkUnresolved(DOC, false, ownerRaw())
    expect(documentIoUnresolvedOwner(DOC)).toBe('upload')
  })

  it('an uncertain TS result keeps its own lock, and the upload cannot clear it', async () => {
    apiFake.on(`POST ${REVISE}`, networkError())
    await reviseTs(ownerRaw(), base(4), { raw: 'x' })
    expect(documentIoUnresolvedOwner(DOC)).toBe(ownerRaw())
    documentIoMarkUnresolved(DOC, false) // the upload tries to clear: not its lock
    expect(documentIoUnresolvedOwner(DOC)).toBe(ownerRaw())
  })
})

describe('REJECTED answers', () => {
  it.each([[409, 'revision_conflict'], [422, 'invalid_content'], [409, 'slot_document_changed']])(
    '%s %s is rejected: nothing is held, the next explicit save is a new intent with a new key',
    async (status, code) => {
      apiFake.on(`POST ${REVISE}`, reject(status, code), ack(5))
      const result = await reviseTs(ownerRaw(), base(4), { raw: 'x' })
      expect(result).toMatchObject({ ok: false, kind: 'rejected', failure: { code } })
      expect(tsHasUnresolved(DOC)).toBe(false)
      expect(documentIoHasUnresolved(DOC)).toBe(false)
      await reviseTs(ownerRaw(), base(4), { raw: 'x' })
      expect(sent(1).body.idempotency_key).not.toBe(sent(0).body.idempotency_key)
    },
  )

  it('the base never moves on a rejection: the same pinned revision is sent again', async () => {
    apiFake.on(`POST ${SPEC}`, reject(409, 'revision_conflict'), ack(5))
    await reviseTs(tsOwnerOf('cases', CTX, DOC), base(4), { command: { kind: 'ts_spec', cases: [] } })
    await reviseTs(tsOwnerOf('cases', CTX, DOC), base(4), { command: { kind: 'ts_spec', cases: [] } })
    expect(sent(0).body.expected_revision).toBe(4)
    expect(sent(1).body.expected_revision).toBe(4)
  })

  it('401 keeps the ORIGINAL request: the same actor resends the same key and bytes', async () => {
    // While a logout is in progress the transport does not refresh the token, so the 401 reaches the session as it is.
    sessionStorage.setItem(LOGOUT_FLAG, '1')
    apiFake.on(`POST ${REVISE}`, reject(401, 'unauthorized'), ack(5))
    const first = await reviseTs(ownerRaw(), base(4), { raw: '첫 원문' })
    expect(first).toMatchObject({ ok: false, kind: 'rejected', failure: { code: 'unauthorized' } })
    expect(tsHasUnresolved(DOC)).toBe(true)
    const again = await reviseTs(ownerRaw(), base(4), { raw: '다른 원문' })
    expect(again).toMatchObject({ ok: true, resent: true, submitted: { text: '첫 원문' } })
    expect(sent(1).body).toEqual(sent(0).body)
  })

  it('403 token_kind_not_allowed sends nothing more until the setting is corrected, then the same request goes out', async () => {
    apiFake.on(`POST ${REVISE}`, reject(403, 'token_kind_not_allowed'), ack(5))
    await reviseTs(ownerRaw(), base(4), { raw: 'x' })
    const blocked = await reviseTs(ownerRaw(), base(4), { raw: 'x' })
    expect(blocked).toMatchObject({ ok: false, kind: 'blocked', failure: { code: 'token_kind_not_allowed' } })
    expect(posts()).toHaveLength(1)
    tsConfigCorrected(DOC, ownerRaw())
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: true, resent: true })
    expect(sent(1).body.idempotency_key).toBe(sent(0).body.idempotency_key)
  })

  it('idempotency_key_reused is not repeated with a new key: a new intent must be started explicitly', async () => {
    apiFake.on(`POST ${REVISE}`, reject(409, 'idempotency_key_reused'), ack(5))
    await reviseTs(ownerRaw(), base(4), { raw: 'x' })
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: false, kind: 'blocked' })
    expect(posts()).toHaveLength(1)
    tsStartNewIntent(DOC, ownerRaw())
    expect(documentIoHasUnresolved(DOC)).toBe(false)
    expect(await reviseTs(ownerRaw(), base(4), { raw: 'x' })).toMatchObject({ ok: true, resent: false })
    expect(sent(1).body.idempotency_key).not.toBe(sent(0).body.idempotency_key)
  })
})

describe('UNCERTAIN: one frozen request per document', () => {
  it('a network failure holds the request; only its owner resends it, as it is (same key, same bytes), with the submitted text in the ACK', async () => {
    apiFake.on(`POST ${REVISE}`, networkError(), ack(5))
    const first = await reviseTs(ownerRaw(), base(4), { raw: '첫 원문' })
    expect(first).toMatchObject({ ok: false, kind: 'uncertain' })
    expect(tsHasUnresolved(DOC)).toBe(true)
    expect(documentIoUnresolvedOwner(DOC)).toBe(ownerRaw())

    // another draft of the same document may not send anything meanwhile (raw / cases / brief / upload share it)
    const other = await reviseTs(tsOwnerOf('brief', CTX, DOC), base(4), { command: { kind: 'ts_brief', text: 'x' } })
    expect(other).toMatchObject({ ok: false, kind: 'busy' })
    expect(posts()).toHaveLength(1)

    // the owner presses save again, even with a different text: the held request goes out unchanged and the ACK says
    // that it is the FIRST text that was stored (the caller must not adopt the second one as saved)
    const again = await reviseTs(ownerRaw(), base(4), { raw: '다른 원문' })
    expect(again).toMatchObject({ ok: true, confirmed: { revisionNo: 5 }, resent: true, submitted: { text: '첫 원문' } })
    expect(sent(1).body).toEqual(sent(0).body)
    expect(tsHasUnresolved(DOC)).toBe(false)
    expect(documentIoHasUnresolved(DOC)).toBe(false)
  })

  it('a retry is sent with the original card coordinates and another card cannot take the request over', async () => {
    apiFake.on(`POST ${REVISE}`, networkError(), ack(5))
    await reviseTs(ownerRaw(CTX), base(4, CTX), { raw: 'A' })
    // card B opens the same document: a different owner (coordinates are part of it) is busy, nothing is sent
    expect(await reviseTs(ownerRaw(CTX_B), base(4, CTX_B), { raw: 'B' })).toMatchObject({ ok: false, kind: 'busy' })
    expect(posts()).toHaveLength(1)
    // the owner's retry goes to card A's route even when the caller passes a different base context
    await reviseTs(ownerRaw(CTX), base(4, CTX_B), { raw: 'A2' })
    expect(sent(1).path).toBe(sent(0).path)
    expect(sent(1).path).toContain('/nodes/ts/')
    expect(sent(1).path).not.toContain('/nodes/ts-b/')
  })

  it('a resend that is rejected before commit releases the document', async () => {
    apiFake.on(`POST ${REVISE}`, reject(500, 'internal_error'), reject(409, 'revision_conflict'))
    await reviseTs(ownerRaw(), base(4), { raw: 'x' })
    expect(tsHasUnresolved(DOC)).toBe(true)
    const result = await reviseTs(ownerRaw(), base(4), { raw: 'x' })
    expect(result).toMatchObject({ ok: false, kind: 'rejected', failure: { code: 'revision_conflict' } })
    expect(tsHasUnresolved(DOC)).toBe(false)
    expect(documentIoHasUnresolved(DOC)).toBe(false)
    expect(sent(1).body.idempotency_key).toBe(sent(0).body.idempotency_key)
  })
})
