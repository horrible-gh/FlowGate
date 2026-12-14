import { beforeEach, describe, expect, it } from 'vitest'
import { getRetryDelayMs } from '@shared/api'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { fetchFlowChangeSet, fetchFlowFileDiff, fetchProjectGitStatus } from '@/features/project/api'

const STATUS = 'GET /api/v1/projects/p/git/status'
const CHANGES = 'GET /api/v1/projects/p/git/groups/g/changes'
const DIFF = 'GET /api/v1/projects/p/git/groups/g/diff'

/** Upper bound on the rounds spent waiting for resends, so a client that never stops fails the test instead of hanging it. */
const MAX_RETRY_ROUNDS = 50

const UNVERIFIED = httpError(409, { ok: false, error: { code: 'group_work_base_unverified' } })
const DIVERGED = httpError(409, { ok: false, error: { code: 'group_work_base_diverged' } })

// Each transport failure with the HTTP status it carries (undefined for a network failure).
const failures: Array<[string, Reply, number | undefined]> = [
  ['floor 409 unverified', UNVERIFIED, 409],
  ['floor 409 diverged', DIVERGED, 409],
  ['404', httpError(404), 404],
  ['403', httpError(403), 403],
  ['network', networkError(), undefined],
]

const statusBody = (fields: Record<string, unknown>) => ({
  ok: true,
  status: { enabled: true, base_branch: 'v0.2', base_branch_configured: true, slots: [], ...fields },
})

/** Runs the fake clock through the resends of a failed GET until the request settles. */
async function runGetRetries(clock: FakeClock, request: Promise<unknown>): Promise<void> {
  let done = false
  void request.then(() => {
    done = true
  })
  for (let attempt = 0; attempt < MAX_RETRY_ROUNDS; attempt += 1) {
    await settle()
    if (done) return
    await clock.advance(getRetryDelayMs(attempt))
  }
}

beforeEach(() => {
  fixedRandom(0)
  signedIn()
})

describe('git/status reports the Base against its remote', () => {
  it('maps ahead / behind and a measured unpushed block with its merges', async () => {
    apiFake.on(
      STATUS,
      apiFake.ok(
        statusBody({
          ahead_count: 3,
          behind_count: 0,
          unpushed: {
            count: 2,
            commit_count: 3,
            measured: true,
            remote_branch_missing: false,
            local_commit_count: null,
            merges: [
              { merge_commit: 'abc1234', group_id: 'p.m.0001', subject: 'Merge flow', merged_at: '2026-10-16T10:00:00+09:00', can_unmerge: true, blocked_reason: null },
              { merge_commit: 'def5678', group_id: null, subject: 'Merge other', merged_at: null, can_unmerge: false, blocked_reason: 'unmapped' },
              { merge_commit: '', group_id: 'x' },
              null,
            ],
          },
        }),
      ),
    )
    const status = await fetchProjectGitStatus('p')
    expect(status?.aheadCount).toBe(3)
    expect(status?.behindCount).toBe(0)
    expect(status?.unpushed).toEqual({
      count: 2,
      commitCount: 3,
      measured: true,
      remoteBranchMissing: false,
      localCommitCount: null,
      merges: [
        { mergeCommit: 'abc1234', groupId: 'p.m.0001', subject: 'Merge flow', mergedAt: '2026-10-16T10:00:00+09:00', canUnmerge: true, blockedReason: null },
        // A merge the server could not map keeps its null group (unmapped), not dropped.
        { mergeCommit: 'def5678', groupId: null, subject: 'Merge other', mergedAt: null, canUnmerge: false, blockedReason: 'unmapped' },
      ],
    })
  })

  it('an unmeasured Base is never read as 0', async () => {
    apiFake.on(
      STATUS,
      apiFake.ok(
        statusBody({ unpushed: { count: 0, commit_count: 0, merges: [], measured: false, remote_branch_missing: true, local_commit_count: 5 } }),
      ),
    )
    const status = await fetchProjectGitStatus('p')
    expect(status?.unpushed).toEqual({ count: null, commitCount: null, measured: false, remoteBranchMissing: true, localCommitCount: 5, merges: [] })
  })

  it('a field the server sends without a number is null; Git off sends null counts', async () => {
    apiFake.on(
      STATUS,
      apiFake.ok({
        ok: true,
        status: { enabled: false, base_branch: null, base_branch_configured: false, ahead_count: null, behind_count: null, slots: [] },
      }),
      // JSON has no NaN; the page receives it as null.
      apiFake.ok(statusBody({ ahead_count: '3', behind_count: Number.NaN, unpushed: 'x' })),
    )
    const status = await fetchProjectGitStatus('p')
    expect(status?.aheadCount).toBeNull()
    expect(status?.behindCount).toBeNull()
    expect(status && 'unpushed' in status).toBe(false)

    const odd = await fetchProjectGitStatus('p')
    expect(odd).toMatchObject({ aheadCount: null, behindCount: null, unpushed: null })
  })

  it('a server without the fields leaves them out: unknown, never 0, and the older shape intact', async () => {
    apiFake.on(STATUS, apiFake.ok(statusBody({})))
    const status = await fetchProjectGitStatus('p')
    expect(status?.aheadCount ?? null).toBeNull()
    expect(status?.behindCount ?? null).toBeNull()
    expect(status?.unpushed ?? null).toBeNull()
    expect(Object.keys(status ?? {}).sort()).toEqual(['baseBranch', 'baseDirty', 'baseUntracked', 'enabled', 'pending', 'slots'])
  })
})

describe('/changes: scope floor, line counts, tool artifacts', () => {
  it('maps the floor, the per-file line counts and the artifact count (no artifact path kept)', async () => {
    apiFake.on(CHANGES, apiFake.ok({
      data: {
        group_id: 'g',
        branch: 'flow-1',
        commit: 'abc',
        base_branch: 'v0.2',
        work_base_ref: 'v0.2',
        scope_base_sha: 'mb1',
        work_base_sha: 'wb1',
        work_base_sync_sha: null,
        work_base_state: 'verified',
        changes: [
          { path: 'src\\a.ts', status: 'M', insertions: 3, deletions: 1 },
          { path: 'bin.dat', status: 'M', insertions: null, deletions: null },
        ],
        tool_artifacts: ['.flowgate/run.log', 'tmp/x'],
      },
    }))
    const set = await fetchFlowChangeSet('p', 'g', { base: 'release' })
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects/p/git/groups/g/changes'])
    expect(apiFake.requests[0].query).toEqual({ base: 'release' })
    expect(set).toEqual({
      groupId: 'g',
      branch: 'flow-1',
      commit: 'abc',
      baseBranch: 'v0.2',
      changes: [
        { path: 'src/a.ts', status: 'M', insertions: 3, deletions: 1 },
        { path: 'bin.dat', status: 'M', insertions: null, deletions: null },
      ],
      floor: { workBaseRef: 'v0.2', scopeBaseSha: 'mb1', workBaseSha: 'wb1', workBaseSyncSha: null, workBaseState: 'verified' },
      toolArtifactCount: 2,
    })
    expect(JSON.stringify(set)).not.toContain('run.log')
  })

  it('a server without the floor leaves floor, counts and artifacts out, as before', async () => {
    apiFake.on(CHANGES, apiFake.ok({ data: { group_id: 'g', branch: 'flow-1', changes: [{ path: 'a', status: 'M' }] } }))
    const set = await fetchFlowChangeSet('p', 'g')
    expect(Object.keys(set).sort()).toEqual(['baseBranch', 'branch', 'changes', 'commit', 'groupId'])
    expect(Object.keys(set.changes[0]).sort()).toEqual(['path', 'status'])
  })

  it('a floor field alone builds the floor; a non-number count is null', async () => {
    apiFake.on(
      CHANGES,
      apiFake.ok({
        data: { group_id: 'g', branch: 'flow-1', work_base_ref: ' v0.2 ', changes: [{ path: 'a', status: 'M', insertions: '3' }] },
      }),
    )
    const set = await fetchFlowChangeSet('p', 'g')
    expect(set.floor).toEqual({ workBaseRef: 'v0.2', scopeBaseSha: null, workBaseSha: null, workBaseSyncSha: null, workBaseState: null })
    expect(set.changes[0]).toEqual({ path: 'a', status: 'M', insertions: null })
  })
})

describe('/changes and /diff keep the transport error as cause with the current display message', () => {
  it.each(failures)('/changes: %s', async (_label, reply, status) => {
    const clock = fakeClock()
    apiFake.on(CHANGES, reply)
    const pending = fetchFlowChangeSet('p', 'g').catch((e) => e)
    await runGetRetries(clock, pending)
    const error = await pending
    expect(error.message).toBe(status === undefined ? 'Network connection failed.' : 'Failed to load the Flow changes.')
    expect(error.cause).toBeDefined()
    expect(error.cause?.response?.status).toBe(status)
    await restoreConnection(clock)
  })

  it.each(failures)('/diff: %s', async (_label, reply, status) => {
    const clock = fakeClock()
    apiFake.on(DIFF, reply)
    const pending = fetchFlowFileDiff('p', 'g', 'src/a.ts').catch((e) => e)
    await runGetRetries(clock, pending)
    const error = await pending
    expect(error.message).toBe(status === undefined ? 'Network connection failed.' : 'Failed to load the file diff.')
    expect(error.cause).toBeDefined()
    expect(error.cause?.response?.status).toBe(status)
    await restoreConnection(clock)
  })

  it('the Git part reads the server code through the kept cause', async () => {
    const clock = fakeClock()
    apiFake.on(DIFF, UNVERIFIED)
    const { gitErrorOf } = await import('@/features/git/api')
    const pending = fetchFlowFileDiff('p', 'g', 'src/a.ts').catch((e) => e)
    await runGetRetries(clock, pending)
    const error = await pending
    expect(gitErrorOf(error)).toMatchObject({ code: 'group_work_base_unverified', status: 409 })
  })
})
