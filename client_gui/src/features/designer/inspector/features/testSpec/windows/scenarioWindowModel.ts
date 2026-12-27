import { computed, getCurrentScope, h, nextTick, onBeforeUnmount, onScopeDispose, reactive, ref, render, shallowRef, watch } from 'vue'
import ToastHost, { type ToastHostItem } from '@/components/ui/ToastHost.vue'
import {
  testScenarioCaseAdd, testScenarioCaseBroken, testScenarioCaseChange, testScenarioCaseRemarks, testScenarioCaseRemove, testScenarioCaseReviews, testScenarioCaseRuns, testScenarioEnsure,
  testScenarioErrorOf, testScenarioEvidenceDeleteRequest, testScenarioEvidenceDownload, testScenarioEvidencePreview, testScenarioEvidenceUpload,
  testScenarioKey, testScenarioOfCard, testScenarioRead, testScenarioRemarkAdd, testScenarioRemarkState, testScenarioRemovedCases, testScenarioReviewAdd,
  testScenarioRunCancel, testScenarioRunCase, testScenarioRunResult, type TestScenarioCase, type TestScenarioCaseFields, type TestScenarioRemark,
  type TestScenarioResultEntry, type TestScenarioReview, type TestScenarioRun, type TestScenarioView,
} from '@/features/document'
import { testSpecCasePayload, type TestCaseCheck, type TestCaseChecker, type TestCaseExecution, type TestCaseReviewResult, type TestEvidenceKind, type TestRemark, type TestScenarioRow, type TestSpecCaseDetail, type TestSpecCasePayload, type TestSpecEvidenceFile, type TestSpecEvidencePreview, type TestSpecResultEntry } from '@/features/document'
import type ModelessShell from '@/components/ui/ModelessShell.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { useTestCard, type TestCardWindowKind } from '../useTestCard'
import { testCardReadOnly, scenarioCaseCounts, scenarioCountKey, type CasesPin } from '../testCardSession'
import type { TestEvidence, TsBase } from '@/features/documentWindow'

// case fields: title · content · procedure · expected · check (code | manual) · run command (code only).
export const caseTextFields = ['title', 'content', 'procedure', 'expected', 'run_command'] as const
export interface CaseDraft {
  docId: string | null
  original: TestSpecCasePayload
  snapshot: string
  title: string; content: string; procedure: string; expected: string
  /** The code case's one execution input (0094 B0005); its target and cwd are not edited here. */
  run_command: string
  /** `code`: the server runs the command; `manual`: checked by hand (who did is recorded with the result). */
  check: TestCaseCheck
  /** Kept as stored for a manual case; the window does not choose it. */
  checker: TestCaseChecker | null
  /** a code case's time limit in seconds (shown and edited only for a code case). */
  timeout_sec: number
  /** The limit the window opened with: the case's own, else the one the server runs it with. */
  timeoutShown: number
  /** Review fix (§2.15.3): the v2 snapshot (docId, revision, coordinates, cases) this draft saves against; set once, never replaced by a reopen / another draft's ACK / a late GET. */
  pin: CasesPin | null
  pinState: 'idle' | 'loading' | 'failed'
}
/** Where a case's text or evidence window goes: beside the case window and never over it. */
export interface BesideSpot { x: number; width: number; moved: { x: number; width: number } | null }
export const BESIDE = { gap: 12, margin: 8, width: 420, least: 280, caseLeast: 320 } as const
export function besideSpot(caseWindow: { x: number; width: number }, viewportWidth: number): BesideSpot {
  const { gap, margin, width, least, caseLeast } = BESIDE
  const right = viewportWidth - margin - (caseWindow.x + caseWindow.width + gap), left = caseWindow.x - gap - margin
  // The right side at full width, else the left at full width, else the roomier side narrowed to its room.
  if (right >= width) return { x: caseWindow.x + caseWindow.width + gap, width, moved: null }
  if (left >= width) return { x: caseWindow.x - gap - width, width, moved: null }
  if (right >= least && right >= left) return { x: caseWindow.x + caseWindow.width + gap, width: right, moved: null }
  if (left >= least) return { x: caseWindow.x - gap - left, width: left, moved: null }
  // Neither side has room: the case window moves left (narrowed down to 320px on a narrow screen) to make room on its right.
  const caseWidth = Math.max(caseLeast, Math.min(caseWindow.width, viewportWidth - 2 * margin - gap - least))
  const caseX = Math.max(margin, Math.min(caseWindow.x, viewportWidth - margin - least - gap - caseWidth))
  const x = caseX + caseWidth + gap
  return { x, width: Math.max(least, Math.min(width, viewportWidth - margin - x)), moved: { x: caseX, width: caseWidth } }
}
/**
 * the case window opened from a list row's 📎. Null while there is nothing to do yet (no request, another
 * case's listing, still reading); else the request is done and these kinds open — every kind with files that is not
 * open yet (none when the listing failed).
 */
export function evidenceToOpen(facts: {
  requested: boolean; caseId: string | null; sourceCaseId: string | null; ready: boolean; failed: boolean
  counts: Readonly<Record<TestEvidenceKind, number>>; open: readonly TestEvidenceKind[]
}): TestEvidenceKind[] | null {
  if (!facts.requested || !facts.caseId || facts.sourceCaseId !== facts.caseId) return null
  if (facts.failed) return []
  if (!facts.ready) return null
  return (Object.keys(facts.counts) as TestEvidenceKind[]).filter(kind => facts.counts[kind] > 0 && !facts.open.includes(kind))
}
export function scenarioSnapshot(cases: readonly TestSpecCaseDetail[], title: string | null): string {
  return JSON.stringify([title, cases.map(testSpecCasePayload)])
}
/**
 * Whether the draft's pin is the very snapshot the draft was shown from (§2.15.3).
 * a scenario without a title of its own (the empty scenario before its first case) is shown with the
 * document's title (the test view falls back to `doc_title`), while the structured read gives no title at all.
 * That pin is the same snapshot when its cases are; any other difference stays a conflict, never a rebase.
 */
export function pinMatches(draft: Pick<CaseDraft, 'snapshot' | 'pin'>): boolean {
  const pin = draft.pin
  if (!pin) return false
  if (draft.snapshot === scenarioSnapshot(pin.cases, pin.title)) return true
  if (pin.title !== null) return false
  const shown = JSON.parse(draft.snapshot) as [string | null, unknown]
  return draft.snapshot === scenarioSnapshot(pin.cases, shown[0])
}

/**
 * a code case's time limit — seconds, 1 to 30 minutes (server CASE_TIMEOUT_*). `default` is the value an existing case
 * opens with when it has neither its own limit nor the one the server runs it with (unchanged, 2 minutes).
 */
export const CASE_TIMEOUT = { min: 60, max: 1800, default: 120 } as const
/**
 * the time limit a NEW code case shows until its card's ⚙ time per verification (`verify_run_sec`) is read; a new case starts
 * at that card value. Shown only: a new case is saved without a limit of its own unless it was changed.
 */
export const NEW_CASE_TIMEOUT = 120
/** The draft changed the case's time limit: the run uses the saved one, so it is saved first. */
export function timeoutChanged(draft: CaseDraft): boolean {
  return draft.check === 'code' && draft.timeout_sec !== draft.timeoutShown
}
/** `seconds` moved inside the case time limit's range (1 to 30 minutes). */
function caseTimeoutOf(seconds: number): number {
  return Math.min(CASE_TIMEOUT.max, Math.max(CASE_TIMEOUT.min, seconds))
}
/** A new case's untouched time limit follows the card's value (`seconds`, null while unread); a changed one is kept. */
export function syncNewCaseTimeout(draft: CaseDraft, seconds: number | null): void {
  if (typeof seconds !== 'number' || !Number.isSafeInteger(seconds) || timeoutChanged(draft)) return
  const first = caseTimeoutOf(seconds)
  if (draft.timeout_sec === first && draft.timeoutShown === first) return
  draft.timeout_sec = first
  draft.timeoutShown = first
}

/**
 * What one 실시 button records (POST /documents/test-results): 실시 → a pass, 미실시 → not run, 안함 → a skip with its
 * one-line reason (the server refuses a skip without one), 불량 → the stored BLOCKED verdict with no reason, which the server
 * reads as broken (a BLOCKED with a reason is 안함). The two are never mixed: 불량 sends no reason.
 */
export function executionEntry(caseId: string, execution: TestCaseExecution, reason = ''): TestSpecResultEntry {
  if (execution === 'broken') return { case_id: caseId, status: 'BLOCKED' }
  if (execution === 'skipped') return { case_id: caseId, result: 'skip', skip_reason: reason }
  return { case_id: caseId, result: execution === 'done' ? 'pass' : 'not_run' }
}

const LOCATOR = /^([A-Za-z0-9_./-]+)(?:::(\w+(?:::\w+)*))?$/
/** `path` relative to `from` (both repository-relative POSIX paths), as the server's posixpath.relpath. */
function relativePath(from: string, path: string): string {
  const a = from.split('/').filter(s => s && s !== '.'), b = path.split('/').filter(s => s && s !== '.')
  let i = 0
  while (i < a.length && i < b.length && a[i] === b[i]) i++
  return [...a.slice(i).map(() => '..'), ...b.slice(i)].join('/') || '.'
}
/**
 * The command the window shows. A case saved with a target and `{target}` / `{node}` in its command shows
 * them written out as they run, so the command alone says what runs; any other case shows its command.
 */
export function shownCommand(item: TestSpecCasePayload): string {
  const command = item.run_command ?? '', match = LOCATOR.exec((item.automation_ref ?? '').trim())
  if (!match || !/\{target\}|\{node\}/.test(command)) return command
  const cwd = (item.run_cwd ?? '').trim() || '.', node = match[2] ?? ''
  const target = cwd === '.' ? match[1] : relativePath(cwd, match[1])
  return command.split(/(\s+)/).filter((part, i, parts) => node || part !== '{node}' && !(/^\s+$/.test(part) && parts[i + 1] === '{node}'))
    .map(part => part.split('{target}').join(target).split('{node}').join(node)).join('')
}
/** The draft changed what runs: the server judges the command again (B0005 §2). */
export function runChanged(draft: CaseDraft): boolean {
  return draft.check !== draft.original.check || draft.run_command !== shownCommand(draft.original)
}

/**
 * The draft differs from the stored case in something [저장] writes (mergeCase): a text, the check, the checker,
 * the command or the time limit. An unchanged draft has nothing to save — a save would only raise the scenario's
 * revision and leave the results of the run on the old one.
 */
export function caseChanged(draft: CaseDraft): boolean {
  if (caseTextFields.some(field => field !== 'run_command' && draft[field] !== (draft.original[field] ?? ''))) return true
  if (draft.check === 'code') return runChanged(draft) || timeoutChanged(draft)
  return draft.check !== draft.original.check || draft.checker !== draft.original.checker
}

export function caseDraft(item: TestSpecCaseDetail, cases: readonly TestSpecCaseDetail[], title: string | null, docId: string | null = null, runTimeout: number | null = null): CaseDraft {
  const original = testSpecCasePayload(item)
  const timeout = original.timeout_sec ?? runTimeout ?? CASE_TIMEOUT.default
  return { original, docId, snapshot: scenarioSnapshot(cases, title),
    title: original.title, content: original.content ?? '',
    procedure: original.procedure ?? '', expected: original.expected ?? '', run_command: shownCommand(original),
    check: original.check ?? 'manual', checker: original.checker, timeout_sec: timeout, timeoutShown: timeout, pin: null, pinState: 'idle' }
}
/** `timeout`: the first time limit (the card's ⚙ time per verification); NEW_CASE_TIMEOUT while it is unknown. */
export function newCaseDraft(cases: readonly TestSpecCaseDetail[], title: string | null, docId: string | null, timeout: number | null = null): CaseDraft {
  const first = typeof timeout === 'number' && Number.isSafeInteger(timeout) ? caseTimeoutOf(timeout) : NEW_CASE_TIMEOUT
  const ids = new Set(cases.map(c => c.caseId.replace(/-0+(\d)/, '-$1')))
  let n = 1
  while (ids.has(`TC-${n}`)) n++
  const original: TestSpecCasePayload = { case_id: `TC-${n}`, title: '', content: '', procedure: '', expected: '',
    check: 'code', checker: null, category: null, required: true, input: null, check_points: null,
    automation_ref: null, test_assets: null }
  return { original, docId, snapshot: scenarioSnapshot(cases, title), title: '', content: '',
    procedure: '', expected: '', run_command: '', check: 'code', checker: null,
    timeout_sec: first, timeoutShown: first, pin: null, pinState: 'idle' }
}
export function addedCase(cases: readonly TestSpecCaseDetail[], draft: CaseDraft): TestSpecCasePayload[] {
  return [...cases.map(testSpecCasePayload), { ...draft.original, title: draft.title, content: draft.content,
    procedure: draft.procedure, expected: draft.expected, check: draft.check,
    checker: draft.check === 'manual' ? draft.checker : null, automation_ref: null,
    ...(draft.check === 'code' && draft.run_command ? { run_command: draft.run_command } : {}),
    // A new code case carries a time limit of its own only when it was changed; else it runs with the card's ⚙ value.
    ...(timeoutChanged(draft) ? { timeout_sec: draft.timeout_sec } : {}) }]
}

/**
 * Only displayed, changed fields are replaced; hidden fields and untouched nulls survive.
 * A changed command replaces the stored target: the command alone says what runs. A stored cwd is kept.
 * A case made manual sends no command (the server drops one left from before).
 * a changed time limit is written on the case; an untouched one is sent as stored (none stays none).
 */
export function mergeCase(cases: readonly TestSpecCaseDetail[], draft: CaseDraft): TestSpecCasePayload[] {
  return cases.map((item) => {
    const payload = testSpecCasePayload(item)
    if (item.caseId !== draft.original.case_id) return payload
    const edits: Partial<Record<typeof caseTextFields[number], string>> & { automation_ref?: null } = {}
    for (const field of caseTextFields) {
      if (field === 'run_command') continue
      if (draft[field] !== (draft.original[field] ?? '')) edits[field] = draft[field]
    }
    if (draft.check === 'code' && draft.run_command !== shownCommand(draft.original)) {
      edits.run_command = draft.run_command
      edits.automation_ref = null
    }
    const check = draft.check !== draft.original.check ? draft.check : payload.check
    const timeout = timeoutChanged(draft) ? draft.timeout_sec : payload.timeout_sec
    const { run_command: storedCommand, ...rest } = { ...payload, ...edits }
    // undefined is left out of the request: a manual case (or a code case without one) sends no limit.
    return { ...rest, ...(check === 'code' && storedCommand ? { run_command: storedCommand } : {}),
      timeout_sec: check === 'code' && typeof timeout === 'number' ? timeout : undefined,
      check, checker: check === 'manual' ? draft.checker ?? payload.checker : null }
  })
}

/** Shell lifecycle remains in ModelessShell; only its persisted state belongs to the card. */
export function useScenarioWindow(target: () => InspectorTarget, kind: TestCardWindowKind) {
  const card = useTestCard(target)
  const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
  const state = computed(() => card.value?.windows[kind])
  let alive = true
  const owner = card.value
  const current = () => alive && card.value === owner && owner?.target.value !== null
  function remember() {
    const geometry = shell.value?.geometry()
    if (geometry && state.value) Object.assign(state.value.geometry, geometry)
  }
  function close() { remember(); card.value?.closeWindow(kind) }
  watch(() => state.value?.zIndex, async () => { await nextTick(); shell.value?.bringToFront() }, { immediate: true })
  onBeforeUnmount(() => { remember(); alive = false })
  const geometry = (name: string, fallback: number) => {
    const value = state.value?.geometry[name] ?? fallback
    if (name === 'width') return Math.min(value, Math.max(240, window.innerWidth - 32))
    if (name === 'height') return Math.min(value, Math.max(160, window.innerHeight - 72))
    if (name === 'x') return Math.min(value, Math.max(0, window.innerWidth - 320))
    if (name === 'y') return Math.min(value, Math.max(0, window.innerHeight - 200))
    return value
  }
  return { card, shell, state, current, close, geometry }
}

export interface RawDraft {
  docId: string; baseline: string; text: string; loaded: boolean; open: boolean
  /** The raw draft's pinned base (doc, revision, coordinates) of the snapshot `baseline` was read from. */
  tsBase: TsBase | null
  /** The latest snapshot read apart on a conflict: its whole text (frontmatter included) and base. */
  latest: string | null; latestBase: TsBase | null
}
export function sessionDraft<T>(store: Record<string, unknown>, key: string, create: () => T): T {
  if (!(key in store)) store[key] = create()
  return store[key] as T
}

/** A save closes/unmounts its window; the transient toast must outlive that window. */
export function notifySaved(message: string, tone: ToastHostItem['tone'] = 'success') {
  const container = document.createElement('div')
  document.body.append(container)
  const dismiss = () => { render(null, container); container.remove() }
  render(h(ToastHost, { toasts: [{ id: 1, message, tone }], onDismiss: dismiss }), container)
}

// ── the scenario window and its case windows on the scenario API: the list, the case, its 실시 · 결과 · evidence · remarks ──

/**
 * A case being written in its window: its fields, the definition version it was read at (0: a new case) and `base`, the
 * fields as they were when the draft was made. [저장] sends what the window changed against `base`, never against a later
 * read: a field changed meanwhile by someone else (and not here) keeps the server's value.
 */
export interface ScenarioCaseDraft extends TestScenarioCaseFields { version: number; base: TestScenarioCaseFields }
export interface ScenarioCaseFailure { key: string; code: string | null }
/** The scenario window's new case (the document era's case window keeps its own '__new__'). */
export const NEW_SCENARIO_CASE = '__scenario_new__'
/**
 * Whether a case window or remark window shows a scenario case (the scenario API's `tc_` ids and its new case) rather than
 * a case of the document era (its `TC-1` ids, opened from the report window), which keeps the document's own API.
 */
export function isScenarioCaseId(caseId: string | null | undefined): boolean {
  return caseId === NEW_SCENARIO_CASE || /^tc_/.test(caseId ?? '')
}
/** A scenario remark in the shape the remark window draws. */
export function scenarioRemarkView(remark: TestScenarioRemark, caseId: string): TestRemark {
  return { remarkId: remark.remarkId, caseId, text: remark.text, phase: (remark.phase ?? 'test_run') as TestRemark['phase'], state: remark.state,
    author: { kind: remark.authorKind === 'human' ? 'human' : 'ai', name: remark.authorName }, aiReply: remark.aiReply, createdAt: remark.createdAt,
    resolvedAt: null, resolvedBy: remark.resolvedBy }
}

/**
 * The fields the case window edits, in the server's names. The ones it does not show (working folder `run_cwd`, run target
 * `automation_ref`, `required`) are never sent for an existing case: the server keeps its own values.
 */
type EditedField = 'title' | 'content' | 'procedure' | 'expected' | 'checkMethod' | 'checker' | 'runCommand' | 'timeoutSec'
const EDITED_FIELDS: Readonly<Record<EditedField, string>> = {
  title: 'title', content: 'content', procedure: 'procedure', expected: 'expected', checkMethod: 'check_method', checker: 'checker',
  runCommand: 'run_command', timeoutSec: 'timeout_sec',
}
/** A case's fields as read; a new case starts as a code case (as the case window always did) that is required. */
export function scenarioCaseFields(item: TestScenarioCase | null): TestScenarioCaseFields {
  return { title: item?.title ?? '', content: item?.content ?? '', procedure: item?.procedure ?? '', expected: item?.expected ?? '',
    checkMethod: item ? item.checkMethod : 'code', checker: item ? item.checker : null, runCommand: item?.runCommand ?? '',
    runCwd: item?.runCwd ?? '', automationRef: item?.automationRef ?? '', timeoutSec: item?.timeoutSec ?? null, required: item?.required ?? true }
}
export function scenarioCaseDraft(item: TestScenarioCase | null): ScenarioCaseDraft {
  const base = scenarioCaseFields(item)
  return { ...base, version: item?.definitionVersion ?? 0, base: { ...base } }
}
/** The next free case number (TC-001, TC-002, …) after every number the scenario has, removed ones included. */
export function nextScenarioCaseLabel(labels: readonly string[]): string {
  const top = labels.reduce((max, label) => Math.max(max, Number(/^TC-(\d+)$/.exec(label)?.[1] ?? 0)), 0)
  return `TC-${String(top + 1).padStart(3, '0')}`
}
/** The fields as a save states them: a code case has no checker, a manual one no time limit; an empty text is none. */
function sentFields(fields: TestScenarioCaseFields): Record<EditedField, unknown> {
  const code = fields.checkMethod === 'code'
  const out = {} as Record<EditedField, unknown>
  for (const name of Object.keys(EDITED_FIELDS) as (EditedField)[]) {
    const value = name === 'checker' ? (code ? null : fields.checker ?? 'ai') : name === 'timeoutSec' ? (code ? fields.timeoutSec : null) : fields[name]
    out[name] = value === '' || value === undefined ? null : value
  }
  return out
}
/**
 * What the window changed, in the server's field names: each edited field whose value differs from the draft's `base`
 * (the case as the draft first read it). A field the window does not show, or one it did not change, is never sent, so a
 * value someone else saved meanwhile (a display field such as `required` or the title does not raise the definition
 * version, so it raises no conflict either) stays as the server has it.
 */
export function scenarioCaseChanges(draft: ScenarioCaseDraft): Record<string, unknown> {
  const before = sentFields(draft.base), after = sentFields(draft)
  const out: Record<string, unknown> = {}
  for (const name of Object.keys(EDITED_FIELDS) as (EditedField)[]) {
    if (before[name] !== after[name]) out[EDITED_FIELDS[name]] = after[name]
  }
  return out
}
/** The draft changed what a run runs (its check, command or time limit): ▶ runs the saved case, so it is saved first. */
export function scenarioRunChanged(draft: ScenarioCaseDraft): boolean {
  const changes = scenarioCaseChanges(draft)
  return ['check_method', 'run_command', 'timeout_sec'].some(name => name in changes)
}
/**
 * The time limit a code case runs with, as the server picks it: its own `timeout_sec`, else its card's ⚙ time per
 * verification (`verify_run_sec`, `card`), else the default. The list's ⏱ and the case window's time limit both show this.
 */
export function scenarioCaseTimeout(own: number | null | undefined, card: number | null | undefined): number {
  return typeof own === 'number' ? own : typeof card === 'number' ? card : CASE_TIMEOUT.default
}
/**
 * The evidence row (입력 · 로그 · 출력) a scenario evidence kind is listed in. The scenario API keeps seven kinds; the
 * window has the three rows it always had: a run's input files under 입력, its log and a person's note under 로그, and what
 * it produced (output, screenshot, file, link) under 출력. Every file is in one row, so the list's 📎 equals the rows' sum.
 */
export function scenarioEvidenceRow(kind: string): TestEvidenceKind {
  return kind === 'input' ? 'input' : kind === 'log' || kind === 'manual_note' ? 'log' : 'output'
}

/** The recorded run of a case from its run state: 완료 → 실시, 깨짐 → 불량, 건너뜀 → 안함, 실행 중 → running, anything else → 미실시. */
export function scenarioRecordedExecution(item: TestScenarioCase | null | undefined): TestCaseExecution | 'running' {
  const state = item?.current?.runState
  return state === 'done' || state === 'broken' || state === 'skipped' || state === 'running' ? state : 'not_run'
}
/** 실시 of a case as its windows show it: 불량 for one the server says is left broken (a fail too), else its recorded run. */
export function scenarioExecution(item: TestScenarioCase | null | undefined): TestCaseExecution | 'running' {
  return item?.current?.leftBroken ? 'broken' : scenarioRecordedExecution(item)
}
/** 결과 of a case from its review: 합격 · 불합격 (a 「no run」 fail too), anything else → 미실시. */
export function scenarioReviewResult(item: TestScenarioCase | null | undefined): TestCaseReviewResult {
  const result = item?.current?.reviewResult
  return result === 'pass' ? 'pass' : result === 'fail' || result === 'fail_no_run' ? 'fail' : 'not_run'
}
/** The case's runs oldest first (by their start); the one shown is its current run, else its newest. */
export function scenarioRunsInOrder(runs: readonly TestScenarioRun[]): TestScenarioRun[] {
  return [...runs].sort((a, b) => (a.startedAt ?? '').localeCompare(b.startedAt ?? ''))
}
export function scenarioShownRun(item: TestScenarioCase, runs: readonly TestScenarioRun[]): TestScenarioRun | null {
  const id = item.current?.execId
  return (id ? runs.find(run => run.execId === id) : null) ?? scenarioRunsInOrder(runs).at(-1) ?? null
}
/** The word the broken button once recorded by itself on a direct check, before it asked for a reason. */
const BUTTON_BROKEN_WORDS: ReadonlySet<string> = new Set(['불량', 'Broken', '不良'])
/**
 * Why a person or an AI recorded the case's run as broken, in their own words, else null. Told by who made the record, not
 * by the text: a code case the server ran is the server's record and an external tool's is its own, so neither says a reason
 * here, while a person may write any text, a server code's name too. On a person's or an AI's run the server itself writes
 * only `definition_changed` (it closes a run opened on an older definition) and `blocked` (a moved record without words).
 */
export function scenarioBrokenReason(item: TestScenarioCase, run: TestScenarioRun | null): string | null {
  if (run?.state !== 'broken' || (run.actorKind !== 'human' && run.actorKind !== 'ai')) return null
  const reason = run.brokenReason?.trim()
  const servers = (reason === 'definition_changed' && run.definitionVersion !== item.definitionVersion)
    || (reason === 'blocked' && run.legacy && !run.actual)
  const buttons = !!reason && run.actorKind === 'human' && item.checkMethod === 'manual' && BUTTON_BROKEN_WORDS.has(reason)
  return reason && !servers && !buttons ? reason : null
}
const liveEvidence = (run: TestScenarioRun | null) => (run?.evidence ?? []).filter(row => row.state !== 'deleted')
/**
 * One line of the list (the TestScenarioList row the document era drew): the case number as its id, 실시 · 결과 from the
 * scenario's current state, 📎 every evidence file of the run shown (each kind counted in its row, see scenarioEvidenceRow),
 * and the remark counts.
 */
export function scenarioListRow(item: TestScenarioCase, runs: readonly TestScenarioRun[], remarks: readonly TestScenarioRemark[]): TestScenarioRow {
  const execution = scenarioExecution(item), recorded = scenarioRecordedExecution(item), run = scenarioShownRun(item, runs), files = liveEvidence(run)
  const finished = recorded === 'done' || recorded === 'broken' || recorded === 'skipped'
  const count = (kind: TestEvidenceKind) => files.filter(row => scenarioEvidenceRow(row.kind) === kind).length
  const review = item.current?.review ?? null
  return {
    caseId: item.caseLabel, title: item.title, check: item.checkMethod, checker: item.checker,
    result: recorded === 'skipped' ? 'skip' : recorded === 'done' && run?.outcome ? run.outcome : 'not_run',
    resultBy: finished && run ? { kind: run.actorKind === 'human' ? 'human' : 'ai', name: run.actorName ?? '' } : null,
    resultAt: finished ? run?.finishedAt ?? null : null, skipReason: recorded === 'skipped' ? run?.skipReason ?? null : null,
    brokenReason: recorded === 'broken' ? scenarioBrokenReason(item, run) : null,
    execution: execution === 'running' ? 'not_run' : execution, reviewResult: scenarioReviewResult(item), passedAfterFix: !!item.current?.passedAfterFix, retested: !!item.current?.retested,
    reviewNote: review?.note ?? null, reviewedBy: review?.reviewerName ?? null, reviewedAt: review?.createdAt ?? null,
    openRemarks: remarks.filter(remark => remark.state === 'open').length, resolvedRemarks: remarks.filter(remark => remark.state === 'resolved').length,
    evidence: { input: count('input'), log: count('log'), output: count('output'), total: files.length }, stale: false,
  }
}

/** The scenario could not be made for the first case: its refusal is kept as the create failure. */
class EnsureRefused { cause: unknown; constructor(cause: unknown) { this.cause = cause } }

/** One card's scenario as its windows read and write it: the list, each case window and the remark window share it. */
function scenarioCasesStore(first: () => InspectorTarget) {
  let target = first, users = 0
  const status = ref<'loading' | 'none' | 'ready' | 'error'>('loading')
  const view = shallowRef<TestScenarioView | null>(null)
  /** Every case's runs (with their evidence) and remarks, read with the view whenever its change number moves. */
  const runs = shallowRef<Record<string, TestScenarioRun[]>>({})
  const remarks = shallowRef<Record<string, TestScenarioRemark[]>>({})
  /** The review records of the cases a case window shows (its [검수] tab), read by that window (loadReviews). */
  const reviews = shallowRef<Record<string, TestScenarioReview[]>>({})
  const reviewReads = new Map<string, number>()
  const busy = ref<string | null>(null)
  const failure = shallowRef<ScenarioCaseFailure | null>(null)
  const readOnly = computed(() => !!testCardReadOnly(target()))
  let sequence = 0, extrasSeq = -1, timer: ReturnType<typeof setTimeout> | null = null
  const stopPolling = () => { if (timer) clearTimeout(timer); timer = null }

  async function load(): Promise<void> {
    const at = target(), mine = ++sequence
    stopPolling()
    if (!view.value) status.value = 'loading'
    try {
      const summary = await testScenarioOfCard(at.flowId, at.nodeId)
      const read = summary ? await testScenarioRead(summary.scenarioId) : null
      const extras = read && read.changeSeq !== extrasSeq ? await readExtras(read) : null
      if (mine !== sequence) return
      if (extras) { runs.value = extras.runs; remarks.value = extras.remarks; extrasSeq = read!.changeSeq }
      view.value = read; status.value = read ? 'ready' : 'none'
      scenarioCaseCounts.set(scenarioCountKey(at), read ? read.cases.length : null)
      if (users > 0 && read?.cases.some(item => item.current?.runState === 'running')) timer = setTimeout(() => { void load() }, 3000)
    } catch { if (mine === sequence) status.value = 'error' }
  }
  async function readExtras(read: TestScenarioView) {
    const rows = await Promise.all(read.cases.map(async item => {
      const [caseRuns, caseRemarks] = await Promise.all([testScenarioCaseRuns(item.caseId), testScenarioCaseRemarks(item.caseId)])
      return [item.caseId, caseRuns, caseRemarks] as const
    })).catch(() => null)
    return rows && { runs: Object.fromEntries(rows.map(([id, caseRuns]) => [id, caseRuns])), remarks: Object.fromEntries(rows.map(([id, , caseRemarks]) => [id, caseRemarks])) }
  }
  /** One write at a time; a refusal is kept with its code (`keyOf` names it), and the scenario is read again either way. */
  async function write(name: string, failureKey: string | ((error: unknown) => string), call: () => Promise<unknown>): Promise<boolean> {
    if (busy.value || readOnly.value) return false
    busy.value = name; failure.value = null
    try { await call(); return true }
    catch (error) {
      failure.value = { key: typeof failureKey === 'string' ? failureKey : failureKey(error), code: testScenarioErrorOf(error instanceof EnsureRefused ? error.cause : error).code }
      return false
    } finally { busy.value = null; extrasSeq = -1; await load() }
  }
  const scenarioId = () => view.value?.scenario.scenarioId ?? ''
  /** The scenario is made first when the card has none (the first [＋ 케이스 추가]). */
  async function ensured(): Promise<string> {
    if (scenarioId()) return scenarioId()
    const at = target()
    try {
      const made = await testScenarioEnsure(at.flowId, at.nodeId)
      if (!made) throw new Error('scenario_not_made')
      return made.scenarioId
    } catch (error) { throw new EnsureRefused(error) }
  }
  const saveFailure = (error: unknown) => (error instanceof EnsureRefused ? 'guard.create_failed' : 'guard.save_failed')
  /** A case's review records (GET /test-cases/{id}/reviews); the latest read of a case wins, a failed one keeps what is shown. */
  async function loadReviews(caseId: string): Promise<void> {
    const mine = (reviewReads.get(caseId) ?? 0) + 1
    reviewReads.set(caseId, mine)
    try {
      const list = await testScenarioCaseReviews(caseId)
      if (reviewReads.get(caseId) === mine) reviews.value = { ...reviews.value, [caseId]: list }
    } catch { /* the current verdict stays shown */ }
  }

  return {
    status, view, runs, remarks, reviews, loadReviews, busy, failure, readOnly, load,
    join(next: () => InspectorTarget) { target = next; users++ },
    leave() { users = Math.max(0, users - 1); if (!users) stopPolling(); return users },
    ensure: () => write('ensure', 'guard.create_failed', async () => { await ensured() }),
    /** A new case: the scenario first if there is none, then the case with the next free number (removed ones counted). */
    addCase: async (draft: TestScenarioCaseFields): Promise<TestScenarioCase | null> => {
      const out: { made: TestScenarioCase | null } = { made: null }
      const key = testScenarioKey()
      const ok = await write('save', saveFailure, async () => {
        const id = await ensured()
        const removed = await testScenarioRemovedCases(id).catch(() => [] as TestScenarioCase[])
        const labels = [...(view.value?.cases ?? []), ...removed].map(item => item.caseLabel)
        out.made = (await testScenarioCaseAdd(id, nextScenarioCaseLabel(labels), draft, key))[0] ?? null
      })
      return ok ? out.made : null
    },
    /** An existing case: only what the window changed (scenarioCaseChanges), guarded by the version the draft was read at. */
    saveCase: (item: TestScenarioCase, draft: ScenarioCaseDraft) =>
      write('save', 'guard.save_failed', () => testScenarioCaseChange(item.caseId, scenarioCaseChanges(draft), draft.version)),
    removeCase: (caseId: string) => write('remove', 'guard.save_failed', () => testScenarioCaseRemove(caseId)),
    runCase: (caseId: string) => { const key = testScenarioKey(); return write('run', 'window.case.run_failed', () => testScenarioRunCase(caseId, key)) },
    cancelRun: (execId: string) => write('cancel', 'window.case.result_failed', () => testScenarioRunCancel(execId)),
    /**
     * A manual case's execution: on its run in flight, else on a run started for it (one press, one key each). A code case is
     * only recorded as broken, on the case itself: starting its run would execute it.
     */
    recordExecution: (item: TestScenarioCase, entry: TestScenarioResultEntry) => {
      const runKey = testScenarioKey(), resultKey = testScenarioKey()
      return write('result', 'window.case.result_failed', async () => {
        if (item.checkMethod === 'code') {
          if (entry.state !== 'broken') throw new Error('code_case_server_only')
          await testScenarioCaseBroken(item.caseId, entry.reason ?? '', resultKey)
          return
        }
        let execId = item.current?.runState === 'running' ? item.current.execId : null
        if (!execId) execId = (await testScenarioRunCase(item.caseId, runKey))?.execId ?? null
        if (!execId) throw new Error('run_not_started')
        await testScenarioRunResult(execId, entry, resultKey)
      })
    },
    /** 결과: a verdict on the case's latest run, or a 「no run」 fail with its note when it has none. */
    review: (item: TestScenarioCase, verdict: 'pass' | 'fail', note = '') => write('review', 'window.case.review_failed',
      () => testScenarioReviewAdd(scenarioId(), [{ caseId: item.caseId, execId: item.current?.execId ?? null, verdict, note }])),
    addRemark: (caseId: string, body: string) => write('remark', 'window.remark.failed', () => testScenarioRemarkAdd(caseId, body)),
    setRemarkState: (remarkId: string, state: 'open' | 'resolved') => write('remark', 'window.remark.failed', () => testScenarioRemarkState(remarkId, state)),
    uploadEvidence: (execId: string, files: readonly File[], kind: TestEvidenceKind) => write('evidence', 'guard.evidence_failed', async () => {
      for (const file of files) await testScenarioEvidenceUpload(execId, file, kind, testScenarioKey())
    }),
    requestEvidenceDelete: (evidenceId: string) => write('evidence', 'guard.evidence_failed', () => testScenarioEvidenceDeleteRequest(evidenceId)),
  }
}
export type ScenarioCases = ReturnType<typeof scenarioCasesStore>
const scenarioStores = new Map<string, ScenarioCases>()
/** The card's shared scenario: made by its first window, dropped when its last window is gone. */
export function useScenarioCases(target: () => InspectorTarget): ScenarioCases {
  const key = scenarioCountKey(target())
  let store = scenarioStores.get(key)
  if (!store) { store = scenarioCasesStore(target); scenarioStores.set(key, store) }
  const mine = store
  mine.join(target)
  if (getCurrentScope()) onScopeDispose(() => { if (mine.leave() === 0 && scenarioStores.get(key) === mine) scenarioStores.delete(key) })
  return mine
}
/** Reads again every scenario of the Flow a window shows (its cases were changed outside these windows). */
export async function reloadFlowScenarios(flowId: string): Promise<void> {
  const prefix = scenarioCountKey({ flowId, nodeId: '' })
  await Promise.all([...scenarioStores].filter(([key]) => key.startsWith(prefix)).map(([, store]) => store.load()))
}

/**
 * The case window's evidence rows and windows over the scenario API: the files of every run of the case, every kind the
 * server keeps listed in one of the three rows (scenarioEvidenceRow; a file not of the row's own kind is named with its kind),
 * the run shown being this attempt and the earlier runs the previous attempts. A file is added to the run shown;
 * a delete is a request a person decides. It has the shape the document era's rows and windows draw (TestEvidence).
 */
export function useScenarioEvidence(source: () => { item: TestScenarioCase; runs: readonly TestScenarioRun[] } | null, cases: ScenarioCases): TestEvidence {
  const files = ref<TestSpecEvidenceFile[]>([])
  const previews = reactive<Record<string, TestSpecEvidencePreview>>({})
  const attempt = ref(1), ready = ref(false), busy = ref(false), failure = ref('')
  const target = ref<string | null>(null)
  const previewKinds = new Set<TestEvidenceKind>()
  const urls = new Set<string>()
  const kinds: readonly TestEvidenceKind[] = ['input', 'log', 'output']
  if (getCurrentScope()) onScopeDispose(() => { for (const url of urls) URL.revokeObjectURL(url); urls.clear() })
  watch(source, (at) => {
    if (!at) { files.value = []; ready.value = false; target.value = null; return }
    const ordered = scenarioRunsInOrder(at.runs), shown = scenarioShownRun(at.item, at.runs)
    attempt.value = shown ? ordered.findIndex(run => run.execId === shown.execId) + 1 : ordered.length + 1
    target.value = shown?.execId ?? null
    files.value = ordered.flatMap((run, index) => liveEvidence(run).map((row) => {
      const kind = scenarioEvidenceRow(row.kind)
      return { key: row.evidenceId, filename: row.kind === kind ? row.evidenceId : `${row.kind}_${row.evidenceId}`, download_url: '', preview_url: '',
        test_evidence: { kind, attempt: index + 1 } }
    }))
    ready.value = true
    for (const kind of previewKinds) void loadPreviews(kind)
  }, { immediate: true })
  const byKind = computed(() => Object.fromEntries(kinds.map(kind => [kind, files.value.filter(file => file.test_evidence.kind === kind).reverse()])) as Record<TestEvidenceKind, TestSpecEvidenceFile[]>)
  const locked = computed(() => cases.readOnly.value || !target.value)
  async function loadPreviews(kind: TestEvidenceKind) {
    previewKinds.add(kind)
    await Promise.all(byKind.value[kind].filter(file => !previews[file.key]).map(async (file) => {
      try {
        const result: TestSpecEvidencePreview = await testScenarioEvidencePreview(file.key)
        if (result.kind === 'image') {
          const src = URL.createObjectURL(await testScenarioEvidenceDownload(file.key))
          urls.add(src); result.src = src
        }
        previews[file.key] = result
      } catch { /* the file can still be downloaded */ }
    }))
  }
  async function act(call: () => Promise<boolean>) {
    if (busy.value || !ready.value || locked.value) return
    busy.value = true; failure.value = ''
    try { if (!await call()) failure.value = cases.failure.value?.code ?? 'error' } finally { busy.value = false }
  }
  return {
    files, byKind, previews, attempt, ready, busy, locked, failure,
    previous: (file: TestSpecEvidenceFile) => file.test_evidence.attempt < attempt.value,
    refresh: () => cases.load(),
    upload: (items: File[], kind: TestEvidenceKind) => act(() => (items.length && target.value ? cases.uploadEvidence(target.value, items, kind) : Promise.resolve(true))),
    remove: (file: TestSpecEvidenceFile) => act(() => cases.requestEvidenceDelete(file.key)),
    download: async (file: TestSpecEvidenceFile) => {
      try {
        const url = URL.createObjectURL(await testScenarioEvidenceDownload(file.key)), anchor = document.createElement('a')
        anchor.href = url; anchor.download = file.filename; document.body.appendChild(anchor); anchor.click(); anchor.remove()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
      } catch (error) { failure.value = String(error) }
    },
    loadPreviews,
    forgetPreviews: (kind: TestEvidenceKind) => { previewKinds.delete(kind) },
  }
}
