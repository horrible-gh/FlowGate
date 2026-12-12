// Personal card execution times: load/save logic behind the personal card execution settings, over
// GET/PATCH /api/v1/me/card-run-defaults (the signed-in person only). It follows
// ./myAiPreferences: the caller passes its own fetch / save (server calls stay in each feature's api module), a change is
// shown at once and saved at once, the server's answer (same shape as GET) replaces it and a failure puts the previous
// back. No module-wide state: each screen reads the server when it opens.
//
// The values a card takes, in order: the card's own value → the person running it: my value (`values`, null = not set)
// → the system value (`system`). `effective` is mine, else the system's; `ranges` are [lowest, highest] seconds.
import { ref, type Ref } from 'vue'

export type CardRunDefaultsField = 'time_limit_sec' | 'verify_run_sec' | 'ai_judge_run_sec' | 'code_case_timeout_sec'

/** In screen order: work cards (execution timeout and per-verification timeout), then test cards (per-AI-judgment and per-code-case timeouts). */
export const CARD_RUN_DEFAULTS_FIELDS: readonly CardRunDefaultsField[] = ['time_limit_sec', 'verify_run_sec', 'ai_judge_run_sec', 'code_case_timeout_sec']

/** The system values the contract starts from (used only while the server has not answered). */
export const CARD_RUN_SYSTEM_DEFAULTS: Readonly<Record<CardRunDefaultsField, number>> = {
  time_limit_sec: 14400,
  verify_run_sec: 300,
  ai_judge_run_sec: 300,
  code_case_timeout_sec: 300,
}

/** The contract's ranges (the server's `ranges` win when it sends them). */
export const CARD_RUN_RANGES: Readonly<Record<CardRunDefaultsField, readonly [number, number]>> = {
  time_limit_sec: [1800, 14400],
  verify_run_sec: [60, 1800],
  ai_judge_run_sec: [60, 1800],
  code_case_timeout_sec: [60, 1800],
}

/** The body of GET/PATCH /me/card-run-defaults. */
export interface MyCardRunDefaults {
  values: Record<CardRunDefaultsField, number | null>
  system: Record<CardRunDefaultsField, number>
  effective: Record<CardRunDefaultsField, number>
  ranges: Record<CardRunDefaultsField, readonly [number, number]>
  clamped?: boolean
}

export type MyCardRunDefaultsPatch = Partial<Record<CardRunDefaultsField, number | null>>

const isSeconds = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value)
const record = (value: unknown): Record<string, unknown> | null => (value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null)

/**
 * The body as the screens use it, or null when it is not the contract's shape (an older server). `system` and
 * `effective` must carry every field; a missing range falls back to the contract's, a missing / odd value counts as not set.
 */
export function toMyCardRunDefaults(raw: unknown): MyCardRunDefaults | null {
  const body = record(raw)
  const values = record(body?.values) ?? {}
  const system = record(body?.system)
  const effective = record(body?.effective)
  const ranges = record(body?.ranges) ?? {}
  if (!system || !effective) return null
  const out: MyCardRunDefaults = { values: {} as MyCardRunDefaults['values'], system: {} as MyCardRunDefaults['system'], effective: {} as MyCardRunDefaults['effective'], ranges: {} as MyCardRunDefaults['ranges'] }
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
  /** My value for one field; a value equal to the system one is saved as "not set" (null). */
  set: (field: CardRunDefaultsField, seconds: number) => void
  /** Back to "not set": the system value applies again. */
  reset: (field: CardRunDefaultsField) => void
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

  function shownWith(p: MyCardRunDefaults, field: CardRunDefaultsField, mine: number | null): MyCardRunDefaults {
    return { ...p, values: { ...p.values, [field]: mine }, effective: { ...p.effective, [field]: mine ?? p.system[field] } }
  }

  function set(field: CardRunDefaultsField, seconds: number): void {
    const p = prefs.value
    if (!p || saving.value || !Number.isFinite(seconds)) return
    const value = cardRunClamp(p, field, seconds)
    const mine = value === p.system[field] ? null : value
    if (mine === p.values[field]) return
    void save({ [field]: mine }, shownWith(p, field, mine))
  }

  function reset(field: CardRunDefaultsField): void {
    const p = prefs.value
    if (!p || saving.value || p.values[field] === null) return
    void save({ [field]: null }, shownWith(p, field, null))
  }

  return { prefs, state, saving, load, set, reset, dispose: () => { disposed = true } }
}
