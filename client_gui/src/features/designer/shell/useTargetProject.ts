// F150: the Project a command acts on — 1. the right-clicked row's, 2. else the open Project the Explorer selection is
// in, 3. else the active tab's. Close project uses it; the File menu dialogs take it next (F150 Work C).
import { watch, type ComputedRef, type Ref } from 'vue'
import { useProjectStore } from '@/features/project'
import { projectNodeId, type ExplorerSelection } from '@/features/project/explorer/projectExplorerTree'

export interface TargetProjectDeps {
  /** The active tab's Project (with no tab, the store's active Project). */
  readonly projectId: ComputedRef<string | null>
  readonly explorerSelection: Ref<ExplorerSelection>
}

export function useTargetProject({ projectId, explorerSelection }: TargetProjectDeps) {
  const projectStore = useProjectStore()

  // F150 Work C: the Project last found for a row. While a tree is re-read (its cache dropped after a rename or a
  // create) the selected row stays on screen but is in no cache; it keeps this Project, not the active tab's.
  let known: { id: string; projectId: string } | null = null

  /** A row whose Project is already known (a row created a moment ago, named by an Explorer request). */
  function rememberRow(id: string, pid: string) {
    known = { id, projectId: pid }
  }

  function findInOpen(selected: NonNullable<ExplorerSelection>): string | null {
    const open = projectStore.openProjectIds
    if (selected.kind === 'project') return open.find((pid) => projectNodeId(pid) === selected.id) ?? null
    return open.find((pid) => [false, true].some((terminal) => [false, true].some((archived) =>
      projectStore.getCachedGroupTree(pid, terminal, archived)?.some((node) => node.id === selected.id)))) ?? null
  }

  /** The open Project the Explorer selection is in — its root row, or the cached tree that holds its Group / Flow row. */
  function selectedProjectId(): string | null {
    const selected = explorerSelection.value
    if (!selected) return null
    const found = findInOpen(selected)
    if (found) {
      rememberRow(selected.id, found)
      return found
    }
    return known?.id === selected.id && projectStore.openProjectIds.includes(known.projectId) ? known.projectId : null
  }

  // Found when the row is chosen, while its tree is still in the cache.
  watch(explorerSelection, () => { selectedProjectId() }, { immediate: true, flush: 'sync' })

  /** `rowProjectId`: the Project of the row a context menu was opened on (null / omitted from a menu bar command). */
  function targetProjectId(rowProjectId?: string | null): string | null {
    return rowProjectId ?? selectedProjectId() ?? projectId.value
  }

  return { selectedProjectId, targetProjectId, rememberRow }
}
