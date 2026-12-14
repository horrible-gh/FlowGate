import { beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { workPlanEditWindowList } from '@/features/workPlanWindow'
import { workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { httpError } from '@testkit/network/httpErrors'
import {
  byDataTest,
  cardBox,
  connectSelection,
  editStepRow,
  mountConnect,
  openFromLine,
  PLAN_CARD,
  pressElement,
  stepWindow,
  typeInto,
} from '@testkit/seed/features/workPlanWindow/workPlanConnectScreen'
import { connectServer, type ConnectServer } from '@testkit/seed/features/workPlanWindow/workPlanConnectServer'
import { PLAN_FLOW } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

const FIRST_STEP = 'c_t1|main'
const SECOND_STEP = 'c_t2|main'

let server: ConnectServer

beforeEach(() => {
  server = connectServer()
})

/** Open the plan from its line and the Step window of a row. */
async function openStepWindow(rowId: string) {
  await openFromLine()
  await pressElement(byDataTest('wp-edit-step-edit', editStepRow(rowId)))
}

describe('the Step window of a plan opened from the Inspector', () => {
  it('marks only the parent on a Step save, then saves the whole body with its base revision and asks the Designer to read the Flow again', async () => {
    const { intents } = await mountConnect(connectSelection(PLAN_CARD))
    await openStepWindow(FIRST_STEP)
    expect(workPlanStepWindowList()).toHaveLength(1)
    await typeInto(byDataTest('wp-step-text', stepWindow()), '인스펙터에서 연 단계')
    await pressElement(byDataTest('wp-step-save', stepWindow()))
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(server.saves()).toEqual([])
    expect(byDataTest('wp-edit-dirty')).not.toBeNull()
    intents.length = 0
    await pressElement(byDataTest('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    expect(server.saves()[0]).toMatchObject({ base_revision_no: 2 })
    expect(server.storedBody()!.steps.find((step) => step.key === 'T#1')!.pre_instruction_text).toBe('인스펙터에서 연 단계')
    expect(server.storedBody()!.x_origin_note).toEqual({ kept: true })
    expect(byDataTest('wp-edit-dirty')).toBeNull()
    // The title bar shows no revision number; the saved revision is the base of the next save.
    expect(byDataTest('wp-edit-revision')).toBeNull()
    expect(intents).toContainEqual({ kind: 'refresh-flow', flowId: PLAN_FLOW })
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)), '두 번째 저장')
    await pressElement(byDataTest('wp-edit-save'))
    expect(server.saves()).toHaveLength(2)
    expect(server.saves()[1]).toMatchObject({ base_revision_no: 3 })
  })

  it('applies a Step save to its own card when the card was moved while the Step window was open', async () => {
    await mountConnect(connectSelection(PLAN_CARD))
    await openStepWindow(SECOND_STEP)
    await typeInto(byDataTest('wp-step-text', stepWindow()), 'T#2 카드의 지시')
    await pressElement(byDataTest('wp-edit-card-up', cardBox('c_t2')))
    await pressElement(byDataTest('wp-step-save', stepWindow()))
    await pressElement(byDataTest('wp-edit-save'))
    const steps = server.storedBody()!.steps
    const moved = steps.find((step) => step.card_id === 'c_t2' && step.pair_role === 'instruction')!
    expect(moved.key).toBe('T#1')
    expect(moved.pre_instruction_text).toBe('T#2 카드의 지시')
    expect(steps.find((step) => step.card_id === 'c_t1' && step.pair_role === 'instruction')!.pre_instruction_text).toBe('사전 지시')
  })

  it('keeps the applied Step edit on a revision conflict and takes the server plan when it is read again', async () => {
    await mountConnect(connectSelection(PLAN_CARD))
    await openStepWindow(FIRST_STEP)
    await typeInto(byDataTest('wp-step-text', stepWindow()), '충돌 전 편집')
    await pressElement(byDataTest('wp-step-save', stepWindow()))
    server.refuseNextSave(httpError(409, { code: 'wp_revision_conflict', updated_by: 'kim', updated_at: '2026-10-19T08:00' }))
    await pressElement(byDataTest('wp-edit-save'))
    expect(byDataTest('wp-edit-conflict')).not.toBeNull()
    expect(byDataTest('wp-edit-dirty')).not.toBeNull()
    server.answer = { ...server.answer, revision_no: 5 }
    await pressElement(byDataTest('wp-edit-conflict-reload'))
    await pressElement(document.body.querySelectorAll<HTMLElement>('.ui-confirm-actions button')[1])
    expect(byDataTest('wp-edit-revision')).toBeNull()
    expect(byDataTest('wp-edit-dirty')).toBeNull()
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)), '다시 읽은 뒤')
    await pressElement(byDataTest('wp-edit-save'))
    expect(server.saves().at(-1)).toMatchObject({ base_revision_no: 5 })
  })

  it('keeps a field error on its row and the edit when the server refuses the plan as invalid', async () => {
    await mountConnect(connectSelection(PLAN_CARD))
    await openFromLine()
    server.refuseNextSave(
      httpError(422, { code: 'validation_failed', message: 'invalid', errors: [{ loc: 'steps[3].note', key: 'T#2', code: 'note_too_long', params: { max: 200 }, msg: 'too long' }] }),
    )
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)), 'x'.repeat(10))
    await pressElement(byDataTest('wp-edit-save'))
    expect(byDataTest('wp-edit-failure')?.dataset.kind).toBe('validation')
    expect(byDataTest('wp-edit-step-errors', editStepRow(SECOND_STEP))).not.toBeNull()
    expect(byDataTest('wp-edit-dirty')).not.toBeNull()
  })

  it('closes the edit windows and their Step windows without asking when the user signs out', async () => {
    setCurrentUser({ username: 'kim', email: null, isAdmin: false })
    serveSeededUserRefresh()
    await mountConnect(connectSelection(PLAN_CARD))
    await openStepWindow(FIRST_STEP)
    await typeInto(byDataTest('wp-step-text', stepWindow()), '로그아웃 전')
    expect(workPlanStepWindowList()).toHaveLength(1)
    setCurrentUser(null)
    await settle(3)
    expect(workPlanEditWindowList()).toEqual([])
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(byDataTest('wp-edit-window')).toBeNull()
    expect(server.saves()).toEqual([])
  })
})
