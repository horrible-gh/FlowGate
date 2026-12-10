import { describe, expect, it } from 'vitest'
import { normalizeTaskbarStyle, taskbarCapacity } from '@/core/overlay/modelessRegistry'

describe('modeless window registry taskbar styles', () => {
  it('knows the modern style, which fits more icon items than FlowGate cards', () => {
    expect(normalizeTaskbarStyle('modern')).toBe('modern')
    expect(taskbarCapacity(600, 20, 'modern')).toBeGreaterThan(taskbarCapacity(600, 20, 'flowgate'))
    expect(taskbarCapacity(2000, 5, 'modern')).toBe(5)
  })

  it('knows the dock style, whose icon tiles fit more windows than FlowGate cards', () => {
    expect(normalizeTaskbarStyle('dock')).toBe('dock')
    expect(taskbarCapacity(600, 20, 'dock')).toBeGreaterThan(taskbarCapacity(600, 20, 'flowgate'))
    expect(taskbarCapacity(2000, 5, 'dock')).toBe(5)
    expect(taskbarCapacity(400, 20, 'dock')).toBeLessThan(20)
  })

  it('knows the classic style, whose named items overflow like FlowGate rather than like icon tiles', () => {
    expect(normalizeTaskbarStyle('classic')).toBe('classic')
    expect(taskbarCapacity(2000, 5, 'classic')).toBe(5)
    expect(taskbarCapacity(700, 20, 'classic')).toBeLessThan(taskbarCapacity(700, 20, 'modern'))
    expect(taskbarCapacity(420, 9, 'classic')).toBeLessThan(9)
  })

  it('falls back to the implemented style for an unknown or missing value', () => {
    expect(normalizeTaskbarStyle('future')).toBe('flowgate')
    expect(normalizeTaskbarStyle(null)).toBe('flowgate')
  })
})
