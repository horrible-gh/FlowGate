/**
 * The document download and the buttons' document state in the document coordinator: the server's file saved under the
 * server's name (or the fixed id), the refusals and their notices and states, a download that is answered after the Designer
 * was left, the read of the document (loading, denied, error, ready, refreshed, forgotten), and a refused read or save that a
 * newer answer must not clear.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { cardContext, cardDocumentReplies } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { deferred } from '@testkit/time/deferred'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import {
  documentIoGuarded,
  registerDocumentEditEntry,
  resetDocumentEditRegistry,
  type DocumentEditEntry,
  type DocumentReflectResult,
} from '@/features/documentWindow/documentEditRegistry'
import {
  documentIoButtons,
  documentIoDownload,
  documentIoDraw,
  documentIoInfo,
  documentIoLeave,
  documentIoNotices,
  documentIoRefresh,
  documentIoUpload,
  resetDocumentIo,
} from '@/features/documentWindow/documentIo'

const A = 'flowgate.v02.0068.0007-T'
const GROUP = 'flowgate.v02.0068'
const READ = 'GET /api/v1/documents/:doc'
const DOWNLOAD = 'GET /api/v1/document/:doc/download'
const CONNECTION = 'GET /auth/connection-check'

const http = (status: number, data: unknown = { error: { code: status === 403 ? 'permission_denied' : 'node_not_found', params: {} } }) => ({ isAxiosError: true, response: { status, data } })
const md = (text: string) => new File([text], 'upload.md', { type: 'text/markdown' })
const info = (isEditable = true, downloadAvailable = true) => ({
  doc_id: A,
  project_id: 'flowgate',
  group_id: GROUP,
  is_editable: isEditable,
  download_available: downloadAvailable,
})

const notices = () => documentIoNotices().map((item) => item.key)

/** The stand-in windows' unregister functions (their unmount). */
const registered: (() => void)[] = []

interface Win extends DocumentEditEntry {
  isDirty: boolean
  log: string[]
}

function win(): Win {
  const w: Win = {
    isDirty: false,
    log: [],
    related: () => [A],
    editor: () => 'ready',
    dirty: () => w.isDirty,
    saving: () => false,
    onGuard: (docId) => w.log.push(`guard:${docId}`),
    onRelease: (docId) => w.log.push(`release:${docId}`),
    reflect: (docId): Promise<DocumentReflectResult> => {
      w.log.push(`reflect:${docId}`)
      return Promise.resolve('ok')
    },
  }
  registered.push(registerDocumentEditEntry(w))
  return w
}

const stored = new Map<string, string>()
let written: Array<[string, string | undefined]>
/** What the next save is refused with (a rejection as the client sees it), or null. */
let saveFailure: unknown
let clock: FakeClock
let read: RouteHandle

beforeEach(() => {
  clock = fakeClock()
  registered.length = 0
  resetDocumentEditRegistry()
  resetDocumentIo()
  stored.clear()
  written = []
  saveFailure = null
  cardDocumentReplies(
    (docId) => ({ content: stored.get(docId) ?? '' }),
    async (docId, content) => {
      written.push([docId, content])
      if (saveFailure) throw saveFailure
      stored.set(docId, content ?? '')
    },
  )
  read = apiFake.on(READ, apiFake.ok(info()))
  apiFake.on(CONNECTION, networkError())
})

afterEach(async () => {
  await restoreConnection(clock)
  clock.restore()
  registered.length = 0
  resetDocumentEditRegistry()
  resetDocumentIo()
})

/** Runs a download (or a read that retries on a lost connection) while the fake clock moves on. */
async function through(work: Promise<unknown>): Promise<void> {
  let done = false
  void work.then(() => { done = true }, () => { done = true })
  for (let elapsed = 0; !done && elapsed < 60_000; elapsed += 1_000) {
    await settle()
    await clock.advance(1_000)
  }
  if (!done) throw new Error('download did not settle within sixty seconds of fake time')
  await work
}

describe('download: the server’s file', () => {
  it('saves the server file under the server’s name, for the fixed id', async () => {
    apiFake.on(DOWNLOAD, apiFake.ok('---\ntitle: x\n---\n# 저장본\n', 200, { 'content-disposition': 'attachment; filename="0007-T_document.md"' }))
    const save = vi.fn()
    await documentIoDownload(A, { save })
    expect(save).toHaveBeenCalledTimes(1)
    expect(save.mock.calls[0][1]).toBe('0007-T_document.md')
    expect(notices()).toEqual([])
  })

  it('no file name in the answer → {doc_id}.md', async () => {
    apiFake.on(DOWNLOAD, apiFake.ok('x'))
    const save = vi.fn()
    await documentIoDownload(A, { save })
    expect(save.mock.calls[0][1]).toBe(`${A}.md`)
  })

  it('a window of the document with unsaved text: the download goes on and tells the text is not in it', async () => {
    const a = win()
    a.isDirty = true
    apiFake.on(DOWNLOAD, apiFake.ok('x'))
    const save = vi.fn()
    await documentIoDownload(A, { save })
    expect(save).toHaveBeenCalled()
    expect(notices()).toEqual(['download_unsaved_excluded'])
  })

  it('works while an upload guards the document (the server file only)', async () => {
    const readText = deferred<string>()
    const run = documentIoUpload(A, { card: cardContext(A), pick: async () => md('x'), read: () => readText.promise })
    await waitUntil(() => expect(documentIoGuarded(A)).toBe(true))
    apiFake.on(DOWNLOAD, apiFake.ok('x'))
    const save = vi.fn()
    await documentIoDownload(A, { save })
    expect(save).toHaveBeenCalled()
    readText.resolve('# a')
    await run
  })

  it.each([
    ['ok', 'no_file'],
    ['404', 'gone'],
    ['403', 'forbidden'],
    ['network', 'network'],
    ['500', 'download_failed'],
  ])('D1: 404 → the document read %s → %s; the promise resolves and the button is usable again', async (answer, key) => {
    apiFake.on(DOWNLOAD, httpError(404))
    read = apiFake.on(READ, answer === 'ok' ? apiFake.ok(info()) : answer === 'network' ? networkError() : httpError(Number(answer)))
    const run = documentIoDownload(A, { save: vi.fn() })
    await through(run)
    await expect(run).resolves.toBeUndefined()
    expect(notices()).toEqual([`download.${key}`])
    expect(documentIoButtons(A).download.busy).toBe(false)
  })

  it.each([
    [httpError(403), 'forbidden', 'DENIED'],
    [httpError(422), 'invalid_id', null],
    [networkError(), 'network', null],
    [httpError(500), 'download_failed', null],
  ])('the download’s own refusal → its notice and state: %#', async (error, key, state) => {
    const hold = apiFake.hold()
    apiFake.on(READ, hold.reply)
    apiFake.on(DOWNLOAD, error)
    const run = documentIoDownload(A, { save: vi.fn() })
    await through(run)
    expect(notices()).toEqual([`download.${key}`])
    if (state) expect(documentIoInfo(A).state).toBe(state)
    hold.release(apiFake.ok(info()))
    await settle()
  })

  it('the browser save fails → download_failed', async () => {
    apiFake.on(DOWNLOAD, apiFake.ok('x'))
    await documentIoDownload(A, {
      save: () => {
        throw new Error('blocked')
      },
    })
    expect(notices()).toEqual(['download.download_failed'])
  })

  it('answered after the Designer was left → no file, no notice', async () => {
    const answer = deferred<Reply>()
    apiFake.on(DOWNLOAD, { kind: 'hold', gate: answer })
    const save = vi.fn()
    const run = documentIoDownload(A, { save })
    documentIoLeave()
    answer.resolve(apiFake.ok('x'))
    await run
    expect(save).not.toHaveBeenCalled()
    expect(notices()).toEqual([])
  })

  it('a second press while it runs is ignored', async () => {
    const answer = deferred<Reply>()
    const download = apiFake.on(DOWNLOAD, { kind: 'hold', gate: answer })
    const run = documentIoDownload(A, { save: vi.fn() })
    expect(documentIoButtons(A).download).toMatchObject({ busy: true, enabled: false, reason: 'downloading' })
    await documentIoDownload(A, { save: vi.fn() })
    await waitUntil(() => expect(download.requests).toHaveLength(1))
    await settle()
    expect(download.requests).toHaveLength(1)
    answer.resolve(apiFake.ok('x'))
    await run
  })
})

describe('the buttons’ document state', () => {
  it('LOADING until the read answers (both usable), then READY', async () => {
    const answer = deferred<Reply>()
    apiFake.on(READ, { kind: 'hold', gate: answer })
    documentIoDraw(A)
    expect(documentIoInfo(A).state).toBe('LOADING')
    expect(documentIoButtons(A)).toMatchObject({ upload: { enabled: true }, download: { enabled: true } })
    answer.resolve(apiFake.ok(info(false, false)))
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    expect(documentIoButtons(A)).toMatchObject({ upload: { enabled: false, reason: 'locked' }, download: { enabled: false, reason: 'no_file' } })
  })

  it('B1: read 403 → DENIED, both disabled; drawn again (re-selection) → read again', async () => {
    read = apiFake.on(READ, httpError(403), apiFake.ok(info()))
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('DENIED'))
    expect(documentIoButtons(A)).toMatchObject({ upload: { reason: 'forbidden' }, download: { reason: 'forbidden' } })
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    expect(read.requests).toHaveLength(2)
  })

  it('B2: read fails without an answer → ERROR, both usable; the press’s answer updates the state', async () => {
    apiFake.on(READ, networkError())
    documentIoDraw(A)
    await through(waitUntil(() => expect(documentIoInfo(A).state).toBe('ERROR')))
    expect(documentIoButtons(A)).toMatchObject({ upload: { enabled: true }, download: { enabled: true } })
    apiFake.on(DOWNLOAD, httpError(403))
    apiFake.on(CONNECTION, apiFake.ok({ ok: true }))
    await through(documentIoDownload(A, { save: vi.fn() }))
    expect(documentIoInfo(A).state).toBe('DENIED')
  })

  it('B3: upload save 403 → only the upload is disabled (no permission), the download stays', async () => {
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    saveFailure = http(403)
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    expect(documentIoButtons(A)).toMatchObject({ upload: { enabled: false, reason: 'forbidden' }, download: { enabled: true } })
  })

  it('upload save 404 → GONE', async () => {
    saveFailure = http(404)
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    expect(documentIoInfo(A).state).toBe('GONE')
  })

  it('READY is reused when drawn again; concurrent refreshes share one read and a later refresh reads again', async () => {
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    documentIoDraw(A)
    expect(read.requests).toHaveLength(1)
    const slow = deferred<Reply>()
    const fast = deferred<Reply>()
    const refresh = apiFake.on(READ, { kind: 'hold', gate: slow }, { kind: 'hold', gate: fast })
    documentIoRefresh(A)
    documentIoRefresh(A)
    try {
      // The real getRequest shares identical in-flight GETs; only a later refresh makes another request.
      await waitUntil(() => expect(refresh.requests).toHaveLength(1))
      await settle()
      expect(refresh.requests).toHaveLength(1)
      slow.resolve(apiFake.ok(info(false)))
      await waitUntil(() => expect(documentIoInfo(A).record?.isEditable).toBe(false))
      documentIoRefresh(A)
      await waitUntil(() => expect(refresh.requests).toHaveLength(2))
      fast.resolve(apiFake.ok(info(true)))
      await waitUntil(() => expect(documentIoInfo(A).record?.isEditable).toBe(true))
    } finally {
      slow.resolve(apiFake.ok(info(false)))
      fast.resolve(apiFake.ok(info(true)))
      await settle()
    }
  })

  it('a content change of a known document reads it again (and clears an upload refusal)', async () => {
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    saveFailure = http(403)
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    expect(documentIoInfo(A).uploadDenied).toBe(true)
    window.dispatchEvent(new CustomEvent('fg:document_content_changed', { detail: { doc_id: A } }))
    await waitUntil(() => expect(documentIoInfo(A).uploadDenied).toBe(false))
  })

  it('leaving the Designer forgets the state (read again next time)', async () => {
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    documentIoLeave()
    expect(documentIoInfo(A).state).toBe('LOADING')
    documentIoDraw(A)
    await waitUntil(() => expect(read.requests).toHaveLength(2))
  })
})

describe('a newer answer supersedes a pending read; a download 200 refreshes', () => {
  it.each([
    ['upload', 403],
    ['upload', 404],
    ['download', 403],
    ['download', 404],
  ] as const)('%s %i cannot be cleared by an older successful read; an explicit recheck can recover', async (operation, status) => {
    const old = deferred<Reply>()
    // The first read hangs; the real transport shares a download's 404 check with it. After a write, it does not share.
    const replies: Reply[] = [{ kind: 'hold', gate: old }]
    replies.push(apiFake.ok(info(true)))
    const reads = apiFake.on(READ, ...replies)
    documentIoDraw(A)
    await waitUntil(() => expect(reads.requests).toHaveLength(1))
    if (operation === 'upload') {
      saveFailure = http(status)
      await documentIoUpload(A, { card: cardContext(A), pick: async () => md('NEW') })
    } else {
      apiFake.on(DOWNLOAD, httpError(status))
      const download = documentIoDownload(A)
      if (status === 404) {
        await settle(5)
        old.resolve(httpError(404))
      }
      await download
    }
    const refused = { ...documentIoInfo(A) }
    old.resolve(apiFake.ok(info(true)))
    await settle()
    expect(documentIoButtons(A).upload.enabled).toBe(false)
    if (status === 404) expect(refused.state).toBe('GONE')
    else if (operation === 'upload') expect(refused.uploadDenied).toBe(true)
    else expect(refused.state).toBe('DENIED')
    expect(documentIoInfo(A)).toEqual(refused)
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    expect(reads.requests).toHaveLength(replies.length)
    expect(documentIoButtons(A).upload.enabled).toBe(true)
  })

  it('download 200 refreshes the fixed document and clears a cached upload refusal', async () => {
    documentIoDraw(A)
    await waitUntil(() => expect(documentIoInfo(A).state).toBe('READY'))
    saveFailure = http(403)
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('NEW') })
    expect(documentIoInfo(A).uploadDenied).toBe(true)
    saveFailure = null
    const refresh = apiFake.on(READ, apiFake.ok(info(false, false)))
    apiFake.on(DOWNLOAD, apiFake.ok('CANONICAL'))
    const save = vi.fn()
    await documentIoDownload(A, { save })
    await waitUntil(() => expect(refresh.requests).toHaveLength(1))
    expect(refresh.requests[0].path).toBe(`/api/v1/documents/${A}`)
    await waitUntil(() =>
      expect(documentIoInfo(A)).toMatchObject({ state: 'READY', uploadDenied: false, record: { isEditable: false, downloadAvailable: false } }),
    )
    expect(save).toHaveBeenCalledTimes(1)
  })
})
