/**
 * The document upload of a work plan in the document coordinator: the plan window's [JSON import] is asked for (an open window
 * is reused), never a file pick or a save of text, also before the document is read. A document that is not a work plan
 * keeps the file pick and the save of its text. The upload button is off with the plan window's reasons (locked, Step windows
 * holding edits), or when the server refuses the document.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, ref } from 'vue'
import { cardDocumentReplies, type CardDocumentReplies } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { workPlanDocuments, type WorkPlanDocuments } from '@testkit/seed/features/documentWindow/workPlanDocuments'
import { DOC, FLOW } from '@testkit/seed/features/workPlanWindow/workPlanFixtures'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { resetDocumentEditRegistry } from '@/features/documentWindow/documentEditRegistry'
import {
  documentIoButtons,
  documentIoDraw,
  documentIoInfo,
  documentIoUpload,
  resetDocumentIo,
} from '@/features/documentWindow/documentIo'
import {
  closeAllWorkPlanEditWindows,
  openWorkPlanEditWindow,
  setWorkPlanEditOpener,
  setWorkPlanStepEditHandler,
  workPlanEditWindowList,
  workPlanEditWindowOf,
} from '@/features/workPlanWindow/workPlanEditWindows'

const TR = `${FLOW}.0007-TR`

let docs: WorkPlanDocuments
let cards: CardDocumentReplies
let stored: Map<string, string>

/** The text saves sent to the server, through either document route. */
const sentSaves = () => cards.calls.length + cards.standaloneCalls.length

/** The opener the Inspector registers (its verdict as given). */
const openerLock = ref<'read_only' | 'run_locked' | null>(null)
const saved = vi.fn()
function registerOpener() {
  return setWorkPlanEditOpener(() => ({ external: () => openerLock.value, saved }))
}

async function ready(docId: string) {
  documentIoDraw(docId)
  await waitUntil(() => expect(documentIoInfo(docId).state).not.toBe('LOADING'))
}

function resetAll() {
  resetDocumentEditRegistry()
  resetDocumentIo()
  closeAllWorkPlanEditWindows()
  setWorkPlanEditOpener(null)
  setWorkPlanStepEditHandler(null)
}

beforeEach(() => {
  resetAll()
  openerLock.value = null
  saved.mockReset()
  docs = workPlanDocuments()
  docs.records[DOC] = { doc_id: DOC, type_code: 'WP', project_id: 'flowgate', group_id: FLOW, is_editable: true }
  docs.records[TR] = { doc_id: TR, type_code: 'TR', project_id: 'flowgate', group_id: FLOW, is_editable: true }
  stored = new Map()
  cards = cardDocumentReplies(
    (docId) => ({ content: stored.get(docId) ?? '' }),
    (docId, content) => void stored.set(docId, content ?? ''),
  )
})

afterEach(async () => {
  // Settle the held GET before the next test reuses the same document id.
  docs.releaseHeldReads()
  await settle()
  resetAll()
})

describe('upload of a work plan: the plan window’s [JSON import]', () => {
  it('opens the plan window asking for the import; no file pick, no text save — also called directly', async () => {
    registerOpener()
    await ready(DOC)
    const pick = vi.fn(async () => new File(['# x'], 'x.md'))
    await documentIoUpload(DOC, { pick, context: { projectId: 'p1', groupId: FLOW } })
    expect(pick).not.toHaveBeenCalled()
    expect(sentSaves()).toBe(0)
    expect(workPlanEditWindowList()).toHaveLength(1)
    const request = workPlanEditWindowOf(DOC)!.request
    expect(request).toMatchObject({ docId: DOC, projectId: 'p1', groupId: FLOW, initialMode: 'import' })
    // the opener's part: its verdict and its save callback
    expect(request.external?.()).toBeNull()
    request.saved?.(3)
    expect(saved).toHaveBeenCalledWith(3)
    expect(documentIoButtons(DOC).upload.busy).toBe(false)
  })

  it('pressed while the document is read (LOADING): the same — never the generic upload', async () => {
    registerOpener()
    docs.access[DOC] = 'hold'
    documentIoDraw(DOC)
    const pick = vi.fn(async () => new File(['# x'], 'x.md'))
    await documentIoUpload(DOC, { pick })
    expect(documentIoInfo(DOC).state).toBe('LOADING')
    expect(pick).not.toHaveBeenCalled()
    expect(sentSaves()).toBe(0)
    // no context and no read: the Flow from the id
    expect(workPlanEditWindowOf(DOC)?.request).toMatchObject({ projectId: null, groupId: FLOW, initialMode: 'import' })
  })

  it('without a context the read’s project and Flow', async () => {
    registerOpener()
    await ready(DOC)
    await documentIoUpload(DOC)
    expect(workPlanEditWindowOf(DOC)?.request).toMatchObject({ projectId: 'flowgate', groupId: FLOW })
  })

  it('an open window is reused: one window, its external · saved · title kept, brought back and to the front', async () => {
    registerOpener()
    await ready(DOC)
    const external = () => null
    const ownSaved = vi.fn()
    openWorkPlanEditWindow({ docId: DOC, projectId: 'flowgate', groupId: FLOW, title: '작업계획', external, saved: ownSaved })
    const win = workPlanEditWindowOf(DOC)!
    win.minimized = true
    await documentIoUpload(DOC)
    expect(workPlanEditWindowList()).toHaveLength(1)
    expect(win.raise).toBe(1)
    expect(win.minimized).toBe(false)
    expect(win.request.external).toBe(external)
    expect(win.request.saved).toBe(ownSaved)
    expect(win.request.title).toBe('작업계획')
    expect(win.request.initialMode).toBe('import')
  })

  it('blocked: nothing opens, nothing is saved', async () => {
    await ready(DOC)
    await documentIoUpload(DOC) // no opener registered: run-locked
    openerLock.value = 'read_only'
    registerOpener()
    await documentIoUpload(DOC)
    expect(workPlanEditWindowList()).toHaveLength(0)
    expect(sentSaves()).toBe(0)
  })

  it('a document that is not a work plan keeps the file pick and the save of its text', async () => {
    await ready(TR)
    await documentIoUpload(TR, { pick: async () => new File(['# 새 본문\n'], 'x.md', { type: 'text/markdown' }), read: async () => '# 새 본문\n' })
    expect(cards.standaloneCalls.map((call) => [call.docId, call.content])).toEqual([[TR, '# 새 본문\n']])
    expect(stored.get(TR)).toBe('# 새 본문\n')
    expect(workPlanEditWindowList()).toHaveLength(0)
  })
})

describe('the work plan upload button: off with the plan window’s reasons', () => {
  it('locked: the opener reads only / run-locked, or no opener; READY not editable; GONE', async () => {
    await ready(DOC)
    expect(documentIoButtons(DOC).upload).toEqual({ enabled: false, busy: false, reason: 'locked' })

    registerOpener()
    expect(documentIoButtons(DOC).upload).toEqual({ enabled: true, busy: false, reason: null })
    const reason = computed(() => documentIoButtons(DOC).upload.reason)
    expect(reason.value).toBeNull()
    openerLock.value = 'read_only'
    expect(reason.value).toBe('locked')
    openerLock.value = 'run_locked'
    expect(reason.value).toBe('locked')
    openerLock.value = null
    expect(reason.value).toBeNull()

    docs.records[DOC] = { ...docs.records[DOC], is_editable: false }
    resetDocumentIo()
    await ready(DOC)
    expect(documentIoButtons(DOC).upload.reason).toBe('locked')

    resetDocumentIo()
    docs.access[DOC] = 404
    await ready(DOC)
    expect(documentIoButtons(DOC).upload.reason).toBe('locked')
  })

  it('step_pending: a Step window of the plan holds edits (followed as it changes)', async () => {
    registerOpener()
    await ready(DOC)
    const pending = ref(false)
    setWorkPlanStepEditHandler({ open: () => {}, pending: (docId) => docId === DOC && pending.value })
    const reason = computed(() => documentIoButtons(DOC).upload.reason)
    expect(reason.value).toBeNull()
    pending.value = true
    expect(reason.value).toBe('step_pending')
    expect(documentIoButtons(DOC).upload.enabled).toBe(false)
    pending.value = false
    expect(reason.value).toBeNull()
  })

  it('forbidden first: DENIED, or an upload refused with 403 — over every lock', async () => {
    openerLock.value = 'run_locked'
    registerOpener()
    docs.access[DOC] = 403
    await ready(DOC)
    expect(documentIoButtons(DOC).upload.reason).toBe('forbidden')
  })

  it('the download button keeps its own rules; a document that is not a work plan keeps its upload rules', async () => {
    await ready(DOC)
    await ready(TR)
    expect(documentIoButtons(DOC).download).toEqual({ enabled: true, busy: false, reason: null })
    // no opener, Step windows pending: nothing of the plan's applies to a report
    setWorkPlanStepEditHandler({ open: () => {}, pending: () => true })
    expect(documentIoButtons(TR).upload).toEqual({ enabled: true, busy: false, reason: null })
  })
})
