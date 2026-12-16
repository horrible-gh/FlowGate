/**
 * Upload in the real Designer Shell's File Explorer: the picked files are checked against the folder now, every upload asks
 * for the overwrite confirmation (the server overwrites a same-named file without asking, and the tree read is no full
 * list of what is there), one multipart batch is sent with the Flow's group_id, and the window's states while it runs.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import {
  fileTreeReads, flush, serveShell, SHELL_FILE_NODES, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { folderRow, openFileExplorer } from '@testkit/seed/features/designer/contextMenu/attach/fileExplorerMount'
import {
  choose, confirmOverwrite, dialog, pick, q, submitButton,
} from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
  server.slotsWritable = true
})

const UPLOAD_ROUTE = 'POST /api/v1/projects/:project/files/upload'
const uploads = () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === '/api/v1/projects/p/files/upload')
const uploadedFile = () => (uploads().at(-1)!.body as Record<string, unknown>)['files[]'] as File
const result = (names: string[]): Reply => apiFake.ok({ uploaded: names.map((name) => ({ path: `src/${name}`, size: 1 })), skipped: [] })

async function openUpload() {
  const w = await openFileExplorer()
  rightClick(folderRow(w))
  await flush()
  await choose('folder.upload')
  return w
}

describe('File Explorer upload in the Shell', () => {
  it('picked files are checked against the folder now, overwrite needs a confirmation, one batch is sent and the skipped files are shown', async () => {
    apiFake.on(UPLOAD_ROUTE, apiFake.ok({ uploaded: [{ path: 'src/app.ts', size: 1 }], skipped: [{ path: '../x', reason: 'PATH_TRAVERSAL' }] }))
    await openUpload()
    expect(submitButton().disabled).toBe(true)
    pick(['app.ts', 'new.ts'])
    await flush()
    expect(q('dma-conflicts')!.textContent).toContain('app.ts')
    expect(q('dma-conflicts')!.textContent).not.toContain('new.ts')
    expect(submitButton().disabled).toBe(true)
    await confirmOverwrite()
    expect(submitButton().disabled).toBe(false)
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(uploads()).toHaveLength(1)
    const body = uploads()[0]!.body as Record<string, unknown>
    expect(body.target_path).toBe('src')
    expect(body.group_id).toBe('p.ui.0002')
    expect(body['files[]']).toBeInstanceOf(File)
    expect(q('dma-uploaded')!.textContent).toContain('1')
    expect(q('dma-skipped')!.textContent).toContain('1')
    expect(q('dma-upload-result')!.textContent).toContain('PATH_TRAVERSAL')
    expect(fileTreeReads()).toBeGreaterThan(reads)
  })

  it('an upload refused as too large (413) says so and nothing re-reads', async () => {
    apiFake.on(UPLOAD_ROUTE, httpError(413, { error: { code: 'PAYLOAD_TOO_LARGE', message: 'Single file exceeds 100 MB' } }))
    await openUpload()
    pick(['big.bin'])
    await flush()
    await confirmOverwrite()
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(q('dma-refusal')?.dataset.reason).toBe('too_large')
    expect(fileTreeReads()).toBe(reads)
  })

  it.each([
    ['an ignored file the tree read leaves out', () => {}, ['local.env'], 'dma-no-known'],
    ['an unreadable file the tree read filters out', () => {
      server.fileNodes = [...SHELL_FILE_NODES, { id: 'n:src/secret.ts', parent_id: 'n:src', type: 'file', name: 'secret.ts', label: 'secret.ts', path: 'src/secret.ts', permissions: [] }]
    }, ['secret.ts'], 'dma-no-known'],
    ['a failed tree read', () => { server.fileTreeError = serverError('busy') }, ['app.ts'], 'dma-check-failed'],
  ] as const)('upload over %s still needs the overwrite confirmation; without it nothing is sent', async (_case, arrange, names, shownTest) => {
    apiFake.on(UPLOAD_ROUTE, result([...names]))
    const w = await openFileExplorer()
    arrange()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.upload')
    pick(names)
    await flush()
    expect(q(shownTest)).not.toBeNull()
    expect(q('dma-conflicts')).toBeNull()
    expect(q('dma-overwrite-note')!.textContent).toContain('.gitignore')
    expect(q<HTMLInputElement>('dma-overwrite')!.checked).toBe(false)
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    await flush()
    expect(uploads()).toEqual([])
    await confirmOverwrite()
    expect(submitButton().disabled).toBe(false)
    submitButton().click()
    await flush()
    expect(uploads()).toHaveLength(1)
    expect(uploadedFile().name).toBe(names.at(-1))
    expect(q('dma-upload-result')).not.toBeNull()
  })

  it('while the upload is in flight the choice and the confirmation are locked; a change then is ignored and the result shows when it answers', async () => {
    const hold = apiFake.hold()
    apiFake.on(UPLOAD_ROUTE, hold.reply)
    await openUpload()
    pick(['app.ts'])
    await flush()
    await confirmOverwrite()
    submitButton().click()
    await flush()
    expect(uploads()).toHaveLength(1)
    expect(submitButton().disabled).toBe(true)
    expect(q<HTMLInputElement>('dma-files')!.disabled).toBe(true)
    expect(q<HTMLInputElement>('dma-overwrite')!.disabled).toBe(true)
    const reads = fileTreeReads()
    pick(['other.ts'])
    await flush()
    expect(fileTreeReads()).toBe(reads)
    expect(q('dma-file-list')!.textContent).toContain('app.ts')
    expect(q('dma-file-list')!.textContent).not.toContain('other.ts')
    hold.release(apiFake.ok({ uploaded: [{ path: 'src/app.ts', size: 1 }], skipped: [{ path: 'src/x', reason: 'PATH_TRAVERSAL' }] }))
    await flush()
    expect(q('dma-upload-result')).not.toBeNull()
    expect(q('dma-uploaded')!.textContent).toContain('1')
    expect(q('dma-skipped')!.textContent).toContain('1')
    expect(q('dma-upload-result')!.textContent).toContain('PATH_TRAVERSAL')
    expect(q('dma-submit')).toBeNull()
    expect(uploads()).toHaveLength(1)
  })

  it('an upload window closed while in flight drops its late answer, and the next upload window starts free', async () => {
    const hold = apiFake.hold()
    apiFake.on(UPLOAD_ROUTE, hold.reply)
    const w = await openUpload()
    pick(['app.ts'])
    await flush()
    await confirmOverwrite()
    submitButton().click()
    await flush()
    q('dma-cancel')!.click()
    await flush()
    expect(dialog()).toBeNull()
    hold.release(result(['app.ts']))
    await flush()
    expect(dialog()).toBeNull()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.upload')
    expect(q('dma-upload-result')).toBeNull()
    expect(q<HTMLInputElement>('dma-files')!.disabled).toBe(false)
    pick(['new.ts'])
    await flush()
    await confirmOverwrite()
    expect(submitButton().disabled).toBe(false)
  })
})
