// Reports of run starts that met trouble, for the server log: a start the browser could not deliver leaves no trace on the
// server otherwise. A fixed schema only; URLs, messages and response bodies never enter storage. A report waits in this
// browser, per user, until the server has taken it; in this tab's memory when the browser's storage refuses it.
export interface RunStartReport {
  id: string
  projectId: string
  flowId: string
  commandRequestId: string | null
  mode: 'step' | 'full'
  stage: string
  /** `recovered`: the click ran after all; `not_run`: it ended without a run or a failure (a cancel, a closed gate). */
  outcome: 'recovered' | 'not_run' | 'rejected' | 'unconfirmed' | 'failed'
  /** The last answer's HTTP status, or null (no answer). */
  status: number | null
  code: string | null
  /** The tries the server did not settle. */
  misses: number
  elapsedMs: number
  occurredAt: string
  requestId: string | null
}
type Send = (body: Record<string, unknown>) => Promise<unknown>

const LIMIT = 50
const DAY_MS = 86_400_000
const key = (owner: string) => `flowgate.user.${owner}.run-start-reports`

/** The server's body. */
function toBody(r: RunStartReport): Record<string, unknown> {
  return {
    id: r.id, project_id: r.projectId, flow_id: r.flowId, command_request_id: r.commandRequestId, mode: r.mode, stage: r.stage,
    outcome: r.outcome, status: r.status, code: r.code, misses: r.misses,
    elapsed_ms: Math.min(DAY_MS, Math.max(0, Math.round(r.elapsedMs))), occurred_at: r.occurredAt, request_id: r.requestId,
  }
}

/** The waiting reports the browser's storage refused (a full quota), per user. */
const unstored = new Map<string, Array<Record<string, unknown>>>()

export function readRunStartReports(owner: string): Array<Record<string, unknown>> {
  const kept = unstored.get(owner)
  if (kept) return kept
  try {
    const rows: unknown = JSON.parse(localStorage.getItem(key(owner)) ?? '[]')
    return Array.isArray(rows) ? rows.filter((r) => !!r && typeof r === 'object' && typeof r.id === 'string').slice(-LIMIT) : []
  } catch { return [] }
}

function save(owner: string, rows: Array<Record<string, unknown>>) {
  const waiting = rows.slice(-LIMIT)
  try {
    if (waiting.length) localStorage.setItem(key(owner), JSON.stringify(waiting))
    else localStorage.removeItem(key(owner))
    unstored.delete(owner)
  } catch { unstored.set(owner, waiting) }
}

const flushing = new Set<string>()

/** Sends the waiting reports, oldest first. No answer keeps the rest; a report the server refuses as invalid is dropped. */
export async function flushRunStartReports(owner: string, send: Send): Promise<void> {
  if (!owner || flushing.has(owner)) return
  flushing.add(owner)
  try {
    for (let next = readRunStartReports(owner)[0]; next; next = readRunStartReports(owner)[0]) {
      const id = next.id
      try { await send(next) } catch (error) {
        const status = (error as { response?: { status?: number } } | null)?.response?.status
        if (status !== 404 && status !== 422) break
      }
      const rest = readRunStartReports(owner).filter((r) => r.id !== id)
      save(owner, rest)
    }
  } finally { flushing.delete(owner) }
}

export async function addRunStartReport(owner: string, report: RunStartReport, send: Send): Promise<void> {
  if (!owner) return
  save(owner, [...readRunStartReports(owner).filter((r) => r.id !== report.id), toBody(report)])
  await flushRunStartReports(owner, send)
}
