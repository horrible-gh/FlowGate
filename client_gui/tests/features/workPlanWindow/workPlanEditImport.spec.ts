import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { documentIoDownload, documentIoNotices, resetDocumentIo } from '@/features/documentWindow/documentIo'
import { openWorkPlanEditImport, setWorkPlanEditOpener, setWorkPlanStepEditHandler, workPlanEditWindowList, workPlanEditWindowOf } from '@/features/workPlanWindow'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  click, mountWindows, open, q, resetWindows, row, servePlan, typeArea, typeInto,
  type PlanServer,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { PLAN_DOC, PLAN_FLOW, hiddenPlanBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// The document [업로드] of the plan opens this window's import (a new window once the plan is read, an open one reused;
// blocked or unread: no import window; saved by [저장] only), and the document [다운로드] file — the stored plan, not the
// draft — read back into the same revision is no change.
let server: PlanServer
let opener = vi.fn((_docId: string, _flowId: string) => ({ external: () => null, saved: () => {} }))
const IMPORT_ASK = { projectId: 'flowgate', groupId: null }

beforeEach(async () => {
  resetWindows()
  resetDocumentIo()
  opener = vi.fn((_docId: string, _flowId: string) => ({ external: () => null, saved: () => {} }))
  setWorkPlanEditOpener(opener)
  server = servePlan()
  server.answer = planReadAnswer({ body: hiddenPlanBody() })
  apiFake.on(`GET /api/v1/documents/${PLAN_DOC}`, apiFake.ok({
    doc_id: PLAN_DOC, type_code: 'WP', project_id: 'flowgate', group_id: PLAN_FLOW,
    title: server.answer.title, status: 'open', is_editable: true, download_available: true,
  }))
  await mountWindows()
})

afterEach(() => {
  setWorkPlanEditOpener(null)
  resetDocumentIo()
  resetWindows()
})

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

/** The plan's .json as the document [다운로드] saves it (the server's stored body). */
async function downloaded(): Promise<string> {
  const files: Blob[] = []
  await documentIoDownload(PLAN_DOC, { save: (blob) => void files.push(blob) })
  expect(files).toHaveLength(1)
  return readBlob(files[0])
}

describe('work plan edit window opened by the document upload', () => {
  it('opens the import window once the plan is read, once per request, and sends nothing', async () => {
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    // the document's project goes with the ask (the refusal is its answer)
    expect(opener).toHaveBeenCalledWith(PLAN_DOC, 'flowgate.v02.0072', 'flowgate')
    await settle(2)
    expect(workPlanEditWindowList()).toHaveLength(1)
    expect(q('wp-edit-window')).not.toBeNull()
    expect(q('wp-json-window')?.dataset.mode).toBe('import')

    await click(q('wp-json-cancel'))
    expect(q('wp-json-window')).toBeNull()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '편집')
    expect(q('wp-json-window')).toBeNull()
    expect(server.saves()).toEqual([])
  })

  it('reuses an open window (one window, its external and saved kept, raised), and opens the import over the raw view', async () => {
    const external = () => null
    const saved = vi.fn()
    await open({ external, saved })
    await click(q('wp-edit-json-raw'))
    expect(q('wp-json-window')?.dataset.mode).toBe('raw')

    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    expect(workPlanEditWindowList()).toHaveLength(1)
    const win = workPlanEditWindowOf(PLAN_DOC)!
    expect(win.raise).toBe(1)
    expect(win.request.external).toBe(external)
    expect(win.request.saved).toBe(saved)
    expect(opener).not.toHaveBeenCalled()
    expect(document.body.querySelectorAll('[data-test="wp-edit-window"]')).toHaveLength(1)
    expect(q('wp-json-window')?.dataset.mode).toBe('import')

    // asked again after it was closed: it opens again (a new request)
    await click(q('wp-json-cancel'))
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    expect(win.raise).toBe(2)
    expect(q('wp-json-window')?.dataset.mode).toBe('import')
  })

  it('opens no import window when blocked at the ask (locked, a Step window holding edits), and the button says why', async () => {
    const external = ref<'read_only' | 'run_locked' | null>('run_locked')
    await open({ external: () => external.value })
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    expect(q('wp-json-window')).toBeNull()
    const importButton = q('wp-edit-json-import') as HTMLButtonElement
    expect(importButton.disabled).toBe(true)
    expect(importButton.title).toBe('지금은 작업계획을 편집할 수 없어 가져올 수 없습니다.')
    // the request was handled: the lock ending opens nothing by itself
    external.value = null
    await settle(2)
    expect(q('wp-json-window')).toBeNull()

    setWorkPlanStepEditHandler({ open: () => {}, pending: () => true })
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    expect(q('wp-json-window')).toBeNull()
    expect((q('wp-edit-json-import') as HTMLButtonElement).title).toBe('단계 상세 편집 창의 변경을 저장하거나 취소한 뒤 가져오세요.')
  })

  it('opens no import window for a plan that could not be read', async () => {
    server.readReply = httpError(404, { detail: 'x' })
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    expect(q('wp-edit-window')).not.toBeNull()
    expect(q('wp-json-window')).toBeNull()
  })

  it('only replaces the draft on import, and [Save] is the one PUT with base_revision_no', async () => {
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    const incoming = hiddenPlanBody() as Record<string, any>
    incoming.steps.find((step: any) => step.key === 'T#2').note = '업로드로 가져옴'
    await typeArea(q('wp-json-input'), JSON.stringify(incoming))
    await click(q('wp-json-apply'))
    expect(q('wp-edit-dirty')).not.toBeNull()
    expect(workPlanEditWindowOf(PLAN_DOC)?.dirty).toBe(true)
    expect(server.saves()).toEqual([])
    await click(q('wp-edit-save'))
    expect(server.saves()).toHaveLength(1)
    expect(server.lastSave().base_revision_no).toBe(2)
    expect(server.lastSave().body.steps.find((step: any) => step.key === 'T#2').note).toBe('업로드로 가져옴')
    expect(workPlanEditWindowOf(PLAN_DOC)?.dirty).toBe(false)
  })

  it('takes the downloaded .json put back into the same revision’s window as no change (not dirty)', async () => {
    const stored = await downloaded()
    expect(stored).toBe(`${JSON.stringify(server.answer.body, null, 2)}\n`)
    openWorkPlanEditImport(PLAN_DOC, IMPORT_ASK)
    await settle(2)
    await typeArea(q('wp-json-input'), stored)
    await click(q('wp-json-apply'))
    expect(q('wp-json-window')).toBeNull()
    expect(q('wp-edit-notice')?.dataset.key).toBe('imported_unchanged')
    expect(q('wp-edit-dirty')).toBeNull()
    expect(workPlanEditWindowOf(PLAN_DOC)?.dirty).toBe(false)
    expect((q('wp-edit-save') as HTMLButtonElement).disabled).toBe(true)
    expect(server.saves()).toEqual([])
  })

  it('downloads the stored plan, not the window’s unsaved draft, and says so once', async () => {
    await open()
    await typeInto(q('wp-edit-step-note', row('c_t2|main')!), '저장 안 한 메모')
    expect(workPlanEditWindowOf(PLAN_DOC)?.dirty).toBe(true)
    const stored = await downloaded()
    expect(JSON.parse(stored)).toEqual(hiddenPlanBody())
    expect(documentIoNotices().map((item) => item.key)).toEqual(['download_unsaved_excluded'])
  })
})
