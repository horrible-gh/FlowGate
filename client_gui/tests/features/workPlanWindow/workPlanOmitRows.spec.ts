import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { closeAllWorkPlanEditWindows } from '@/features/workPlanWindow'
import { settle } from '@testkit/time/settle'
import { omitEligible } from '@/features/workPlanWindow/workPlanEditModel'
import { serveDeploy, statusAnswer, type DeployServer } from '@testkit/seed/features/workPlanWindow/omitDeployHost'
import { PLAN_DOC, mountWindows, open, q, qa, resetWindows, row, servePlan, typeInto, type PlanServer } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { hiddenPlanBody, planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

let plan: PlanServer
let deploy: DeployServer

beforeEach(async () => {
  resetWindows()
  plan = servePlan()
  deploy = serveDeploy()
  deploy.status = statusAnswer({ deployable: false, reason: 'work_plan_retired', modes: { first: false, add: false, cleanup: false } })
  await mountWindows()
})
afterEach(resetWindows)

describe('historical plan row display', () => {
  it('the legacy eligibility rule still distinguishes instruction and result steps', () => {
    const of = (type: string, pair_role: string, locked = false) => omitEligible({ type, pair_role: pair_role as any, locked })
    expect([of('N', 'instruction'), of('T', 'instruction'), of('D', 'single'), of('P', 'single'), of('L', 'single'), of('DB', 'single')]).toEqual([true, true, true, true, true, true])
    expect([of('TS', 'instruction'), of('TR', 'result'), of('NR', 'result'), of('TR2', 'result'), of('TSR', 'result', true), of('T', 'instruction', true), of('DS', 'single'), of('T2', 'instruction')]).toEqual([false, false, false, false, false, false, false, false])
  })

  it('shows the normal pencil and existing instruction content marks but never a deploy shortcut', async () => {
    await open()
    expect(qa('wp-edit-step-omit')).toEqual([])
    expect(q('wp-edit-step-edit', row('c_t2|main')!)).not.toBeNull()
    expect(q('wp-edit-step-instruction', row('c_t1|main')!)).not.toBeNull()
    expect(q('wp-edit-step-instruction', row('c_t2|main')!)).toBeNull()
  })

  it('hidden DS and T2 rows remain absent while visible design rows keep their normal edit control', async () => {
    plan.answer = planReadAnswer({ body: hiddenPlanBody() })
    await open()
    expect(row('c_ds1|main')).toBeNull()
    expect(row('c_t21|main')).toBeNull()
    expect(q('wp-edit-step-edit', row('c_d1|main')!)).not.toBeNull()
    expect(qa('wp-edit-step-omit')).toEqual([])
  })

  it('an attachment alone still displays the instruction content mark', async () => {
    const body = planBody() as Record<string, any>
    body.steps[3] = { ...body.steps[3], pre_instruction_attachment: { doc_id: PLAN_DOC, filename: 'r_2.txt', original_filename: 'b.txt', content_sha256: 'b'.repeat(64) } }
    plan.answer = planReadAnswer({ body })
    await open()
    expect(q('wp-edit-step-instruction', row('c_t2|main')!)).not.toBeNull()
    expect(qa('wp-edit-step-omit')).toEqual([])
  })

  it('read-only and approved historical plans do not expose the retired action', async () => {
    await open({ external: () => 'read_only' })
    expect(q('wp-edit-lock')?.dataset.reason).toBe('read_only')
    expect(qa('wp-edit-step-omit')).toEqual([])
    closeAllWorkPlanEditWindows()
    await settle(3)
    plan.answer = planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' })
    await open()
    await settle(3)
    expect(q('wp-edit-lock')?.dataset.reason).toBe('final_approved')
    expect(qa('wp-edit-step-omit')).toEqual([])
  })

  it('an unsaved note does not initiate a deployment', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '바뀐 메모')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(qa('wp-edit-step-omit')).toEqual([])
    expect(plan.saves()).toEqual([])
    expect(deploy.posts()).toEqual([])
  })

  it('a failed status read does not resurrect the retired action', async () => {
    deploy.status = null
    await open()
    expect(deploy.statusReads()).toBe(1)
    expect(qa('wp-edit-step-omit')).toEqual([])
    expect(q('wp-edit-step-edit', row('c_t2|main')!)).not.toBeNull()
    expect(deploy.posts()).toEqual([])
  })
})
