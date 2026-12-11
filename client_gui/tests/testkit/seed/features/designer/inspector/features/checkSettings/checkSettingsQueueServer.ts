// The CheckSettings queue talks to an in-memory server that honors the merge-target
// optimization contract; every request uses the real client API.
import { defineComponent, h } from 'vue'
import { expect } from 'vitest'
import CheckSettings from '@/features/designer/inspector/features/checkSettings/CheckSettings.vue'
import { useGateContext } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { apiFake, type RecordedRequest, type Reply, type ReplyInput } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { gateServer, mountGate, SETTINGS_READ_ROUTE, SETTINGS_WRITE_ROUTE } from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'

export const LIST = ['feature/v0.2.0', 'main', 'release/local']
export type WriteBody = { field: string; value: unknown; expected_settings_version: number }
const field = (value: unknown, stored = false) => ({ value, stored, default: null, choices: null })
const entry = (branch: string | null) => ({ branch, checked: true, error: null, unmerge_supported: false, warnings: [] })
export const refusal = (code: string, reason?: string) => httpError(409, { error: { code, params: { reason } } })

export function queueServer() {
  const base = gateServer()
  const raw: Record<string, any> = {
    card_kind: 'check', settings_version: 6, locked: false,
    context: { run_id: base.ids.runId, graph_revision_no: 3, draft_version: 9 },
    fields: { auto_approve: field(false), merge_mode: field('merge'), merge_target: field(null), merge_target_branch: field(null), push: field(false), keep_branch: field(false) },
    merge_target_options: [...LIST], default_target_branch: LIST[0], push_remote_check_required: false,
  }
  const views = () => {
    raw.merge_target_state = { status: raw.merge_target_options.length ? 'ok' : 'empty', code: null, reason: null,
      current: entry(raw.fields.merge_target_branch.value ?? raw.default_target_branch), default: entry(raw.default_target_branch) }
  }
  views()
  const upcoming: ReplyInput[] = []
  let readHold: ReturnType<typeof apiFake.hold> | null = null
  const server = {
    base, raw, target: base.target, honours: true,
    reads: base.requests.settingsReads, writes: base.requests.writes,
    value: (name: string) => raw.fields[name].value,
    holdNextWrite() {
      const gate = apiFake.hold()
      let request: RecordedRequest | null = null
      upcoming.push(r => { request = r; return gate.reply })
      return () => { if (!request) throw new Error('no write was held'); gate.release(write(request)) }
    },
    failNextWrite(reply: Reply) { upcoming.push(reply) },
    slowReads() {
      const gate = apiFake.hold()
      readHold = gate
      return () => { readHold = null; gate.release(apiFake.ok(structuredClone(raw))) }
    },
  }
  function write(request: RecordedRequest): Reply {
    const body = request.body as WriteBody
    expect(body.expected_settings_version).toBe(raw.settings_version)
    raw.fields[body.field] = field(body.value, body.value !== null)
    raw.settings_version++
    const out = structuredClone(raw)
    if (server.honours && request.query.keep_merge_targets === 'true' && body.field !== 'merge_target_branch') {
      delete out.merge_target_options; delete out.default_target_branch; delete out.merge_target_state
      out.merge_targets_kept = true
    } else {
      views()
      Object.assign(out, structuredClone({ merge_target_options: raw.merge_target_options, default_target_branch: raw.default_target_branch, merge_target_state: raw.merge_target_state }))
    }
    return apiFake.ok(out)
  }
  apiFake.on(SETTINGS_READ_ROUTE, () => readHold?.reply ?? apiFake.ok(structuredClone(raw)))
  apiFake.on(SETTINGS_WRITE_ROUTE, request => {
    const next = upcoming.shift()
    return next === undefined ? write(request) : typeof next === 'function' ? next(request) : next
  })
  return server
}

export type QueueServer = ReturnType<typeof queueServer>
export type QueueCard = { context: ReturnType<typeof useGateContext>['value'] }
export async function mountQueueCard(server: QueueServer) {
  let context: ReturnType<typeof useGateContext>
  const card = { get context() { return context?.value } }
  const Host = defineComponent({
    setup() {
      context = useGateContext(() => server.target)
      return () => h(CheckSettings, { target: server.target })
    },
  })
  const wrapper = await mountGate(server.base, Host)
  return { wrapper, card }
}
