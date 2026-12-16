// Personal card execution times: load/save logic behind the personal card execution settings, over
// GET/PATCH /api/v1/me/card-run-defaults (the signed-in person only). It follows
// ./myAiPreferences: the caller passes its own fetch / save (server calls stay in each feature's api module), a change is
// shown at once and saved at once, the server's answer (same shape as GET) replaces it and a failure puts the previous
// back. No module-wide state: each screen reads the server when it opens.
//
// These are the values written into a new card when it is created: my value (`values`, null = not set), else the system
// value (`system`). `effective` is mine, else the system's; `ranges` are [lowest, highest] seconds (the four times only).
// The three counts take `choices` instead; `review_count` (read-only) is the role group's review count a new card copies.
import { ref, type Ref } from 'vue'

export type CardRunDefaultsField = 'time_limit_sec' | 'verify_run_sec' | 'ai_judge_run_sec' | 'code_case_timeout_sec'

/** In screen order: work cards (execution timeout and per-verification timeout), then test cards (per-AI-judgment and per-code-case timeouts). */
export const CARD_RUN_DEFAULTS_FIELDS: readonly CardRunDefaultsField[] = ['time_limit_sec', 'verify_run_sec', 'ai_judge_run_sec', 'code_case_timeout_sec']

/** The system values the contract starts from (used only while the server has not answered). */
export const CARD_RUN_SYSTEM_DEFAULTS: Readonly<Record<CardRunDefaultsField, number>> = {
  time_limit_sec: 14400,
  verify_run_sec: 300,
  ai_judge_run_sec: 300,
  code_case_timeout_sec: 120,
}

/** The contract's ranges (the server's `ranges` win when it sends them). */
export const CARD_RUN_RANGES: Readonly<Record<CardRunDefaultsField, readonly [number, number]>> = {
  time_limit_sec: [1800, 14400],
  verify_run_sec: [60, 1800],
  ai_judge_run_sec: [60, 1800],
  code_case_timeout_sec: [60, 1800],
}

/** The three counts a new card copies (the card settings' names): the 「횟수」 tab. */
export type CardRunCountField = 'verify_max_runs' | 'ai_judge_runs' | 'restart'
export const CARD_RUN_COUNT_FIELDS: readonly CardRunCountField[] = ['verify_max_runs', 'ai_judge_runs', 'restart']
/** All seven values of GET/PATCH /me/card-run-defaults. */
export type CardRunDefaultsKey = CardRunDefaultsField | CardRunCountField

/** The card settings' defaults (used only while the server sends no counts). */
export const CARD_RUN_COUNT_SYSTEM_DEFAULTS: Readonly<Record<CardRunCountField, number>> = {
  verify_max_runs: 10,
  ai_judge_runs: 5,
  restart: 3,
}

/** The review count of the role group a new card copies (read-only; null = no group). */
export interface CardRunReviewCount {
  ai_group_id: string
  group_name: string
  rows: { type_key: string; effective_review_count: number }[]
}

/** The body of GET/PATCH /me/card-run-defaults. */
export interface MyCardRunDefaults {
  values: Record<CardRunDefaultsKey, number | null>
  system: Record<CardRunDefaultsKey, number>
  effective: Record<CardRunDefaultsKey, number>
  ranges: Record<CardRunDefaultsField, readonly [number, number]>
  choices: Record<CardRunCountField, readonly number[]>
  review_count: CardRunReviewCount | null
  /** The server sent the three counts (an older one sends the times only): the 「횟수」 tab can draw. */
  counts: boolean
  clamped?: boolean
}

export type MyCardRunDefaultsPatch = Partial<Record<CardRunDefaultsKey, number | null>>

const isSeconds = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value)
const record = (value: unknown): Record<string, unknown> | null => (value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null)
const integerList = (value: unknown): number[] => (Array.isArray(value) ? value.filter(isSeconds) : [])

function toReviewCount(raw: unknown): CardRunReviewCount | null {
  const body = record(raw)
  if (!body || typeof body.ai_group_id !== 'string') return null
  const rows = (Array.isArray(body.rows) ? body.rows : []).map(record)
    .filter((row): row is Record<string, unknown> => !!row && typeof row.type_key === 'string' && isSeconds(row.effective_review_count))
    .map((row) => ({ type_key: row.type_key as string, effective_review_count: row.effective_review_count as number }))
  return { ai_group_id: body.ai_group_id, group_name: typeof body.group_name === 'string' ? body.group_name : '', rows }
}

/**
 * The body as the screens use it, or null when it is not the contract's shape (an older server). `system` and
 * `effective` must carry every time; a missing range falls back to the contract's, a missing / odd value counts as not set.
 * Counts missing from `system` / `effective` leave `counts` false (their slots hold the card settings' defaults).
 */
export function toMyCardRunDefaults(raw: unknown): MyCardRunDefaults | null {
  const body = record(raw)
  const values = record(body?.values) ?? {}
  const system = record(body?.system)
  const effective = record(body?.effective)
  const ranges = record(body?.ranges) ?? {}
  const choices = record(body?.choices) ?? {}
  if (!system || !effective) return null
  const out: MyCardRunDefaults = {
    values: {} as MyCardRunDefaults['values'], system: {} as MyCardRunDefaults['system'], effective: {} as MyCardRunDefaults['effective'],
    ranges: {} as MyCardRunDefaults['ranges'], choices: {} as MyCardRunDefaults['choices'], review_count: toReviewCount(body?.review_count),
    counts: CARD_RUN_COUNT_FIELDS.every((field) => isSeconds(system[field]) && isSeconds(effective[field])),
  }
  for (const field of CARD_RUN_COUNT_FIELDS) {
    const mine = values[field]
    out.system[field] = out.counts ? system[field] as number : CARD_RUN_COUNT_SYSTEM_DEFAULTS[field]
    out.effective[field] = out.counts ? effective[field] as number : CARD_RUN_COUNT_SYSTEM_DEFAULTS[field]
    out.values[field] = out.counts && isSeconds(mine) ? mine : null
    out.choices[field] = integerList(choices[field])
  }
  for (const field of CARD_RUN_DEFAULTS_FIELDS) {
    const sys = system[field], eff = effective[field], mine = values[field], range = ranges[field]
    if (!isSeconds(sys) || !isSeconds(eff)) return null
    out.system[field] = sys
    out.effective[field] = eff
    out.values[field] = isSeconds(mine) ? mine : null
    out.ranges[field] = Array.isArray(range) && range.length === 2 && isSeconds(range[0]) && isSeconds(range[1]) && range[0] <= range[1]
      ? [range[0], range[1]]
      : CARD_RUN_RANGES[field]
  }
  if (body?.clamped === true) out.clamped = true
  return out
}

/** A value moved inside the field's range (the server does the same and answers `clamped: true`). */
export function cardRunClamp(prefs: MyCardRunDefaults, field: CardRunDefaultsField, seconds: number): number {
  const [low, high] = prefs.ranges[field]
  return Math.min(high, Math.max(low, Math.round(seconds)))
}

export const isCardRunCountField = (field: string): field is CardRunCountField => (CARD_RUN_COUNT_FIELDS as readonly string[]).includes(field)

/** A count the server takes: `restart` one of its choices, the other two any whole number of 1 or more. */
export function cardRunCountAccepted(prefs: MyCardRunDefaults, field: CardRunCountField, value: number): boolean {
  if (!Number.isSafeInteger(value)) return false
  return field === 'restart' ? prefs.choices.restart.includes(value) : value >= 1
}

export interface MyCardRunDefaultsOptions {
  fetch: () => Promise<unknown>
  save: (update: MyCardRunDefaultsPatch) => Promise<unknown>
  /** Called with the error of a failed save, after the previous value is back on screen. */
  onSaveError?: (err: unknown) => void
}

export interface MyCardRunDefaultsControl {
  /** null until a read succeeded (or while the body is not in the contract shape). */
  prefs: Ref<MyCardRunDefaults | null>
  state: Ref<'loading' | 'ready' | 'error'>
  saving: Ref<boolean>
  load: () => Promise<void>
  /** My value for one field (a time in seconds, or a count); a value equal to the system one is saved as "not set" (null). */
  set: (field: CardRunDefaultsKey, value: number) => void
  /** Back to "not set": the system value applies again. */
  reset: (field: CardRunDefaultsKey) => void
  /** Call from onBeforeUnmount: answers that arrive later are ignored. */
  dispose: () => void
}

export function useMyCardRunDefaults(options: MyCardRunDefaultsOptions): MyCardRunDefaultsControl {
  const prefs = ref<MyCardRunDefaults | null>(null) as Ref<MyCardRunDefaults | null>
  const state = ref<'loading' | 'ready' | 'error'>('loading')
  const saving = ref(false)
  let disposed = false

  async function load(): Promise<void> {
    if (!prefs.value) state.value = 'loading'
    try {
      const data = toMyCardRunDefaults(await options.fetch())
      if (disposed) return
      if (!data) throw new Error('invalid')
      // A change saved meanwhile is newer than this read.
      if (!saving.value) prefs.value = data
      state.value = 'ready'
    } catch {
      if (!disposed && !prefs.value) state.value = 'error'
    }
  }

  async function save(update: MyCardRunDefaultsPatch, shown: MyCardRunDefaults): Promise<void> {
    const previous = prefs.value
    if (!previous || saving.value) return
    prefs.value = shown
    saving.value = true
    try {
      const data = toMyCardRunDefaults(await options.save(update))
      if (!disposed && data) prefs.value = data
    } catch (err: unknown) {
      if (disposed) return
      prefs.value = previous
      options.onSaveError?.(err)
    } finally {
      saving.value = false
    }
  }

  function shownWith(p: MyCardRunDefaults, field: CardRunDefaultsKey, mine: number | null): MyCardRunDefaults {
    return { ...p, values: { ...p.values, [field]: mine }, effective: { ...p.effective, [field]: mine ?? p.system[field] } }
  }

  function set(field: CardRunDefaultsKey, given: number): void {
    const p = prefs.value
    if (!p || saving.value || !Number.isFinite(given)) return
    if (isCardRunCountField(field) && !cardRunCountAccepted(p, field, given)) return
    const value = isCardRunCountField(field) ? given : cardRunClamp(p, field, given)
    const mine = value === p.system[field] ? null : value
    if (mine === p.values[field]) return
    void save({ [field]: mine }, shownWith(p, field, mine))
  }

  function reset(field: CardRunDefaultsKey): void {
    const p = prefs.value
    if (!p || saving.value || p.values[field] === null) return
    void save({ [field]: null }, shownWith(p, field, null))
  }

  return { prefs, state, saving, load, set, reset, dispose: () => { disposed = true } }
}
