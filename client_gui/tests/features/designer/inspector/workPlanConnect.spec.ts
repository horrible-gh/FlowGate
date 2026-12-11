import { beforeEach, describe, expect, it } from 'vitest'
import { documentWindowList, slotWriteWindowList } from '@/features/documentWindow'
import { setWorkPlanEditWindowMinimized, workPlanEditWindowList } from '@/features/workPlanWindow'
import {
  byDataTest,
  connectSelection,
  editStepRow,
  EMPTY_PLAN_CARD,
  isDisabled,
  mountConnect,
  openedPlans,
  openFromLine,
  planLine,
  PLAN_CARD,
  pressElement,
  stepWindow,
  TASK_CARD,
  typeInto,
} from '@testkit/seed/features/workPlanWindow/workPlanConnectScreen'
import { connectServer, type ConnectServer } from '@testkit/seed/features/workPlanWindow/workPlanConnectServer'
import { PLAN_DOC, PLAN_FLOW } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

const NOTE_OF_SECOND_CARD = 'c_t2|main'
const FIRST_STEP_OF_FIRST_CARD = 'c_t1|main'

let server: ConnectServer

beforeEach(() => {
  server = connectServer()
})

describe('the plan line of the work plan card', () => {
  it('opens the one edit window of the plan from the name or the document icon, never the document window, and brings a minimized one back', async () => {
    await mountConnect(connectSelection(PLAN_CARD))
    const lines = byDataTest('inspector-work-plan')!.querySelectorAll('[data-test="inspector-slot"]')
    expect([...lines].map((item) => item.querySelector('[data-test="inspector-slot-name"]')!.textContent!.trim())).toEqual(['작업계획'])
    const before = server.reads().length
    await openFromLine('inspector-slot-name')
    expect(openedPlans()).toEqual([PLAN_DOC])
    expect(byDataTest('wp-edit-window')!.dataset.doc).toBe(PLAN_DOC)
    expect(server.reads()).toHaveLength(before + 1)
    // The line has no pencil: the document icon is the other way in.
    expect(planLine().querySelector('[data-test="inspector-slot-edit"]')).toBeNull()
    await openFromLine('inspector-slot-open')
    expect(openedPlans()).toEqual([PLAN_DOC])
    expect(document.body.querySelectorAll('[data-test="wp-edit-window"]')).toHaveLength(1)
    expect(documentWindowList()).toEqual([])
    // A minimized window comes back on the next request.
    setWorkPlanEditWindowMinimized(PLAN_DOC, true)
    await openFromLine('inspector-slot-open')
    expect(workPlanEditWindowList()[0].minimized).toBe(false)
    expect(workPlanEditWindowList()).toHaveLength(1)
  })

  it('tells the window the plan with the title of the card line, and the window shows no revision number', async () => {
    await mountConnect(connectSelection(PLAN_CARD))
    await openFromLine()
    expect(workPlanEditWindowList()[0].request).toMatchObject({ docId: PLAN_DOC, projectId: 'flowgate', groupId: PLAN_FLOW, title: '작업계획 — 설계 1장 · 작업 2세트' })
    expect(byDataTest('wp-edit-title')!.getAttribute('title')).toBe('작업계획 — 설계 1장 · 작업 2세트')
    expect(byDataTest('wp-edit-revision')).toBeNull()
  })

  it('opens the plan read only in a revision view, with no pencil on the line, and sends nothing', async () => {
    await mountConnect(connectSelection(PLAN_CARD, { viewMode: 'revision' }))
    expect(planLine().querySelector('[data-test="inspector-slot-edit"]')).toBeNull()
    await openFromLine('inspector-slot-name')
    expect(byDataTest('wp-edit-lock')!.dataset.reason).toBe('read_only')
    expect(isDisabled(byDataTest('wp-edit-step-note', editStepRow(NOTE_OF_SECOND_CARD)))).toBe(true)
    expect(isDisabled(byDataTest('wp-edit-save'))).toBe(true)
    expect(isDisabled(byDataTest('wp-edit-step-edit', editStepRow(FIRST_STEP_OF_FIRST_CARD)))).toBe(false)
    await pressElement(byDataTest('wp-edit-step-edit', editStepRow(FIRST_STEP_OF_FIRST_CARD)))
    expect(isDisabled(byDataTest('wp-step-text', stepWindow()))).toBe(true)
    expect(isDisabled(byDataTest('wp-step-save', stepWindow()))).toBe(true)
    expect(server.saves()).toEqual([])
  })

  it('locks the window with the run lock of the Flow and lets it edit again when the run ends', async () => {
    const { frame } = await mountConnect(connectSelection(PLAN_CARD, { editLock: 'run' }))
    await openFromLine('inspector-slot-open')
    expect(byDataTest('wp-edit-lock')!.dataset.reason).toBe('run_locked')
    expect(isDisabled(byDataTest('wp-edit-step-note', editStepRow(NOTE_OF_SECOND_CARD)))).toBe(true)
    await frame.setProps({ selection: connectSelection(PLAN_CARD, { editLock: null }) })
    await settle(3)
    expect(byDataTest('wp-edit-lock')).toBeNull()
    await typeInto(byDataTest('wp-edit-step-note', editStepRow(NOTE_OF_SECOND_CARD)), '실행 끝난 뒤')
    expect(isDisabled(byDataTest('wp-edit-save'))).toBe(false)
  })

  it('makes the open window follow the lock of the Flow when another card of the Flow is selected, an unconfirmed run status included', async () => {
    const nodes = [PLAN_CARD, TASK_CARD]
    const { frame } = await mountConnect(connectSelection(PLAN_CARD, { nodes }))
    await openFromLine()
    expect(byDataTest('wp-edit-lock')).toBeNull()
    await frame.setProps({ selection: connectSelection(TASK_CARD, { nodes, editLock: 'unknown' }) })
    await settle(3)
    expect(byDataTest('wp-edit-lock')!.dataset.reason).toBe('run_locked')
    await frame.setProps({ selection: connectSelection(TASK_CARD, { nodes, editLock: null }) })
    await settle(3)
    expect(byDataTest('wp-edit-lock')).toBeNull()
  })

  it('says there is no document and offers writing it, which opens the write window and no edit window, until the Canvas shows the plan', async () => {
    const { frame } = await mountConnect(connectSelection(EMPTY_PLAN_CARD))
    const empty = planLine()
    expect(empty.dataset.empty).toBe('true')
    expect(empty.querySelector('[data-test="inspector-slot-open"]')).toBeNull()
    await pressElement(empty.querySelector<HTMLElement>('[data-test="inspector-slot-action"][data-action="write"]'))
    expect(slotWriteWindowList()).toHaveLength(1)
    expect(openedPlans()).toEqual([])
    await frame.setProps({ selection: connectSelection(PLAN_CARD) })
    await settle(3)
    await openFromLine('inspector-slot-open')
    expect(openedPlans()).toEqual([PLAN_DOC])
  })

  it('has no pencil on an editable Flow and opens the plan editable from the document icon', async () => {
    await mountConnect(connectSelection(PLAN_CARD))
    expect(planLine().querySelector('[data-test="inspector-slot-edit"]')).toBeNull()
    await openFromLine('inspector-slot-open')
    expect(openedPlans()).toEqual([PLAN_DOC])
    expect(byDataTest('wp-edit-lock')).toBeNull()
  })

  it('opens the plan read only from the document icon in a revision view', async () => {
    await mountConnect(connectSelection(PLAN_CARD, { viewMode: 'revision' }))
    await openFromLine('inspector-slot-open')
    expect(byDataTest('wp-edit-lock')!.dataset.reason).toBe('read_only')
  })

  it('opens the plan run locked from the document icon while the Flow runs', async () => {
    await mountConnect(connectSelection(PLAN_CARD, { editLock: 'run' }))
    expect(planLine().querySelector('[data-test="inspector-slot-edit"]')).toBeNull()
    await openFromLine('inspector-slot-open')
    expect(byDataTest('wp-edit-lock')!.dataset.reason).toBe('run_locked')
  })
})
