import { describe, expect, it } from 'vitest'
import { executeGit, newExecution, type ExecutionInput } from '@/features/git/gitExecution'
import { gitError, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'

// One run of the quick execution, step by step, against the in-memory worktree source.

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

const input = (): ExecutionInput => ({
  projectId: 'p',
  groupId: 'g',
  message: 'change',
  providerId: 'ai',
  selection: { all: true },
  current: () => true,
})

describe('scope execution', () => {
  it('does not read or mutate while planning; commit scope never fetches', async () => {
    const f = createWorktreeSourceFake()
    const p = newExecution('commit', null)
    expect(count(f, 'loadStatus')).toBe(0)
    await executeGit(p, f.source, input())
    expect(p.status).toBe('complete')
    expect(count(f, 'commit')).toBe(1)
    expect(count(f, 'fetchRefs')).toBe(0)
    expect(count(f, 'manualMerge')).toBe(0)
  })

  it('commits a message of the AI with the mark of my style; a typed one goes without it', async () => {
    const commits = async (message: string, styled?: true) => {
      const f = createWorktreeSourceFake()
      f.once('suggestCommitMessage', async () => ({
        suggested: '제목\n\n본문', styled: true, providerId: 'ai', stagedCount: 1, inputTruncated: false, head: 'h', indexToken: f.db.status.indexToken,
      }))
      await executeGit(newExecution('commit', null), f.source, { ...input(), message, styled })
      return f.calls.filter((call) => call.method === 'commit').map((call) => [call.args[1], call.args[3]])
    }
    expect(await commits('')).toEqual([['제목\n\n본문', true]])
    expect(await commits('제목\n\n고친 본문  ', true)).toEqual([['제목\n\n고친 본문  ', true]])
    expect(await commits(' change ')).toEqual([['change', undefined]])
  })

  it('leaves excluded files uncommitted and does not call that complete', async () => {
    const f = createWorktreeSourceFake({ status: worktreeStatus({ files: [worktreeFile('a'), worktreeFile('b', { staged: 'M' })] }) })
    const p = newExecution('commit', null)
    await executeGit(p, f.source, { ...input(), selection: { paths: ['a'] } })
    expect(p.status).toBe('remaining')
    expect(f.db.status.files.map((file) => file.path)).toEqual(['b'])
    expect(count(f, 'unstage')).toBeGreaterThan(0)
  })

  it('stops before updating dirty work and resumes without repeating the first commit', async () => {
    const f = createWorktreeSourceFake(
      { status: worktreeStatus({ files: [worktreeFile('a'), worktreeFile('b')] }) },
      { updateFromBase: async () => ({ status: 'updated', mergeId: null }) },
    )
    const p = newExecution('merge', 'v0.2')
    await executeGit(p, f.source, { ...input(), selection: { paths: ['a'] } })
    expect(p.error).toBe('uncommitted_changes')
    expect(p.cursor).toBe(1)
    expect(count(f, 'updateFromBase')).toBe(0)
    f.db.status = worktreeStatus({ files: [] })
    f.db.merge = manualMergeView({ aheadOfTarget: 0 })
    await executeGit(p, f.source, input())
    expect(p.status).toBe('complete')
    expect(count(f, 'commit')).toBe(1)
    expect(count(f, 'updateFromBase')).toBe(1)
  })

  it('stops on update conflicts and never merges or pushes past them', async () => {
    const f = createWorktreeSourceFake(
      { status: worktreeStatus({ files: [] }) },
      { updateFromBase: async () => ({ status: 'conflict', mergeId: 4 }) },
    )
    const p = newExecution('push', 'v0.2')
    await executeGit(p, f.source, input())
    expect(p.error).toBe('merge_conflict')
    expect(p.cursor).toBe(1)
    expect(count(f, 'manualMerge')).toBe(0)
    expect(count(f, 'pushMergeResult')).toBe(0)
  })

  it('fences a late status after changing Flow before mutation', async () => {
    let current = true
    const f = createWorktreeSourceFake(
      {},
      {
        loadStatus: async () => {
          current = false
          return worktreeStatus()
        },
      },
    )
    await executeGit(newExecution('push', null), f.source, { ...input(), current: () => current })
    expect(count(f, 'stage')).toBe(0)
  })

  it('rejects an AI message generated for a different index', async () => {
    const f = createWorktreeSourceFake(
      {},
      {
        suggestCommitMessage: async () => ({
          suggested: 'wrong',
          providerId: 'ai',
          stagedCount: 1,
          inputTruncated: false,
          head: 'h',
          indexToken: 'old',
        }),
      },
    )
    const p = newExecution('commit', null)
    await executeGit(p, f.source, { ...input(), message: '' })
    expect(p.error).toBe('worktree_changed')
    expect(count(f, 'commit')).toBe(0)
  })

  it('reconciles a rejected push only on explicit resume, then verifies the remote', async () => {
    const f = createWorktreeSourceFake(
      {
        status: worktreeStatus({ files: [] }),
        merge: manualMergeView({ aheadOfTarget: 0 }),
        results: mergeResults({ results: [mergeResultRow()] }),
      },
      {
        updateFromBase: async () => ({ status: 'updated', mergeId: null }),
        syncRemote: async () => ({ status: 'updated', mergeId: null }),
      },
    )
    f.once('pushMergeResult', async () => {
      throw gitError(409, 'push_rejected')
    })
    const p = newExecution('push', 'v0.2')
    await executeGit(p, f.source, input())
    expect(p.error).toBe('push_rejected')
    expect(count(f, 'syncRemote')).toBe(0)
    await executeGit(p, f.source, input())
    expect(count(f, 'syncRemote')).toBe(1)
    expect(p.status).toBe('remaining')
    expect(p.completed).toEqual(['commit', 'update', 'merge', 'push'])
  })

  it('passes over an update the server refuses for its own reasons and still merges', async () => {
    for (const code of ['git_error', 'base_dirty', 'update_unavailable', 'group_work_base_unverified']) {
      const f = createWorktreeSourceFake(
        { status: worktreeStatus({ files: [] }), merge: manualMergeView({ aheadOfTarget: 0 }) },
        { updateFromBase: async () => { throw gitError(409, code) } },
      )
      const p = newExecution('merge', 'v0.2')
      await executeGit(p, f.source, input())
      expect(p.status).toBe('complete')
      expect(p.error).toBeNull()
      expect(p.skipped).toEqual({ update: code })
      expect(p.completed).toEqual(['commit', 'update', 'merge'])
    }
  })

  it('still stops on update failures that are not the server\'s own state', async () => {
    const f = createWorktreeSourceFake(
      { status: worktreeStatus({ files: [] }) },
      { updateFromBase: async () => { throw gitError(409, 'group_untracked_conflict') } },
    )
    const p = newExecution('push', 'v0.2')
    await executeGit(p, f.source, input())
    expect(p.error).toBe('group_untracked_conflict')
    expect(p.cursor).toBe(1)
    expect(count(f, 'manualMerge')).toBe(0)
  })

  it('stops on a busy lock during update instead of passing over it (the server waits it out)', async () => {
    for (const code of ['git_busy', 'group_lease_active', 'run_already_active', 'branch_merge_claim_active']) {
      const f = createWorktreeSourceFake(
        { status: worktreeStatus({ files: [] }) },
        { updateFromBase: async () => { throw gitError(409, code) } },
      )
      const p = newExecution('merge', 'v0.2')
      await executeGit(p, f.source, input())
      expect(p.status).toBe('stopped')
      expect(p.error).toBe(code)
      expect(p.cursor).toBe(1)
    }
  })

  it('completes a push run with nothing to commit, merge or push (no merge result yet)', async () => {
    const f = createWorktreeSourceFake(
      { status: worktreeStatus({ files: [] }), merge: manualMergeView({ aheadOfTarget: 0 }), results: mergeResults({ results: [] }) },
      { updateFromBase: async () => ({ status: 'no_change', mergeId: null }) },
    )
    const p = newExecution('push', 'v0.2')
    await executeGit(p, f.source, input())
    expect(p.error).toBeNull()
    expect(p.status).toBe('complete')
    expect(p.completed).toEqual(['commit', 'update', 'merge', 'push'])
    expect(count(f, 'manualMerge')).toBe(0)
    expect(count(f, 'pushMergeResult')).toBe(0)
  })

  it('names a missing merge result instead of an unreadable status when commits are ahead', async () => {
    const f = createWorktreeSourceFake(
      { status: worktreeStatus({ files: [] }), merge: manualMergeView({ aheadOfTarget: 0 }), results: mergeResults({ results: [] }) },
      { updateFromBase: async () => ({ status: 'no_change', mergeId: null }) },
    )
    const p = newExecution('push', 'v0.2')
    p.cursor = 3
    p.completed = ['commit', 'update', 'merge']
    f.db.merge = manualMergeView({ aheadOfTarget: 2 })
    await executeGit(p, f.source, input())
    expect(p.error).toBe('merge_result_missing')
    expect(count(f, 'pushMergeResult')).toBe(0)
  })

  it('clears an earlier skip when a resumed update succeeds', async () => {
    let fail = true
    const f = createWorktreeSourceFake(
      { status: worktreeStatus({ files: [] }), merge: manualMergeView({ aheadOfTarget: 0 }) },
      {
        updateFromBase: async () => {
          if (fail) throw gitError(500, 'git_error')
          return { status: 'no_change', mergeId: null }
        },
      },
    )
    const p = newExecution('merge', 'v0.2')
    await executeGit(p, f.source, input())
    expect(p.skipped).toEqual({ update: 'git_error' })
    fail = false
    p.cursor = 1
    p.completed = ['commit']
    await executeGit(p, f.source, input())
    expect(p.skipped).toEqual({})
  })
})
