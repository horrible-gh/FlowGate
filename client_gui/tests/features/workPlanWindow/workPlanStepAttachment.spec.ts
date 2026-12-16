import { pencil } from '@testkit/seed/features/workPlanWindow/stepWindowHost'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { workPlanUploadInstruction } from '@/features/document'
import { saveWorkPlanStep, uploadWorkPlanStepFile, workPlanStepPending } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  child, chooseFile, confirm, disabled, fill, mountEditWindows, openStep, quantity, refFile, serveSteps, win, type StepServer,
} from '@testkit/seed/features/workPlanWindow/stepWindowHost'
import { PLAN_DOC, WP_PATH, click, open, q, resetWindows } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { settle } from '@testkit/time/settle'

// The pre-instruction attachment of a Step: the reserved file the server holds, what an upload refusal does, and late answers.
let server: StepServer

beforeEach(async () => {
  resetWindows()
  server = serveSteps()
  await mountEditWindows()
})

afterEach(resetWindows)

const stepOf = (key: string) => server.saved().steps.find((step: any) => step.key === key)
const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

describe('reserved attachment lifecycle', () => {
  it('multipart upload is immediate; replacement/removal remain local until parent PUT cleanup', async () => {
    await openStep(server)
    await chooseFile('first.txt')
    await chooseFile('second.txt')
    expect(server.uploads()).toHaveLength(2)
    expect(server.uploads()[0].path).toBe(`${WP_PATH}/pre-instruction-attachments`)
    expect(Object.keys(server.uploadForm())).toEqual(['file', 'step_key'])
    expect(q('wp-step-file-name', child())!.textContent).toBe('second.txt')
    expect(server.reserved.size).toBe(2)
    expect(server.saves()).toEqual([])
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(server.reserved).toEqual(new Set([refFile('second.txt').filename]))
    await pencil('c_t1|main')
    await click(q('wp-step-remove', child()))
    expect(server.reserved.size).toBe(1)
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(server.reserved.size).toBe(0)
    expect(stepOf('T#1').pre_instruction_attachment).toBeNull()
  })

  it('cancel leaves the original reference intact, makes no implicit PUT, and cleanup waits for later successful PUT', async () => {
    await openStep(server)
    const original = clone(win().draft.preInstructionAttachment)
    await chooseFile()
    await click(q('wp-step-cancel', child()))
    await confirm()
    expect(server.reserved.size).toBe(1)
    expect(server.saves()).toEqual([])
    await pencil('c_t1|main')
    expect(win().draft.preInstructionAttachment).toEqual(original)
    await click(q('wp-step-cancel', child()))
    await fill(q('wp-edit-default-note'), 'later explicit save')
    server.failNextSave(httpError(500, { message: 'server error' }))
    await click(q('wp-edit-save'))
    expect(server.reserved.size).toBe(1)
    await click(q('wp-edit-save'))
    expect(server.reserved.size).toBe(0)
    expect(stepOf('T#1').pre_instruction_attachment).toEqual(original)
  })

  it.each([403, 413, 422, 500])('upload HTTP %s preserves the previous reference and allows retry', async (status) => {
    await openStep(server)
    const original = clone(win().draft.preInstructionAttachment)
    server.failNextUpload(httpError(status, { detail: 'upload denied' }))
    await chooseFile()
    expect(q('wp-step-error', child())).toBeTruthy()
    expect(win().draft.preInstructionAttachment).toEqual(original)
    expect(win().uploading).toBe(false)
    expect(server.saves()).toEqual([])
    await chooseFile()
    expect(win().draft.preInstructionAttachment).toEqual(refFile())
  })

  it.each([
    [409, 'Flow is disposed.', 'disposed'],
    [422, 'Work plan is not editable.', 'not_editable'],
  ] as const)('upload refusal %s locks both windows even when GET still says editable', async (status, detail, reason) => {
    await openStep(server)
    await fill(q('wp-step-text', child()), 'preserve on refusal')
    server.failNextUpload(httpError(status, { detail }))
    await chooseFile()
    expect(q('wp-step-lock', child())!.dataset.reason).toBe(reason)
    expect(q('wp-edit-lock')!.dataset.reason).toBe(reason)
    expect(win().draft.preInstructionText).toBe('preserve on refusal')
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    expect(saveWorkPlanStep(win())).toBe(false)
    await uploadWorkPlanStepFile(win(), new File(['x'], 'again.txt'))
    expect(server.uploads()).toHaveLength(1)
    expect(server.saves()).toEqual([])
  })

  it('upload 423 refreshes the group lock without losing the previous reference', async () => {
    await openStep(server)
    server.activity = { active: true, run_id: null }
    server.failNextUpload(httpError(423, { detail: 'AI running' }))
    await chooseFile()
    expect(q('wp-step-lock', child())!.dataset.reason).toBe('ai_running')
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    expect(server.saves()).toEqual([])
  })

  it('oversized file is rejected before POST, while the exact byte limit is accepted', async () => {
    server.answer.limits.pre_instruction_attachment_max_bytes = 2
    await openStep(server)
    await chooseFile('too-large.txt', 3)
    expect(server.uploads()).toEqual([])
    expect(win().issue).toBe('file_limit')
    await chooseFile('exact.txt', 2)
    expect(server.uploads()).toHaveLength(1)
  })

  it('a closed parent and reopened parent still wait for the old upload; late response never enters the new draft', async () => {
    await openStep(server)
    const oldWindow = win().id
    const held = server.holdNextUpload()
    await chooseFile()
    expect(disabled(q('wp-step-save', child()))).toBe(true)
    await click(q('wp-edit-close'))
    await confirm()
    expect(workPlanStepPending(PLAN_DOC)).toBe(true)
    await open()
    expect(win()).toBeUndefined()
    await fill(q('wp-edit-default-note'), 'new parent')
    expect(disabled(q('wp-edit-save'))).toBe(true)
    await pencil('c_t1|main')
    expect(win().id).not.toBe(oldWindow)
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    held.release(apiFake.ok({ reference: refFile('late.txt') }))
    await settle(2)
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    expect(workPlanStepPending(PLAN_DOC)).toBe(false)
    expect(disabled(q('wp-edit-save'))).toBe(false)
    await click(q('wp-edit-save'))
    expect(stepOf('T#1').pre_instruction_attachment.original_filename).toBe('brief.txt')
  })

  it('deletion during upload drops the late reference; restoring the row never revives the old child', async () => {
    await openStep(server, 'c_t2|main')
    const held = server.holdNextUpload()
    await chooseFile()
    await click(q('wp-edit-quantity-dec', quantity()))
    await confirm()
    held.release(apiFake.ok({ reference: refFile('late.txt') }))
    await settle(2)
    expect(win().session.target()).toBeNull()
    expect(win().draft.preInstructionAttachment).toBeNull()
    await click(q('wp-edit-quantity-inc', quantity()))
    expect(win().session.target()).toBeNull()
    expect(server.saves()).toEqual([])
  })

  it('a lock arriving during upload retains the response in the child and prevents apply', async () => {
    await openStep(server)
    const held = server.holdNextUpload()
    await chooseFile()
    server.lock.value = 'run_locked'
    held.release(apiFake.ok({ reference: refFile() }))
    await settle(2)
    expect(win().draft.preInstructionAttachment).toEqual(refFile())
    expect(saveWorkPlanStep(win())).toBe(false)
    expect(server.saves()).toEqual([])
    server.lock.value = null
    await settle(2)
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#1').pre_instruction_attachment).toEqual(refFile())
  })

  it('malformed server references are rejected before changing the child', async () => {
    await openStep(server)
    server.failNextUpload(apiFake.ok({ reference: { ...refFile(), doc_id: 'other' } }))
    await chooseFile()
    expect(win().issue).toBe('upload_failed')
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    server.failNextUpload(apiFake.ok({ reference: { ...refFile(), filename: 'ordinary.txt' } }))
    await expect(workPlanUploadInstruction(PLAN_DOC, 'T#1', new File(['x'], 'x.txt'))).rejects.toThrow()
  })
})
