import { beforeEach, describe, expect, it } from 'vitest'
import DesignSlots from '@/features/designer/inspector/features/designCard/DesignSlots.vue'
import GateSlots from '@/features/designer/inspector/features/gateCard/GateSlots.vue'
import RequirementSlots from '@/features/designer/inspector/features/requirementCard/RequirementSlots.vue'
import WorkPlanTab from '@/features/designer/inspector/features/workPlan/WorkPlanTab.vue'
import InspectorSlotList from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  decisionMountProvider,
  decisionProviderServer,
  decisionProviderTarget,
} from '@testkit/seed/features/designer/inspector/parts/decisionProviders'
import { settle } from '@testkit/time/settle'

// Each card part hands the selected card to the real decision rows: the rows read the card's decisions and send the pressed slot and document.

beforeEach(() => {
  installInspectorFeatureMessages()
})

describe('the decision rows drawn by each card part', () => {
  it.each([
    { name: 'Design', component: DesignSlots, type: 'D', slots: ['instruction', 'report'], custom: false, rows: ['instruction', 'report'] },
    { name: 'Gate custom', component: GateSlots, type: 'X', slots: ['instruction', 'report'], custom: true, rows: ['instruction', 'report'] },
    { name: 'Requirement', component: RequirementSlots, type: 'R', slots: ['requirement', 'delegation'], custom: false, rows: ['document'] },
    { name: 'WorkPlan', component: WorkPlanTab, type: 'WP', slots: ['plan'], custom: false, rows: ['plan'] },
  ])('$name keeps the card, the row icons and the identity of the pressed slot and document', async ({ component, type, slots, custom, rows }) => {
    const server = decisionProviderServer(slots)
    const wrapper = await decisionMountProvider(component, decisionProviderTarget(type, slots, custom))
    expect(wrapper.getComponent(InspectorSlotList).props('decisions')).toBeDefined()
    expect(server.reads().map((request) => request.path)).toContain('/api/v1/flows/f_provider/nodes/gn_provider/documents/decisions')
    expect(wrapper.findAll('[data-test="inspector-document-decision"]')).toHaveLength(rows.length)
    for (const key of rows) {
      const row = wrapper.get(`[data-slot="${key}"]`)
      const button = row.get('[data-test="inspector-document-decision"]')
      expect(button.attributes('disabled')).toBeUndefined()
      expect(row.findAll('button').at(-1)!.attributes('data-test')).toBe('inspector-document-decision')
      expect(row.find('[data-test="inspector-slot-history"]').exists()).toBe(true)
      expect(row.find('[data-test="inspector-slot-open"]').exists()).toBe(true)
      await button.trigger('click')
      await settle()
      const slot = key === 'document' ? 'requirement' : key
      const sent = server.writes().at(-1)!
      expect(sent.path).toBe(`/api/v1/flows/f_provider/nodes/gn_provider/documents/${slot}/decision`)
      expect(sent.body).toMatchObject({ doc_id: `doc_${slot}`, expected_revision: 2, expected_decision_version: 7 })
    }
    if (slots.includes('delegation')) {
      expect(wrapper.get('[data-slot="delegation"]').find('[data-test="inspector-document-decision"]').exists()).toBe(false)
    }
  })
})
