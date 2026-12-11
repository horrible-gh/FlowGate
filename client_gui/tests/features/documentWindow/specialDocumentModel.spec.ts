// The special views' pure rules: a document type is shown by its name, the work plan's cards and Step labels, the test marks and flags, and the test-spec helpers.
import { describe, expect, it } from 'vitest'
import { toTestSpecDocument, toWorkPlanDocument } from '@/features/document'
import { documentTypeNameKey, testCategoryKey, testDocumentFlags, testDocumentStructured, testGateMark, testModeMark, testResultByCase, testVerdictMark, workPlanQuantityNameKey, workPlanSheetCards } from '@/features/documentWindow/specialDocumentModel'


const step = (key: string, fields: Record<string, unknown> = {}) => {
  const [type, ordinal] = key.split('#')
  return { key, card_id: key, type, ordinal: Number(ordinal), pair_key: null, pair_role: 'single', provider_id: null, review_count: 0, locked: false, ...fields }
}

describe('document type names', () => {
  it('every work plan Step type has a name; anything else is just a document', () => {
    for (const code of ['DS', 'D', 'P', 'L', 'DB', 'N', 'NR', 'T', 'TR', 'T2', 'TR2', 'TS', 'TSR']) expect(documentTypeNameKey(code)).toBe(`types.${code}`)
    expect(documentTypeNameKey('tr')).toBe('types.TR')
    for (const code of ['X', '', null]) expect(documentTypeNameKey(code)).toBe('types.other')
  })

  it('a set box is named after its set, a sheet box after its type', () => {
    expect(workPlanQuantityNameKey({ type: 'T', unit: 'set' })).toBe('work_plan.sets.T')
    expect(workPlanQuantityNameKey({ type: 'TS', unit: 'set' })).toBe('work_plan.sets.TS')
    expect(workPlanQuantityNameKey({ type: 'D', unit: 'sheet' })).toBe('types.D')
    expect(workPlanQuantityNameKey({ type: 'T', unit: null })).toBe('types.T')
    expect(workPlanQuantityNameKey({ type: 'Z', unit: 'set' })).toBe('types.other')
  })
})

describe('workPlanSheetCards', () => {
  const doc = toWorkPlanDocument({
    doc_id: 'wp',
    body: {
      counted_types: ['D', 'P', 'T', 'TS'],
      quantities: { D: { count: 2, unit: 'sheet' }, P: { count: 1, unit: 'sheet' }, T: { count: 1, unit: 'set' }, TS: { count: 1, unit: 'set' } },
      steps: [
        step('D#1', { provider_id: 'claude', note: '화면', review_count: 2 }),
        step('D#2'),
        step('P#1', { pre_instruction_text: '지시' }),
        step('T#1', { pair_key: 'TR#1', pair_role: 'instruction', provider_id: 'codex', review_count: -1, pre_instruction_text: '지시' }),
        step('TR#1', { card_id: 'T#1', pair_key: 'T#1', pair_role: 'result', provider_id: 'codex', pre_instruction_text: '무시' }),
        step('TS#1', { pair_key: 'TSR#1', pair_role: 'instruction' }),
        step('TSR#1', { card_id: 'TS#1', pair_key: 'TS#1', pair_role: 'result', locked: true, note: '안 보임', review_count: 3 }),
      ],
    },
    assignment_summary: [
      { provider_id: 'claude', display_name: 'Claude', step_count: 1 },
      { provider_id: 'codex', display_name: 'Codex', step_count: 2 },
    ],
    step_execution_status: [{ step_key: 'TR#1', card_id: 'T#1', started: true }],
  })

  it('one card per single Step or instruction / result pair, rows numbered over the whole plan', () => {
    const cards = workPlanSheetCards(doc)
    expect(cards.map((card) => [card.cardId, card.started, card.rows.map((row) => `${row.no}:${row.key}`)])).toEqual([
      ['D#1', false, ['1:D#1']],
      ['D#2', false, ['2:D#2']],
      ['P#1', false, ['3:P#1']],
      ['T#1', true, ['4:T#1', '5:TR#1']],
      ['TS#1', false, ['6:TS#1', '7:TSR#1']],
    ])
  })

  it('the place label: n/total for a counted sheet type, n for a single sheet, nsets for a set (result reads its pair)', () => {
    const rows = workPlanSheetCards(doc).flatMap((card) => card.rows)
    expect(rows.map((row) => row.place)).toEqual([
      { key: 'work_plan.sheet_of', n: 1, total: 2 },
      { key: 'work_plan.sheet_of', n: 2, total: 2 },
      { key: 'work_plan.sheet', n: 1 },
      { key: 'work_plan.set', n: 1 },
      { key: 'work_plan.set', n: 1 },
      { key: 'work_plan.set', n: 1 },
      { key: 'work_plan.set', n: 1 },
    ])
  })

  it('provider, review, note and pre-instruction; a result row has no pre-instruction, a server-assembled row nothing', () => {
    const rows = workPlanSheetCards(doc).flatMap((card) => card.rows)
    expect(rows.map((row) => [row.key, row.providerName, row.reviewCount, row.note, row.hasInstruction, row.result, row.locked])).toEqual([
      ['D#1', 'Claude', 2, '화면', false, false, false],
      ['D#2', null, 0, null, false, false, false],
      ['P#1', null, 0, null, true, false, false],
      ['T#1', 'Codex', -1, null, true, false, false],
      ['TR#1', 'Codex', 0, null, false, true, false],
      ['TS#1', null, 0, null, false, false, false],
      ['TSR#1', null, 0, null, false, true, true],
    ])
    expect(workPlanSheetCards(null)).toEqual([])
  })
})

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

