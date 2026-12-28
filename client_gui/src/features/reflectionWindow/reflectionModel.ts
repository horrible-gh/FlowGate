// pure rules of the Commit reflection screens: the summary words' numbers, the badge keys, how an error reads. Nothing here
// reads the server or the DOM.
import type { ReflectionChangeType, ReflectionCommit, ReflectionSummary } from './reflectionApi'

/** Commit kinds with their own badge (`gui.reflection_window.kind.*`); an unknown kind is shown as sent. */
export const REFLECTION_KINDS = ['work', 'merge', 'conflict_resolution', 'revert'] as const

export const reflectionKindKnown = (kind: string): boolean => (REFLECTION_KINDS as readonly string[]).includes(kind)

/** A rewind took the card out of the source and nothing of it is there now. Work not merged yet is not in the source
 *  either, but no rewind is told for it. */
export const reflectionRewound = (summary: ReflectionSummary): boolean => summary.inSource === false && summary.rewindCount > 0

/**
 * The one wording of a card's reflection, for the panel's line and the window alike: "Work 2 · 4 file(s)"; a card with
 * merges alone (a join, a pull) "Merge 2 · Conflict resolution 1 · 6 file(s)", a merge kind that did not occur left
 * out; a card taken out of the source says that alone. A card with its own work never names its merge.
 */
export function reflectionSummaryWords(summary: ReflectionSummary, t: (key: string, params: { n: number }) => string): string {
  const word = (key: string, n = 0) => t(`gui.reflection_window.${key}`, { n })
  if (summary.commitCount === 0) return word('summary_none')
  if (reflectionRewound(summary)) return word('summary_rewound')
  const { workCount: work, mergeCount: merges, conflictCount: conflicts } = summary
  const counted = work > 0 || merges + conflicts === 0
    ? [word('summary_work', work)]
    : [...(merges ? [word('summary_merge', merges)] : []), ...(conflicts ? [word('summary_conflict', conflicts)] : [])]
  return [...counted, word('files_count', summary.fileCount)].join(' · ')
}

/** The summary's change types with their numbers, for the coloured badges ("M4 A2 D1"); the kinds that did not occur
 *  are left out, and a card taken out of the source has none. */
export function reflectionKindCounts(summary: ReflectionSummary): Array<{ type: ReflectionChangeType; n: number }> {
  if (reflectionRewound(summary)) return []
  return (['M', 'A', 'D'] as const).filter((type) => summary.counts[type] > 0).map((type) => ({ type, n: summary.counts[type] }))
}

/** The summary as one text, its change types included (the tooltip). */
export function reflectionSummaryText(summary: ReflectionSummary, t: (key: string, params: { n: number }) => string): string {
  return [reflectionSummaryWords(summary, t), ...reflectionKindCounts(summary).map(({ type, n }) => `${type}${n}`)].join(' ')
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
