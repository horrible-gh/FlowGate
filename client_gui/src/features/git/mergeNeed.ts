import type { ManualMergeView } from './types'

type MergeNeed = Pick<ManualMergeView, 'aheadOfTarget' | 'aheadCommits' | 'contentChanges'>

/** Nothing to merge: nothing ahead, or no non-merge commit and the merge leaves the target unchanged. */
export function nothingToMerge(view: MergeNeed): boolean {
  return view.aheadOfTarget === 0 || (view.aheadCommits === 0 && view.contentChanges === false)
}
