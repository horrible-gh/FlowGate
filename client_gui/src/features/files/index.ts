// Public surface of features/files: the File Explorer of one Flow worktree (tree, filter, root line, read-only viewer),
// used by the Designer left Dock and later by the mobile file screen.
export { default as DesignerFileExplorer } from './DesignerFileExplorer.vue'
export { default as FileViewerWindow } from './FileViewerWindow.vue'
export type {
  ChangeStatus,
  DesignerFileIntent,
  ExplorerFilter,
} from './fileExplorerModel'
