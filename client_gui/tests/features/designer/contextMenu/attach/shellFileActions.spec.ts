/**
 * The file commands of the File Explorer in the real Designer Shell, on the open Flow's worktree: Download file, Delete
 * file and Git › Review changes (the diff against the Flow's parent branch) through their windows, the requests they send and
 * the refusals they show.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import {
  fileTreeReads, flush, mutations, serveShell, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import {
  fileRow, openDiff, openFileExplorer, openGitMenu,
} from '@testkit/seed/features/designer/contextMenu/attach/fileExplorerMount'
import { choose, dialog, q, submitButton } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { rightClick, states } from '@testkit/seed/features/designer/contextMenu/menuDom'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
  server.slotsWritable = true
})

const DIFF_ROUTE = /\/git\/groups\/p\.ui\.0002\/diff$/
const diffReads = () => apiFake.requests.filter((request) => request.method === 'GET' && DIFF_ROUTE.test(request.path))
const sideNames = () => Array.from(q('dma-diff-sides')?.children ?? []).map((side) => side.textContent)
const lineKinds = () => Array.from(document.querySelectorAll<HTMLElement>('[data-test="dma-diff-lines"] [data-kind]')).map((line) => line.dataset.kind)

describe('File Explorer file commands in the Shell: download and delete', () => {
  it('Download file runs at once with path and group_id and says so; a 404 is a refusal toast; the toast follows the language', async () => {
    apiFake.on(
      'GET /api/v1/projects/:project/files/download',
      apiFake.ok(new Blob(['x']), 200, { 'content-disposition': 'attachment; filename="app.ts"' }),
      httpError(404, { error: { code: 'FILE_NOT_FOUND', message: 'file does not exist' } }),
    )
    const { downloads } = downloadCapture()
    const w = await openFileExplorer()
    rightClick(fileRow(w))
    await flush()
    expect(states()).toEqual([
      ['file.open', 'true', '미구현'], ['file.rename', 'true', '미구현'], ['file.download', 'false', ''],
      ['file.git', 'false', ''], ['file.delete', 'false', ''],
    ])
    await choose('file.download')
    expect(dialog()).toBeNull()
    expect(apiFake.requests.filter((request) => request.path === '/api/v1/projects/p/files/download').map((request) => request.query))
      .toEqual([{ path: 'src/app.ts', group_id: 'p.ui.0002' }])
    expect(downloads.map((download) => download.filename)).toEqual(['app.ts'])
    expect(document.body.textContent).toContain('다운로드했습니다: app.ts')
    // The toast still on screen is said again in the language switched to; the file name stays.
    i18n.global.locale.value = 'ja'
    await flush()
    expect(document.body.textContent).toContain('ダウンロードしました: app.ts')
    expect(document.body.textContent).not.toContain('다운로드했습니다: app.ts')
    i18n.global.locale.value = 'ko'
    await flush()
    rightClick(fileRow(w, 'src/util.ts'))
    await flush()
    await choose('file.download')
    expect(document.body.textContent).toContain('다운로드하지 못했습니다')
    expect(downloads.map((download) => download.filename)).toEqual(['app.ts'])
  })

  it('Delete file: the window names the file and its range; one DELETE with path, type and group_id; the window closes and the tree re-reads', async () => {
    apiFake.on('DELETE /api/v1/projects/:project/files', apiFake.ok({ deleted: 'src/util.ts', type: 'file' }))
    const w = await openFileExplorer()
    rightClick(fileRow(w, 'src/util.ts'))
    await flush()
    await choose('file.delete')
    // Titled Delete file; the file's name large, its folder faint, the whole path as the box's tooltip.
    expect(document.querySelector('.dma-title')!.textContent).toBe('파일 삭제')
    expect(q('dma-fact-target')!.dataset.path).toBe('src/util.ts')
    expect(q('dma-fact-target')!.querySelector('.dma-target-name')!.textContent).toBe('util.ts')
    expect(q('dma-target-meta')!.textContent).toBe('src/')
    expect(q('dma-remove-points')!.textContent).not.toContain('안에 있는')
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['DELETE', '/api/v1/projects/p/files', { path: 'src/util.ts', type: 'file', group_id: 'p.ui.0002' }]])
    expect(dialog()).toBeNull()
    expect(fileTreeReads()).toBeGreaterThan(reads)
  })

  it.each([
    [409, { error: { code: 'TR2_MANAGED_FILE', message: 'TR2-managed source paths can only be changed through TR2' } }, 'managed'],
    [409, { error: { code: 'SOURCE_MUTATION_BUSY', message: 'group source mutation is temporarily unavailable' } }, 'locked'],
    [403, { error: { code: 'FORBIDDEN', message: 'insufficient permission for this operation' } }, 'forbidden'],
    [404, { error: { code: 'NOT_FOUND', message: 'path does not exist' } }, 'not_found'],
  ] as const)('Delete file refused (%i %j) is shown and nothing re-reads', async (status, data, reason) => {
    apiFake.on('DELETE /api/v1/projects/:project/files', httpError(status, data))
    const w = await openFileExplorer()
    rightClick(fileRow(w))
    await flush()
    await choose('file.delete')
    expect(q('dma-scope')!.textContent).toContain('이 파일 하나')
    const reads = fileTreeReads()
    submitButton().click()
    await flush()
    expect(mutations()).toEqual([['DELETE', '/api/v1/projects/p/files', { path: 'src/app.ts', type: 'file', group_id: 'p.ui.0002' }]])
    expect(q('dma-refusal')?.dataset.reason).toBe(reason)
    expect(fileTreeReads()).toBe(reads)
  })
})

describe('File Explorer file commands in the Shell: Review changes', () => {
  it('Review changes of a changed file shows the diff between the parent branch and the Flow; an unchanged file keeps it disabled', async () => {
    server.changes = [{ path: 'src/app.ts', status: 'M' }]
    const w = await openFileExplorer()
    await openGitMenu(w, 'src/util.ts')
    expect(states(1)[0]).toEqual(['file.git.changes', 'true', ''])
    await openGitMenu(w)
    expect(states(1)).toEqual([['file.git.changes', 'false', ''], ['file.git.revert', 'true', '미구현'], ['file.git.history', 'true', '미구현']])
    await choose('file.git.changes', 1)
    expect(dialog()?.dataset.kind).toBe('file.git.changes')
    expect(diffReads().map((request) => request.query)).toEqual([{ path: 'src/app.ts', against: 'work_base' }])
    expect(sideNames()).toEqual(['v0.2', 'F2(Canvas)'])
    expect(lineKinds()).toEqual(['del', 'add', 'context'])
    expect(mutations()).toEqual([])
  })

  it('Review changes of a merged Flow is offered in Merged only and shows the file from before the merge', async () => {
    server.changes = [{ path: 'src/app.ts', status: 'M' }]
    server.merged = true
    const w = await openFileExplorer()
    await openGitMenu(w)
    expect(states(1)[0]).toEqual(['file.git.changes', 'true', ''])
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    await flush()
    await openDiff(w)
    expect(diffReads().map((request) => request.query)).toEqual([{ path: 'src/app.ts', against: 'work_base', merged: 'true' }])
    expect(sideNames()).toEqual(['v0.2 · 합치기 전', 'F2(Canvas)'])
  })

  it('a diff answered for another base is not shown as a comparison', async () => {
    server.changes = [{ path: 'src/app.ts', status: 'M' }]
    server.diffBase = 'main-work'
    const w = await openFileExplorer()
    await openDiff(w)
    expect(q('dma-refusal')?.dataset.reason).toBe('base_mismatch')
    expect(q('dma-diff-lines')).toBeNull()
  })

  it.each([
    ['403', httpError(403, { ok: false, error: { code: 'forbidden', message: 'Forbidden' } }), 'forbidden', '403', '권한이 없습니다'],
    ['404', httpError(404, { ok: false, error: { code: 'not_found', message: "path 'src/app.ts' not found" } }), 'not_found', '404', '대상이 없습니다'],
    ['409', httpError(409, { ok: false, error: { code: 'invalid_state', message: 'group worktree is not available' } }), 'worktree', '409', '워크트리'],
  ])('a diff read refused (%s) through the existing loader shows that refusal', async (_name, reply, reason, status, words) => {
    server.changes = [{ path: 'src/app.ts', status: 'M' }]
    server.diffError = reply
    const w = await openFileExplorer()
    await openDiff(w)
    expect(diffReads()).toHaveLength(1)
    expect(q('dma-refusal')?.dataset.reason).toBe(reason)
    expect(q('dma-refusal')!.textContent).toContain(words)
    // The status and code are the sentence's tooltip, not shown text.
    expect(q('dma-refusal')!.textContent!.trim()).toBe(q('dma-refusal-text')!.textContent!.trim())
    expect(q('dma-refusal')!.dataset.status).toBe(status)
    expect(q('dma-refusal-text')!.getAttribute('title')).toContain(status)
    expect(q('dma-diff-lines')).toBeNull()
    expect(q('dma-retry')).not.toBeNull()
  })

  it('a diff read that gets no answer shows the connection refusal once the reads are given up, without a status', async () => {
    server.changes = [{ path: 'src/app.ts', status: 'M' }]
    server.diffError = networkError()
    apiFake.on('GET /auth/connection-check', networkError())
    const w = await openFileExplorer()
    const clock = fakeClock()
    try {
      await openDiff(w)
      await clock.advance(20_000)
      await flush()
      expect(q('dma-refusal')?.dataset.reason).toBe('network')
      expect(q('dma-refusal')!.textContent).toContain('연결하지 못했습니다')
      expect(q('dma-refusal')!.dataset.status).toBeUndefined()
      expect(q('dma-refusal-text')!.getAttribute('title')).toBeNull()
      expect(q('dma-diff-lines')).toBeNull()
      expect(q('dma-retry')).not.toBeNull()
    } finally {
      await restoreConnection(clock)
    }
  })

  it('a removed final newline is a change marked as no newline at the end, not as no difference', async () => {
    server.diffOld = 'hello\n'
    server.diffNew = 'hello'
    server.changes = [{ path: 'src/app.ts', status: 'M' }]
    const w = await openFileExplorer()
    await openDiff(w)
    expect(q('dma-diff-same')).toBeNull()
    expect(lineKinds()).toEqual(['del', 'add'])
    const marks = Array.from(document.querySelectorAll<HTMLElement>('[data-test="dma-diff-lines"] [data-end]'))
    expect(marks.map((mark) => [mark.dataset.end, mark.textContent])).toEqual([['none', '파일 끝 개행 없음']])
  })
})
