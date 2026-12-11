/**
 * The document upload in the document coordinator, with stand-in windows registered in the edit state registry: the target
 * (a standalone document is saved to its own id, a document a card holds is not picked), the checks before the file is read
 * (text that is unsaved or saving holds it; the editor turning dirty while the file is picked holds it), the guard and its
 * release on every end, the file text saved as it is, the reflect after every attempted save, the notices, and the Designer
 * being left in the middle of an upload.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { cardContext, cardDocumentReplies, type CardDocumentReplies } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'
import { documentIoBusy, documentIoDesignerExit, documentIoGuarded, documentIoHasUnresolved, registerDocumentEditEntry, resetDocumentEditRegistry, type DocumentEditEntry, type DocumentReflectResult } from '@/features/documentWindow/documentEditRegistry'
import { documentIoButtons, documentIoLeave, documentIoNotices, documentIoUpload, resetDocumentIo } from '@/features/documentWindow/documentIo'

const A = 'flowgate.v02.0068.0007-T'
const B = 'flowgate.v02.0068.0008-TR'
const GROUP = 'flowgate.v02.0068'
const READ = 'GET /api/v1/documents/:doc'
const http = (status: number, data: unknown = { error: { code: ({ 403: 'permission_denied', 404: 'node_not_found', 422: 'not_editable' } as Record<number, string>)[status] ?? 'internal_error', params: {} } }) => ({ isAxiosError: true, response: { status, data } })
const network = () => ({ isAxiosError: true })
const md = (text: string, name = 'upload.md', type = 'text/markdown') => new File([text], name, { type })
const notices = () => documentIoNotices().map((item) => item.key)
/** The stand-in windows' unregister functions (their unmount). */
const registered: (() => void)[] = []
/** Closes every stand-in window (the registry's other state stays). */
function closeWindows() {
  for (const unregister of registered.splice(0)) unregister()
}

interface Win extends DocumentEditEntry {
  shown: string[]
  isDirty: boolean
  isSaving: boolean
  log: string[]
}

function win(shown: string[], reflectResult: DocumentReflectResult = 'ok'): Win {
  const w: Win = {
    shown,
    isDirty: false,
    isSaving: false,
    log: [],
    related: () => w.shown,
    editor: () => 'ready',
    dirty: () => w.isDirty,
    saving: () => w.isSaving,
    onGuard: (docId) => w.log.push(`guard:${docId}`),
    onRelease: (docId) => w.log.push(`release:${docId}`),
    reflect: (docId) => {
      w.log.push(`reflect:${docId}`)
      return Promise.resolve(reflectResult)
    },
  }
  registered.push(registerDocumentEditEntry(w))
  return w
}

const stored = new Map<string, string>()
/** Every text the server was sent, in order, through either document route. */
let written: Array<[string, string | undefined]>
/** What the next save answers with, when it is refused (a rejection of the save as the client sees it). */
let saveFailure: unknown
/** Holds every save until it settles (a save that is still running). */
let saveGate: Deferred<void> | null
let cards: CardDocumentReplies
let clock: FakeClock
const changed: string[] = []
const onChanged = (event: Event) => changed.push(`${(event as CustomEvent<{ doc_id: string }>).detail.doc_id}:${documentIoGuarded(A) ? 'guarded' : 'free'}`)

beforeEach(() => {
  clock = fakeClock()
  registered.length = 0
  resetDocumentEditRegistry()
  resetDocumentIo()
  stored.clear()
  written = []
  saveFailure = null
  saveGate = null
  cards = cardDocumentReplies(
    (docId) => ({ content: stored.get(docId) ?? '' }),
    async (docId, content) => {
      written.push([docId, content])
      if (saveGate) await saveGate.promise
      if (saveFailure) throw saveFailure
      stored.set(docId, content ?? '')
    },
  )
  apiFake.on(READ, (request) => {
    const docId = request.path.split('/').pop() ?? ''
    return apiFake.ok({ doc_id: docId, project_id: 'flowgate', group_id: GROUP, is_editable: true, download_available: true })
  })
  changed.length = 0
  window.addEventListener('fg:document_content_changed', onChanged)
})

afterEach(async () => {
  await restoreConnection(clock)
  window.removeEventListener('fg:document_content_changed', onChanged)
  closeWindows()
  saveGate = null
  saveFailure = null
  for (const docId of [A, B]) {
    if (documentIoHasUnresolved(docId)) {
      await documentIoUpload(docId)
      expect(documentIoHasUnresolved(docId)).toBe(false)
    }
  }
  clock.restore()
  resetDocumentEditRegistry()
  resetDocumentIo()
})

describe('upload: the target and the checks before the file is read', () => {
  it('without card coordinates a standalone document is saved to its own id, never through a card', async () => {
    const a = win([A])
    await documentIoUpload(A, { pick: async () => md('# 독립 문서\n') })
    expect(written).toEqual([[A, '# 독립 문서\n']])
    expect(cards.standaloneCalls).toHaveLength(1)
    expect(cards.standaloneCalls[0]).toMatchObject({ docId: A, expectedRevision: 0, content: '# 독립 문서\n' })
    expect(cards.calls).toHaveLength(0)
    expect(a.log).toEqual([`guard:${A}`, `reflect:${A}`, `release:${A}`])
    expect(notices()).toEqual(['upload_done'])
  })

  it('a document a card holds (edit_path=card) without its coordinates: nothing is picked or saved', async () => {
    cards.editPaths.set(A, 'card')
    const pick = vi.fn()
    await documentIoUpload(A, { pick })
    expect(pick).not.toHaveBeenCalled()
    expect(written).toHaveLength(0)
    expect(cards.standaloneCalls).toHaveLength(0)
    expect(notices()).toEqual(['save.binding_required'])
    expect(documentIoBusy(A)).toBe(false)
  })

  it('saves the file text as it is (only a leading BOM dropped) to the fixed id, reflects, releases, then tells', async () => {
    const a = win([A])
    const b = win([B])
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('﻿---\r\ntitle: 새 문서\r\n---\r\n# 본문\r\n') })
    expect(written).toEqual([[A, '---\r\ntitle: 새 문서\r\n---\r\n# 본문\r\n']])
    expect(a.log).toEqual([`guard:${A}`, `reflect:${A}`, `release:${A}`])
    expect(b.log).toEqual([])
    // The content change is sent once the guard is gone.
    expect(changed).toEqual([`${A}:free`])
    expect(notices()).toEqual(['upload_done'])
    expect(documentIoBusy(A)).toBe(false)
  })

  it('check 1: a window of the document with unsaved or saving text → held, nothing picked', async () => {
    const a = win([A])
    a.isDirty = true
    const pick = vi.fn()
    await documentIoUpload(A, { card: cardContext(A), pick })
    expect(pick).not.toHaveBeenCalled()
    expect(notices()).toEqual(['upload_hold'])
    a.isDirty = false
    a.isSaving = true
    await documentIoUpload(A, { card: cardContext(A), pick })
    expect(pick).not.toHaveBeenCalled()
    expect(written).toHaveLength(0)
  })

  it('check 1 looks at the document only: unsaved text of another document does not hold it', async () => {
    const b = win([B])
    b.isDirty = true
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    expect(written).toEqual([[A, '# a']])
  })

  it('a second press while the upload runs is ignored (same document); another document runs on its own', async () => {
    const pick = deferred<File | null>()
    const first = documentIoUpload(A, { card: cardContext(A), pick: () => pick.promise })
    const again = vi.fn()
    await documentIoUpload(A, { card: cardContext(A), pick: again })
    expect(again).not.toHaveBeenCalled()
    await documentIoUpload(B, { card: cardContext(B), pick: async () => md('# b') })
    expect(written).toEqual([[B, '# b']])
    pick.resolve(md('# a'))
    await first
    expect(written).toEqual([[B, '# b'], [A, '# a']])
  })

  it('pick cancelled → nothing changes, no notice, released', async () => {
    const a = win([A])
    await documentIoUpload(A, { card: cardContext(A), pick: async () => null })
    expect(written).toHaveLength(0)
    expect(notices()).toEqual([])
    expect(a.log).toEqual([])
    expect(documentIoBusy(A)).toBe(false)
  })

  it('a file that is not Markdown / text → told, no guard', async () => {
    const a = win([A])
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('%PDF', 'x.pdf', 'application/pdf') })
    expect(notices()).toEqual(['upload_type'])
    expect(a.log).toEqual([])
    expect(written).toHaveLength(0)
  })

  it('check 2: the editor turned dirty while the file was picked → held, the draft stays, no guard', async () => {
    const a = win([A])
    const pick = deferred<File | null>()
    const run = documentIoUpload(A, { card: cardContext(A), pick: () => pick.promise })
    a.isDirty = true
    pick.resolve(md('# a'))
    await run
    expect(notices()).toEqual(['upload_hold'])
    expect(a.log).toEqual([])
    expect(written).toHaveLength(0)
    expect(documentIoBusy(A)).toBe(false)
  })

  it('the guard starts with check 2, before the file is read', async () => {
    const a = win([A])
    const read = deferred<string>()
    const run = documentIoUpload(A, { card: cardContext(A), pick: async () => md('x'), read: () => read.promise })
    await waitUntil(() => expect(a.log).toEqual([`guard:${A}`]))
    expect(documentIoGuarded(A)).toBe(true)
    read.resolve('# a')
    await run
    expect(documentIoGuarded(A)).toBe(false)
  })

  it('reading fails → told, released, nothing saved or reflected', async () => {
    const a = win([A])
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('x'), read: () => Promise.reject(new Error('io')) })
    expect(notices()).toEqual(['upload_read_failed'])
    expect(a.log).toEqual([`guard:${A}`, `release:${A}`])
    expect(written).toHaveLength(0)
  })

  it('an empty file (BOM and blanks only) → not saved, released', async () => {
    const a = win([A])
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('﻿  \r\n\t\n') })
    expect(notices()).toEqual(['upload_empty'])
    expect(a.log).toEqual([`guard:${A}`, `release:${A}`])
    expect(written).toHaveLength(0)
  })

  it('check 3: a save started before the guard is still running → not saved, released', async () => {
    const a = win([A])
    const read = deferred<string>()
    const run = documentIoUpload(A, { card: cardContext(A), pick: async () => md('x'), read: () => read.promise })
    await waitUntil(() => expect(documentIoGuarded(A)).toBe(true))
    a.isSaving = true
    read.resolve('# a')
    await run
    expect(notices()).toEqual(['upload_hold'])
    expect(written).toHaveLength(0)
    expect(a.log).toEqual([`guard:${A}`, `release:${A}`])
  })
})

describe('upload: the refused save, the guard and the notices', () => {
  it.each([
    [http(403), 'save.forbidden'],
    [http(404), 'save.gone'],
    [http(409, { error: { code: 'GROUP_AI_RUN_LOCKED', params: {} } }), 'save.busy'],
    [http(409, { detail: 'file_exists_unrecorded' }), 'save.file_exists_unrecorded'],
    [http(422), 'save.locked'],
    [network(), 'save.uncertain'],
    [http(500), 'save.uncertain'],
  ])('a refused save still reflects (the server may have stored it), releases and tells: %#', async (error, key) => {
    const a = win([A])
    saveFailure = error
    await expect(documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })).resolves.toBeUndefined()
    expect(a.log).toEqual([`guard:${A}`, `reflect:${A}`, `release:${A}`])
    expect(notices()).toEqual([key])
    expect(documentIoHasUnresolved(A)).toBe(key === 'save.uncertain')
    expect(changed).toEqual([])
    expect(documentIoBusy(A)).toBe(false)
  })

  it('a window closed while the guard holds is not waited for (released all the same)', async () => {
    const a = win([A])
    a.reflect = () => {
      a.log.push('reflect')
      return new Promise(() => {})
    }
    const run = documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    await waitUntil(() => expect(a.log).toContain('reflect'))
    expect(documentIoGuarded(A)).toBe(true)
    closeWindows()
    await run
    expect(documentIoGuarded(A)).toBe(false)
    expect(notices()).toEqual(['upload_done'])
  })

  it('a window that never answers holds the guard REFLECT_TIMEOUT_MS at most', async () => {
    const a = win([A])
    a.reflect = () => new Promise(() => {})
    const run = documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a'), read: async () => '# a' })
    await waitUntil(() => expect(documentIoGuarded(A)).toBe(true))
    await clock.advance(9999)
    expect(documentIoGuarded(A)).toBe(true)
    await clock.advance(1)
    await run
    expect(documentIoGuarded(A)).toBe(false)
    expect(notices()).toEqual(['upload_done'])
  })

  it('the default reader reads the picked file as UTF-8 text', async () => {
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('﻿# 한글 본문\n') })
    expect(written).toEqual([[A, '# 한글 본문\n']])
  })
})

describe('leaving the Designer during an upload', () => {
  it('U1: reading → leave → upload the same document again → the old read ends late: no save, no notice; the new one holds', async () => {
    const oldRead = deferred<string>()
    const old = documentIoUpload(A, { card: cardContext(A), pick: async () => md('old'), read: () => oldRead.promise })
    await waitUntil(() => expect(documentIoGuarded(A)).toBe(true))
    documentIoLeave()
    expect(documentIoGuarded(A)).toBe(false)
    const newRead = deferred<string>()
    const fresh = documentIoUpload(A, { card: cardContext(A), pick: async () => md('new'), read: () => newRead.promise })
    await waitUntil(() => expect(documentIoGuarded(A)).toBe(true))
    oldRead.resolve('# old')
    await old
    expect(written).toHaveLength(0)
    expect(documentIoGuarded(A)).toBe(true)
    expect(documentIoBusy(A)).toBe(true)
    newRead.resolve('# new')
    await fresh
    expect(written).toEqual([[A, '# new']])
    expect(notices()).toEqual(['upload_done'])
  })
  it('U2: the save was sent → leave → the document stays guarded in the new Designer until it answers; then a change signal, no notice', async () => {
    saveGate = deferred<void>()
    const old = documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    await waitUntil(() => expect(written).toHaveLength(1))
    documentIoLeave()
    const a = win([A])
    expect(documentIoGuarded(A)).toBe(true)
    expect(documentIoButtons(A).upload).toMatchObject({ enabled: false, reason: 'uploading' })
    const pick = vi.fn()
    await documentIoUpload(A, { card: cardContext(A), pick })
    expect(pick).not.toHaveBeenCalled()
    saveGate.resolve()
    await old
    expect(documentIoGuarded(A)).toBe(false)
    expect(changed).toEqual([`${A}:free`])
    expect(notices()).toEqual([])
    expect(a.log).toEqual([`release:${A}`])
    saveGate = null
    await documentIoUpload(A, { card: cardContext(A), pick: async () => md('# again') })
    expect(written.at(-1)).toEqual([A, '# again'])
  })
  it('U2: a previous save that failed without an answer also signals the change; a refused one does not', async () => {
    for (const [error, signals] of [[network(), true], [http(403), false]] as const) {
      changed.length = 0
      const before = written.length
      saveGate = deferred<void>()
      const old = documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
      await waitUntil(() => expect(written).toHaveLength(before + 1))
      documentIoDesignerExit()
      saveGate.reject(error)
      await old
      expect(changed.length > 0).toBe(signals)
      expect(documentIoGuarded(A)).toBe(false)
      expect(notices()).toEqual([])
      if (documentIoHasUnresolved(A)) {
        saveGate = null
        await restoreConnection(clock)
        await documentIoUpload(A)
        expect(documentIoHasUnresolved(A)).toBe(false)
        resetDocumentIo()
      }
    }
    saveGate = null
    expect(notices()).toEqual([])
  })
  it('U3: the file is picked after the Designer was left → nothing happens', async () => {
    const pick = deferred<File | null>()
    const run = documentIoUpload(A, { card: cardContext(A), pick: () => pick.promise })
    documentIoLeave()
    pick.resolve(md('# a'))
    await run
    expect(written).toHaveLength(0)
    expect(notices()).toEqual([])
    expect(documentIoBusy(A)).toBe(false)
  })
  it('U4: leaving while the windows reflect → no change signal, no notice', async () => {
    const a = win([A])
    a.reflect = () => {
      a.log.push('reflect')
      return new Promise(() => {})
    }
    const run = documentIoUpload(A, { card: cardContext(A), pick: async () => md('# a') })
    await waitUntil(() => expect(a.log).toContain('reflect'))
    documentIoLeave()
    await run
    expect(changed).toEqual([])
    expect(notices()).toEqual([])
    expect(documentIoGuarded(A)).toBe(false)
  })
})
