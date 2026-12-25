import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { fetchFlowChangeSet, fetchFlowFileDiff, fetchFlowFileTree } from '@/features/project/api'

describe('fetchFlowFileTree', () => {
  const payload = {
    data: {
      branch: 'flow-1',
      commit: 'abc',
      nodes: [
        { id: '1', parent_id: null, type: 'folder', name: 'src', label: 'src', path: 'src', permissions: ['read'] },
        { id: '2', parent_id: '1', type: 'file', name: 'a.ts', label: '', path: 'src\\a.ts', permissions: ['read', 'write'] },
        { id: '3', parent_id: null, type: 'file', name: 'secret', label: 'secret', path: 'secret', permissions: [] },
      ],
    },
  }

  it('reads the group tree, keeps readable nodes only and maps to the camelCase model', async () => {
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/p.m.0001/tree', apiFake.ok(payload))
    const tree = await fetchFlowFileTree('p', 'p.m.0001')
    await settle()
    expect(route.requests.map((r) => r.path)).toEqual(['/api/v1/projects/p/git/groups/p.m.0001/tree'])
    expect(tree).toEqual({
      branch: 'flow-1',
      commit: 'abc',
      nodes: [
        { id: '1', parentId: null, type: 'folder', name: 'src', label: 'src', path: 'src', permissions: ['read'] },
        { id: '2', parentId: '1', type: 'file', name: 'a.ts', label: 'a.ts', path: 'src/a.ts', permissions: ['read', 'write'] },
      ],
    })
  })

  it('retries once, then reports a normalized error', async () => {
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/g/tree', serverError(), apiFake.ok(payload))
    await expect(fetchFlowFileTree('p', 'g')).resolves.toMatchObject({ commit: 'abc' })
    await settle()
    expect(route.requests).toHaveLength(2)

    const down = apiFake.on('GET /api/v1/projects/p/git/groups/g/tree', serverError())
    await expect(fetchFlowFileTree('p', 'g')).rejects.toThrow('Failed to load the Flow file tree.')
    await settle()
    expect(down.requests).toHaveLength(2)
  })
})

describe('fetchFlowChangeSet', () => {
  const answer = (base: string | null) => ({
    data: { group_id: 'g', branch: 'flow-1', commit: 'abc', base_branch: base, changes: [{ path: 'src\\a.ts', status: 'M' }, { path: 'n.md', status: '?' }] },
  })

  it('sends the requested Base as the base query and reports the Base the server used', async () => {
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/g/changes', apiFake.ok(answer('main')))
    const set = await fetchFlowChangeSet('p', 'g', { base: 'main' })
    await settle()
    expect(route.requests[0]!.query).toEqual({ base: 'main' })
    expect(set).toEqual({
      groupId: 'g',
      branch: 'flow-1',
      commit: 'abc',
      baseBranch: 'main',
      changes: [{ path: 'src/a.ts', status: 'M' }, { path: 'n.md', status: '?' }],
    })
  })

  it('sends no base query when none is given and keeps an unnamed Base as null', async () => {
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/g/changes', apiFake.ok(answer(null)))
    const set = await fetchFlowChangeSet('p', 'g')
    await settle()
    expect(route.requests[0]!.query).toEqual({})
    expect(set.baseBranch).toBeNull()
  })

  it('asks for the comparison with the parent branch and reports whether the Flow is all merged there', async () => {
    const body = answer('feature/next')
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/g/changes', apiFake.ok({ data: { ...body.data, merged: true } }))
    const set = await fetchFlowChangeSet('p', 'g', { against: 'work_base' })
    await settle()
    expect(route.requests[0]!.query).toEqual({ against: 'work_base' })
    expect(set).toMatchObject({ baseBranch: 'feature/next', merged: true })
  })

  it('normalizes errors for the Flow changes read', async () => {
    apiFake.on('GET /api/v1/projects/p/git/groups/g/changes', serverError())
    await expect(fetchFlowChangeSet('p', 'g', { base: 'v0.2' })).rejects.toThrow('Failed to load the Flow changes.')
  })
})

describe('fetchFlowFileDiff', () => {
  it('passes path, base and ref so the diff shares the change list merge-base', async () => {
    const side = { exists: true, binary: false, truncated: false, size: 1, content: 'x' }
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/g/diff', apiFake.ok({
      data: { group_id: 'g', branch: 'flow-1', commit: 'abc', base_branch: 'v0.2', merge_base: 'mb', path: 'src/a.ts', status: 'M', old: side, new: side },
    }))
    const diff = await fetchFlowFileDiff('p', 'g', 'src/a.ts', { base: 'v0.2', ref: 'abc' })
    expect(diff).toMatchObject({ groupId: 'g', baseBranch: 'v0.2', mergeBase: 'mb', status: 'M', old: side, new: side })

    await fetchFlowFileDiff('p', 'g', 'src/a.ts')
    await settle()
    expect(route.requests.map((r) => r.query)).toEqual([
      { path: 'src/a.ts', base: 'v0.2', ref: 'abc' },
      { path: 'src/a.ts' },
    ])
  })

  it('passes the parent branch comparison, with merged only for a file of the merged list', async () => {
    const side = { exists: true, binary: false, truncated: false, size: 1, content: 'x' }
    const route = apiFake.on('GET /api/v1/projects/p/git/groups/g/diff', (request) => apiFake.ok({
      data: {
        group_id: 'g', branch: 'flow-1', commit: 'abc', base_branch: 'feature/next', merge_base: 'mb', path: 'src/a.ts', status: 'M',
        old: side, new: side, merged: request.query.merged === 'true',
      },
    }))
    const open = await fetchFlowFileDiff('p', 'g', 'src/a.ts', { against: 'work_base', merged: false })
    const merged = await fetchFlowFileDiff('p', 'g', 'src/a.ts', { against: 'work_base', merged: true })
    await settle()
    expect([open.merged, merged.merged]).toEqual([false, true])
    expect(route.requests.map((r) => r.query)).toEqual([
      { path: 'src/a.ts', against: 'work_base' },
      { path: 'src/a.ts', against: 'work_base', merged: 'true' },
    ])
  })
})
