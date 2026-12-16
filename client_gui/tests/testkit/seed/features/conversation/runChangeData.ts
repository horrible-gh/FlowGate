// Run change activities, stored file diffs and ready view states shared by the run change window specs.
import type { OpenFileDiff } from '@/features/conversation/changeDiff'
import type { RunFileDiff, WorkChangeActivity } from '@/features/conversation/types'

export const CHANGE_CHAT = 'p.m.0001.0002-CH'
export const OTHER_CHAT = 'p.m.0001.0004-CH'
export const PATH_A = 'src/a.ts'
export const PATH_B = 'src/b.ts'

/** `line 1` to `line n`, one per line, without a final newline. */
export function numberedLines(count: number): string {
  return Array.from({ length: count }, (_, i) => `line ${i + 1}`).join('\n')
}

/** The stored start and end text of one run change file; `null` is a side the file does not have. */
export function storedDiff(oldText: string | null, newText: string | null, path = 'a.ts', runId = 'R1'): RunFileDiff {
  return {
    runId,
    path,
    status: oldText === null ? 'A' : newText === null ? 'D' : 'M',
    old: { exists: oldText !== null, content: oldText, binary: false, truncated: false, size: oldText?.length ?? 0 },
    new: { exists: newText !== null, content: newText, binary: false, truncated: false, size: newText?.length ?? 0 },
  }
}

/** A modified file whose old text is `old\n` and whose new text is `text`. */
export function replacedDiff(runId = 'R1', path = PATH_A, text = 'new\n'): RunFileDiff {
  return storedDiff('old\n', text, path, runId)
}

/** The state of a diff the change window has read. */
export function readyDiff(diff: RunFileDiff): OpenFileDiff {
  return { runId: diff.runId, path: diff.path, status: 'ready', diff, error: null }
}

/** A run change card: every file modified by one insertion and one deletion, anchored after the reply `seq`. */
export function changeActivity(runId = 'R1', paths: string[] = [PATH_A, PATH_B], seq = 6): WorkChangeActivity {
  return {
    kind: 'change',
    id: runId,
    runId,
    createdAt: null,
    files: paths.map((path) => ({ path, status: 'M', insertions: 1, deletions: 1 })),
    filesChanged: paths.length,
    insertions: paths.length,
    deletions: paths.length,
    anchor: { seq, position: 'after', state: 'reply' },
  }
}
