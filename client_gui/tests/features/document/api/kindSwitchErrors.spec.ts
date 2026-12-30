import { describe, expect, it } from 'vitest'
import { kindSwitchErrorOf, kindSwitchRefusalKind, type KindSwitchErrorKind } from '@/features/document'

// What a refused kind switch means: the converter's and the route guards' detail strings, the mutation policy
// envelope, the engine router's flat 409 codes, and the judged refusal codes of the switch preview.

const FLOW = 'flowgate.v02.0050'
const ROOT_R = `${FLOW}.0001-R`
const ROOT_B = `${FLOW}.0001-B`

const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })

describe('kindSwitchErrorOf — what a refused switch means', () => {
  const rows: readonly [string, unknown, KindSwitchErrorKind, number | null, string | null][] = [
    ['409 flow_owned_by_graph (Graph Flow)', axiosError(409, { error: 'flow_owned_by_graph', doc_id: ROOT_R, group_id: FLOW, graph_revision_no: 1 }), 'graph', 409, 'flow_owned_by_graph'],
    ['409 flow_ownership_conflict', axiosError(409, { error: 'flow_ownership_conflict', doc_id: ROOT_R, group_id: FLOW, graph_revision_no: 1 }), 'ownership_conflict', 409, 'flow_ownership_conflict'],
    ['409 decision taken (a v0.1 sequence)', axiosError(409, { detail: 'Cannot convert root type after the workflow decision was taken.' }), 'decided', 409, null],
    ['409 child documents', axiosError(409, { detail: 'Cannot convert root type: child documents already reference it.' }), 'children', 409, null],
    ['409 target id exists', axiosError(409, { detail: `Target doc_id already exists: ${ROOT_B}.` }), 'collision', 409, null],
    ['409 conversion failed', axiosError(409, { detail: 'Conversion failed: boom' }), 'conflict', 409, null],
    ['422 not a root', axiosError(422, { detail: `Only workflow root documents (R/B) can be converted; ${FLOW}.0002-N is N.` }), 'invalid', 422, null],
    ['422 body validation', axiosError(422, { detail: [{ loc: ['body', 'new_type'], msg: 'bad' }] }), 'invalid', 422, null],
    ['404', axiosError(404, { detail: `Document not found: ${ROOT_R}` }), 'not_found', 404, null],
    ['409 group disposed', axiosError(409, { detail: 'Modification not allowed: the group has been disposed.' }), 'disposed', 409, null],
    ['423 mutation policy (AI run owns the group)', axiosError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'locked', run_live: true } }), 'running', 423, 'GROUP_AI_RUN_LOCKED'],
    ['409 run_in_progress', axiosError(409, { code: 'run_in_progress' }), 'running', 409, 'run_in_progress'],
    ['403', axiosError(403, { detail: 'Forbidden' }), 'forbidden', 403, null],
    ['400', axiosError(400, { detail: 'bad' }), 'invalid', 400, null],
    ['500', axiosError(500, { detail: 'oops' }), 'other', 500, null],
    ['no answer', { isAxiosError: true, message: 'Network Error' }, 'network', null, null],
    ['not an http error', new Error('boom'), 'other', null, null],
  ]

  it.each(rows)('%s', (_label, error, kind, status, code) => {
    expect(kindSwitchErrorOf(error)).toEqual({ kind, status, code })
  })
})

describe('kindSwitchErrorOf — conversion refusal codes', () => {
  const rows: readonly [string, KindSwitchErrorKind][] = [
    ['root_superseded', 'superseded'],
    ['root_body_unreadable', 'body_unreadable'],
    ['front_matter_identity_unsafe', 'identity_unsafe'],
    ['attachment_target_rows_exist', 'attachment'],
    ['attachment_path_unsafe', 'attachment'],
    ['attachments_changed', 'attachment'],
    ['attachment_target_exists', 'attachment'],
    ['attachment_copy_mismatch', 'attachment'],
    ['flow_ai_running', 'running'],
    ['flow_test_running', 'test_running'],
    ['flow_merging', 'merging'],
    ['flow_question_open', 'question_open'],
    ['root_not_start_card', 'invalid'],
  ]

  it.each(rows)('409 %s -> %s', (code, kind) => {
    expect(kindSwitchErrorOf(axiosError(409, { error: code, detail: 'x', doc_id: ROOT_R }))).toEqual({ kind, status: 409, code })
  })

  it('every judged refusal code has the reason the switch preview names', () => {
    const table: Record<string, KindSwitchErrorKind> = {
      invalid_target_type: 'invalid', not_found: 'not_found', not_root: 'invalid', group_disposed: 'disposed',
      group_ai_running: 'running', flow_owned_by_graph: 'graph', flow_ownership_conflict: 'ownership_conflict',
      decision_taken: 'decided', root_superseded: 'superseded', target_id_exists: 'collision',
      attachment_target_rows_exist: 'attachment', root_body_unreadable: 'body_unreadable',
      front_matter_identity_unsafe: 'identity_unsafe',
      flow_ai_running: 'running', flow_test_running: 'test_running', flow_merging: 'merging', flow_question_open: 'question_open',
      root_not_start_card: 'invalid',
    }
    for (const [code, kind] of Object.entries(table)) expect(kindSwitchRefusalKind(code), code).toBe(kind)
    expect(kindSwitchRefusalKind('something_new')).toBe('other')
  })
})
