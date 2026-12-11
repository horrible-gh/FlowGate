import { describe, expect, it, vi } from 'vitest'
import { computed, ref } from 'vue'
import GateActions from '@/features/designer/inspector/features/gateCard/GateActions.vue'
import { gateActions } from '@/features/designer/inspector/features/gateCard/gateCardModel'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { gateServer, mountGate } from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { settle } from '@testkit/time/settle'

const GATE = targetOf(SELECTIONS.graphGate)

describe('a gate has no rejection', () => {
  it('renders only the approval even when a supplied old state says reject is visible', async () => {
    installInspectorFeatureMessages()
    const decide = vi.fn()
    const shown = { visible: true, enabled: true, reason: null }
    const state = { actions: computed(() => ({ confirm: shown, reject: shown })), busy: ref(null), failureKey: ref(null), decide }
    const { wrapper } = await mountApp(GateActions, { props: { target: GATE, state } })
    const confirm = wrapper.get('[data-test="gate-confirm"]')
    expect(wrapper.find('[data-test="gate-reject"]').exists()).toBe(false)
    await confirm.trigger('click')
    expect(decide).toHaveBeenCalledWith('confirm')
    expect(decide).toHaveBeenCalledTimes(1)
  })

  it('never enables or shows the rejection in the gate actions', () => {
    const open = { status: 'idle', nodes: [{ nodeKey: GATE.nodeId, status: 'open', gate: { can_decide: true } as never }] }
    const actions = gateActions(GATE, open)
    expect(actions.confirm.enabled).toBe(true)
    expect(actions.reject).toEqual({ visible: false, enabled: false, reason: null })
  })

  it('draws no reject action and sends no reject request', async () => {
    const server = gateServer()
    const wrapper = await mountGate(server)
    expect(wrapper.get('[data-test="gate-confirm"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="gate-reject"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="gate-reject-dialog"]').exists()).toBe(false)
    await settle()
    expect(server.requests.decisions()).toEqual([])
  })
})
