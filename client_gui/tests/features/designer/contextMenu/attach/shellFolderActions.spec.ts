/**
 * The folder commands of the File Explorer in the real Designer Shell, on the open Flow's worktree (the Flow's group_id is
 * always sent): New folder, New file, Download folder and Delete folder through their windows and the requests they send,
 * a read-only Flow, and the re-check right before the request when the open Flow changes.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  fileTreeReads, flush, mutations, openFlow, serveShell, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import {
  blankArea, fileRow, folderRow, openFileExplorer,
} from '@testkit/seed/features/designer/contextMenu/attach/fileExplorerMount'
import {
  choose, confirmOverwrite, dialog, pick, q, submitButton, type,
} from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { item, rightClick, states } from '@testkit/seed/features/designer/contextMenu/menuDom'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
  server.slotsWritable = true
})

const ZIP_ROUTE = 'GET /api/v1/projects/:project/files/download-zip'
const downloadReads = () => apiFake.requests.filter((request) => /\/files\/download/.test(request.path))

describe('File Explorer folder commands in the Shell', () => {
  it('the folder menu enables New folder, New file, Download, Upload and Delete on a writable Flow; rename stays unavailable', async () => {
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    expect(states()).toEqual([
      ['folder.open', 'true', ''], ['folder.newFolder', 'false', ''], ['folder.newFile', 'false', ''],
      ['folder.rename', 'true', '미구현'], ['folder.download', 'false', ''], ['folder.upload', 'false', ''],
      ['folder.git', 'false', ''], ['folder.delete', 'false', ''],
    ])
  })

  it('a read-only Flow disables the write commands and runs nothing; Download stays', async () => {
    server.slotsWritable = false
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    expect(states().filter(([key]) => /newFolder|newFile|upload|delete|download/.test(key!))).toEqual([
      ['folder.newFolder', 'true', ''], ['folder.newFile', 'true', ''], ['folder.download', 'false', ''],
      ['folder.upload', 'true', ''], ['folder.delete', 'true', ''],
    ])
    for (const key of ['folder.newFolder', 'folder.newFile', 'folder.upload', 'folder.delete']) item(key).click()
    await flush()
    expect(dialog()).toBeNull()
    expect(mutations()).toEqual([])
  })

  it('New folder in src: the window names the place, refuses a bad name, and sends the folder request with the Flow group_id; the tree re-reads', async () => {
    apiFake.on('POST /api/v1/storage/folder', apiFake.ok({ status: 'success' }))
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.newFolder')
    expect(q('dma-fact-location')!.textContent).toContain('src')
    // An input window: the small badge beside the title, no standing danger look.
    expect(document.querySelector('.dma-head')!.getAttribute('data-look')).toBe('compact')
    expect(q('dma-badge')!.dataset.icon).toBe('folder-plus')
    expect(q('dma-target-meta')!.textContent).toBe('만들 위치')
    type('dma-input', 'a/b')
    await flush()
    expect(q('dma-input-error')!.textContent).toContain('쓸 수 없습니다')
    expect(submitButton().disabled).toBe(true)
    type('dma-input', 'lib')
    await flush()
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['POST', '/api/v1/storage/folder', { project_id: 'p', parent_path: 'src', name: 'lib', group_id: 'p.ui.0002' }]])
    expect(dialog()).toBeNull()
    expect(fileTreeReads()).toBeGreaterThan(reads)
  })

  it('New file on the root folder (blank area) sends an empty parent_path; a name already there is refused (400) and nothing re-reads', async () => {
    apiFake.on('POST /api/v1/storage/file', httpError(400, { status: 'error', message: 'An item with the same name already exists.' }))
    const w = await openFileExplorer()
    rightClick(blankArea(w))
    await flush()
    await choose('folder.newFile')
    expect(q('dma-fact-location')!.textContent).toContain('루트 폴더')
    type('dma-input', 'README.md')
    await flush()
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['POST', '/api/v1/storage/file', { project_id: 'p', parent_path: '', name: 'README.md', group_id: 'p.ui.0002' }]])
    expect(q('dma-refusal')?.dataset.reason).toBe('exists')
    expect(fileTreeReads()).toBe(reads)
  })

  it('Download folder: the window says empty folders are not in the ZIP; the zip read carries path and group_id, and the root is "."', async () => {
    apiFake.on(ZIP_ROUTE, apiFake.ok(new Blob(['zip']), 200, { 'content-disposition': "attachment; filename*=UTF-8''src.zip" }))
    const { downloads } = downloadCapture()
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.download')
    expect(q('dma-empty-folders')!.textContent).toContain('빈 폴더는 ZIP에 들어가지 않습니다')
    submitButton().click()
    await flush()
    expect(downloadReads().map((request) => [request.path, request.query])).toEqual([
      ['/api/v1/projects/p/files/download-zip', { path: 'src', group_id: 'p.ui.0002' }],
    ])
    expect(downloads.map((download) => download.filename)).toEqual(['src.zip'])
    expect(dialog()).toBeNull()
    rightClick(blankArea(w))
    await flush()
    await choose('folder.download')
    submitButton().click()
    await flush()
    expect(downloadReads().at(-1)!.query).toEqual({ path: '.', group_id: 'p.ui.0002' })
    expect(mutations()).toEqual([])
  })

  it('Download folder refused (409, the Flow worktree unavailable): the window says so and nothing is saved', async () => {
    apiFake.on(ZIP_ROUTE, httpError(409, { detail: 'Group worktree is unavailable (missing); base checkout was not used' }))
    const { downloads } = downloadCapture()
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.download')
    submitButton().click()
    await flush()
    expect(q('dma-refusal')?.dataset.reason).toBe('worktree')
    expect(downloads).toEqual([])
    expect(dialog()).not.toBeNull()
  })

  it('Delete folder: the window names the folder and the whole range; one DELETE with path, type and group_id; the tree re-reads', async () => {
    apiFake.on('DELETE /api/v1/projects/:project/files', apiFake.ok({ deleted: 'src', type: 'folder' }))
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.delete')
    expect(dialog()!.closest('[role]')?.getAttribute('role')).toBe('alertdialog')
    expect(q('dma-fact-target')!.textContent).toContain('src')
    // Titled Delete folder; the folder in a red-edged box; what goes with it and "cannot be undone" as red points.
    expect(document.querySelector('.dma-title')!.textContent).toBe('폴더 삭제')
    expect(submitButton().textContent).toContain('폴더 삭제')
    expect(q('dma-fact-target')!.classList.contains('is-danger')).toBe(true)
    expect(q('dma-scope')!.textContent).toBe('이 폴더를 삭제합니다.')
    expect(q('dma-remove-points')!.textContent).toContain('안에 있는 모든 파일·폴더가 함께 지워집니다.')
    expect(q('dma-remove-points')!.textContent).toContain('되돌릴 수 없습니다')
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['DELETE', '/api/v1/projects/p/files', { path: 'src', type: 'folder', group_id: 'p.ui.0002' }]])
    expect(fileTreeReads()).toBeGreaterThan(reads)
  })

  it.each([
    ['folder.newFile', true],
    ['folder.upload', false],
    ['folder.download', false],
    ['folder.delete', false],
    ['file.delete', false],
  ] as const)('%s: the open Flow changing while the window is open makes it stale and nothing is sent', async (key, onRoot) => {
    const w = await openFileExplorer()
    rightClick(key.startsWith('file.') ? fileRow(w) : onRoot ? blankArea(w) : folderRow(w))
    await flush()
    await choose(key)
    if (key === 'folder.newFile') type('dma-input', 'b.ts')
    if (key === 'folder.upload') {
      pick(['fresh.ts'])
      await flush()
      await confirmOverwrite()
    }
    await flush()
    expect(submitButton().disabled).toBe(false)
    await openFlow(w, 'Designer v0.2')
    expect(q('dma-stale')).not.toBeNull()
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([])
    expect(downloadReads()).toEqual([])
  })

  it('the open Flow changing while the New folder window is open runs nothing', async () => {
    const w = await openFileExplorer()
    rightClick(folderRow(w))
    await flush()
    await choose('folder.newFolder')
    type('dma-input', 'lib')
    await flush()
    await openFlow(w, 'Designer v0.2')
    expect(q('dma-stale')).not.toBeNull()
    expect(submitButton().disabled).toBe(true)
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([])
  })
})
