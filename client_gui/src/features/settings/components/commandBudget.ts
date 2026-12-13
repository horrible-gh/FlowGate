// Command execution screen (F127-4): the arithmetic of the RAM budget bar and the limit table, kept out of the
// components so it can be checked on its own. Values are MiB as the server sends them.

import type { CommandQueue, CommandQueueItem } from '../systemRuntimeApi'

export interface LimitLine {
  ram_mb: number
  concurrency: number
}

/** Σ RAM × concurrency: what the lines hold when every one of them is full. */
export const limitTotal = (lines: readonly LimitLine[]) =>
  lines.reduce((sum, line) => sum + Math.max(0, line.ram_mb) * Math.max(0, line.concurrency), 0)

/** A line the server refuses at once (ram_over_budget): it may run (concurrency > 0) but one command
 *  of it needs more RAM than the whole budget. Never when the budget is unknown (null): then the
 *  server takes no budget at all. */
export const overBudget = (line: LimitLine, budgetMb: number | null) =>
  budgetMb !== null && line.concurrency > 0 && line.ram_mb > budgetMb

export interface BudgetBar {
  /** the part of the limit total that fits in the budget, % of the bar */
  fitPct: number
  /** the part over the budget, % of the bar (0 = fits) */
  overPct: number
  /** where the budget ends, % of the bar; null = no budget known, no mark */
  budgetPct: number | null
  /** held right now, % of the bar */
  heldPct: number
  overMb: number
}

const pct = (part: number, whole: number) => (whole > 0 ? Math.round((part / whole) * 1000) / 10 : 0)

/** The bar is as long as the larger of the budget and the limit total, so an overflow shows past
 *  the budget mark instead of being cut off. `budgetMb` null (the server could not read its RAM):
 *  the bar is the limit total alone, with no mark and nothing over. */
export function budgetBar(budgetMb: number | null, totalMb: number, heldMb: number): BudgetBar {
  const total = Math.max(0, totalMb)
  if (budgetMb === null) {
    const scale = Math.max(total, heldMb, 1)
    return { fitPct: pct(total, scale), overPct: 0, budgetPct: null, heldPct: pct(Math.max(0, heldMb), scale), overMb: 0 }
  }
  const budget = Math.max(0, budgetMb)
  const scale = Math.max(budget, total, 1)
  const fit = Math.min(total, budget)
  const over = Math.max(0, total - budget)
  return {
    fitPct: pct(fit, scale),
    overPct: over > 0 ? Math.max(pct(over, scale), 0.5) : 0,
    budgetPct: pct(budget, scale),
    heldPct: pct(Math.min(Math.max(0, heldMb), scale), scale),
    overMb: over,
  }
}

/** MiB → "3", "1.5", "0.7" (GB, one decimal). */
export function gb(mb: number): string {
  return String(Math.round((mb / 1024) * 10) / 10)
}

/** What a concurrency value means beyond its number: 0 = not allowed, 1 = one at a time. */
export function concurrencyState(n: number): 'off' | 'one' | null {
  if (n === 0) return 'off'
  if (n === 1) return 'one'
  return null
}

/** A stored amount shown in a unit: whole when it divides, otherwise up to two decimals
 *  (512 MiB in GB → "0.5"). Switching the unit only changes how the same amount reads. */
export function amountText(value: number, factor: number): string {
  const shown = value / factor
  return String(Number.isInteger(shown) ? shown : Math.round(shown * 100) / 100)
}

/** A typed amount in a unit → the stored whole number, or null when it is not one
 *  ("0.5" GB → 512; "0.3" GB → null, 307.2 MiB is not whole). */
export function parseAmount(raw: string, factor: number): number | null {
  const text = raw.trim()
  if (!/^[0-9]+(\.[0-9]+)?$/.test(text)) return null
  const exact = Number(text) * factor
  const value = Math.round(exact)
  return Math.abs(exact - value) < 1e-6 ? value : null
}

/** A line refused at once for its RAM (see overBudget), as the budget bar names it. */
export interface BlockedLine {
  /** the line's name as shown */
  name: string
  ramMb: number
}

/** The status API's lines, as far as the queue list needs them: `queue` is missing on an older server. */
export interface QueueSource {
  queue?: CommandQueue
}

const timeOf = (iso: string | null): number => {
  if (!iso) return Number.POSITIVE_INFINITY
  const ms = Date.parse(iso)
  return Number.isNaN(ms) ? Number.POSITIVE_INFINITY : ms
}

/** The running and waiting requests of every line as one list, oldest enqueued first. A request
 *  without a readable time goes last (in the order it came); a request_id seen twice shows once. */
export function queueRows(lines: readonly QueueSource[]): CommandQueueItem[] {
  const seen = new Set<string>()
  const items: CommandQueueItem[] = []
  for (const line of lines) {
    for (const item of [...(line.queue?.running ?? []), ...(line.queue?.waiting ?? [])]) {
      if (seen.has(item.request_id)) continue
      seen.add(item.request_id)
      items.push(item)
    }
  }
  // Array.prototype.sort is stable, so equal or missing times keep the order they came in.
  return items.sort((a, b) => {
    const ta = timeOf(a.enqueued_at)
    const tb = timeOf(b.enqueued_at)
    if (ta === tb) return 0
    return ta < tb ? -1 : 1
  })
}

const two = (n: number) => String(n).padStart(2, '0')

/** An ISO time as "MM-DD HH:mm:ss" in the browser's time zone; null or empty → "" (the screen shows
 *  "—"); a value that is not a time is shown as it came. */
export function queueTime(iso: string | null | undefined): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return `${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`
}
