// The test section rules as tables: availability across ownership and view, the read-only rows, the keys of a refusal and
// of a failed read, and every key with its ko / en / ja wording.
import { describe, expect, it } from 'vitest'
import { toTestSpecView } from '@/features/document'
import testSpecMessages from '@/features/designer/inspector/features/testSpec/messages'
import { TEST_SPEC_OPERATION_CLASS, testSpecAvailability, testSpecCancelDisabledReason, testSpecDeniedBy, testSpecErrorKey, testSpecFailureKey, testSpecRunDisabledReason, testSpecStatusKey, testSpecVerdictKey, type TestSpecFailureKind, type TestSpecInput, type TestSpecRunStateKey } from '@/features/designer/inspector/features/testSpec/testSpecModel'
import { inspectorCardWorkReadOnly, inspectorReadOnly, type InspectorReadOnly } from '@/features/designer/inspector/inspectorTarget'
import { LEGACY_TS_DOC, counts, legacyDocument, liveRun, tsDocument, tsrDocument } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

const ts = (fields: Record<string, unknown> = {}) => toTestSpecView(tsDocument(fields))
const tsr = (fields: Record<string, unknown> = {}) => toTestSpecView(tsrDocument(fields))
const legacy = () => toTestSpecView(legacyDocument())

const input = (fields: Partial<TestSpecInput> = {}): TestSpecInput => ({
  readOnly: null,
  groupDisposed: false,
  aiRunning: false,
  view: ts(),
  denied: false,
  busy: false,
  ...fields,
})


// --- The view lock of the test card ---------------------------------------------------

describe('inspectorCardWorkReadOnly â the test card\'s view lock, the command card\'s rule', () => {
  it.each([
    ['no target', null, null],
    ['an editable view', { readOnly: null }, null],
    ['the latest revision', { readOnly: 'revision', viewsLatest: true }, null],
    ['the latest revision, run status unknown', { readOnly: 'revision', viewsLatest: true, editLock: 'unknown' }, null],
    ['the revision a run goes on with', { readOnly: 'revision', viewsLatest: false, editLock: 'run' }, null],
    ['a past revision', { readOnly: 'revision', viewsLatest: false }, 'revision'],
    ['a revision not known to be the latest', { readOnly: 'revision' }, 'revision'],
    ['a past revision, run status unknown', { readOnly: 'revision', viewsLatest: false, editLock: 'unknown' }, 'revision'],
    ['an archived Flow on its latest revision', { readOnly: 'archived', viewsLatest: true, editLock: 'run' }, 'archived'],
    ['an ownership conflict on the latest revision', { readOnly: 'conflict', viewsLatest: true }, 'conflict'],
  ] as const)('%s', (_label, target, expected) => {
    const view = target as { readonly readOnly: InspectorReadOnly; readonly editLock?: string | null; readonly viewsLatest?: boolean } | null
    expect(inspectorCardWorkReadOnly(view)).toBe(expected)
  })
})

// --- Availability ---------------------------------------------------------------------

describe('availability', () => {
  it('reading and opening are queries; starting and cancelling change the server state', () => {
    expect(TEST_SPEC_OPERATION_CLASS).toEqual({ read: 'query', open: 'query', run: 'change', cancel: 'change' })
  })

  const ownerships = ['v01', 'graph', 'unassigned', 'conflict'] as const
  const viewModes = ['revision', 'draft', null] as const
  const rows = ownerships.flatMap((ownership) => viewModes.map((viewMode) => [ownership, viewMode] as const))

  it.each(rows)('ownership %s × view %s: run follows the read-only rule; reading and opening stay enabled', (ownership, viewMode) => {
    const readOnly = inspectorReadOnly(ownership, viewMode)
    const availability = testSpecAvailability(input({ readOnly }))
    const reason = readOnly === 'conflict' ? 'reason.read_only_conflict' : readOnly === 'revision' ? 'reason.read_only_revision' : null
    // A document feature: visible in every ownership; only the view decides enabled.
    expect(availability.run).toEqual({ visible: true, enabled: reason === null, reason })
    expect(availability.cancel).toEqual({ visible: false, enabled: false, reason: null })
    expect(availability.read).toEqual({ visible: true, enabled: true, reason: null })
    expect(availability.open).toEqual({ visible: true, enabled: true, reason: null })
    const live = testSpecAvailability(input({ readOnly, view: ts({ active_run: liveRun('r') }) }))
    expect(live.cancel).toEqual({ visible: true, enabled: reason === null, reason })
    expect(live.run.visible).toBe(false)
  })

  // The read-only required rows, named.
  it.each<[string, InspectorReadOnly, Partial<TestSpecInput>, string | null]>([
    ['1. graph × revision', inspectorReadOnly('graph', 'revision'), {}, 'reason.read_only_revision'],
    ['2. graph × draft', inspectorReadOnly('graph', 'draft'), {}, null],
    ['3. unassigned × revision', inspectorReadOnly('unassigned', 'revision'), {}, 'reason.read_only_revision'],
    ['3. unassigned × draft', inspectorReadOnly('unassigned', 'draft'), {}, null],
    ['4. conflict × revision', inspectorReadOnly('conflict', 'revision'), {}, 'reason.read_only_conflict'],
    ['5. revision × AI running', 'revision', { aiRunning: true }, 'reason.read_only_revision'],
    ['5. revision × disposed', 'revision', { groupDisposed: true }, 'reason.read_only_revision'],
  ])('read-only required rows: %s -> %s', (_label, readOnly, fields, reason) => {
    const availability = testSpecAvailability(input({ readOnly, ...fields }))
    expect(availability.run).toEqual({ visible: true, enabled: reason === null, reason })
    expect(availability.open.enabled).toBe(true)
  })

  // Rule 6-1: one reason, the first that holds.
  it.each<[string, Partial<TestSpecInput>, string | null]>([
    ['nothing holds', {}, null],
    ['conflict before everything', { readOnly: 'conflict', groupDisposed: true, aiRunning: true, denied: true, busy: true }, 'reason.read_only_conflict'],
    ['revision before disposed', { readOnly: 'revision', groupDisposed: true }, 'reason.read_only_revision'],
    ['disposed before AI running', { groupDisposed: true, aiRunning: true, denied: true }, 'reason.disposed'],
    ['AI running before the permission refusal', { aiRunning: true, denied: true }, 'reason.ai_running'],
    ['the permission refusal before the TS facts', { denied: true, view: tsr({ doc_review_status: 'approved' }) }, 'reason.forbidden'],
    ['report approved', { view: tsr({ doc_review_status: 'approved' }) }, 'reason.report_approved'],
    ['report approved (TS view)', { view: ts({ tsr_review_status: 'approved' }) }, 'reason.report_approved'],
    ['TS draft', { view: ts({ doc_review_status: 'draft' }) }, null],
    ['TS rejected', { view: ts({ doc_review_status: 'rejected' }) }, null],
    ['TS pending review that already ran: run again', { view: ts({ doc_review_status: 'pending_review' }) }, null],
    ['TS revised that already ran: run again', { view: ts({ doc_review_status: 'revised' }) }, null],
    ['TS pending review that never ran', { view: ts({ doc_review_status: 'pending_review', run_history: [] }) }, null],
    ['TSR: its TS not approved', { view: tsr({ ts_review_status: 'draft', run_history: [] }) }, null],
    // the test card's full run approves a written TS still awaiting its review on the way.
    ['test card run: TS pending review that never ran', { view: ts({ doc_review_status: 'pending_review', run_history: [] }) }, null],
    ['test card run: TS revised that never ran', { view: ts({ doc_review_status: 'revised', run_history: [] }) }, null],
    ['test card run: a never submitted TS', { view: ts({ doc_review_status: 'draft', run_history: [] }) }, null],
    ['test card run: a rejected TS', { view: ts({ doc_review_status: 'rejected', run_history: [] }) }, null],
    ['test card run: still no runnable automated Case', { view: ts({ doc_review_status: 'pending_review', run_history: [], case_capabilities: { 'TC-1': 'none', 'TC-2': 'none' } }) }, 'reason.automation_unbound'],
    ['spec errors', { view: ts({ errors: [{ code: 'x', message: 'm' }] }) }, 'reason.invalid_spec'],
    ['no runnable automated Case', { view: ts({ case_capabilities: { 'TC-1': 'none', 'TC-2': 'none' } }) }, 'reason.automation_unbound'],
    // a bound test file without its command, or a command the policy refuses.
    ['automated Case without a command', { view: ts({ case_capabilities: { 'TC-1': 'command_missing', 'TC-2': 'unbound' } }) }, 'reason.command_missing'],
    ['automated Case with a refused command', { view: ts({ case_capabilities: { 'TC-1': 'command_missing', 'TC-2': 'command_invalid' } }) }, 'reason.command_invalid'],
    ['manual Cases only', { view: ts({ cases: [{ case_id: 'M', execution_mode: 'manual' }], case_capabilities: { M: 'case_selectable' } }) }, 'reason.no_automated'],
    ['TSR: no Cases in its view, the server judges', { view: tsr() }, null],
    ['TSR: spec errors are not in its view either', { view: tsr({ errors: [{ code: 'x' }] }) }, null],
    ['a call in flight', { busy: true }, 'reason.busy'],
  ])('run: %s -> %s', (_label, fields, reason) => {
    expect(testSpecRunDisabledReason(input(fields))).toBe(reason)
    expect(testSpecAvailability(input(fields)).run).toEqual({ visible: true, enabled: reason === null, reason })
  })

  it('a live run: [▶ Run] is not shown (run_active is its reason if asked), [■ Cancel] is', () => {
    const fields = { view: ts({ active_run: liveRun('r') }) }
    expect(testSpecRunDisabledReason(input(fields))).toBe('reason.run_active')
    expect(testSpecAvailability(input(fields))).toMatchObject({ run: { visible: false }, cancel: { visible: true, enabled: true, reason: null } })
  })

  it('a cancel the answer lists only in its history: [▶ Run] is not shown, [■ Cancel] is disabled as accepted', () => {
    const fields = { view: ts({ last_execution: liveRun('r', { status: 'cancelling', created_at: '2026-10-09T11:00:00Z' }) }) }
    expect(testSpecRunDisabledReason(input(fields))).toBe('reason.run_active')
    expect(testSpecAvailability(input(fields))).toMatchObject({
      run: { visible: false },
      cancel: { visible: true, enabled: false, reason: 'reason.cancelling' },
    })
  })

  it.each<[string, Partial<TestSpecInput>, string | null]>([
    ['nothing holds', {}, null],
    ['conflict', { readOnly: 'conflict' }, 'reason.read_only_conflict'],
    ['revision', { readOnly: 'revision' }, 'reason.read_only_revision'],
    // The server does not refuse a cancel for these: a runaway run can always be reclaimed.
    ['disposed group', { groupDisposed: true }, null],
    ['AI running', { aiRunning: true }, null],
    ['the permission refusal', { denied: true }, 'reason.forbidden'],
    ['a cancel already accepted', { view: ts({ active_run: liveRun('r', { status: 'cancelling' }) }) }, 'reason.cancelling'],
    ['a call in flight', { busy: true }, 'reason.busy'],
  ])('cancel: %s -> %s', (_label, fields, reason) => {
    const view = fields.view ?? ts({ active_run: liveRun('r') })
    expect(testSpecCancelDisabledReason(input({ ...fields, view }))).toBe(reason)
    expect(testSpecAvailability(input({ ...fields, view })).cancel).toEqual({ visible: true, enabled: reason === null, reason })
  })

  it.each([
    ['legacy TS', legacy()],
    ['other answer', toTestSpecView({ kind: 'V', doc_id: 'x' })],
    ['not read', null],
  ])('%s: no run operation; reading and opening only', (_label, view) => {
    const availability = testSpecAvailability(input({ view }))
    expect(availability.run.visible).toBe(false)
    expect(availability.cancel.visible).toBe(false)
    expect(availability.open).toEqual({ visible: true, enabled: true, reason: null })
  })

  it('the legacy TS document id stays readable for ↗ Open', () => {
    expect(legacy().docId).toBe(LEGACY_TS_DOC)
  })
})

// --- Refusals and failed reads -----------------------------------------------------------------------

describe('refusal and error keys', () => {
  const kinds: TestSpecFailureKind[] = [
    'forbidden',
    'running',
    'disposed',
    'not_approved',
    'report_approved',
    'origin_pending',
    'no_automated',
    'conflict',
    'invalid',
    'not_found',
    'network',
    'other',
  ]

  it.each(kinds)('run / cancel refused as %s', (kind) => {
    const own = kind === 'conflict' || kind === 'invalid' || kind === 'other'
    expect(testSpecFailureKey('run', kind)).toBe(own ? `failure.run_${kind}` : `failure.${kind}`)
    expect(testSpecFailureKey('cancel', kind)).toBe(own ? `failure.cancel_${kind}` : `failure.${kind}`)
    expect(testSpecDeniedBy(kind)).toBe(kind === 'forbidden')
  })

  it.each(kinds)('a failed read as %s', (kind) => {
    expect(testSpecErrorKey(kind)).toBe(kind === 'forbidden' || kind === 'not_found' || kind === 'network' ? `error.${kind}` : 'error.other')
  })
})

// --- Wording -----------------------------------------------------------------------------------------

describe('wording', () => {
  const lookup = (messages: Record<string, unknown>, key: string) =>
    key.split('.').reduce<unknown>((node, part) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined), messages)

  const runStates: TestSpecRunStateKey[] = [
    'queued',
    'preparing',
    'executing',
    'finalizing',
    'cancelling',
    'prepare_failed',
    'execution_failed',
    'cancelled',
    'stale',
    'unchecked',
    'done',
    'none',
  ]
  const kinds: TestSpecFailureKind[] = ['forbidden', 'running', 'disposed', 'not_approved', 'report_approved', 'origin_pending', 'no_automated', 'conflict', 'invalid', 'not_found', 'network', 'other']
  const keys = [
    'title',
    'run',
    'run_hint',
    'cancel',
    'open_hint',
    'open_spec',
    'open_report',
    'legacy',
    'none',
    'tally',
    'runnable',
    'spec_errors',
    'counts',
    'progress',
    'gate.passed',
    'gate.blocked',
    'history.title',
    'history.empty',
    ...runStates.map((key) => `state.${key}`),
    ...['running', 'cancelling', 'passed', 'failed', 'cancelled', null].map(testSpecStatusKey),
    ...['PASS', 'FAIL', 'BLOCKED', 'NOT_RUN', null].map(testSpecVerdictKey),
    'reason.read_only_conflict',
    'reason.read_only_revision',
    'reason.disposed',
    'reason.ai_running',
    'reason.forbidden',
    'reason.report_approved',
    'reason.not_approved',
    'reason.no_automated',
    'reason.run_active',
    'reason.cancelling',
    'reason.busy',
    ...kinds.flatMap((kind) => [testSpecFailureKey('run', kind), testSpecFailureKey('cancel', kind), testSpecErrorKey(kind)]),
  ]

  it.each(['ko', 'en', 'ja'] as const)('every key the rules and the section use has %s wording', (locale) => {
    const missing = keys.filter((key) => typeof lookup(testSpecMessages[locale] as Record<string, unknown>, key) !== 'string')
    expect(missing).toEqual([])
  })

  it('the shared read-only reason key names', () => {
    expect(testSpecMessages.ko.reason.read_only_conflict).toBeTruthy()
    expect(testSpecMessages.ko.reason.read_only_revision).toBeTruthy()
  })
})
