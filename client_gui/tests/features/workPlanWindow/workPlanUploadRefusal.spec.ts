import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { documentIoDraw, documentIoUpload, resetDocumentIo } from '@/features/documentWindow/documentIo'
import { resetDocumentEditRegistry } from '@/features/documentWindow/documentEditRegistry'
import { setWorkPlanEditOpener } from '@/features/workPlanWindow'
import { workPlanEditWindowList, workPlanEditWindowOf } from '@/features/workPlanWindow/workPlanEditWindows'
import { apiFake } from '@testkit/network/apiFake'
import { mountWindows, q, resetWindows, servePlan } from '@testkit/seed/features/workPlanWindow/planEditHost'
import { PLAN_DOC, PLAN_FLOW, hiddenPlanBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

// The work plan window the document [업로드] opens follows the refusal its opener hands it for the document's project: a
// refused person gets the window locked with the refusal's sentence, nothing else is sent, and no import window opens.
const PROJECT = 'flowgate'
const VIEWER_SENTENCE = '이 프로젝트에서 보기 전용 역할이라 할 수 없습니다(개발자 이상 필요).'
/** The refusal sentence per project; a project with no entry has no answer. */
const refused = reactive<Record<string, string | null>>({})
let opener = vi.fn()

beforeEach(async () => {
  resetWindows()
  resetDocumentIo()
  resetDocumentEditRegistry()
  for (const key of Object.keys(refused)) delete refused[key]
  opener = vi.fn((_docId: string, _flowId: string, projectId?: string | null) => ({
    external: () => null,
    saved: () => {},
    refusal: () => refused[projectId ?? ''] ?? null,
  }))
  setWorkPlanEditOpener(opener)
  const server = servePlan()
  server.answer = planReadAnswer({ body: hiddenPlanBody() })
  apiFake.on('GET /api/v1/documents/:doc', apiFake.ok({ doc_id: PLAN_DOC, type_code: 'WP', project_id: PROJECT, group_id: PLAN_FLOW, is_editable: true, download_available: true }))
  await mountWindows()
})

afterEach(() => {
  setWorkPlanEditOpener(null)
  resetDocumentIo()
  resetWindows()
})

/** What the document [업로드] does: draw the document's buttons, then press the upload (the real coordinator). */
async function upload(projectId: string | null = PROJECT) {
  documentIoDraw(PLAN_DOC)
  await settle(2)
  await documentIoUpload(PLAN_DOC, { context: { projectId, groupId: PLAN_FLOW } })
  await settle(2)
}

const refusalOf = () => workPlanEditWindowOf(PLAN_DOC)!.request.refusal?.() ?? null

describe('[Upload] of a work plan: the window it opens follows the refusal of project.document.update', () => {
  it('a viewer: the window opens locked with the refusal as the reason, [Save] is off, no import window, nothing is sent', async () => {
    refused[PROJECT] = VIEWER_SENTENCE
    await upload()
    expect(workPlanEditWindowList().map((win) => win.docId)).toEqual([PLAN_DOC])
    expect(refusalOf()).toBe(VIEWER_SENTENCE)
    const lock = q('wp-edit-lock')
    expect(lock).not.toBeNull()
    expect(lock!.dataset.reason).toBe('permission')
    expect(lock!.textContent).toContain(VIEWER_SENTENCE)
    expect((q('wp-edit-save') as HTMLButtonElement).disabled).toBe(true)
    // Locked: no import.
    expect(q('wp-json-window')).toBeNull()
    expect(apiFake.requests.filter((request) => request.method !== 'GET')).toEqual([])
  })

  it('a developer (nothing refused): unlocked, and the import window opens as before', async () => {
    refused[PROJECT] = null
    await upload()
    expect(refusalOf()).toBeNull()
    expect(q('wp-edit-lock')).toBeNull()
    expect(q('wp-json-window')?.dataset.mode).toBe('import')
  })

  it('the refusal is the document’s project’s answer, not the selected card’s project', async () => {
    // The selected card's project may do everything; the document's project (the one the upload asked with) is view only.
    refused[PROJECT] = null
    refused.other = VIEWER_SENTENCE
    await upload('other')
    expect(opener).toHaveBeenCalledWith(PLAN_DOC, PLAN_FLOW, 'other')
    expect(workPlanEditWindowOf(PLAN_DOC)!.request.projectId).toBe('other')
    expect(refusalOf()).toBe(VIEWER_SENTENCE)
    expect(q('wp-edit-lock')!.dataset.reason).toBe('permission')
    // And the other way round.
    resetWindows()
    resetDocumentIo()
    refused[PROJECT] = VIEWER_SENTENCE
    refused.other = null
    await upload('other')
    expect(refusalOf()).toBeNull()
    expect(q('wp-edit-lock')).toBeNull()
  })

  it('no answer yet for that project: nothing is locked (the save is still checked by the server)', async () => {
    await upload()
    expect(refusalOf()).toBeNull()
    expect(q('wp-edit-lock')).toBeNull()
  })

  it('an answer that arrives or changes later follows: refused → locked, granted → unlocked', async () => {
    await upload()
    expect(q('wp-edit-lock')).toBeNull()
    refused[PROJECT] = VIEWER_SENTENCE
    await settle(2)
    expect(q('wp-edit-lock')!.textContent).toContain(VIEWER_SENTENCE)
    refused[PROJECT] = null
    await settle(2)
    expect(q('wp-edit-lock')).toBeNull()
  })

  it('without a Designer (no opener registered) the window stays run-locked, as before', async () => {
    setWorkPlanEditOpener(null)
    refused[PROJECT] = VIEWER_SENTENCE
    await upload()
    // The button's own reason blocks it: no verdict, no window.
    expect(workPlanEditWindowList()).toHaveLength(0)
  })
})
