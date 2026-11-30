// Derived views of the Git session (gitSession.ts): the group card, hold / dirty views, badge and button gates.
import { computed, type ComputedRef, type DeepReadonly } from 'vue'
import type { ProjectGitPendingRow } from '@/features/project'
import type { GitSource } from './gitSource'
import {
  ADOPTED_SESSION_KINDS,
  FINALIZE_ACTIONS,
  isResolving,
  lastProvider,
  REVIEW_STATES,
  type GitDirtyView,
  type GitGroupCard,
  type GitHoldView,
  type GitState,
} from './gitSessionModel'
import type { GitBadge } from './types'

export interface GitSessionViews {
  pendingRow: ComputedRef<DeepReadonly<ProjectGitPendingRow> | null>
  groupCard: ComputedRef<GitGroupCard>
  conflictActionable: ComputedRef<boolean>
  holdView: ComputedRef<GitHoldView | null>
  dirtyView: ComputedRef<GitDirtyView | null>
  badge: ComputedRef<GitBadge | null>
  workBranch: ComputedRef<string | null>
  defaultProviderId: ComputedRef<string | null>
  preferredProviderId: ComputedRef<string | null>
  canAct: ComputedRef<boolean>
  canMerge: ComputedRef<boolean>
}

export function createGitSessionViews(state: GitState, src: () => GitSource): GitSessionViews {

  const pendingRow = computed<DeepReadonly<ProjectGitPendingRow> | null>(() => {
    const gid = state.flow?.groupId
    if (!gid || !state.status?.enabled) return null
    const row = state.status.pending.find((item) => item.groupId === gid) ?? null
    // flowgate.v02test.0068: the conflict card used to depend on git/status alone. An open 받아오기 conflict session that
    // worktree status names but git/status has no conflict row for (an answer read before the session opened, a failed
    // session read on the server) left only 「열린 Git 세션」 and no way to resolve it. It is the group's conflict row here.
    const open = state.openSession
    if (open && open.groupId === gid && ADOPTED_SESSION_KINDS.includes(open.kind) && !(row?.status === 'conflict' && row.mergeId !== null)) {
      return { groupId: gid, status: 'conflict', mergeId: open.mergeId, acDocId: row?.acDocId ?? null, reviewState: null, finalApprovalBound: false, plan: null }
    }
    return row
  })

  const groupCard = computed<GitGroupCard>(() => {
    const row = pendingRow.value
    if (!row || state.statusLoad === 'error') return null
    if (row.status === 'waiting') return 'hold'
    if (row.status !== 'conflict') return null
    if (row.mergeId === null) return 'conflict'
    // a Graph card result's merge is handled in its card — the conflict card only points there.
    if (state.conflict?.mergeId === row.mergeId && state.conflict.graphMerge) return 'unsupported'
    // A running resolver wins over any review state (§3.3).
    if (isResolving(state.ai)) return 'ai'
    if (row.reviewState && REVIEW_STATES.includes(row.reviewState)) return 'review'
    // TR revert conflict (open / resolved) or a state this part does not know (§3.7).
    if (row.reviewState) return 'unsupported'
    // git/status sends review_state = null for every non-merge session, a TR revert / reapply
    // included; the session kind the conflicts answer carries tells them apart.
    if (state.conflict?.mergeId === row.mergeId && state.conflict.trConflict) return 'unsupported'
    return 'conflict'
  })

  // Until the conflicts answer for this merge says what kind of session it is, the conflict
  // card offers no action: it could still turn out to be a TR conflict (§3.7).
  const conflictActionable = computed(() => {
    const row = pendingRow.value
    if (!row || row.status !== 'conflict' || row.mergeId === null) return false
    const conflict = state.conflict
    return conflict?.mergeId === row.mergeId && !conflict.trConflict
  })

  const holdView = computed<GitHoldView | null>(() => {
    const row = pendingRow.value
    if (groupCard.value !== 'hold' || !row) return null
    const base = state.status?.baseBranch ?? null
    const plan = row.plan
    if (!plan) {
      return {
        groupId: row.groupId,
        acDocId: row.acDocId,
        stage: 1,
        targetBranch: base,
        action: null,
        requestTargetBranch: null,
        blockReason: 'stage1',
      }
    }
    const action = FINALIZE_ACTIONS.find((a) => a === plan.action) ?? null
    const mergeLike = action === 'merge' || action === 'merge_only'
    return {
      groupId: row.groupId,
      acDocId: row.acDocId,
      stage: 2,
      targetBranch: plan.targetBranch ?? base,
      action,
      requestTargetBranch: mergeLike ? plan.targetBranch : null,
      blockReason: !action ? 'no_plan' : row.finalApprovalBound ? 'final_approval_bound' : null,
    }
  })

  const s2Actions = (): boolean => !!src().baseCommitAll && !!src().baseRevertAll

  const dirtyView = computed<GitDirtyView | null>(() => {
    const status = state.status
    if (!status?.enabled || state.statusLoad === 'error') return null
    // A stopped merge owns the Base changes: that is the conflict session, not stray edits.
    if (status.baseDirty.mergeInProgress) return null
    const tracked = status.baseDirty.files
    const untracked = status.baseUntracked.files
    const total = status.baseUntracked.total
    if (!tracked.length && !untracked.length && !total) return null
    const stage = total === null ? 1 : 2
    const truncated = status.baseUntracked.truncated
    const lowerBound = tracked.length + untracked.length
    let count: number | null = lowerBound
    if (truncated) count = stage === 2 ? tracked.length + (total as number) : null
    return {
      stage,
      tracked: [...tracked],
      untracked: [...untracked],
      truncated,
      untrackedTotal: total,
      count,
      lowerBound,
      hiddenUntracked: stage === 2 && truncated ? Math.max(0, (total as number) - untracked.length) : 0,
      blockReason: status.baseDirty.aiRun ? 'ai_run' : truncated && !(stage === 2 && s2Actions()) ? 'truncated' : null,
    }
  })

  const badge = computed<GitBadge | null>(() => {
    const card = groupCard.value
    if (card === 'conflict' || card === 'review' || card === 'unsupported' || state.pushFailure) {
      return { tone: 'danger', text: '!' }
    }
    if (card === 'ai') return { tone: 'progress', text: '…' }
    const dirty = dirtyView.value
    const held = card === 'hold' ? 1 : 0
    if (!dirty && !held) return null
    if (dirty && dirty.count === null) return { tone: 'count', text: `${held + dirty.lowerBound}+` }
    return { tone: 'count', text: String(held + (dirty?.count ?? 0)) }
  })

  const workBranch = computed(() => {
    const flow = state.flow
    if (!flow) return null
    if (flow.branch) return flow.branch
    return state.status?.slots.find((slot) => slot.groupId === flow.groupId)?.branch ?? null
  })

  const defaultProviderId = computed(() => {
    const providers = state.providers
    if (!providers?.defaultProviderId) return null
    return providers.providerIds.includes(providers.defaultProviderId) ? providers.defaultProviderId : null
  })

  const preferredProviderId = computed(() => {
    const providers = state.providers
    if (!providers?.providerIds.length) return null
    const remembered = state.aiProviderId ?? lastProvider(state.projectId)
    if (remembered && providers.providerIds.includes(remembered)) return remembered
    return defaultProviderId.value ?? providers.providerIds[0]
  })

  const canAct = computed(() => !state.readOnly && !state.forbidden && !state.busy)
  const canMerge = computed(() => !state.mergeReadOnly && !state.forbidden && !state.busy)

  return {
    pendingRow,
    groupCard,
    conflictActionable,
    holdView,
    dirtyView,
    badge,
    workBranch,
    defaultProviderId,
    preferredProviderId,
    canAct,
    canMerge,
  }
}
