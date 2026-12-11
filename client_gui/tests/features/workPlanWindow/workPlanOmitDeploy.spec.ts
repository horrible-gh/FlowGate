// The one-click instruction approval/deployment feature was removed. Historical plans still open and save,
// but no client action can initiate an obsolete deployment. The status says "work_plan_retired".
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { serveDeploy, statusAnswer, type DeployServer } from '@testkit/seed/features/workPlanWindow/omitDeployHost'
import { click, mountWindows, open, q, qa, resetWindows, row, servePlan, typeInto, type PlanServer } from '@testkit/seed/features/workPlanWindow/planEditHost'

let plan: PlanServer
let deploy: DeployServer

beforeEach(async () => {
  resetWindows()
  plan = servePlan()
  deploy = serveDeploy()
  deploy.status = statusAnswer({ deployable: false, reason: 'work_plan_retired', modes: { first: false, add: false, cleanup: false } })
  deploy.preview = () => httpError(410, { code: 'work_plan_retired' })
  deploy.execute = () => httpError(410, { code: 'work_plan_retired' })
  await mountWindows()
})
afterEach(resetWindows)

describe('historical work plans after deployment retirement', () => {
  it.each([0, 2])('opens a historical plan with %s deployed cards without the omit or deploy shortcut', async (deployedCount) => {
    deploy.status = { ...deploy.status, deployed_count: deployedCount }
    await open()
    expect(deploy.statusReads()).toBe(1)
    expect(qa('wp-edit-step').length).toBeGreaterThan(0)
    expect(qa('wp-edit-step-omit')).toEqual([])
    expect(q('wp-edit-step-edit', row('c_t2|main')!)).not.toBeNull()
    expect(plan.saves()).toEqual([])
    expect(deploy.posts()).toEqual([])
  })

  it('a normal edit of an existing plan saves the note without previewing or deploying', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '메모 수정')
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    expect(plan.saves()[0].body.steps.find((step: any) => step.key === 'T#2')).toMatchObject({ note: '메모 수정', pre_instruction_text: null })
    expect(deploy.statusReads()).toBe(2)
    expect(deploy.posts()).toEqual([])
    expect(apiFake.sequence().filter(request => /^POST .*\/deploy/.test(request))).toEqual([])
    expect(qa('wp-edit-step-omit')).toEqual([])
  })
})
