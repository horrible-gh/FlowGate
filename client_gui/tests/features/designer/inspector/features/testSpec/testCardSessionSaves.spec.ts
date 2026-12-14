// The TS card's saves through the session: a structured save keeps the title and every field, a pinned base moves only
// with its own confirmed answer, refusals keep their operation, drafts and the card's busy state, and a 401 or a lost
// answer resends the held request as it is.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { testSpecCasePayload } from '@/features/document'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  NO_PIN, cardUi, deferred, failure, type CardUi,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import { TEST_CARD_FLOW, testCardSessionServer, type TestCardSessionServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionServer'
import { TS_DOC, tsDocument } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

installInspectorFeatureMessages()

const LOGOUT_FLAG = 'fg_logout_in_progress'
let server: TestCardSessionServer
let ui: CardUi
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock() // a lost answer starts the transport's connection probe on a timer
  server = testCardSessionServer()
  ui = cardUi()
})

afterEach(() => {
  sessionStorage.removeItem(LOGOUT_FLAG)
})

const saves = (): RecordedRequest[] => server.requests('POST', '/test-spec/revisions')
const structuredOf = (projection: Record<string, unknown>) => ({
  doc_id: TS_DOC, revision_no: 4, updated_at: 't', content: 'x', body_state: 'readable', line: {}, projection,
})
const conflict = (code: string) => httpError(409, { ok: false, error: { code, params: {} } })

describe('a structured save and its refusals', () => {
  it('a structured save keeps the title and complete fields, stays busy through reload, and isolates document permission denial', async () => {
    const original = tsDocument()
    original.title = 'Keep H1'
    const cases = original.cases as Record<string, unknown>[]
    cases[0] = {
      ...cases[0], category: 'normal', requirement: 'R1', procedure: 'steps', expected: 'ok', check_points: 'keep',
      input: 'hidden', automation_ref: 'tests/test_x.py::test_x', test_assets: 'data/input.json',
    }
    server.views.set(TS_DOC, original)
    await ui.render()
    const card = ui.contexts.one
    const payload = card.cases.value.map(testSpecCasePayload)
    // The case editing pins ONE v2 response (revision 4, its cases and title together); nothing is re-read before the save.
    server.structured = structuredOf({ title: 'Keep H1', cases: original.cases })
    const pin = (await card.pinCases())!
    expect(pin.base).toMatchObject({ docId: TS_DOC, revisionNo: 4, ctx: { flowId: TEST_CARD_FLOW, nodeKey: 'gn_a' } })
    expect(await card.saveCases(pin, (items) => items.map(testSpecCasePayload))).toBe(true)
    expect(saves()[0]!.path).toContain('/nodes/gn_a/slots/scenario/')
    expect(saves()[0]!.body).toMatchObject({ expected_doc_id: TS_DOC, expected_revision: 4, cases: payload, title: 'Keep H1' })
    expect(String(saves()[0]!.body.idempotency_key)).toMatch(/^[0-9a-f-]{36}$/)
    expect(payload[0]).toMatchObject({ input: 'hidden', check_points: 'keep', automation_ref: 'tests/test_x.py::test_x', test_assets: 'data/input.json' })
    server.next('save', httpError(403, { ok: false, error: { code: 'permission_denied', params: {} } }))
    expect(await card.saveCases(pin, (items) => items.map(testSpecCasePayload))).toBe(false)
    // The second save uses the confirmed N+1 of the first (own ACK of this pin), not a re-read revision.
    expect(saves()[1]!.body).toMatchObject({ expected_revision: 5 })
    expect(card.can('rawSave').reason).toBe('reason.forbidden')
    expect(card.can('run').enabled).toBe(true)
    expect(await card.saveCases(pin, (items) => items.map(testSpecCasePayload))).toBe(false)
    expect(saves()).toHaveLength(2)
  })

  it('a direct raw save shares busy and refusal state with structured saves', async () => {
    await ui.render()
    const card = ui.contexts.one
    const wait = deferred()
    const save = card.changeDocument('rawSave', () => wait.promise)
    expect(card.can('caseSave').reason).toBe('reason.busy')
    expect(await card.saveCases(NO_PIN, () => [])).toBe(false)
    wait.resolve()
    expect(await save).toBe(true)
    expect(card.can('caseSave').enabled).toBe(true)
  })

  it.each(['caseSave', 'caseDelete', 'rawSave'] as const)('%s retains operation-specific failures, normalized fields and drafts', async (operation) => {
    await ui.render()
    const card = ui.contexts.one
    card.drafts.source = 'keep source'
    card.openWindow('scenario')
    const errors = [{ code: 'required', case_id: 'TC-1', field: 'title', message: 'Title required' }]
    const invalid = { isAxiosError: true, response: { status: 422, data: { detail: { error: 'invalid_spec', message: 'Check fields', errors } } } }
    expect(await card.changeDocument(operation, async () => { throw invalid })).toBe(false)
    expect(card.refusal.value).toMatchObject({
      operation, kind: 'invalid', key: `failure.${operation}_invalid`, status: 422, code: 'invalid_spec', message: 'Check fields',
      fieldErrors: [{ code: 'required', caseId: 'TC-1', field: 'title', message: 'Title required' }],
    })
    expect(card.drafts.source).toBe('keep source')
    expect(card.windows.scenario.open).toBe(true)
    const refusals = [
      [409, 'run_in_progress', 'failure.running'], [409, 'group_disposed', 'failure.disposed'],
      [422, 'doc_not_editable', 'guard.approved'], [409, 'state_changed', `failure.${operation}_conflict`],
      [500, 'unknown', `failure.${operation}_other`],
    ] as const
    for (const [status, code, key] of refusals) {
      expect(await card.changeDocument(operation, async () => { throw failure(status, code) })).toBe(false)
      expect(card.refusal.value?.key).toBe(key)
    }
    expect(await card.changeDocument(operation, async () => { throw failure(403, 'permission_denied') })).toBe(false)
    expect(card.refusal.value?.key).toBe(`failure.${operation}_forbidden`)
    expect(card.can('caseSave').reason).toBe('reason.forbidden')
    expect(card.can('run').enabled).toBe(true)
  })

  it('raw saves recognize the content endpoint disposal and editability details', async () => {
    await ui.render()
    const card = ui.contexts.one
    const details = [
      [409, 'Modification not allowed: the group has been disposed.', 'failure.disposed'],
      [422, 'Modification not allowed after final approval.', 'guard.approved'],
    ] as const
    for (const [status, detail, key] of details) {
      expect(await card.changeDocument('rawSave', async () => { throw { response: { status, data: { detail } } } })).toBe(false)
      expect(card.refusal.value?.key).toBe(key)
    }
  })

  it('a structured save whose pin is not this card\'s document is refused before any request, and an unreadable snapshot gives no pin', async () => {
    await ui.render()
    const card = ui.contexts.one
    expect(await card.saveCases(NO_PIN, () => [])).toBe(false)
    expect(saves()).toHaveLength(0)
    expect(card.refusal.value).toMatchObject({ operation: 'caseSave', kind: 'binding', key: 'failure.binding' })
    server.structured = { doc_id: TS_DOC, revision_no: 4, updated_at: 't', content: null, body_state: 'unreadable', line: {}, projection: null }
    expect(await card.pinCases()).toBeNull()
  })

  it('each case draft keeps its own pinned snapshot: another draft\'s ACK and a later read never move it', async () => {
    await ui.render()
    const card = ui.contexts.one
    const projection = { title: 'T', cases: [{ case_id: 'TC-1', title: 'one' }] }
    server.next('structured', apiFake.ok(structuredOf(projection)))
    server.next('structured', apiFake.ok(structuredOf(projection)))
    const first = (await card.pinCases())!
    const second = (await card.pinCases())!
    expect(await card.saveCases(first, () => [])).toBe(true)
    expect(first.base.revisionNo).toBe(5)
    // the other draft still holds the revision it was shown at, so the server's CAS meets it as a conflict
    expect(second.base.revisionNo).toBe(4)
    server.next('save', conflict('revision_conflict'))
    expect(await card.saveCases(second, () => [])).toBe(false)
    expect(saves()[1]!.body).toMatchObject({ expected_revision: 4 })
    expect(second.base.revisionNo).toBe(4)
  })

  it('a 401 keeps the original request; the held request is resent as it is and only ITS submission becomes the pin\'s N+1', async () => {
    await ui.render()
    const card = ui.contexts.one
    server.structured = structuredOf({ title: 'T', cases: [] })
    const pin = (await card.pinCases())!
    // while a logout is in progress the transport does not refresh the token, so the 401 reaches the session as it is
    sessionStorage.setItem(LOGOUT_FLAG, '1')
    server.next('save', httpError(401, { ok: false, error: { code: 'unauthorized', params: {} } }))
    expect(await card.saveCases(pin, () => [])).toBe(false)
    expect(card.refusal.value).toMatchObject({ kind: 'unauthorized', key: 'failure.unauthorized' })
    sessionStorage.removeItem(LOGOUT_FLAG)
    server.next('save', networkError())
    const lostSave = card.saveCases(pin, () => [])
    await settle(5)
    await restoreConnection(clock)
    expect(await lostSave).toBe(false)
    expect(card.refusal.value).toMatchObject({ kind: 'uncertain', key: 'failure.uncertain' })
    const held = saves()[1]!.body as { idempotency_key: string; expected_revision: number }
    expect(held.idempotency_key).toBe(saves()[0]!.body.idempotency_key)
    // the user changed the draft meanwhile: the resend still carries the first command, and this save is NOT reported as saved
    expect(await card.saveCases(pin, () => [{ case_id: 'TC-9' } as never])).toBe(false)
    const resent = saves()[2]!.body as { idempotency_key: string; expected_revision: number; cases: unknown[] }
    expect(resent.idempotency_key).toBe(held.idempotency_key)
    expect(resent.expected_revision).toBe(held.expected_revision)
    expect(resent.cases).toEqual([])
    expect(pin.base.revisionNo).toBe(5)
    expect(pin.cases).toEqual([])
  })

  it('running tests refuse case deletion with a specific message and allow a fresh save after the run', async () => {
    await ui.render()
    const card = ui.contexts.one
    const pin = (await card.pinCases())!
    server.next('save', conflict('run_in_progress'))
    expect(await card.saveCases(pin, () => [], 'caseDelete')).toBe(false)
    expect(card.refusal.value).toMatchObject({ operation: 'caseDelete', kind: 'running', key: 'failure.scenario_running' })
    expect(pin.base.revisionNo).toBe(4)
    expect(await card.saveCases(pin, () => [], 'caseDelete')).toBe(true)
    expect(pin.base.revisionNo).toBe(5)
  })

  it('structured deletion preserves the deletion operation in its refusal', async () => {
    await ui.render()
    const card = ui.contexts.one
    server.next('save', httpError(422, { ok: false, error: { code: 'invalid_content', params: {} } }))
    const pin = (await card.pinCases())!
    expect(await card.saveCases(pin, () => [], 'caseDelete')).toBe(false)
    expect(card.refusal.value).toMatchObject({ operation: 'caseDelete', key: 'failure.caseDelete_invalid' })
  })
})
