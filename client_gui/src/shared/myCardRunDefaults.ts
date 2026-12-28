// Personal card execution times: load/save logic behind the personal card execution settings, over
// GET/PATCH /api/v1/me/card-run-defaults (the signed-in person only). It follows
// ./myAiPreferences: the caller passes its own fetch / save (server calls stay in each feature's api module), a change is
// shown at once and saved at once, the server's answer (same shape as GET) replaces it and a failure puts the previous
// back. No module-wide state: each screen reads the server when it opens.
//
// These are the values written into a new card when it is created: my value (`values`, null = not set), else the system
// value (`system`). `effective` is mine, else the system's; `ranges` are [lowest, highest] seconds (the four times only).
// The four counts (verify_max_runs, restart, review_count, review_count_test) take `choices` instead. The two review exhaustion choices
// (after_review_exhausted_run / _test: continue | stop) are strings, kept apart in `exhausted`.
import { ref, type Ref } from 'vue'

export type CardRunDefaultsField = 'time_limit_sec' | 'verify_run_sec' | 'ai_judge_run_sec' | 'code_case_timeout_sec'

/** In screen order: work cards (execution timeout and per-verification timeout), then test cards (per-AI-judgment and per-code-case timeouts). */
export const CARD_RUN_DEFAULTS_FIELDS: readonly CardRunDefaultsField[] = ['time_limit_sec', 'verify_run_sec', 'ai_judge_run_sec', 'code_case_timeout_sec']

/** The system values the contract starts from (used only while the server has not answered). */
export const CARD_RUN_SYSTEM_DEFAULTS: Readonly<Record<CardRunDefaultsField, number>> = {
  time_limit_sec: 14400,
  verify_run_sec: 300,
  ai_judge_run_sec: 600,
  code_case_timeout_sec: 120,
}

/** The contract's ranges (the server's `ranges` win when it sends them). */
export const CARD_RUN_RANGES: Readonly<Record<CardRunDefaultsField, readonly [number, number]>> = {
  time_limit_sec: [1800, 14400],
  verify_run_sec: [60, 1800],
  ai_judge_run_sec: [60, 1800],
  code_case_timeout_sec: [60, 1800],
}

/**
 * The four counts a new card copies (the card settings' names). review_count / review_count_test (a new test card's
 * result review) / restart: 0 none, -1 until it passes / is done.
 */
export type CardRunCountField = 'verify_max_runs' | 'restart' | 'review_count' | 'review_count_test'
export const CARD_RUN_COUNT_FIELDS: readonly CardRunCountField[] = ['verify_max_runs', 'restart', 'review_count', 'review_count_test']
/** All eight numbers of GET/PATCH /me/card-run-defaults. */
export type CardRunDefaultsKey = CardRunDefaultsField | CardRunCountField

/** The card settings' defaults (used only while the server sends no counts). */
export const CARD_RUN_COUNT_SYSTEM_DEFAULTS: Readonly<Record<CardRunCountField, number>> = {
  verify_max_runs: 10,
  restart: 3,
  review_count: 1,
  review_count_test: 2,
}

/** What a new work / test card does when its review count runs out (copied to the card's `after_review_exhausted`). */
export type CardRunExhaustedField = 'after_review_exhausted_run' | 'after_review_exhausted_test'
export const CARD_RUN_EXHAUSTED_FIELDS: readonly CardRunExhaustedField[] = ['after_review_exhausted_run', 'after_review_exhausted_test']
export type CardRunExhaustedValue = 'continue' | 'stop'
export const CARD_RUN_EXHAUSTED_CHOICES: readonly CardRunExhaustedValue[] = ['continue', 'stop']
/** The system values (used only while the server sends none): a work card goes on, a test card stops. */
export const CARD_RUN_EXHAUSTED_SYSTEM_DEFAULTS: Readonly<Record<CardRunExhaustedField, CardRunExhaustedValue>> = {
  after_review_exhausted_run: 'continue',
  after_review_exhausted_test: 'stop',
}

/** The two review exhaustion choices: mine (null = not set), the system's and the one a new card gets. */
export interface MyCardRunExhausted {
  values: Record<CardRunExhaustedField, CardRunExhaustedValue | null>
  system: Record<CardRunExhaustedField, CardRunExhaustedValue>
  effective: Record<CardRunExhaustedField, CardRunExhaustedValue>
}

/** The body of GET/PATCH /me/card-run-defaults. */
export interface MyCardRunDefaults {
  values: Record<CardRunDefaultsKey, number | null>
  system: Record<CardRunDefaultsKey, number>
  effective: Record<CardRunDefaultsKey, number>
  ranges: Record<CardRunDefaultsField, readonly [number, number]>
  choices: Record<CardRunCountField, readonly number[]>
  /**
   * Per count: the server sent it in `system` and `effective`, so its row can draw. Each count stands alone: an older
   * server sends the times only (none), and one from before review_count_test sends the other three.
   */
  counts: Record<CardRunCountField, boolean>
  /** The review exhaustion choices, or null when the server sends none (an older one): their rows do not draw. */
  exhausted: MyCardRunExhausted | null
  clamped?: boolean
}

export type MyCardRunDefaultsPatch = Partial<Record<CardRunDefaultsKey, number | null>> & Partial<Record<CardRunExhaustedField, CardRunExhaustedValue | null>>

const isExhaustedValue = (value: unknown): value is CardRunExhaustedValue => (CARD_RUN_EXHAUSTED_CHOICES as readonly unknown[]).includes(value)
export const isCardRunExhaustedField = (field: string): field is CardRunExhaustedField => (CARD_RUN_EXHAUSTED_FIELDS as readonly string[]).includes(field)

function toExhausted(values: Record<string, unknown>, system: Record<string, unknown>, effective: Record<string, unknown>): MyCardRunExhausted | null {
  if (!CARD_RUN_EXHAUSTED_FIELDS.every((field) => isExhaustedValue(system[field]) && isExhaustedValue(effective[field]))) return null
  const out: MyCardRunExhausted = { values: {} as MyCardRunExhausted['values'], system: {} as MyCardRunExhausted['system'], effective: {} as MyCardRunExhausted['effective'] }
  for (const field of CARD_RUN_EXHAUSTED_FIELDS) {
    const mine = values[field]
    out.system[field] = system[field] as CardRunExhaustedValue
    out.effective[field] = effective[field] as CardRunExhaustedValue
    out.values[field] = isExhaustedValue(mine) ? mine : null
  }
  return out
}

const isSeconds = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value)
const record = (value: unknown): Record<string, unknown> | null => (value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null)
const integerList = (value: unknown): number[] => (Array.isArray(value) ? value.filter(isSeconds) : [])

/**
 * The body as the screens use it, or null when it is not the contract's shape (an older server). `system` and
 * `effective` must carry every time; a missing range falls back to the contract's, a missing / odd value counts as not set.
 * A count missing from `system` / `effective` leaves its own `counts` entry false (its slots hold the card settings'
 * default); the other counts are read as they are.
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
    ranges: {} as MyCardRunDefaults['ranges'], choices: {} as MyCardRunDefaults['choices'],
    counts: {} as MyCardRunDefaults['counts'],
    exhausted: toExhausted(values, system, effective),
  }
  for (const field of CARD_RUN_COUNT_FIELDS) {
    const sys = system[field], eff = effective[field], mine = values[field]
    const sent = isSeconds(sys) && isSeconds(eff)
    out.counts[field] = sent
    out.system[field] = sent ? sys : CARD_RUN_COUNT_SYSTEM_DEFAULTS[field]
    out.effective[field] = sent ? eff : CARD_RUN_COUNT_SYSTEM_DEFAULTS[field]
    out.values[field] = sent && isSeconds(mine) ? mine : null
    out.choices[field] = sent ? integerList(choices[field]) : []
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

/** A count the server takes (only one it sent): `restart` / `review_count` / `review_count_test` one of its choices, `verify_max_runs` any whole number of 1 or more. */
export function cardRunCountAccepted(prefs: MyCardRunDefaults, field: CardRunCountField, value: number): boolean {
  if (!prefs.counts[field] || !Number.isSafeInteger(value)) return false
  return field === 'verify_max_runs' ? value >= 1 : prefs.choices[field].includes(value)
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
  /** My review exhaustion choice for new work / test cards; the system's one is saved as "not set" (null). */
  setExhausted: (field: CardRunExhaustedField, value: CardRunExhaustedValue) => void
  /** Back to "not set": the system value applies again. */
  reset: (field: CardRunDefaultsKey | CardRunExhaustedField) => void
  /** Call from onBeforeUnmount: answers that arrive later are ignored. */
  dispose: () => void
}

export function useMyCardRunDefaults(options: MyCardRunDefaultsOptions): MyCardRunDefaultsControl {
  const prefs = ref<MyCardRunDefaults | null>(null) as Ref<MyCardRunDefaults | null>
  const state = ref<'loading' | 'ready' | 'error'>('loading')
  const saving = ref(false)
  let disposed = false
  /** Saves started so far: a read that saw one start may hold values older than the screen. */
  let saves = 0
  /** A read answered while a save was out: read again once that save is answered. */
  let reloadAfterSave = false

  async function load(): Promise<void> {
    if (!prefs.value) state.value = 'loading'
    const savesAtStart = saves
    const savingAtStart = saving.value
    try {
      const data = toMyCardRunDefaults(await options.fetch())
      if (disposed) return
      if (!data) throw new Error('invalid')
      state.value = 'ready'
      // A save is out: its answer may predate this read (e.g. the choices before my limit changed), so this read is
      // not dropped for good: it is made again once the save is answered.
      if (saving.value) { reloadAfterSave = true; return }
      // A save was out when this read started, or started and was answered meanwhile: the read may predate it, read again.
      if (savingAtStart || saves !== savesAtStart) { void load(); return }
      prefs.value = data
    } catch {
      if (!disposed && !prefs.value) state.value = 'error'
    }
  }

  async function save(update: MyCardRunDefaultsPatch, shown: MyCardRunDefaults): Promise<void> {
    const previous = prefs.value
    if (!previous || saving.value) return
    prefs.value = shown
    saving.value = true
    saves += 1
    try {
      const data = toMyCardRunDefaults(await options.save(update))
      if (!disposed && data) prefs.value = data
    } catch (err: unknown) {
      if (disposed) return
      prefs.value = previous
      options.onSaveError?.(err)
    } finally {
      saving.value = false
      if (reloadAfterSave && !disposed) {
        reloadAfterSave = false
        void load()
      }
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

  function shownExhausted(p: MyCardRunDefaults, ex: MyCardRunExhausted, field: CardRunExhaustedField, mine: CardRunExhaustedValue | null): MyCardRunDefaults {
    return { ...p, exhausted: { ...ex, values: { ...ex.values, [field]: mine }, effective: { ...ex.effective, [field]: mine ?? ex.system[field] } } }
  }

  function setExhausted(field: CardRunExhaustedField, value: CardRunExhaustedValue): void {
    const p = prefs.value
    const ex = p?.exhausted
    if (!p || !ex || saving.value || !isExhaustedValue(value)) return
    const mine = value === ex.system[field] ? null : value
    if (mine === ex.values[field]) return
    void save({ [field]: mine }, shownExhausted(p, ex, field, mine))
  }

  function reset(field: CardRunDefaultsKey | CardRunExhaustedField): void {
    const p = prefs.value
    if (!p || saving.value) return
    if (isCardRunExhaustedField(field)) {
      if (!p.exhausted || p.exhausted.values[field] === null) return
      void save({ [field]: null }, shownExhausted(p, p.exhausted, field, null))
      return
    }
    if (p.values[field] === null) return
    void save({ [field]: null }, shownWith(p, field, null))
  }

  return { prefs, state, saving, load, set, setExhausted, reset, dispose: () => { disposed = true } }
}
