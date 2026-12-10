import { beforeEach, describe, expect, it } from 'vitest'
import WorkPlanActions from '@/features/designer/inspector/features/workPlan/WorkPlanActions.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const REQ = targetOf(SELECTIONS.unassigned)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('WorkPlanActions', () => {
  // Two icon buttons of the same kind as the more-menu button: no text label, the name and the reason in the tooltip.
  it('draws the deploy and redeploy buttons as icon buttons that are off with the reason the status read gave', async () => {
    const status = apiFake.on(
      'GET /api/v1/documents/:doc/work-plan/deploy',
      apiFake.ok({
        doc_id: REQ.docId,
        flow_id: REQ.flowId,
        wp_node_key: 'gn_wp',
        ownership: 'v01',
        wp_revision_no: 1,
        deployable: false,
        reason: 'flow_owned_by_v01',
        deployed_count: 0,
        target_count: 2,
        missing_count: 2,
        orphan_count: 0,
        mismatch_count: 0,
        cards: [],
        modes: { first: false, add: false, cleanup: false },
      }),
    )
    const { wrapper } = await mountApp(WorkPlanActions, { props: { target: withFacts(REQ, 'WP') } })
    await settle()
    expect(status.requests.map((request) => request.path)).toContain(`/api/v1/documents/${REQ.docId}/work-plan/deploy`)
    const buttons = [wrapper.get('[data-test="work-plan-deploy"]'), wrapper.get('[data-test="work-plan-redeploy"]')]
    expect(buttons.map((button) => button.classes())).toEqual([
      expect.arrayContaining(['ui-icon-btn', 'ui-icon-btn--sm', 'ui-icon-btn--secondary']),
      expect.arrayContaining(['ui-icon-btn--sm', 'ui-icon-btn--secondary']),
    ])
    expect(buttons.map((button) => button.attributes('aria-label'))).toEqual(['전개', '재전개'])
    for (const button of buttons) {
      expect(button.text()).not.toMatch(/전개/)
      expect(button.attributes('disabled')).toBeDefined()
      expect(button.attributes('title')).toMatch(/ — v0\.1이 진행하는 흐름입니다$/)
    }
  })
})
