import { vi } from 'vitest'

export interface FixedRandom {
  /** How many times `Math.random` was called. */
  calls: () => number
}

/** `Math.random` answers `values` in order and repeats the last one. With no value it answers 0. */
export function fixedRandom(...values: number[]): FixedRandom {
  const spy = vi.spyOn(Math, 'random').mockImplementation(() => values[Math.min(spy.mock.calls.length - 1, values.length - 1)] ?? 0)
  return { calls: () => spy.mock.calls.length }
}
