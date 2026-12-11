/**
 * Review changes in the real Designer Shell on files of thousands of lines: the equal lines fold into one counted row so a
 * change far down still shows, and a diff with more rows than one page says how many are shown and shows the rest on request.
 * Each builds and renders a few thousand rows, so they sit apart from the quick diff specs.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { flush, serveShell, type ShellServer } from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { openDiff, openFileExplorer } from '@testkit/seed/features/designer/contextMenu/attach/fileExplorerMount'
import { q } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
  server.slotsWritable = true
  server.changes = [{ path: 'src/app.ts', status: 'M' }]
})

const diffKinds = () => Array.from(document.querySelectorAll<HTMLElement>('[data-test="dma-diff-lines"] [data-kind]')).map((row) => row.dataset.kind)

describe('Review changes in the Shell on large files', () => {
  it('a change after 2500 equal lines shows the change; the equal lines fold into one row with their count', async () => {
    const head = Array.from({ length: 2500 }, (_, i) => `line ${i + 1}`).join('\n') + '\n'
    server.diffOld = `${head}tail\n`
    server.diffNew = `${head}TAIL\n`
    const w = await openFileExplorer()
    await openDiff(w)
    expect(diffKinds()).toEqual(['gap', 'context', 'context', 'context', 'del', 'add'])
    expect(document.querySelector('[data-test="dma-diff-lines"] [data-kind="gap"]')!.textContent).toContain('같은 줄 2497개')
    const changed = Array.from(document.querySelectorAll<HTMLElement>('[data-test="dma-diff-lines"] .is-del, [data-test="dma-diff-lines"] .is-add'))
    expect(changed.map((row) => row.textContent)).toEqual(['2501-tail', '2501+TAIL'])
    expect(q('dma-diff-counts')!.textContent).toContain('추가 1줄 · 삭제 1줄')
    expect(q('dma-diff-partial')).toBeNull()
  })

  it('a diff with more rows than one page says how many are shown and shows the rest on Show more', async () => {
    server.diffOld = ''
    server.diffNew = Array.from({ length: 2500 }, (_, i) => `row ${i + 1}`).join('\n') + '\n'
    const w = await openFileExplorer()
    await openDiff(w)
    expect(diffKinds()).toHaveLength(2000)
    expect(q('dma-diff-partial')!.textContent).toContain('2000 / 2500')
    q('dma-diff-more')!.click()
    await flush()
    expect(diffKinds()).toHaveLength(2500)
    expect(q('dma-diff-partial')).toBeNull()
  })
})
