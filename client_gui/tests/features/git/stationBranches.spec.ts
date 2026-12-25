import { describe, expect, it } from 'vitest'
import { blockedText, branchActions, branchGroups, commitsBetween, commitsSince, hasRemote, isStopped, nameError, opLabel, pickActions, syncActions, unpushedCommits, type PickScope, type StationRights } from '@/features/git/stationBranches'
import type { StationPick } from '@/features/git/stationGraph'
import { toStationCatalog, toStationHistory, type StationBranch, type StationMerge } from '@/features/git/stationWire'

// The branch side of the Git station: groups, states, what may be done and what a merge would bring.
type Raw = Record<string, unknown>
const catalog = (branches: Raw[], merges: Raw[] = []) => toStationCatalog({ branches, open_branch_merges: merges })
const history = (more: Raw = {}) => toStationHistory({ base: { branch: 'main', tip: 'm2', remote_tip: null, ahead: 5, behind: 1 }, refs: [], flows: [], commits: [], next_cursor: null, ...more })
const flow = (no: number, state: string, branch: string | null = `fg/flow/v1/${no}`): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Work ${no}`, branch, state, archived: false })
const ALL: StationRights = { edit: true, merge: true, fetch: true }
const NONE: StationRights = { edit: false, merge: false, fetch: false }

const ROWS: Raw[] = [
  { name: 'topic', kind: 'local', can_be_create_source: true, can_delete: true, ahead_of_base: 2, behind_base: 3 },
  { name: 'fg/flow/v1/3', kind: 'internal_slot', connected_group_id: 'g3' },
  { name: 'old', kind: 'remote_only', delete_blocked_reason: 'remote_only', has_remote_counterpart: true },
  { name: 'fg/flow/v1/8', kind: 'internal_slot', connected_group_id: 'g8' },
  { name: 'main', kind: 'base', can_be_create_source: true, delete_blocked_reason: 'branch_is_base', ahead_of_base: 0, behind_base: 0 },
  { name: 'fg/flow/v1/5', kind: 'remote_only' },
  { name: 'beside', kind: 'external_worktree', delete_blocked_reason: 'external_worktree' },
]
const FLOWS = [flow(3, 'conflict'), flow(8, 'working'), flow(9, 'failed', null)]
const MERGE: StationMerge = { mergeId: 7, source: 'topic', target: 'main', state: 'conflict', conflicts: null }
const named = (name: string): StationBranch => catalog(ROWS).branches.find((branch) => branch.name === name)!

describe('station branch groups', () => {
  it('puts the branches in the base, ordinary, remote and managed groups, in that order', () => {
    const groups = branchGroups(catalog(ROWS).branches, [], history({ flows: FLOWS }), '')
    expect(groups.map(({ group, rows }) => [group, rows.map((row) => row.name)])).toEqual([
      ['base', ['main']],
      ['local', ['beside', 'topic']],
      ['remote', ['old']],
      ['managed', ['g9', 'fg/flow/v1/8', 'fg/flow/v1/3', 'fg/flow/v1/5']],
    ])
  })

  it('counts the base against origin and every other branch against the base', () => {
    const [base, local] = branchGroups(catalog(ROWS).branches, [], history(), '')
    expect(base.rows[0]).toMatchObject({ ahead: 5, behind: 1 })
    expect(local.rows[1]).toMatchObject({ ahead: 2, behind: 3 })
  })

  it('has no numbers for a branch that is only on origin, whatever the server says', () => {
    const { branches } = catalog(ROWS.map((row) => (row.kind === 'remote_only' ? { ...row, ahead_of_base: 4, behind_base: 6 } : row)))
    expect(branches.filter((branch) => branch.ahead === 4)).toHaveLength(2)
    const rows = branchGroups(branches, [], history(), '').flatMap((group) => group.rows)
    const far = rows.filter((row) => row.branch?.kind === 'remote_only').map(({ name, ahead, behind }) => [name, ahead, behind])
    expect(far).toEqual([['old', null, null], ['fg/flow/v1/5', null, null]])
  })

  it('marks a conflict, a failed creation and an open merge, and no working Flow', () => {
    const rows = branchGroups(catalog(ROWS).branches, [MERGE], history({ flows: FLOWS }), '').flatMap((group) => group.rows)
    expect(Object.fromEntries(rows.map((row) => [row.name, row.state]))).toEqual({
      main: 'merging', topic: 'merging', beside: null, old: null, g9: 'failed', 'fg/flow/v1/8': null, 'fg/flow/v1/3': 'conflict', 'fg/flow/v1/5': null,
    })
  })

  it('finds a Flow by its number and title and leaves out the empty groups', () => {
    const find = (search: string) => branchGroups(catalog(ROWS).branches, [], history({ flows: FLOWS }), search).map(({ group, rows }) => [group, rows.length])
    expect(find('f8')).toEqual([['managed', 1]])
    expect(find('work 3')).toEqual([['managed', 1]])
    expect(find('TOP')).toEqual([['local', 1]])
  })
})

describe('station action names', () => {
  it('names the Flow it opens, the start of a new branch and a merge into the base', () => {
    const read = history({ flows: FLOWS, commits: [{ sha: 'c1', parents: [], kind: 'commit', group_id: 'g8' }] })
    const label = (op: Parameters<typeof opLabel>[0], pick: StationPick) => opLabel(op, pick, read, 'main', (key) => key)
    const main: StationPick = { kind: 'branch', name: 'main', remote: false }
    const topic: StationPick = { kind: 'branch', name: 'topic', remote: false }
    expect([label('open_flow', { kind: 'flow', groupId: 'g3' }), label('open_flow', { kind: 'commit', sha: 'c1' })]).toEqual(['F3 open_flow', 'F8 open_flow'])
    expect([label('merge', main), label('merge', topic), label('merge', { ...main, remote: true })]).toEqual(['merge_here', 'merge', 'merge'])
    expect([label('create', topic), label('copy', { kind: 'commit', sha: 'c1' }), label('delete', topic)]).toEqual(['create_here', 'copy_commit', 'delete'])
  })
})

describe('station branch actions', () => {
  const ops = (name: string, rights: StationRights) => branchActions(named(name), rights).map((action) => action.op)

  it('offers each action only with its own permission', () => {
    expect(ops('topic', ALL)).toEqual(['merge', 'create', 'delete'])
    expect(ops('topic', { ...NONE, edit: true })).toEqual(['create', 'delete'])
    expect(ops('topic', { ...NONE, merge: true })).toEqual(['merge'])
    expect(ops('topic', { ...NONE, fetch: true })).toEqual([])
    expect(ops('old', ALL)).toEqual(['import'])
    expect(ops('old', { ...ALL, edit: false })).toEqual([])
  })

  it('offers nothing on a managed branch, also one that is only on origin', () => {
    expect(ops('fg/flow/v1/3', ALL)).toEqual([])
    expect(ops('fg/flow/v1/5', ALL)).toEqual([])
  })

  it('keeps the reason a branch cannot be deleted', () => {
    expect(branchActions(named('main'), ALL).at(-1)).toEqual({ op: 'delete', blocked: 'branch_is_base' })
    expect(branchActions(named('beside'), ALL)).toEqual([{ op: 'delete', blocked: 'external_worktree' }])
    expect(branchActions(named('topic'), ALL).at(-1)).toEqual({ op: 'delete', blocked: null })
  })

  it('says how many commits keep a branch from being deleted, as far as the list knows', () => {
    const held = (ahead: number | null): StationBranch => ({ ...named('topic'), canDelete: false, deleteBlocked: 'branch_unmerged_commits', ahead })
    const last = (ahead: number | null) => branchActions(held(ahead), ALL).at(-1)!
    expect(last(7)).toEqual({ op: 'delete', blocked: 'branch_unmerged_commits', count: 7 })
    expect([last(null), last(0)]).toEqual(Array(2).fill({ op: 'delete', blocked: 'branch_unmerged_commits' }))
    const said = (action: Parameters<typeof blockedText>[0]) =>
      blockedText(action, (key, values) => [key.replace('gui.git.station.', ''), ...Object.values(values)].join(' '), (key) => !key.endsWith('.new'))
    expect([said(last(7)), said(last(null))]).toEqual(['blocked.branch_unmerged_count 7', 'blocked.branch_unmerged_commits'])
    expect(['behind', 'new', 'no_remote', 'merge_running', null].map((blocked) => said({ blocked }))).toEqual(['blocked.behind', 'blocked.unknown', 'no_remote', 'merge_running', ''])
  })

  it('goes by the settings for an origin, and by its branches only when the settings cannot be read', () => {
    const { branches } = catalog(ROWS)
    const seen = history({ base: { branch: 'main', tip: 'm2', remote_tip: 'm1' }, refs: [{ name: 'main', kind: 'remote', tip: 'm1' }] })
    expect(hasRemote(true, [], null)).toBe(true)
    expect(hasRemote(false, branches, seen)).toBe(false)
    expect(hasRemote('unread', branches, seen)).toBe(false)
    expect(hasRemote('failed', branches, history())).toBe(true)
    expect(hasRemote('failed', [], seen)).toBe(true)
    expect(hasRemote('failed', catalog([ROWS[0]]).branches, history())).toBe(false)
  })

  it('takes only a merge that a conflict holds for a stopped one', () => {
    const stopped = (state: string) => isStopped({ ...MERGE, state })
    expect(['conflict', 'conflict_remaining', 'interrupted'].filter(stopped)).toHaveLength(3)
    expect(['starting', 'ai_resolving', 'resolved_pending_review', 're_review', 'applying', 'reconciling', 'completed', ''].filter(stopped)).toEqual([])
  })

  it('offers fetch and push only with an origin, and no push while origin is ahead', () => {
    const { base } = history()
    expect(syncActions(base, false, ALL)).toEqual([])
    expect(syncActions(base, true, ALL)).toEqual([{ op: 'fetch', blocked: null }, { op: 'push', blocked: 'behind' }])
    expect(syncActions({ ...base, behind: 0 }, true, { ...NONE, merge: true })).toEqual([{ op: 'push', blocked: null }])
    expect(syncActions({ ...base, behind: 0, ahead: 0 }, true, { ...NONE, merge: true })).toEqual([{ op: 'push', blocked: 'no_commits' }])
  })
})

describe('station pick actions', () => {
  const scope = (more: Partial<PickScope> = {}): PickScope => ({ branches: catalog(ROWS).branches, merges: [], history: history({ flows: FLOWS, commits: [{ sha: 'x1', parents: [], group_id: 'g8' }, { sha: 'x2', parents: [] }] }), remote: true, rights: ALL, ...more })
  const on = (name: string, remote = false): StationPick => ({ kind: 'branch', name, remote })
  const ops = (pick: StationPick, more: Partial<PickScope> = {}) => pickActions(pick, scope(more)).map(({ op, blocked }) => (blocked ? `${op}: ${blocked}` : op))

  it('has the rows of each kind of pick in the order of the menu', () => {
    expect(ops(on('main'))).toEqual(['merge', 'create', 'fetch', 'push: behind'])
    expect(ops(on('topic'))).toEqual(['merge', 'create', 'delete'])
    expect(ops(on('old', true))).toEqual(['import'])
    expect(ops(on('fg/flow/v1/3'))).toEqual([])
    expect(ops(on('gone'))).toEqual([])
    expect(ops({ kind: 'flow', groupId: 'g8' })).toEqual(['open_flow'])
    expect(ops({ kind: 'flow', groupId: 'g8', sha: 'x1' })).toEqual(['open_flow', 'copy'])
    expect(ops({ kind: 'commit', sha: 'x1' })).toEqual(['open_flow', 'copy'])
    expect(ops({ kind: 'commit', sha: 'x2' })).toEqual(['copy'])
  })

  it('leaves out what the person has no permission for', () => {
    expect(ops(on('main'), { rights: { ...NONE, edit: true } })).toEqual(['create'])
    expect(ops(on('main'), { rights: { ...NONE, fetch: true } })).toEqual(['fetch'])
    expect(ops(on('topic'), { rights: { ...NONE, merge: true } })).toEqual(['merge'])
    expect(ops(on('old', true), { rights: NONE })).toEqual([])
  })

  it('turns the merge and the delete off for a branch in an open merge', () => {
    expect(ops(on('topic'), { merges: [MERGE] })).toEqual(['merge: merge_running', 'create', 'delete: merge_running'])
    const refused = (reason: string) => scope().branches.map((row) => (row.name === 'topic' ? { ...row, canDelete: false, deleteBlocked: reason } : row))
    // The server calls it in use; another reason of the server is told as it is, and so is a use that is no merge of these.
    expect(ops(on('topic'), { merges: [MERGE], branches: refused('branch_in_use') })).toEqual(['merge: merge_running', 'create', 'delete: merge_running'])
    expect(ops(on('topic'), { merges: [MERGE], branches: refused('branch_is_group_work_base') })).toEqual(['merge: merge_running', 'create', 'delete: branch_is_group_work_base'])
    expect(ops(on('topic'), { branches: refused('branch_in_use') })).toEqual(['merge', 'create', 'delete: branch_in_use'])
  })

  it('turns fetch and push off without a remote, and has none while that is not known', () => {
    expect(ops(on('main'), { remote: false })).toEqual(['merge', 'create', 'fetch: no_remote', 'push: no_remote'])
    expect(ops(on('main'), { remote: null })).toEqual(['merge', 'create'])
  })
})

describe('names of a new branch', () => {
  it('takes the names git takes', () => {
    const { branches } = catalog(ROWS)
    for (const name of ['fix/login', 'v1.2', 'a-b_c', '한글', 'fix/a@b']) expect(nameError(name, branches), name).toBeNull()
    for (const name of ['a b', '-a', '/a', 'a/', 'a//b', 'a..b', 'a.', '.a', 'a/.b', 'a.lock', 'a@{b', '@', 'a~1', 'a^', 'a:b', 'a?', 'a*', 'a[b', 'a\\b']) {
      expect(nameError(name, branches), name).toBe('branch_ref_format_invalid')
    }
  })

  it('refuses a name that is taken, also one on origin alone, and the managed ones', () => {
    const { branches } = catalog(ROWS)
    expect(nameError('topic', branches)).toBe('branch_name_exists')
    expect(nameError('old', branches)).toBe('branch_name_exists')
    expect(nameError('fg/mine', branches)).toBe('branch_name_reserved_namespace')
  })
})

describe('commits a merge would bring', () => {
  const commit = (sha: string, ...parents: string[]): Raw => ({ sha, parents })
  const read = (commits: Raw[]) => history({
    refs: [{ name: 'main', kind: 'base', tip: 'm2' }, { name: 'topic', kind: 'local', tip: 't2' }],
    commits,
  })

  it('counts what the source has and the target lacks', () => {
    const all = read([commit('t2', 't1'), commit('m2', 'm1'), commit('t1', 'm1'), commit('m1')])
    expect(commitsBetween(all, 'topic', 'main')).toBe(2)
    expect(commitsBetween(all, 'main', 'topic')).toBe(1)
    expect(commitsBetween(all, 'topic', 'topic')).toBe(0)
  })

  it('has no number while the pages read so far cannot tell', () => {
    expect(commitsBetween(read([commit('t2', 't1'), commit('m2', 'm1')]), 'topic', 'main')).toBeNull()
    expect(commitsBetween(read([commit('m2', 'm1'), commit('m1')]), 'topic', 'main')).toBeNull()
    expect(commitsBetween(null, 'topic', 'main')).toBeNull()
    expect(commitsBetween(read([]), 'gone', 'main')).toBeNull()
  })

  it('counts what came after an earlier commit', () => {
    const all = read([commit('m3', 'm2', 't1'), commit('m2', 'm1'), commit('t1', 'm1'), commit('m1')])
    expect(commitsSince(all, 'm3', 'm2')).toBe(2)
    expect(commitsSince(all, 'm3', 'm3')).toBe(0)
    expect(commitsSince(all, 'm3', null)).toBeNull()
  })

  it('lists what a push takes along on the line of the base', () => {
    const commits = [commit('m3', 'm2', 't1'), commit('m2', 'm1'), commit('t1', 'm1'), commit('m1')]
    const base = (remote: string | null) => history({ base: { branch: 'main', tip: 'm3', remote_tip: remote, ahead: 3, behind: 0 }, commits })
    expect(unpushedCommits(base('m1')).map(({ sha }) => sha)).toEqual(['m3', 'm2'])
    expect(unpushedCommits(base('m3'))).toEqual([])
    expect(unpushedCommits(base(null))).toEqual([])
  })
})
