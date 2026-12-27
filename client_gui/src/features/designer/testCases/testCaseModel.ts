// The rules of the Flow's test case window: which cases a group shows, a new group's name, and what stays checked after
// the list was read again.
import type { FlowTestCaseList, FlowTestCaseRow } from '@/features/document'

/** What the left side has chosen: every case, the cases in no group, or one group's (`g:` and its id). */
export type TestCaseView = 'all' | 'none' | `g:${string}`
export const groupView = (groupId: string | null): TestCaseView => (groupId === null ? 'none' : `g:${groupId}`)
/** The group a new case goes in: the chosen one, else none. */
export const viewGroup = (view: TestCaseView): string | null => (view.startsWith('g:') ? view.slice(2) : null)

export function casesOf(cases: readonly FlowTestCaseRow[], view: TestCaseView): FlowTestCaseRow[] {
  return cases.filter((row) => view === 'all' || row.groupId === viewGroup(view))
}
/** The chosen group is gone (deleted, here or elsewhere): every case is shown. */
export function viewAfterRead(view: TestCaseView, list: Pick<FlowTestCaseList, 'groups'>): TestCaseView {
  const groupId = viewGroup(view)
  return groupId === null || list.groups.some((group) => group.groupId === groupId) ? view : 'all'
}
/** The first free name: 「새 그룹」, then 「새 그룹 2」, 「새 그룹 3」 … */
export function freeGroupName(base: string, names: readonly string[]): string {
  if (!names.includes(base)) return base
  let number = 2
  while (names.includes(`${base} ${number}`)) number += 1
  return `${base} ${number}`
}
/** A case as the window remembers it between two reads. Its key may change by a write; its title is the Flow's only one. */
export interface RememberedCase { key: string; title: string }
export function caseIn(cases: readonly FlowTestCaseRow[], known: RememberedCase | null): FlowTestCaseRow | null {
  return known ? cases.find((row) => row.key === known.key) ?? cases.find((row) => row.title === known.title) ?? null : null
}
/** The checked cases under their keys as now read; a case that is gone is not checked any more. */
export function picksAfterRead(picks: readonly RememberedCase[], cases: readonly FlowTestCaseRow[]): RememberedCase[] {
  const found = new Map<string, RememberedCase>()
  for (const pick of picks) {
    const row = caseIn(cases, pick)
    if (row) found.set(row.key, { key: row.key, title: row.title })
  }
  return [...found.values()]
}
export function inCard(row: FlowTestCaseRow, nodeKey: string | null | undefined): boolean {
  return !!nodeKey && row.cards.some((card) => card.nodeKey === nodeKey)
}
/** A menu opens upwards when the room under its button is too small for it and there is more above. */
export function opensUp(button: { top: number; bottom: number }, area: { top: number; bottom: number }, height: number): boolean {
  const below = area.bottom - button.bottom, above = button.top - area.top
  return below < height && above > below
}
/** Where a window opens: its place in the design, moved and narrowed to stay on the screen. */
export function windowPlace(x: number, y: number, width: number, height: number, screen: { width: number; height: number }) {
  const w = Math.min(width, Math.max(320, screen.width - 32)), h = Math.min(height, Math.max(200, screen.height - 72))
  return { x: Math.max(8, Math.min(x, screen.width - w - 8)), y: Math.max(8, Math.min(y, screen.height - h - 8)), width: w, height: h }
}
