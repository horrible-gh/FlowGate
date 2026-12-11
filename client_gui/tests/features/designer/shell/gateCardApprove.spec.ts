import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { apiFake, type Hold } from '@testkit/network/apiFake'
import { doubleClick, groupNode, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  CONFIRMED_RUN,
  GATE_FLOW,
  GATE_SETTINGS,
  canvasOfGate,
  gate,
  runOf,
} from '@testkit/seed/features/designer/shell/gateCardApproveReplies'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

const TREES = {
  p: [
    groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
    groupNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
    groupNode({ id: GATE_FLOW, parent_id: 'module:p:ui', node_type: 'group', label: 'Graph', number: '0001' }),
  ],
}

let run: ReturnType<typeof runOf> = runOf('open', gate())
const decisions: unknown[] = []
let pendingDecision: Hold = apiFake.hold()

/** Serve the gate Flow: its run (read at each request), its settings, and a decision that waits until the test answers it. */
function serveGateFlow(): void {
  run = runOf('open', gate())
  decisions.length = 0
  prepareShell({ trees: TREES })
  apiFake.on(`GET /api/v1/flows/${GATE_FLOW}/canvas`, apiFake.ok(canvasOfGate()))
  apiFake.on(`GET /api/v1/flows/${GATE_FLOW}/runs/current`, () => apiFake.ok({ ok: true, run }))
  apiFake.on(`GET /api/v1/flows/${GATE_FLOW}/nodes/gn_gate/settings`, apiFake.ok(GATE_SETTINGS))
  pendingDecision = apiFake.hold()
  apiFake.on('POST /api/v1/runs/run_g/nodes/gn_gate/gate-decision', (request) => {
    decisions.push(request.body)
    return pendingDecision.reply
  })
}

/** Mount the Designer shell and open the Graph Flow from the Explorer. */
async function openGraph(): Promise<VueWrapper> {
  const wrapper = await mountDesignerShell('p')
  await doubleClick(wrapper, 'UI 개선')
  await doubleClick(wrapper, 'Graph')
  return wrapper
}

const gateCard = (wrapper: VueWrapper) => wrapper.get('[data-test="designer-canvas-node"][data-node-id="gn_gate"]')

describe('the confirm card approves on the mounted shell', () => {
  it('cancels from the mounted canvas through its shared Inspector context', async () => {
    serveGateFlow()
    run = runOf('open', gate({ can_cancel: true }))
    apiFake.on('POST /api/v1/runs/run_g/nodes/gn_gate/gate-cancel', (request) => {
      decisions.push(request.body)
      run = runOf('pending', gate({ can_decide: false, can_cancel: false }))
      return apiFake.ok({ ok: true, run })
    })
    const wrapper = await openGraph()
    await gateCard(wrapper).get('[data-test="designer-canvas-node-cancel"]').trigger('click')
    await settle(6)
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toEqual([])
    const confirm = Array.from(document.querySelectorAll('.ui-confirm-actions button')).find((el) => el.textContent === '취소')
    expect(confirm).toBeDefined()
    const confirmButton = confirm as HTMLButtonElement
    confirmButton.click()
    await settle(6)
    expect(decisions).toHaveLength(1)
    expect(decisions[0]).toMatchObject({ expected_attempt_id: 'att_1', expected_settings_version: 3 })
    expect(decisions[0]).not.toHaveProperty('decision')
    expect(gateCard(wrapper).find('[data-test="designer-canvas-node-cancel"]').exists()).toBe(false)
  })

  it('shows [Approve] while the server says can_decide and sends one confirm through the Inspector path', async () => {
    serveGateFlow()
    const wrapper = await openGraph()
    const button = gateCard(wrapper).find('[data-test="designer-canvas-node-approve"]')
    expect(button.exists()).toBe(true)
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    await button.trigger('click')
    await settle(8)
    expect(decisions).toHaveLength(1)
    expect(decisions[0]).toMatchObject({ decision: 'confirm', expected_attempt_id: 'att_1', expected_settings_version: 3 })
    expect(typeof (decisions[0] as { request_id?: unknown }).request_id).toBe('string')
    expect(gateCard(wrapper).attributes('aria-selected') ?? gateCard(wrapper).classes().join(' ')).not.toMatch(/true|selected/)
    run = CONFIRMED_RUN
    pendingDecision.release(apiFake.ok({
      ok: true,
      run: CONFIRMED_RUN,
      decision: { decision_id: 'd1', status: 'succeeded', result: 'confirmed' },
      job: null,
    }))
    await settle(8)
    expect(gateCard(wrapper).find('[data-test="designer-canvas-node-approve"]').exists()).toBe(false)
  })

  it.each([
    ['pending', 'pending', gate({ can_decide: false })],
    ['a decision in progress', 'open', gate({ can_decide: false, decision_in_progress: true })],
    ['open but not decidable', 'open', gate({ can_decide: false })],
  ])('offers no [Approve] when %s', async (_name, status, gateState) => {
    serveGateFlow()
    run = runOf(status as string, gateState as Record<string, unknown>)
    const wrapper = await openGraph()
    expect(gateCard(wrapper).find('[data-test="designer-canvas-node-approve"]').exists()).toBe(false)
    await settle(6)
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toEqual([])
  })
})
