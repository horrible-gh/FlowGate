import { beforeEach, describe, expect, it } from 'vitest'
import GateActions from '@/features/designer/inspector/features/gateCard/GateActions.vue'
import GateSlots from '@/features/designer/inspector/features/gateCard/GateSlots.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)
const GATE = targetOf(SELECTIONS.graphGate)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('GateSlots and GateActions', () => {
  it('draws the result box and the disabled decision before a run, and nothing for a Node with no document and no type', async () => {
    const slots = await mountApp(GateSlots, { props: { target: GATE } })
    await settle()
    expect(slots.wrapper.get('[data-test="gate-result"]').text()).toContain('확인 결과')
    expect(slots.wrapper.find('[data-test="gate-result-value"]').exists()).toBe(false)
    expect(slots.wrapper.find('[data-test="gate-confirm"]').exists()).toBe(false)
    const actions = await mountApp(GateActions, { props: { target: GATE } })
    await settle()
    expect(actions.wrapper.get('[data-test="gate-confirm"]').attributes('disabled')).toBeDefined()
    const none = await mountApp(GateSlots, { props: { target: withFacts(GATE, null, { ...NO_DOCUMENT, nodeType: null }) } })
    expect(none.wrapper.find('[data-test="inspector-gate-card"]').exists()).toBe(false)
  })

  it('names the line of a document Node of an open type plainly, without the type code', async () => {
    const { wrapper } = await mountApp(GateSlots, { props: { target: withFacts(SEQUENCE_TR, 'XX', { nodeType: null }) } })
    await settle()
    expect(wrapper.get('[data-test="inspector-slot-name"]').text()).toBe('문서')
    expect(wrapper.text()).not.toContain('XX')
  })

  it('words the confirm button in English when the language is English', async () => {
    const { wrapper } = await mountApp(GateActions, { props: { target: GATE }, locale: 'en' })
    await settle()
    expect(wrapper.get('[data-test="gate-confirm"]').text()).toBe('Approve')
  })
})
