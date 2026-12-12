// Screen state of the Group worktree session (gitWorktreeSession.ts): list, search, selection, message and folding.
import { WORKTREE_MESSAGE_MAX, type WorktreeState } from './gitWorktreeModel'
import type { WorktreeFile, WorktreeStatus } from './types'
import { isSelectable, selectAllTargets, WORKTREE_FOLDER_PAGE, type WorktreeFilter, type WorktreeFolderMode } from './worktreeList'

export function createWorktreeScreen(state: WorktreeState) {
  function toggleFiles(): void {
    state.filesOpen = !state.filesOpen
    state.menuOpen = false
    // Folding the list closes search / filter and clears them; the selection stays (§3-7).
    if (!state.filesOpen) {
      state.searchOpen = false
      state.search = ''
      state.filter = 'all'
    }
  }

  function toggleSearch(): void {
    state.searchOpen = !state.searchOpen
    if (!state.searchOpen) {
      state.search = ''
      state.filter = 'all'
    }
  }

  function toggleMenu(): void {
    state.menuOpen = !state.menuOpen
  }

  function toggleLock(): void {
    state.lockOpen = !state.lockOpen
  }

  function setSearch(search: string): void {
    state.search = search
  }

  function setFilter(filter: WorktreeFilter): void {
    state.filter = filter
  }

  function setFolderMode(mode: WorktreeFolderMode): void {
    state.folderMode = mode
    state.folderToggles = {}
    state.menuOpen = false
  }

  // By folder path: the same folder folds in both sections.
  function toggleFolder(folder: string, open: boolean): void {
    state.folderToggles = { ...state.folderToggles, [folder]: !open }
  }

  function showMore(key: string): void {
    state.limits = { ...state.limits, [key]: (state.limits[key] ?? WORKTREE_FOLDER_PAGE) + WORKTREE_FOLDER_PAGE }
  }

  function setSelected(path: string, selected: boolean): void {
    const file = state.status?.files.find((f) => f.path === path)
    if (selected) {
      if (!file || !isSelectable(file as WorktreeFile) || state.selected.includes(path)) return
      state.selected = [...state.selected, path]
    } else {
      state.selected = state.selected.filter((p) => p !== path)
    }
  }

  // `Select all` checks what matches the search and filter; a second press clears those again.
  function toggleSelectAll(): void {
    const targets = selectAllTargets(state.status as WorktreeStatus | null, state.search, state.filter)
    if (!targets.length) return
    const all = targets.every((p) => state.selected.includes(p))
    state.selected = all
      ? state.selected.filter((p) => !targets.includes(p))
      : [...state.selected, ...targets.filter((p) => !state.selected.includes(p))]
  }

  // The folder checkbox (0067-R §4-2): a selection only — what each path may do is still its row's.
  function selectPaths(paths: readonly string[], selected: boolean): void {
    const set = new Set(paths)
    if (!selected) {
      state.selected = state.selected.filter((p) => !set.has(p))
      return
    }
    const have = new Set(state.selected)
    const add = (state.status?.files ?? [])
      .filter((f) => set.has(f.path) && !have.has(f.path) && isSelectable(f as WorktreeFile))
      .map((f) => f.path)
    if (add.length) state.selected = [...state.selected, ...add]
  }

  function clearSelection(): void {
    state.selected = []
  }

  function setMessage(message: string): void {
    state.message = message.slice(0, WORKTREE_MESSAGE_MAX)
  }

  // Folding closes the `Status` / `Diff` pane (§3-7 section open).
  function toggleApply(): void {
    state.applyOpen = !state.applyOpen
    if (!state.applyOpen) state.infoPane = null
  }

  function setPushAfterMerge(push: boolean): void {
    state.pushAfterMerge = push
  }

  return {
    toggleFiles,
    toggleSearch,
    toggleMenu,
    toggleLock,
    setSearch,
    setFilter,
    setFolderMode,
    toggleFolder,
    showMore,
    setSelected,
    toggleSelectAll,
    selectPaths,
    clearSelection,
    setMessage,
    toggleApply,
    setPushAfterMerge,
  }
}
