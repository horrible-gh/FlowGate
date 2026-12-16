import { describe, expect, it } from 'vitest'
import {
  SETTINGS_REPEAT_COUNT_DEFAULT_MAX,
  settingsChoicesRead,
  settingsErrorOf,
  settingsHopOf,
  settingsRead,
  settingsRootRead,
  settingsRunRead,
  settingsSequenceRead,
  toSettingsChoices,
  toSettingsRoot,
  toSettingsRun,
  toSettingsSequence,
} from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'

// The settings tab's reads: the Flow's sequence root from its graph read, the v0.1 sequence rows as the server answers
// them, the run AI and review count choices, and the hop of the live run. Every row keeps the fields it is saved with.

const FLOW = 'test2.default.0017'
const ROOT = 'test2.default.0017.0001-R'

/** Rows as the sequence read answered them on the dev server, notes shortened. */
const RAW_ROWS = [
  { id: 124, item_id: 124, protected: true, source_wp_card_id: null, item_seq: 4, type: 'T', label: '작업지시', doc_class: 'R', sort_order: 3, status: 'done', note: 'T#1 지시', source_doc_id: null, source_revision_no: null, review_count: 0, reviewer_provider_id: null, reviewer_provider_display_name: null, pre_instruction_text: null, pre_instruction_attachment: null, source_freshness: null, source_current_revision_no: null, provider_id: 'aip_zclzvc', provider_display_name: 'Claude Haiku 5.5', provider_registered: true },
  { id: 125, item_id: 125, protected: true, source_wp_card_id: null, item_seq: 5, type: 'TR', label: '작업레포트', doc_class: 'R', sort_order: 4, status: 'pending', note: 'T#1 결과 보고', source_doc_id: null, source_revision_no: null, review_count: 0, reviewer_provider_id: null, reviewer_provider_display_name: null, pre_instruction_text: null, pre_instruction_attachment: null, source_freshness: null, source_current_revision_no: null, provider_id: 'aip_zclzvc', provider_display_name: 'Claude Haiku 5.5', provider_registered: true },
  { id: 126, item_id: 126, protected: false, source_wp_card_id: 'c_t2', item_seq: 6, type: 'T', label: '작업지시', doc_class: 'R', sort_order: 5, status: 'pending', note: 'T#2 지시', source_doc_id: 'test2.default.0017.0003-WP', source_revision_no: 2, review_count: 2, reviewer_provider_id: 'aip_j6bfn4', reviewer_provider_display_name: 'Claude Sonnet 5.5', pre_instruction_text: '먼저 읽을 것', pre_instruction_attachment: { name: 'spec.md', size: 12 }, source_freshness: 'current', source_current_revision_no: 2, provider_id: 'aip_gone', provider_display_name: 'Old AI', provider_registered: false },
]

const SEQUENCE = { doc_id: ROOT, doc_class: 'R', decided: true, sequence_id: 22, note_max_chars: 1000, has_stale_sources: false, stale_source_count: 0, items: RAW_ROWS }

describe('settings API reads', () => {
  it('the root comes from the Flow graph read (ownership block)', async () => {
    const route = apiFake.on('GET /api/v1/flows/:flow/graph', apiFake.ok({
      ok: true, flow_id: FLOW, ownership: { state: 'v01', sequence_root_doc_id: ROOT, graph_revision_no: null, assigned_at: null }, draft: null, latest_revision: null,
    }))
    expect(await settingsRootRead(FLOW)).toEqual({ ownership: 'v01', rootDocId: ROOT })
    expect(route.requests[0]!.path).toBe(`/api/v1/flows/${FLOW}/graph`)
  })

  it('another owner has no root, and a body without ownership is unassigned', () => {
    expect(toSettingsRoot({ ownership: { state: 'graph', sequence_root_doc_id: null } })).toEqual({ ownership: 'graph', rootDocId: null })
    expect(toSettingsRoot({})).toEqual({ ownership: 'unassigned', rootDocId: null })
  })

  it('the sequence of the root: every row with its id, state, settings and the fields sent back', async () => {
    const route = apiFake.on('GET /api/v1/workflow/sequence', apiFake.ok(SEQUENCE))
    const sequence = await settingsSequenceRead(ROOT)
    expect(route.requests[0]!.query).toEqual({ doc_id: ROOT })
    expect(sequence.rootDocId).toBe(ROOT)
    expect(sequence.sequenceId).toBe(22)
    expect(sequence.items.map((row) => [row.itemId, row.itemSeq, row.type, row.status, row.protected])).toEqual([
      [124, 4, 'T', 'done', true],
      [125, 5, 'TR', 'pending', true],
      [126, 6, 'T', 'pending', false],
    ])
    expect(sequence.items[2]).toEqual({
      itemId: 126,
      itemSeq: 6,
      type: 'T',
      label: '작업지시',
      status: 'pending',
      protected: false,
      note: 'T#2 지시',
      sourceDocId: 'test2.default.0017.0003-WP',
      sourceRevisionNo: 2,
      sourceWpCardId: 'c_t2',
      providerId: 'aip_gone',
      providerDisplayName: 'Old AI',
      providerRegistered: false,
      reviewCount: 2,
      reviewerProviderId: 'aip_j6bfn4',
      reviewerProviderDisplayName: 'Claude Sonnet 5.5',
      preInstructionText: '먼저 읽을 것',
      preInstructionAttachment: { name: 'spec.md', size: 12 },
    })
  })

  it('a row without an item id is dropped (it could not be sent back); a body without doc_id is refused', () => {
    expect(toSettingsSequence({ doc_id: ROOT, items: [{ type: 'T' }, RAW_ROWS[0]] }).items.map((row) => row.itemId)).toEqual([124])
    expect(() => toSettingsSequence({ items: [] })).toThrow()
  })

  it('settingsRead: the root first, then its sequence', async () => {
    const graph = apiFake.on('GET /api/v1/flows/:flow/graph', apiFake.ok({ ownership: { state: 'v01', sequence_root_doc_id: ROOT } }))
    const sequenceRoute = apiFake.on('GET /api/v1/workflow/sequence', apiFake.ok(SEQUENCE))
    const sequence = await settingsRead(FLOW)
    expect(graph.requests.map((request) => request.path)).toEqual([`/api/v1/flows/${FLOW}/graph`])
    expect(sequenceRoute.requests.map((request) => request.path)).toEqual(['/api/v1/workflow/sequence'])
    expect(sequence.items).toHaveLength(3)
  })

  it('settingsRead on a Flow without a v0.1 sequence throws a refusal read as not_decided, with no sequence read', async () => {
    const graph = apiFake.on('GET /api/v1/flows/:flow/graph', apiFake.ok({ ownership: { state: 'unassigned', sequence_root_doc_id: null } }))
    const sequenceRoute = apiFake.on('GET /api/v1/workflow/sequence', apiFake.ok(SEQUENCE))
    const refusal = await settingsRead(FLOW).catch((error: unknown) => error)
    expect(settingsErrorOf(refusal).kind).toBe('not_decided')
    expect(graph.requests).toHaveLength(1)
    expect(sequenceRoute.requests).toHaveLength(0)
  })

  it('choices: the providers, the default, and the review counts -1, 0, 1..repeat_count_max (execution_policy)', async () => {
    const route = apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({
      ok: true,
      project: 'test2',
      providers: [{ id: 'aip_tyj3vy', name: 'Claude Opus 5.5', exec_type: 'cli', kind: 'claude' }, { id: 'aip_j6bfn4', name: 'Claude Sonnet 5.5' }, { name: 'no id' }],
      default_provider_id: 'aip_j6bfn4',
      execution_policy: { repeat_count_max: 4, repeat_count_min: 1, repeat_count_hard_max: 30 },
    }))
    const choices = await settingsChoicesRead('test2')
    expect(route.requests[0]!.query).toEqual({ project: 'test2' })
    expect(choices).toEqual({
      providers: [{ id: 'aip_tyj3vy', name: 'Claude Opus 5.5' }, { id: 'aip_j6bfn4', name: 'Claude Sonnet 5.5' }],
      defaultProviderId: 'aip_j6bfn4',
      reviewCounts: [-1, 0, 1, 2, 3, 4],
    })
  })

  it('choices without a policy fall back to the server default ceiling', () => {
    expect(SETTINGS_REPEAT_COUNT_DEFAULT_MAX).toBe(3)
    expect(toSettingsChoices({ providers: [] }).reviewCounts).toEqual([-1, 0, 1, 2, 3])
    expect(toSettingsChoices({ providers: [], execution_policy: { repeat_count_max: 0 } }).reviewCounts).toEqual([-1, 0, 1, 2, 3])
  })

  it('the active run and its hop; a finished or absent run is not active', async () => {
    const route = apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({
      ok: true, run_id: 'r1', status: 'running', mode: 'continuous', group_id: FLOW, doc_ref: ROOT,
      provider: { id: 'aip_tyj3vy', name: 'Claude Opus 5.5' }, hop_item_seq: 6, hop_kind: 'worker', hop_review_count: 2,
      hop_reviewer_provider_id: 'aip_j6bfn4', hop_reviewer_provider_name: 'Claude Sonnet 5.5', active: true,
    }))
    const run = await settingsRunRead(FLOW)
    expect(route.requests[0]!.query).toEqual({ group_id: FLOW })
    expect(run).toEqual({
      active: true,
      hop: { mode: 'continuous', itemSeq: 6, providerId: 'aip_tyj3vy', providerName: 'Claude Opus 5.5', providerSource: null, reviewCount: 2, reviewerProviderId: 'aip_j6bfn4', reviewerProviderName: 'Claude Sonnet 5.5' },
    })
    expect(toSettingsRun({ ok: true, active: false, group_id: FLOW })).toEqual({ active: false, hop: null })
    expect(toSettingsRun({ active: true, status: 'finished' })).toEqual({ active: false, hop: null })
  })

  it('a start answer carries selected_provider_source with the hop', () => {
    expect(
      settingsHopOf({ run_id: 'r2', status: 'running', mode: 'continuous', hop_item_seq: 6, provider: { id: 'aip_gone', name: 'Old AI' }, selected_provider_source: 'stored_sequence', hop_review_count: 2, hop_reviewer_provider_id: 'aip_j6bfn4', hop_reviewer_provider_name: 'Claude Sonnet 5.5' }),
    ).toEqual({ mode: 'continuous', itemSeq: 6, providerId: 'aip_gone', providerName: 'Old AI', providerSource: 'stored_sequence', reviewCount: 2, reviewerProviderId: 'aip_j6bfn4', reviewerProviderName: 'Claude Sonnet 5.5' })
  })
})
