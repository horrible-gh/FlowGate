import { describe, expect, it } from 'vitest'
import { settingsErrorOf, settingsSavePayload, settingsSave, toSettingsSequence, type SettingsRow } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// Saving the sequence: PATCH /api/v1/workflow/sequence carries every row back with its item id and the fields as read,
// with only one row's settings changed; a refused save is thrown as it is and read as kind, status and code.

const ROOT = 'test2.default.0017.0001-R'

const RAW_ROWS = [
  { id: 124, item_id: 124, protected: true, source_wp_card_id: null, item_seq: 4, type: 'T', label: '작업지시', doc_class: 'R', sort_order: 3, status: 'done', note: 'T#1 지시', source_doc_id: null, source_revision_no: null, review_count: 0, reviewer_provider_id: null, reviewer_provider_display_name: null, pre_instruction_text: null, pre_instruction_attachment: null, source_freshness: null, source_current_revision_no: null, provider_id: 'aip_zclzvc', provider_display_name: 'Claude Haiku 5.5', provider_registered: true },
  { id: 125, item_id: 125, protected: true, source_wp_card_id: null, item_seq: 5, type: 'TR', label: '작업레포트', doc_class: 'R', sort_order: 4, status: 'pending', note: 'T#1 결과 보고', source_doc_id: null, source_revision_no: null, review_count: 0, reviewer_provider_id: null, reviewer_provider_display_name: null, pre_instruction_text: null, pre_instruction_attachment: null, source_freshness: null, source_current_revision_no: null, provider_id: 'aip_zclzvc', provider_display_name: 'Claude Haiku 5.5', provider_registered: true },
  { id: 126, item_id: 126, protected: false, source_wp_card_id: 'c_t2', item_seq: 6, type: 'T', label: '작업지시', doc_class: 'R', sort_order: 5, status: 'pending', note: 'T#2 지시', source_doc_id: 'test2.default.0017.0003-WP', source_revision_no: 2, review_count: 2, reviewer_provider_id: 'aip_j6bfn4', reviewer_provider_display_name: 'Claude Sonnet 5.5', pre_instruction_text: '먼저 읽을 것', pre_instruction_attachment: { name: 'spec.md', size: 12 }, source_freshness: 'current', source_current_revision_no: 2, provider_id: 'aip_gone', provider_display_name: 'Old AI', provider_registered: false },
]

const rows = (): SettingsRow[] => toSettingsSequence({ doc_id: ROOT, sequence_id: 22, items: RAW_ROWS }).items.slice()

describe('settings API saving', () => {
  it('the payload holds every row with its item_id and its fields as read', () => {
    const payload = settingsSavePayload(rows())
    expect(payload.map((item) => item.item_id)).toEqual([124, 125, 126])
    expect(payload[2]).toEqual({
      item_id: 126,
      type: 'T',
      label: '작업지시',
      note: 'T#2 지시',
      source_doc_id: 'test2.default.0017.0003-WP',
      source_revision_no: 2,
      source_wp_card_id: 'c_t2',
      provider_id: 'aip_gone',
      provider_display_name: 'Old AI',
      review_count: 2,
      reviewer_provider_id: 'aip_j6bfn4',
      reviewer_provider_display_name: 'Claude Sonnet 5.5',
      pre_instruction_text: '먼저 읽을 것',
      pre_instruction_attachment: { name: 'spec.md', size: 12 },
    })
    // Only fields the PATCH row knows go back (no status / freshness / registered flags).
    expect(Object.keys(payload[0]!).sort()).toEqual(
      ['item_id', 'type', 'label', 'note', 'source_doc_id', 'source_revision_no', 'source_wp_card_id', 'provider_id', 'provider_display_name', 'review_count', 'reviewer_provider_id', 'reviewer_provider_display_name', 'pre_instruction_text', 'pre_instruction_attachment'].sort(),
    )
  })

  it('one row takes the new settings; every other row and every other field of that row stays as read', () => {
    const before = settingsSavePayload(rows())
    const after = settingsSavePayload(rows(), {
      itemId: 125,
      values: { providerId: 'aip_tyj3vy', providerDisplayName: 'Claude Opus 5.5', reviewCount: -1, reviewerProviderId: null, reviewerProviderDisplayName: 'stale name' },
    })
    expect(after[0]).toEqual(before[0])
    expect(after[2]).toEqual(before[2])
    expect(after[1]).toEqual({
      ...before[1],
      provider_id: 'aip_tyj3vy',
      provider_display_name: 'Claude Opus 5.5',
      review_count: -1,
      reviewer_provider_id: null,
      // A display name never goes without its AI (the server refuses that pair).
      reviewer_provider_display_name: null,
    })
  })

  it('a default run AI goes without a name, whatever name the values hold', () => {
    const payload = settingsSavePayload(rows(), {
      itemId: 126,
      values: { providerId: null, providerDisplayName: 'stale run AI', reviewCount: 1, reviewerProviderId: 'aip_tyj3vy', reviewerProviderDisplayName: 'Claude Opus 5.5' },
    })
    expect(payload[2]).toMatchObject({ provider_id: null, provider_display_name: null, reviewer_provider_id: 'aip_tyj3vy', reviewer_provider_display_name: 'Claude Opus 5.5' })
  })

  it('settingsSave PATCHes the root with that payload', async () => {
    const route = apiFake.on('PATCH /api/v1/workflow/sequence', apiFake.ok({ doc_id: ROOT, updated: 1 }))
    const result = await settingsSave(ROOT, rows(), {
      itemId: 126,
      values: { providerId: null, providerDisplayName: null, reviewCount: 0, reviewerProviderId: null, reviewerProviderDisplayName: null },
    })
    expect(route.requests).toHaveLength(1)
    expect(route.requests[0]!.path).toBe('/api/v1/workflow/sequence')
    const body = route.requests[0]!.body as { doc_id: string; items: Record<string, unknown>[] }
    expect(body.doc_id).toBe(ROOT)
    expect(body.items).toHaveLength(3)
    expect(body.items[2]).toMatchObject({ item_id: 126, provider_id: null, provider_display_name: null, review_count: 0, note: 'T#2 지시', pre_instruction_text: '먼저 읽을 것' })
    expect(result.rootDocId).toBe(ROOT)
  })

  it('a refusal is thrown as it is', async () => {
    apiFake.on('PATCH /api/v1/workflow/sequence', httpError(409, { error: 'sequence_item_stale', doc_id: ROOT, item_index: 2, item_id: 126 }))
    await expect(settingsSave(ROOT, rows(), { itemId: 126, values: rows()[2]! })).rejects.toMatchObject({
      response: { status: 409, data: { error: 'sequence_item_stale' } },
    })
  })
})

describe('settings API refusals', () => {
  const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })

  it.each([
    ['409 group_disposed', axiosError(409, { error: 'group_disposed', doc_id: ROOT }), 'disposed'],
    ['423 GROUP_AI_RUN_LOCKED', axiosError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm', run_live: true } }), 'running'],
    ['409 run_in_progress', axiosError(409, { code: 'run_in_progress', message: 'm' }), 'running'],
    ['409 flow_owned_by_graph', axiosError(409, { error: 'flow_owned_by_graph', doc_id: ROOT, group_id: 'test2.default.0017', graph_revision_no: 2 }), 'owner'],
    ['409 flow_ownership_conflict', axiosError(409, { error: 'flow_ownership_conflict', doc_id: ROOT }), 'owner'],
    ['409 sequence_item_stale', axiosError(409, { error: 'sequence_item_stale', item_id: 126 }), 'stale'],
    ['409 protected_row_modified', axiosError(409, { error: 'protected_row_modified', item_id: 125, fields: ['type'] }), 'stale'],
    ['409 protected_row_echo_ambiguous', axiosError(409, { error: 'protected_row_echo_ambiguous' }), 'stale'],
    ['409 sequence_changed', axiosError(409, { error: 'sequence_changed' }), 'stale'],
    ['400 sequence_not_decided', axiosError(400, { error: 'sequence_not_decided', doc_id: ROOT }), 'not_decided'],
    ['422 note_too_long', axiosError(422, { error: 'note_too_long', max: 1000, length: 1200 }), 'invalid'],
    ['422 invalid_sequence_item', axiosError(422, { error: 'invalid_sequence_item', detail: 'provider_id_format_invalid', item_index: 1 }), 'invalid'],
    ['403', axiosError(403, { error: 'workflow_sequence_edit_token_mismatch' }), 'forbidden'],
    ['404 doc_not_found', axiosError(404, { error: 'doc_not_found', doc_id: ROOT }), 'not_found'],
    ['500', axiosError(500, { error: 'internal_error', detail: 'x' }), 'other'],
    ['no answer', { isAxiosError: true, message: 'Network Error' }, 'network'],
  ])('%s -> %s', (_label, error, kind) => {
    expect(settingsErrorOf(error).kind).toBe(kind)
  })

  it('reads the code and the status only', () => {
    expect(settingsErrorOf(axiosError(409, { error: 'sequence_item_stale', message: '다른 문구' }))).toEqual({ kind: 'stale', status: 409, code: 'sequence_item_stale' })
  })
})
