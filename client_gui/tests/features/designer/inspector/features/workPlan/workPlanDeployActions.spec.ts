import { describe, expect, it } from 'vitest'
import {
  workPlanDeployActions,
  type WorkPlanDeployInput,
  type WorkPlanDeployStatusFacts,
} from '@/features/designer/inspector/features/workPlan/workPlanModel'
import { deployTarget } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployServer'

const TARGET = deployTarget()

const facts = (over: Partial<WorkPlanDeployStatusFacts> = {}): WorkPlanDeployStatusFacts => ({
  ownership: 'graph',
  deployable: true,
  reason: null,
  deployedCount: 0,
  targetCount: 2,
  ...over,
})

const actionsOf = (over: Partial<WorkPlanDeployInput>) => workPlanDeployActions({ target: TARGET, status: facts(), statusFailed: false, busy: false, ...over })

describe('workPlanDeployActions', () => {
  it.each<[string, Partial<WorkPlanDeployInput>, string]>([
    ['no document', { target: { ...TARGET, docId: null } }, 'reason.no_document'],
    ['a revision view (read only)', { target: { ...TARGET, readOnly: 'revision' } }, 'reason.read_only_revision'],
    ['an ownership conflict (read only)', { target: { ...TARGET, readOnly: 'conflict' } }, 'reason.ownership_conflict'],
    ['the run lock', { target: { ...TARGET, editLock: 'run' } }, 'reason.run_locked'],
    ['the run state unknown', { target: { ...TARGET, editLock: 'unknown' } }, 'reason.run_unknown'],
    ['a Flow owned by the first version', { status: facts({ ownership: 'v01' }) }, 'reason.owned_by_v01'],
    ['a conflicting Flow', { status: facts({ ownership: 'conflict' }) }, 'reason.ownership_conflict'],
    ['a plan that cannot be edited', { status: facts({ deployable: false, reason: 'wp_not_editable' }) }, 'reason.not_editable'],
    ['a plan not on a card', { status: facts({ deployable: false, reason: 'wp_not_on_card' }) }, 'reason.not_on_card'],
    ['the Graph run lock (server)', { status: facts({ deployable: false, reason: 'graph_run_locked' }) }, 'reason.run_locked'],
    ['an AI run', { status: facts({ deployable: false, reason: 'GROUP_AI_RUN_LOCKED' }) }, 'reason.ai_running'],
    ['the status read failed', { status: null, statusFailed: true }, 'reason.status_failed'],
    ['the status read again failed (an earlier answer kept)', { status: facts({ deployedCount: 0, targetCount: 2 }), statusFailed: true }, 'reason.status_failed'],
    ['the status read again failed (an earlier deployed answer kept)', { status: facts({ deployedCount: 2, targetCount: 2 }), statusFailed: true }, 'reason.status_failed'],
    ['the status not read yet', { status: null }, 'reason.loading'],
    ['a deploy on its way', { busy: true }, 'reason.busy'],
  ])('turns all four actions off with the reason of %s', (_name, over, reason) => {
    const actions = actionsOf(over)
    for (const item of Object.values(actions)) expect(item).toEqual({ visible: true, enabled: false, reason })
  })

  it('offers only the first deployment on a plan with a target and no deployed card', () => {
    const actions = actionsOf({ status: facts({ deployedCount: 0, targetCount: 1 }) })
    expect(actions.deploy.enabled).toBe(true)
    expect([actions.redeploy, actions.add, actions.cleanup].map((item) => [item.enabled, item.reason])).toEqual([
      [false, 'reason.not_deployed'],
      [false, 'reason.not_deployed'],
      [false, 'reason.not_deployed'],
    ])
  })

  it('has nothing to deploy on a plan with no deployed card and no target', () => {
    const actions = actionsOf({ status: facts({ deployedCount: 0, targetCount: 0 }) })
    expect(actions.deploy).toEqual({ visible: true, enabled: false, reason: 'reason.no_targets' })
    expect(actions.redeploy.enabled).toBe(false)
  })

  it('keeps the cleanup redeploy on and the additions off when every quantity of a deployed plan is zero', () => {
    const actions = actionsOf({ status: facts({ deployedCount: 2, targetCount: 0 }) })
    expect(actions.redeploy.enabled).toBe(true)
    expect(actions.add).toEqual({ visible: true, enabled: false, reason: 'reason.no_targets' })
    expect(actions.cleanup).toEqual({ visible: true, enabled: true, reason: null })
  })
})
