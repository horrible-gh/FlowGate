// The Shell with a Flow open on its File Explorer, plus the rows and the Review changes opening the file menus start from.
import type { VueWrapper } from '@vue/test-utils'
import { item, hover, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'
import { choose } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { flush, mountShell, openFlow, showFileExplorer } from '@testkit/seed/features/designer/contextMenu/attach/shellMount'

/** Mount the Shell, open the Flow Canvas on its File Explorer and unfold the folder src. */
export async function openFileExplorer(): Promise<VueWrapper> {
  const w = await mountShell()
  await openFlow(w, 'Canvas')
  await showFileExplorer(w)
  await w.get('[data-test="dfx-folder-row"][data-path="src"]').trigger('click')
  await flush()
  return w
}

export const folderRow = (w: VueWrapper) => w.get('[data-test="dfx-folder-row"][data-path="src"]').element
export const fileRow = (w: VueWrapper, path = 'src/app.ts') => w.get(`[data-test="dfx-file-row"][data-path="${path}"]`).element
/** The blank area of the explorer, which stands for the root folder. */
export const blankArea = (w: VueWrapper) => w.get('.dfx-body').element

/** Right click the file row and open its Git submenu. */
export async function openGitMenu(w: VueWrapper, path = 'src/app.ts'): Promise<void> {
  rightClick(fileRow(w, path))
  await flush()
  hover(item('file.git'))
  await flush()
}

/** Open Review changes of src/app.ts. */
export async function openDiff(w: VueWrapper): Promise<void> {
  await openGitMenu(w)
  await choose('file.git.changes', 1)
}
