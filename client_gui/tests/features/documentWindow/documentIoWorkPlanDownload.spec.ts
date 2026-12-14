/**
 * The document download of a work plan in the document coordinator: the stored plan body as `<docId>.json` (the body only,
 * the way the plan window exports it), never the Markdown download; a failure saves no file and says why; unsaved edits of
 * the plan's windows are left out of the file and told. A document that is not a work plan keeps the Markdown download, and
 * a work plan is told by its read type when it is read, else by its id.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { workPlanDocuments, type WorkPlanDocuments } from '@testkit/seed/features/documentWindow/workPlanDocuments'
import { DOC, FLOW, hiddenPlanBody, readAnswer } from '@testkit/seed/features/workPlanWindow/workPlanFixtures'
import { deferred } from '@testkit/time/deferred'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { resetDocumentEditRegistry } from '@/features/documentWindow/documentEditRegistry'
import {
  documentIoButtons,
  documentIoDownload,
  documentIoDraw,
  documentIoInfo,
  documentIoIsWorkPlan,
  documentIoLeave,
  documentIoNotices,
  documentIoReadFile,
  resetDocumentIo,
} from '@/features/documentWindow/documentIo'
import { bodyOf, draftOf, editBodyOf } from '@/features/workPlanWindow/workPlanEditModel'
import {
  closeAllWorkPlanEditWindows,
  openWorkPlanEditWindow,
  setWorkPlanEditOpener,
  setWorkPlanEditWindowDirty,
  setWorkPlanStepEditHandler,
  workPlanEditWindowOf,
} from '@/features/workPlanWindow/workPlanEditWindows'
import { workPlanBodyJsonText, workPlanJsonText } from '@/features/workPlanWindow/workPlanJson'

const TR = `${FLOW}.0007-TR`

let docs: WorkPlanDocuments
let clock: FakeClock

const notices = () => documentIoNotices().map((item) => item.key)

/** A capture of the browser save: the files it was handed. */
function saver() {
  const files: Array<{ blob: Blob; name: string }> = []
  return { files, save: (blob: Blob, name: string) => void files.push({ blob, name }) }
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
  clock = fakeClock()
  docs = workPlanDocuments()
  docs.records[DOC] = { doc_id: DOC, type_code: 'WP', project_id: 'flowgate', group_id: FLOW, is_editable: true }
  docs.records[TR] = { doc_id: TR, type_code: 'TR', project_id: 'flowgate', group_id: FLOW, is_editable: true }
})

afterEach(async () => {
  await settle()
  docs.releaseHeldReads()
  await settle()
  await restoreConnection(clock)
  resetAll()
})

describe('a work plan is told by its read type, else by its id', () => {
  it('READY: the read type decides (WP, wp with spaces → WP; TR → not), whatever the id says', async () => {
    await ready(DOC)
    await ready(TR)
    expect(documentIoInfo(DOC).state).toBe('READY')
    expect(documentIoIsWorkPlan(DOC)).toBe(true)
    expect(documentIoIsWorkPlan(TR)).toBe(false)

    const odd = `${FLOW}.0009-WP`
    docs.records[odd] = { doc_id: odd, type_code: 'TR' }
    const spaced = `${FLOW}.0010-X`
    docs.records[spaced] = { doc_id: spaced, type_code: ' wp ' }
    await ready(odd)
    await ready(spaced)
    expect(documentIoIsWorkPlan(odd)).toBe(false)
    expect(documentIoIsWorkPlan(spaced)).toBe(true)
  })

  it('LOADING / ERROR / DENIED / GONE: the id `…-WP` (any case) decides', async () => {
    docs.access[DOC] = 'hold'
    docs.access[TR] = 'hold'
    documentIoDraw(DOC)
    documentIoDraw(TR)
    expect(documentIoInfo(DOC).state).toBe('LOADING')
    expect(documentIoIsWorkPlan(DOC)).toBe(true)
    expect(documentIoIsWorkPlan(`${FLOW}.0006-wp`)).toBe(true)
    expect(documentIoIsWorkPlan(TR)).toBe(false)

    await settle()
    docs.releaseHeldReads()
    await settle()
    for (const status of [500, 403, 404]) {
      resetDocumentIo()
      docs.access[DOC] = status
      await ready(DOC)
      expect(documentIoInfo(DOC).state).toBe(status === 403 ? 'DENIED' : status === 404 ? 'GONE' : 'ERROR')
      expect(documentIoIsWorkPlan(DOC)).toBe(true)
    }
  })
})

describe('download of a work plan: the stored plan body as <docId>.json', () => {
  it('writes the read view’s body only, never the Markdown download', async () => {
    const view = readAnswer({ body: hiddenPlanBody(), stored_path: 'documents/x/0006-WP_document.md', updated_by: 'u1' })
    docs.plan.reply = () => apiFake.ok(view)
    await ready(DOC)
    const { files, save } = saver()
    await documentIoDownload(DOC, { save })

    expect(docs.planRoute.requests).toHaveLength(1)
    expect(docs.downloadRoute.requests).toHaveLength(0)
    expect(files).toHaveLength(1)
    expect(files[0].name).toBe(`${DOC}.json`)
    expect(files[0].blob.type).toBe('application/json;charset=utf-8')
    const text = await documentIoReadFile(files[0].blob)
    // compared with the read view's body (what the server read and checked), not the stored bytes
    expect(text).toBe(`${JSON.stringify(view.body, null, 2)}\n`)
    const out = JSON.parse(text)
    for (const key of ['wp_version', 'binding', 'counted_types', 'quantities', 'provider_candidates', 'defaults', 'steps']) {
      expect(out, key).toHaveProperty(key)
    }
    for (const key of ['ok', 'doc_id', 'doc_type', 'title', 'status', 'editable', 'revision_no', 'stored_path', 'updated_by', 'registered_providers', 'body']) {
      expect(out, key).not.toHaveProperty(key)
    }
    expect(out.x_origin_note).toEqual({ kept: true })
    // the pre-instruction attachment stays a reference, as in the body (no file content put in, none dropped)
    const refs = (body: { steps: Array<Record<string, unknown>> }) => body.steps.map((s) => s.pre_instruction_attachment ?? null)
    expect(refs(out)).toEqual(refs(view.body as { steps: Array<Record<string, unknown>> }))
    expect(refs(out).filter(Boolean)).toEqual([{ doc_id: DOC, filename: 'r_1.txt', original_filename: 'brief.txt', content_sha256: 'a'.repeat(64) }])
    expect(notices()).toEqual([])
  })

  it('the same text as the plan window’s export of that body (one format)', () => {
    const draft = draftOf(editBodyOf(hiddenPlanBody()))
    expect(workPlanJsonText(draft)).toBe(workPlanBodyJsonText(bodyOf(draft)))
    expect(workPlanBodyJsonText({ a: [1] })).toBe('{\n  "a": [\n    1\n  ]\n}\n')
  })

  it('a lost connection: the read is re-sent with a short backoff, then the network notice, no file', async () => {
    await ready(DOC)
    // the connection probe fails too, so the lost connection stays lost
    apiFake.on('GET /auth/connection-check', networkError())
    docs.plan.reply = () => networkError()
    const { files, save } = saver()
    const done = documentIoDownload(DOC, { save })
    await clock.advance(30_000)
    await done
    expect(files).toHaveLength(0)
    expect(notices()).toEqual(['download.network'])
    expect(documentIoButtons(DOC).download.busy).toBe(false)
  })

  it('pressed before the document is read (LOADING) it is still the plan’s .json', async () => {
    docs.access[DOC] = 'hold'
    documentIoDraw(DOC)
    const { files, save } = saver()
    await documentIoDownload(DOC, { save })
    expect(docs.downloadRoute.requests).toHaveLength(0)
    expect(files.map((file) => file.name)).toEqual([`${DOC}.json`])
  })

  it.each([
    ['409 wp_unreadable', httpError(409, { code: 'wp_unreadable', raw: '{broken', revision_no: 3 }), 'download.download_failed', 'READY'],
    ['422', httpError(422, { detail: 'not a work plan' }), 'download.download_failed', 'READY'],
    ['403', httpError(403), 'download.forbidden', 'DENIED'],
    ['404', httpError(404), 'download.gone', 'GONE'],
    ['500', httpError(500), 'download.download_failed', 'READY'],
  ] as Array<[string, Reply, string, string]>)('%s: no file, no Markdown fallback, the existing notice', async (_name, failure, key, state) => {
    await ready(DOC)
    docs.plan.reply = () => failure
    const { files, save } = saver()
    await expect(documentIoDownload(DOC, { save })).resolves.toBeUndefined()
    expect(files).toHaveLength(0)
    expect(docs.downloadRoute.requests).toHaveLength(0)
    expect(notices()).toEqual([key])
    expect(documentIoInfo(DOC).state).toBe(state)
    expect(documentIoButtons(DOC).download.busy).toBe(false)
  })

  it.each([
    ['an array', []],
    ['null', null],
    ['text', '{"wp_version": 2}'],
  ])('a body that is %s: no file, download_failed', async (_name, body) => {
    docs.plan.reply = () => apiFake.ok(readAnswer({ body }))
    const { files, save } = saver()
    await documentIoDownload(DOC, { save })
    expect(files).toHaveLength(0)
    expect(notices()).toEqual(['download.download_failed'])
  })

  it('a browser save that throws: download_failed, never a rejection', async () => {
    await expect(
      documentIoDownload(DOC, {
        save: () => {
          throw new Error('blocked')
        },
      }),
    ).resolves.toBeUndefined()
    expect(notices()).toEqual(['download.download_failed'])
  })

  it('one at a time; an answer after the Designer was left saves and tells nothing', async () => {
    const answer = deferred<Reply>()
    docs.plan.reply = () => ({ kind: 'hold', gate: answer })
    const { files, save } = saver()
    const first = documentIoDownload(DOC, { save })
    expect(documentIoButtons(DOC).download).toMatchObject({ busy: true, reason: 'downloading' })
    await documentIoDownload(DOC, { save })
    await waitUntil(() => expect(docs.planRoute.requests).toHaveLength(1))
    await settle()
    expect(docs.planRoute.requests).toHaveLength(1)
    documentIoLeave()
    answer.resolve(apiFake.ok(readAnswer({ body: hiddenPlanBody() })))
    await first
    expect(files).toHaveLength(0)
    expect(notices()).toEqual([])
  })

  it('unsaved edits of the plan window (or its Step windows) are not in the file and are told once; a clean window tells nothing', async () => {
    openWorkPlanEditWindow({ docId: DOC, projectId: 'flowgate' })
    const { files, save } = saver()
    await documentIoDownload(DOC, { save })
    expect(files).toHaveLength(1)
    expect(notices()).toEqual([])

    setWorkPlanEditWindowDirty(DOC, true)
    expect(workPlanEditWindowOf(DOC)?.dirty).toBe(true)
    await documentIoDownload(DOC, { save })
    expect(files).toHaveLength(2)
    expect(await documentIoReadFile(files[1].blob)).toBe(workPlanBodyJsonText(hiddenPlanBody()))
    expect(notices()).toEqual(['download_unsaved_excluded'])

    setWorkPlanEditWindowDirty(DOC, false)
    setWorkPlanStepEditHandler({ open: () => {}, pending: (docId) => docId === DOC })
    await documentIoDownload(DOC, { save })
    expect(notices()).toEqual(['download_unsaved_excluded', 'download_unsaved_excluded'])
  })

  it('a document that is not a work plan keeps the Markdown download', async () => {
    await ready(TR)
    const { files, save } = saver()
    await documentIoDownload(TR, { save })
    expect(docs.downloadRoute.requests).toHaveLength(1)
    expect(docs.planRoute.requests).toHaveLength(0)
    expect(files.map((file) => file.name)).toEqual([`${TR}.md`])
  })
})
