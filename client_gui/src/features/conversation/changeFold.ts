import { reactive } from 'vue'

/**
 * flowgate.v02test.0126 (ported from 0073 #41): the fold state of the 「작업 변경」 card's file list.
 *
 * A run change with more than CHANGE_FOLD_LIMIT files starts folded (header, totals line and [변경 보기] only).
 * The open / closed state is kept per run id OUTSIDE the component, so a timeline redraw that builds a new
 * TimelineActivity does not reset it. It is not persisted: after F5 every card is folded again.
 */

/** A card with more files than this starts folded; 5 or fewer files are listed as before. */
export const CHANGE_FOLD_LIMIT = 5

const openRuns = reactive(new Map<string, boolean>())

export function isChangeFoldable(fileCount: number): boolean {
  return fileCount > CHANGE_FOLD_LIMIT
}

export function isChangeOpen(runId: string): boolean {
  return openRuns.get(runId) === true
}

export function toggleChangeOpen(runId: string): void {
  openRuns.set(runId, !isChangeOpen(runId))
}

/** Forget every remembered state (tests only). */
export function resetChangeFold(): void {
  openRuns.clear()
}
