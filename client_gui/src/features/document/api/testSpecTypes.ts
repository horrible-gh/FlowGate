// Types of the testSpec document API (testSpec.ts re-exports them): the view, run, case, result,
// evidence and remark shapes after snake_case -> camelCase normalization.

/** Result counts of a record (server `compute_overall` / result meta). */
export interface TestSpecCounts {
  readonly total: number
  readonly pass: number
  readonly fail: number
  readonly blocked: number
  readonly notRun: number
}

/** How a case is checked: the server runs its command, or someone checks it by hand. */
export type TestCaseCheck = 'code' | 'manual'

/** Who checks a manual case. */
export type TestCaseChecker = 'ai' | 'human' | 'external'

/** A case's result as the screens word it; the stored `BLOCKED` reads as `skip`. */
export type TestCaseResult = 'not_run' | 'pass' | 'fail' | 'skip'

/** 실시 of a case (server `execution`): not run · done (ran to the end) · broken (could not run / broke off) · skipped (left out with a reason). */
export type TestCaseExecution = 'not_run' | 'done' | 'broken' | 'skipped'

/** 결과 of a case (server `review_result`): the review's judgement — not run · pass · fail. */
export type TestCaseReviewResult = 'not_run' | 'pass' | 'fail'

/** One case of `GET /documents/{ts}/test-spec/case-reviews`: its 실시 and 결과 with who judged it. */
export interface TestCaseReview {
  readonly caseId: string
  readonly execution: TestCaseExecution
  readonly reviewResult: TestCaseReviewResult
  readonly reviewNote: string
  readonly reviewedBy: string | null
  readonly reviewedAt: string | null
}

export interface TestCaseReviewList {
  readonly docId: string
  /** The scenario revision the cases were read on (server `revision_no`); null when the answer has none. */
  readonly revisionNo: number | null
  /** The result record the cases' 실시 · 결과 come from (server `run_id`; null: nothing recorded yet, or not sent). */
  readonly runId: string | null
  readonly cases: readonly TestCaseReview[]
}

/**
 * Whether a scenario list's 결과 can be shown: `ready` (the case reviews read for the cases shown), `loading` (being read
 * again, or read for another view or record) or `error` (the read failed). Only `ready` shows 결과 and counts them.
 */
export type TestCaseReviewsState = 'ready' | 'loading' | 'error'

/** Who recorded a result. */
export interface TestCaseResultBy { readonly kind: 'ai' | 'human'; readonly name: string }
/**
 * Who wrote the report's overall comment and when it was saved. `via: 'chat'` = the chat AI saved it for the
 * person who called the chat, and `name` is that person.
 */
export interface TestOverallCommentBy extends TestCaseResultBy { readonly at: string | null; readonly via?: 'chat' | null }

/** The person who called the chat a run or result record was made through (server `chat_caller`). */
export interface TestChatCaller { readonly id: string | null; readonly name: string }

/** Evidence files of a case's latest attempt, by kind (the `test_evidence` tag of a flow attachment). */
export interface TestCaseEvidenceCounts { readonly input: number; readonly log: number; readonly output: number; readonly total: number }

export type TestEvidenceKind = 'input' | 'log' | 'output'

/** The tag a flow attachment carries as a case's evidence. */
export interface TestEvidenceTag { readonly case_id: string; readonly kind: TestEvidenceKind; readonly attempt: number }

/** One line of the scenario list: a case with its recorded result (server `scenario_report.cases`). */
export interface TestScenarioRow {
  readonly caseId: string
  readonly title: string | null
  readonly check: TestCaseCheck | null
  readonly checker: TestCaseChecker | null
  readonly result: TestCaseResult
  readonly resultBy: TestCaseResultBy | null
  readonly resultAt: string | null
  readonly skipReason: string | null
  /** Why a person or an AI recorded it as broken; null for a server's reason code. */
  readonly brokenReason?: string | null
  /** 실시: read from the recorded result and its skip reason (the server's rule) unless the case reviews say it. */
  readonly execution?: TestCaseExecution
  /** 결과: the review's judgement (case reviews); not run without one. */
  readonly reviewResult?: TestCaseReviewResult
  /** A pass reached by fixing the source after a fail: counted apart from the other passes, `reviewResult` is still `pass`. */
  readonly passedAfterFix?: boolean
  /** Carried out again after it failed or was broken: 실시 in its own color, counted apart until it has a 결과. */
  readonly retested?: boolean
  readonly reviewNote?: string | null
  readonly reviewedBy?: string | null
  readonly reviewedAt?: string | null
  readonly openRemarks: number
  readonly resolvedRemarks: number
  readonly evidence: TestCaseEvidenceCounts
  /** The result was made on an earlier source (server `stale`): shown as the previous result. */
  readonly stale?: boolean
}

export interface TestScenarioCounts { readonly total: number; readonly pass: number; readonly fail: number; readonly skip: number; readonly notRun: number }

/** The report: the recorded results tallied and the AI's few lines. Never read from the report's text. */
export interface TestScenarioReport {
  readonly runId: string | null
  readonly counts: TestScenarioCounts
  readonly overallComment: string | null
  /** who saved the overall comment and when (server `overall_comment_by`); null for a comment kept without it. */
  readonly overallCommentBy?: TestOverallCommentBy | null
  readonly rows: readonly TestScenarioRow[]
}

/** One Case of a specification TS (the parts the section reads). */
export interface TestSpecCase {
  readonly caseId: string
  readonly title: string | null
  /** `automated` | `ai` | `manual` | `external` (open set). What the runner reads; the screens read `check`. */
  readonly executionMode: string | null
  readonly required: boolean
  /** `code` | `manual`, read from the earlier execution mode when the case has none. */
  readonly check?: TestCaseCheck | null
  readonly checker?: TestCaseChecker | null
}

/** A run / result record (`shape_run`). */
export interface TestSpecRun {
  readonly runId: string
  /** `running` | `cancelling` | `passed` | `failed` | `cancelled`. */
  readonly status: string | null
  /** spec execution phase: `queued` | `preparing_worktree` | `preparing` | `executing` | `finalizing` | `finished`. */
  readonly phase: string | null
  /** while `preparing_worktree`, what it waits for — `merge` (the Flow's merge) | `retry` | null. */
  readonly worktreeWait?: string | null
  /** Server-computed verdict: `PASS` | `FAIL` | `BLOCKED` | `NOT_RUN`. */
  readonly overall: string | null
  /** `spec_execution` (a server run) or a result record. */
  readonly runKind: string | null
  readonly caseTotal: number | null
  readonly selectedCaseIds?: readonly string[]
  readonly passedCases?: number
  readonly selectedCases: number
  readonly reportedCases: number
  readonly counts: TestSpecCounts | null
  /** Execution error code, when the run did not produce a result. */
  readonly error: string | null
  /** Why the run was refused while it prepared, when it was. */
  readonly prepareRefused: string | null
  readonly tsrDocId: string | null
  readonly startedAt: string | null
  readonly finishedAt: string | null
  readonly createdAt: string | null
  /** Made through a chat — the person who called it; null / absent for the screen, a card AI or a chain. */
  readonly chatCaller?: TestChatCaller | null
}

/** The TS / TSR test view of one document (`GET /documents/{doc_id}/test-document`). */
export interface TestSpecView {
  readonly docId: string
  /** `TS` | `TSR` | another type (no test view). */
  readonly kind: string
  /** `test_contract_version`: 1 = legacy executable TS, 2 = specification TS. */
  readonly contractVersion: number | null
  /** The TS the runs belong to: the document itself (TS) or its target (TSR). */
  readonly tsDocId: string | null
  /** The TS's review status (a TSR reads it from its TS). */
  readonly tsReviewStatus: string | null
  /** The report the TS feeds (TS) or the document itself (TSR). */
  readonly tsrDocId: string | null
  readonly tsrReviewStatus: string | null
  readonly cases: readonly TestSpecCase[]
  /** Case id -> what the server runner can do with it (`case_selectable` | `suite_only` | …). */
  readonly caseCapabilities: Readonly<Record<string, string>>
  /** code case id -> the seconds its command may run (its own limit, else its card's earlier value). */
  readonly caseTimeouts?: Readonly<Record<string, number>>
  readonly specErrors: number
  /** Full editor data from the same response; existing summary consumers need not use it. */
  readonly details?: {
    readonly complete: boolean
    readonly title: string | null
    readonly intro: string | null
    readonly cases: readonly TestSpecCaseDetail[]
    readonly errors: readonly TestSpecFormatError[]
    readonly rows: readonly TestSpecRecordRow[]
    readonly storedRows: readonly TestSpecRecordRow[]
  }
  /** TS: the newest result record; TSR: the record the report was assembled from. */
  readonly latest: TestSpecRun | null
  readonly activeRun: TestSpecRun | null
  readonly lastExecution: TestSpecRun | null
  /** Newest first (the server keeps the last 30). */
  readonly history: readonly TestSpecRun[]
  /** The valid result on the live source: its verdict and counts. */
  readonly effective: { readonly overall: string | null; readonly counts: TestSpecCounts | null } | null
  /** false: the newest result is stale for the live source; null: not judged (unchecked). */
  readonly basisValid: boolean | null
  readonly basisState: string | null
  readonly progress: { readonly automatedTotal: number; readonly automatedCompleted: number } | null
  /** TSR only: the test gate. */
  readonly gate: { readonly applies: boolean; readonly passed: boolean; readonly overall: string | null } | null
  /** the scenario list with its recorded results and the AI's comment (null on an answer without it). */
  readonly scenario?: TestScenarioReport | null
  /**
   * whether the server can run this TS now (`run_available`); an answer without the field (an earlier server)
   * reads as true. `runBlockReason` is why not (`git_integration_disabled`); a missing working folder is prepared by the server.
   */
  readonly runAvailable?: boolean
  readonly runBlockReason?: string | null
  /**
   * every specification run id of the TS, oldest first (testSpecRunOrderRead), so a run's number does not depend
   * on the newest 30 `history` keeps. Read only while that list is full; absent otherwise, null when the read failed.
   */
  readonly runOrder?: readonly string[] | null
}

/** What a start or a cancel answered. */
export interface TestSpecRunAck {
  readonly runId: string | null
  readonly status: string | null
}

/**
 * Why a test call was refused:
 * forbidden = 403 (no perm_test_run, not admin, or not a user session); running = a run of the TS is
 * in flight (409 run_in_progress) or an AI run owns the group (423); disposed = the group was disposed;
 * not_approved = the TS is not approved (409 doc_not_approved); report_approved = its report is approved
 * (409 tsr_already_approved); origin_pending = a FAIL waits for its origin review (409
 * failure_origin_pending); no_automated = no automated Case the server can run (422
 * no_automated_bindings); conflict = another 409; invalid = another 400 / 422; not_found 404;
 * network = no answer.
 */
export type TestSpecErrorKind =
  | 'forbidden'
  | 'running'
  | 'disposed'
  | 'not_approved'
  | 'report_approved'
  | 'origin_pending'
  | 'no_automated'
  | 'conflict'
  | 'invalid'
  | 'not_found'
  | 'network'
  | 'other'

export interface TestSpecError {
  readonly kind: TestSpecErrorKind
  readonly status: number | null
  readonly code: string | null
}

/** The written fields of a Case (null when empty). */
export interface TestSpecCaseFields {
  /** what is checked and in which state; an earlier case reads its requirement and precondition here. */
  readonly content?: string | null
  readonly requirement: string | null
  readonly precondition: string | null
  readonly input: string | null
  readonly procedure: string | null
  readonly expected: string | null
  readonly checkPoints: string | null
  /** Kept for a Case saved with a target; a new command names its test files itself (0094 B0005). */
  readonly automationRef?: string | null
  /** The automated Case's execution command (any language or framework); a stored working directory is kept. */
  readonly runCommand?: string | null
  readonly runCwd?: string | null
  /** a code case's own time limit in seconds (null: none written; the run uses its fallback). */
  readonly timeoutSec?: number | null
  readonly testAssets?: string | null
}

/** A Case of a specification TS as the scenario view shows it. */
export interface TestSpecCaseDetail extends TestSpecCase {
  /** `normal` | `negative` | `boundary` | `regression` (open set). */
  readonly category: string | null
  readonly fields: TestSpecCaseFields
}

export interface TestSpecEvidence {
  readonly kind: string | null
  readonly value: string
  readonly label: string | null
}

/** One Case of the result: the valid result on the live source first, else the stored record's row. */
export interface TestSpecResultRow {
  readonly caseId: string
  readonly title: string | null
  /** `PASS` | `FAIL` | `BLOCKED` | `NOT_RUN`. */
  readonly status: string | null
  readonly required: boolean
  readonly executionMode: string | null
  readonly expected: string | null
  readonly actual: string | null
  readonly evidence: readonly TestSpecEvidence[]
  readonly defectRef: string | null
}

/** A row as the record holds it: also who checked the Case and when (the report text writes them, test_spec_service normalize_results: any text). */
export interface TestSpecRecordRow extends TestSpecResultRow {
  readonly checkedBy: string | null
  readonly checkedAt: string | null
}

/** The TS / TSR as the document window shows it. */
export interface TestSpecDocument {
  readonly view: TestSpecView
  /** The specification's own title and intro paragraph. */
  readonly title: string | null
  readonly intro: string | null
  readonly cases: readonly TestSpecCaseDetail[]
  readonly errors: readonly TestSpecFormatError[]
  readonly rows: readonly TestSpecRecordRow[]
  /** The rows of the stored record itself (a TSR's report run, a TS's latest result), whatever the valid result is. */
  readonly storedRows: readonly TestSpecRecordRow[]
  /** Overall verdict of the result (valid result first, else the stored record). */
  readonly overall: string | null
  readonly counts: TestSpecCounts | null
  readonly requiredCounts: TestSpecCounts | null
  /** Cases the live run has not reported yet. */
  readonly pendingCaseIds: readonly string[]
  readonly unmapped: number
  readonly conflicts: number
}

export interface TestSpecFormatError {
  readonly code: string | null
  readonly caseId: string | null
  readonly field: string | null
  readonly message: string | null
}

/**
 * The structured editor contract (case shape). A case is saved with `content` / `check` / `checker`; the
 * earlier `requirement` / `precondition` / `execution_mode` are read (into `content` / `check`) and not sent
 * again. The fields below `checker` are not on the case window: they are sent back as stored so a save keeps them.
 * No client copy of trailing prose is sent.
 */
export interface TestSpecCasePayload {
  readonly case_id: string
  readonly title: string
  readonly content: string | null
  readonly procedure: string | null
  readonly expected: string | null
  readonly check: TestCaseCheck | null
  readonly checker: TestCaseChecker | null
  readonly category: string | null
  readonly required: boolean
  readonly input: string | null
  readonly check_points: string | null
  readonly automation_ref: string | null
  /** Sent only when written, so a case without an execution command keeps its payload shape. */
  readonly run_command?: string | null
  readonly run_cwd?: string | null
  /** a code case's time limit in seconds; sent only when written. */
  readonly timeout_sec?: number | null
  readonly test_assets: string | null
}

export interface TestSpecResultEntry {
  readonly case_id: string
  /** The stored verdict; left out when `result` says it. */
  readonly status?: 'PASS' | 'FAIL' | 'BLOCKED' | 'NOT_RUN'
  /** the case window's result buttons. `skip` needs `skip_reason`. */
  readonly result?: TestCaseResult
  readonly skip_reason?: string
  readonly actual?: string
  readonly evidence?: readonly TestSpecEvidence[]
}

// remarks: GET /documents/{ts}/test-spec/remarks · POST …/test-spec/cases/{case}/remarks ·
// PATCH …/test-spec/remarks/{remark}. People and AIs write into the same per-case list.
export type TestRemarkPhase = 'case_write' | 'test_run'

export type TestRemarkState = 'open' | 'resolved'

export interface TestRemark {
  readonly remarkId: string
  readonly caseId: string
  readonly text: string
  readonly phase: TestRemarkPhase
  readonly state: TestRemarkState
  readonly author: { readonly kind: 'ai' | 'human'; readonly name: string }
  /** The AI's one-line answer, once it handled the remark. */
  readonly aiReply: string | null
  readonly createdAt: string | null
  readonly resolvedAt: string | null
  /** who resolved it — a person's name when a person pressed ✓ Resolve (the server's `resolved_by`), else null. */
  readonly resolvedBy: string | null
}

export interface TestRemarkList {
  readonly docId: string
  readonly remarks: readonly TestRemark[]
}

export interface TestSpecEvidenceFile {
  key: string; filename: string; download_url: string; preview_url: string
  test_evidence: { kind: 'input' | 'log' | 'output'; attempt: number }
}

export interface TestSpecEvidencePreview { kind: string; text?: string; src?: string; download?: boolean }

export interface TestSpecEvidenceListing {
  attachments: TestSpecEvidenceFile[]
  cases: Record<string, { attempt: number; pass_reason: string | null }>
}
