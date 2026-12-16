import { describe, expect, it } from 'vitest'
import { workPlanDeployActions, workPlanSlotState } from '@/features/designer/inspector/features/workPlan/workPlanModel'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const REQ = targetOf(SELECTIONS.unassigned)

describe('workPlanDeployActions', () => {
  it('draws the deploy and redeploy actions off with their reason, and the plan state follows the document', () => {
    const status = { ownership: 'unassigned', deployable: true, reason: null, deployedCount: 0, targetCount: 2 }
    const target = withFacts(REQ, 'WP')
    // Not deployed with two targets: deploy only; redeploy and its items say why not.
    const fresh = workPlanDeployActions({ target, status, statusFailed: false, busy: false })
    expect(fresh.deploy).toEqual({ visible: true, enabled: true, reason: null })
    expect(fresh.redeploy).toEqual({ visible: true, enabled: false, reason: 'reason.not_deployed' })
    expect(fresh.add.enabled).toBe(false)
    expect(fresh.cleanup.enabled).toBe(false)
    // Deployed: redeploy with both items; deploy says it is deployed.
    const deployed = workPlanDeployActions({ target, status: { ...status, deployedCount: 2 }, statusFailed: false, busy: false })
    expect(deployed.deploy).toEqual({ visible: true, enabled: false, reason: 'reason.deployed' })
    expect([deployed.redeploy.enabled, deployed.add.enabled, deployed.cleanup.enabled]).toEqual([true, true, true])
    // No document: every action is off with the same reason, and a Node without a plan keeps the buttons drawn.
    const none = workPlanDeployActions({ target: withFacts(REQ, 'WP', NO_DOCUMENT), status: null, statusFailed: false, busy: false })
    for (const item of Object.values(none)) expect(item).toEqual({ visible: true, enabled: false, reason: 'reason.no_document' })
    expect(workPlanSlotState('approved', 'open')).toMatchObject({ raw: 'approved', tone: 'success' })
    expect(workPlanSlotState(null, 'draft')).toMatchObject({ key: 'slot_state.writing', tone: 'neutral' })
  })
})
