import { describe, expect, it } from 'vitest'
import GitStationDetail from '@/features/git/GitStationDetail.vue'
import type { PickAction, StationOp } from '@/features/git/stationBranches'
import type { StationPick } from '@/features/git/stationGraph'
import { toStationCatalog, toStationHistory } from '@/features/git/stationWire'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// The Git station's right column alone: what it shows for each kind of pick, and what its buttons ask for.
type Raw = Record<string, unknown>
const LONG = '0123456789abcdef0123456789abcdef01234567'
const commit = (sha: string, parents: string[], more: Raw = {}): Raw =>
  ({ sha, parents, subject: `do ${sha}`, author: 'Kim', committed_at: '2026-12-24T15:20:00', kind: 'commit', landed_by: null, group_id: null, ...more })
// The base is m3 - m2 - m1 - m0. m3 merged the Flow of f1 and f2 (with i1, a merge inside it), t2 and w2 are not merged.
const COMMITS = [
  commit('w2', ['w1'], { group_id: 'g17' }),
  commit('w1', ['t1'], { group_id: 'g17' }),
  commit('t2', ['t1']),
  commit('t1', ['m1']),
  commit('m3', ['m2', 'i1'], { kind: 'flow_merge', group_id: 'g9', committed_at: '2026-12-23T09:05:00' }),
  commit('i1', ['f2', 'm2'], { kind: 'internal_merge', landed_by: 'm3', group_id: 'g9' }),
  commit('f2', ['f1'], { landed_by: 'm3', group_id: 'g9' }),
  commit('f1', ['m1'], { landed_by: 'm3', group_id: 'g9' }),
  commit('m2', ['m1', LONG], { kind: 'branch_merge', subject: "Merge branch 'fix/ci' into 'main'" }),
  commit(LONG, ['m1'], { landed_by: 'm2' }),
  commit('m1', ['m0']),
  commit('m0', []),
]
const flow = (no: number, state: string, workBase: string, more: Raw = {}): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Work ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false, work_base: workBase, ...more })
/** A branch of the history with its numbers. */
const at = (name: string, kind: string, tip: string, against: string, ahead: number, behind: number, more: Raw = {}): Raw => ({ name, kind, tip, compared_to: against, ahead, behind, ...more })
const HISTORY = {
  base: { branch: 'main', tip: 'm3', remote_tip: 'm1', ahead: 13, behind: 0 },
  refs: [
    at('main', 'base', 'm3', 'origin/main', 13, 0), at('fix/topic', 'local', 't2', 'main', 3, 1), at('same', 'local', 'm3', 'main', 0, 0),
    at('fg/flow/v1/17', 'flow', 'w2', 'fix/topic', 2, 0, { group_id: 'g17' }), at('far', 'remote', 't1', 'main', 0, 0),
  ],
  flows: [flow(9, 'working', 'main'), flow(17, 'waiting', 'fix/topic')],
  commits: COMMITS,
  next_cursor: null,
}
const CATALOG = {
  branches: [
    { name: 'main', kind: 'base', can_be_create_source: true, has_remote_counterpart: true },
    { name: 'fix/topic', kind: 'local', can_be_create_source: true, ahead_of_base: 70, behind_base: 70, has_remote_counterpart: false },
    { name: 'same', kind: 'local', can_be_create_source: true, ahead_of_base: 0, behind_base: 0, has_remote_counterpart: true },
    { name: 'fg/flow/v1/17', kind: 'internal_slot', ahead_of_base: 2, behind_base: 0, connected_group_id: 'g17' },
    { name: 'far', kind: 'remote_only', ahead_of_base: null, behind_base: null, has_remote_counterpart: true },
  ],
}
const MERGE = { merge_id: 7, source_branch: 'fix/topic', target_branch: 'main', state: 'conflict' }
const branch = (name: string, remote = false): StationPick => ({ kind: 'branch', name, remote })
const offer = (...ops: StationOp[]) => (): PickAction[] => ops.map((op) => ({ op, blocked: null }))

async function show(pick: StationPick, { history = {}, merges = [], ...props }: { history?: Raw; merges?: Raw[] } & Raw = {}) {
  const { wrapper } = await mountApp(GitStationDetail, {
    props: { pick, history: toStationHistory({ ...HISTORY, ...history }), ...toStationCatalog({ ...CATALOG, open_branch_merges: merges }), busy: false, ...props },
  })
  return wrapper
}
type Shown = Awaited<ReturnType<typeof show>>
/** Every line under the buttons as `name: value`. */
const lines = (w: Shown) => w.findAll('[data-row]').map((row) => `${row.find('dt').text()}: ${row.find('dd').text().replace(/\s+/g, ' ')}`)
const kind = (w: Shown) => (w.find('.detail-kind').exists() ? w.find('.detail-kind').text() : null)
const listed = (w: Shown) => w.findAll('[data-commit]').map((row) => row.attributes('data-commit'))
const buttons = (w: Shown) => w.findAll('.detail-actions button').map((button) => button.text() || button.attributes('aria-label'))

describe('Git station right column', () => {
  it('tells an ordinary branch by its kind, its distance, its remote, its last commit and its own commits', async () => {
    const w = await show(branch('fix/topic'))
    expect([kind(w), w.find('h3').text()]).toEqual(['일반', 'fix/topic'])
    expect(lines(w)).toEqual(['기준보다: ↑ 3 ↓ 1', '원격: 없음', '마지막 커밋: 12-24 15:20'])
    expect(w.find('h4').text()).toBe('커밋 2')
    expect(listed(w)).toEqual(['t2', 't1'])
    await w.find('[data-commit=t1]').trigger('click')
    expect(w.emitted('pick')).toEqual([[{ kind: 'commit', sha: 't1' }]])
  })

  it('leaves out the distance and the list of a branch that is the same as the base', async () => {
    const w = await show(branch('same'))
    expect(lines(w)).toEqual(['원격: 있음', '마지막 커밋: 12-23 09:05'])
    expect(w.find('h4').exists()).toBe(false)
  })

  it('shows an open merge above the other lines', async () => {
    expect(lines(await show(branch('fix/topic'), { merges: [MERGE] }))[0]).toBe('상태: 합치는 중')
  })

  it('measures the base against origin and says when it has to fetch first', async () => {
    const base = async (ahead: number, behind: number) => {
      const w = await show(branch('main'), { history: { base: { ...HISTORY.base, ahead, behind }, refs: [at('main', 'base', 'm3', 'origin/main', ahead, behind)] } })
      expect([kind(w), listed(w)]).toEqual(['기준', []])
      return [lines(w)[0], w.find('[data-test=fetch-first]').exists()]
    }
    expect(await base(13, 2)).toEqual(['원격보다: ↑ 13 ↓ 2', true])
    expect(await base(13, 0)).toEqual(['원격보다: ↑ 13', false])
    expect(await base(0, 0)).toEqual(['원격: 있음', false])
  })

  it('measures the project base against origin and the others against the chosen base, also when that is another branch', async () => {
    const history = {
      base: { branch: 'fix/topic', tip: 't2', remote_tip: null, ahead: null, behind: null }, project_base: { ...HISTORY.base, ahead: 4, behind: 2 },
      refs: [at('fix/topic', 'base', 't2', 'origin/fix/topic', 0, 0), at('main', 'local', 'm3', 'origin/main', 4, 2), at('same', 'local', 'm3', 'fix/topic', 5, 0)],
    }
    const main = await show(branch('main'), { history })
    expect([kind(main), lines(main)[0], main.find('[data-test=fetch-first]').exists()]).toEqual(['일반', '원격보다: ↑ 4 ↓ 2', true])
    const chosen = await show(branch('fix/topic'), { history })
    expect([kind(chosen), lines(chosen)[0], listed(chosen)]).toEqual(['기준', '원격: 없음', []])
    expect(lines(await show(branch('same'), { history }))[0]).toBe('기준보다: ↑ 5')
  })

  it('shows a remote branch without origin/ and with one button', async () => {
    const w = await show(branch('far', true), { actionsOf: offer('import') })
    expect([kind(w), w.find('h3').text(), buttons(w)]).toEqual(['원격', 'far', ['로컬로 가져오기']])
    expect(lines(w)).toEqual(['원격: 있음', '마지막 커밋: 12-24 15:20'])
    expect(listed(w)).toEqual(['t1'])
  })

  it('keeps delete in the menu and asks the window for the rest', async () => {
    const pick = branch('fix/topic')
    const w = await show(pick, { actionsOf: offer('merge', 'create', 'delete') })
    expect(buttons(w)).toEqual(['합치기', '새 브랜치', '더 보기'])
    const [merge, , more] = w.findAll('.detail-actions button')
    await merge.trigger('click')
    await more.trigger('click')
    expect(w.emitted('pickAct')).toEqual([['merge', pick, merge.element]])
    expect(w.emitted('pickMenu')).toEqual([[pick, more.element]])
  })

  it('draws only the offered buttons and turns a blocked one off with its reason', async () => {
    expect(buttons(await show(branch('fix/topic')))).toEqual([])
    const w = await show(branch('fix/topic'), { actionsOf: () => [{ op: 'merge', blocked: 'branch_in_use' }] })
    const merge = w.find<HTMLButtonElement>('[data-op=merge]')
    expect([merge.element.disabled, merge.attributes('title')]).toEqual([true, '사용 중'])
  })

  it('shows an unmerged Flow against the branch it was started from', async () => {
    const pick: StationPick = { kind: 'flow', groupId: 'g17' }
    const w = await show(pick, { actionsOf: offer('open_flow') })
    expect([kind(w), w.find('h3').text(), buttons(w)]).toEqual(['FlowGate 관리', 'F17 Work 17', ['디자이너에서 열기']])
    expect(lines(w)).toEqual(['상태: 병합 대기', '상위 브랜치: fix/topic', '상위보다: ↑ 2'])
    expect(listed(w)).toEqual(['w2', 'w1'])
    await w.find('[data-op=open_flow]').trigger('click')
    expect(w.emitted('pickAct')).toEqual([['open_flow', pick, w.find('[data-op=open_flow]').element]])
  })

  it('counts and lists nothing of a Flow that is all in its start branch, and calls it merged unless its state needs a look', async () => {
    const merged = async (state: string) => {
      const refs = [...HISTORY.refs.slice(0, 3), at('fg/flow/v1/17', 'flow', 't1', 'fix/topic', 0, 1, { group_id: 'g17' })]
      const w = await show({ kind: 'flow', groupId: 'g17' }, { history: { flows: [flow(17, state, 'fix/topic', { merged: true })], refs } })
      expect(listed(w)).toEqual([])
      return lines(w)
    }
    expect(await merged('working')).toEqual(['상태: 병합됨', '상위 브랜치: fix/topic'])
    expect(await merged('conflict')).toEqual(['상태: 충돌', '상위 브랜치: fix/topic'])
  })

  it('lists no commits of a Flow whose start branch is not here', async () => {
    const w = await show({ kind: 'flow', groupId: 'g17' }, { history: { flows: [flow(17, 'working', 'gone')] } })
    expect(lines(w)[1]).toBe('상위 브랜치: gone')
    expect(listed(w)).toEqual([])
  })

  it('names the branch a Flow was merged into by the title of the merge', async () => {
    const commits = COMMITS.map((item) => (item.sha === 'm3' ? { ...item, subject: "Merge branch 'fg/flow/v1/9' into 'past/v1'" } : item))
    const w = await show({ kind: 'flow', groupId: 'g9', sha: 'm3' }, { history: { commits } })
    expect(lines(w)[1]).toBe('합친 곳: past/v1')
  })

  it('shows a Flow picked on its merge as merged, with what came in then', async () => {
    const w = await show({ kind: 'flow', groupId: 'g9', sha: 'm3' })
    expect(lines(w)).toEqual(['상태: 병합됨', '합친 곳: main', '합친 때: 12-23 09:05'])
    expect(listed(w)).toEqual(['f2', 'f1'])
  })

  it('shows a commit by seven characters, copies all of them and opens its Flow', async () => {
    const clipboard = clipboardFake()
    const w = await show({ kind: 'commit', sha: LONG }, { actionsOf: offer('open_flow', 'copy') })
    expect([kind(w), w.find('h3').text(), buttons(w)]).toEqual([null, `do ${LONG}`, ['번호 복사']])
    expect(lines(w)).toEqual(['커밋: 0123456', '때: 12-24 15:20'])
    expect(w.text()).not.toContain('Kim')
    await w.find('[data-op=copy]').trigger('click')
    await settle()
    expect(clipboard.writes).toEqual([LONG])
    expect(buttons(w)).toEqual(['번호 복사'])
    expect(w.emitted('copied')).toEqual([['0123456']])
    clipboard.rejectNext()
    await w.find('[data-op=copy]').trigger('click')
    await settle()
    expect(buttons(w)).toEqual(['복사 실패'])
    expect(w.emitted('copied')).toHaveLength(1)
    const ofFlow = await show({ kind: 'commit', sha: 'f1' }, { actionsOf: offer('open_flow', 'copy') })
    expect(buttons(ofFlow)).toEqual(['번호 복사', 'F9 열기'])
  })

  it('lists what a merge commit brought in', async () => {
    const w = await show({ kind: 'commit', sha: 'm2' })
    expect(w.find('h3').text()).toBe("Merge branch 'fix/ci' into 'main'")
    expect(listed(w)).toEqual([LONG])
  })

  it('leaves out a time and a list it cannot tell yet, until the commits are read', async () => {
    const w = await show(branch('fix/topic'), { history: { commits: COMMITS.slice(0, 3), next_cursor: 'c1' } })
    expect(lines(w)).toEqual(['기준보다: ↑ 3 ↓ 1', '원격: 없음', '마지막 커밋: 12-24 15:20'])
    expect(w.find('h4').exists()).toBe(false)
    const unread = await show(branch('main'), { history: { commits: COMMITS.slice(0, 3), next_cursor: 'c1' } })
    expect(lines(unread)).toEqual(['원격보다: ↑ 13'])
    await w.setProps({ history: toStationHistory(HISTORY) })
    expect(listed(w)).toEqual(['t2', 't1'])
  })
})
