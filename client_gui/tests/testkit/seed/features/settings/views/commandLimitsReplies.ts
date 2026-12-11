// Command limits replies: the server's limits and status bodies for the system command screen, and the routes that serve them.
import type { CommandLimitsStatus, CommandLimitsView, CommandQueue, CommandQueueItem, RuntimeItem } from '@/features/settings/systemRuntimeApi'
import { apiFake } from '@testkit/network/apiFake'

export const LIMITS_READ = 'GET /api/v1/system/command-limits'
export const LIMITS_SAVE = 'PATCH /api/v1/system/command-limits'
export const LIMITS_STATUS = 'GET /api/v1/system/command-limits/status'
export const FORCE_END = 'POST /api/v1/system/command-limits/queue/:line/:id/force-end'

const int = (key: string, value: number, def: number, min: number, max: number): RuntimeItem =>
  ({ key, kind: 'int', value, default: def, min, max })

/** The limits answer. `ai_ram` and `card_n` change one line; `budget` is the effective budget in MiB; `enforced` = a RAM ceiling can be applied. */
export function limits(over: Partial<Record<'ai_ram' | 'card_n' | 'budget', number>> = {}, enforced = true): CommandLimitsView {
  const line = (name: 'selfcheck' | 'ai' | 'card' | 'test', cpu: number, ram: number, n: number) => ({
    line: name,
    cpu: int(`command_${name}_cpu`, cpu, cpu, 1, 16),
    ram_mb: int(`command_${name}_ram_mb`, ram, ram, 64, 1048576),
    concurrency: int(`command_${name}_concurrency`, n, 2, 0, 64),
  })
  return {
    lines: [line('selfcheck', 2, 3072, 2), line('ai', 2, over.ai_ram ?? 3072, 2), line('card', 1, 2048, over.card_n ?? 2), line('test', 2, 3072, 1)],
    budget: { ...int('command_ram_budget_mb', 0, 0, 0, 1048576), effective_mb: over.budget ?? 16384, source: 'auto', auto_mb: 16384 },
    wait_sec: int('command_wait_sec', 1800, 1800, 1, 86400),
    selfcheck: {
      serial_reserve: int('selfcheck_serial_reserve', 1, 1, 0, 3),
      queue_wait_sec: int('selfcheck_queue_wait_sec', 1800, 1800, 1, 86400),
      unblocked: { key: 'selfcheck_unblocked', kind: 'names', value: '', default: '', min: null, max: null, groups: [], fetch_and_run: [] },
    },
    ram_limit: enforced ? { enforced: true, mechanism: 'cgroup_v2', reason: null } : { enforced: false, mechanism: null, reason: 'cgroup_not_delegated' },
    processors: 16,
  }
}

/** The limits answer of a server that could not read its RAM: no effective budget and no automatic one. */
export const unknownBudget = (view: CommandLimitsView): CommandLimitsView =>
  ({ ...view, budget: { ...view.budget, effective_mb: null, auto_mb: null } })

export const emptyQueue = (): CommandQueue => ({ waiting: [], running: [] })

export function status(enforced = true): CommandLimitsStatus {
  return {
    ram_limit: enforced ? { enforced: true, mechanism: 'cgroup_v2', reason: null } : { enforced: false, mechanism: null, reason: 'cgroup_not_delegated' },
    budget: { value_mb: 16384, source: 'auto', auto_mb: 16384, reserved_mb: 3072, limit_total_mb: 16384, applied: enforced, physical_mb: 28672 },
    lines: [
      { line: 'selfcheck', cpu: 2, ram_mb: 3072, concurrency: 2, running: 1, waiting: 2, peak_7d_mb: 2662.4, queue: emptyQueue() },
      { line: 'ai', cpu: 2, ram_mb: 3072, concurrency: 2, running: 0, waiting: 0, peak_7d_mb: null, queue: emptyQueue() },
      { line: 'card', cpu: 1, ram_mb: 2048, concurrency: 2, running: 0, waiting: 0, peak_7d_mb: null, queue: emptyQueue() },
      { line: 'test', cpu: 2, ram_mb: 3072, concurrency: 1, running: 0, waiting: 0, peak_7d_mb: null, queue: emptyQueue() },
    ],
    processors: 16,
  }
}

export const queueItem = (id: string, line: CommandQueueItem['line'], state: CommandQueueItem['status'], enqueued: string | null,
  started: string | null = null, summary: string | null = `cmd ${id}`): CommandQueueItem =>
  ({ request_id: id, line, summary, status: state, enqueued_at: enqueued, started_at: started })

/** The status answer with the given queue lists on their lines; the other lines have an empty queue. */
export function withQueue(rows: Partial<Record<CommandQueueItem['line'], CommandQueue>>): CommandLimitsStatus {
  const base = status()
  return { ...base, lines: base.lines.map((l) => ({ ...l, queue: rows[l.line] ?? emptyQueue() })) }
}

/** Serve the limits read, the status read and the save (which answers with the same limits unless a test replaces it). */
export function serveCommandLimits(view: CommandLimitsView = limits(), live: CommandLimitsStatus = status()) {
  return {
    read: apiFake.on(LIMITS_READ, apiFake.ok(view)),
    live: apiFake.on(LIMITS_STATUS, apiFake.ok(live)),
    save: apiFake.on(LIMITS_SAVE, apiFake.ok(view)),
  }
}
