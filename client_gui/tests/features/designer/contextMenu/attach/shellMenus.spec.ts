/**
 * The Designer context menu in the real Designer Shell: the host installed by the Shell, the project tree / File Explorer /
 * Flow tab / Palette entry points with their real data, the commands reaching the Shell's existing paths (File › New Group,
 * the New Flow dialog with the right-clicked Group), what must not open a menu, and the Minimap / Escape rules. Every
 * mockup item shows; the ones not connected are disabled with their reason and call no API. The windows and requests of
 * the server commands are in the server action specs.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import {
  click, doubleClick, expandedRows, explorerRow, flush, labels, mountShell, mutations, openFlow, selectedRows,
  serveShell, showFileExplorer, SHELL_FILE_NODES, SHELL_TREE, type ShellServer,
} from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import {
  item, items, itemTexts, menuEl, hover, press, rightClick, sendKey, states, disabledKeys,
} from '@testkit/seed/features/designer/contextMenu/menuDom'

let server: ShellServer
beforeEach(() => {
  server = serveShell()
  server.fileNodes = SHELL_FILE_NODES.slice(0, 2)
})

describe('Designer context menu in the Shell: project tree', () => {
  it('the Project row: new Group opens the File menu New Group; nothing is selected or toggled by the right click', async () => {
    const w = await mountShell()
    const selected = selectedRows(w)
    const expanded = expandedRows(w)
    const event = rightClick(explorerRow(w, 'Alpha').element)
    await flush()
    expect(event.defaultPrevented).toBe(true)
    // The right click opens the root's ⋯ menu (new Group, refresh, close Project).
    expect(itemTexts()).toEqual(['＋ 새 그룹', '↻ 새로 고침', '× 프로젝트 닫기'])
    expect(states()).toEqual([['project.newGroup', 'false', ''], ['project.refresh', 'false', ''], ['project.close', 'false', '']])
    expect(selectedRows(w)).toEqual(selected)
    expect(expandedRows(w)).toEqual(expanded)
    item('project.newGroup').click()
    await flush()
    expect(document.querySelector('[data-test="designer-group-create"]')).not.toBeNull()
    expect(selectedRows(w)).toEqual(selected)
  })

  it('a Group row: new Flow opens the New Flow dialog on the right-clicked Group while another Group stays selected', async () => {
    const w = await mountShell()
    await click(w, '서버')
    expect(selectedRows(w)).toEqual(['서버'])
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    expect(itemTexts()).toEqual(['＋ 새 플로우', '✎ 이름 변경', '⑂ 베이스 브랜치', '▣ 그룹 아카이브', '× 그룹 삭제'])
    item('group.newFlow').click()
    await flush()
    const select = document.querySelector<HTMLSelectElement>('[data-test="designer-flow-create-group"]')!
    expect(select).not.toBeNull()
    expect(select.value).toBe('module:p:ui')
    expect(selectedRows(w)).toEqual(['서버'])
    // The next New Flow of the File menu is back on its own default (the selected Group).
    document.querySelector<HTMLElement>('[data-test="designer-flow-create-cancel"]')!.click()
    await flush()
    await w.get('[data-test="designer-menu"][data-menu="file"]').trigger('click')
    await w.get('[data-test="designer-menu-item"][data-command="flow.new"]').trigger('click')
    await flush()
    expect(document.querySelector<HTMLSelectElement>('[data-test="designer-flow-create-group"]')!.value).toBe('module:p:api')
  })

  // Rename and delete are connected: delete is the dispose meaning and only opens its confirmation; the right click itself
  // selects or opens nothing.
  it('a Flow row opens its menu with rename and delete enabled; choosing delete opens its confirmation only and nothing is called', async () => {
    const w = await mountShell()
    await doubleClick(w, 'UI 개선')
    const selected = selectedRows(w)
    const event = rightClick(explorerRow(w, 'Canvas').element)
    await flush()
    expect(event.defaultPrevented).toBe(true)
    expect(itemTexts()).toEqual(['✎ 이름 변경', '⑂ 베이스 브랜치', '▣ 아카이브', '× 삭제'])
    expect(states()).toEqual([['flow.rename', 'false', ''], ['flow.baseBranch', 'false', ''], ['flow.archive', 'true', '확인 완료된 플로우만 아카이브할 수 있습니다.'], ['flow.delete', 'false', '']])
    expect(item('flow.delete').classList.contains('danger')).toBe(true)
    item('flow.delete').click()
    await flush()
    expect(menuEl()).toBeNull()
    expect(document.querySelector('[data-test="dma-flow.delete"]')).not.toBeNull()
    expect(mutations()).toEqual([])
    expect(w.findAll('[data-test="designer-flow-tab"]')).toHaveLength(0)
    expect(selectedRows(w)).toEqual(selected)
  })

  it('a Group removed by a tree re-read closes its menu: no New Flow dialog opens and nothing is created', async () => {
    const w = await mountShell()
    // The Explorer's refresh waits for a work target: a Flow of another Group is open.
    await openFlow(w, 'Canvas')
    rightClick(explorerRow(w, '서버').element)
    await flush()
    expect(itemTexts()).toEqual(['＋ 새 플로우', '✎ 이름 변경', '⑂ 베이스 브랜치', '▣ 그룹 아카이브', '× 그룹 삭제'])
    const stale = item('group.newFlow')
    // The Project's tree is read again without that Group (removed elsewhere).
    server.tree = SHELL_TREE.filter((node) => node.id !== 'module:p:api')
    await w.get('[data-test="project-explorer-refresh"]').trigger('click')
    await flush()
    expect(labels(w)).not.toContain('서버')
    expect(menuEl()).toBeNull()
    stale.click()
    await flush()
    expect(document.querySelector('[data-test="designer-flow-create-group"]')).toBeNull()
    expect(mutations()).toEqual([])
    // A Group still in the tree keeps its menu.
    rightClick(explorerRow(w, 'UI 개선').element)
    await flush()
    expect(itemTexts()).toEqual(['＋ 새 플로우', '✎ 이름 변경', '⑂ 베이스 브랜치', '▣ 그룹 아카이브', '× 그룹 삭제'])
  })
})

describe('Designer context menu in the Shell: File Explorer', () => {
  async function fileExplorer() {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await showFileExplorer(w)
    return w
  }
  const rowPaths = (w: VueWrapper) =>
    w.findAll('[data-test="dfx-folder-row"],[data-test="dfx-file-row"]').map((r) => r.attributes('data-path'))
  const folder = (w: VueWrapper, path: string) => w.get(`[data-test="dfx-folder-row"][data-path="${path}"]`).element

  it('a closed folder: open unfolds it through the explorer expansion (open only)', async () => {
    const w = await fileExplorer()
    expect(rowPaths(w)).toEqual(['src'])
    const event = rightClick(folder(w, 'src'))
    await flush()
    expect(event.defaultPrevented).toBe(true)
    expect(rowPaths(w)).toEqual(['src'])
    expect(itemTexts()).toEqual(['↗ 열기', '＋ 새 폴더', '＋ 새 파일', '✎ 이름 변경', '↓ 다운로드', '↑ 업로드', '⑂ Git ›', '× 삭제'])
    expect(menuEl()!.querySelectorAll('[data-level="0"] [role="separator"]')).toHaveLength(3)
    item('folder.open').click()
    await flush()
    expect(rowPaths(w)).toEqual(['src', 'src/app.ts'])
  })

  it('an open folder: the menu opens with open disabled, and choosing it changes nothing', async () => {
    const w = await fileExplorer()
    await w.get('[data-test="dfx-folder-row"][data-path="src"]').trigger('click')
    await flush()
    expect(rowPaths(w)).toEqual(['src', 'src/app.ts'])
    rightClick(folder(w, 'src'))
    await flush()
    // This Flow's slot is not writable (the Git status lists no slot), so the write items are disabled by their own
    // condition (no awaiting-integration reason); download needs read permission only.
    expect(states()).toEqual([
      ['folder.open', 'true', ''], ['folder.newFolder', 'true', ''], ['folder.newFile', 'true', ''],
      ['folder.rename', 'true', '미구현'], ['folder.download', 'false', ''], ['folder.upload', 'true', ''],
      ['folder.git', 'false', ''], ['folder.delete', 'true', ''],
    ])
    item('folder.open').click()
    await flush()
    expect(menuEl()).not.toBeNull()
    expect(rowPaths(w)).toEqual(['src', 'src/app.ts'])
  })

  // The file row and the root folder (the blank tree) open their mockup menus; the server items follow their own
  // conditions (a read-only Flow here, a file without a change) and the unimplemented ones request nothing.
  it('a file row opens its menu with unimplemented items disabled; download is enabled and nothing is called', async () => {
    const w = await fileExplorer()
    await w.get('[data-test="dfx-folder-row"][data-path="src"]').trigger('click')
    await flush()
    const onFile = rightClick(w.get('[data-test="dfx-file-row"][data-path="src/app.ts"]').element)
    await flush()
    expect(onFile.defaultPrevented).toBe(true)
    expect(itemTexts()).toEqual(['↗ 열기', '✎ 이름 변경', '↓ 다운로드', '⑂ Git ›', '× 삭제'])
    expect(states()).toEqual([
      ['file.open', 'true', '미구현'], ['file.rename', 'true', '미구현'], ['file.download', 'false', ''],
      ['file.git', 'false', ''], ['file.delete', 'true', ''],
    ])
    hover(item('file.git'))
    await flush()
    expect(states(1)).toEqual([
      ['file.git.changes', 'true', ''], ['file.git.revert', 'true', '미구현'], ['file.git.history', 'true', '미구현'],
    ])
    for (const entry of [...items(1), ...items().filter((entry) => !['file.git', 'file.download'].includes(entry.dataset.key!))]) press(entry)
    await flush()
    expect(menuEl()).not.toBeNull()
    expect(mutations()).toEqual([])
    // The row keeps its own selection / open intent: the right click selected nothing and opened no diff or tab.
    expect(w.findAll('[data-test="dfx-file-row"][aria-selected="true"]')).toHaveLength(0)
  })

  it('the blank tree is the root folder: no open, rename or delete; the write items are off on a read-only Flow; nothing is called', async () => {
    const w = await fileExplorer()
    const onBlank = rightClick(w.get('.dfx-body').element)
    await flush()
    expect(onBlank.defaultPrevented).toBe(true)
    expect(itemTexts()).toEqual(['＋ 새 폴더', '＋ 새 파일', '↓ 다운로드', '↑ 업로드', '⑂ Git ›'])
    expect(disabledKeys()).toEqual([
      ['folder.newFolder', 'true'], ['folder.newFile', 'true'], ['folder.download', 'false'], ['folder.upload', 'true'], ['folder.git', 'false'],
    ])
    for (const entry of items().filter((entry) => !['folder.git', 'folder.download'].includes(entry.dataset.key!))) press(entry)
    await flush()
    expect(menuEl()).not.toBeNull()
    expect(mutations()).toEqual([])
  })
})

describe('Designer context menu in the Shell: tabs, Palette and the close rules', () => {
  it('a right click on an inactive tab does not activate it', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await openFlow(w, 'Designer v0.2')
    const active = () => w.get('[data-test="designer-flow-tab"] [role="tab"][aria-selected="true"]').text()
    expect(active()).toBe('F1Designer v0.2')
    rightClick(w.get('[data-test="designer-flow-tab"][data-flow-id="p.ui.0002"]').element)
    await flush()
    expect(active()).toBe('F1Designer v0.2')
    expect(itemTexts()).toEqual(['× 닫기', '⊟ 다른 탭 닫기', '☒ 전체 닫기'])
  })

  it('a Palette card: add card selects it for the Canvas click placement only when chosen; the blank Palette opens nothing', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await w.get('[data-test="designer-right-tool-tabs"] [data-tab="palette"]').trigger('click')
    await flush()
    const card = () => w.get('[data-test="designer-palette-item"][data-item-id="task"]')
    rightClick(card().element)
    await flush()
    expect(card().attributes('aria-pressed')).toBe('false')
    expect(disabledKeys()).toEqual([['palette.addCard', 'false']])
    item('palette.addCard').click()
    await flush()
    expect(card().attributes('aria-pressed')).toBe('true')
    expect(w.get('[data-test="designer-canvas"]').classes()).toContain('is-placing')
    // The blank Palette shows nothing: neither the Designer menu nor the browser's own.
    const blank = rightClick(w.get('[data-test="designer-palette"]').element)
    await flush()
    expect(menuEl()).toBeNull()
    expect(blank.defaultPrevented).toBe(true)
  })

  it('a Minimap right click only closes the open menu and shows no browser menu', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    rightClick(w.get('.vue-flow__pane').element)
    await flush()
    expect(menuEl()).not.toBeNull()
    const onMap = rightClick(w.get('[data-test="designer-minimap"]').element)
    await flush()
    expect(menuEl()).toBeNull()
    expect(onMap.defaultPrevented).toBe(true)
  })

  it('Escape closes the menu only: the Palette selection waiting for placement stays', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    await w.get('[data-test="designer-right-tool-tabs"] [data-tab="palette"]').trigger('click')
    await flush()
    await w.get('[data-test="designer-palette-item"][data-item-id="task"]').trigger('click')
    await flush()
    const card = () => w.get('[data-test="designer-palette-item"][data-item-id="task"]')
    expect(card().attributes('aria-pressed')).toBe('true')
    rightClick(w.get('.vue-flow__pane').element)
    await flush()
    expect(menuEl()).not.toBeNull()
    await sendKey('Escape')
    await flush()
    expect(menuEl()).toBeNull()
    expect(card().attributes('aria-pressed')).toBe('true')
  })

  it('the blank Canvas in the Shell: add card and select all, and select all runs Edit select all', async () => {
    const w = await mountShell()
    await openFlow(w, 'Canvas')
    rightClick(w.get('.vue-flow__pane').element)
    await flush()
    expect(disabledKeys()).toEqual([
      ['canvas.addCard', 'false'], ['canvas.paste', 'true'], ['canvas.selectAll', 'false'], ['canvas.arrange', 'true'],
    ])
    item('canvas.selectAll').click()
    await flush()
    expect(w.get('[data-test="designer-canvas"]').attributes('data-select-mode')).toBe('true')
    expect(w.findAll('.vue-flow__node').filter((node) => node.find('.flow-node-card.is-selected').exists())).toHaveLength(2)
  })
})
