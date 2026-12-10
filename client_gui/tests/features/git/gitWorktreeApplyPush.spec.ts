import { afterEach, describe, expect, it } from 'vitest'
import { gitError } from '@testkit/seed/features/git/gitSourceFake'
import { mergeResults, mergeResultRow, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  argsOf,
  countOf,
  disposeSessions,
  failOnce,
  G,
  openFlow,
  P,
  readCounts,
  setupSession,
  type Session,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { settle } from '@testkit/time/settle'

// The follow-up push of a merge result and the Fetch of the apply area.

const calls = (t: Session) => ({ git: countOf(t.fake, 'loadStatus'), ...readCounts(t) })

const open = (t: Session) => openFlow(t)

const two = () =>
  mergeResults({
    results: [
      mergeResultRow({ mergeId: 12, target: { targetBranch: 'release', isProjectBase: false }, mergeCommit: 'b'.repeat(40) }),
      mergeResultRow({ mergeId: 11 }),
    ],
  })

afterEach(() => {
  disposeSessions()
})

describe('gitWorktreeApply — follow-up push', () => {
  it('one candidate: its record only (merge_id, merge_commit), never a branch name or a git push', async () => {
    const t = setupSession({ wt: { results: mergeResults({ results: [mergeResultRow()] }) } })
    await open(t)
    expect(t.session.pushCandidates.value).toHaveLength(1)
    const snapshot = t.session.pushSnapshot()
    expect(snapshot).toMatchObject({ mergeId: 11, mergeCommit: 'a'.repeat(40), target: 'v0.2', isProjectBase: true })
    const before = calls(t)
    await t.session.pushResult(snapshot!)
    await settle()
    expect(argsOf(t.wt, 'pushMergeResult')).toContainEqual([G, 11, 'a'.repeat(40)])
    expect(countOf(t.fake, 'push')).toBe(0)
    expect(t.session.state.notices.push).toEqual({ code: 'pushed', params: { target: 'v0.2' } })
    expect(calls(t)).toMatchObject({ git: before.git + 1, results: before.results + 1, status: before.status, merge: before.merge })
  })

  it('two or more: the newest by default, the picked one when chosen', async () => {
    const t = setupSession({ wt: { results: two() } })
    await open(t)
    expect(t.session.pushRow.value?.mergeId).toBe(12)
    t.session.setPushChoice(11)
    expect(t.session.pushRow.value?.mergeId).toBe(11)
    await t.session.pushResult(t.session.pushSnapshot()!)
    expect(argsOf(t.wt, 'pushMergeResult')).toContainEqual([G, 11, 'a'.repeat(40)])
  })

  it('no candidate: an unmeasured row and a group-blocked row give their disabled reason', async () => {
    const unmeasured = setupSession({
      wt: { results: mergeResults({ results: [mergeResultRow({ pushAvailable: false, pushBlockedReason: 'unmeasured' })] }) },
    })
    await open(unmeasured)
    expect(unmeasured.session.pushRow.value).toBeNull()
    expect(unmeasured.session.reasons.value.push).toEqual({ disabled: true, code: 'unmeasured' })
    expect(unmeasured.session.pushSnapshot()).toBeNull()

    const blocked = setupSession({
      wt: {
        results: mergeResults({
          groupBlocker: 'conflict',
          results: [mergeResultRow({ pushAvailable: false, pushBlockedReason: 'group_blocked' })],
        }),
      },
    })
    await open(blocked)
    expect(blocked.session.reasons.value.push.code).toBe('group_blocked')
  })

  it('stale_target, merge_target_moved and merge_result_missing read the results again, never another row', async () => {
    const t = setupSession({ wt: { results: two() } })
    await open(t)
    for (const code of ['stale_target', 'merge_target_moved', 'merge_result_missing']) {
      const before = calls(t)
      failOnce(t.wt, 'pushMergeResult', gitError(409, code))
      await t.session.pushResult(t.session.pushSnapshot()!)
      await settle()
      expect(t.session.state.notices.push).toEqual({ code: 'record_changed', tone: 'error' })
      expect(calls(t).results).toBe(before.results + 1)
    }
    expect(countOf(t.wt, 'pushMergeResult')).toBe(3)
    expect(argsOf(t.wt, 'pushMergeResult').every((args) => args[1] === 12)).toBe(true)
  })

  it('push_rejected keeps the merge result; already_published says so; a newer result voids the dialog', async () => {
    const t = setupSession({ wt: { results: mergeResults({ results: [mergeResultRow()] }) } })
    await open(t)
    failOnce(t.wt, 'pushMergeResult', gitError(500, 'push_rejected'))
    await t.session.pushResult(t.session.pushSnapshot()!)
    await settle()
    expect(t.session.state.notices.push).toEqual({ code: 'push_rejected_kept', tone: 'error' })

    t.wt.once('pushMergeResult', async () => ({
      pushedRef: null,
      pushedHead: null,
      targetBranch: 'v0.2',
      isProjectBase: true,
      mergeId: 11,
      mergeCommit: 'a'.repeat(40),
      alreadyPublished: true,
      jobId: null,
      phase: 'done',
    }))
    await t.session.pushResult(t.session.pushSnapshot()!)
    await settle()
    expect(t.session.state.notices.push).toEqual({ code: 'already_published', params: { target: 'v0.2' } })

    const snapshot = t.session.pushSnapshot()!
    t.session.refresh()
    await settle()
    await t.session.pushResult(snapshot)
    expect(countOf(t.wt, 'pushMergeResult')).toBe(2)
    expect(t.session.state.notices.push?.code).toBe('push_changed')
  })
})

describe('gitWorktreeApply — Fetch', () => {
  it('fetches the remote only, reads the git status, the judgment and the results again, and leaves the working files alone', async () => {
    const t = setupSession()
    await open(t)
    const before = calls(t)
    await t.session.fetchRemote()
    await settle()
    expect(argsOf(t.wt, 'fetchRefs')).toContainEqual([P, G])
    expect(t.session.state.notices.apply).toEqual({ code: 'fetched' })
    expect(calls(t)).toEqual({ ...before, git: before.git + 1, merge: before.merge + 1, results: before.results + 1 })
    expect(countOf(t.fake, 'push')).toBe(0)
    expect(countOf(t.wt, 'stage')).toBe(0)
  })

  it('a refused Fetch is a notice with its code; works without a workspace; read-only disables it', async () => {
    const t = setupSession({
      wt: { status: worktreeStatus({ worktreeAvailable: false, files: [], worktreeToken: null, indexToken: null }) },
    })
    await open(t)
    expect(t.session.reasons.value.fetch).toEqual({ disabled: false, code: null })
    failOnce(t.wt, 'fetchRefs', gitError(409, 'git_busy'))
    await t.session.fetchRemote()
    expect(t.session.state.notices.apply).toEqual({ code: 'git_busy', tone: 'error' })
    failOnce(t.wt, 'fetchRefs', gitError(500, 'git_error'))
    await t.session.fetchRemote()
    expect(t.session.state.notices.apply).toEqual({ code: 'git_error', tone: 'error' })
    t.git.setReadOnly(true)
    expect(t.session.reasons.value.fetch).toEqual({ disabled: true, code: 'read_only' })
    await t.session.fetchRemote()
    expect(countOf(t.wt, 'fetchRefs')).toBe(2)
  })
})
