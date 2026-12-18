import { computed, h, nextTick, onBeforeUnmount, ref, render, watch } from 'vue'
import ToastHost, { type ToastHostItem } from '@/components/ui/ToastHost.vue'
import { testSpecCasePayload, type TestCaseCheck, type TestCaseChecker, type TestCaseExecution, type TestEvidenceKind, type TestSpecCaseDetail, type TestSpecCasePayload, type TestSpecResultEntry } from '@/features/document'
import type ModelessShell from '@/components/ui/ModelessShell.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { useTestCard, type TestCardWindowKind } from '../useTestCard'
import type { CasesPin } from '../testCardSession'
import type { TsBase } from '@/features/documentWindow'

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
