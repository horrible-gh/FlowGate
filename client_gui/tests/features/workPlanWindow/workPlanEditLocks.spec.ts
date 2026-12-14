import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setWorkPlanStepEditHandler, type WorkPlanStepEditSession } from '@/features/workPlanWindow'
import { DOCUMENT_AI_POLL_MS } from '@/features/documentWindow/documentAiWindows'
import { DOCUMENT_WINDOW_POLL_MS, DOCUMENT_WINDOW_REFRESH_COALESCE_MS } from '@/features/documentWindow/useDocumentWindowEvents'
import { fakeClock } from '@testkit/time/fakeClock'
import { httpError } from '@testkit/network/httpErrors'
import {
  PLAN_DOC, PLAN_FLOW, box, click, confirmButtons, documentChanged, mountWindows, open, q, resetWindows, row, servePlan, typeInto,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// Locks that change while the work plan edit window is open: a read again over unsaved edits, a save refused as not
// editable or as a discarded Flow, and an AI run started elsewhere (and its end).
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  await mountWindows()
})

afterEach(resetWindows)

const note = (rowId: string) => q('wp-edit-step-note', row(rowId)!) as HTMLInputElement
const saveButton = () => q('wp-edit-save') as HTMLButtonElement
const sessions: WorkPlanStepEditSession[] = []
async function stepSessionOf(rowId: string): Promise<WorkPlanStepEditSession> {
  sessions.length = 0
  setWorkPlanStepEditHandler({ open: (_target, session) => sessions.push(session) })
  await settle(2)
  await click(q('wp-edit-step-edit', row(rowId)!))
  return sessions[0]
}
const reviewTwice = { preInstructionText: '바꾼 지시', preInstructionAttachment: null }

describe('work plan edit window locks that change while it is open', () => {
  it('locks every input and the Step window on [Read again] over unsaved edits until the answer, and loses nothing typed meanwhile', async () => {
    server.failNextSave(httpError(409, { code: 'wp_revision_conflict', updated_by: 'kim', updated_at: '2026-10-19T08:00' }))
    await open()
    const session = await stepSessionOf('c_t1|main')
    await typeInto(note('c_d1|main'), '버릴 변경')
    await click(q('wp-edit-save'))
    expect(q('wp-edit-conflict')).not.toBeNull()

    server.answer = planReadAnswer({ revision_no: 5 })
    const release = server.holdReads()
    await click(q('wp-edit-conflict-reload'))
    await click(confirmButtons()[1])

    // the answer is on its way: nothing can change the plan, the Step window's apply included
    expect(q('wp-edit-reloading')).not.toBeNull()
    expect(note('c_d1|main').disabled).toBe(true)
    expect((q('wp-edit-step-provider', row('c_t1|main')!) as HTMLSelectElement).disabled).toBe(true)
    expect((q('wp-edit-quantity-inc', box('T')!) as HTMLButtonElement).disabled).toBe(true)
    expect(saveButton().disabled).toBe(true)
    expect(session.locked()).toBe(true)
    expect(session.apply(reviewTwice)).toBe('locked')
    await typeInto(note('c_d1|main'), '응답 전 입력')
    await click(q('wp-edit-quantity-inc', box('T')!))
    expect(box('T')?.dataset.count).toBe('2')
    expect(server.saves()).toHaveLength(1)

    release()
    await settle(2)
    expect(q('wp-edit-reloading')).toBeNull()
    // no r{n} shown; revision 5 is the base of the save below.
    expect(q('wp-edit-revision')).toBeNull()
    expect(q('wp-edit-dirty')).toBeNull()
    expect(note('c_d1|main').value).toBe('')
    expect(session.snapshot()).toBeNull()
    expect(session.apply(reviewTwice)).toBe('gone')
    const reopened = await stepSessionOf('c_t1|main')
    expect(reopened.snapshot()).toMatchObject({ preInstructionText: '사전 지시' })

    // Reload discarded the old child. A newly opened session can edit the new revision.
    expect(note('c_d1|main').disabled).toBe(false)
    await typeInto(note('c_d1|main'), '응답 후 입력')
    expect(reopened.apply(reviewTwice)).toBe('applied')
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(2)
    expect(server.lastSave().base_revision_no).toBe(5)
    expect(server.lastSave().body.steps[0].note).toBe('응답 후 입력')
    expect(server.lastSave().body.steps.find((step: any) => step.key === 'T#1')).toMatchObject({ pre_instruction_text: '바꾼 지시', review_count: 1, reviewer_provider_id: 'aip_sonnet' })
  })

  it('reads the lock state again after a 422 not editable save, keeps the edits, locks the window and sends nothing more', async () => {
    await open()
    const session = await stepSessionOf('c_t1|main')
    await typeInto(note('c_d1|main'), '남길 변경')
    server.answer = planReadAnswer({ editable: false, edit_locked_reason: 'final_approved' })
    server.failNextSave(httpError(422, { detail: 'Modification not allowed after final approval.' }))
    await click(q('wp-edit-save'))

    expect(server.reads()).toHaveLength(2)
    expect(q('wp-edit-failure')?.dataset.kind).toBe('not_editable')
    expect(q('wp-edit-lock')?.dataset.reason).toBe('final_approved')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(note('c_d1|main').value).toBe('남길 변경')
    expect(note('c_d1|main').disabled).toBe(true)
    expect(saveButton().disabled).toBe(true)
    expect(session.apply(reviewTwice)).toBe('locked')
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
  })

  it('locks as refused until the plan is read again when a 422 not editable save meets a read that still says editable', async () => {
    await open()
    await typeInto(note('c_d1|main'), '남길 변경')
    server.failNextSave(httpError(422, { detail: 'Modification not allowed.' }))
    await click(q('wp-edit-save'))
    expect(server.reads()).toHaveLength(2)
    expect(q('wp-edit-lock')?.dataset.reason).toBe('not_editable')
    expect(note('c_d1|main').value).toBe('남길 변경')
    expect(saveButton().disabled).toBe(true)
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
  })

  it('stays locked after a 409 the Flow discarded although the read still says editable, keeps the edits and sends nothing more', async () => {
    await open()
    const session = await stepSessionOf('c_t1|main')
    await typeInto(note('c_d1|main'), '폐기 전 변경')
    server.failNextSave(httpError(409, { detail: 'The flow was discarded.' }))
    await click(q('wp-edit-save'))

    expect(server.reads()).toHaveLength(2)
    expect(q('wp-edit-failure')?.dataset.kind).toBe('disposed')
    expect(q('wp-edit-lock')?.dataset.reason).toBe('disposed')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(note('c_d1|main').value).toBe('폐기 전 변경')
    expect(note('c_d1|main').disabled).toBe(true)
    expect(saveButton().disabled).toBe(true)
    expect(session.apply(reviewTwice)).toBe('locked')

    // a later external signal reads again (editable=true): the discard is not in the read, the lock stays
    await documentChanged()
    expect(server.reads()).toHaveLength(3)
    expect(q('wp-edit-lock')?.dataset.reason).toBe('disposed')
    expect(note('c_d1|main').value).toBe('폐기 전 변경')
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
  })

  it('locks the window on the next poll when an AI run starts elsewhere after opening (no save needed), and unlocks it when the run ends', async () => {
    const clock = fakeClock()
    await open()
    const session = await stepSessionOf('c_t1|main')
    expect(server.activeReads()).toHaveLength(1)
    expect(q('wp-edit-lock')).toBeNull()
    await typeInto(note('c_d1|main'), '실행 전 변경')

    // another tab starts the Flow's AI run
    server.active = { active: true, run_id: 'run_x', status: 'running', doc_ref: `${PLAN_FLOW}.0007-T` }
    await clock.advance(DOCUMENT_WINDOW_POLL_MS + DOCUMENT_WINDOW_REFRESH_COALESCE_MS)
    await settle(2)
    expect(server.activeReads().length).toBeGreaterThan(1)
    expect(q('wp-edit-lock')?.dataset.reason).toBe('ai_running')
    expect(note('c_d1|main').disabled).toBe(true)
    expect(note('c_d1|main').value).toBe('실행 전 변경')
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(saveButton().disabled).toBe(true)
    expect(session.locked()).toBe(true)
    expect(session.apply(reviewTwice)).toBe('locked')
    await click(q('wp-edit-save'))
    expect(server.saves()).toEqual([])

    // the run ends: the window unlocks with the edits as they were, and the save goes
    server.runStatus = 'finished'
    server.active = { active: false }
    await clock.advance(DOCUMENT_WINDOW_POLL_MS + DOCUMENT_AI_POLL_MS)
    await settle(2)
    expect(q('wp-edit-lock')).toBeNull()
    expect(note('c_d1|main').disabled).toBe(false)
    expect(saveButton().disabled).toBe(false)
    expect(session.locked()).toBe(false)
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    expect(server.lastSave().body.steps[0].note).toBe('실행 전 변경')
  })

  it('locks a clean window too when a run starts elsewhere, and an external change signal reads the run as well', async () => {
    await open()
    expect(q('wp-edit-lock')).toBeNull()
    server.active = { active: true, run_id: 'run_x', status: 'running', doc_ref: PLAN_DOC }
    await documentChanged()
    expect(server.activeReads()).toHaveLength(2)
    expect(q('wp-edit-lock')?.dataset.reason).toBe('ai_running')
    expect((q('wp-edit-quantity-inc', box('T')!) as HTMLButtonElement).disabled).toBe(true)
  })
})
