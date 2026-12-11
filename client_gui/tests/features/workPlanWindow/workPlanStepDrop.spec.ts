import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { dropWorkPlanStepFiles } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  UPLOAD_PATH, bytes, child, chooseFile, disabled, drop, fill, mountEditWindows, openStep, pencil, quantity, refFile, serveSteps, win, type StepServer,
} from '@testkit/seed/features/workPlanWindow/stepWindowHost'
import { click, q, resetWindows } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { settle } from '@testkit/time/settle'

// The attachment area of the Step window: drop, replace, remove, and the notes that moved into tooltips.
let server: StepServer

beforeEach(async () => {
  resetWindows()
  server = serveSteps()
  await mountEditWindows()
})

afterEach(resetWindows)

const stepOf = (key: string) => server.saved().steps.find((step: any) => step.key === key)
const error = () => q('wp-step-error', child())
const choose = () => q('wp-step-choose', child())!
const newRow = () => document.querySelector<HTMLElement>('[data-test="wp-edit-step"][data-step="T#3"]')!

describe('the attachment area: drop, replace, remove and the moved notes', () => {
  it('a dropped file takes the picker’s upload with the stored key; the area shows icon, name, replace and remove', async () => {
    await openStep(server)
    expect(child().querySelector('.step-file-icon svg path')!.getAttribute('d')).toBeTruthy()
    expect(q('wp-step-file-name', child())!.textContent).toBe('brief.txt')
    expect(choose().textContent!.trim()).toBe('교체')
    expect(q('wp-step-remove', child())!.textContent!.trim()).toBe('삭제')
    const { over, effect, event, dragging } = await drop([bytes('dropped.txt')])
    expect(over.defaultPrevented).toBe(true)
    expect(effect).toBe('copy')
    expect(dragging).toBe(true)
    expect(event.defaultPrevented).toBe(true)
    expect(q('wp-step-drop', child())!.classList.contains('is-drag-over')).toBe(false)
    expect(server.uploads()).toHaveLength(1)
    expect(server.uploads()[0].path).toBe(UPLOAD_PATH)
    expect(server.uploadForm().step_key).toBe('T#1')
    expect(server.uploadForm().file.name).toBe('dropped.txt')
    expect(q('wp-step-file-name', child())!.textContent).toBe('dropped.txt')
    expect(server.saves()).toEqual([])
    // Replace by a second drop, then by the picker: the last one is the draft's.
    await drop([bytes('second.txt')])
    await chooseFile('picked.txt')
    expect(server.uploads()).toHaveLength(3)
    expect(q('wp-step-file-name', child())!.textContent).toBe('picked.txt')
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#1').pre_instruction_attachment).toEqual(refFile('picked.txt'))
    expect(server.reserved).toEqual(new Set([refFile('picked.txt').filename]))
    // Remove: the area goes back to its empty state; the parent PUT clears the reference.
    await pencil('c_t1|main')
    await click(q('wp-step-remove', child()))
    expect(q('wp-step-file-name', child())).toBeNull()
    expect(q('wp-step-file-empty', child())!.textContent).toBe('파일을 끌어 놓거나 선택하세요')
    expect(choose().textContent!.trim()).toBe('파일 선택')
    expect(q('wp-step-remove', child())).toBeNull()
    await click(q('wp-step-save', child()))
    await click(q('wp-edit-save'))
    expect(stepOf('T#1').pre_instruction_attachment).toBeNull()
    expect(server.reserved.size).toBe(0)
  })

  it('a dropped file over the size limit is refused before POST and the error names the limit; the exact limit uploads', async () => {
    server.answer.limits.pre_instruction_attachment_max_bytes = 2
    await openStep(server)
    await drop([bytes('too-large.txt', 3)])
    expect(server.uploads()).toEqual([])
    expect(win().issue).toBe('file_limit')
    expect(error()!.dataset.issue).toBe('file_limit')
    expect(error()!.textContent).toContain('첨부 파일 크기 제한(2 B)을 초과했습니다.')
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    await drop([bytes('exact.txt', 2)])
    expect(server.uploads()).toHaveLength(1)
    expect(error()).toBeNull()
    expect(q('wp-step-file-name', child())!.textContent).toBe('exact.txt')
  })

  it('a result step has no drop area and takes no dropped file', async () => {
    await openStep(server, 'c_t1|result')
    expect(q('wp-step-drop', child())).toBeNull()
    expect(q('wp-step-attachment-info', child())).toBeNull()
    await dropWorkPlanStepFiles(win(), [bytes('no.txt')])
    await dropWorkPlanStepFiles(win(), [bytes('a.txt'), bytes('b.txt')])
    expect(server.uploads()).toEqual([])
    expect(win().issue).toBeNull()
    expect(win().draft.preInstructionAttachment).toBeNull()
  })

  it('a new card’s drop is refused with the save-first error until the parent is saved; then it uploads with the new key', async () => {
    await openStep(server)
    await click(q('wp-step-cancel', child()))
    await click(q('wp-edit-quantity-inc', quantity()))
    await click(q('wp-edit-step-edit', newRow()))
    expect(q('wp-step-file-empty', child())!.textContent).toBe('작업계획 저장 후 첨부할 수 있습니다')
    expect(disabled(choose())).toBe(true)
    const { over, dragging } = await drop([bytes('early.txt')])
    expect(over.defaultPrevented).toBe(true)
    expect(dragging).toBe(false)
    expect(server.uploads()).toEqual([])
    expect(error()!.dataset.issue).toBe('save_parent_first')
    expect(error()!.textContent).toContain('새 단계의 첨부는 작업계획을 저장한 후 등록할 수 있습니다.')
    await click(q('wp-edit-save'))
    expect(win().session.attachmentStepKey()).toBe('T#3')
    expect(q('wp-step-file-empty', child())!.textContent).toBe('파일을 끌어 놓거나 선택하세요')
    await drop([bytes('later.txt')])
    expect(server.uploadForm().step_key).toBe('T#3')
    expect(q('wp-step-file-name', child())!.textContent).toBe('later.txt')
  })

  it.each(['read_only', 'run_locked'] as const)('a %s lock refuses the drop and keeps the draft', async (reason) => {
    await openStep(server)
    server.lock.value = reason
    await settle(2)
    const { effect, dragging } = await drop([bytes('locked.txt')])
    expect(effect).toBe('none')
    expect(dragging).toBe(false)
    expect(server.uploads()).toEqual([])
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    expect(disabled(q('wp-step-remove', child()))).toBe(true)
  })

  it('an upload in flight refuses another drop', async () => {
    await openStep(server)
    const held = server.holdNextUpload()
    await drop([bytes('first.txt')])
    expect(choose().textContent!.trim()).toBe('업로드 중…')
    const { effect } = await drop([bytes('second.txt')])
    expect(effect).toBe('none')
    expect(server.uploads()).toHaveLength(1)
    held.release(apiFake.ok({ reference: refFile('first.txt') }))
    await settle(2)
    expect(q('wp-step-file-name', child())!.textContent).toBe('first.txt')
  })

  it('several files are refused with one message; a drag without files (a card, text) is not taken', async () => {
    await openStep(server)
    await drop([bytes('a.txt'), bytes('b.txt')])
    expect(server.uploads()).toEqual([])
    expect(error()!.dataset.issue).toBe('one_file')
    expect(error()!.textContent).toContain('파일은 하나만 첨부할 수 있습니다.')
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    await fill(q('wp-step-text', child()), 'clears the error')
    expect(error()).toBeNull()
    const { over, event, dragging } = await drop([], ['text/plain'])
    expect(over.defaultPrevented).toBe(false)
    expect(event.defaultPrevented).toBe(false)
    expect(dragging).toBe(false)
    expect(server.uploads()).toEqual([])
    expect(error()).toBeNull()
  })

  it.each([
    [500, 'server error', undefined],
    [422, 'Work plan is not editable.', 'not_editable'],
  ] as const)('a dropped upload failing with %s is classified as the picker’s (upload_failed, lock refresh)', async (status, detail, reason) => {
    await openStep(server)
    server.failNextUpload(httpError(status, { detail }))
    await drop([bytes('fails.txt')])
    expect(win().issue).toBe('upload_failed')
    expect(win().draft.preInstructionAttachment?.original_filename).toBe('brief.txt')
    if (reason) expect(q('wp-step-lock', child())!.dataset.reason).toBe(reason)
    else expect(q('wp-step-lock', child())).toBeNull()
    expect(server.saves()).toEqual([])
  })

  it('the long notes are tooltips, not text; the checks they describe still hold', async () => {
    await openStep(server)
    const shown = child().textContent!
    for (const note of ['파일은 즉시 업로드됩니다', '이 단계만 작업계획 편집에 반영합니다', 'bytes', '저장한 후 등록할 수 있습니다']) expect(shown).not.toContain(note)
    const info = q('wp-step-attachment-info', child())!
    expect(info.getAttribute('aria-label')).toBe('첨부 안내')
    expect(info.getAttribute('title')).toBe('파일 1개, 최대 1 MB. 파일은 즉시 업로드됩니다. 취소·교체·제거된 파일은 다음 작업계획 저장 성공 시 정리됩니다.')
    expect(q('wp-step-save', child())!.getAttribute('title')).toBe('이 단계만 작업계획 편집에 반영합니다. 서버 저장은 부모 작업계획의 [저장]에서 합니다.')
    // The limit in the tooltip is the one the check uses.
    await drop([bytes('big.txt', 1048577)])
    expect(win().issue).toBe('file_limit')
    expect(error()!.textContent).toContain('(1 MB)')
    expect(server.uploads()).toEqual([])
    // A new card's tooltip starts with the save-first rule.
    await click(q('wp-step-cancel', child()))
    await click(q('wp-edit-quantity-inc', quantity()))
    await click(q('wp-edit-step-edit', newRow()))
    expect(q('wp-step-attachment-info', child())!.getAttribute('title')).toMatch(/^새 단계의 첨부는 작업계획을 저장한 후 등록할 수 있습니다\. 파일 1개, 최대 1 MB\./)
  })

  it('a fractional size limit reads as such in the tooltip and the error', async () => {
    server.answer.limits.pre_instruction_attachment_max_bytes = 1536
    await openStep(server)
    expect(q('wp-step-attachment-info', child())!.getAttribute('title')).toContain('파일 1개, 최대 1.5 KB.')
    await drop([bytes('over.txt', 1537)])
    expect(error()!.textContent).toContain('(1.5 KB)')
    expect(server.uploads()).toEqual([])
  })

  it('no size limit: the tooltip names none and any size is dropped', async () => {
    server.answer.limits.pre_instruction_attachment_max_bytes = 0
    await openStep(server)
    expect(q('wp-step-attachment-info', child())!.getAttribute('title')).not.toContain('최대')
    await drop([bytes('any-size.txt', 4096)])
    expect(server.uploads()).toHaveLength(1)
  })
})
