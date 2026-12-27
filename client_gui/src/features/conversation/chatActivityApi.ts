import { getRequest, postRequest, type BackgroundReadOption } from '@shared/api'
import { chatErrorActivity, isChatErrorCode, type ChatErrorRecord } from './chatErrors'
import { API, call, clientCheckFailure, nullableNumber, textOrNull } from './apiRequest'
import type {
  ActivityAnchor,
  AttachmentRequestActivity,
  CaseSelfCheckActivity,
  CaseSelfCheckStatus,
  CommandDecision,
  CommandRejectedBy,
  CommandRequestActivity,
  CommandRunActivity,
  CommandStatus,
  ConversationActivity,
  ConversationAttachmentConflict,
  ConversationAttachmentGroup,
  ConversationAttachmentRequest,
  ConversationEvidenceDeleteBulk,
  ConversationEvidenceDeleteGroup,
  ConversationEvidenceDeleteRequest,
  EvidenceDeleteRequestActivity,
  RunFileDiff,
  RunFileDiffSide,
  WorkChangeActivity,
  WorkChangeFile,
} from './types'

export type { BackgroundReadOption }

// ── Command requests / run changes ─────────────────────────────────
interface RawAnchor {
  anchor_seq?: number | null
  anchor_position?: string | null
  anchor_state?: string | null
}

export interface RawCommand extends RawAnchor {
  request_id: string
  ai_run_id?: string | null
  command?: string | null
  program?: string | null
  args?: string[] | null
  cwd?: string | null
  status?: string | null
  error_code?: string | null
  rejected_by?: string | null
  exit_code?: number | null
  timed_out?: boolean | null
  duration_ms?: number | null
  started_at?: string | null
  stdout_tail?: string | null
  stderr_tail?: string | null
  stdout_truncated?: boolean | null
  stderr_truncated?: boolean | null
  created_at?: string | null
}

export interface RawRunChange extends RawAnchor {
  run_id: string
  files_changed?: number | null
  insertions?: number | null
  deletions?: number | null
  files?: Array<{ path?: string; status?: string | null; insertions?: number | null; deletions?: number | null }> | null
  run_finished_at?: string | null
  created_at?: string | null
}

const COMMAND_STATUSES: readonly CommandStatus[] = [
  'pending_approval',
  'approved',
  'running',
  'succeeded',
  'failed',
  'timed_out',
  'cancelled',
  'rejected',
]

function toAnchor(raw: RawAnchor): ActivityAnchor {
  const position = raw.anchor_position === 'before' || raw.anchor_position === 'after' ? raw.anchor_position : null
  const state =
    raw.anchor_state === 'reply' || raw.anchor_state === 'run_start' || raw.anchor_state === 'ambiguous' || raw.anchor_state === 'unresolved'
      ? raw.anchor_state
      : null
  const seq = nullableNumber(raw.anchor_seq)
  // A half-placed anchor is no placement: the timeline keeps it with the unplaced ones.
  return seq != null && position ? { seq, position, state } : { seq: null, position: null, state }
}

export function toCommand(raw: RawCommand): CommandRequestActivity {
  // An unknown status is shown as failed rather than as something the user can still act on.
  const state = COMMAND_STATUSES.find((s) => s === raw.status) ?? 'failed'
  const rejectedBy: CommandRejectedBy | null = raw.rejected_by === 'policy' || raw.rejected_by === 'user' ? raw.rejected_by : null
  const command = raw.command || [raw.program, ...(raw.args ?? [])].filter(Boolean).join(' ')
  return {
    kind: 'command',
    id: raw.request_id,
    runId: raw.ai_run_id ?? null,
    createdAt: raw.created_at ?? null,
    command,
    cwd: raw.cwd ?? null,
    state,
    errorCode: raw.error_code ?? null,
    rejectedBy: state === 'rejected' ? rejectedBy : null,
    exitCode: nullableNumber(raw.exit_code),
    timedOut: Boolean(raw.timed_out),
    durationMs: nullableNumber(raw.duration_ms),
    startedAt: raw.started_at ?? null,
    stdout: typeof raw.stdout_tail === 'string' ? raw.stdout_tail : null,
    stderr: typeof raw.stderr_tail === 'string' ? raw.stderr_tail : null,
    stdoutTruncated: Boolean(raw.stdout_truncated),
    stderrTruncated: Boolean(raw.stderr_truncated),
    anchor: toAnchor(raw),
  }
}

/** `GET /chat-activity` `command_runs` -> one count per run (none when an older server sends no key). */
export function toCommandRuns(value: unknown): CommandRunActivity[] {
  return (Array.isArray(value) ? value : []).flatMap((raw) => {
    const row = rec(raw)
    const runId = txt(row.run_id)
    const total = nonNegative(row.total)
    if (!runId || !total) return []
    const sent = rec(row.counts)
    const counts: CommandRunActivity['counts'] = {}
    for (const status of COMMAND_STATUSES) {
      const count = nonNegative(sent[status])
      if (count) counts[status] = count
    }
    return [{ kind: 'command_run' as const, id: `command_run:${runId}`, runId, createdAt: txt(row.created_at), total, counts, anchor: toAnchor(row as RawAnchor) }]
  })
}

function toCommands(value: RawCommand[] | null | undefined): CommandRequestActivity[] {
  return (value ?? []).filter((c) => c && typeof c.request_id === 'string').map(toCommand)
}

export function toRunChange(raw: RawRunChange): WorkChangeActivity {
  const files: WorkChangeFile[] = (raw.files ?? [])
    .filter((f) => f && typeof f.path === 'string' && f.path)
    .map((f) => ({
      path: f.path as string,
      status: f.status ?? null,
      insertions: nullableNumber(f.insertions),
      deletions: nullableNumber(f.deletions),
    }))
  return {
    kind: 'change',
    id: raw.run_id,
    runId: raw.run_id,
    createdAt: raw.created_at ?? raw.run_finished_at ?? null,
    files,
    filesChanged: nullableNumber(raw.files_changed) ?? files.length,
    insertions: nullableNumber(raw.insertions),
    deletions: nullableNumber(raw.deletions),
    anchor: toAnchor(raw),
  }
}

// ── AI attachment upload requests in the chat ──────────────
type RawRecord = Record<string, unknown>
const rec = (value: unknown): RawRecord => (value && typeof value === 'object' && !Array.isArray(value) ? (value as RawRecord) : {})
const txt = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const nonNegative = (value: unknown): number | null => (typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null)

function toAttachmentConflict(raw: unknown): ConversationAttachmentConflict | null {
  const row = rec(raw)
  const docId = txt(row.doc_id)
  const filename = txt(row.filename)
  if (!docId || !filename) return null
  return { docId, filename, caseOnly: row.case_only === true, size: nonNegative(row.size) ?? 0, sha256: txt(row.content_sha256) }
}

/** One request of `GET /chat-activity` `attachments[].requests`; null without an id or a name. */
export function toAttachmentRequest(raw: unknown): ConversationAttachmentRequest | null {
  const row = rec(raw)
  const id = txt(row.request_id)
  const filename = txt(row.filename)
  if (!id || !filename) return null
  const decision = txt(row.decision)
  const preview = txt(row.preview)
  return {
    id,
    origin: txt(row.origin) ?? 'chat',
    status: txt(row.status) ?? 'pending',
    projectId: txt(row.project_id),
    flowId: txt(row.flow_id),
    nodeKey: txt(row.node_key),
    targetDocId: txt(row.target_doc_id),
    targetTitle: txt(row.target_title),
    runId: txt(row.ai_run_id),
    providerName: txt(row.provider_name),
    filename,
    originalFilename: txt(row.original_filename),
    size: nonNegative(row.size) ?? 0,
    contentType: txt(row.content_type),
    sha256: txt(row.content_sha256),
    note: txt(row.note),
    decision: decision === 'keep_both' || decision === 'overwrite' ? decision : null,
    decidedBy: txt(row.decided_by),
    decidedAt: txt(row.decided_at),
    finalDocId: txt(row.final_doc_id),
    finalFilename: txt(row.final_filename),
    errorCode: txt(row.error_code),
    expiresAt: txt(row.expires_at),
    createdAt: txt(row.created_at),
    preview: preview === 'image' ? 'image' : preview === 'text' ? 'text' : null,
    conflict: toAttachmentConflict(row.conflict),
  }
}

/** `GET /chat-activity` `attachments` -> one group per run. */
export function toAttachmentGroups(value: unknown): ConversationAttachmentGroup[] {
  return (Array.isArray(value) ? value : []).flatMap((raw) => {
    const row = rec(raw)
    const id = txt(row.id)
    if (!id) return []
    const position = txt(row.anchor_position)
    const seq = row.anchor_seq
    return [{
      id,
      runId: txt(row.run_id),
      anchorSeq: typeof seq === 'number' && Number.isInteger(seq) ? seq : null,
      anchorPosition: position === 'before' || position === 'after' ? position : null,
      anchorState: txt(row.anchor_state),
      createdAt: txt(row.created_at),
      pending: nonNegative(row.pending) ?? 0,
      requests: (Array.isArray(row.requests) ? row.requests : []).flatMap((r) => toAttachmentRequest(r) ?? []),
    }]
  })
}

/** one run's attachment upload requests -> one timeline block. */
export function toAttachmentActivity(group: ConversationAttachmentGroup): AttachmentRequestActivity {
  return {
    kind: 'attachments',
    id: `attachments:${group.id}`,
    runId: group.runId,
    createdAt: group.createdAt,
    pending: group.pending,
    requests: group.requests,
    anchor: toAnchor({ anchor_seq: group.anchorSeq, anchor_position: group.anchorPosition, anchor_state: group.anchorState }),
  }
}

// ── Chat AI test evidence delete requests ──────────────
/** One request of `GET /chat-activity` `evidence_deletes[].requests`; null without an id or a name. */
export function toEvidenceDeleteRequest(raw: unknown): ConversationEvidenceDeleteRequest | null {
  const row = rec(raw)
  const id = txt(row.request_id)
  const filename = txt(row.filename)
  if (!id || !filename) return null
  const preview = txt(row.preview)
  return {
    id,
    status: txt(row.status) ?? 'pending',
    tsDocId: txt(row.ts_doc_id),
    cardName: txt(row.card_name),
    caseId: txt(row.case_id),
    attempt: nonNegative(row.attempt),
    kind: txt(row.kind),
    key: txt(row.key),
    filename,
    size: nonNegative(row.size) ?? 0,
    contentType: txt(row.content_type),
    preview: preview === 'image' ? 'image' : preview === 'text' ? 'text' : null,
    inReport: row.in_report === true,
    note: txt(row.note),
    providerName: txt(row.provider_name),
    runId: txt(row.ai_run_id),
    resultCode: txt(row.result_code),
    decidedBy: txt(row.decided_by),
    decidedAt: txt(row.decided_at),
    expiresAt: txt(row.expires_at),
    createdAt: txt(row.created_at),
  }
}

/** A block's `bulk`: the latest bulk delete / reject the server carries out; null without one. */
export function toEvidenceDeleteBulk(raw: unknown): ConversationEvidenceDeleteBulk | null {
  const row = rec(raw)
  const id = txt(row.bulk_id)
  const decision = txt(row.decision)
  if (!id || (decision !== 'delete' && decision !== 'reject')) return null
  return {
    id,
    decision,
    running: row.state === 'running',
    total: nonNegative(row.total) ?? 0,
    processed: nonNegative(row.processed) ?? 0,
    done: nonNegative(row.done) ?? 0,
    skipped: nonNegative(row.skipped) ?? 0,
    failed: nonNegative(row.failed) ?? 0,
  }
}

/** `GET /chat-activity` `evidence_deletes` -> one group per run (none when the server sends no key). */
export function toEvidenceDeleteGroups(value: unknown): ConversationEvidenceDeleteGroup[] {
  return (Array.isArray(value) ? value : []).flatMap((raw) => {
    const row = rec(raw)
    const id = txt(row.id)
    if (!id) return []
    const position = txt(row.anchor_position)
    const seq = row.anchor_seq
    return [{
      id,
      runId: txt(row.run_id),
      anchorSeq: typeof seq === 'number' && Number.isInteger(seq) ? seq : null,
      anchorPosition: position === 'before' || position === 'after' ? position : null,
      anchorState: txt(row.anchor_state),
      createdAt: txt(row.created_at),
      pending: nonNegative(row.pending) ?? 0,
      requests: (Array.isArray(row.requests) ? row.requests : []).flatMap((r) => toEvidenceDeleteRequest(r) ?? []),
      bulk: toEvidenceDeleteBulk(row.bulk),
    }]
  })
}

/** one run's evidence delete requests -> one timeline block. */
export function toEvidenceDeleteActivity(group: ConversationEvidenceDeleteGroup): EvidenceDeleteRequestActivity {
  return {
    kind: 'evidence_deletes',
    id: `evidence_deletes:${group.id}`,
    runId: group.runId,
    createdAt: group.createdAt,
    pending: group.pending,
    requests: group.requests,
    bulk: group.bulk ?? null,
    anchor: toAnchor({ anchor_seq: group.anchorSeq, anchor_position: group.anchorPosition, anchor_state: group.anchorState }),
  }
}

const SELF_CHECK_STATUSES: readonly CaseSelfCheckStatus[] = ['pending', 'approved', 'rejected', 'cancelled']

/** `GET /chat-activity` `case_self_checks` -> one block per request; a request with an unknown status is left out. */
export function toCaseSelfChecks(value: unknown): CaseSelfCheckActivity[] {
  return (Array.isArray(value) ? value : []).flatMap((raw) => {
    const row = rec(raw)
    const id = txt(row.request_id)
    const status = SELF_CHECK_STATUSES.find((known) => known === row.status)
    if (!id || !status) return []
    return [{
      kind: 'case_self_check' as const,
      id,
      runId: txt(row.ai_run_id),
      createdAt: txt(row.created_at),
      providerName: txt(row.provider_name),
      status,
      autoApproved: row.auto_approved === true,
      cases: (Array.isArray(row.cases) ? row.cases : []).flatMap((item) => {
        const one = rec(item)
        const caseId = txt(one.case_id)
        const verdict = one.verdict === 'pass' || one.verdict === 'fail' ? one.verdict : null
        return caseId ? [{ caseId, label: txt(one.case_label) ?? caseId, verdict }] : []
      }),
      anchor: toAnchor(row as RawAnchor),
    }]
  })
}

/** Approves or rejects one self-check request; the block is read again afterwards. */
export async function decideCaseSelfCheck(requestId: string, decision: CommandDecision): Promise<void> {
  await call(() => postRequest<unknown>(`${API}/case-self-checks/${encodeURIComponent(requestId)}/decision`, { decision }))
}

/**
 * Command counts per run, commands, run changes, attachment, evidence delete and self-check requests of one CH, each with its
 * server anchor (reconciled server-side). The counts come first: they name every run, the oldest first.
 * `background`: a timer read the person did not start (shared/api BackgroundReadOption).
 */
export async function fetchActivities(chatId: string, options: BackgroundReadOption = {}): Promise<ConversationActivity[]> {
  const data = await call(
    () =>
      getRequest<{ command_runs?: unknown; commands?: RawCommand[] | null; changes?: RawRunChange[] | null; attachments?: unknown; evidence_deletes?: unknown; case_self_checks?: unknown; errors?: unknown }>(
        `${API}/chat-activity/${encodeURIComponent(chatId)}`,
        {},
        { background: options.background === true },
      ),
  )
  const commandRuns = toCommandRuns(data?.command_runs)
  const commands = toCommands(data?.commands)
  const changes = (data?.changes ?? []).filter((c) => c && typeof c.run_id === 'string').map(toRunChange)
  const attachments = toAttachmentGroups(data?.attachments).map(toAttachmentActivity)
  const evidenceDeletes = toEvidenceDeleteGroups(data?.evidence_deletes).map(toEvidenceDeleteActivity)
  const selfChecks = toCaseSelfChecks(data?.case_self_checks)
  const errors = toChatErrorRecords(data?.errors).map((record) => chatErrorActivity(chatId, record))
  return [...commandRuns, ...commands, ...changes, ...attachments, ...evidenceDeletes, ...selfChecks, ...errors]
}

/** The commands of one AI run of the chat, the oldest first, also the ones the activity read leaves out. */
export async function fetchRunCommands(chatId: string, runId: string): Promise<CommandRequestActivity[]> {
  const data = await call(
    () => getRequest<{ commands?: RawCommand[] | null }>(`${API}/chat-activity/${encodeURIComponent(chatId)}`, { run_id: runId }),
  )
  return toCommands(data?.commands)
}

/** B: the user's recorded chat errors of the activity read (an older server sends none). */
export function toChatErrorRecords(value: unknown): ChatErrorRecord[] {
  if (!Array.isArray(value)) return []
  const out: ChatErrorRecord[] = []
  for (const raw of value as Array<Record<string, unknown> | null>) {
    const id = textOrNull(raw?.id)
    const code = textOrNull(raw?.code)
    const occurredAt = textOrNull(raw?.occurred_at)
    if (!id || !code || !isChatErrorCode(code) || !occurredAt) continue
    out.push({ id, code, occurredAt, message: typeof raw?.message === 'string' ? raw.message : '' })
  }
  return out
}

/** B: stores one refused request of this chat in its history (idempotent on the record id). */
export async function recordChatError(chatId: string, record: ChatErrorRecord): Promise<void> {
  await call(() => postRequest<unknown>(`${API}/chat-activity/${encodeURIComponent(chatId)}/errors`, {
    id: record.id, code: record.code, message: record.message, occurred_at: record.occurredAt,
  }))
}

/** The decision body carries the decision only — no group / doc id. */
export async function decideCommand(_chatId: string, commandId: string, decision: CommandDecision): Promise<CommandRequestActivity> {
  const data = await call(
    () => postRequest<{ request?: RawCommand | null }>(`${API}/chat-commands/${encodeURIComponent(commandId)}/decision`, { decision }),
  )
  if (!data?.request?.request_id) throw clientCheckFailure()
  return toCommand(data.request)
}

function toDiffSide(raw: Partial<RunFileDiffSide> | null | undefined): RunFileDiffSide {
  return {
    exists: Boolean(raw?.exists),
    binary: Boolean(raw?.binary),
    truncated: Boolean(raw?.truncated),
    size: Number(raw?.size) || 0,
    content: typeof raw?.content === 'string' ? raw.content : null,
  }
}

/** Run start / run end content of one changed path, from the trees the server stored. */
export async function fetchRunFileDiff(chatId: string, runId: string, path: string): Promise<RunFileDiff> {
  const data = await call(
    () =>
      getRequest<{ data?: { path?: string; status?: string; old?: RunFileDiffSide; new?: RunFileDiffSide } | null }>(
        `${API}/chat-activity/${encodeURIComponent(chatId)}/runs/${encodeURIComponent(runId)}/diff`,
        { path },
      ),
  )
  const body = data?.data
  return { runId, path: body?.path || path, status: body?.status || 'M', old: toDiffSide(body?.old), new: toDiffSide(body?.new) }
}
