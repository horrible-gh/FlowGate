// the settings of a Graph card of the run / test kinds (investigation · work · design · Custom ·
// test), as the card settings keep them (`GET / PATCH /flows/{flow_id}/nodes/{node_key}/settings`, one
// value per change, saved at once — v7 has no save button). Pure functions over the card's settings read
// (value · default · choices of each field), the values sent and not answered yet, and the AI choices.
//
// Fields (`fields._FIELDS`, in v7 order): run — instruction use / omit, instruction_ai (the earlier change
// the Instruction AI, shown while the instruction is used), run_ai, restart, review_ai, review_count,
// and under Advanced time_limit_sec and review_basis; test — instruction and the Create scenario block's run_ai (Create AI),
// review_ai and review_count. A new card and a done card are read and changed the same way; the card cannot
// change while it runs (`locked`). The progress-after-review choice is no setting any
// more (O1 0005-TR §1-1, §4-3 — the server always goes on as the run mode says).
//
// The values: an AI is an id (none = the node's assignee AI / the project's default reviewer / for the Instruction AI the
// run AI then the assignee AI, sent as null);
// restart and review count are the server's repeat choices (-1 until done / until it passes, 0 none, n);
// the time limit is seconds (`time_limit_sec`, shown as [number][unit]); the review basis is type / last.
//
// plan: a Graph work plan (WP) card's settings — the AI pre-instruction writing switch
// (`pre_instruction_auto`, true / false, off by default) and the same run block (run_ai shown as task AI, restart,
// review_ai, review_count, time_limit_sec, review_basis). They are the card's values only: not the plan's Steps' AI /
// review AI inside the WP document, nothing runs from them yet, and the switch deletes no Step's pre-instruction.
import type { InspectorReadOnly } from '../../inspectorTarget'
import { settingsReviewCountKey, type SettingsOption } from './settingsModel'

/** One field of the card settings read (the `@/features/document` SettingsNodeField). */
export interface CardSettingsFieldFacts {
  readonly value: unknown
  /** Whether the card keeps its own value (the server's `stored`: a boolean, or the stored value itself; null = none). */
  readonly stored?: unknown
  /** The value the card takes without its own: for a time setting, the reader's own effective value. */
  readonly default?: unknown
  readonly choices: readonly unknown[] | null
  /** A time setting's (and the three counts') origin: `card` = picked on this card, `default` = filled from a default, null = none stored. */
  readonly source?: 'default' | 'card' | null
}

/** The card settings read (the `@/features/document` SettingsNode). */
export interface CardSettingsFacts {
  readonly cardKind: string | null
  readonly locked: boolean
  readonly fields: Readonly<Record<string, CardSettingsFieldFacts>>
}

export type CardSettingsField =
  | 'instruction_role'
  | 'execution_role'
  | 'review_role'
  | 'instruction_review_ai'
  | 'instruction_review_count'
  | 'instruction'
  | 'instruction_ai'
  | 'run_ai'
  | 'restart'
  | 'review_ai'
  | 'review_count'
  | 'case_review_count'
  | 'time_limit_sec'
  | 'verify_max_runs'
  | 'verify_run_sec'
  | 'auto_case_timeout_sec'
  | 'ai_judge_mode'
  | 'ai_judge_run_sec'
  | 'ai_judge_runs'
  | 'review_basis'
  | 'after_review_exhausted'
  | 'pre_instruction_auto'
  | 'result_cause'
  | 'follow_scope'

/** The fields of each kind, in v7 order. */
export const CARD_SETTINGS_FIELDS: Readonly<Record<'run' | 'test' | 'plan', readonly CardSettingsField[]>> = {
  run: ['instruction', 'instruction_ai', 'run_ai', 'restart', 'review_ai', 'review_count', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'review_basis', 'after_review_exhausted'],
  test: ['instruction', 'run_ai', 'review_ai', 'review_count', 'case_review_count', 'result_cause', 'follow_scope', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs'],
  plan: ['pre_instruction_auto', 'run_ai', 'restart', 'review_ai', 'review_count', 'time_limit_sec', 'review_basis', 'after_review_exhausted'],
}

/** a switch's value as shown: on only for a stored (or sent) true. */
export function cardSettingsSwitchOn(value: unknown): boolean {
  return value === true
}

/** Fields whose value is a number (sent as one). */
const NUMBER_FIELDS: readonly CardSettingsField[] = ['instruction_review_count', 'case_review_count', 'restart', 'review_count']

/**
 * the time settings, kept in whole seconds and drawn as [number][unit ▾]
 * (InspectorDurationInput). Every run card: the run time limit (1800..14400, default 14400) and one verification's time
 * (60..1800, default 300); a test card's test run: the code run time (`auto_case_timeout_sec`, 60..1800, default 120 —
 * the limit of one `check: code` case the server runs when the case has no `timeout_sec` of its own; a case's own value
 * wins) and the manual check time (`ai_judge_run_sec`, 60..1800, default 300 — one `check: manual` judgement; × the
 * count = the AI check limit). A value outside the range is moved to the nearest edge before it is sent (the server does the same
 * and answers `clamped: true`). The former minute fields (`time_limit`, `verify_run_minutes`) are gone.
 */
export type CardSettingsDurationField = 'time_limit_sec' | 'verify_run_sec' | 'auto_case_timeout_sec' | 'ai_judge_run_sec'
export const DURATION_FIELDS: readonly CardSettingsDurationField[] = ['time_limit_sec', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_run_sec']
/** [lowest, highest] seconds of each time setting. */
export const DURATION_RANGE: Readonly<Record<CardSettingsDurationField, readonly [number, number]>> = {
  time_limit_sec: [1800, 14400],
  verify_run_sec: [60, 1800],
  auto_case_timeout_sec: [60, 1800],
  ai_judge_run_sec: [60, 1800],
}
/**
 * The contract's defaults, used only when the server sends no `default` (the system values are
 * 300 s for one verification and one manual check, 120 s for one code case). The server's `default` is the reader's own effective
 * value — My settings › Card run duration (the code run time: Code case time limit), else the system's — so a card without its
 * own value shows what will run for this person.
 */
export const DURATION_DEFAULT: Readonly<Record<CardSettingsDurationField, number>> = {
  time_limit_sec: 14400,
  verify_run_sec: 300,
  auto_case_timeout_sec: 120,
  ai_judge_run_sec: 300,
}

/** The three counts a new card copies from my defaults (My card management › Counts); their `source` reads as a time's. */
export type CardSettingsCountDefaultField = 'verify_max_runs' | 'ai_judge_runs' | 'restart'
export const COUNT_DEFAULT_FIELDS: readonly CardSettingsCountDefaultField[] = ['verify_max_runs', 'ai_judge_runs', 'restart']
export function cardSettingsIsCountDefaultField(field: string): field is CardSettingsCountDefaultField {
  return (COUNT_DEFAULT_FIELDS as readonly string[]).includes(field)
}
/** The fields carrying a `source`: the four times and the three counts. */
export type CardSettingsSourcedField = CardSettingsDurationField | CardSettingsCountDefaultField
export function cardSettingsIsSourcedField(field: string): field is CardSettingsSourcedField {
  return cardSettingsIsDurationField(field) || cardSettingsIsCountDefaultField(field)
}

/**
 * the card keeps its own value for a time setting or one of the three counts (`● This card only` and [↺] on its row): the
 * server's `source` is `card`. A value sent and not answered yet counts as the card's own unless it is null (the [↺] that
 * writes my default back).
 */
export function cardSettingsDurationStored(
  node: CardSettingsFacts | null,
  pending: Readonly<Record<string, unknown>>,
  field: CardSettingsSourcedField,
): boolean {
  if (field in pending) return pending[field] !== null && pending[field] !== undefined
  return node?.fields[field]?.source === 'card'
}

/** The seconds the card takes without its own value: the server's `default` (the reader's effective value), else the contract's. */
export function cardSettingsDurationDefault(node: CardSettingsFacts | null, field: CardSettingsDurationField): number {
  return cardSettingsDurationSeconds(node?.fields[field]?.default) ?? DURATION_DEFAULT[field]
}

/**
 * A time setting's shown seconds: the value sent and not answered yet, else the card's own stored value, else its default
 * (the server's `value` may stay null for a card without its own value).
 */
export function cardSettingsDurationShown(
  node: CardSettingsFacts | null,
  pending: Readonly<Record<string, unknown>>,
  field: CardSettingsDurationField,
): number {
  if (field in pending) {
    const sent = cardSettingsDurationSeconds(pending[field])
    if (sent !== null) return sent
    return cardSettingsDurationDefault(node, field)
  }
  // a value filled from a default is the card's value too (it runs), so it is shown whatever its source.
  return cardSettingsDurationSeconds(node?.fields[field]?.value) ?? cardSettingsDurationDefault(node, field)
}

export function cardSettingsIsDurationField(field: string): field is CardSettingsDurationField {
  return (DURATION_FIELDS as readonly string[]).includes(field)
}

/** The seconds a duration field's text stands for: a whole number, moved inside the range; else undefined (nothing is sent). */
export function cardSettingsDurationValue(field: CardSettingsDurationField, text: string): number | undefined {
  const trimmed = text.trim()
  if (!/^[0-9]+$/.test(trimmed)) return undefined
  const number = Number(trimmed)
  if (!Number.isSafeInteger(number)) return undefined
  const [low, high] = DURATION_RANGE[field]
  return Math.min(high, Math.max(low, number))
}

/** A duration field's shown seconds (null: no value to show). */
export function cardSettingsDurationSeconds(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && /^[0-9]+$/.test(value.trim())) return Number(value.trim())
  return null
}

/**
 * how a test card's AI judges the cases — `case_count` (the default: once per case, automatic cases
 * left out, so no count is stored or shown) or `fixed` (`ai_judge_runs` times). Switching keeps the stored count.
 */
export const AI_JUDGE_MODES = ['case_count', 'fixed'] as const
export const AI_JUDGE_MODE_DEFAULT = 'case_count'
/** The contract's default AI judgement count (used when the server gives no `default` for `ai_judge_runs`). */
export const AI_JUDGE_RUNS_DEFAULT = 5
/** Whether the AI judgement count row is shown: only for the fixed mode. */
export function cardSettingsJudgeRunsShown(mode: unknown): boolean {
  return mode === 'fixed'
}

/**
 * The count options with a Custom entry, managed per card only (there is no system setting): a work card's verification
 * count (default 10) and a test card's fixed AI judgement count (default 5; its choices are the verification count's). A
 * card with no stored value shows the server's default; the server's `choices` are the combo's presets (the common presets
 * below for the judgement count when it sends none) and any whole number inside the range below is a value too (the combo's custom entry, the
 * number box beside it).
 */
export type CardSettingsVerifyField = 'verify_max_runs' | 'ai_judge_runs'
export const VERIFY_FIELDS: readonly CardSettingsVerifyField[] = ['verify_max_runs', 'ai_judge_runs']
/** The value of the combo's Custom entry: it opens the number box, it is never sent. */
export const VERIFY_CUSTOM = '__custom'
/** The common count presets (1 · 2 · 3 · 5 · 10 times). */
export const COUNT_PRESETS: readonly number[] = [1, 2, 3, 5, 10]
/** The accepted whole numbers of each option (the server's range; `null` = no upper bound): 1 or more. */
export const VERIFY_RANGE: Readonly<Record<CardSettingsVerifyField, readonly [number, number | null]>> = {
  verify_max_runs: [1, null],
  ai_judge_runs: [1, null],
}

export function cardSettingsIsVerifyField(field: string): field is CardSettingsVerifyField {
  return (VERIFY_FIELDS as readonly string[]).includes(field)
}

/** The number a custom entry stands for: a whole number inside the option's range, else undefined (nothing is sent). */
export function cardSettingsVerifyCustomValue(field: CardSettingsVerifyField, text: string): number | undefined {
  const trimmed = text.trim()
  if (!/^[0-9]+$/.test(trimmed)) return undefined
  const number = Number(trimmed)
  const [low, high] = VERIFY_RANGE[field]
  return Number.isSafeInteger(number) && number >= low && (high === null || number <= high) ? number : undefined
}

/** The combo of a verification option: the presets, the stored value when it is none of them, then the custom entry. */
export function cardSettingsVerifyOptions(field: CardSettingsVerifyField, choices: readonly unknown[] | null | undefined, current: unknown): SettingsOption[] {
  const key = 'count.times'
  const given = integers(choices)
  // the fixed AI judgement count offers the verification count's presets when the server sends none
  const presets = given.length || field !== 'ai_judge_runs' ? given : [...COUNT_PRESETS]
  const shown = typeof current === 'number' && Number.isInteger(current) && !presets.includes(current) ? [...presets, current].sort((a, b) => a - b) : presets
  return [
    ...shown.map((n) => ({ value: String(n), key, params: { n }, label: null })),
    { value: VERIFY_CUSTOM, key: 'option.custom', params: {}, label: null },
  ]
}

/** Fields whose value is an AI id; none is null (sent as null, the default). */
const AI_FIELDS: readonly CardSettingsField[] = ['instruction_ai', 'run_ai', 'review_ai']

/** The AI fields (a select of the project's AI with "none" first). */
export type CardSettingsAiField = 'instruction_ai' | 'run_ai' | 'review_ai'

export function cardSettingsIsAiField(field: CardSettingsField): field is CardSettingsAiField {
  return AI_FIELDS.includes(field)
}

/**
 * the instruction AI is a RUN card's, shown only while its
 * instruction is used — an omitted instruction has no instruction step, so the server does not read it. Before the
 * card is read (a card just placed, a read on its way) the value is unknown and the row is drawn with the rest of
 * the form (off), as the server default is `use`.
 */
export function cardSettingsInstructionAiShown(kind: 'run' | 'test', instruction: unknown): boolean {
  return kind === 'run' && (instruction === 'use' || instruction === null || instruction === undefined)
}

/** The value a field shows: the one sent and not answered yet, else the read's (stored, else default). */
export function cardSettingsValue(
  node: CardSettingsFacts | null,
  pending: Readonly<Record<string, unknown>>,
  field: CardSettingsField,
): unknown {
  if (field in pending) return pending[field]
  return node?.fields[field]?.value ?? null
}

/** A value as a select / segment holds it: '' for none. */
export function cardSettingsText(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value)
}

/** The value a select / segment choice stands for, as the server takes it (undefined: not a value). */
export function cardSettingsValueOf(field: CardSettingsField, text: string): unknown {
  if (AI_FIELDS.includes(field)) return text === '' ? null : text
  if (cardSettingsIsVerifyField(field)) {
    return text === VERIFY_CUSTOM ? undefined : cardSettingsVerifyCustomValue(field, text)
  }
  if (cardSettingsIsDurationField(field)) return cardSettingsDurationValue(field, text)
  if (NUMBER_FIELDS.includes(field)) {
    const number = Number(text)
    return text !== '' && Number.isInteger(number) ? number : undefined
  }
  return text === '' ? undefined : text
}

/** One AI the run / review AI may be set to (the `@/features/document` SettingsProvider). */
export interface CardSettingsProviderFacts {
  readonly id: string
  readonly name: string
}

/**
 * The AI options: none first (`option.run_default` = the node's AI, `option.review_default` = the project's
 * reviewer, `option.instruction_default` = the run AI, then the node's AI), the project's AI, and a stored AI no
 * longer offered — marked, so the shown value stays the stored one.
 */
const AI_NONE_KEYS: Readonly<Record<CardSettingsAiField, string>> = {
  instruction_ai: 'option.instruction_default',
  run_ai: 'option.run_default',
  review_ai: 'option.review_default',
}

export function cardSettingsAiOptions(
  field: CardSettingsAiField,
  providers: readonly CardSettingsProviderFacts[],
  current: unknown,
): SettingsOption[] {
  const options: SettingsOption[] = [{ value: '', key: AI_NONE_KEYS[field], params: {}, label: null }]
  for (const provider of providers) options.push({ value: provider.id, key: null, params: {}, label: provider.name })
  if (typeof current === 'string' && current && !providers.some((provider) => provider.id === current)) {
    options.push({ value: current, key: 'option.missing', params: { name: current }, label: null })
  }
  return options
}

/** Label key of a repeat count: restart -1 runs until done, review -1 until it passes. */
export function cardSettingsCountKey(field: 'restart' | 'review_count', count: number): string {
  if (field === 'restart' && count === -1) return 'count.until_done'
  return settingsReviewCountKey(count)
}

const integers = (choices: readonly unknown[] | null | undefined): number[] =>
  (choices ?? []).filter((choice): choice is number => typeof choice === 'number' && Number.isInteger(choice))

/** The options of a choice field, in the server's order; a value outside them stays shown, marked. */
export function cardSettingsChoiceOptions(field: CardSettingsField, choices: readonly unknown[] | null | undefined, current: unknown): SettingsOption[] {
  let options: SettingsOption[]
  if (field === 'restart' || field === 'review_count' || field === 'instruction_review_count' || field === 'case_review_count') {
    options = integers(choices).map((count) => ({ value: String(count), key: cardSettingsCountKey(field === 'restart' ? 'restart' : 'review_count', count), params: { n: count }, label: null }))
  } else if (cardSettingsIsVerifyField(field)) {
    options = cardSettingsVerifyOptions(field, choices, current)
  } else if (cardSettingsIsDurationField(field)) {
    // drawn as [number][unit], never as a list: the value alone
    options = []
  } else {
    const given = (choices ?? []).filter((choice): choice is string => typeof choice === 'string')
    options = (field === 'ai_judge_mode' && given.length === 0 ? [...AI_JUDGE_MODES] : given).map((choice) => ({ value: choice, key: `${field}.${choice}`, params: {}, label: null }))
  }
  const shown = cardSettingsText(current)
  if (cardSettingsIsDurationField(field)) return options
  if (shown !== '' && !options.some((option) => option.value === shown)) options.push({ value: shown, key: null, params: {}, label: shown })
  return options
}

/** What a refused change blocks until the card is read again on another Node: the disposed group only. */
export type CardSettingsBlocked = 'disposed' | null

export interface CardSettingsInput {
  readonly readOnly: InspectorReadOnly
  readonly settingsReadOnly?: InspectorReadOnly
  /** The card was just placed: its key is not the server's yet (`tmp_`). */
  readonly placing: boolean
  /** The card's settings were read (a failed or running read leaves the form drawn, off). */
  readonly read: boolean
  /** The card runs (server `locked`): its AI already took the settings. */
  readonly locked: boolean
  readonly blocked: CardSettingsBlocked
}

/** Why the card's settings cannot change now (message key under `gui.inspector.settings.`), or null. */
export function cardSettingsDisabledReason(input: CardSettingsInput): string | null {
  const reason = input.readOnly === 'conflict' ? 'conflict' : input.settingsReadOnly === undefined ? input.readOnly : input.settingsReadOnly
  if (reason === 'archived') return 'reason.read_only_archived'
  if (reason === 'conflict') return 'reason.read_only_conflict'
  if (reason === 'revision') return 'reason.read_only_revision'
  if (input.blocked === 'disposed') return 'reason.disposed'
  if (input.placing) return 'reason.placing'
  if (input.locked) return 'reason.locked'
  if (!input.read) return 'reason.not_read'
  return null
}

/** The review AI is not used with no review (review count 0). */
export function cardSettingsReviewOff(reviewCount: unknown): boolean {
  return reviewCount === 0
}

/** Kinds of a refused change or a failed read (the `@/features/document` settingsNodeErrorOf kinds). */
export type CardSettingsFailureKind = 'roles_unavailable' | 'locked' | 'disposed' | 'unavailable' | 'invalid' | 'forbidden' | 'not_found' | 'network' | 'other'

/** 422 reasons a refused value has its own sentence for. */
export const CARD_SETTINGS_INVALID_REASONS: readonly string[] = ['unknown_ai', 'not_a_text', 'invalid_text', 'not_a_setting_of_this_card', 'not_a_boolean', 'out_of_range']

/**
 * Message key of a refused change (the tooltip of the field's ! icon). A refused value
 * (422) says why when the server named a known reason (`errors[].reason`).
 */
export function cardSettingsFailureKey(kind: CardSettingsFailureKind, reason: string | null = null): string {
  if (kind === 'invalid' && reason !== null && CARD_SETTINGS_INVALID_REASONS.includes(reason)) return `card_failure.invalid_reason.${reason}`
  return `card_failure.${kind}`
}

/** the fields whose ! tooltip also carries the server's own message (the 0053 ones keep theirs). */
export const CARD_SETTINGS_SERVER_MESSAGE_FIELDS: readonly string[] = ['instruction_ai']

/**
 * The ! tooltip of a refused change: the code's sentence, then — on a field that shows it — the server's message
 * as it sent it (x-locale) when it says more than the sentence.
 */
export function cardSettingsFailureText(field: string, sentence: string, message: string | null): string {
  if (!CARD_SETTINGS_SERVER_MESSAGE_FIELDS.includes(field)) return sentence
  const more = message?.trim() ?? ''
  return more && more !== sentence ? `${sentence} — ${more}` : sentence
}

/** Message key of a failed read of the card's settings. */
export function cardSettingsErrorKey(kind: CardSettingsFailureKind): string {
  if (kind === 'roles_unavailable') return 'card_failure.roles_unavailable'
  return kind === 'forbidden' || kind === 'not_found' || kind === 'network' || kind === 'unavailable' ? `card_error.${kind}` : 'card_error.other'
}

export function cardSettingsBlockedBy(kind: CardSettingsFailureKind): CardSettingsBlocked {
  return kind === 'disposed' ? 'disposed' : null
}
