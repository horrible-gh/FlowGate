// The AI tab of one Graph card as the Inspector draws it: the settings answers of the server, its one-value write, and the mounted tab.
import type { VueWrapper } from '@vue/test-utils'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { target as cardTarget } from '@testkit/seed/features/ai/roleReplies'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const READ_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/settings'
const WRITE_ROUTE = 'PATCH /api/v1/flows/:flow/nodes/:node/settings'

export type AiTabKind = 'run' | 'test' | 'plan'

/** One setting field as the server sends it. */
export interface AiTabField {
  value: unknown
  stored: boolean
  source?: 'card' | 'default' | null
  default: unknown
  choices: unknown[] | null
}

// Both a personal default copied at creation and a later override have stored=true.
const copiedFields = new Set([
  'time_limit_sec', 'verify_run_sec', 'auto_case_timeout_sec', 'ai_judge_run_sec', 'restart', 'verify_max_runs',
])

export function aiTabField(name: string, value: unknown, fallback: unknown, choices: unknown[] | null, own: boolean): AiTabField {
  const field = { value, default: fallback, choices }
  if (copiedFields.has(name)) return { ...field, stored: true, source: own ? 'card' : 'default' }
  return { ...field, stored: own }
}

/** The card settings as the server holds and sends them; `ai_roles` may be dropped or set to null for an older answer. */
export interface AiTabRaw {
  card_kind: string
  settings_version: number
  locked: boolean
  fields: Record<string, AiTabField>
  ai_roles?: {
    options_state: string
    options: Array<{ id: string; name: string }>
    card_init_state: string
    has_legacy_roles: boolean
    preserved: Record<string, unknown>
    roles: Record<string, Record<string, unknown>>
  } | null
}

/** The body of a settings write. */
export interface AiTabWrite {
  field: string
  value: unknown
  expected_settings_version: number
  expected_context: { run_id: string | null; graph_revision_no: number | null; draft_version: number | null }
}

const choicesOf = (name: string): unknown[] | null => {
  if (name.includes('count') || name === 'restart') return [-1, 0, 1, 2, 3]
  if (name === 'review_basis') return ['type', 'last']
  if (name === 'after_review_exhausted') return ['continue', 'stop']
  if (name === 'instruction') return ['use', 'omit']
  return null
}

/**
 * The settings of a card that still holds old role fields: the instruction AI unset (an old one is kept), the execution AI gone,
 * the review not used, and every other setting at a stored value. A plan card has no instruction role.
 */
export function aiTabRaw(kind: AiTabKind = 'run'): AiTabRaw {
  const values: Record<string, unknown> = {
    instruction: 'use',
    instruction_ai: 'old',
    run_ai: 'old',
    review_ai: 'old-review',
    review_count: 0,
    review_basis: 'last',
    after_review_exhausted: 'continue',
    instruction_review_ai: 'gone',
    instruction_review_count: 2,
    restart: 2,
    time_limit_sec: 3600,
    result_cause: 'human',
    follow_scope: 'full',
    pre_instruction_auto: true,
    hold: true,
  }
  const fields = Object.fromEntries(
    Object.entries(values).map(([name, value]) => [name, aiTabField(name, value, null, choicesOf(name), true)]),
  )
  return {
    card_kind: kind,
    settings_version: 7,
    locked: false,
    fields,
    ai_roles: {
      options_state: 'ok',
      options: [{ id: 'a', name: 'None' }],
      card_init_state: 'legacy',
      has_legacy_roles: true,
      preserved: { run_ai: 'old', review_ai: 'old-review', review_count: 0, review_basis: 'last' },
      roles: {
        ...(kind !== 'plan'
          ? { instruction: { selected: null, state: 'assigned_ok', outcome: 'ai', display_name: 'Old AI', provider_id: 'old', legacy_flag: true, source: 'legacy_fields' } }
          : {}),
        execution: {
          selected: { kind: 'assigned', provider_id: 'gone' },
          state: 'assigned_unavailable',
          outcome: 'unavailable',
          display_name: 'Gone AI',
          provider_id: 'gone',
          cause: 'deleted',
          legacy_flag: false,
          source: 'card_explicit',
        },
        review: { selected: { kind: 'not_used' }, state: 'not_used', outcome: 'no_review', legacy_flag: false, source: 'card_explicit' },
      },
    },
  }
}

const OWN_TIME_DEFAULTS: Record<string, unknown> = {
  instruction: 'use',
  instruction_ai: null,
  run_ai: null,
  review_ai: null,
  review_count: 1,
  restart: 3,
  review_basis: 'type',
  after_review_exhausted: 'continue',
  instruction_review_ai: null,
  instruction_review_count: 0,
  time_limit_sec: 14400,
  verify_max_runs: 10,
  verify_run_sec: 300,
}

/**
 * The settings of a work card whose AIs are all set and whose time settings default as the server's reader does; the fields
 * named in `own` are explicit overrides. Other times and counts were copied from the defaults.
 */
export function aiTabOwnTimeRaw(own: Record<string, unknown>): AiTabRaw {
  const all = { ...OWN_TIME_DEFAULTS, ...own }
  const choices = (name: string): unknown[] | null => (name === 'verify_max_runs' ? [1, 2, 3, 5, 10] : choicesOf(name))
  const fields = Object.fromEntries(
    Object.entries(all).map(([name, value]) => [name, aiTabField(name, value, OWN_TIME_DEFAULTS[name], choices(name), name in own)]),
  )
  const assigned = (display: string) => ({
    selected: { kind: 'assigned', provider_id: 'a' },
    state: 'assigned_ok',
    outcome: 'ai',
    display_name: display,
    provider_id: 'a',
    legacy_flag: false,
    source: 'card_explicit',
  })
  return {
    card_kind: 'run',
    settings_version: 3,
    locked: false,
    fields,
    ai_roles: {
      options_state: 'ok',
      options: [{ id: 'a', name: 'Claude' }],
      card_init_state: 'explicit',
      has_legacy_roles: false,
      preserved: {},
      roles: {
        instruction: { selected: { kind: 'not_used' }, state: 'not_used', outcome: 'none', legacy_flag: false, source: 'card_explicit' },
        execution: assigned('Claude'),
        review: assigned('Claude'),
      },
    },
  }
}

export const TEST_TIME = { auto_case_timeout_sec: 120, ai_judge_run_sec: 120 }
const RUN_TIME = { time_limit_sec: 14400, verify_max_runs: 10, verify_run_sec: 60 }

/** The card settings the server holds: the given values are stored; every other setting keeps its default. */
export function settingsRaw(kind: 'run' | 'test', values: Record<string, unknown> = {}): AiTabRaw {
  const base: Record<string, unknown> = kind === 'test'
    ? { instruction: 'use', run_ai: null, review_ai: null, review_count: 1, case_review_count: 1, result_cause: 'ai', follow_scope: 'summary', ...TEST_TIME }
    : { instruction: 'use', instruction_ai: null, run_ai: null, review_ai: null, review_count: 1, restart: 3, review_basis: 'type', after_review_exhausted: 'continue', instruction_review_ai: null, instruction_review_count: 0, ...RUN_TIME }
  const defaults: Record<string, unknown> = { ...base }
  const all = { ...base, ...values }
  const choices = (name: string) => name.endsWith('count') || name === 'restart' ? [-1, 0, 1, 2, 3]
    : name === 'verify_max_runs' ? [1, 2, 3, 5, 10]
      : name === 'review_basis' ? ['type', 'last'] : name === 'after_review_exhausted' ? ['continue', 'stop'] : name === 'instruction' ? ['use', 'omit']
        : name === 'result_cause' ? ['ai', 'human'] : name === 'follow_scope' ? ['summary', 'full'] : null
  const fields = Object.fromEntries(Object.entries(all).map(([name, value]) => [
    name, aiTabField(name, value, defaults[name], choices(name), name in values),
  ]))
  return {
    card_kind: kind,
    settings_version: 3,
    locked: false,
    fields,
    ai_roles: {
      options_state: 'ok',
      options: [{ id: 'a', name: 'Claude' }],
      card_init_state: 'explicit',
      has_legacy_roles: false,
      preserved: {},
      roles: {
        ...(kind === 'run' ? { instruction: { selected: { kind: 'not_used' }, state: 'not_used', outcome: 'none', legacy_flag: false, source: 'card_explicit' } } : {}),
        execution: { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'Claude', provider_id: 'a', legacy_flag: false, source: 'card_explicit' },
        review: { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'Claude', provider_id: 'a', legacy_flag: false, source: 'card_explicit' },
      },
    },
  }
}

export interface AiTabServer {
  /** The settings the server holds; a write changes them. */
  raw: AiTabRaw
  /** Every settings read, in order. */
  reads: () => RecordedRequest[]
  /** Every settings write received, in order. */
  writes: () => RecordedRequest[]
  /** The bodies of the writes received, in order. */
  written: () => AiTabWrite[]
  /** From now on every write is answered with `reply` (it is still recorded and changes nothing). */
  refuseWrites: (reply: Reply) => void
}

/**
 * Answer the card settings read, the one-value write and the AI choices of every card. A write takes the value (a null value
 * restores the current default, including its source for copied fields) and raises the settings version; the answer is the whole settings.
 */
export function aiTabServer(raw: AiTabRaw = aiTabRaw()): AiTabServer {
  let refusal: Reply | null = null
  const read = apiFake.on(READ_ROUTE, () => apiFake.ok(structuredClone(raw)))
  const write = apiFake.on(WRITE_ROUTE, (request) => {
    if (refusal) return refusal
    const body = request.body as AiTabWrite
    if (body.field.endsWith('_role')) raw.ai_roles!.roles[body.field.replace('_role', '')]!.selected = body.value
    else {
      const field = raw.fields[body.field]!
      field.value = body.value ?? field.default
      field.stored = body.value !== null || copiedFields.has(body.field)
      if (copiedFields.has(body.field)) field.source = body.value === null ? 'default' : 'card'
    }
    raw.settings_version += 1
    return apiFake.ok(structuredClone(raw))
  })
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [{ id: 'a', name: raw.ai_roles?.options[0]?.name ?? 'None' }] }))
  return {
    raw,
    reads: () => read.requests,
    writes: () => write.requests,
    written: () => write.requests.map((request) => request.body as AiTabWrite),
    refuseWrites: (reply) => { refusal = reply },
  }
}

export interface AiTabMountOptions {
  kind?: AiTabKind
  /** The panel of the tab: `ai` (default) or the procedure `settings`. */
  panel?: 'ai' | 'settings'
  /** The settings the server holds; default `aiTabRaw(kind)`. */
  raw?: AiTabRaw
  /** The card; default a graph card of the kind (a work, test or work plan card). */
  target?: InspectorTarget
  /** Use the actual body teleport when checking browser geometry. */
  realTeleport?: boolean
}

export interface MountedAiTab {
  wrapper: VueWrapper
  server: AiTabServer
  target: InspectorTarget
}

const DOC_TYPE: Record<AiTabKind, string> = { run: 'T', test: 'TS', plan: 'WP' }

/** Everything a mounted settings tab needs around it: quiet reads, the card's settings, the event stream and the feature texts. */
export function prepareAiTab(raw: AiTabRaw = aiTabRaw()): AiTabServer {
  answerReadsNotFound()
  const server = aiTabServer(raw)
  projectEventFrames()
  installInspectorFeatureMessages()
  return server
}

/** Mount the settings tab on a card the server answers `raw` for; windows drawn under body are drawn in place. */
export async function mountAiTab(options: AiTabMountOptions = {}): Promise<MountedAiTab> {
  const kind = options.kind ?? 'run'
  const target = options.target ?? cardTarget(DOC_TYPE[kind])
  const server = prepareAiTab(options.raw ?? aiTabRaw(kind))
  const { wrapper } = await mountApp(SettingsTab, { props: { target, panel: options.panel ?? 'ai' }, stubs: options.realTeleport ? undefined : { teleport: true } })
  await settle(2)
  return { wrapper, server, target }
}

/** Open the ⚙ of one AI row and give back its window. */
export async function openAiGear(wrapper: Pick<VueWrapper, 'get'>, role: string) {
  await wrapper.get(`[data-gear="${role}"]`).trigger('click')
  await settle(2)
  return wrapper.get(`[data-test="inspector-ai-advanced"][data-for="${role}"]`)
}

/** Type a number into the amount box of a time setting and take it by leaving the box. */
export async function typeAiDuration(wrapper: Pick<VueWrapper, 'get'>, field: string, text: string): Promise<void> {
  const box = wrapper.get(`[data-test="inspector-run-settings-${field}-amount"]`)
  await box.setValue(text)
  await box.trigger('focusout')
  await settle(2)
}

/** The label of every setting row under `scope`, in order. */
export const aiRowLabels = (scope: { findAll: (selector: string) => Array<{ attributes: (name: string) => string | undefined }> }): Array<string | undefined> =>
  scope.findAll('[data-test="inspector-control-row"]').map((row) => row.attributes('data-label'))
