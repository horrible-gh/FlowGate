import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setWorkPlanStepEditHandler } from '@/features/workPlanWindow'
import { omitEligible } from '@/features/workPlanWindow/workPlanEditModel'
import { omit, serveDeploy, statusAnswer, type DeployServer } from '@testkit/seed/features/workPlanWindow/omitDeployHost'
import { PLAN_DOC, click, mountWindows, open, q, resetWindows, row, servePlan, typeInto, type PlanServer } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { hiddenPlanBody, planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

// The rows of the work plan edit window that offer 「지시 생략」 and the reasons the button is off.
let plan: PlanServer
let deploy: DeployServer

beforeEach(async () => {
  resetWindows()
  plan = servePlan()
  deploy = serveDeploy()
  await mountWindows()
})

afterEach(resetWindows)

describe('「Skip instruction」: the rows that offer it and when it is off', () => {
  it('the rule: N / T instruction and D / P / L / DB Steps; not TS, a result, a locked Step, DS or T2', () => {
    const of = (type: string, pair_role: string, locked = false) => omitEligible({ type, pair_role: pair_role as any, locked })
    expect([of('N', 'instruction'), of('T', 'instruction'), of('D', 'single'), of('P', 'single'), of('L', 'single'), of('DB', 'single')]).toEqual([true, true, true, true, true, true])
    expect([of('TS', 'instruction'), of('TR', 'result'), of('NR', 'result'), of('TR2', 'result'), of('TSR', 'result', true), of('T', 'instruction', true), of('DS', 'single'), of('T2', 'instruction')]).toEqual([false, false, false, false, false, false, false, false])
  })

  it('an icon beside ✎ on the eligible rows only; text set → 「Has content」; the tooltips name it by the row', async () => {
    await open()
    expect(deploy.statusReads()).toBe(1)
    for (const id of ['c_t1|result', 'c_t2|result', 'c_ts1|main', 'c_ts1|result']) expect(omit(id)).toBeNull()
    expect(omit('c_d1|main')!.disabled).toBe(false)
    expect(omit('c_d1|main')!.title).toBe('설계 지시 생략')
    expect(omit('c_t2|main')!.disabled).toBe(false)
    expect(omit('c_t2|main')!.title).toBe('지시 생략')
    expect(omit('c_t1|main')!.disabled).toBe(true)
    expect(omit('c_t1|main')!.title).toBe('지시 생략 — 내용 있음')
    // Beside ✎, in the same last cell.
    expect(omit('c_t2|main')!.parentElement?.classList.contains('wpe-pencil')).toBe(true)
    expect(q('wp-edit-step-edit', omit('c_t2|main')!.parentElement!)).not.toBeNull()
  })

  it('a hidden DS / T2 row draws no icon (it is not drawn at all)', async () => {
    plan.answer = planReadAnswer({ body: hiddenPlanBody() })
    await open()
    expect(row('c_ds1|main')).toBeNull()
    expect(row('c_t21|main')).toBeNull()
    expect(omit('c_d1|main')).not.toBeNull()
  })

  it('only an attachment is content too', async () => {
    const body = planBody() as Record<string, any>
    body.steps[3] = { ...body.steps[3], pre_instruction_attachment: { doc_id: PLAN_DOC, filename: 'r_2.txt', original_filename: 'b.txt', content_sha256: 'b'.repeat(64) } }
    plan.answer = planReadAnswer({ body })
    await open()
    expect(omit('c_t2|main')!.disabled).toBe(true)
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 내용 있음')
  })

  it('the window locked (read only, final approval): off with the lock’s own words', async () => {
    await open({ external: () => 'read_only' })
    expect(omit('c_t2|main')!.disabled).toBe(true)
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 읽기 전용으로 열린 작업계획입니다.')
    resetWindows()
    plan.answer = planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' })
    await open()
    expect(omit('c_d1|main')!.title).toBe('설계 지시 생략 — 최종 승인된 작업계획은 편집할 수 없습니다.')
  })

  it('unsaved edits: 「Save first」', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '바뀐 메모')
    expect(omit('c_t2|main')!.disabled).toBe(true)
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 먼저 저장')
  })

  it('the row’s Step window open: off for that row only', async () => {
    setWorkPlanStepEditHandler({ open: () => undefined, openRow: (docId, rowId) => docId === PLAN_DOC && rowId === 'c_t2|main' })
    await open()
    expect(omit('c_t2|main')!.disabled).toBe(true)
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 단계 편집 창이 열려 있음')
    expect(omit('c_d1|main')!.disabled).toBe(false)
  })

  it.each([
    ['not deployable (a v0.1 Flow)', () => statusAnswer({ deployable: false, reason: 'flow_owned_by_v01', ownership: 'v01' })],
    ['not deployable (not a card plan)', () => statusAnswer({ deployable: false, reason: 'wp_not_on_card', wp_node_key: null })],
    ['not deployable (the run lock)', () => statusAnswer({ deployable: false, reason: 'graph_run_locked' })],
    ['the status read failed', () => null],
  ])('%s: 「Cannot deploy」', async (_name, status) => {
    deploy.status = status()
    await open()
    expect(omit('c_t2|main')!.disabled).toBe(true)
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 전개 불가')
    expect(omit('c_d1|main')!.title).toBe('설계 지시 생략 — 전개 불가')
  })

  it('the status is read when the window opens and again after a plain [Save]', async () => {
    await open()
    expect(deploy.statusReads()).toBe(1)
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '메모')
    await click(q('wp-edit-save'))
    expect(plan.saves()).toHaveLength(1)
    expect(deploy.statusReads()).toBe(2)
    expect(deploy.posts()).toEqual([])
  })
})
