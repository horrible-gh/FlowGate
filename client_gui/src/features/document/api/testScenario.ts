// The test card scenario API (the case window's only API). Every name starts with `testScenario`.
//
//   card        GET  /api/v1/flows/{flow_id}/nodes/{node_key}/test-scenario -> { scenario | null }
//               POST same                                                  -> { created, scenario } (secures it with its anchor document)
//   scenario    GET  /api/v1/test-scenarios/{id}             -> { scenario, change_seq, cases[{…case, current}], removed_case_count, approval }
//               GET  /api/v1/test-scenarios/{id}/removed-cases -> { cases[] } (the removed ones, read only)
//   cases       POST /api/v1/test-scenarios/{id}/cases       { cases, idempotency_key }
//               GET  /api/v1/test-cases/{case_id}            -> { case, current }
//               GET  …/versions · …/runs · …/reviews (testScenarioCaseReviews) · …/evidence · …/remarks
//               PATCH /api/v1/test-cases/{case_id}           { fields…, expected_definition_version }
//               POST /api/v1/test-cases/{case_id}/remove · …/remarks
//   runs        POST /api/v1/test-scenarios/{id}/runs        { case_ids | open_cases: true, idempotency_key }
//               POST /api/v1/test-cases/{case_id}/runs       { idempotency_key }
//               POST /api/v1/test-cases/{case_id}/result     { state: broken, broken_reason, idempotency_key } (a code case, by a person)
//               POST /api/v1/test-case-runs/{exec_id}/result { state, outcome, skip_reason, broken_reason, actual, idempotency_key }
//               POST /api/v1/test-case-runs/{exec_id}/cancel
//   evidence    GET  /api/v1/test-case-evidence/{id}/download · …/preview · POST …/delete-request (a person decides it)
//               POST /api/v1/test-case-runs/{exec_id}/evidence  multipart { file, kind, idempotency_key }
//   reviews     POST /api/v1/test-scenarios/{id}/reviews     { results: [{ case_id, exec_id | null, verdict, note }] }
//   remarks     PATCH /api/v1/test-case-remarks/{remark_id}  { state }
//
// Refusals are `{ error: <code>, … }` with the HTTP status; they are thrown as they are (testScenarioErrorOf reads them).
import { downloadBlobRequest, getRequest, patchRequest, postFormRequest, postRequest } from '@shared/api'

const API = '/api/v1'
type Raw = Record<string, unknown>
const record = (value: unknown): Raw => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : {})
const list = (value: unknown): Raw[] => (Array.isArray(value) ? value.map(record) : [])
const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const count = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null)
const enc = encodeURIComponent

export type TestScenarioRunState = 'not_run' | 'running' | 'done' | 'broken' | 'skipped' | 'rerun_needed' | 'cancelled'
export type TestScenarioRerunReason = 'definition_changed' | 'source_changed' | 'source_unverifiable'
export type TestScenarioReviewResult = 'pass' | 'fail' | 'fail_no_run' | 'waiting' | 'unreviewed'

export interface TestScenarioSummary {
  scenarioId: string; anchorDocId: string | null; title: string; changeSeq: number; approvedSnapshotId: string | null
}
export interface TestScenarioRun {
  execId: string; caseId: string; definitionVersion: number; actorKind: string; actorName: string | null
  state: TestScenarioRunState; outcome: 'pass' | 'fail' | null; brokenReason: string | null; skipReason: string | null
  actual: string | null; exitCode: number | null; sourceCommit: string | null; sourceDirty: boolean
  startedAt: string | null; finishedAt: string | null; evidence: TestScenarioEvidence[]
  /** Moved over from a record of the document era. */
  legacy: boolean
}
export interface TestScenarioReview {
  reviewId: string; caseId: string; execId: string | null; definitionVersion: number; verdict: 'pass' | 'fail'
  note: string | null; reviewerKind: string; reviewerName: string | null; createdAt: string | null; legacy: boolean
}
export interface TestScenarioEvidence {
  evidenceId: string; execId: string | null; kind: string; createdByKind: string; state: string; createdAt: string | null
}
export interface TestScenarioCurrent {
  runState: TestScenarioRunState; rerunReason: TestScenarioRerunReason | null; outcome: 'pass' | 'fail' | null
  execId: string | null; reviewResult: TestScenarioReviewResult; review: TestScenarioReview | null
  previousReview: TestScenarioReview | null; previousRun: TestScenarioRun | null; basisState: string | null
  /** The case passes now after an earlier fail and a change of the source besides its tests (`reviewResult` stays `pass`). */
  passedAfterFix: boolean
  /** 실시 shows as broken: the run is, or the verdict now is a fail. `runState` stays what was recorded. */
  leftBroken: boolean
  /** The case failed or was broken before and was carried out again. */
  retested: boolean
}
/** A case's definition (what a change raises the definition version for) and its display fields. */
export interface TestScenarioCaseFields {
  title: string; content: string; procedure: string; expected: string; checkMethod: 'code' | 'manual'
  checker: 'ai' | 'human' | 'external' | null; runCommand: string; runCwd: string; automationRef: string
  timeoutSec: number | null; required: boolean
}
export interface TestScenarioCase extends TestScenarioCaseFields {
  caseId: string; caseLabel: string; orderNo: number; definitionVersion: number; state: 'active' | 'removed'
  removedAt: string | null; current: TestScenarioCurrent | null
}
export interface TestScenarioApproval {
  snapshotId: string; approvalKind: string; approvedAt: string | null; approvedBy: string | null; changedSince: string[]
}
export interface TestScenarioView {
  scenario: TestScenarioSummary; changeSeq: number; cases: TestScenarioCase[]; removedCaseCount: number
  approval: TestScenarioApproval | null
}
export interface TestScenarioVersion {
  definitionVersion: number; changedBy: string | null; changedAt: string | null; changeNote: string | null
  sourceRevision: { first: number | null; last: number | null } | null; restored: boolean
}
export interface TestScenarioRemark {
  remarkId: string; text: string; state: 'open' | 'resolved'; authorKind: string; authorName: string; createdAt: string | null
  phase: string | null; aiReply: string | null; resolvedBy: string | null
}
export interface TestScenarioCaseHistory {
  versions: TestScenarioVersion[]; runs: TestScenarioRun[]; reviews: TestScenarioReview[]
  unboundEvidence: TestScenarioEvidence[]; remarks: TestScenarioRemark[]
}
export interface TestScenarioResultEntry {
  state: 'done' | 'broken' | 'skipped'; outcome?: 'pass' | 'fail'; reason?: string; actual?: string
}
export interface TestScenarioError { status: number | null; code: string | null }

function toTestScenarioSummary(raw: unknown): TestScenarioSummary | null {
  const row = record(raw), scenarioId = text(row.scenario_id)
  if (!scenarioId) return null
  return { scenarioId, anchorDocId: text(row.anchor_doc_id), title: text(row.title) ?? '', changeSeq: count(row.change_seq) ?? 0,
    approvedSnapshotId: text(row.approved_snapshot_id) }
}
function toTestScenarioEvidence(raw: unknown): TestScenarioEvidence {
  const row = record(raw)
  return { evidenceId: text(row.evidence_id) ?? '', execId: text(row.exec_id), kind: text(row.kind) ?? 'file',
    createdByKind: text(row.created_by_kind) ?? '', state: text(row.state) ?? 'active', createdAt: text(row.created_at) }
}
function toTestScenarioRun(raw: unknown): TestScenarioRun {
  const row = record(raw), outcome = row.outcome === 'pass' || row.outcome === 'fail' ? row.outcome : null
  return { execId: text(row.exec_id) ?? '', caseId: text(row.case_id) ?? '', definitionVersion: count(row.definition_version) ?? 1,
    actorKind: text(row.actor_kind) ?? '', actorName: text(row.actor_name), state: (text(row.state) ?? 'running') as TestScenarioRunState,
    outcome, brokenReason: text(row.broken_reason), skipReason: text(row.skip_reason), actual: text(row.actual),
    exitCode: count(row.exit_code), sourceCommit: text(row.source_commit), sourceDirty: !!row.source_dirty,
    startedAt: text(row.started_at), finishedAt: text(row.finished_at), evidence: list(row.evidence).map(toTestScenarioEvidence),
    legacy: !!row.legacy_record }
}
function toTestScenarioReview(raw: unknown): TestScenarioReview {
  const row = record(raw)
  return { reviewId: text(row.review_id) ?? '', caseId: text(row.case_id) ?? '', execId: text(row.exec_id),
    definitionVersion: count(row.definition_version) ?? 1, verdict: row.verdict === 'pass' ? 'pass' : 'fail', note: text(row.note),
    reviewerKind: text(row.reviewer_kind) ?? '', reviewerName: text(row.reviewer_name), createdAt: text(row.created_at),
    legacy: !!row.legacy_record }
}
function toCurrent(raw: unknown): TestScenarioCurrent | null {
  const row = record(raw)
  if (!text(row.run_state)) return null
  const review = row.review ? toTestScenarioReview(row.review) : null
  return { runState: row.run_state as TestScenarioRunState, rerunReason: (text(row.rerun_reason) as TestScenarioRerunReason | null),
    outcome: row.outcome === 'pass' || row.outcome === 'fail' ? row.outcome : null, execId: text(row.exec_id),
    reviewResult: (text(row.review_result) ?? 'unreviewed') as TestScenarioReviewResult, review,
    previousReview: row.previous_review ? toTestScenarioReview(row.previous_review) : null,
    previousRun: row.previous_run ? toTestScenarioRun(row.previous_run) : null, basisState: text(row.basis_state),
    passedAfterFix: row.passed_after_fix === true, leftBroken: row.left_broken === true, retested: row.retested === true }
}
export function toTestScenarioCase(raw: unknown, current?: unknown): TestScenarioCase {
  const row = record(raw), checkMethod = row.check_method === 'code' ? 'code' : 'manual'
  const checker = row.checker === 'ai' || row.checker === 'human' || row.checker === 'external' ? row.checker : null
  return { caseId: text(row.case_id) ?? '', caseLabel: text(row.case_label) ?? '', orderNo: count(row.order_no) ?? 0,
    title: typeof row.title === 'string' ? row.title : '', content: typeof row.content === 'string' ? row.content : '',
    procedure: typeof row.case_procedure === 'string' ? row.case_procedure : '', expected: typeof row.expected === 'string' ? row.expected : '',
    checkMethod, checker, runCommand: text(row.run_command) ?? '', runCwd: text(row.run_cwd) ?? '', automationRef: text(row.automation_ref) ?? '',
    timeoutSec: count(row.timeout_sec), required: !!row.required, definitionVersion: count(row.definition_version) ?? 1,
    state: row.state === 'removed' ? 'removed' : 'active', removedAt: text(row.removed_at), current: toCurrent(current ?? row.current) }
}
function toTestScenarioApproval(raw: unknown): TestScenarioApproval | null {
  const row = record(raw), snapshotId = text(row.snapshot_id)
  if (!snapshotId) return null
  return { snapshotId, approvalKind: text(row.approval_kind) ?? '', approvedAt: text(row.approved_at), approvedBy: text(row.approved_by),
    changedSince: Array.isArray(row.changed_since) ? row.changed_since.filter((id): id is string => typeof id === 'string') : [] }
}
function toTestScenarioView(raw: unknown): TestScenarioView | null {
  const row = record(raw), scenario = toTestScenarioSummary(row.scenario)
  if (!scenario) return null
  const cases = list(row.cases).map((item) => toTestScenarioCase(item)).sort((a, b) => a.orderNo - b.orderNo)
  return { scenario, changeSeq: count(row.change_seq) ?? scenario.changeSeq, cases, removedCaseCount: count(row.removed_case_count) ?? 0,
    approval: toTestScenarioApproval(row.approval) }
}
function toVersion(raw: unknown): TestScenarioVersion {
  const row = record(raw), span = Array.isArray(row.source_revision) ? row.source_revision : null
  const source = row.source_revision ? record(row.source_revision) : null
  const first = span ? count(span[0]) : source ? count(source.first) ?? count(source.first_revision) ?? count(source.from) : null
  const last = span ? count(span[span.length - 1]) : source ? count(source.last) ?? count(source.last_revision) ?? count(source.to) : null
  return { definitionVersion: count(row.definition_version) ?? 1, changedBy: text(row.changed_by), changedAt: text(row.changed_at),
    changeNote: text(row.change_note), sourceRevision: span || source ? { first, last } : null, restored: row.restored !== false && row.restored !== 0 }
}
function toRemark(raw: unknown): TestScenarioRemark {
  const row = record(raw), author = record(row.author)
  return { remarkId: text(row.remark_id) ?? '', text: typeof row.text === 'string' ? row.text : '', state: row.state === 'resolved' ? 'resolved' : 'open',
    authorKind: text(author.kind) ?? '', authorName: text(author.name) ?? '', createdAt: text(row.created_at),
    phase: text(row.phase), aiReply: text(row.ai_reply), resolvedBy: text(row.resolved_by) }
}

/** The refusal of a scenario call: its HTTP status and the server's `error` code (null when the server never answered). */
export function testScenarioErrorOf(error: unknown): TestScenarioError {
  const response = record(record(error).response), data = record(response.data)
  const nested = record(data.error)
  return { status: count(response.status), code: text(data.error) ?? text(nested.code) }
}
/** One idempotency key per press: a retried request carries the same key, another press a new one. */
export function testScenarioKey(): string {
  const random = globalThis.crypto?.randomUUID?.()
  return random ?? `k${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`
}

export async function testScenarioOfCard(flowId: string, nodeKey: string): Promise<TestScenarioSummary | null> {
  const response = await getRequest<unknown>(`${API}/flows/${enc(flowId)}/nodes/${enc(nodeKey)}/test-scenario`)
  return toTestScenarioSummary(record(response.data).scenario)
}
export async function testScenarioEnsure(flowId: string, nodeKey: string): Promise<TestScenarioSummary | null> {
  const response = await postRequest<unknown>(`${API}/flows/${enc(flowId)}/nodes/${enc(nodeKey)}/test-scenario`, {})
  return toTestScenarioSummary(record(response.data).scenario)
}
export async function testScenarioRead(scenarioId: string): Promise<TestScenarioView | null> {
  const response = await getRequest<unknown>(`${API}/test-scenarios/${enc(scenarioId)}`)
  return toTestScenarioView(response.data)
}
export async function testScenarioRemovedCases(scenarioId: string): Promise<TestScenarioCase[]> {
  const response = await getRequest<unknown>(`${API}/test-scenarios/${enc(scenarioId)}/removed-cases`)
  return list(record(response.data).cases).map((item) => toTestScenarioCase(item))
}
export async function testScenarioCaseRead(caseId: string): Promise<TestScenarioCase> {
  const response = await getRequest<unknown>(`${API}/test-cases/${enc(caseId)}`)
  const data = record(response.data)
  return toTestScenarioCase(data.case, data.current)
}
export async function testScenarioCaseRuns(caseId: string): Promise<TestScenarioRun[]> {
  const response = await getRequest<unknown>(`${API}/test-cases/${enc(caseId)}/runs`)
  return list(record(response.data).runs).map(toTestScenarioRun)
}
export async function testScenarioCaseRemarks(caseId: string): Promise<TestScenarioRemark[]> {
  const response = await getRequest<unknown>(`${API}/test-cases/${enc(caseId)}/remarks`)
  return list(record(response.data).remarks).map(toRemark)
}
/** Every review record of a case (its verdicts with their one-line notes, older definitions' too), as the server keeps them. */
export async function testScenarioCaseReviews(caseId: string): Promise<TestScenarioReview[]> {
  const response = await getRequest<unknown>(`${API}/test-cases/${enc(caseId)}/reviews`)
  return list(record(response.data).reviews).map(toTestScenarioReview)
}
/** Everything the case detail shows: definition history, runs (with their evidence), reviews, unbound evidence, remarks. */
export async function testScenarioCaseHistory(caseId: string): Promise<TestScenarioCaseHistory> {
  const at = `${API}/test-cases/${enc(caseId)}`
  const [versions, runs, reviews, evidence, remarks] = await Promise.all([
    getRequest<unknown>(`${at}/versions`), getRequest<unknown>(`${at}/runs`), getRequest<unknown>(`${at}/reviews`),
    getRequest<unknown>(`${at}/evidence`), testScenarioCaseRemarks(caseId)])
  return { versions: list(record(versions.data).versions).map(toVersion), runs: list(record(runs.data).runs).map(toTestScenarioRun),
    reviews: list(record(reviews.data).reviews).map(toTestScenarioReview),
    unboundEvidence: list(record(evidence.data).unbound_evidence).map(toTestScenarioEvidence), remarks }
}

/** The request fields of a case: `procedure` and the snake_case names the server reads. */
export function testScenarioCaseBody(fields: TestScenarioCaseFields): Raw {
  const code = fields.checkMethod === 'code'
  return { title: fields.title, content: fields.content, procedure: fields.procedure, expected: fields.expected,
    check_method: fields.checkMethod, checker: code ? null : fields.checker ?? 'ai', run_command: fields.runCommand || null,
    run_cwd: fields.runCwd || null, automation_ref: fields.automationRef || null, timeout_sec: code ? fields.timeoutSec : null,
    required: fields.required }
}
export async function testScenarioCaseAdd(scenarioId: string, label: string, fields: TestScenarioCaseFields, key: string): Promise<TestScenarioCase[]> {
  const body = { cases: [{ case_label: label, ...testScenarioCaseBody(fields) }], idempotency_key: key }
  const response = await postRequest<unknown>(`${API}/test-scenarios/${enc(scenarioId)}/cases`, body)
  return list(record(response.data).cases).map((item) => toTestScenarioCase(item))
}
/** A change of a case: only the fields that differ; the definition version it was read at guards a concurrent change. */
export async function testScenarioCaseChange(caseId: string, changes: Raw, definitionVersion: number): Promise<TestScenarioCase> {
  const response = await patchRequest<unknown>(`${API}/test-cases/${enc(caseId)}`, { ...changes, expected_definition_version: definitionVersion })
  return toTestScenarioCase(record(response.data).case)
}
export async function testScenarioCaseRemove(caseId: string): Promise<void> {
  await postRequest<unknown>(`${API}/test-cases/${enc(caseId)}/remove`, {})
}
export async function testScenarioRunCases(scenarioId: string, selection: { caseIds: string[] } | { openCases: true }, key: string): Promise<TestScenarioRun[]> {
  const body = 'openCases' in selection ? { open_cases: true, idempotency_key: key } : { case_ids: selection.caseIds, idempotency_key: key }
  const response = await postRequest<unknown>(`${API}/test-scenarios/${enc(scenarioId)}/runs`, body)
  return list(record(response.data).runs).map(toTestScenarioRun)
}
export async function testScenarioRunCase(caseId: string, key: string): Promise<TestScenarioRun | null> {
  const response = await postRequest<unknown>(`${API}/test-cases/${enc(caseId)}/runs`, { idempotency_key: key })
  const runs = list(record(response.data).runs)
  return runs.length ? toTestScenarioRun(runs[0]) : null
}
export async function testScenarioRunResult(execId: string, entry: TestScenarioResultEntry, key: string): Promise<TestScenarioRun> {
  const body: Raw = { state: entry.state, idempotency_key: key, ...(entry.actual ? { actual: entry.actual } : {}) }
  if (entry.state === 'done') body.outcome = entry.outcome
  if (entry.state === 'skipped') body.skip_reason = entry.reason
  if (entry.state === 'broken') body.broken_reason = entry.reason
  const response = await postRequest<unknown>(`${API}/test-case-runs/${enc(execId)}/result`, body)
  return toTestScenarioRun(record(response.data).run)
}
/** A person records a code case as broken with its reason: one ended run of its own, nothing is run for it. */
export async function testScenarioCaseBroken(caseId: string, reason: string, key: string): Promise<TestScenarioRun> {
  const response = await postRequest<unknown>(`${API}/test-cases/${enc(caseId)}/result`, { state: 'broken', broken_reason: reason, idempotency_key: key })
  return toTestScenarioRun(record(response.data).run)
}
export async function testScenarioRunCancel(execId: string): Promise<void> {
  await postRequest<unknown>(`${API}/test-case-runs/${enc(execId)}/cancel`, {})
}
export async function testScenarioRemarkAdd(caseId: string, body: string): Promise<void> {
  await postRequest<unknown>(`${API}/test-cases/${enc(caseId)}/remarks`, { text: body, phase: 'test_run' })
}
export async function testScenarioEvidenceDownload(evidenceId: string): Promise<Blob> {
  const response = await downloadBlobRequest(`${API}/test-case-evidence/${enc(evidenceId)}/download`)
  return response.data
}
/** One evidence file of a run (a code case run takes reference files only: its output is the server's). */
export async function testScenarioEvidenceUpload(execId: string, file: File, kind: string, key: string): Promise<TestScenarioEvidence> {
  const form = new FormData(); form.append('file', file); form.append('kind', kind); form.append('idempotency_key', key)
  const response = await postFormRequest<unknown>(`${API}/test-case-runs/${enc(execId)}/evidence`, form)
  return toTestScenarioEvidence(record(response.data).evidence)
}
/** The preview of an evidence file: `text` (its first lines), `image` (download it to draw) or a plain file. */
export async function testScenarioEvidencePreview(evidenceId: string): Promise<{ kind: string; text?: string; download?: boolean }> {
  const row = record((await getRequest<unknown>(`${API}/test-case-evidence/${enc(evidenceId)}/preview`)).data)
  return { kind: text(row.kind) ?? 'file', ...(typeof row.text === 'string' ? { text: row.text } : {}), ...(row.download ? { download: true } : {}) }
}
/** A person asks to delete an evidence file; another person decides it (the file stays until then). */
export async function testScenarioEvidenceDeleteRequest(evidenceId: string): Promise<void> {
  await postRequest<unknown>(`${API}/test-case-evidence/${enc(evidenceId)}/delete-request`, {})
}
/** A verdict on a case: on its latest run (`execId`), or a 「no run」 fail with a note when it has none. */
export interface TestScenarioReviewEntry { caseId: string; execId: string | null; verdict: 'pass' | 'fail'; note?: string }
export async function testScenarioReviewAdd(scenarioId: string, entries: readonly TestScenarioReviewEntry[]): Promise<TestScenarioReview[]> {
  const results = entries.map(entry => ({ case_id: entry.caseId, exec_id: entry.execId, verdict: entry.verdict, note: entry.note?.trim() || null }))
  const response = await postRequest<unknown>(`${API}/test-scenarios/${enc(scenarioId)}/reviews`, { results })
  return list(record(response.data).reviews).map(toTestScenarioReview)
}
export async function testScenarioRemarkState(remarkId: string, state: 'open' | 'resolved'): Promise<void> {
  await patchRequest<unknown>(`${API}/test-case-remarks/${enc(remarkId)}`, { state })
}
