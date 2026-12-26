import { beforeEach, describe, expect, it } from 'vitest'
import GitStationBranches from '@/features/git/GitStationBranches.vue'
import { toStationCatalog, toStationHistory } from '@/features/git/stationWire'
import { mountApp } from '@testkit/mount/mountApp'
import { ref, type Raw } from '@testkit/seed/features/git/stationHistoryData'
import { branch, BRANCHES, menu, MERGE, openStation, ops, popup, press, type StationScreen as Wrapper } from '@testkit/seed/features/git/stationScreen'
import { resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'

// The Git station's branch list, alone and in the window.
beforeEach(() => resetCapabilities())

/** The list alone, with what the window hands it. */
async function mountList({ locale, ...props }: { locale?: 'ko' | 'en' | 'ja' } & Raw = {}, merges: Raw[] = []) {
  const catalog = toStationCatalog({ branches: BRANCHES, open_branch_merges: merges })
  const history = toStationHistory({
    base: { branch: 'main', tip: 'm2', remote_tip: 'm1', ahead: 13, behind: 0 }, commits: [],
    refs: [
      ref('main', 'base', null, 'm2', { compared_to: 'origin/main', ahead: 13, behind: 0 }), ref('feat/topic', 'local', null, 't2', { compared_to: 'main', ahead: 2, behind: 0 }),
      ref('both', 'local', null, 'x1', { compared_to: 'main', ahead: 3, behind: 1 }), ref('held', 'local', null, 'x2', { compared_to: 'main', ahead: 0, behind: 0 }),
      ref('fg/flow/v1/9', 'flow', 'g9', 'x3', { compared_to: 'next', ahead: 109, behind: 47 }), ref('far', 'remote', null, 'x4', { compared_to: 'main', ahead: 4, behind: 5 }),
    ],
    flows: [{ group_id: 'g9', flow_no: 9, title: 'Tools', branch: 'fg/flow/v1/9', state: 'working' }],
  })
  const { wrapper } = await mountApp(GitStationBranches, {
    props: { ...catalog, history, pick: null, loading: false, error: '', canCreate: true, busy: false, ...props },
    locale,
  })
  return wrapper
}

describe('Git station branch list', () => {
  it('shows the four groups opened, and folds and opens one', async () => {
    const w = await openStation()
    expect(w.findAll('.branch-group').map((group) => group.attributes('aria-label'))).toEqual(['기준', '일반', '원격', 'FlowGate 관리'])
    const flow = () => w.find('[data-branch="fg/flow/v1/9"]')
    expect(flow().find('.branch-flow').text()).toBe('F9')
    expect(flow().find('.branch-name').text()).toBe('Tools')
    await press(w, '[data-group=managed] .branch-group-head')
    expect(flow().exists()).toBe(false)
    await press(w, '[data-group=managed] .branch-group-head')
    expect(flow().exists()).toBe(true)
  })

  it('sets the folder of a branch name apart from its last part', async () => {
    const w = await mountList()
    const name = (branchName: string) => w.find(`[data-branch="${branchName}"] .branch-name`)
    expect([name('feat/topic').find('i').text(), name('feat/topic').text()]).toEqual(['feat/', 'feat/topic'])
    expect([name('held').find('i').text(), name('held').text()]).toEqual(['', 'held'])
  })

  it('shows only counts above zero, none of a remote branch, and the state instead of them', async () => {
    const far = branch('far', 'remote_only', { ahead_of_base: 4, behind_base: 5 })
    const both = branch('both', 'local', { ahead_of_base: 70, behind_base: 70 })
    const { branches } = toStationCatalog({ branches: [...BRANCHES, far, both] })
    const counts = (w: Wrapper, name: string) => w.findAll(`[data-branch="${name}"] small`).map((count) => count.text())
    const w = await mountList({ branches })
    expect(['main', 'feat/topic', 'both', 'held', 'far'].map((name) => counts(w, name))).toEqual([['↑13'], ['↑2'], ['↑3 ↓1'], [], []])
    const merging = await mountList({}, [MERGE])
    expect(['main', 'feat/topic'].map((name) => counts(merging, name))).toEqual([[], []])
    expect(merging.find('[data-branch="feat/topic"] .branch-state').attributes('aria-label')).toBe('합치는 중')
  })

  it.each([
    ['ko', ['원격보다', '기준보다', '상위 브랜치보다'], ['기준', '일반']],
    ['en', ['vs remote', 'vs base', 'vs parent branch'], ['Base', 'Ordinary']],
    ['ja', ['リモートより', '基準より', '上位ブランチより'], ['基準', '一般']],
  ] as const)('says what the numbers are against, and names the first groups (%s)', async (locale, titles, groups) => {
    const w = await mountList({ locale })
    const count = (name: string) => w.find(`[data-branch="${name}"] small`)
    expect(['main', 'feat/topic', 'fg/flow/v1/9'].map((name) => count(name).attributes('title'))).toEqual(titles)
    expect(count('fg/flow/v1/9').text()).toBe('↑109 ↓47')
    expect(w.findAll('.branch-group').slice(0, 2).map((group) => group.attributes('aria-label'))).toEqual(groups)
  })

  it('offers the menu on every row with something to do, a Flow among them, from its button and on a right click', async () => {
    const asked: unknown[] = []
    const actionsOf = (pick: { kind: string; name?: string }) => {
      asked.push(pick)
      return pick.name === 'held' ? [] : [{ op: 'open_flow', blocked: null }]
    }
    const w = await mountList({ actionsOf })
    expect(asked).toContainEqual({ kind: 'branch', name: 'old', remote: true })
    const rows = w.findAll('.branch-row').filter((row) => row.find('.branch-more').exists()).map((row) => row.attributes('data-branch'))
    expect(rows).toEqual(['main', 'feat/topic', 'odd', 'old', 'fg/flow/v1/9'])
    const more = w.find('[data-branch="fg/flow/v1/9"] .branch-more')
    expect([more.attributes('title'), more.attributes('aria-label')]).toEqual(['할 수 있는 일', '할 수 있는 일'])
    await more.trigger('click')
    await w.find('[data-branch="feat/topic"]').trigger('contextmenu', { clientX: 12, clientY: 34 })
    await w.find('[data-branch=held]').trigger('contextmenu')
    expect(w.emitted('choose')?.map(([row]) => (row as { name: string }).name)).toEqual(['fg/flow/v1/9', 'feat/topic'])
    expect(w.emitted('pickMenu')).toEqual([
      [{ kind: 'flow', groupId: 'g9' }, more.element],
      [{ kind: 'branch', name: 'feat/topic', remote: false }, { x: 12, y: 34 }],
    ])
  })

  it('marks the row of a picked Flow, and not for a merge it landed with', async () => {
    const picked = async (pick: Raw) => (await mountList({ pick })).findAll('.is-picked').map((row) => row.attributes('data-branch'))
    expect(await picked({ kind: 'flow', groupId: 'g9' })).toEqual(['fg/flow/v1/9'])
    expect(await picked({ kind: 'flow', groupId: 'g9', sha: 'm1' })).toEqual([])
  })

  it('opens the menu of the list also by a right click on a row or a label of the graph', async () => {
    const w = await openStation()
    const rows = () => w.findAll('[data-popup=menu] [role=menuitem]').map((row) => row.text())
    await menu(w, 'feat/topic')
    const listed = rows()
    expect(ops(w, '[data-popup=menu]')).toEqual(['merge', 'create', 'delete'])
    for (const place of ['[data-sha=t2]', '[data-sha=t2] .graph-label']) {
      await press(w, '[data-branch=main] .branch-pick')
      expect(popup(w).exists()).toBe(false)
      await w.find(place).trigger('contextmenu', { clientX: 40, clientY: 60 })
      expect(rows()).toEqual(listed)
      expect(w.find('[data-test=station-detail] h3').text()).toBe('feat/topic')
    }
    await press(w, '[data-popup=menu] [data-op=delete]')
    expect(popup(w).attributes('data-popup')).toBe('delete')
  })

  it('shows only the buttons the permissions allow', async () => {
    const buttons = (w: Wrapper) => ['station-new', 'station-push', 'station-fetch', 'station-abort'].filter((name) => w.find(`[data-test=${name}]`).exists())
    const noEdit = await openStation({ merges: [MERGE], refused: ['project.settings.edit'] })
    expect(buttons(noEdit)).toEqual(['station-push', 'station-fetch', 'station-abort'])
    await press(noEdit, '[data-branch="feat/topic"] .branch-pick')
    expect(ops(noEdit)).toEqual(['merge'])
    noEdit.unmount()
    resetCapabilities()
    const noMerge = await openStation({ merges: [MERGE], refused: ['project.git.merge', 'project.git.write'] })
    expect(buttons(noMerge)).toEqual(['station-new'])
    expect(noMerge.find('[data-test=station-band]').exists()).toBe(true)
    await press(noMerge, '[data-branch="feat/topic"] .branch-pick')
    expect(ops(noMerge)).toEqual(['create'])
  })
})
