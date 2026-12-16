import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { documentIoConflict } from '@/features/documentWindow/documentEditRegistry'
import { saveWorkPlanStep, setWorkPlanStepValue, uploadWorkPlanStepFile, workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { httpError } from '@testkit/network/httpErrors'
import {
  card, child, chooseFile, confirm, disabled, fill, mountEditWindows, openStep, pencil, quantity, refFile, refresh, serveSteps, win, type StepServer,
} from '@testkit/seed/features/workPlanWindow/stepWindowHost'
import { PLAN_DOC, click, q, resetWindows, row } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// A Step window follows its card through reorders, deletes, new cards, reloads, locks and failed saves.
let server: StepServer

beforeEach(async () => {
  resetWindows()
  server = serveSteps()
  await mountEditWindows()
})

afterEach(resetWindows)

const stepOf = (key: string) => server.saved().steps.find((step: any) => step.key === key)
const newRow = () => document.querySelector<HTMLElement>('[data-test="wp-edit-step"][data-step="T#3"]')!

describe('identity and external state', () => {
  it('reorder follows card id/role and uploads with the stored key, not the displayed ordinal', async () => {
    await openStep(server, 'c_t2|main')
    await fill(q('wp-step-text', child()), 'belongs to c_t2')
    await click(q('wp-edit-card-up', card('c_t2')))
    expect(win().session.target()?.stepKey).toBe('T#1')
    await chooseFile()
    expect(server.uploadForm().step_key).toBe('T#2')
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(server.saved().steps.find((step: any) => step.card_id === 'c_t2' && step.pair_role === 'instruction')).toMatchObject({ key: 'T#1', pre_instruction_text: 'belongs to c_t2', pre_instruction_attachment: refFile() })
    expect(server.saved().steps.find((step: any) => step.card_id === 'c_t1' && step.pair_role === 'instruction').pre_instruction_text).toBe('사전 지시')
  })

  it('delete and restore cannot rebind an old dirty child to a reused card id', async () => {
    await openStep(server, 'c_t2|main')
    const session = win().session
    await fill(q('wp-step-text', child()), 'orphan')
    await click(q('wp-edit-quantity-dec', quantity()))
    await confirm()
    expect(session.target()).toBeNull()
    expect(q('wp-step-gone', child())).toBeTruthy()
    await click(q('wp-edit-quantity-inc', quantity()))
    expect(row('c_t2|main')).toBeTruthy()
    expect(session.target()).toBeNull()
    expect(saveWorkPlanStep(win())).toBe(false)
    await click(q('wp-step-cancel', child()))
    await confirm()
    await pencil('c_t2|main')
    expect(win().draft.preInstructionText).toBeNull()
  })

  it('new temporary step follows its server id after parent save and can then attach', async () => {
    await openStep(server)
    await click(q('wp-step-cancel', child()))
    await click(q('wp-edit-quantity-inc', quantity()))
    await click(q('wp-edit-step-edit', newRow()))
    const session = win().session
    expect(session.target()?.rowId).toContain('tmp:')
    expect(disabled(q('wp-step-choose', child()))).toBe(true)
    await uploadWorkPlanStepFile(win(), new File(['x'], 'new.txt'))
    expect(server.uploads()).toEqual([])
    await click(q('wp-edit-save'))
    expect(session.target()?.rowId).toBe('new_T#3|main')
    expect(disabled(q('wp-step-choose', child()))).toBe(false)
    await chooseFile()
    expect(server.uploadForm().step_key).toBe('T#3')
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#3').pre_instruction_attachment).toEqual(refFile())
  })

  it('child-only edits prevent automatic reload and document upload; explicit reload discards them', async () => {
    await openStep(server)
    const session = win().session
    await fill(q('wp-step-text', child()), 'local child')
    expect(documentIoConflict(PLAN_DOC)).toBe(true)
    server.answer = planReadAnswer({ revision_no: 7, body: { ...planBody(), defaults: { provider_id: null, note: 'external' } } })
    await refresh()
    expect(q('wp-edit-external')).toBeTruthy()
    expect(win().draft.preInstructionText).toBe('local child')
    expect(session.target()).not.toBeNull()
    await click(q('wp-edit-external-reload'))
    await confirm(false)
    expect(workPlanStepWindowList()).toHaveLength(1)
    await click(q('wp-edit-external-reload'))
    await confirm()
    expect(workPlanStepWindowList()).toHaveLength(0)
    expect(session.target()).toBeNull()
    // No revision number is shown; the read revision 7 is the next parent save's base.
    expect(document.querySelector('[data-test="wp-edit-revision"]')).toBeNull()
    expect(server.saves()).toEqual([])
    await fill(q('wp-edit-step-note', row('c_d1|main')!), 'after reload')
    await click(q('wp-edit-save'))
    expect(server.saves().at(-1)!.base_revision_no).toBe(7)
  })

  it.each(['read_only', 'run_locked'] as const)('a new %s lock keeps the child draft but blocks input/apply/upload', async (reason) => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'keep while locked')
    server.lock.value = reason
    await settle(2)
    expect(q('wp-step-lock', child())!.dataset.reason).toBe(reason)
    expect(disabled(q('wp-step-text', child()))).toBe(true)
    expect(saveWorkPlanStep(win())).toBe(false)
    setWorkPlanStepValue(win(), 'preInstructionText', 'must not apply')
    await uploadWorkPlanStepFile(win(), new File(['x'], 'no.txt'))
    expect(server.uploads()).toEqual([])
    expect(win().draft.preInstructionText).toBe('keep while locked')
    server.lock.value = null
    await settle(2)
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#1').pre_instruction_text).toBe('keep while locked')
  })

  it.each(['final_approved', 'ai_running'])('refresh detects %s without dropping the child draft', async (reason) => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'retain')
    if (reason === 'final_approved') server.answer = { ...server.answer, editable: false, edit_locked_reason: reason }
    else server.activity = { active: true, run_id: null }
    await refresh()
    expect(q('wp-step-lock', child())!.dataset.reason).toBe(reason)
    expect(disabled(q('wp-step-save', child()))).toBe(true)
    expect(win().draft.preInstructionText).toBe('retain')
    expect(server.saves()).toEqual([])
  })

  it('a failed parent PUT preserves applied edits and reopens them; retry saves once', async () => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'survives failed save')
    await click(q('wp-step-save', child()))
    server.failNextSave(httpError(409, { code: 'wp_revision_conflict' }))
    await click(q('wp-edit-save'))
    expect(q('wp-edit-conflict')).toBeTruthy()
    await pencil('c_t1|main')
    expect(win().draft.preInstructionText).toBe('survives failed save')
    await click(q('wp-step-cancel', child()))
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(2)
    expect(stepOf('T#1').pre_instruction_text).toBe('survives failed save')
  })

  it('conflicting parent details cannot be overwritten by a stale child Save', async () => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'child version')
    const parent = win().session.snapshot()!
    expect(win().session.apply({ ...parent, preInstructionText: 'parent version' })).toBe('applied')
    await settle(2)
    expect(saveWorkPlanStep(win())).toBe(false)
    expect(win().issue).toBe('conflict')
    expect(win().draft.preInstructionText).toBe('child version')
    expect(win().session.snapshot()?.preInstructionText).toBe('parent version')
  })
})
