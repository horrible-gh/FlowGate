// The command card (Run) in the Inspector: pure helpers of its two lines and its two detail windows. No Vue, no API.
// Message keys are relative to `gui.inspector.commandCard`.

export type CommandCardTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

export const COMMAND_MAX_LENGTH = 2000
export const COMMANDS_MAX = 50
export const TIMEOUT_MIN = 1
export const TIMEOUT_MAX = 3600
export const TIMEOUT_DEFAULT = 300
/** The server keeps this many characters from the end of a command's output. */
export const OUTPUT_MAX_LENGTH = 4000
/** The lines of a failed command's output the run list shows. */
export const OUTPUT_LAST_LINES = 3

export interface CommandFacts {
  readonly command: string
  readonly cwd: string
  readonly timeoutSeconds: number
  readonly onFailure: 'stop' | 'continue'
}

/** One command as the form holds it (the time limit is the text typed). */
export interface CommandDraft {
  /** Stable within a window, so a moved line keeps its selection. */
  readonly id: number
  command: string
  cwd: string
  timeout: string
  onFailure: 'stop' | 'continue'
}

let draftSeq = 0

export function commandDraftOf(facts: CommandFacts | null): CommandDraft {
  return {
    id: ++draftSeq,
    command: facts?.command ?? '',
    cwd: facts && facts.cwd !== '.' ? facts.cwd : '',
    timeout: String(facts?.timeoutSeconds ?? TIMEOUT_DEFAULT),
    onFailure: facts?.onFailure ?? 'stop',
  }
}

export type CommandProblem = 'command_required' | 'command_too_long' | 'command_one_line' | 'cwd_invalid' | 'timeout_range'

/** What the form sees wrong with a command before sending, or null. */
export function commandProblem(draft: CommandDraft): CommandProblem | null {
  const command = draft.command.trim()
  if (!command) return 'command_required'
  if (command.length > COMMAND_MAX_LENGTH) return 'command_too_long'
  if (/[\r\n\t]/.test(command)) return 'command_one_line'
  const cwd = draft.cwd.trim()
  if (cwd && (cwd.startsWith('/') || cwd.startsWith('\\') || /^[A-Za-z]:/.test(cwd) || cwd.split(/[\\/]/).includes('..'))) return 'cwd_invalid'
  const timeout = Number(draft.timeout)
  if (!/^\d+$/.test(draft.timeout.trim()) || timeout < TIMEOUT_MIN || timeout > TIMEOUT_MAX) return 'timeout_range'
  return null
}

/** Typed or pasted text as the one line a command is: each run of line breaks and tabs is a space. */
export function commandOneLine(text: string): string {
  return text.replace(/[\r\n\t]+/g, ' ')
}

export function commandFactsOf(draft: CommandDraft): CommandFacts {
  return {
    command: draft.command.trim(),
    cwd: draft.cwd.trim() || '.',
    timeoutSeconds: Number(draft.timeout),
    onFailure: draft.onFailure,
  }
}

/** The drafts say what the stored list already says. */
export function commandDraftsUnchanged(drafts: readonly CommandDraft[], stored: readonly CommandFacts[]): boolean {
  if (drafts.length !== stored.length) return false
  return drafts.every((draft, index) => {
    if (commandProblem(draft)) return false
    const facts = commandFactsOf(draft)
    const before = stored[index]
    return facts.command === before.command && facts.cwd === before.cwd
      && facts.timeoutSeconds === before.timeoutSeconds && facts.onFailure === before.onFailure
  })
}

/** The list with the item at `index` moved by `delta` (-1 up, +1 down); the same list when it cannot move. */
export function commandsMoved<T>(list: readonly T[], index: number, delta: number): T[] {
  const to = index + delta
  const out = [...list]
  if (index < 0 || index >= out.length || to < 0 || to >= out.length) return out
  const [item] = out.splice(index, 1)
  out.splice(to, 0, item)
  return out
}

/** A command line shortened for a one-line preview. */
export function commandPreview(command: string, max = 36): string {
  const line = command.trim()
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

export interface CommandLineText {
  readonly key: string
  readonly params: Readonly<Record<string, string | number>>
}

/** The Command line's summary: the count only ("2 items"); null for none. */
export function commandsSummary(count: number): CommandLineText | null {
  if (count <= 0) return null
  return { key: 'commands.summary', params: { count } }
}

export interface RunFacts {
  readonly status: string
  readonly total: number
  readonly succeeded: number
  readonly stoppedAt: number | null
  readonly current: number | null
}

export interface RunLine extends CommandLineText {
  readonly tone: CommandCardTone
}

/** How a run is named: Running 1/3 · Success 3/3 · Partial failure 2/3 · Stopped at 1/2 · Aborted. */
export function commandRunLine(run: RunFacts): RunLine {
  const params = {
    total: run.total,
    succeeded: run.succeeded,
    stopped: run.stoppedAt ?? 0,
    current: run.current ?? Math.min(run.succeeded + 1, Math.max(run.total, 1)),
  }
  if (run.status === 'running') return { key: 'run.running', params, tone: 'info' }
  if (run.status === 'succeeded') return { key: 'run.succeeded', params, tone: 'success' }
  if (run.status === 'partial') return { key: 'run.partial', params, tone: 'warning' }
  if (run.status === 'interrupted') return { key: 'run.interrupted', params, tone: 'danger' }
  return { key: run.stoppedAt ? 'run.stopped' : 'run.failed', params, tone: 'danger' }
}

/** The Run log line's one badge: Running · Success 2/2 · Partial failure 1/2 · Failed 1/2 · Aborted (no run no., time or stop point). */
export function commandRunBadge(run: RunFacts): RunLine {
  const params = { total: run.total, succeeded: run.succeeded }
  if (run.status === 'running') return { key: 'badge.running', params: {}, tone: 'info' }
  if (run.status === 'succeeded') return { key: 'badge.succeeded', params, tone: 'success' }
  if (run.status === 'partial') return { key: 'badge.partial', params, tone: 'warning' }
  if (run.status === 'interrupted') return { key: 'badge.interrupted', params: {}, tone: 'danger' }
  return { key: 'badge.failed', params, tone: 'danger' }
}

const RESULT_TONES: Readonly<Record<string, CommandCardTone>> = {
  pending: 'neutral', running: 'info', succeeded: 'success', failed: 'danger', timed_out: 'danger', skipped: 'neutral',
}
const RESULT_KEYS = Object.keys(RESULT_TONES)

/** A command result's name key (`result.<status>`; an unknown status reads as failed) and tone. */
export function commandResultView(status: string): { key: string; tone: CommandCardTone } {
  const known = RESULT_KEYS.includes(status) ? status : 'failed'
  return { key: `result.${known}`, tone: RESULT_TONES[known] }
}

/** One command of a run as the run list and the command window show it. */
export interface ResultFacts {
  readonly index: number
  readonly command: string
  readonly cwd: string
  readonly timeoutSeconds: number | null
  readonly onFailure: 'stop' | 'continue'
  readonly status: string
  readonly exitCode: number | null
  readonly startedAt: string | null
  readonly finishedAt: string | null
  readonly durationMs: number | null
  readonly outputTail: string
  readonly outputTruncated: boolean
}

export const commandFailed = (status: string): boolean => commandResultView(status).tone === 'danger'

/** The last lines of an output, without the blank ones at its end ('' for no output). */
export function commandLastLines(output: string, count = OUTPUT_LAST_LINES): string {
  return output.trimEnd().split('\n').slice(-count).join('\n')
}

/** A command line cut at its spaces (the spaces kept), so a screen can wrap it between arguments. */
export function commandWords(command: string): string[] {
  return command.split(/( +)/).filter(Boolean)
}

const two = (value: number) => String(value).padStart(2, '0')

/** An ISO time as the local clock time `HH:MM:SS` ('' when it does not parse). */
export function commandClock(iso: string | null, seconds = true): string {
  if (!iso) return ''
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return ''
  return `${two(at.getHours())}:${two(at.getMinutes())}${seconds ? `:${two(at.getSeconds())}` : ''}`
}

/** Whole seconds a duration took (at least 1 for anything that ran), or null. */
export function commandSeconds(durationMs: number | null): number | null {
  if (durationMs === null || durationMs < 0) return null
  return Math.max(1, Math.round(durationMs / 1000))
}

/** `10:36:10 ~ 10:36:11`; only the start while the command runs; '' when it never started. */
export function commandClockSpan(startedAt: string | null, finishedAt: string | null): string {
  const from = commandClock(startedAt)
  const to = commandClock(finishedAt)
  return from && to ? `${from} ~ ${to}` : from
}

/** Whole seconds between two ISO times, or null. */
export function commandSpanSeconds(startedAt: string | null, finishedAt: string | null): number | null {
  if (!startedAt || !finishedAt) return null
  const span = new Date(finishedAt).getTime() - new Date(startedAt).getTime()
  return Number.isNaN(span) ? null : commandSeconds(span)
}

export interface CommandCardFailure {
  /** Message key under `failure.`. */
  readonly key: string
  /** The server's own words, or ''. */
  readonly message: string
  /** `commands[2].command` -> 2 (the 0-based command the refusal names), or null. */
  readonly index: number | null
}

const FAILURE_CODES = ['commands_running', 'commands_changed', 'node_not_found', 'node_not_command_card', 'command_cards_unavailable', 'flow_disposed']

/** A refused call as the screen words it. */
export function commandCardFailure(error: { code: string | null; status: number | null; network: boolean; message: string; field: string | null; reason: string | null }): CommandCardFailure {
  const match = /^commands\[(\d+)\]/.exec(error.field ?? '')
  const index = match ? Number(match[1]) : null
  if (error.network) return { key: 'network', message: '', index }
  if (error.code && FAILURE_CODES.includes(error.code)) return { key: error.code, message: '', index }
  if (error.status === 403) return { key: 'forbidden', message: '', index }
  if (error.code === 'invalid_request') return { key: 'invalid', message: [error.field, error.reason].filter(Boolean).join(': '), index }
  return { key: 'other', message: error.message, index }
}

/**
 * Whether the selected view keeps a person from changing or running the card's commands (✎ · ▶ · [다시 실행]).
 * The commands are the card's own, not the revision's, and the server takes a change or a run in any run state, so a
 * revision view stays open when it shows the Flow's latest revision (`viewsLatest`: confirmed and not run yet, a run
 * that stopped at this card with an error, a run that ended) or the revision the Flow's Graph run goes on with
 * (`editLock` `run`). An archived Flow, an ownership conflict and a past revision stay locked.
 */
export function commandCardViewLocked(
  target: { readonly readOnly: string | null; readonly editLock?: string | null; readonly viewsLatest?: boolean } | null | undefined,
): boolean {
  if (!target?.readOnly) return false
  if (target.readOnly !== 'revision') return true
  return !(target.viewsLatest === true || target.editLock === 'run')
}

const WORKTREE_UNAVAILABLE = /^worktree_unavailable(?::\s*([\s\S]*))?$/

/** The words for the server's own `worktree_unavailable[: reason]` note on a command that was not run, or null. */
export function commandOutputNote(output: string): CommandLineText | null {
  const match = WORKTREE_UNAVAILABLE.exec(output.trim())
  return match ? { key: 'window.output_worktree', params: { reason: (match[1] ?? '').trim() || 'worktree_missing' } } : null
}
