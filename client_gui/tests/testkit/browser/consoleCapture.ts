import { vi } from 'vitest'

export type ConsoleLevel = 'log' | 'info' | 'warn' | 'error' | 'debug'

export interface ConsoleEntry {
  level: ConsoleLevel
  args: unknown[]
}

export interface ConsoleCapture {
  /** Every captured call, oldest first. */
  entries: ConsoleEntry[]
  /** The captured calls of one level as one line of text each. */
  messages: (level: ConsoleLevel) => string[]
}

/** Keep console output out of the test log and record it. Default levels: warn and error. */
export function consoleCapture(levels: ConsoleLevel[] = ['warn', 'error']): ConsoleCapture {
  const entries: ConsoleEntry[] = []
  for (const level of levels) {
    vi.spyOn(console, level).mockImplementation((...args: unknown[]) => { entries.push({ level, args }) })
  }
  return {
    entries,
    messages: (level) => entries.filter((entry) => entry.level === level)
      .map((entry) => entry.args.map((arg) => (typeof arg === 'string' ? arg : arg instanceof Error ? arg.message : JSON.stringify(arg))).join(' ')),
  }
}
