// Server replies of one Graph card's settings: the read, the one-value write with its context and version check, and the AI choices.
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'

const READ_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/settings'
const WRITE_ROUTE = 'PATCH /api/v1/flows/:flow/nodes/:node/settings'

/** The run, revision or draft version a card's settings were read under. */
export interface SettingsContext {
  run_id: string | null
  graph_revision_no: number | null
  draft_version: number | null
}

interface FieldRaw {
  value: unknown
  choices: unknown[] | null
  stored: boolean
  default: null
}

interface RoleRaw {
  selected: unknown
  state: string
  outcome: string
  provider_id: string
  display_name: string
}

/** The card settings as the server holds and sends them. */
export interface CardSettingsRaw {
  card_kind: string
  settings_version: number
  context: SettingsContext
  locked: boolean
  node_running: boolean
  settings_capability: { editable: boolean; reason: string | null }
  fields: Record<string, FieldRaw>
  ai_roles: {
    options_state: string
    options: Array<{ id: string; name: string }>
    roles: Record<string, RoleRaw>
  }
}

/** The body of a settings write. */
export interface SettingsWriteBody {
  field: string
  value: unknown
  expected_context: SettingsContext
  expected_settings_version: number
}

/** One settings field: its value and the choices the server offers. */
export const settingsField = (value: unknown, choices: unknown[] | null = null): FieldRaw => ({ value, choices, stored: true, default: null })

/** The settings of a run card under `context`: instruction use, one review, and the three AI roles all given to provider `a` (`b` is offered too). */
export function runCardSettingsRaw(context: SettingsContext): CardSettingsRaw {
  const role = (): RoleRaw => ({
    selected: { kind: 'assigned', provider_id: 'a' },
    state: 'assigned_ok',
    outcome: 'ai',
    provider_id: 'a',
    display_name: 'A',
  })
  return {
    card_kind: 'run',
    settings_version: 4,
    context,
    locked: false,
    node_running: false,
    settings_capability: { editable: true, reason: null },
    fields: { instruction: settingsField('use', ['use', 'omit']), review_count: settingsField(1, [0, 1, 2, 3]) },
    ai_roles: {
      options_state: 'ok',
      options: [{ id: 'a', name: 'A' }, { id: 'b', name: 'B' }],
      roles: { instruction: role(), execution: role(), review: role() },
    },
  }
}

export interface CardSettingsServer {
  /** The settings the server holds. Change a field to change the next answer. */
  raw: CardSettingsRaw
  /** The fake project event stream the tab subscribes to. */
  events: ProjectEventFrames
  /** Every read of the card settings, in order, with the context it carried. */
  reads: () => Array<{ path: string; context: SettingsContext | null }>
  /** Every write received, in order. */
  writes: () => RecordedRequest[]
  /** From now on each read waits until `releaseRead` answers it. */
  holdReads: () => void
  /** How many reads wait now. */
  heldReads: () => number
  /** Answers the oldest waiting read with the settings as they are at this moment. */
  releaseRead: () => void
  /** The next write waits after the server checked it; `releaseWrite` applies it and answers. */
  holdNextWrite: () => void
  /** Applies and answers the write that waits. */
  releaseWrite: () => void
}

const sameContext = (a: SettingsContext | null | undefined, b: SettingsContext): boolean =>
  !!a && a.run_id === b.run_id && a.graph_revision_no === b.graph_revision_no && a.draft_version === b.draft_version

/**
 * Answer the card settings read, the one-value write and the AI choices of every card. A write sent under another context or
 * settings version than the server holds is refused with 409, as the server does. The answer to a write is the whole
 * settings with the value taken and the version raised.
 */
export function cardSettingsServer(context: SettingsContext): CardSettingsServer {
  const raw = runCardSettingsRaw(context)
  const events = projectEventFrames()
  const held: Array<() => void> = []
  let holdingReads = false
  let holdingWrite = false
  let releaseWrite: (() => void) | null = null

  const apply = (body: SettingsWriteBody) => {
    if (body.field.endsWith('_role')) raw.ai_roles.roles[body.field.replace('_role', '')]!.selected = body.value
    else raw.fields[body.field]!.value = body.value
    raw.settings_version += 1
    return structuredClone(raw)
  }

  const read = apiFake.on(READ_ROUTE, () => {
    if (!holdingReads) return apiFake.ok(structuredClone(raw))
    const gate = apiFake.hold()
    held.push(() => gate.release(apiFake.ok(structuredClone(raw))))
    return gate.reply
  })
  const write = apiFake.on(WRITE_ROUTE, (request) => {
    const body = request.body as SettingsWriteBody
    if (!sameContext(body.expected_context, raw.context) || body.expected_settings_version !== raw.settings_version) {
      return httpError(409, { error: { code: 'gate_context_changed' } })
    }
    if (!holdingWrite) return apiFake.ok(apply(body))
    holdingWrite = false
    const gate = apiFake.hold()
    releaseWrite = () => gate.release(apiFake.ok(apply(body)))
    return gate.reply
  })
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [] }))

  return {
    raw,
    events,
    reads: () => read.requests.map((request) => ({ path: request.path, context: request.query.context ? (JSON.parse(request.query.context) as SettingsContext) : null })),
    writes: () => write.requests,
    holdReads: () => { holdingReads = true },
    heldReads: () => held.length,
    releaseRead: () => { held.shift()?.() },
    holdNextWrite: () => { holdingWrite = true },
    releaseWrite: () => { releaseWrite?.() },
  }
}
