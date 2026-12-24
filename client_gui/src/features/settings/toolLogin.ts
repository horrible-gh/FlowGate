// The logins and connection tests of Claude, Codex and Gemini. The state lives here and not in the Tool installation
// screen, so a login goes on while another screen is shown: App.vue mounts `ToolLoginWindows` once, and the screen only
// starts a login and shows how it goes. Each tool has one window; without a window nothing is asked of the server.
//
// A pasted code is passed on and never kept: not in this state, not in the storage, not in a log.
import { reactive, readonly } from 'vue'
import i18n from '@shared/i18n'
import { normalizeApiError } from '@shared/apiErrors'
import { probeSystemAi } from '@/features/ai'
import {
  TOOLS_POLL_MS,
  cancelToolLogin,
  fetchToolLogin,
  postToolLogin,
  postToolLoginCode,
  toolsErrorCode,
  type LoginTool,
  type ToolLoginView,
  type ToolProvider,
} from './systemToolsApi'

export const LOGIN_TOOLS: readonly LoginTool[] = ['claude', 'codex', 'gemini']

export interface ConnectionTest {
  /** `unknown`: the command started, but the AI did not answer in time. */
  status: 'testing' | 'connected' | 'required' | 'unknown' | 'failed'
  /** Code of why it did not pass (gui.settings.tools.test_error). */
  reason: string | null
  /** The words of a test request that itself failed. */
  message: string | null
  /** The last output of the command. */
  output: string
}

interface ToolLogin {
  open: boolean
  minimized: boolean
  /** Grows when an open window is asked for again: it comes to the front. */
  raise: number
  /** The last answer of the server; null until the start is answered. */
  view: ToolLoginView | null
  /** Code of why the login ended without success. */
  failure: string | null
  sending: boolean
  /** Code of why the last pasted code was not taken. */
  codeError: string | null
  /** The AI provider the connection is tested with; null when the tool is not registered as one. */
  provider: ToolProvider | null
}

export type LoginPhase = 'starting' | 'waiting' | 'checking' | 'failed' | 'done'

const OUTPUT_CHARS = 160

const closed = (raise = 0): ToolLogin => ({
  open: false, minimized: false, raise, view: null, failure: null, sending: false, codeError: null, provider: null,
})
const logins = reactive<Record<LoginTool, ToolLogin>>({ claude: closed(), codex: closed(), gemini: closed() })
const tests = reactive<Partial<Record<LoginTool, ConnectionTest>>>({})

export const toolLogins = readonly(logins)
export const connectionTests = readonly(tests)

/** Where the login of an open window is; null without a window. */
export function loginPhase(tool: LoginTool): LoginPhase | null {
  const login = logins[tool]
  if (!login.open) return null
  if (login.failure) return 'failed'
  if (login.sending) return 'checking'
  const state = login.view?.state ?? 'starting'
  return state === 'cancelled' ? null : state
}

// ── Words ──────────────────────────────────────────────────────────────────────────────
function worded(group: string, code: string | null): string {
  const key = `gui.settings.tools.${group}.${code}`
  return String(i18n.global.t(code && i18n.global.te(key) ? key : `gui.settings.tools.${group}.failed`))
}

export const toolErrorText = (code: string | null): string => worded('errors', code)

/** Why a connection test did not pass; empty when there is nothing to say. */
export const testReasonText = (test: ConnectionTest | undefined): string =>
  test?.message ?? (test?.reason ? worded('test_error', test.reason) : '')

// ── Following a login ──────────────────────────────────────────────────────────────────
// A step is a request and the reads that follow it. Whatever belongs to an earlier step of the tool is dropped.
const steps: Record<LoginTool, number> = { claude: 0, codex: 0, gemini: 0 }
const timers: Partial<Record<LoginTool, ReturnType<typeof setTimeout>>> = {}

function nextStep(tool: LoginTool): number {
  clearTimeout(timers[tool])
  steps[tool] += 1
  return steps[tool]
}

function dropWindow(tool: LoginTool): void {
  nextStep(tool)
  logins[tool] = closed(logins[tool].raise)
}

function follow(tool: LoginTool, step: number): void {
  timers[tool] = setTimeout(() => { void poll(tool, step) }, TOOLS_POLL_MS)
}

async function poll(tool: LoginTool, step: number): Promise<void> {
  const id = logins[tool].view?.id
  if (!id || step !== steps[tool]) return
  try {
    const view = await fetchToolLogin(id)
    if (step === steps[tool]) take(tool, step, view)
  } catch (error) {
    if (step !== steps[tool]) return
    const { network, status } = normalizeApiError(error)
    if (network || (status ?? 0) >= 500) follow(tool, step)     // the connection may come back
    else logins[tool].failure = toolsErrorCode(error)
  }
}

function take(tool: LoginTool, step: number, view: ToolLoginView): void {
  const login = logins[tool]
  if (view.state === 'cancelled') {                             // e.g. started again on another screen
    dropWindow(tool)
    return
  }
  login.view = view
  if (view.state !== 'waiting') login.codeError = null
  if (view.state === 'failed') login.failure = view.error ?? 'login_failed'
  else if (view.state === 'done') signedIn(tool, login.provider)
  else follow(tool, step)
}

/** What an earlier test said about the login no longer holds. */
function signedIn(tool: LoginTool, provider: ToolProvider | null): void {
  if (provider) void testConnection(tool, provider)
  else delete tests[tool]
}

// ── What the screen and the windows call ───────────────────────────────────────────────
export async function startToolLogin(tool: LoginTool, provider: ToolProvider | null): Promise<void> {
  const step = nextStep(tool)
  logins[tool] = { ...closed(logins[tool].raise + 1), open: true, provider }
  try {
    const view = await postToolLogin(tool)
    if (step === steps[tool]) take(tool, step, view)
    else if (view.state !== 'failed') await cancelOnServer(tool, view.id, provider)
  } catch (error) {
    if (step === steps[tool]) logins[tool].failure = toolsErrorCode(error)
  }
}

/** Brings the window of a login back, also a minimized one, in front of the others. */
export function showToolLogin(tool: LoginTool): void {
  logins[tool].minimized = false
  logins[tool].raise += 1
}

export function setToolLoginMinimized(tool: LoginTool, minimized: boolean): void {
  logins[tool].minimized = minimized
}

export async function sendToolLoginCode(tool: LoginTool, code: string): Promise<void> {
  const login = logins[tool]
  const id = login.view?.id
  if (!id || loginPhase(tool) !== 'waiting') return
  const step = nextStep(tool)
  login.sending = true
  login.codeError = null
  try {
    const view = await postToolLoginCode(id, code)
    if (step !== steps[tool]) return
    login.sending = false
    take(tool, step, view)
  } catch (error) {
    if (step !== steps[tool]) return
    login.sending = false
    const refusal = toolsErrorCode(error)
    if (refusal === 'login_not_found') {
      login.failure = refusal
    } else {
      login.codeError = refusal
      follow(tool, step)                // without an answer the code may have arrived: the next read tells
    }
  }
}

/** The try again of the window: a login that was saved is only tested again. */
export function retryToolLogin(tool: LoginTool): void {
  const { provider } = logins[tool]
  const status = tests[tool]?.status
  if (loginPhase(tool) === 'done' && provider && status !== 'required') void testConnection(tool, provider)
  else void startToolLogin(tool, provider)
}

/** Closes the window. A login that has not ended is cancelled; an ended one keeps its result. */
export function closeToolLogin(tool: LoginTool): void {
  const phase = loginPhase(tool)
  const { view, provider } = logins[tool]
  dropWindow(tool)
  if (view && (phase === 'waiting' || phase === 'checking' || phase === 'starting')) void cancelOnServer(tool, view.id, provider)
}

async function cancelOnServer(tool: LoginTool, id: string, provider: ToolProvider | null): Promise<void> {
  try {
    const ended = await cancelToolLogin(id)
    // It was being saved already, so the tool is logged in.
    if (ended.state === 'done' && !logins[tool].open) signedIn(tool, provider)
  } catch {
    // The next login of the tool cancels this one, and the server ends it at its time limit.
  }
}

/** After a reinstall or a deletion: its window closes and what a test said is forgotten. The server ended the login. */
export function forgetTool(tool: LoginTool): void {
  dropWindow(tool)
  delete tests[tool]
}

/** The windows are gone, so nothing follows the logins any more. */
export function dropToolLoginWindows(): void {
  LOGIN_TOOLS.forEach(dropWindow)
}

// ── Connection test ────────────────────────────────────────────────────────────────────
const result = (status: ConnectionTest['status'], extra: Partial<ConnectionTest> = {}): ConnectionTest =>
  ({ status, reason: null, message: null, output: '', ...extra })

export async function testConnection(tool: LoginTool, provider: ToolProvider): Promise<void> {
  tests[tool] = result('testing')
  const started = tests[tool]
  const ended = await runTest(provider)
  // A reinstall, a deletion or a newer test meanwhile replaced this one.
  if (tests[tool] === started) tests[tool] = ended
}

async function runTest(provider: ToolProvider): Promise<ConnectionTest> {
  try {
    const answer = await probeSystemAi({ ...provider, enabled: true })
    if (answer.status === 'ok') return result('connected')
    if (answer.status === 'login_required') return result('required')
    // Still running when the server stopped it: it started, but nothing says that the AI answers.
    if (answer.status === 'launched') return result('unknown', { reason: 'no_answer_in_time' })
    return result('failed', { reason: answer.reason || 'failed', output: (answer.stderr_tail ?? '').trim().slice(-OUTPUT_CHARS) })
  } catch (error) {
    return result('failed', { reason: 'failed', message: error instanceof Error ? error.message : null })
  }
}
