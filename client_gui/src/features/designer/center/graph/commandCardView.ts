// What a command card (Graph node type `exec`) shows on the Canvas: an ✎ edit button in its footer (dashed while the
// card holds no command) and, at the right end of its head row, an icon for how its last run ended — a state, never
// pressed; the words ("Run #2 · Stopped at 2/3") are its hover. Pure: the i18n keys live under gui.designer.center.command_card.
import type { FlowCardCommandsSummary } from '@/features/project/types'

export const COMMAND_NODE_TYPE = 'exec'

export type CommandCardTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

/** The head-row glyph of a run: turning while it runs, ✓ all succeeded, ! partly failed, ✕ stopped / failed. */
export type CommandRunGlyph = 'running' | 'check' | 'warning' | 'error'

export interface CommandCardLine {
  /** i18n key (under gui.designer.center.command_card) and its params. */
  readonly key: string
  readonly params: Readonly<Record<string, number>>
  readonly tone: CommandCardTone
}

export interface CommandCardRunLine extends CommandCardLine {
  readonly runNo: number
  readonly glyph: CommandRunGlyph
}

export interface CommandCardView {
  /** How many commands the card holds (the ✎ hover); `params.count` 0 draws the ✎ dashed. */
  readonly count: CommandCardLine
  /** null while the card never ran. */
  readonly run: CommandCardRunLine | null
}

const BASE = 'gui.designer.center.command_card'

const GLYPHS: Readonly<Record<CommandCardTone, CommandRunGlyph>> = { info: 'running', success: 'check', warning: 'warning', danger: 'error', neutral: 'error' }

/** The last run's line: Running 1/3 · Success 3/3 · Partial failure 2/3 · Stopped at 1/2 · Aborted. */
export function commandRunLine(run: { status: string; total: number; succeeded: number; stoppedAt: number | null; current: number | null }): CommandCardLine {
  const params = { total: run.total, succeeded: run.succeeded, stopped: run.stoppedAt ?? 0, current: run.current ?? Math.min(run.succeeded + 1, Math.max(run.total, 1)) }
  if (run.status === 'running') return { key: `${BASE}.running`, params, tone: 'info' }
  if (run.status === 'succeeded') return { key: `${BASE}.succeeded`, params, tone: 'success' }
  if (run.status === 'partial') return { key: `${BASE}.partial`, params, tone: 'warning' }
  if (run.status === 'interrupted') return { key: `${BASE}.interrupted`, params, tone: 'danger' }
  return { key: run.stoppedAt ? `${BASE}.stopped` : `${BASE}.failed`, params, tone: 'danger' }
}

export function commandCardView(summary: FlowCardCommandsSummary | null | undefined): CommandCardView {
  const count = summary?.count ?? 0
  const last = summary?.lastRun ?? null
  const line = last ? commandRunLine(last) : null
  return {
    count: { key: count ? `${BASE}.count` : `${BASE}.empty`, params: { count }, tone: 'neutral' },
    run: last && line ? { ...line, runNo: last.runNo, glyph: GLYPHS[line.tone] } : null,
  }
}
