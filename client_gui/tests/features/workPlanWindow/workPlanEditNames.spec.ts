import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { closeAllWorkPlanEditWindows } from '@/features/workPlanWindow'
import { workPlanDocumentNameKey } from '@/features/workPlanWindow/workPlanPresentation'
import {
  box, card, click, mountWindows, open, q, qa, resetWindows, row, servePlan, text, typeInto,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { hiddenPlanBody, hiddenSteps, planBody, planReadAnswer, planStep } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// A design sheet is named 「Design instruction」 (DS) / 「Design document」 (D / P / L / DB) — the names of the Designer Design card's lines — never
// 「설계 문서」 or 「설계 지시서」; the other rows keep their names.
let server: PlanServer

beforeEach(async () => {
  resetWindows()
  server = servePlan()
  await mountWindows()
})

afterEach(resetWindows)

const docs = (cardId: string) => qa('wp-edit-card-doc', q('wp-edit-card-summary', card(cardId)!)!).map(text)

describe('work plan document names', () => {
  it('names DS Design instruction, D / P / L / DB Design document, and keeps instruction, result, TS and TSR as before', () => {
    expect(workPlanDocumentNameKey('DS', 'single')).toBe('document.design_instruction')
    for (const design of ['D', 'P', 'L', 'DB']) expect(workPlanDocumentNameKey(design, 'single')).toBe('document.design')
    expect(workPlanDocumentNameKey('N', 'instruction')).toBe('document.instruction')
    expect(workPlanDocumentNameKey('T', 'instruction')).toBe('document.instruction')
    expect(workPlanDocumentNameKey('TR', 'result')).toBe('document.report')
    expect(workPlanDocumentNameKey('TS', 'instruction')).toBe('document.scenario')
    expect(workPlanDocumentNameKey('TSR', 'result')).toBe('document.test_report')
  })

  it('says Design document on every design sheet row, its card summary and its review popover, while work and test rows keep their names', async () => {
    const body = planBody() as Record<string, any>
    body.quantities.P = { unit: 'sheet', count: 1 }
    body.quantities.L = { unit: 'sheet', count: 1 }
    body.quantities.DB = { unit: 'sheet', count: 1 }
    body.steps.splice(
      1,
      0,
      planStep({ key: 'P#1', card_id: 'c_p1', type: 'P', ordinal: 1 }),
      planStep({ key: 'L#1', card_id: 'c_l1', type: 'L', ordinal: 1 }),
      planStep({ key: 'DB#1', card_id: 'c_db1', type: 'DB', ordinal: 1 }),
    )
    server.answer = planReadAnswer({ body, step_execution_status: [] })
    await open()
    for (const [cardId, name] of [['c_d1', '기본 설계 1'], ['c_p1', '프로토콜 1'], ['c_l1', '로직 1'], ['c_db1', '데이터베이스 설계 1']]) {
      expect(text(q('wp-edit-card-name', card(cardId)!))).toBe(name)
      expect(docs(cardId)).toEqual(['설계 지시', '설계서'])
      expect(text(q('wp-edit-step-type', row(`${cardId}|result`)!))).toContain('설계서')
    }
    expect(docs('c_t1')).toEqual(['지시서', '레포트'])
    expect(docs('c_ts1')).toEqual(['테스트 시나리오', '테스트 레포트'])
    await click(q('wp-edit-step-review', row('c_d1|result')!))
    expect(text(q('wp-edit-review-context', q('wp-edit-review-popover')!))).toBe('기본 설계 1 · 설계서')
    const shown = text(q('wp-edit-window')) ?? ''
    for (const word of ['설계 문서', '설계 지시서']) expect(shown).not.toContain(word)
  })

  it('names the design row Design document in en and 設計書 in ja', async () => {
    for (const [locale, name] of [['en', 'Design document'], ['ja', '設計書']] as const) {
      i18n.global.locale.value = locale
      await open()
      expect(docs('c_d1')).toEqual([locale === 'en' ? 'Design instruction' : '設計指示', name])
      closeAllWorkPlanEditWindows()
      await settle(2)
    }
  })

  it('leaves a legacy DS unchanged while the design card exposes its own instruction', async () => {
    server.answer = planReadAnswer({ body: hiddenPlanBody() })
    await open()
    expect(box('DS')).toBeNull()
    expect(qa('wp-edit-step').map((item) => item.dataset.step)).not.toContain('DS#1')
    expect(docs('c_d1')).toEqual(['설계 지시', '설계서'])
    expect(text(q('wp-edit-window'))).toContain('설계 지시')
    await typeInto(q('wp-edit-step-note', row('c_d1|main')!), '설계 행')
    await click(q('wp-edit-save'))
    expect(hiddenSteps(server.lastSave().body)).toEqual(hiddenSteps(hiddenPlanBody()))
  })
})
