// F150: the Project a command acts on — 1. the right-clicked row's, 2. else the open Project the Explorer selection is
// in, 3. else the active tab's. 프로젝트 닫기 uses it; the File menu dialogs take it next (F150 작업 C).
import type { ComputedRef, Ref } from 'vue'
import { useProjectStore } from '@/features/project'
import { projectNodeId, type ExplorerSelection } from '@/features/project/explorer/projectExplorerTree'

export interface TargetProjectDeps {
  /** The active tab's Project (with no tab, the store's active Project). */
  readonly projectId: ComputedRef<string | null>
  readonly explorerSelection: Ref<ExplorerSelection>
}

export function useTargetProject({ projectId, explorerSelection }: TargetProjectDeps) {
  const projectStore = useProjectStore()

  /** The open Project the Explorer selection is in — its root row, or the cached tree that holds its Group / Flow row. */
  function selectedProjectId(): string | null {
    const selected = explorerSelection.value
    if (!selected) return null
    const open = projectStore.openProjectIds
    if (selected.kind === 'project') return open.find((pid) => projectNodeId(pid) === selected.id) ?? null
    return open.find((pid) => [false, true].some((terminal) => [false, true].some((archived) =>
      projectStore.getCachedGroupTree(pid, terminal, archived)?.some((node) => node.id === selected.id)))) ?? null
  }

  /** `rowProjectId`: the Project of the row a context menu was opened on (null / omitted from a menu bar command). */
  function targetProjectId(rowProjectId?: string | null): string | null {
    return rowProjectId ?? selectedProjectId() ?? projectId.value
  }

  return { selectedProjectId, targetProjectId }
}
