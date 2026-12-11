// The v0.1 sequence of one Flow as the server answers it: its ownership, the rows read and saved with their guards, the AI choices, the group's run and the root document.
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { apiFake, type RecordedRequest, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { selectionOf, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

export const SEQUENCE_FLOW = 'flowgate.v02.0060'
export const SEQUENCE_ROOT = `${SEQUENCE_FLOW}.0001-R`

/** One sequence row as the server sends it. */
export interface SequenceRawRow {
  item_id: number
  item_seq: number
  type: string
  label: string
  status: string
  protected: boolean
  note: string
  source_doc_id: string | null
  source_revision_no: number | null
  source_wp_card_id: string | null
  provider_id: string | null
  provider_display_name: string | null
  provider_registered: boolean | null
  review_count: number
  reviewer_provider_id: string | null
  reviewer_provider_display_name: string | null
  pre_instruction_text: string | null
  pre_instruction_attachment: unknown
}

/** The rows and the group's guards the server holds. */
export interface SequenceState {
  rows: SequenceRawRow[]
  running: boolean
  disposed: boolean
}

/** The body of a sequence save: every row with its item_id and its fields as read, one row's settings changed. */
export interface SequenceSaveBody {
  doc_id: string
  items: Array<Record<string, unknown>>
}

export const saveBodyOf = (request: RecordedRequest): SequenceSaveBody => request.body as SequenceSaveBody

export type SequenceCall = 'sequence' | 'save' | 'run' | 'document'

export interface SequenceSettingsServer {
  /** The rows and guards; a test changes them to change the next answer. */
  readonly state: SequenceState
  readonly graph: RouteHandle
  readonly sequence: RouteHandle
  readonly save: RouteHandle
  readonly choices: RouteHandle
  readonly run: RouteHandle
  readonly document: RouteHandle
  /** The next answer of `call` is `reply`, once or to every later call too. */
  refuse(call: SequenceCall, reply: Reply, times?: 'once' | 'always' | number): void
  /** The next save waits until the returned function is called; that applies it and answers. */
  holdNextSave(): () => void
}

const row = (fields: Partial<SequenceRawRow> & Pick<SequenceRawRow, 'item_id' | 'item_seq' | 'type' | 'label' | 'status'>): SequenceRawRow => ({
  protected: false,
  note: '',
  source_doc_id: null,
  source_revision_no: null,
  source_wp_card_id: null,
  provider_id: null,
  provider_display_name: null,
  provider_registered: null,
  review_count: 0,
  reviewer_provider_id: null,
  reviewer_provider_display_name: null,
  pre_instruction_text: null,
  pre_instruction_attachment: null,
  ...fields,
})

function initialRows(): SequenceRawRow[] {
  return [
    row({ item_id: 124, item_seq: 4, type: 'T', label: '작업지시', status: 'done', protected: true, note: 'T#1 지시', provider_id: 'aip_haiku', provider_display_name: 'Claude Haiku', provider_registered: true }),
    row({ item_id: 125, item_seq: 5, type: 'TR', label: '작업레포트', status: 'pending', protected: true, note: 'T#1 결과', provider_id: 'aip_haiku', provider_display_name: 'Claude Haiku', provider_registered: true }),
    row({
      item_id: 126,
      item_seq: 6,
      type: 'T',
      label: '작업지시',
      status: 'pending',
      note: 'T#2 지시 메모',
      source_doc_id: `${SEQUENCE_FLOW}.0003-WP`,
      source_revision_no: 2,
      source_wp_card_id: 'c_t2',
      provider_id: 'aip_haiku',
      provider_display_name: 'Claude Haiku',
      provider_registered: true,
      review_count: 2,
      reviewer_provider_id: 'aip_sonnet',
      reviewer_provider_display_name: 'Claude Sonnet',
      pre_instruction_text: '먼저 읽을 것',
      pre_instruction_attachment: { name: 'spec.md', size: 12 },
    }),
    row({ item_id: 127, item_seq: 7, type: 'TR', label: '작업레포트', status: 'pending', note: 'T#2 결과' }),
  ]
}

const PROVIDERS = {
  providers: [
    { id: 'aip_opus', name: 'Claude Opus' },
    { id: 'aip_sonnet', name: 'Claude Sonnet' },
    { id: 'aip_haiku', name: 'Claude Haiku' },
  ],
  default_provider_id: 'aip_sonnet',
  execution_policy: { repeat_count_max: 3 },
}

/** The settings one saved item carries. */
const settingsOf = (item: Record<string, unknown>): Partial<SequenceRawRow> => ({
  provider_id: item.provider_id as string | null,
  provider_display_name: item.provider_display_name as string | null,
  review_count: item.review_count as number,
  reviewer_provider_id: item.reviewer_provider_id as string | null,
  reviewer_provider_display_name: item.reviewer_provider_display_name as string | null,
  note: item.note as string,
  pre_instruction_text: item.pre_instruction_text as string | null,
  pre_instruction_attachment: item.pre_instruction_attachment,
})

/**
 * Answer the sequence routes of the Flow: the ownership read, the rows read, the save (guards, echo by item_id, pending rows
 * written again under new ids), the AI choices, the group's run and the root document. Register it before the screen reads.
 */
export function serveSequenceSettings(): SequenceSettingsServer {
  const state: SequenceState = { rows: initialRows(), running: false, disposed: false }
  let nextId = 300
  const refusals = new Map<SequenceCall, { reply: Reply; times: 'once' | 'always' | number }>()
  let holding = false
  let releaseHeld: (() => void) | null = null

  const refusalOf = (call: SequenceCall): Reply | null => {
    const entry = refusals.get(call)
    if (!entry) return null
    if (entry.times === 'once' || entry.times === 1) refusals.delete(call)
    else if (typeof entry.times === 'number') entry.times--
    return entry.reply
  }

  const answerSave = (body: SequenceSaveBody): Reply => {
    const refusal = refusalOf('save')
    if (refusal) return refusal
    if (state.disposed) return httpError(409, { error: 'group_disposed', doc_id: body.doc_id })
    if (state.running) return httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm', run_live: true } })
    const byId = new Map(state.rows.map((stored) => [stored.item_id, stored]))
    for (const [index, item] of body.items.entries()) {
      if (!byId.has(item.item_id as number)) {
        return httpError(409, { error: 'sequence_item_stale', doc_id: body.doc_id, item_index: index, item_id: item.item_id })
      }
    }
    let seq = Math.max(...state.rows.map((stored) => stored.item_seq))
    state.rows = body.items.map((item) => {
      const stored = byId.get(item.item_id as number)!
      if (stored.status !== 'pending') return stored
      if (stored.protected) return { ...stored, ...settingsOf(item) }
      return { ...stored, ...settingsOf(item), item_id: nextId++, item_seq: ++seq }
    })
    return apiFake.ok({ ok: true, doc_id: body.doc_id })
  }

  const graph = apiFake.on('GET /api/v1/flows/:flow/graph', () => apiFake.ok({ ok: true, ownership: { state: 'v01', sequence_root_doc_id: SEQUENCE_ROOT } }))
  const sequence = apiFake.on('GET /api/v1/workflow/sequence', () =>
    refusalOf('sequence') ?? apiFake.ok({ doc_id: SEQUENCE_ROOT, decided: true, sequence_id: 9, items: structuredClone(state.rows) }),
  )
  const save = apiFake.on('PATCH /api/v1/workflow/sequence', (request) => {
    const body = request.body as SequenceSaveBody
    if (!holding) return answerSave(body)
    holding = false
    const gate = apiFake.hold()
    releaseHeld = () => gate.release(answerSave(body))
    return gate.reply
  })
  const choices = apiFake.on('GET /api/v1/ai-invoke/providers', () => apiFake.ok(PROVIDERS))
  const run = apiFake.on('GET /api/v1/ai-invoke/active', (request) =>
    refusalOf('run') ??
    apiFake.ok(state.running ? { active: true, status: 'running', mode: 'continuous', group_id: request.query.group_id } : { ok: true, active: false, group_id: request.query.group_id }),
  )
  const document = apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const docId = decodeURIComponent(request.path.split('/').pop() ?? '')
    return (
      refusalOf('document') ??
      apiFake.ok({ doc_id: docId, group_id: SEQUENCE_FLOW, type_code: 'R', title: docId, status: 'open', doc_review_status: 'approved', group_disposed: state.disposed })
    )
  })

  return {
    state,
    graph,
    sequence,
    save,
    choices,
    run,
    document,
    refuse: (call, reply, times = 'once') => {
      refusals.set(call, { reply, times })
    },
    holdNextSave: () => {
      holding = true
      return () => {
        releaseHeld?.()
        releaseHeld = null
      }
    },
  }
}

// --- The Flow on the Canvas ------------------------------------------------------------------------------

const slotNode = (
  id: string,
  itemId: number,
  itemSeq: number,
  type: string,
  kind: FlowGraphNode['kind'],
  document: FlowGraphNode['document'] = null,
): FlowGraphNode => ({
  id,
  kind,
  title: `${type} 단계`,
  state: document ? 'done' : 'draft',
  docType: type,
  x: 0,
  y: 0,
  document,
  slot: { itemId, itemSeq, order: itemSeq, type, label: type, derivedStatus: document ? 'done' : 'pending', protected: false, sourceWpCardId: null },
})

const ROOT_NODE: FlowGraphNode = {
  id: `doc:${SEQUENCE_ROOT}`,
  kind: 'requirement',
  title: '요구사항',
  state: 'in_progress',
  docType: 'R',
  x: 0,
  y: 0,
  document: { docId: SEQUENCE_ROOT, typeCode: 'R', seq: 1, title: '요구사항', docReviewStatus: 'approved', status: 'open', supersedes: [] },
}
const STARTED_NODE = slotNode(`doc:${SEQUENCE_FLOW}.0004-T`, 124, 4, 'T', 'task', {
  docId: `${SEQUENCE_FLOW}.0004-T`,
  typeCode: 'T',
  seq: 4,
  title: 'T#1',
  docReviewStatus: 'approved',
  status: 'closed',
  supersedes: [],
})
const REPORT_NODE = slotNode('slot_tr1', 125, 5, 'TR', 'task')
const PENDING_NODE = slotNode('slot_t2', 126, 6, 'T', 'task')
const FREE_DOC_NODE: FlowGraphNode = {
  id: `doc:${SEQUENCE_FLOW}.0009-D`,
  kind: 'design',
  title: '자유 설계 문서',
  state: 'in_progress',
  docType: 'D',
  x: 0,
  y: 0,
  document: { docId: `${SEQUENCE_FLOW}.0009-D`, typeCode: 'D', seq: 9, title: '자유 설계 문서', docReviewStatus: 'pending_review', status: 'open', supersedes: [] },
  slot: null,
}

/** The nodes of the sequence Flow: its root, a started step, a step with a report, a pending step and a free document. */
export const SEQUENCE_NODES = {
  root: ROOT_NODE,
  started: STARTED_NODE,
  report: REPORT_NODE,
  pending: PENDING_NODE,
  free: FREE_DOC_NODE,
}

export const SEQUENCE_GRAPH: FlowGraph = {
  flowId: SEQUENCE_FLOW,
  nodes: [ROOT_NODE, STARTED_NODE, REPORT_NODE, PENDING_NODE, FREE_DOC_NODE],
  edges: [],
  ownership: 'v01',
  draft: null,
  viewMode: null,
}

/** A free document of the sequence Flow (no sequence slot) of the given type and kind. */
export function freeDocNode(type: string, kind: string): FlowGraphNode {
  const docId = `${SEQUENCE_FLOW}.0019-${type}`
  return { ...FREE_DOC_NODE, id: `doc:${docId}`, kind: kind as FlowGraphNode['kind'], docType: type, document: { ...FREE_DOC_NODE.document!, docId, typeCode: type }, slot: null }
}

/** The target of a node of the sequence Flow, with fields overridden. */
export function sequenceTarget(node: FlowGraphNode, fields: Partial<InspectorTarget> = {}): InspectorTarget {
  return { ...targetOf(selectionOf(SEQUENCE_GRAPH, node.id)), ...fields }
}

/** The same node after the Canvas was read again: its slot names the row's new id. */
export function movedTarget(node: FlowGraphNode, itemId: number): InspectorTarget {
  const target = sequenceTarget(node)
  return { ...target, slot: { ...target.slot!, itemId } }
}
