// Public surface of features/designer: the Designer screen (DesignerShell, the /designer
// route component — the earlier change) and the Explorer parts it assembles in its left Dock
// (DesignerLeftDock puts the Project Explorer next to the File Explorer — the requirement). Shell
// containers, rows, primitives, models and the data adapters stay internal.
//
// Project Explorer: `<ProjectExplorer:active-flow-id @select-group
// @select-flow @activate-flow />`. Opening a Flow tab / Canvas stays with the Designer.
export { default as ProjectExplorer } from '@/features/project/explorer/ProjectExplorer.vue'
export type {
  ProjectExplorerFlowEvent,
  ProjectExplorerGroupEvent,
} from '@/features/project/explorer/projectExplorerTree'
// File Explorer of the active Flow (features/files).
export { DesignerFileExplorer } from '@/features/files'
export type {
  ChangeStatus,
  DesignerFileIntent,
  ExplorerFilter,
} from '@/features/files'
// Designer Shell (Top + Body(Left + Center(Workspace + Bottom) + Right)).
// the Designer Center (center/: Flow Tabs + read-only Canvas) is assembled
// inside the Shell only and has no consumer outside it, so it adds no export here.
export { default as DesignerShell } from './shell/DesignerShell.vue'
// The taskbar under every tab of the workspace (app/workspace), over which the Designer is one tab.
export { default as DesignerTaskbar } from './shell/DesignerTaskbar.vue'
// the Palette part (palette/PalettePanel.vue) is mounted by the right Tool
// Panel Container inside features/designer only, so it adds no export here either.
// the bottom Inspector Frame (inspector/DesignerInspector.vue) is mounted by
// the Shell's Bottom Dock only, so it adds no export here either.
// the right Tool Panel Container is the Shell's Right Dock
// (shell/DesignerRightDock.vue); it mounts the Palette, Conversation and Git parts and adds no
// export here either.

export { default as MergeWindows } from './inspector/features/merge/MergeWindows.vue'
