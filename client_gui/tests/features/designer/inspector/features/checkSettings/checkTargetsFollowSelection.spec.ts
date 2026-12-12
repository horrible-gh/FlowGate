import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { CANVAS_CLIENT_ID } from '@shared/canvasClient'
import type { FlowGraph, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { gateContextOf } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import {
  gateServer,
  mountGateFrame,
  SETTINGS_READ_ROUTE,
  SETTINGS_WRITE_ROUTE,
  type GateServer,
} from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import {
  GRAPH_GATE_NODE,
  GRAPH_TEST_NODE,
  selectionOf,
  targetOf,
} from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

const LIST = ['feature/v0.2.0', 'main', 'release/local']
const BASE = 'feature/v0.2.0'
const field = (value: unknown, stored = false) => ({ value, stored, default: null, choices: null })
const entry = (branch: string | null, extra = {}) => ({ branch, checked: true, error: null, unmerge_supported: false, warnings: [], ...extra })
const unchecked = { checked: false, error: null, unmerge_supported: null, warnings: [] }

let server: GateServer
let otherId: string
let otherGraph: FlowGraph

function lookupSucceeds() {
  server.settings.merge_target_options = [...LIST]
  server.settings.merge_target_state = { status: 'ok', code: null, reason: null, current: entry(BASE), default: entry(BASE) }
}

function lookupFails(status: 'timeout' | 'failed') {
  server.settings.merge_target_options = []
  server.settings.merge_target_state = {
    status,
    code: status === 'timeout' ? 'merge_target_options_timeout' : 'merge_target_options_unavailable',
    reason: status === 'timeout' ? null : 'probe_failed',
    current: entry(BASE, unchecked),
    default: entry(BASE, unchecked),
  }
}

beforeEach(() => {
  server = gateServer()
  otherId = `${server.ids.nodeKey}_b`
  // Only the gate card answers its settings; the other card's own reads are refused (its parts show their error).
  apiFake.on(`GET /api/v1/flows/:flow/nodes/${otherId}/settings`, notFound())
  server.settings = {
    card_kind: 'check',
    locked: false,
    settings_version: 6,
    push_remote_check_required: false,
    default_target_branch: BASE,
    merge_target_options: [],
    fields: {
      archive: field(false),
      merge_mode: field('merge'),
      merge_target_branch: field(null),
      push: field(false),
      keep_branch: field(false),
    },
  }
  lookupSucceeds()
  otherGraph = {
    ...server.selection.graph,
    nodes: [...server.selection.graph.nodes, { ...GRAPH_GATE_NODE, id: otherId, x: 520 }],
  }
})

const gateSelection = (): FlowGraphSelection => server.selection
const otherSelection = (): FlowGraphSelection => selectionOf(server.selection.graph, GRAPH_TEST_NODE.id)
const otherGateSelection = (): FlowGraphSelection => selectionOf(otherGraph, otherId)
const kept = () => gateContextOf(targetOf(gateSelection()))!
const writes = () => server.requests.writes()
type W = VueWrapper<any>
const sections = (w: W) => w.findAll('[data-test="designer-inspector-section"]').map(section => section.attributes('data-key'))
const control = (w: W) => w.get('[data-test="check-settings-target"]')
const optionNames = (w: W) => w.findAll('[data-test="check-settings-target"] option').map(o => o.text())

async function openSettings(w: W) {
  await w.get('[data-test="designer-inspector-tabs"] [data-tab="settings"]').trigger('click')
  await settle(3)
  expect(w.get('[data-test="designer-inspector-body"]').attributes('data-tab')).toBe('settings')
}

/**
 * Back on the settings tab with a timed-out lookup and no kept list: no candidate is made up -- only the inherited name,
 * marked unverified (the lookup alone no longer locks the control).
 */
async function expectNoListAfterTimeout(w: W) {
  lookupFails('timeout')
  await select(w, gateSelection())
  await openSettings(w)
  expect(kept().settings.value?.mergeTargetState?.status).toBe('timeout')
  expect(kept().cachedTargets()).toBeNull()
  expect(optionNames(w)).toEqual(['feature/v0.2.0 (미검증)'])
  expect(control(w).attributes('disabled')).toBeUndefined()
  expect((control(w).element as HTMLSelectElement).value).toBe('feature/v0.2.0')
  expect(w.find('[data-test="check-settings-target-display"]').exists()).toBe(false)
  expect(w.get('[data-test="check-settings-refresh"]').attributes('disabled')).toBeUndefined()
  expect(writes()).toEqual([])
}

async function mountOnGate() {
  const w = await mountGateFrame(server)
  await openSettings(w)
  expect(sections(w)).toEqual(['checkSettings'])
  expect(optionNames(w)).toEqual(LIST)
  expect(kept().targetCache.value?.options).toEqual(LIST)
  return w
}

async function select(w: W, selection: FlowGraphSelection | null) {
  await w.setProps({ selection })
  await settle(3)
}

describe('the kept merge target list follows the Inspector selection', () => {
  it('check card -> a card of another kind (CheckSettings unmounted) -> check card: the list is gone and a failed lookup offers none', async () => {
    const w = await mountOnGate()
    await select(w, otherSelection())
    // The other kind of card has its own settings parts: CheckSettings is gone, and with it the card's selection.
    expect(w.find('[data-test="check-settings-target"]').exists()).toBe(false)
    expect(sections(w)).not.toContain('checkSettings')
    expect(kept().active()).toBe(false)
    expect(kept().targetCache.value).toBeNull()
    expect(kept().cachedTargets()).toBeNull()
    lookupFails('timeout')
    await select(w, gateSelection())
    expect(sections(w)).toEqual(['checkSettings'])
    expect(kept().settings.value?.mergeTargetState?.status).toBe('timeout')
    expect(kept().cachedTargets()).toBeNull()
    expect(optionNames(w)).toEqual(['feature/v0.2.0 (미검증)'])
    expect(control(w).attributes('disabled')).toBeUndefined()
    expect((control(w).element as HTMLSelectElement).value).toBe('feature/v0.2.0')
    expect(w.find('[data-test="check-settings-target-display"]').exists()).toBe(false)
    expect(w.find('[data-test="check-settings-target-state"]').exists()).toBe(true)
    expect(w.get('[data-test="check-settings-refresh"]').attributes('disabled')).toBeUndefined()
    expect(writes()).toEqual([])
    // A read sent after the return keeps candidates again.
    lookupSucceeds()
    await kept().reload()
    await settle(3)
    expect(kept().targetCache.value?.options).toEqual(LIST)
  })

  it('a GET sent on the check card and answered ok after moving to another kind of card keeps no list', async () => {
    const w = await mountOnGate()
    const late = apiFake.hold()
    let armed = true
    apiFake.on(SETTINGS_READ_ROUTE, () => {
      if (!armed) return apiFake.ok(structuredClone(server.settings))
      armed = false
      return late.reply
    })
    const pending = kept().reload()
    await settle(3)
    await select(w, otherSelection())
    expect(kept().targetCache.value).toBeNull()
    late.release(apiFake.ok(structuredClone(server.settings)))
    await pending
    await settle(3)
    expect(kept().settings.value?.mergeTargetState?.status).toBe('ok')
    expect(kept().targetCache.value).toBeNull()
    lookupFails('timeout')
    await select(w, gateSelection())
    expect(kept().cachedTargets()).toBeNull()
    expect(optionNames(w)).toEqual(['feature/v0.2.0 (미검증)'])
    expect(control(w).attributes('disabled')).toBeUndefined()
    expect((control(w).element as HTMLSelectElement).value).toBe('feature/v0.2.0')
  })

  it('shows only the settings tab; reselecting the same card retains the confirmed list', async () => {
    const w = await mountOnGate()
    expect(w.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').map(tab => tab.attributes('data-tab'))).toEqual(['settings'])
    await select(w, { ...gateSelection() })
    expect(kept().active()).toBe(true)
    expect(kept().targetCache.value?.options).toEqual(LIST)
    lookupFails('timeout')
    await kept().reload()
    await settle(3)
    expect(kept().settings.value?.mergeTargetState?.status).toBe('timeout')
    expect(kept().cachedTargets()).toEqual(LIST)
    expect(optionNames(w)).toEqual(LIST)
    expect(control(w).attributes('disabled')).toBeUndefined()
  })

  it('nothing selected any more leaves the card as well', async () => {
    const w = await mountOnGate()
    await select(w, null)
    expect(kept().active()).toBe(false)
    expect(kept().targetCache.value).toBeNull()
  })

  it('a failed refresh on the same check card keeps the list and still sends the selected target to the server', async () => {
    const w = await mountOnGate()
    lookupFails('timeout')
    const reads = server.requests.settingsReads().length
    await kept().reload()
    await settle(3)
    expect(server.requests.settingsReads().length).toBeGreaterThan(reads)
    expect(kept().settings.value?.mergeTargetState?.status).toBe('timeout')
    expect(kept().cachedTargets()).toEqual(LIST)
    expect(optionNames(w)).toEqual(LIST)
    expect(control(w).attributes('disabled')).toBeUndefined()
    expect(w.find('[data-test="check-settings-target-state"]').exists()).toBe(true)
    expect(w.get('[data-test="check-settings-refresh"]').attributes('disabled')).toBeUndefined()
    // A kept candidate is still chosen through the same PATCH with the shown version; the server judges it again.
    apiFake.on(SETTINGS_WRITE_ROUTE, request => {
      const { field: name, value } = request.body as { field: string; value: unknown }
      const fields = server.settings.fields as Record<string, unknown>
      server.settings = {
        ...server.settings,
        settings_version: (server.settings.settings_version as number) + 1,
        fields: { ...fields, [name]: field(value, true) },
      }
      lookupFails('timeout')
      return apiFake.ok(structuredClone(server.settings))
    })
    await control(w).setValue('release/local')
    await settle(3)
    expect(writes()).toHaveLength(1)
    const sent = writes()[0] as RecordedRequest
    expect(sent.path.endsWith('/settings')).toBe(true)
    expect(sent.body).toEqual({ field: 'merge_target_branch', value: 'release/local', expected_settings_version: 6 })
    expect(sent.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    expect(kept().settings.value?.settingsVersion).toBe(7)
    expect(kept().cachedTargets()).toEqual(LIST)
    expect(optionNames(w)).toEqual(LIST)
    expect(control(w).attributes('disabled')).toBeUndefined()
  })

  it('check card -> another check card: the first card is left', async () => {
    const w = await mountOnGate()
    await select(w, otherGateSelection())
    expect(kept().active()).toBe(false)
    expect(kept().targetCache.value).toBeNull()
    await expectNoListAfterTimeout(w)
  })

  it('check card -> nothing selected, then reopening and closing the Inspector: the card is left', async () => {
    const w = await mountOnGate()
    await select(w, null)
    expect(kept().active()).toBe(false)
    expect(kept().targetCache.value).toBeNull()
    await expectNoListAfterTimeout(w)
    w.unmount()
    lookupSucceeds()
    const again = await mountOnGate()
    expect(kept().active()).toBe(true)
    again.unmount()
    await settle(3)
    expect(kept().active()).toBe(false)
    expect(kept().targetCache.value).toBeNull()
  })
})
