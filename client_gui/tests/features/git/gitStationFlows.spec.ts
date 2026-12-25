import { beforeEach, describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { commit, flow, ref, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { branch, historyOf, menu, openStation, ops, press, type StationScreen, type StationSetup } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station of a project whose work goes on beside its base: the Flows by their start branch, and the same on a phone.
beforeEach(() => resetCapabilities())

const NEXT = 'feature/v2'
const HISTORY = 'GET /api/v1/projects/:id/git/history'
const slot = (no: number): Raw => branch(`fg/flow/v1/${no}`, 'internal_slot', { connected_group_id: `g${no}` })
const BRANCHES = [branch('main', 'base', { has_remote_counterpart: true }), branch(NEXT, 'local'), branch('topic', 'local'), slot(1), slot(4), slot(8), slot(12)]
// feature/v2 is v2 - v1 - m1, and main is m1. The Flows 8 and 12 are not merged.
const COMMITS = [commit('w1', ['v1']), commit('x1', ['m1']), commit('v2', ['v1']), commit('v1', ['m1']), commit('m1', [])]
const PROJECT = { branch: 'main', tip: 'm1', remote_tip: 'm1', ahead: 0, behind: 1834 }
const FLOWS = [
  flow(1, 'working', { work_base: 'feature/v1', old: true }), flow(4, 'working', { work_base: NEXT, merged: true }), flow(8, 'working', { work_base: NEXT }),
  flow(9, 'merged', { work_base: NEXT, merged: true, branch: '' }), flow(11, 'failed', { work_base: NEXT, branch: '' }), flow(12, 'conflict', { work_base: 'main' }),
]
function on(name: string): Reply {
  const kind = (own: string): string => (own === name ? 'base' : 'local')
  return apiFake.ok({
    ...historyOf(), project_base: PROJECT, default_base: NEXT, base_choices: ['main', NEXT], flows: FLOWS, commits: COMMITS,
    base: name === 'main' ? PROJECT : { branch: name, tip: 'v2', remote_tip: null, ahead: null, behind: null },
    refs: [
      ref('main', kind('main'), null, 'm1', { compared_to: 'origin/main', ahead: 0, behind: 1834 }), ref(NEXT, kind(NEXT), null, 'v2'),
      ref('fg/flow/v1/8', 'flow', 'g8', 'w1', { compared_to: NEXT, ahead: 1, behind: 1 }), ref('fg/flow/v1/12', 'flow', 'g12', 'x1', { compared_to: 'main', ahead: 1, behind: 0 }),
    ],
  })
}
const open = (setup: StationSetup = {}) => openStation({ branches: BRANCHES, histories: [on(NEXT)], ...setup })
const asked = () => apiFake.requests.filter((r) => r.path.endsWith('/git/history')).map(({ query }) => query.base ?? null)
/** Every head and row of the managed group from the top, the rows by their number. */
const managed = (w: StationScreen) => w.findAll('[data-group=managed] .branch-part .branch-group-head, [data-group=managed] .branch-row')
  .map((item) => (item.find('.branch-flow').exists() ? item.find('.branch-flow').text() : item.text().replace(/\s+/g, ' ')))
const rowsIn = (w: StationScreen, group: string) => w.findAll(`[data-group=${group}] .branch-row`).map((row) => row.attributes('data-branch'))

describe('Git station list with several start branches', () => {
  it('has the Flows under their start branches, with the merged and the older ones folded', async () => {
    const w = await open()
    expect([rowsIn(w, 'base'), rowsIn(w, 'local')]).toEqual([[NEXT], ['main', 'topic']])
    expect(managed(w)).toEqual([`▾${NEXT}4`, 'F11', 'F8', '▸합쳐짐2', '▾main1', 'F12', '▸예전 Flow1'])
    expect(w.find('[data-group=managed] > .branch-group-head small').text()).toBe('6')
    expect(w.findAll('[data-group=managed] .branch-state').map((icon) => icon.attributes('aria-label'))).toEqual(['만들기 실패', '충돌'])
    await press(w, '[data-part=merged] .branch-group-head')
    await press(w, '[data-part=old] .branch-group-head')
    expect(managed(w)).toEqual([`▾${NEXT}4`, 'F11', 'F8', '▾합쳐짐2', 'F9', 'F4', '▾main1', 'F12', '▾예전 Flow1', 'F1'])
    await press(w, '[data-part=parent] .branch-group-head')
    expect(managed(w)).toEqual([`▸${NEXT}4`, '▾main1', 'F12', '▾예전 Flow1', 'F1'])
  })

  it('finds a Flow in a folded part and shows it, and folds the part again without the search', async () => {
    const w = await open()
    await w.find('input[type=search]').setValue('F9')
    expect(managed(w)).toEqual([`▾${NEXT}1`, '▾합쳐짐1', 'F9'])
    await w.find('input[type=search]').setValue('flow 1')
    expect(managed(w)).toEqual([`▾${NEXT}1`, 'F11', '▾main1', 'F12', '▾예전 Flow1', 'F1'])
    await w.find('input[type=search]').setValue('')
    expect(managed(w)).toContain('▸합쳐짐2')
  })

  it('shows a merged Flow whose branch is gone', async () => {
    const w = await open()
    await press(w, '[data-part=merged] .branch-group-head')
    await press(w, '[data-part=merged] .branch-pick')
    expect(w.find('[data-test=station-detail] h3').text()).toBe('F9 Flow 9')
    expect(w.findAll('[data-test=station-detail] dd').map((value) => value.text())).toEqual(['병합됨', NEXT])
    expect(ops(w)).toEqual(['open_flow'])
  })

  it.each([['en', ['▸Merged2', '▸Older Flows1']], ['ja', ['▸マージ済み2', '▸以前のFlow1']]] as const)('names the folded parts in other languages (%s)', async (locale, texts) => {
    const w = await open({ locale })
    expect(managed(w).filter((text) => text.startsWith('▸'))).toEqual(texts)
  })

  it('has fetch and push by name in the menu of the project base alone', async () => {
    const w = await open()
    await menu(w, NEXT)
    expect(ops(w, '[data-popup=menu]')).toEqual(['merge', 'create', 'delete'])
    await menu(w, 'main')
    expect(w.findAll('[data-popup=menu] [role=menuitem] > span').map((row) => row.text())).toEqual(['합치기', '여기서 새 브랜치', 'main 받아오기', 'main 푸시먼저 받아오기'])
  })
})

describe('Git station on a phone with several start branches', () => {
  const buttons = (w: StationScreen) => ['fetch', 'push'].map((op) => w.find(`[data-test=station-${op}]`).text())

  it('stands on the first base, whose page has the commits of its line, and fetches the base of the project', async () => {
    viewportSize(360, 740)
    const w = await open()
    expect(buttons(w)).toEqual(['main 받아오기1834', 'main 푸시'])
    expect(w.find('[data-test=station-base-pick]').exists()).toBe(false)
    expect(managed(w)).toEqual([`▾${NEXT}4`, 'F11', 'F8', '▸합쳐짐2', '▾main1', 'F12', '▸예전 Flow1'])
    await press(w, `[data-branch="${NEXT}"] .branch-pick`)
    await settle(3)
    expect(w.findAll('[data-test=phone-commits] button').map((row) => row.attributes('data-commit'))).toEqual(['v2', 'v1', 'm1'])
    await press(w, '[data-test=phone-back]')
    await press(w, '[data-branch=main] .branch-pick')
    await settle(3)
    expect(w.find('[data-test=phone-commits]').exists()).toBe(false)
  })

  it('goes back to the first base when the window becomes as narrow as a phone', async () => {
    const observer = resizeObserverFake()
    const w = await open()
    apiFake.on(HISTORY, ({ query }) => on(String(query.base ?? NEXT)))
    await press(w, '[data-test=station-base-pick]')
    await press(w, '[data-popup=base] [data-base=main]')
    await settle(3)
    expect(rowsIn(w, 'base')).toEqual(['main'])
    const station = w.find('[data-test=git-station]').element
    elementSize(station, { width: 360, height: 600 })
    observer.resize(station, { width: 360, height: 600 })
    await settle(3)
    expect(asked()).toEqual([null, 'main', null])
    expect([rowsIn(w, 'base'), rowsIn(w, 'local')]).toEqual([[NEXT], ['main', 'topic']])
  })
})
