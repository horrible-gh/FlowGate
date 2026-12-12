import { beforeEach, describe, expect, it } from 'vitest'
import { workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { fileDrag } from '@testkit/browser/fileDrag'
import {
  byDataTest,
  chooseFile,
  connectSelection,
  editStepRow,
  isDisabled,
  openFromLine,
  OTHER_FLOW,
  PLAN_CARD,
  pressElement,
  stepNoteValue,
  stepTextValue,
  stepWindow,
  TASK_CARD,
  typeInto,
} from '@testkit/seed/features/workPlanWindow/workPlanConnectScreen'
import { mountConnectDesigner } from '@testkit/seed/features/workPlanWindow/workPlanConnectDesigner'
import { connectServer, type ConnectServer } from '@testkit/seed/features/workPlanWindow/workPlanConnectServer'
import { PLAN_FLOW } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

const FIRST_STEP = 'c_t1|main'
const SECOND_STEP = 'c_t2|main'

let server: ConnectServer

beforeEach(() => {
  server = connectServer()
})

/** Attach a file in the open Step window: chosen in its hidden file input (the "[Select]" path) or dropped on its attachment area. */

async function attach(name: string, how: 'choose' | 'drop' = 'choose') {
  const file = new File(['xy'], name)
  if (how === 'choose') await chooseFile(byDataTest('wp-step-file', stepWindow()), file)
  else {
    fileDrag(byDataTest('wp-step-drop', stepWindow())!).drop([file])
    await settle(3)
  }
}

/** The parent's inputs and the open Step window's inputs, "[Save]" and attachment, locked by the run or free together. */
function expectStepWindow(locked: boolean, label: string) {
  if (locked) expect(byDataTest('wp-edit-lock')?.dataset.reason, label).toBe('run_locked')
  else expect(byDataTest('wp-edit-lock'), label).toBeNull()
  expect(isDisabled(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP))), label).toBe(locked)
  expect(isDisabled(byDataTest('wp-step-text', stepWindow())), label).toBe(locked)
  expect(isDisabled(byDataTest('wp-step-save', stepWindow())), label).toBe(locked)
  expect(isDisabled(byDataTest('wp-step-choose', stepWindow())), label).toBe(locked)
  expect(isDisabled(byDataTest('wp-step-file', stepWindow())), label).toBe(locked)
}

/** The parent alone (no Step window open): its inputs and "[Save]" (it has an edit to save). */
function expectParent(locked: boolean, label: string) {
  if (locked) expect(byDataTest('wp-edit-lock')?.dataset.reason, label).toBe('run_locked')
  else expect(byDataTest('wp-edit-lock'), label).toBeNull()
  expect(isDisabled(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP))), label).toBe(locked)
  expect(isDisabled(byDataTest('wp-edit-save')), label).toBe(locked)
}

describe('the open plan window follows the run of its own Flow, whatever is selected', () => {
  it('locks the parent and the Step window together while a run starts, pauses and stops with no card selected, keeps both drafts, and frees them when it ends', async () => {
    const designer = await mountConnectDesigner(connectSelection(PLAN_CARD), { [PLAN_FLOW]: null })
    await openFromLine()
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)), '실행 전 부모 편집')
    await pressElement(byDataTest('wp-edit-step-edit', editStepRow(FIRST_STEP)))
    await typeInto(byDataTest('wp-step-text', stepWindow()), '실행 전 단계 편집')
    expectStepWindow(false, 'before the run')

    await designer.select(null)
    expect(byDataTest('designer-inspector-empty')).not.toBeNull()
    for (const status of ['running', 'paused', 'stopping']) {
      await designer.run(PLAN_FLOW, status)
      expectStepWindow(true, status)
      await attach(`${status}.txt`)
      await pressElement(byDataTest('wp-step-save', stepWindow()))
      expect(workPlanStepWindowList(), status).toHaveLength(1)
      expect(stepNoteValue(), status).toBe('실행 전 부모 편집')
      expect(stepTextValue(), status).toBe('실행 전 단계 편집')
    }
    expect(server.uploads()).toEqual([])
    expect(server.saves()).toEqual([])

    // The run stopped (idle): everything is free again, with the drafts as they were.
    await designer.run(PLAN_FLOW, 'idle')
    expectStepWindow(false, 'idle')
    expect(stepNoteValue()).toBe('실행 전 부모 편집')
    expect(stepTextValue()).toBe('실행 전 단계 편집')
    await attach('after.txt')
    expect(server.uploads()).toHaveLength(1)
    expect(byDataTest('wp-step-file-name', stepWindow())!.textContent).toBe('after.txt')
    await pressElement(byDataTest('wp-step-save', stepWindow()))
    expect(workPlanStepWindowList()).toHaveLength(0)
    expectParent(false, 'idle, the Step applied')

    // A new run locks the parent's "[Save]" as well: nothing is sent, the edit stays; the run's end lets it save.
    await designer.run(PLAN_FLOW, 'running')
    expectParent(true, 'running again')
    await pressElement(byDataTest('wp-edit-save'))
    expect(server.saves()).toEqual([])
    expect(byDataTest('wp-edit-dirty')).not.toBeNull()
    await designer.run(PLAN_FLOW, null)
    expectParent(false, 'no run')
    await pressElement(byDataTest('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    const stored = server.storedBody()!.steps
    const first = stored.find((step) => step.key === 'T#1')!
    expect(first.pre_instruction_text).toBe('실행 전 단계 편집')
    expect(first.pre_instruction_attachment.original_filename).toBe('after.txt')
    expect(stored.find((step) => step.key === 'T#2')!.note).toBe('실행 전 부모 편집')
  })

  it('follows the run of its own Flow and not the selected Flow when a card of another Flow is selected', async () => {
    const designer = await mountConnectDesigner(connectSelection(PLAN_CARD), { [PLAN_FLOW]: null, [OTHER_FLOW]: null })
    await openFromLine()
    await pressElement(byDataTest('wp-edit-step-edit', editStepRow(FIRST_STEP)))
    await typeInto(byDataTest('wp-step-text', stepWindow()), '다른 플로우 선택 전')

    await designer.select(connectSelection(TASK_CARD, { flowId: OTHER_FLOW }))
    expect(byDataTest('designer-inspector')!.dataset.selected).toBe('true')
    // The selected Flow's run does not lock this window ...
    await designer.run(OTHER_FLOW, 'running')
    expectStepWindow(false, 'the other Flow runs')
    // ... its own Flow's does, started, paused and stopping, and its end frees it.
    for (const status of ['running', 'paused', 'stopping']) {
      await designer.run(PLAN_FLOW, status)
      expectStepWindow(true, `own Flow ${status}`)
      await attach(`${status}.txt`, 'drop')
    }
    await designer.run(OTHER_FLOW, null)
    expectStepWindow(true, 'the other Flow ended, its own still stopping')
    expect(server.uploads()).toEqual([])
    expect(server.saves()).toEqual([])
    await designer.run(PLAN_FLOW, 'idle')
    expectStepWindow(false, 'own Flow idle')
    expect(stepTextValue()).toBe('다른 플로우 선택 전')
  })

  it('frees a window that opened run locked when its run ends after the selection left, with no card or with a card of another Flow', async () => {
    const designer = await mountConnectDesigner(connectSelection(PLAN_CARD), { [PLAN_FLOW]: { status: 'running' }, [OTHER_FLOW]: null })
    await openFromLine()
    expectParent(true, 'opened while running')

    await designer.select(null)
    await designer.run(PLAN_FLOW, 'paused')
    expectParent(true, 'paused, no card')
    await designer.run(PLAN_FLOW, 'idle')
    expect(byDataTest('wp-edit-lock')).toBeNull()
    expect(isDisabled(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)))).toBe(false)

    await designer.run(PLAN_FLOW, 'running')
    await designer.select(connectSelection(TASK_CARD, { flowId: OTHER_FLOW }))
    expect(byDataTest('wp-edit-lock')?.dataset.reason).toBe('run_locked')
    await designer.run(PLAN_FLOW, null)
    expect(byDataTest('wp-edit-lock')).toBeNull()
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)), '실행 끝난 뒤')
    expect(isDisabled(byDataTest('wp-edit-save'))).toBe(false)
  })

  it('keeps the window locked while the run status is not confirmed or after the Designer is left', async () => {
    const designer = await mountConnectDesigner(connectSelection(PLAN_CARD), { [PLAN_FLOW]: null })
    await openFromLine()
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(SECOND_STEP)), '확인 전 편집')
    await designer.select(null)
    expectParent(false, 'no run')

    await designer.run(PLAN_FLOW, undefined)
    expectParent(true, 'not confirmed')
    await pressElement(byDataTest('wp-edit-save'))
    await designer.run(PLAN_FLOW, null)
    expectParent(false, 'confirmed again')

    await designer.leave()
    expectParent(true, 'the Designer left')
    await pressElement(byDataTest('wp-edit-save'))
    expect(server.saves()).toEqual([])
    expect(stepNoteValue()).toBe('확인 전 편집')
  })
})
