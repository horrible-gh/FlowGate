// The test section rules as tables: the target document and its form, the Case tally and counts, and the run state
// (live phases, a cancel, a run in flight that one server answer lists only in its history, a failure newer than the
// result), and the history rows.
import { describe, expect, it } from 'vitest'
import { toTestSpecView } from '@/features/document'
import testSpecMessages from '@/features/designer/inspector/features/testSpec/messages'
import { testSpecCounts, testSpecForm, testSpecHistory, testSpecLiveRun, testSpecRunError, testSpecRunState, testSpecStatusKey, testSpecTally, testSpecTargetDocId, testSpecVerdictKey, type TestSpecInput, type TestSpecRunStateKey } from '@/features/designer/inspector/features/testSpec/testSpecModel'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { TSR_DOC, TSR_NODE, TS_DOC, TS_NODE, counts, legacyDocument, liveRun, runRow, testSelection, tsDocument, tsrDocument } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

const ts = (fields: Record<string, unknown> = {}) => toTestSpecView(tsDocument(fields))
const tsr = (fields: Record<string, unknown> = {}) => toTestSpecView(tsrDocument(fields))
const legacy = () => toTestSpecView(legacyDocument())


// --- Target document and form ----------------------------------------------------------------------

describe('target document and form', () => {
  it('the section reads the selected Node’s own TS or TSR; nothing without a target', () => {
    expect(testSpecTargetDocId(targetOf(testSelection('v01', TS_NODE)))).toBe(TS_DOC)
    expect(testSpecTargetDocId(targetOf(testSelection('graph', TSR_NODE)))).toBe(TSR_DOC)
    expect(testSpecTargetDocId(null)).toBeNull()
  })

  it.each([
    ['specification TS', () => ts(), 'spec'],
    ['TSR of a specification TS', () => tsr(), 'spec'],
    ['legacy executable TS', legacy, 'legacy'],
    ['TSR of a legacy run', () => toTestSpecView({ kind: 'TSR', doc_id: TSR_DOC, contract_version: 1, target_ts: TS_DOC }), 'legacy'],
    ['TSR without its TS', () => toTestSpecView({ kind: 'TSR', doc_id: TSR_DOC, contract_version: 2 }), 'none'],
    ['another type', () => toTestSpecView({ kind: 'V', doc_id: 'x', contract_version: null }), 'none'],
    ['unknown contract', () => ts({ contract_version: 3 }), 'none'],
    ['not read', () => null, 'none'],
  ] as const)('%s -> %s', (_label, view, form) => {
    expect(testSpecForm(view())).toBe(form)
  })
})

// --- Case tally and counts ---------------------------------------------------------------------------

describe('Case tally and result counts', () => {
  it('counts Cases by execution mode; runnable = automated Cases the server runner can execute', () => {
    expect(testSpecTally(ts())).toEqual({ total: 3, required: 2, automated: 2, manual: 1, external: 0, runnable: 2 })
    const mixed = ts({
      cases: [
        { case_id: 'A', execution_mode: 'automated', required: true },
        { case_id: 'B', execution_mode: 'automated', required: true },
        { case_id: 'C', execution_mode: 'external', required: true },
        { case_id: 'D', execution_mode: 'odd', required: false },
      ],
      case_capabilities: { A: 'case_selectable', B: 'none', C: 'case_selectable' },
    })
    expect(testSpecTally(mixed)).toEqual({ total: 4, required: 3, automated: 2, manual: 0, external: 1, runnable: 1 })
    expect(testSpecTally(null)).toEqual({ total: 0, required: 0, automated: 0, manual: 0, external: 0, runnable: 0 })
  })

  it('shows the valid result’s counts, else the newest record’s', () => {
    expect(testSpecCounts(ts())).toEqual({ total: 3, pass: 2, fail: 0, blocked: 0, notRun: 1 })
    expect(testSpecCounts(ts({ effective_result: null, latest_result: runRow('r', { summary: { counts: counts(1, 1) } }) }))).toEqual({
      total: 2,
      pass: 1,
      fail: 1,
      blocked: 0,
      notRun: 0,
    })
    expect(testSpecCounts(legacy())).toBeNull()
    expect(testSpecCounts(null)).toBeNull()
  })
})

// --- Run state -----------------------------------------------------------

describe('run state', () => {
  const later = { created_at: '2026-10-09T11:00:00Z' }
  it.each<[string, () => ReturnType<typeof ts> | null, TestSpecRunStateKey, boolean, string]>([
    ['not read', () => null, 'none', false, 'neutral'],
    ['legacy TS', legacy, 'none', false, 'neutral'],
    ['no result yet', () => ts({ latest_result: null, effective_result: null, last_execution: null, run_history: [] }), 'none', false, 'neutral'],
    ['queued', () => ts({ active_run: liveRun('r', { phase: 'queued' }) }), 'queued', true, 'info'],
    ['preparing', () => ts({ active_run: liveRun('r', { phase: 'preparing' }) }), 'preparing', true, 'info'],
    ['executing', () => ts({ active_run: liveRun('r') }), 'executing', true, 'info'],
    ['finalizing', () => ts({ active_run: liveRun('r', { phase: 'finalizing' }) }), 'finalizing', true, 'info'],
    ['an unknown phase reads as executing', () => ts({ active_run: liveRun('r', { phase: 'odd' }) }), 'executing', true, 'info'],
    ['a live run with no phase is queued', () => ts({ active_run: liveRun('r', { phase: null }) }), 'queued', true, 'info'],
    ['a cancel accepted', () => ts({ active_run: liveRun('r', { status: 'cancelling' }) }), 'cancelling', true, 'info'],
    // The server reads its run list and its live run separately: one answer can list a run being cancelled
    // (or still running) in its history while active_run is already empty. It stays in flight here.
    ['a cancel accepted, in the history only', () => ts({ last_execution: liveRun('r', { status: 'cancelling', ...later }) }), 'cancelling', true, 'info'],
    ['a running run, in the history only', () => ts({ last_execution: liveRun('r', later) }), 'executing', true, 'info'],
    ['a running row older than the result is not in flight', () => ts({ last_execution: liveRun('r', { created_at: '2026-10-09T09:00:00Z' }) }), 'done', false, 'success'],
    ['cancelled after the result', () => ts({ last_execution: runRow('r', { status: 'cancelled', ...later }) }), 'cancelled', false, 'warning'],
    ['prepare refused after the result', () => ts({ last_execution: runRow('r', { status: 'failed', prepare_refused: { error: 'basis_capture_failed' }, ...later }) }), 'prepare_failed', false, 'danger'],
    ['execution failed after the result', () => ts({ last_execution: runRow('r', { status: 'failed', error: 'setup_failed', ...later }) }), 'execution_failed', false, 'danger'],
    ['a failure older than the result', () => ts({ last_execution: runRow('r', { status: 'failed', created_at: '2026-10-09T09:00:00Z' }) }), 'done', false, 'success'],
    ['stale for the live source', () => ts({ basis_valid: false, basis_verdict: { state: 'stale' } }), 'stale', false, 'warning'],
    ['source not checked', () => ts({ basis_valid: null, basis_verdict: { state: 'unchecked' } }), 'unchecked', false, 'neutral'],
    ['done PASS', () => ts(), 'done', false, 'success'],
    ['done FAIL', () => ts({ effective_result: { summary: { overall: 'FAIL', counts: counts(1, 1) } } }), 'done', false, 'danger'],
    ['done BLOCKED', () => ts({ effective_result: { summary: { overall: 'BLOCKED', counts: counts(1, 0, 1) } } }), 'done', false, 'warning'],
    ['a valid result with no record of this revision', () => ts({ latest_result: null }), 'none', false, 'neutral'],
    ['TSR: its report', () => tsr(), 'done', false, 'success'],
  ])('%s -> %s', (_label, view, key, active, tone) => {
    const state = testSpecRunState(view())
    expect(state.key).toBe(key)
    expect(state.active).toBe(active)
    expect(state.tone).toBe(tone)
  })

  it('the run in flight: the live run, else the newest server run while it is running or being cancelled', () => {
    expect(testSpecLiveRun(ts({ active_run: liveRun('tr_live') }))?.runId).toBe('tr_live')
    expect(testSpecLiveRun(ts({ last_execution: liveRun('tr_split', { status: 'cancelling', ...later }) }))?.runId).toBe('tr_split')
    expect(testSpecLiveRun(ts({ last_execution: runRow('tr_done', { status: 'cancelled', ...later }) }))).toBeNull()
    expect(testSpecLiveRun(ts())).toBeNull()
    expect(testSpecLiveRun(null)).toBeNull()
  })

  it('a live run carries its id and progress (reported / selected Cases)', () => {
    expect(testSpecRunState(ts({ active_run: liveRun('tr_live') }))).toMatchObject({ runId: 'tr_live', done: 1, total: 2 })
    expect(testSpecRunState(ts({ active_run: liveRun('tr_live', { selected_case_ids: [], case_total: 5 }) }))).toMatchObject({ done: 1, total: 5 })
  })

  it('a failure carries its run and code; a result carries its verdict', () => {
    expect(testSpecRunState(ts({ last_execution: runRow('r9', { status: 'failed', prepare_refused: { error: 'basis_capture_failed' }, created_at: 'z' }) }))).toMatchObject({
      runId: 'r9',
      error: 'basis_capture_failed',
    })
    expect(testSpecRunState(ts({ last_execution: runRow('r8', { status: 'failed', error: 'setup_failed', created_at: 'z' }) }))).toMatchObject({ error: 'setup_failed' })
    expect(testSpecRunState(ts()).overall).toBe('PASS')
    expect(testSpecRunState(ts({ basis_valid: false })).overall).toBe('PASS')
  })

  // The server's prepare refusal `{ error, reasons }` (reasons: a string or a list) reaches the reason line as
  // `error:reason`: build_timeout has its own prepare sentence; every other prepare code gets the one generic sentence,
  // which does not show the code (the code stays in `code` for `data-code`).
  it.each([
    ['reasons as a string', { error: 'basis_capture_failed', reasons: 'group_worktree_unavailable' }, 'run_error.other', 'basis_capture_failed:group_worktree_unavailable'],
    ['reasons as a list', { error: 'basis_capture_failed', reasons: ['group_worktree_unavailable'] }, 'run_error.other', 'basis_capture_failed:group_worktree_unavailable'],
    ['build_timeout', { error: 'basis_capture_failed', reasons: 'build_timeout' }, 'run_error.build_timeout', 'basis_capture_failed:build_timeout'],
    ['the working folder given up', { error: 'worktree_prepare_failed' }, 'run_error.other', 'worktree_prepare_failed'],
    ['no reasons', { error: 'basis_capture_failed' }, 'run_error.other', 'basis_capture_failed'],
    ['an unknown reason', { error: 'basis_capture_failed', reasons: 'disk_full' }, 'run_error.other', 'basis_capture_failed:disk_full'],
  ])('a prepare refusal, %s -> %s', (_label, refusal, key, code) => {
    const state = testSpecRunState(ts({ last_execution: runRow('r7', { status: 'failed', prepare_refused: refusal, created_at: 'z' }) }))
    expect(state.key).toBe('prepare_failed')
    expect(testSpecRunError(state)).toEqual({ key, code })
  })

  it('a run the server gave up preparing its working folder is a prepare failure; a project that cannot run code stays quiet', () => {
    const gaveUp = runRow('r6', { status: 'failed', prepare_refused: { error: 'worktree_prepare_failed' }, ...later })
    expect(testSpecRunState(ts({ last_execution: gaveUp }))).toMatchObject({ key: 'prepare_failed', active: false, tone: 'danger', error: 'worktree_prepare_failed' })
    expect(testSpecRunState(ts({ run_available: false, last_execution: gaveUp })).key).toBe('done')
  })

  it('the Git working folder sentence is worded in ko / en / ja', () => {
    expect(testSpecMessages.ko.run_error.group_worktree_unavailable).toContain('Git')
    expect(testSpecMessages.en.run_error.group_worktree_unavailable).toContain('Git')
    expect(testSpecMessages.ja.run_error.group_worktree_unavailable).toContain('Git')
  })
})

// --- History rows and keys ---------------------------------------------------------------------------

describe('history rows and keys', () => {
  it('newest first, at most five, with status / verdict keys, counts and the time', () => {
    const history = Array.from({ length: 7 }, (_, i) => runRow(`r${i}`, { status: i === 0 ? 'running' : 'failed', overall: i === 0 ? null : 'FAIL' }))
    const rows = testSpecHistory(ts({ run_history: history }))
    expect(rows.map((row) => row.runId)).toEqual(['r0', 'r1', 'r2', 'r3', 'r4'])
    expect(rows[0]).toMatchObject({ statusKey: 'status.running', verdictKey: null })
    expect(rows[1]).toMatchObject({ statusKey: 'status.failed', verdictKey: 'verdict.fail', counts: { pass: 2 }, at: '2026-10-09T10:02:00Z' })
    expect(testSpecHistory(ts({ run_history: [runRow('r', { finished_at: null })] }))[0].at).toBe('2026-10-09T10:00:00Z')
    expect(testSpecHistory(legacy())).toEqual([])
    expect(testSpecHistory(null)).toEqual([])
  })

  it.each([
    ['PASS', 'verdict.pass'],
    ['FAIL', 'verdict.fail'],
    ['BLOCKED', 'verdict.blocked'],
    ['NOT_RUN', 'verdict.not_run'],
    ['MAYBE', 'verdict.other'],
    [null, 'verdict.other'],
  ])('verdict %s -> %s', (overall, key) => {
    expect(testSpecVerdictKey(overall)).toBe(key)
  })

  it.each([
    ['running', 'status.running'],
    ['cancelling', 'status.cancelling'],
    ['passed', 'status.passed'],
    ['failed', 'status.failed'],
    ['cancelled', 'status.cancelled'],
    ['queued', 'status.other'],
    [null, 'status.other'],
  ])('status %s -> %s', (status, key) => {
    expect(testSpecStatusKey(status)).toBe(key)
  })
})

