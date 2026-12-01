import type { SelectOption } from '@/components/ui/Select.vue'
import { DEFAULT_PALETTE_ITEMS } from '@/features/designer/palette/paletteCatalog'
import { unitOf } from './workPlanCards'
import { clone, instructionTypeOf, type WorkPlanEditBody, type WorkPlanEditQuantity, type WorkPlanEditStep } from './workPlanDraft'

// --- Type icons -----------------------------------------------------------------------------------

export interface WorkPlanTypeIcon {
  /** A Palette glyph key (designer/palette/paletteIcons.ts paletteIconPath). */
  readonly icon: string
  /** The Palette accent of the type, or null (no Palette item: the window's muted color). */
  readonly accent: string | null
}

/**
 * The icon of a Step type as the Designer Palette draws it (DEFAULT_PALETTE_ITEMS, no table of its own); a result
 * type (NR / TR / TR2 / TSR) is the `file` glyph in its instruction's accent, a type with no Palette item `document`.
 */
export function workPlanTypeIcon(type: string): WorkPlanTypeIcon {
  const instruction = instructionTypeOf(type)
  const item = DEFAULT_PALETTE_ITEMS.find((entry) => entry.docType === instruction)
  if (instruction !== type) return { icon: 'file', accent: item?.accent ?? null }
  return item ? { icon: item.icon, accent: item.accent } : { icon: 'document', accent: null }
}

/** The Step's place among its type (v0.1 stepDocParts): n/total sheets, n sheet, or the n-th set. */
export function stepPlace(body: WorkPlanEditBody, step: WorkPlanEditStep): { key: 'sheet_of' | 'sheet' | 'set'; n: number; total: number } {
  const own = body.quantities[step.type]
  if (own && unitOf(body, step.type) === 'sheet') {
    return own.count <= 1 ? { key: 'sheet', n: step.ordinal, total: own.count } : { key: 'sheet_of', n: step.ordinal, total: own.count }
  }
  return { key: 'set', n: step.ordinal, total: 0 }
}

// --- The read view ----------------------------------------------------------------------------------------

export interface WorkPlanProvider {
  readonly id: string
  readonly name: string
}

export interface WorkPlanEditView {
  readonly docId: string
  readonly title: string | null
  readonly revisionNo: number
  readonly docReviewStatus: string | null
  readonly editable: boolean
  /** `final_approved` | `status` | null. */
  readonly editLockedReason: string | null
  /** The project's registered AIs read with the body (registered_providers), or null when the answer has none. */
  readonly registered: readonly WorkPlanProvider[] | null
  /** Card ids the workflow already started (pinned: no move, no removal). */
  readonly startedCardIds: ReadonlySet<string>
  /** The review counts the server takes (0 none, -1 until approved, n times). */
  readonly reviewCountChoices: readonly number[]
  readonly noteMaxChars: number
  readonly preInstructionMaxChars: number
  readonly attachmentMaxBytes: number
  readonly body: WorkPlanEditBody
}

const rec = (value: unknown): Record<string, unknown> => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {})
const str = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const num = (value: unknown, fallback: number): number => (typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : fallback)

/** The body as the window edits it: the fields it reads are given a shape, everything else stays as sent. */
export function editBodyOf(raw: unknown): WorkPlanEditBody {
  const body = clone(rec(raw)) as Record<string, unknown>
  const defaults = rec(body.defaults)
  return {
    ...body,
    wp_version: typeof body.wp_version === 'number' ? body.wp_version : 2,
    binding: typeof body.binding === 'string' ? body.binding : 'advisory',
    counted_types: Array.isArray(body.counted_types) ? body.counted_types.filter((item): item is string => typeof item === 'string') : [],
    quantities: rec(body.quantities) as Record<string, WorkPlanEditQuantity>,
    provider_candidates: Array.isArray(body.provider_candidates) ? (body.provider_candidates as Array<Record<string, unknown>>) : [],
    defaults: { ...defaults, provider_id: str(defaults.provider_id), note: typeof defaults.note === 'string' ? defaults.note : '' },
    steps: Array.isArray(body.steps) ? (body.steps as WorkPlanEditStep[]) : [],
  }
}

/** The read answer of `GET …/work-plan` as the edit window uses it. */
export function toWorkPlanEditView(raw: unknown): WorkPlanEditView {
  const data = rec(raw)
  const limits = rec(data.limits)
  const started = new Set<string>()
  for (const entry of Array.isArray(data.step_execution_status) ? data.step_execution_status : []) {
    const row = rec(entry)
    if (row.started === true && typeof row.card_id === 'string') started.add(row.card_id)
  }
  const registered = Array.isArray(data.registered_providers)
    ? data.registered_providers.flatMap((entry) => {
      const row = rec(entry)
      const id = str(row.id)
      return id ? [{ id, name: str(row.name) ?? id }] : []
    })
    : null
  const choices = Array.isArray(data.review_count_choices)
    ? data.review_count_choices.filter((item): item is number => typeof item === 'number' && Number.isInteger(item))
    : []
  const editable = data.editable === undefined ? true : data.editable === true
  return {
    docId: str(data.doc_id) ?? '',
    title: str(data.title),
    revisionNo: typeof data.revision_no === 'number' ? data.revision_no : 0,
    docReviewStatus: str(data.doc_review_status),
    editable,
    editLockedReason: editable ? null : str(data.edit_locked_reason),
    registered,
    startedCardIds: started,
    reviewCountChoices: choices.length ? choices : [0],
    noteMaxChars: num(limits.note_max_chars, 1000),
    preInstructionMaxChars: num(limits.pre_instruction_text_max_chars, 20000),
    attachmentMaxBytes: num(limits.pre_instruction_attachment_max_bytes, 0),
    body: editBodyOf(data.body),
  }
}

// --- AIs ---------------------------------------------------------------------------------------------------

/** The AIs a person may pick: the registered list read with the body, else the plan's candidate snapshot. */
export function selectableProviders(view: Pick<WorkPlanEditView, 'registered' | 'body'>): WorkPlanProvider[] {
  if (view.registered) return [...view.registered]
  return view.body.provider_candidates.flatMap((candidate) => {
    const id = str(candidate.provider_id)
    return id ? [{ id, name: str(candidate.display_name) ?? id }] : []
  })
}

/** An AI's name now: the registered list, the candidate snapshot, the Step's own snapshot, else its id. */
export function providerName(view: Pick<WorkPlanEditView, 'registered' | 'body'>, providerId: string, snapshot: string | null = null): string {
  const live = selectableProviders(view).find((provider) => provider.id === providerId)
  if (live) return live.name
  const candidate = view.body.provider_candidates.find((item) => item.provider_id === providerId)
  return str(candidate?.display_name) ?? snapshot ?? providerId
}

/**
 * The options of an AI picker: `emptyLabel` (unassigned, or the project default for a reviewer) first, the
 * selectable AIs, then any AI the plan uses that is no longer selectable, marked `unavailable` (kept visible so the
 * picker can show the value it holds).
 */
export function providerOptions(
  view: Pick<WorkPlanEditView, 'registered' | 'body'>,
  used: readonly (string | null)[],
  emptyLabel: string,
  unavailable: (name: string) => string,
): SelectOption[] {
  const options: SelectOption[] = [{ value: '', label: emptyLabel }]
  const seen = new Set<string>()
  for (const provider of selectableProviders(view)) {
    if (seen.has(provider.id)) continue
    seen.add(provider.id)
    options.push({ value: provider.id, label: provider.name })
  }
  for (const id of used) {
    if (!id || seen.has(id)) continue
    seen.add(id)
    options.push({ value: id, label: unavailable(providerName(view, id)) })
  }
  return options
}
