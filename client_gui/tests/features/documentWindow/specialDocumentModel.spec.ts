// The special views' pure rules: the test marks and flags, and the test-spec helpers.
import { describe, expect, it } from 'vitest'
import { toTestSpecDocument } from '@/features/document'
import { testCategoryKey, testDocumentFlags, testDocumentStructured, testGateMark, testModeMark, testResultByCase, testVerdictMark } from '@/features/documentWindow/specialDocumentModel'


describe('test marks', () => {
  it('a verdict is a glyph and a tone; anything else reads as not run', () => {
    expect(testVerdictMark('PASS')).toEqual({ glyph: '✓', tone: 'success', key: 'test.verdict.PASS' })
    expect(testVerdictMark('fail')).toMatchObject({ tone: 'danger', key: 'test.verdict.FAIL' })
    expect(testVerdictMark('BLOCKED')).toMatchObject({ tone: 'warning' })
    for (const value of ['NOT_RUN', 'weird', null, undefined]) expect(testVerdictMark(value).key).toBe('test.verdict.NOT_RUN')
  })

  it('mode and category show only known values (no raw value on screen)', () => {
    expect(testModeMark('automated')).toMatchObject({ glyph: '⚙', key: 'test.mode.automated' })
    expect(testModeMark('manual')?.key).toBe('test.mode.manual')
    expect(testModeMark('external')?.key).toBe('test.mode.external')
    expect(testModeMark('robot')).toBeNull()
    expect(testCategoryKey('boundary')).toBe('test.category.boundary')
    expect(testCategoryKey('other')).toBeNull()
    expect(testCategoryKey(null)).toBeNull()
    expect(testGateMark(true)).toMatchObject({ tone: 'success', key: 'test.gate_passed' })
    expect(testGateMark(false)).toMatchObject({ tone: 'danger', key: 'test.gate_blocked' })
  })

  const ts = (fields: Record<string, unknown> = {}) => toTestSpecDocument({ kind: 'TS', doc_id: 'ts', contract_version: 2, ...fields })

  it('flags replace the v0.1 bands: a live run (progress) first, else a stale or unchecked result; errors, unmapped, conflicts', () => {
    expect(testDocumentFlags(ts())).toEqual([])
    const live = testDocumentFlags(ts({ active_run: { run_id: 'r', case_total: 4 }, progress: { automated_total: 3, automated_completed: 1 }, basis_valid: false }))
    expect(live.map((flag) => [flag.mark.key, flag.text, flag.params])).toEqual([['test.running', '1/3', { done: 1, total: 3 }]])
    expect(testDocumentFlags(ts({ basis_valid: false })).map((flag) => flag.mark.key)).toEqual(['test.stale'])
    expect(testDocumentFlags(ts({ basis_verdict: { state: 'unchecked', reasons: [] } })).map((flag) => flag.mark.key)).toEqual(['test.unchecked'])
    const many = testDocumentFlags(
      ts({ errors: [{ code: 'x', message: 'm' }], latest_result: { run_id: 'r', unmapped: [{}, {}], conflicts: [{ case_id: 'C' }] } }),
    )
    expect(many.map((flag) => [flag.mark.key, flag.text])).toEqual([
      ['test.spec_errors', 1],
      ['test.unmapped', 2],
      ['test.conflicts', 1],
    ])
    expect(testDocumentFlags(null)).toEqual([])
  })

  it('only a specification TS / TSR is shown structured', () => {
    expect(testDocumentStructured(ts())).toBe(true)
    expect(testDocumentStructured(toTestSpecDocument({ kind: 'TSR', doc_id: 'r', contract_version: 2 }))).toBe(true)
    expect(testDocumentStructured(ts({ contract_version: 1 }))).toBe(false)
    expect(testDocumentStructured(ts({ contract_version: null }))).toBe(false)
    expect(testDocumentStructured(toTestSpecDocument({ kind: 'V', doc_id: 'v', contract_version: 2 }))).toBe(false)
    expect(testDocumentStructured(null)).toBe(false)
  })

  it('result rows by Case id', () => {
    const rows = ts({ effective_result: { summary: { overall: 'PASS' }, cases: [{ case_id: 'C-1', status: 'PASS' }] } }).rows
    expect(testResultByCase(rows).get('C-1')?.status).toBe('PASS')
    expect(testResultByCase(rows).has('C-2')).toBe(false)
  })
})

