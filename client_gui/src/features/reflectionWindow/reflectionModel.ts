// pure rules of the Commit reflection screens: the summary words' numbers, the badge keys, how an error reads. Nothing here
// reads the server or the DOM.
import type { ReflectionChangeType, ReflectionCommit, ReflectionSummary } from './reflectionApi'

/** Commit kinds with their own badge (`gui.reflection_window.kind.*`); an unknown kind is shown as sent. */
export const REFLECTION_KINDS = ['work', 'merge', 'conflict_resolution', 'revert'] as const

export const reflectionKindKnown = (kind: string): boolean => (REFLECTION_KINDS as readonly string[]).includes(kind)

/** "Work 1 · 5Files M4 A1": the work commits (merges and reverts not counted), each file once; the kinds that did not occur are left out.
 *  `reverts` is the revert commits, shown only by the `*_reverted` words (see `reflectionSummaryKey`). */
export function reflectionSummaryParams(summary: ReflectionSummary): { commits: number; reverts: number; files: number; kinds: string } {
  const kinds = (['M', 'A', 'D'] as const).filter((type) => summary.counts[type] > 0).map((type) => `${type}${summary.counts[type]}`)
  return { commits: summary.workCount, reverts: summary.revertCount, files: summary.fileCount, kinds: kinds.join(' ') }
}

/** The summary's words: "작업 1 · 5파일" or, once the card was reverted, "작업 1 · 되돌림 1 · 0파일" (`<base>_reverted`). */
export function reflectionSummaryKey(summary: ReflectionSummary, base: 'summary' | 'summary_head'): string {
  return summary.revertCount > 0 ? `${base}_reverted` : base
}

/** The summary's change types with their numbers, for the coloured badges ("M4 A2 D1"); the kinds that did not occur are left out. */
export function reflectionKindCounts(summary: ReflectionSummary): Array<{ type: ReflectionChangeType; n: number }> {
  return (['M', 'A', 'D'] as const).filter((type) => summary.counts[type] > 0).map((type) => ({ type, n: summary.counts[type] }))
}

/** A commit's time as "11-26 20:58" (the viewer's local time); null when the server sent none or it cannot be read. */
export function reflectionTimeText(value: string | null): string | null {
  if (!value) return null
  const time = new Date(value)
  if (Number.isNaN(time.getTime())) return null
  const two = (n: number) => String(n).padStart(2, '0')
  return `${two(time.getMonth() + 1)}-${two(time.getDate())} ${two(time.getHours())}:${two(time.getMinutes())}`
}

/** A card with no commit has nothing to show or download. */
export const reflectionEmpty = (summary: ReflectionSummary | null): boolean => summary !== null && summary.commitCount === 0

/** The path's last part, for a download's file name. */
export function reflectionBaseName(path: string): string {
  const parts = path.split('/')
  return parts[parts.length - 1] || path
}

/** The change type's badge tone. */
export const reflectionChangeTone = (type: ReflectionChangeType): 'warning' | 'success' | 'danger' =>
  type === 'A' ? 'success' : type === 'D' ? 'danger' : 'warning'

/** Commits the server could not record (their files are not listed). */
export const reflectionUnrecorded = (commits: readonly ReflectionCommit[]): number => commits.filter((commit) => !commit.recorded).length

export type ReflectionErrorKey = 'forbidden' | 'not_found' | 'network' | 'unavailable' | 'side_empty' | 'failed'

/** A failed read / download -> the message key under `gui.reflection_window.error.*` (status and code only, never the server's text). */
export function reflectionErrorKey(status: number | null, code: string | null, network: boolean): ReflectionErrorKey {
  if (network) return 'network'
  if (code === 'reflection_side_empty') return 'side_empty'
  if (code === 'reflection_unavailable' || status === 503) return 'unavailable'
  if (status === 403) return 'forbidden'
  if (status === 404) return 'not_found'
  return 'failed'
}
