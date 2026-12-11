import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setWorkPlanStepEditHandler } from '@/features/workPlanWindow'
import { pairedDesignBody } from '@/features/workPlanWindow/workPlanEditModel'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import {
  click, mountWindows, open, q, qa, resetWindows, row, servePlan, text, typeArea, typeInto,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { PLAN_DOC, hiddenPlanBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// JSON in and out of the work plan edit window: the title bar's [JSON 가져오기] [JSON 내보내기] [JSON 원문 보기], the raw
// view that follows the draft, an import (paste or file) that only fills the draft, and a refused JSON that says why.
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  server.answer = planReadAnswer({ body: hiddenPlanBody() })
  await mountWindows()
})

afterEach(resetWindows)

/** hiddenPlanBody as JSON, changed by `change`. */
function json(change?: (body: Record<string, any>) => void): string {
  const body = hiddenPlanBody() as Record<string, any>
  change?.(body)
  return JSON.stringify(body)
}

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

describe('work plan JSON window', () => {
  it('has [JSON Import] [JSON Export] [JSON View raw text] in the title bar, not the document upload / download', async () => {
    await open()
    const buttons = ['wp-edit-json-import', 'wp-edit-json-export', 'wp-edit-json-raw'].map((id) => q(id) as HTMLButtonElement)
    expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual(['JSON 가져오기', 'JSON 내보내기', 'JSON 원문 보기'])
    expect(buttons.every((button) => !button.disabled)).toBe(true)
    expect(q('wp-edit-json')?.closest('.ui-modeless-titlebar')).not.toBeNull()
    expect(q('document-io')).toBeNull()
  })

  it('opens a read-only JSON window of its own with the body the save sends, and follows an edit', async () => {
    await open()
    await click(q('wp-edit-json-raw'))
    expect(document.body.querySelectorAll('.ui-modeless-panel')).toHaveLength(2)
    expect(q('wp-json-window')?.dataset.mode).toBe('raw')
    expect(text(q('wp-json-heading'))).toContain('작업계획 JSON')
    const raw = q('wp-json-raw') as HTMLTextAreaElement
    expect(raw.readOnly).toBe(true)
    expect(JSON.parse(raw.value)).toEqual(pairedDesignBody(hiddenPlanBody() as any))

    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '원문 확인')
    expect(JSON.parse((q('wp-json-raw') as HTMLTextAreaElement).value).steps.find((step: any) => step.key === 'T#2').note).toBe('원문 확인')

    await click(q('wp-json-close'))
    expect(q('wp-json-window')).toBeNull()
    expect(q('wp-edit-window')).not.toBeNull()
    expect(server.saves()).toEqual([])
  })

  it('checks a pasted JSON and puts it in the draft (dirty, nothing sent), and [Save] PUTs that body whole', async () => {
    await open()
    await click(q('wp-edit-json-import'))
    expect(q('wp-json-window')?.dataset.mode).toBe('import')
    expect((q('wp-json-apply') as HTMLButtonElement).disabled).toBe(true)

    const incoming = hiddenPlanBody() as Record<string, any>
    incoming.steps.find((step: any) => step.key === 'T#2').note = '가져온 메모'
    incoming.steps[0].note = '가져온 설계 지시' // a hidden DS Step
    incoming.steps[4].review_count = 3 // a hidden T2 Step
    incoming.x_imported = { from: 'paste' }
    await typeArea(q('wp-json-input'), JSON.stringify(incoming))
    await click(q('wp-json-apply'))

    expect(q('wp-json-window')).toBeNull()
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(q('wp-edit-notice')?.dataset.key).toBe('imported')
    expect((q('wp-edit-step-note', row('c_t2|main')!) as HTMLInputElement).value).toBe('가져온 메모')
    expect(qa('wp-edit-card').map((card) => card.dataset.card)).toEqual(['c_d1', 'c_t1', 'c_t2', 'c_ts1'])
    expect(server.saves()).toEqual([])

    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    expect(server.lastSave().base_revision_no).toBe(2)
    expect(server.lastSave().body).toEqual(pairedDesignBody(incoming as any))
    expect(q('wp-edit-dirty')).toBeNull()
  })

  it('reads a chosen file and takes it the same way', async () => {
    await open()
    await click(q('wp-edit-json-import'))
    const incoming = hiddenPlanBody() as Record<string, any>
    incoming.steps[1].note = '파일에서'
    const input = q('wp-json-file') as HTMLInputElement
    Object.defineProperty(input, 'files', { configurable: true, value: [new File([JSON.stringify(incoming)], 'plan.json', { type: 'application/json' })] })
    input.dispatchEvent(new Event('change'))
    await waitUntil(() => expect(q('wp-json-window')).toBeNull())

    expect(q('wp-edit-dirty')).not.toBeNull()
    await click(q('wp-edit-save'))
    expect(server.lastSave().body).toEqual(pairedDesignBody(incoming as any))
  })

  it('says why a JSON the client refuses is refused, in names (no type code or Step key), and leaves the draft and the server untouched', async () => {
    await open()
    await click(q('wp-edit-json-import'))

    await typeArea(q('wp-json-input'), '{ "wp_version": 2,')
    await click(q('wp-json-apply'))
    expect(qa('wp-json-issue').map((issue) => issue.dataset.code)).toEqual(['syntax'])
    expect(text(q('wp-json-issue'))).toBe('JSON 형식이 아닙니다.')
    expect((q('wp-json-input') as HTMLTextAreaElement).getAttribute('aria-invalid')).toBe('true')
    expect(q('wp-json-window')).not.toBeNull()

    // typing again clears the reasons
    await typeArea(q('wp-json-input'), json((b) => (b.quantities.T.count = 3)))
    expect(qa('wp-json-issue')).toHaveLength(0)
    await click(q('wp-json-apply'))
    expect(qa('wp-json-issue').map((issue) => issue.dataset.code)).toEqual(['step_count'])
    expect(text(q('wp-json-issue'))).toBe('작업 수량과 단계 수가 다릅니다.')

    await typeArea(q('wp-json-input'), json((b) => b.steps.splice(3, 1)))
    await click(q('wp-json-apply'))
    expect(text(q('wp-json-issue'))).toBe('3번째 단계의 지시서와 결과 짝이 맞지 않습니다.')

    await typeArea(q('wp-json-input'), json((b) => (b.wp_version = 3)))
    await click(q('wp-json-apply'))
    expect(text(q('wp-json-issue'))).toBe('작업계획 형식 버전(3)이 이 작업계획의 버전(2)과 다릅니다.')

    // the started Basic design card (c_d1) put after Task 1
    await typeArea(q('wp-json-input'), json((b) => {
      const [ds, d1, ...rest] = b.steps
      b.steps = [ds, rest[0], rest[1], d1, ...rest.slice(2)]
    }))
    await click(q('wp-json-apply'))
    expect(qa('wp-json-issue').map((issue) => issue.dataset.code)).toEqual(['started'])

    const shown = qa('wp-json-issue').map((issue) => issue.textContent ?? '').join(' ')
    expect(shown).not.toMatch(/\b(DS|T2|TR|T)#?\d*\b/)
    expect(q('wp-edit-dirty')).toBeNull()
    expect(q('wp-edit-notice')).toBeNull()
    expect(qa('wp-edit-card').map((card) => card.dataset.card)).toEqual(['c_d1', 'c_t1', 'c_t2', 'c_ts1'])
    expect(server.saves()).toEqual([])
  })

  it('exports a .json file of the draft as the save sends it (unsaved edits included) and sends nothing', async () => {
    const capture = downloadCapture()
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t1|main')!), '내보낼 메모')
    await click(q('wp-edit-json-export'))
    expect(capture.downloads).toHaveLength(1)
    expect(capture.downloads[0].filename).toBe(`${PLAN_DOC}.json`)
    expect(capture.downloads[0].blob?.type).toBe('application/json;charset=utf-8')
    const exported = await readBlob(capture.downloads[0].blob!)
    const expected = hiddenPlanBody() as Record<string, any>
    expected.steps[2].note = '내보낼 메모'
    expect(JSON.parse(exported)).toEqual(pairedDesignBody(expected as any))
    expect(server.saves()).toEqual([])
    expect(q('wp-edit-dirty')).not.toBeNull()

    // the file read back is the plan being edited: taken as no change
    await click(q('wp-edit-json-import'))
    await typeArea(q('wp-json-input'), exported)
    await click(q('wp-json-apply'))
    expect(q('wp-json-window')).toBeNull()
    expect(q('wp-edit-notice')?.dataset.key).toBe('imported_unchanged')
    await click(q('wp-edit-save'))
    expect(server.lastSave().body).toEqual(pairedDesignBody(expected as any))
  })

  it('turns [JSON Import] off with its reason when locked, while the export and the raw view stay', async () => {
    server.answer = planReadAnswer({ body: hiddenPlanBody(), editable: false, edit_locked_reason: 'final_approved' })
    await open()
    const importButton = q('wp-edit-json-import') as HTMLButtonElement
    expect(importButton.disabled).toBe(true)
    expect(importButton.title).toBe('지금은 작업계획을 편집할 수 없어 가져올 수 없습니다.')
    expect((q('wp-edit-json-export') as HTMLButtonElement).disabled).toBe(false)
    expect((q('wp-edit-json-raw') as HTMLButtonElement).disabled).toBe(false)
    await click(importButton)
    expect(q('wp-json-window')).toBeNull()
  })

  it('turns the import window off and takes nothing when a lock arrives while it is open', async () => {
    const external = ref<'read_only' | 'run_locked' | null>(null)
    await open({ external: () => external.value })
    await click(q('wp-edit-json-import'))
    await typeArea(q('wp-json-input'), json((b) => (b.steps.find((step: any) => step.key === 'T#2').note = '잠금 뒤')))

    external.value = 'run_locked'
    await settle(2)
    expect(q('wp-edit-lock')?.dataset.reason).toBe('run_locked')
    expect(q('wp-json-blocked')?.dataset.reason).toBe('locked')
    expect((q('wp-json-apply') as HTMLButtonElement).disabled).toBe(true)
    expect((q('wp-json-choose') as HTMLButtonElement).disabled).toBe(true)
    expect((q('wp-json-input') as HTMLTextAreaElement).disabled).toBe(true)
    await click(q('wp-json-apply'))
    expect(q('wp-edit-dirty')).toBeNull()
    expect((q('wp-edit-step-note', row('c_t2|main')!) as HTMLInputElement).value).toBe('')
  })

  it('turns [JSON Import] off while a Step window holds edits, until they are saved or dropped', async () => {
    setWorkPlanStepEditHandler({ open: () => {}, pending: () => true })
    await open()
    const importButton = q('wp-edit-json-import') as HTMLButtonElement
    expect(importButton.disabled).toBe(true)
    expect(importButton.title).toBe('단계 상세 편집 창의 변경을 저장하거나 취소한 뒤 가져오세요.')
  })

  it('refuses with why a pre-instruction the window cannot draw or a card id two cards share, and keeps the draft drawn and clean', async () => {
    await open()
    await click(q('wp-edit-json-import'))

    await typeArea(q('wp-json-input'), json((b) => (b.steps[2].pre_instruction_text = 123)))
    await click(q('wp-json-apply'))
    expect(qa('wp-json-issue').map((issue) => issue.dataset.code)).toEqual(['step_value'])
    expect(text(q('wp-json-issue'))).toBe('3번째 단계의 값(AI·메모·검수·사전 지시서) 형식이 맞지 않습니다.')

    await typeArea(q('wp-json-input'), json((b) => (b.steps[2].pre_instruction_text = { text: '사전 지시' })))
    await click(q('wp-json-apply'))
    expect(qa('wp-json-issue').map((issue) => issue.dataset.code)).toEqual(['step_value'])

    // the second work set given the first one's card id
    await typeArea(q('wp-json-input'), json((b) => { b.steps[6].card_id = 'c_t1'; b.steps[7].card_id = 'c_t1' }))
    await click(q('wp-json-apply'))
    expect(qa('wp-json-issue').map((issue) => issue.dataset.code)).toEqual(['card_id_duplicate'])
    expect(text(q('wp-json-issue'))).toBe('7번째 단계의 카드 식별자가 다른 카드와 같습니다.')

    expect(q('wp-json-window')).not.toBeNull()
    expect(q('wp-edit-dirty')).toBeNull()
    expect(q('wp-edit-notice')).toBeNull()
    expect(qa('wp-edit-card').map((card) => card.dataset.card)).toEqual(['c_d1', 'c_t1', 'c_t2', 'c_ts1'])
    expect(q('wp-edit-step-instruction', row('c_t1|main')!)).not.toBeNull()

    // the second work set's row edits that row only
    await click(q('wp-json-cancel'))
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '두 번째 작업')
    expect((q('wp-edit-step-note', row('c_t1|main')!) as HTMLInputElement).value).toBe('')
    await click(q('wp-edit-save'))
    const expected = hiddenPlanBody() as Record<string, any>
    expected.steps.find((step: any) => step.key === 'T#2').note = '두 번째 작업'
    expect(server.lastSave().body).toEqual(pairedDesignBody(expected as any))
  })
})
