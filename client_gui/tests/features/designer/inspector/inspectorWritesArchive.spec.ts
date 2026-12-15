import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h, type PropType } from 'vue'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { commandCardSave, commandCardStart } from '@/features/designer/inspector/features/commandCard/useCommandCard'
import { provideCardSettings } from '@/features/designer/inspector/features/settings/useCardSettings'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { INSPECTOR_HOST, flowWritableOf } from '@/features/designer/inspector/inspectorHost'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

// F190-4: the Inspector shows the archive lock as last answered (kept while the Flow's archive state is read again), so a
// write the screen lets through asks the Host's archive answer before it is sent: it waits while that state is read
// again, goes on "open", and is not sent on "archived" or no answer.

const PROJECT = 'flowgate'
const FLOW = 'flowgate.plan'
const NODE = 'gn_wp'
const WP_DOC = 'flowgate.plan.wp-WP'
const SETTINGS_PATH = `/api/v1/flows/${FLOW}/nodes/${NODE}/settings`
const FIELDS: readonly (readonly [string, unknown, readonly unknown[] | null])[] = [
  ['pre_instruction_auto', false, [true, false]],
  ['run_ai', null, null],
  ['review_ai', null, null],
  ['hold', false, [true, false]],
]

let stored: Record<string, unknown> = {}

const answer = () => ({
  ok: true,
  flow_id: FLOW,
  node_key: NODE,
  card_kind: 'plan',
  locked: false,
  fields: Object.fromEntries(FIELDS.map(([name, def, choices]) => [name, { value: name in stored ? stored[name] : def, stored: name in stored, default: def, choices }])),
})

function write(request: RecordedRequest): Reply {
  const { field, value } = request.body as { field: string; value: unknown }
  stored[field] = value
  return apiFake.ok(answer())
}

const CARD: FlowGraphNode = {
  id: NODE,
  kind: 'plan',
  title: '작업계획',
  state: 'draft',
  docType: 'WP',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'WP', paletteItemId: null, label: '작업계획', assignee: null, rootBound: false },
  document: { docId: WP_DOC, typeCode: 'WP', seq: 6, title: '작업계획', docReviewStatus: null, status: 'open', supersedes: [] },
  cardDocuments: [{ slot: 'plan', docType: 'WP', author: 'human', docId: WP_DOC, title: '카드 · plan', status: 'open', docReviewStatus: null }],
  slot: null,
  nodeRun: null,
}
const GRAPH: FlowGraph = { flowId: FLOW, nodes: [CARD], edges: [], ownership: 'graph', viewMode: 'draft', draft: null }
const TARGET: InspectorTarget = toInspectorTarget({ projectId: PROJECT, graph: GRAPH, node: CARD })!

const SettingsPanel = defineComponent({
  props: { target: { type: Object as PropType<InspectorTarget>, required: true } },
  setup(props) {
    provideCardSettings(() => props.target)
    return () => h(SettingsTab, { target: props.target })
  },
})

/** The Host's archive check: `open` answers at once (the Flow's "open" answer holds); otherwise it waits for `settle`. */
function archiveCheck(open: boolean | null = null) {
  const asked: string[] = []
  let settleAnswer: ((writable: boolean) => void) | null = null
  return {
    asked,
    flowWritable: (flowId: string) => {
      asked.push(flowId)
      return open ?? new Promise<boolean>((resolve) => { settleAnswer = resolve })
    },
    settle: (writable: boolean) => settleAnswer?.(writable),
  }
}

type W = VueWrapper<any>
async function mountWith(check: ReturnType<typeof archiveCheck>): Promise<W> {
  const { wrapper } = await mountApp(SettingsPanel, {
    props: { target: TARGET },
    provide: { [INSPECTOR_HOST as symbol]: { request: () => undefined, flowWritable: check.flowWritable } },
  })
  await settle(3)
  return wrapper as W
}
const toggle = (w: W) => w.get('[data-test="settings-pre-instruction-switch"]')
const isOn = (w: W) => toggle(w).attributes('aria-checked') === 'true'
const patches = () => apiFake.requests
  .filter((request) => request.method === 'PATCH' && request.path === SETTINGS_PATH)
  .map((request) => { const body = request.body as { field: string; value: unknown }; return [body.field, body.value] })
async function flip(w: W) {
  await toggle(w).trigger('click')
  await settle(3)
}

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
  stored = {}
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/settings', () => apiFake.ok(answer()))
  apiFake.on('PATCH /api/v1/flows/:flow/nodes/:node/settings', write)
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [], execution_policy: { repeat_count_max: 3 } }))
})

describe('a card setting changed while the archive state is read again (shown open, allowed value unknown)', () => {
  it('is not sent before the archive answer, and goes once it answers "open"', async () => {
    const check = archiveCheck()
    const w = await mountWith(check)
    await flip(w)
    expect(check.asked).toEqual([FLOW])
    expect(patches()).toEqual([])
    check.settle(true)
    await settle(3)
    expect(patches()).toEqual([['pre_instruction_auto', true]])
    expect(isOn(w)).toBe(true)
  })

  it('is never sent when the answer is archived or missing, and the switch keeps the stored value', async () => {
    const check = archiveCheck()
    const w = await mountWith(check)
    await flip(w)
    check.settle(false)
    await settle(3)
    expect(patches()).toEqual([])
    expect(isOn(w)).toBe(false)
  })

  it('goes at once when the Flow\'s "open" answer holds', async () => {
    const check = archiveCheck(true)
    const w = await mountWith(check)
    await flip(w)
    expect(check.asked).toEqual([FLOW])
    expect(patches()).toEqual([['pre_instruction_auto', true]])
  })
})

describe('the command card writes', () => {
  it('a save or a run refused by the archive answer is not sent and names the Flow read only', async () => {
    const card = { flowId: FLOW, nodeKey: 'gn_cmd', short: '', title: 'C' }
    const before = apiFake.requests.length
    const refused = { ok: false, failure: { key: 'flow_disposed', message: '', index: null } }
    expect(await commandCardSave(card, [], 1, () => Promise.resolve(false))).toEqual(refused)
    expect(await commandCardStart(card, () => false)).toEqual(refused)
    expect(apiFake.requests.length).toBe(before)
  })
})

describe('the Host archive check a feature asks', () => {
  it('answers the Host\'s check, and lets the write go when there is no Host or no check', async () => {
    expect(flowWritableOf(() => null)(FLOW)).toBe(true)
    expect(flowWritableOf(() => ({ request: () => undefined }))(FLOW)).toBe(true)
    const host = { request: () => undefined, flowWritable: (flowId: string) => Promise.resolve(flowId !== FLOW) }
    expect(await flowWritableOf(() => host)(FLOW)).toBe(false)
    expect(await flowWritableOf(() => host)('other')).toBe(true)
  })
})
