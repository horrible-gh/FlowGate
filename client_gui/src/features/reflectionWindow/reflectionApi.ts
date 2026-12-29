// the Commit reflection (commit reflection) reads of one card — read-only, user JWT, the server's Graph envelope.
// Server: F99 "Create commit reflection·Save·Lookup" (flowgate.delivery.report.reflection.routes). Nothing here writes: the server
// has no POST / PUT / PATCH / DELETE for reflections, and neither does this file.
//
//   summary    GET …/flows/{flow_id}/nodes/{node_key}/reflections/summary
//   list       GET …/reflections                                 { summary, commits: [{ …, files: [...] }] }
//   file       GET …/reflections/files/{file_id}                 { file: { before / after: { exists, size, text, truncated } } }
//   download   GET …/reflections/files/{file_id}/{before|after}/download     one side as an attachment
//   zip        GET …/reflections/zip                             the whole card
import { downloadBlobRequest, getRequest } from '@shared/api'

const API = '/api/v1'

type Raw = Record<string, unknown>

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const count = (value: unknown): number => (typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0)
const record = (value: unknown): Raw => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : {})

export const REFLECTION_CHANGE_TYPES = ['M', 'A', 'D'] as const
export type ReflectionChangeType = (typeof REFLECTION_CHANGE_TYPES)[number]
export interface ReflectionCounts { readonly M: number; readonly A: number; readonly D: number }

/** The card's summary numbers. The work, merge, conflict and file numbers count only what is in the source now. */
export interface ReflectionSummary {
  /** Whether any of the card's commits is in the source now; null when the server cannot tell (or an older server). */
  readonly inSource: boolean | null
  /** Every listed commit, merges and rewound ones included (0: the card has no commit). */
  readonly commitCount: number
  /** The commits but the merges and the reverts. */
  readonly workCount: number
  /** The merges without a conflict, and those whose conflict was resolved. */
  readonly mergeCount: number
  readonly conflictCount: number
  /** The rewinds that took commits of the card out of the source. */
  readonly rewindCount: number
  /** Each path once over the whole card. */
  readonly fileCount: number
  readonly counts: ReflectionCounts
  /** Commits shown as "기록 안 됨" (their reflection could not be made). */
  readonly unrecordedCount: number
  /** False when the reflection store cannot be read: the list is then only what the server could still find. */
  readonly storeAvailable: boolean
}

export interface ReflectionSide { readonly exists: boolean; readonly size: number | null }
export interface ReflectionFile {
  readonly fileId: number
  readonly path: string
  /** False when `path` shows non-UTF-8 bytes as \xNN. */
  readonly pathUtf8: boolean
  readonly changeType: ReflectionChangeType
  readonly isBinary: boolean
  readonly before: ReflectionSide
  readonly after: ReflectionSide
  /** A merge's file the same as the card's work commit (listed there, not again under the merge). */
  readonly repeatsWork: boolean
}
export interface ReflectionCommit {
  readonly key: string
  readonly sha: string
  readonly short: string
  /** work | merge | conflict_resolution | revert — kept as sent so an unknown kind is still shown. */
  readonly kind: string
  readonly recorded: boolean
  readonly errorCode: string | null
  readonly subject: string | null
  /** The line a join's merge brought in and the last card of that line; null when the commit does not tell. */
  readonly lineNo: number | null
  readonly sourceNodeKey: string | null
  /** When a rewind took the commit out of the source; null when none did, and for a rewind's own commit. A rewind that
   *  moved the branch left no commit of its own: this is all that tells it. */
  readonly rewoundAt: string | null
  readonly createdAt: string | null
  readonly files: readonly ReflectionFile[]
  /** Files left out of the list because the work commit already lists them the same. */
  readonly repeatedFileCount: number
}
export interface ReflectionList { readonly summary: ReflectionSummary; readonly commits: readonly ReflectionCommit[] }

/** One side of a file: its text (UTF-8, the front part when truncated); null text = binary or empty. */
export interface ReflectionSideContent { readonly exists: boolean; readonly size: number | null; readonly text: string | null; readonly truncated: boolean }
export interface ReflectionFileContent {
  readonly fileId: number
  readonly path: string
  readonly changeType: ReflectionChangeType
  readonly isBinary: boolean
  readonly commitSha: string | null
  readonly commitKind: string | null
  readonly before: ReflectionSideContent
  readonly after: ReflectionSideContent
}

const base = (flowId: string, nodeKey: string) =>
  `${API}/flows/${encodeURIComponent(flowId)}/nodes/${encodeURIComponent(nodeKey)}/reflections`

const changeOf = (value: unknown): ReflectionChangeType => (REFLECTION_CHANGE_TYPES.find((type) => type === value) ?? 'M')

export function toReflectionSummary(raw: unknown): ReflectionSummary {
  const root = record(raw)
  const row = root.summary && typeof root.summary === 'object' ? record(root.summary) : root
  const counts = record(row.counts)
  return {
    inSource: typeof row.in_source === 'boolean' ? row.in_source : null,
    commitCount: count(row.commit_count),
    workCount: typeof row.work_count === 'number' ? count(row.work_count) : count(row.commit_count),
    mergeCount: count(row.merge_count),
    conflictCount: count(row.conflict_count),
    rewindCount: Array.isArray(row.rewinds) ? row.rewinds.length : 0,
    fileCount: count(row.file_count),
    counts: { M: count(counts.M), A: count(counts.A), D: count(counts.D) },
    unrecordedCount: count(row.unrecorded_count),
    storeAvailable: row.store_available !== false,
  }
}

const sideOf = (raw: unknown): ReflectionSide => {
  const row = record(raw)
  return { exists: row.exists === true, size: typeof row.size === 'number' ? row.size : null }
}

function toFile(raw: unknown): ReflectionFile | null {
  const row = record(raw)
  const fileId = row.file_id
  const path = text(row.path)
  if (typeof fileId !== 'number' || !path) return null
  return { fileId, path, pathUtf8: row.path_utf8 !== false, changeType: changeOf(row.change_type), isBinary: row.is_binary === true, before: sideOf(row.before), after: sideOf(row.after), repeatsWork: row.repeats_work === true }
}

export function toReflectionList(raw: unknown): ReflectionList {
  const commits = Array.isArray(record(raw).commits) ? (record(raw).commits as unknown[]) : []
  return {
    summary: toReflectionSummary(raw),
    commits: commits.flatMap((item, index) => {
      const row = record(item)
      const sha = text(row.commit_sha)
      if (!sha) return []
      const all = Array.isArray(row.files) ? row.files.flatMap((file) => toFile(file) ?? []) : []
      const files = all.filter((file) => !file.repeatsWork)
      return [{
        key: `${sha}:${index}`, sha, short: text(row.commit) ?? sha.slice(0, 7), kind: text(row.commit_kind) ?? 'work',
        recorded: row.recorded !== false && row.status !== 'unrecorded', errorCode: text(row.error_code),
        subject: text(row.subject), lineNo: count(row.line_no) || null, sourceNodeKey: text(row.source_node_key),
        rewoundAt: row.undoes === true ? null : text(row.removed_at), createdAt: text(row.created_at), files, repeatedFileCount: all.length - files.length,
      }]
    }),
  }
}

const contentSide = (raw: unknown): ReflectionSideContent => {
  const row = record(raw)
  return { exists: row.exists === true, size: typeof row.size === 'number' ? row.size : null, text: typeof row.text === 'string' ? row.text : null, truncated: row.truncated === true }
}

export function toReflectionFileContent(raw: unknown): ReflectionFileContent | null {
  const row = record(record(raw).file)
  const fileId = row.file_id
  const path = text(row.path)
  if (typeof fileId !== 'number' || !path) return null
  return { fileId, path, changeType: changeOf(row.change_type), isBinary: row.is_binary === true, commitSha: text(row.commit_sha), commitKind: text(row.commit_kind), before: contentSide(row.before), after: contentSide(row.after) }
}

export async function reflectionSummaryRead(flowId: string, nodeKey: string): Promise<ReflectionSummary> {
  return toReflectionSummary((await getRequest<unknown>(`${base(flowId, nodeKey)}/summary`)).data)
}

export async function reflectionListRead(flowId: string, nodeKey: string): Promise<ReflectionList> {
  return toReflectionList((await getRequest<unknown>(base(flowId, nodeKey))).data)
}

export async function reflectionFileRead(flowId: string, nodeKey: string, fileId: number): Promise<ReflectionFileContent> {
  const file = toReflectionFileContent((await getRequest<unknown>(`${base(flowId, nodeKey)}/files/${fileId}`)).data)
  if (!file) throw new Error('reflection_file_malformed')
  return file
}

/** The file name the server gave (`filename*=UTF-8''…` first), or null. */
export function reflectionDispositionName(disposition: string | null): string | null {
  if (!disposition) return null
  const star = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(disposition)
  if (star) {
    try { return decodeURIComponent(star[1].trim()) } catch { /* fall through to the plain name */ }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/.exec(disposition)
  return plain ? plain[1].trim() : null
}

/** Hands a downloaded blob to the browser's save (an object URL on a link; no new window). */
function save(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.rel = 'noopener'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(url), 0)
}

async function download(path: string, fallbackName: string): Promise<void> {
  const response = await downloadBlobRequest(path)
  const headers = (response.headers ?? {}) as Record<string, unknown>
  const disposition = headers['content-disposition']
  save(response.data, reflectionDispositionName(typeof disposition === 'string' ? disposition : null) ?? fallbackName)
}

/** One side of one file (`before` | `after`); an empty side is refused by the server (404). */
export function reflectionFileDownload(flowId: string, nodeKey: string, fileId: number, side: 'before' | 'after', fallbackName: string): Promise<void> {
  return download(`${base(flowId, nodeKey)}/files/${fileId}/${side}/download`, fallbackName)
}

/** The whole card as one zip. */
export function reflectionZipDownload(flowId: string, nodeKey: string): Promise<void> {
  return download(`${base(flowId, nodeKey)}/zip`, `reflections-${nodeKey}.zip`)
}
