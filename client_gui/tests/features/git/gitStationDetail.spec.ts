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
const flow = (no: number, state: string, workBase: string): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Work ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false, work_base: workBase })
const HISTORY = {
  base: { branch: 'main', tip: 'm3', remote_tip: 'm1', ahead: 13, behind: 0 },
  refs: [
    { name: 'main', kind: 'base', tip: 'm3' }, { name: 'fix/topic', kind: 'local', tip: 't2' }, { name: 'same', kind: 'local', tip: 'm3' },
    { name: 'fg/flow/v1/17', kind: 'flow', tip: 'w2', group_id: 'g17' }, { name: 'far', kind: 'remote', tip: 't1' },
  ],
  flows: [flow(9, 'working', 'main'), flow(17, 'waiting', 'fix/topic')],
  commits: COMMITS,
  next_cursor: null,
}
const CATALOG = {
  branches: [
    { name: 'main', kind: 'base', can_be_create_source: true, has_remote_counterpart: true },
    { name: 'fix/topic', kind: 'local', can_be_create_source: true, ahead_of_base: 3, behind_base: 1, has_remote_counterpart: false },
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
    expect(lines(w)).toEqual(['베이스보다: ↑ 3 ↓ 1', '원격: 없음', '마지막 커밋: 12-24 15:20'])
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
      const w = await show(branch('main'), { history: { base: { ...HISTORY.base, ahead, behind } } })
      expect([kind(w), listed(w)]).toEqual(['베이스', []])
      return [lines(w)[0], w.find('[data-test=fetch-first]').exists()]
    }
    expect(await base(13, 2)).toEqual(['원격보다: ↑ 13 ↓ 2', true])
    expect(await base(13, 0)).toEqual(['원격보다: ↑ 13', false])
    expect(await base(0, 0)).toEqual(['원격: 있음', false])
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
    expect(lines(w)).toEqual(['상태: 병합 대기', '시작 브랜치: fix/topic', '베이스보다: ↑ 2'])
    expect(listed(w)).toEqual(['w2', 'w1'])
    await w.find('[data-op=open_flow]').trigger('click')
    expect(w.emitted('pickAct')).toEqual([['open_flow', pick, w.find('[data-op=open_flow]').element]])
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
    expect(lines(w)).toEqual(['베이스보다: ↑ 3 ↓ 1', '원격: 없음', '마지막 커밋: 12-24 15:20'])
    expect(w.find('h4').exists()).toBe(false)
    const unread = await show(branch('main'), { history: { commits: COMMITS.slice(0, 3), next_cursor: 'c1' } })
    expect(lines(unread)).toEqual(['원격보다: ↑ 13'])
    await w.setProps({ history: toStationHistory(HISTORY) })
    expect(listed(w)).toEqual(['t2', 't1'])
  })
})
