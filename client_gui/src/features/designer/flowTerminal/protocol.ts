// The WebSocket frames of the terminal: JSON text frames both ways.
export type ExitReason = 'closed' | 'shell_exit' | 'error'
/** Why a shell is over: the exit frame's reasons, and `reboot`, which only a refused reattach reports. */
export type EndReason = ExitReason | 'reboot'
export type ServerMessage =
  /** The recent output of the shell, once, first on every connection (empty for a new shell). */
  | { type: 'replay'; data: string }
  | { type: 'output'; data: string }
  | { type: 'busy'; value: boolean }
  | { type: 'card_running'; value: boolean }
  /** The shell moved to another screen; it goes on, and the socket closes. */
  | { type: 'detached' }
  /** `message`: why the shell could not start (e.g. pywinpty missing → `pip install -r server/requirements.txt`). */
  | { type: 'exit'; reason: ExitReason; code: number | null; message?: string }

const EXIT_REASONS: readonly string[] = ['closed', 'shell_exit', 'error']

/** One server frame, or null for anything that is not a frame of the contract (it is ignored). */
export function parseServerMessage(raw: unknown): ServerMessage | null {
  if (typeof raw !== 'string') return null
  let value: unknown
  try { value = JSON.parse(raw) } catch { return null }
  if (!value || typeof value !== 'object') return null
  const { type, data, value: flag, reason, code, message } = value as Record<string, unknown>
  if (type === 'replay' && typeof data === 'string') return { type: 'replay', data }
  if (type === 'output' && typeof data === 'string') return { type: 'output', data }
  if (type === 'busy' && typeof flag === 'boolean') return { type: 'busy', value: flag }
  if (type === 'card_running' && typeof flag === 'boolean') return { type: 'card_running', value: flag }
  if (type === 'detached') return { type: 'detached' }
  if (type === 'exit') {
    const known = typeof reason === 'string' && EXIT_REASONS.includes(reason)
    const exit: Extract<ServerMessage, { type: 'exit' }> = { type: 'exit', reason: known ? reason as ExitReason : 'error', code: typeof code === 'number' ? code : null }
    if (typeof message === 'string' && message) exit.message = message
    return exit
  }
  return null
}

export const inputFrame = (data: string) => JSON.stringify({ type: 'input', data })
export const resizeFrame = (cols: number, rows: number) =>
  JSON.stringify({ type: 'resize', cols: Math.max(1, Math.floor(cols)), rows: Math.max(1, Math.floor(rows)) })
