import { describe, expect, it } from 'vitest'
import type { FlowTestCaseRow } from '@/features/document'
import { casesOf, freeGroupName, groupView, opensUp, picksAfterRead, viewAfterRead, windowPlace } from '@/features/designer/testCases/testCaseModel'

const row = (key: string, title: string, groupId: string | null = null): FlowTestCaseRow => ({ key, title, groupId, checkMethod: 'code', timeoutSec: null, cards: [] })

describe('test case window rules', () => {
  it('shows every case, the cases in no group, or one group', () => {
    const cases = [row('a', 'A', 'g1'), row('b', 'B'), row('c', 'C', 'g2')]
    const keys = (view: Parameters<typeof casesOf>[1]) => casesOf(cases, view).map((item) => item.key)
    expect([keys('all'), keys('none'), keys(groupView('g2'))]).toEqual([['a', 'b', 'c'], ['b'], ['c']])
  })

  it('goes back to every case when the shown group is gone', () => {
    const groups = [{ groupId: 'g1', name: 'Rules' }]
    expect(viewAfterRead(groupView('g1'), { groups })).toBe('g:g1')
    expect(viewAfterRead(groupView('g2'), { groups })).toBe('all')
    expect(viewAfterRead('none', { groups: [] })).toBe('none')
  })

  it('names a new group with the first free number', () => {
    expect(freeGroupName('New', ['Rules'])).toBe('New')
    expect(freeGroupName('New', ['New', 'New 3'])).toBe('New 2')
    expect(freeGroupName('New', ['New', 'New 2'])).toBe('New 3')
  })

  it('keeps a case checked under its new key and drops one that is gone', () => {
    const picks = [{ key: 'a', title: 'A' }, { key: 'b', title: 'B' }, { key: 'x', title: 'X' }]
    expect(picksAfterRead(picks, [row('a', 'A'), row('b2', 'B')])).toEqual([{ key: 'a', title: 'A' }, { key: 'b2', title: 'B' }])
  })

  it('opens a menu upwards only when there is more room above', () => {
    const area = { top: 0, bottom: 500 }
    expect(opensUp({ top: 100, bottom: 126 }, area, 180)).toBe(false)
    expect(opensUp({ top: 440, bottom: 466 }, area, 180)).toBe(true)
    expect(opensUp({ top: 10, bottom: 36 }, { top: 0, bottom: 120 }, 180)).toBe(false)
  })

  it('keeps a window on a small screen', () => {
    expect(windowPlace(560, 214, 1000, 630, { width: 1920, height: 1080 })).toEqual({ x: 560, y: 214, width: 1000, height: 630 })
    expect(windowPlace(560, 214, 1000, 630, { width: 1024, height: 600 })).toEqual({ x: 24, y: 64, width: 992, height: 528 })
  })
})
