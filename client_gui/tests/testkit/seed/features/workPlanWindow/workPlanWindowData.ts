// A work plan read answer for the edit window: a design sheet already started, two work sets (one with a review and a
// pre-instruction, one on an AI that is no longer registered), a test set whose result the server builds, and fields the window
// has no control for (provider candidates, a top-level extension field, an attachment reference) that a save must keep.
// The route is `GET /api/v1/documents/:doc/work-plan`.
export const PLAN_FLOW = 'flowgate.v02.0072'
export const PLAN_DOC = `${PLAN_FLOW}.0006-WP`

/** One step of a plan with the given fields over the defaults of a human-made single step. */
export function planStep(fields: Record<string, unknown>): Record<string, unknown> {
  return {
    key: '',
    card_id: null,
    type: '',
    ordinal: 1,
    pair_key: null,
    pair_role: 'single',
    provider_id: null,
    provider_display_name: null,
    note: null,
    review_count: 0,
    reviewer_provider_id: null,
    reviewer_provider_display_name: null,
    pre_instruction_text: null,
    pre_instruction_attachment: null,
    locked: false,
    locked_reason: null,
    origin: 'human',
    ...fields,
  }
}

export function planBody(): Record<string, unknown> {
  return {
    wp_version: 2,
    binding: 'advisory',
    counted_types: ['DS', 'D', 'P', 'L', 'DB', 'N', 'T', 'T2', 'TS'],
    quantities: {
      DS: { unit: 'sheet', count: 0 },
      D: { unit: 'sheet', count: 1 },
      P: { unit: 'sheet', count: 0 },
      L: { unit: 'sheet', count: 0 },
      DB: { unit: 'sheet', count: 0 },
      N: { unit: 'set', count: 0 },
      T: { unit: 'set', count: 2 },
      'T2': { unit: 'set', count: 0 },
      TS: { unit: 'set', count: 1 },
    },
    provider_candidates: [{ provider_id: 'aip_old', display_name: 'Old AI', group_label: null }],
    defaults: { provider_id: 'aip_opus', note: '기본 메모' },
    x_origin_note: { kept: true },
    steps: [
      planStep({ key: 'D#1', card_id: 'c_d1', type: 'D', ordinal: 1, pair_role: 'single', provider_id: 'aip_opus', provider_display_name: 'Opus', note: '설계' }),
      planStep({
        key: 'T#1',
        card_id: 'c_t1',
        type: 'T',
        ordinal: 1,
        pair_key: 'TR#1',
        pair_role: 'instruction',
        provider_id: null,
        review_count: 1,
        reviewer_provider_id: 'aip_sonnet',
        reviewer_provider_display_name: 'Sonnet',
        pre_instruction_text: '사전 지시',
        pre_instruction_attachment: { doc_id: PLAN_DOC, filename: 'r_1.txt', original_filename: 'brief.txt', content_sha256: 'a'.repeat(64) },
      }),
      planStep({ key: 'TR#1', card_id: 'c_t1', type: 'TR', ordinal: 1, pair_key: 'T#1', pair_role: 'result', provider_id: 'aip_opus', provider_display_name: 'Opus' }),
      planStep({ key: 'T#2', card_id: 'c_t2', type: 'T', ordinal: 2, pair_key: 'TR#2', pair_role: 'instruction', provider_id: 'aip_old', provider_display_name: 'Old AI' }),
      planStep({ key: 'TR#2', card_id: 'c_t2', type: 'TR', ordinal: 2, pair_key: 'T#2', pair_role: 'result' }),
      planStep({ key: 'TS#1', card_id: 'c_ts1', type: 'TS', ordinal: 1, pair_key: 'TSR#1', pair_role: 'instruction', provider_id: 'aip_sonnet', provider_display_name: 'Sonnet' }),
      planStep({ key: 'TSR#1', card_id: 'c_ts1', type: 'TSR', ordinal: 1, pair_key: 'TS#1', pair_role: 'result', locked: true, locked_reason: 'server_assembled', origin: 'system' }),
    ],
  }
}

/** The whole read answer; `over` replaces fields of it (`body` replaces the plan body). */
export function planReadAnswer(over: Record<string, unknown> = {}): Record<string, unknown> {
  const body = (over.body as Record<string, unknown> | undefined) ?? planBody()
  return {
    ok: true,
    doc_id: PLAN_DOC,
    doc_type: 'WP',
    title: '작업계획 — 설계 1장 · 작업 2세트',
    group_id: PLAN_FLOW,
    status: 'open',
    doc_review_status: 'pending_review',
    editable: true,
    edit_locked_reason: null,
    revision_no: 2,
    body,
    registered_providers: [
      { id: 'aip_opus', name: 'Opus', group_label: null },
      { id: 'aip_sonnet', name: 'Sonnet', group_label: null },
    ],
    step_execution_status: [{ step_key: 'D#1', card_id: 'c_d1', started: true }],
    review_count_choices: [0, 1, 2, 3, -1],
    limits: { note_max_chars: 200, pre_instruction_text_max_chars: 20000, pre_instruction_attachment_max_bytes: 1048576 },
    ...over,
  }
}

/**
 * The plan with a design instruction sheet first and an apply instruction set between the two work sets: two document types
 * the window does not draw, carrying values and an extension field that every save must keep as they are.
 * The cards in order are c_ds1, c_d1, c_t1, c_t21, c_t2, c_ts1, and the window shows c_d1, c_t1, c_t2, c_ts1.
 */
export function hiddenPlanBody(): Record<string, unknown> {
  const body = planBody() as Record<string, any>
  body.quantities.DS = { unit: 'sheet', count: 1 }
  body.quantities['T2'] = { unit: 'set', count: 1 }
  const [firstDesign, firstWork, firstResult, ...rest] = body.steps
  body.steps = [
    planStep({ key: 'DS#1', card_id: 'c_ds1', type: 'DS', ordinal: 1, pair_role: 'single', note: '설계 지시', x_hidden: { kept: true } }),
    firstDesign,
    firstWork,
    firstResult,
    planStep({
      key: 'T2#1',
      card_id: 'c_t21',
      type: 'T2',
      ordinal: 1,
      pair_key: 'TR2#1',
      pair_role: 'instruction',
      provider_id: 'aip_sonnet',
      provider_display_name: 'Sonnet',
      review_count: 2,
      reviewer_provider_id: 'aip_opus',
      reviewer_provider_display_name: 'Opus',
      pre_instruction_text: '반영 사전 지시',
    }),
    planStep({ key: 'TR2#1', card_id: 'c_t21', type: 'TR2', ordinal: 1, pair_key: 'T2#1', pair_role: 'result' }),
    ...rest,
  ]
  return body
}

/** The steps of the types the window does not draw, in order. */
export function hiddenSteps(body: Record<string, any>): Array<Record<string, unknown>> {
  return (body.steps as Array<Record<string, unknown>>).filter(
    (candidate) => ['DS', 'T2', 'TR2'].includes(candidate.type as string) && !(candidate.type === 'DS' && candidate.pair_role === 'instruction'),
  )
}
