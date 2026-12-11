import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { WORK_PLAN_OMIT_TEXT } from '@/features/workPlanWindow/workPlanEditModel'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  deployCard, executed, mark, notice, omit, sentStep, serveDeploy, statusAnswer, type DeployServer,
} from '@testkit/seed/features/workPlanWindow/omitDeployHost'
import { click, mountWindows, open, q, resetWindows, servePlan, text, type PlanServer } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planBody, planReadAnswer, planStep } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// One click on 「지시 생략」 in the work plan edit window: write the text, save once, preview, deploy, and every way the
// save or the deploy can end.
let plan: PlanServer
let deploy: DeployServer

beforeEach(async () => {
  resetWindows()
  plan = servePlan()
  deploy = serveDeploy()
  await mountWindows()
})

afterEach(resetWindows)

const refuseDeploy = (times: number, code: string, then: (body: any) => ReturnType<DeployServer['execute']>) => {
  let refuse = times
  deploy.execute = (body) => (refuse-- > 0 ? httpError(409, { ok: false, code, message: 'm' }) : then(body))
}
const KEPT_WORDS = '저장했지만 카드의 지시 문서는 그대로 두었습니다.'
const MISMATCH_WORDS = '저장했지만 카드 종류가 달라 지시를 쓰지 않았습니다.'

describe('「Skip instruction」: one click — write, save once, deploy', () => {
  it('no deployed card: the text on the draft (origin human), one PUT, a first preview at the saved revision, its baseline executed', async () => {
    await open()
    await click(omit('c_t2|main'))
    expect(plan.saves()).toHaveLength(1)
    const put = plan.saves()[0]
    expect(put.base_revision_no).toBe(2)
    expect(sentStep(put, 'T#2')).toMatchObject({ pre_instruction_text: WORK_PLAN_OMIT_TEXT, pre_instruction_attachment: null, origin: 'human' })
    expect(WORK_PLAN_OMIT_TEXT).toBe('승인 되었습니다')
    // Only that row changed.
    expect(sentStep(put, 'T#1').pre_instruction_text).toBe('사전 지시')
    expect(sentStep(put, 'D#1').pre_instruction_text).toBeNull()
    expect(deploy.previewBodies()).toEqual([{ mode: 'first', wp_revision_no: 3 }])
    expect(deploy.executeBodies()).toEqual([{ mode: 'first', wp_revision_no: 3, plan_digest: 'digest-1', draft_version: 41, base_revision_no: 1, remove_node_keys: [] }])
    // The PUT went first, then the preview, then the execution.
    expect(apiFake.sequence().filter((line) => /work-plan(\/deploy(\/preview)?)?$/.test(line) && !line.startsWith('GET'))).toEqual([
      expect.stringMatching(/^PUT /), expect.stringMatching(/\/deploy\/preview$/), expect.stringMatching(/\/deploy$/),
    ])
    expect(notice()?.dataset.key).toBe('omitted')
    expect(text(notice())).toBe('지시를 생략하고 전개했습니다.')
    expect(mark('c_t2|main')).not.toBeNull()
    expect(q('wp-edit-unsaved')).toBeNull()
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 내용 있음')
  })

  it('a design row: the D Step’s own pre-instruction (the card’s Design instruction); deployed cards → add', async () => {
    deploy.status = statusAnswer({ deployed_count: 2, modes: { first: false, add: true, cleanup: true } })
    await open()
    await click(omit('c_d1|main'))
    expect(sentStep(plan.saves()[0], 'DSD#1')).toMatchObject({ pre_instruction_text: '승인 되었습니다', origin: 'human' })
    expect(deploy.previewBodies()).toEqual([{ mode: 'add', wp_revision_no: 3 }])
    expect(deploy.executeBodies()[0]).toMatchObject({ mode: 'add', plan_digest: 'digest-1', draft_version: 41 })
    expect(notice()?.dataset.key).toBe('omitted')
  })

  it.each([
    ['409 conflict', httpError(409, { code: 'wp_revision_conflict', updated_by: 'kim', updated_at: 't' }), 'wp-edit-conflict', null],
    ['422 validation', httpError(422, { code: 'validation_failed', errors: [{ loc: 'steps', key: null, code: 'x', params: {}, msg: 'bad' }] }), 'wp-edit-failure', 'validation'],
    ['422 capability (not confirmed for the person)', httpError(422, { code: 'provider_capability_confirmation_required', findings: [{ step_key: 'T#2', step_type: 'T', provider_id: 'aip_old', provider_name: 'Old AI', missing_capabilities: ['source_write'] }] }), 'wp-edit-failure', 'capability'],
    ['423 the AI run', httpError(423, { detail: 'running' }), 'wp-edit-failure', 'ai_running'],
    ['403', httpError(403, { detail: 'no' }), 'wp-edit-failure', 'forbidden'],
  ])('a refused save (%s): the row and the window back as they were, the save’s failure shown, no deploy call', async (_name, reply, banner, kind) => {
    plan.failNextSave(reply)
    await open()
    await click(omit('c_t2|main'))
    expect(plan.saves()).toHaveLength(1)
    expect(deploy.posts()).toEqual([])
    expect(mark('c_t2|main')).toBeNull()
    expect(q('wp-edit-unsaved')).toBeNull()
    expect(q('wp-edit-dirty')).toBeNull()
    expect(q(banner)).not.toBeNull()
    if (kind) expect(q('wp-edit-failure')?.dataset.kind).toBe(kind)
    expect(q('wp-edit-capability')).toBeNull()
    expect(q('wp-edit-capability-confirm')).toBeNull()
    expect(notice()?.dataset.key).not.toBe('omit_deploy_failed')
  })

  it('saved, the deploy refused: 「Saved · Deployment failed」, told apart from a refused save; 「Retry deployment」 sends no PUT, a new preview each time', async () => {
    refuseDeploy(2, 'draft_version_conflict', executed([deployCard('c_t2')]))
    await open()
    await click(omit('c_t2|main'))
    expect(plan.saves()).toHaveLength(1)
    expect(notice()?.dataset.key).toBe('omit_deploy_failed')
    expect(text(notice())).toBe('저장됨 · 전개 실패 — 그래프가 먼저 저장됨')
    expect(q('wp-edit-failure')).toBeNull()
    expect(mark('c_t2|main')).not.toBeNull()
    const retry = omit('c_t2|main')!
    expect(retry.dataset.action).toBe('retry')
    expect(retry.disabled).toBe(false)
    expect(retry.title).toBe('저장됨 · 전개 실패 — 전개 재시도')
    await click(retry)
    await click(omit('c_t2|main'))
    expect(plan.saves()).toHaveLength(1)
    expect(deploy.previewBodies()).toHaveLength(3)
    expect(deploy.executeBodies().map((body) => [body.plan_digest, body.draft_version])).toEqual([['digest-1', 41], ['digest-2', 42], ['digest-3', 43]])
    expect(deploy.previewBodies().every((body) => body.wp_revision_no === 3)).toBe(true)
    expect(notice()?.dataset.key).toBe('omitted')
    expect(omit('c_t2|main')!.dataset.action).toBe('omit')
  })

  it('a blocker after the save: nothing executed, 「Saved · Deployment failed」 (Card linkage) with the retry', async () => {
    deploy.preview = (body) => apiFake.ok(deploy.previewOf(body, { blockers: [{ code: 'deploy_chain_nonlinear', node_keys: ['gn_x'], edge_ids: ['e1'] }], executable: false }))
    await open()
    await click(omit('c_d1|main'))
    expect(plan.saves()).toHaveLength(1)
    expect(deploy.executeBodies()).toEqual([])
    expect(text(notice())).toBe('저장됨 · 전개 실패 — 카드 연결')
    expect(omit('c_d1|main')!.dataset.action).toBe('retry')
  })

  it('a preview with no change: nothing executed, said in one line', async () => {
    deploy.preview = (body) => apiFake.ok(deploy.previewOf(body, { writes: false, no_change: true, executable: false }))
    await open()
    await click(omit('c_t2|main'))
    expect(deploy.executeBodies()).toEqual([])
    expect(notice()?.dataset.key).toBe('omit_no_change')
  })

  it('one at a time: busy while it runs (aria-busy), the other rows off; a second click sends nothing', async () => {
    const held = apiFake.hold()
    deploy.preview = () => held.reply
    await open()
    await click(omit('c_t2|main'))
    expect(omit('c_t2|main')!.getAttribute('aria-busy')).toBe('true')
    expect(omit('c_t2|main')!.disabled).toBe(true)
    expect(omit('c_d1|main')!.disabled).toBe(true)
    expect(omit('c_d1|main')!.title).toBe('설계 지시 생략 — 처리 중')
    await click(omit('c_t2|main'))
    await click(omit('c_d1|main'))
    expect(plan.saves()).toHaveLength(1)
    expect(deploy.previewBodies()).toHaveLength(1)
    held.release(apiFake.ok(deploy.previewOf(deploy.previewBodies()[0])))
    await settle(2)
    expect(deploy.executeBodies()).toHaveLength(1)
    expect(omit('c_t2|main')!.getAttribute('aria-busy')).toBeNull()
  })

  it.each([
    ['instruction_kept', { instruction: 'instruction_kept', instruction_reason: 'has_body' }, 'omit_kept', KEPT_WORDS],
    ['kept_type_mismatch', { result: 'kept_type_mismatch', instruction: null }, 'omit_mismatch', MISMATCH_WORDS],
  ])('a %s result is told as such (not as a success)', async (_name, over, key, words) => {
    deploy.execute = executed([deployCard('c_t2', over)])
    await open()
    await click(omit('c_t2|main'))
    expect(notice()?.dataset.key).toBe(key)
    expect(text(notice())).toBe(words)
    expect(notice()?.classList.contains('is-warning')).toBe(true)
  })

  it.each([
    ['kept_duplicate (the card placed twice)', [deployCard('c_t2', { result: 'kept_duplicate', instruction: null }), deployCard('c_t2', { result: 'kept_duplicate', instruction: null, node_key: 'gn_c_t2_b' })], 'omit_duplicate', '저장했지만 같은 카드가 여럿이라 지시를 쓰지 않았습니다.', 'omit'],
    ['skipped_type (an unregistered type)', [deployCard('c_t2', { result: 'skipped_type', reason: 'doc_type_not_registered', node_key: null, instruction: null })], 'omit_unregistered', '저장했지만 등록되지 않은 문서 종류라 카드를 만들지 않았습니다.', 'omit'],
    ['no entry for the card', [], 'omit_unconfirmed', '저장했지만 전개 결과에서 이 카드의 지시 기록을 확인하지 못했습니다.', 'retry'],
    ['its entry without an instruction write', [deployCard('c_t2', { instruction: null })], 'omit_unconfirmed', '저장했지만 전개 결과에서 이 카드의 지시 기록을 확인하지 못했습니다.', 'retry'],
  ])('the execution ran but the row’s card is %s while other cards changed: told as such, not as a success', async (_name, own, key, words, action) => {
    deploy.execute = executed([...own, deployCard('c_d1', { doc_type: 'D', result: 'create', node_key: 'gn_new_d1' }), deployCard('c_t1')])
    await open()
    await click(omit('c_t2|main'))
    expect(deploy.executeBodies()).toHaveLength(1)
    expect(notice()?.dataset.key).toBe(key)
    expect(text(notice())).toBe(words)
    expect(notice()?.classList.contains('is-warning')).toBe(true)
    expect(omit('c_t2|main')!.dataset.action).toBe(action)
    if (action === 'retry') {
      // Not settled: the retry sends no PUT, a new preview and its execution.
      deploy.execute = executed([deployCard('c_t2')])
      await click(omit('c_t2|main'))
      expect(plan.saves()).toHaveLength(1)
      expect(deploy.previewBodies()).toHaveLength(2)
      expect(notice()?.dataset.key).toBe('omitted')
      expect(omit('c_t2|main')!.dataset.action).toBe('omit')
    }
  })

  it.each([
    ['its instruction document kept (instruction_kept)', deployCard('c_t2', { instruction: 'instruction_kept', instruction_reason: 'has_body' }), 'omit_kept', KEPT_WORDS],
    ['the card of another type (kept_type_mismatch)', deployCard('c_t2', { result: 'kept_type_mismatch', reason: 'N', instruction: null }), 'omit_mismatch', MISMATCH_WORDS],
  ])('an already deployed card, a preview with no change and %s: nothing executed, the reason told (not 「No changes」)', async (_name, own, key, words) => {
    deploy.status = statusAnswer({ deployed_count: 4, missing_count: 0, modes: { first: false, add: true, cleanup: true } })
    deploy.preview = (body) => apiFake.ok(deploy.previewOf(body, {
      cards: [own, deployCard('c_t1', { instruction: 'instruction_kept', instruction_reason: 'has_body' }), deployCard('c_d1', { doc_type: 'D', instruction: null })],
      writes: false, no_change: true, executable: false,
    }))
    await open()
    await click(omit('c_t2|main'))
    expect(plan.saves()).toHaveLength(1)
    expect(deploy.previewBodies()).toEqual([{ mode: 'add', wp_revision_no: 3 }])
    expect(deploy.executeBodies()).toEqual([])
    expect(notice()?.dataset.key).toBe(key)
    expect(text(notice())).toBe(words)
    expect(notice()?.classList.contains('is-warning')).toBe(true)
    expect(omit('c_t2|main')!.dataset.action).toBe('omit')
  })

  it('two rows saved but not deployed in turn: each keeps its own 「Retry deployment」 and retries with a new preview, no PUT', async () => {
    let answerCards: unknown[] = []
    refuseDeploy(2, 'draft_version_conflict', (body) => executed(answerCards)(body))
    await open()
    await click(omit('c_t2|main'))
    expect(omit('c_t2|main')!.dataset.action).toBe('retry')
    await click(omit('c_d1|main'))
    expect(plan.saves()).toHaveLength(2)
    expect(sentStep(plan.saves()[1], 'DSD#1').pre_instruction_text).toBe(WORK_PLAN_OMIT_TEXT)
    expect(notice()?.dataset.key).toBe('omit_deploy_failed')
    // Both rows: the first one's retry is not overwritten by the second.
    for (const id of ['c_t2|main', 'c_d1|main']) {
      expect(omit(id)!.dataset.action).toBe('retry')
      expect(omit(id)!.disabled).toBe(false)
      expect(omit(id)!.title).toBe('저장됨 · 전개 실패 — 전개 재시도')
    }
    // The first row again: its card written; the second row still offers its retry.
    answerCards = [deployCard('c_t2')]
    await click(omit('c_t2|main'))
    expect(notice()?.dataset.key).toBe('omitted')
    expect(omit('c_t2|main')!.dataset.action).toBe('omit')
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 내용 있음')
    expect(omit('c_d1|main')!.dataset.action).toBe('retry')
    // Then the second row.
    answerCards = [deployCard('c_d1', { doc_type: 'D' })]
    await click(omit('c_d1|main'))
    expect(notice()?.dataset.key).toBe('omitted')
    expect(omit('c_d1|main')!.dataset.action).toBe('omit')
    expect(plan.saves()).toHaveLength(2)
    expect(deploy.previewBodies()).toHaveLength(4)
    expect(deploy.executeBodies().map((body) => [body.plan_digest, body.draft_version])).toEqual([['digest-1', 41], ['digest-2', 42], ['digest-3', 43], ['digest-4', 44]])
    expect(deploy.previewBodies().map((body) => body.wp_revision_no)).toEqual([3, 4, 4, 4])
  })

  it('a deploy of another row whose answer settles the failed row’s card takes that row’s retry away; one it does not show stays', async () => {
    refuseDeploy(1, 'deploy_preview_stale', executed([deployCard('c_t2'), deployCard('c_d1', { doc_type: 'D' })]))
    await open()
    await click(omit('c_t2|main'))
    expect(omit('c_t2|main')!.dataset.action).toBe('retry')
    await click(omit('c_d1|main'))
    expect(notice()?.dataset.key).toBe('omitted')
    // The second row's instruction was written by this deploy (its own entry says so): no retry left.
    expect(omit('c_t2|main')!.dataset.action).toBe('omit')
    expect(omit('c_t2|main')!.title).toBe('지시 생략 — 내용 있음')
    expect(omit('c_d1|main')!.dataset.action).toBe('omit')
  })

  it('an eligible N row of a plan with a research set works the same way', async () => {
    const body = planBody() as Record<string, any>
    body.quantities.N = { unit: 'set', count: 1 }
    body.steps.push(
      planStep({ key: 'N#1', card_id: 'c_n1', type: 'N', ordinal: 1, pair_key: 'NR#1', pair_role: 'instruction' }),
      planStep({ key: 'NR#1', card_id: 'c_n1', type: 'NR', ordinal: 1, pair_key: 'N#1', pair_role: 'result' }),
    )
    plan.answer = planReadAnswer({ body })
    await open()
    expect(omit('c_n1|result')).toBeNull()
    expect(omit('c_n1|main')!.title).toBe('지시 생략')
    await click(omit('c_n1|main'))
    expect(sentStep(plan.saves()[0], 'N#1').pre_instruction_text).toBe('승인 되었습니다')
    expect(deploy.executeBodies()).toHaveLength(1)
    // The default answer has no entry for c_n1: not called a success.
    expect(notice()?.dataset.key).toBe('omit_unconfirmed')
  })
})
