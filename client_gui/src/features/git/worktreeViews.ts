// Gate and derived views of the Group worktree session (gitWorktreeSession.ts).
import { computed, type ComputedRef, type DeepReadonly } from 'vue'
import type { ProjectGitStatus } from '@/features/project'
import type { GitSession } from './gitSession'
import type { GitWorktreeSource } from './gitSource'
import { SESSION_CARDS, type WorktreeApplySummary, type WorktreeState } from './gitWorktreeModel'
import type { ManualMergeView, MergeResultRow, MergeResultsView, WorktreeStatus } from './types'
import { buildSections, hiddenStagedCount, stagedProtectedRows, type WorktreeSectionView } from './worktreeList'
import { worktreeReasons, type WorktreeButton, type WorktreeReason } from './worktreeReasons'
import { nothingToMerge } from './mergeNeed'

export interface WorktreeViews {
  gateOpen: ComputedRef<boolean>
  sections: ComputedRef<WorktreeSectionView[]>
  hiddenStaged: ComputedRef<number>
  pushCandidates: ComputedRef<DeepReadonly<MergeResultRow>[]>
  pushRow: ComputedRef<DeepReadonly<MergeResultRow> | null>
  reasons: ComputedRef<Record<WorktreeButton, WorktreeReason>>
  applySummary: ComputedRef<WorktreeApplySummary | null>
  projectGit: ComputedRef<DeepReadonly<ProjectGitStatus> | null>
  suggestionStale: ComputedRef<boolean>
  changedCount: ComputedRef<number | null>
}

export function createWorktreeViews(git: GitSession, state: WorktreeState, wsrc: () => GitWorktreeSource | null): WorktreeViews {
  // ── Gate (§3-1) ────────────────────────────────────────────────────────────────────

  const gateOpen = computed(() => {
    const g = git.state
    if (g.statusLoad !== 'ready' || !g.status || g.status.enabled !== true) return false
    if (!g.projectId || !g.flow?.groupId) return false
    return !!wsrc()
  })

  // ── Derived views ──────────────────────────────────────────────────────────────────

  const sections = computed(() =>
    buildSections(state.status as WorktreeStatus | null, {
      search: state.search,
      filter: state.filter,
      folderMode: state.folderMode,
      folderToggles: state.folderToggles,
      limits: state.limits,
    }),
  )

  const hiddenStaged = computed(() => hiddenStagedCount(state.status as WorktreeStatus | null))

  // Rows a follow-up push may send, newest first; the picked one, else the newest (§3-4(5)).
  const pushCandidates = computed(() => (state.results?.results ?? []).filter((r) => r.pushAvailable))
  const pushRow = computed(
    () => pushCandidates.value.find((r) => r.mergeId === state.pushChoice) ?? pushCandidates.value[0] ?? null,
  )

  // The merge and Push buttons refused by `project.git.merge` carry the server's own sentence for it.
  const reasons = computed(() => withMergeText(
    worktreeReasons({
      readOnly: git.state.readOnly,
      mergeReadOnly: git.state.mergeReadOnly,
      forbidden: state.forbidden,
      busy: !!state.busy || !!git.state.busy,
      status: state.status as WorktreeStatus | null,
      sessionCard: SESSION_CARDS.includes(git.groupCard.value ?? ''),
      hiddenStaged: hiddenStaged.value,
      stagedProtectedRows: stagedProtectedRows(state.status as WorktreeStatus | null),
      message: state.message,
      providerId: state.providerId,
      merge: {
        checking: state.mergeLoad === 'idle' || state.mergeLoad === 'loading',
        failed: state.mergeLoad === 'error',
        target: state.mergeTarget,
        view: state.merge as ManualMergeView | null,
      },
      push: { results: state.results as MergeResultsView | null, row: pushRow.value as MergeResultRow | null },
    }),
  ))

  function withMergeText(all: Record<WorktreeButton, WorktreeReason>): Record<WorktreeButton, WorktreeReason> {
    const text = git.state.mergeReason
    if (!text || !git.state.mergeReadOnly) return all
    const mark = (r: WorktreeReason): WorktreeReason => (r.code === 'merge_read_only' || r.code === 'read_only' ? { ...r, text } : r)
    return { ...all, merge: mark(all.merge), push: mark(all.push) }
  }

  // §3-4(1), first rule that hits. Only the E8 judgment of the chosen target gives the number;
  // the display-only committed range never does.
  const applySummary = computed<WorktreeApplySummary | null>(() => {
    const groupState = state.status?.gitState.status ?? state.results?.groupStatus ?? null
    if (groupState === 'merging' || state.busy === 'merge') return { kind: 'merging' }
    if (groupState === 'conflict') return { kind: 'conflict' }
    const candidates = state.results?.pushCandidates ?? 0
    if (candidates > 0) return { kind: 'remote_pending', n: candidates }
    if (state.status && !state.status.worktreeAvailable) return null
    if (state.mergeLoad === 'loading') return { kind: 'checking' }
    if (state.mergeLoad === 'error') return { kind: 'unknown' }
    const merge = state.merge
    if (state.mergeLoad !== 'ready' || !merge || !state.mergeTarget || merge.aheadOfTarget === null) return null
    if (!nothingToMerge(merge)) return { kind: 'ahead', n: merge.aheadOfTarget }
    return { kind: merge.recovery ? 'recovery' : 'nothing' }
  })

  const projectGit = computed(() => git.state.status)

  const suggestionStale = computed(
    () => !!state.suggestion && !!state.status && state.suggestion.indexToken !== state.status.indexToken,
  )

  const changedCount = computed(() => {
    const status = state.status
    if (!gateOpen.value || !status?.worktreeAvailable) return null
    return status.counts.changed
  })

  return { gateOpen, sections, hiddenStaged, pushCandidates, pushRow, reasons, applySummary, projectGit, suggestionStale, changedCount }
}
