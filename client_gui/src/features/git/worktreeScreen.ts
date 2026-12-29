// Screen state of the Group worktree session (gitWorktreeSession.ts): list, search, selection, message and folding.
import { WORKTREE_MESSAGE_MAX, WORKTREE_STYLED_MESSAGE_MAX, type WorktreeState } from './gitWorktreeModel'
import type { WorktreeFile, WorktreeStatus } from './types'
import { isSelectable, selectAllTargets, WORKTREE_FOLDER_PAGE, type WorktreeFilter, type WorktreeFolderMode } from './worktreeList'

type MessageState = { readonly message: string; readonly suggestion: { readonly styled?: true } | null }

/** What is kept of a typed message, counted as the server counts it: an emoji is one character, not its two UTF-16 units. */
function keptMessage(state: MessageState, message: string): string {
  const max = state.suggestion?.styled ? WORKTREE_STYLED_MESSAGE_MAX : WORKTREE_MESSAGE_MAX
  return message.length <= max ? message : [...message].slice(0, max).join('')
}

/** An input event of a commit message field: the message is taken, and the field shows what is kept of a too long one. */
export function typeWorktreeMessage(wt: { setMessage(message: string): void; state: MessageState }, event: Event): void {
  const field = event.target as HTMLInputElement | HTMLTextAreaElement
  // Text an input method is still composing is not cut; the end of the composition comes here again.
  if ((event as InputEvent).isComposing && keptMessage(wt.state, field.value) !== field.value) return
  wt.setMessage(field.value)
  if (field.value === wt.state.message) return
  const caret = field.selectionStart
  field.value = wt.state.message
  field.setSelectionRange(caret, caret)
}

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

  // The folder checkbox: a selection only — what each path may do is still its row's.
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

  // An AI draft in my style keeps its lines while it is edited; once emptied, what comes next is typed by a person.
  function setMessage(message: string): void {
    if (state.suggestion?.styled && !message.trim()) state.suggestion = null
    state.message = keptMessage(state, message)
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
