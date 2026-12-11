import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  abortFailureOf,
  abortMerge,
  fetchAbortFailures,
  fetchConflicts,
  fetchForceCleanupPreview,
  forceCleanup,
  gitErrorOf,
  gitReasonOf,
} from '@/features/git/api'

const G = 'p.m.0001'
const MERGE = '/api/v1/groups/:g/git/merge/:m'

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

describe('conflicts: abort_failure and companion_files', () => {
  it('keeps the recorded abort failure and the moved files resolved together', async () => {
    apiFake.on(`GET ${MERGE}/conflicts`, apiFake.ok({
      ok: true,
      merge_id: 7,
      files: [{ path: 'a.ts', conflict_count: 1 }],
      resolved_paths: [],
      abort_failure: { trigger: 'user_abort', reason: "error: Entry 'a.ts' not uptodate. Cannot merge.", returncode: 128, at: '2026-11-19T10:09:58+09:00', instance_id: 'x' },
      companion_files: [{ path: 'resources\\a.ts', source_path: 'a.ts' }, { path: 'only.ts' }, { nope: 1 }],
    }))
    await expect(fetchConflicts(G, 7)).resolves.toMatchObject({
      abortFailure: { trigger: 'user_abort', reason: "error: Entry 'a.ts' not uptodate. Cannot merge.", returncode: 128, at: '2026-11-19T10:09:58+09:00' },
      companionFiles: [{ path: 'resources/a.ts', sourcePath: 'a.ts' }, { path: 'only.ts', sourcePath: null }],
    })
  })

  it('reads absent / malformed answers as none', () => {
    expect(abortFailureOf(null)).toBeNull()
    expect(abortFailureOf([])).toBeNull()
    expect(abortFailureOf('x')).toBeNull()
    expect(abortFailureOf({})).toEqual({ trigger: null, reason: null, returncode: null, at: null })
  })
})

describe("git's reason of a refused request", () => {
  const reason = "error: Entry 'a.ts' not uptodate. Cannot merge."

  it('is read from error.details.reason, else error.params.reason', async () => {
    apiFake.on(
      `POST ${MERGE}/abort`,
      httpError(500, { ok: false, error: { code: 'git_error', details: { reason, recovery: 'force_cleanup' }, params: { reason: 'other' } } }),
      httpError(500, { ok: false, error: { code: 'git_error', params: { reason } } }),
    )
    const first = await abortMerge(G, 7).catch((error) => gitErrorOf(error))
    expect(gitReasonOf(first as never)).toBe(reason)
    expect((first as { details: { recovery?: string } }).details.recovery).toBe('force_cleanup')
    expect(gitReasonOf((await abortMerge(G, 7).catch((error) => gitErrorOf(error))) as never)).toBe(reason)
  })

  it('is null when the server gave none', async () => {
    apiFake.on(`POST ${MERGE}/abort`, httpError(500, { ok: false, error: { code: 'git_error' } }))
    expect(gitReasonOf((await abortMerge(G, 7).catch((error) => gitErrorOf(error))) as never)).toBeNull()
  })
})

describe('administrator forced cleanup', () => {
  it('reads the preview (read only GET) as the model', async () => {
    apiFake.on(`GET ${MERGE}/force-cleanup`, apiFake.ok({ ok: true, result: {
      merge_id: 7, workspace: '/w/feature_v0.2.0-57fd', target_branch: 'feature/v0.2.0', head: '81d1e0a9', baseline_head: '81d1e0a9', head_matches_baseline: true,
      discarded_paths: ['a\\b.ts'], abort_failure: { reason: 'r' }, group_branch_untouched: true,
    } }))
    await expect(fetchForceCleanupPreview(G, 7)).resolves.toEqual({
      mergeId: 7, workspace: '/w/feature_v0.2.0-57fd', targetBranch: 'feature/v0.2.0', head: '81d1e0a9', baselineHead: '81d1e0a9', headMatchesBaseline: true,
      discardedPaths: ['a/b.ts'], abortFailure: { trigger: null, reason: 'r', returncode: null, at: null }, groupBranchUntouched: true,
    })
    await settle()
    expect(apiFake.requests.map((request) => `${request.method} ${request.path}`)).toEqual(['GET /api/v1/groups/p.m.0001/git/merge/7/force-cleanup'])
  })

  it('POSTs the cleanup to the same path and reads the end state', async () => {
    apiFake.on(`POST ${MERGE}/force-cleanup`, apiFake.ok({ ok: true, result: { status: 'aborted', forced: true, workspace: '/w', target_branch: 'main', reset_head: 'abc', discarded_paths: ['x'], branch_preserved: true } }))
    await expect(forceCleanup(G, 7)).resolves.toEqual({ status: 'aborted', forced: true, workspace: '/w', targetBranch: 'main', resetHead: 'abc', discardedPaths: ['x'], branchPreserved: true })
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/groups/p.m.0001/git/merge/7/force-cleanup' })
    expect((await lastRequest()).body).toEqual({})
  })

  it('a refusal (403 for a non-administrator, 409 head moved) is a Git error with its code', async () => {
    apiFake.on(
      `POST ${MERGE}/force-cleanup`,
      httpError(409, { ok: false, error: { code: 'force_cleanup_head_moved' } }),
      httpError(403, { ok: false, error: { code: 'forbidden' } }),
    )
    expect(gitErrorOf(await forceCleanup(G, 7).catch((error) => error))).toMatchObject({ code: 'force_cleanup_head_moved', status: 409 })
    expect(gitErrorOf(await forceCleanup(G, 7).catch((error) => error))).toMatchObject({ code: 'forbidden', status: 403 })
  })

  it('lists the sessions marked as a failed abort cleanup of a project', async () => {
    apiFake.on('GET /api/v1/projects/:p/git/merge-abort-failures', apiFake.ok({ ok: true, result: { project_id: 'p', sessions: [
      { merge_id: 457, group_id: 'p.m.0036', kind: 'merge', target_branch: 'feature/v0.2.0', abort_failure: { reason: 'r', at: 't' }, touched_at: 'x' },
      { group_id: 'no merge id' },
    ] } }))
    await expect(fetchAbortFailures('p')).resolves.toEqual([
      { mergeId: 457, groupId: 'p.m.0036', kind: 'merge', targetBranch: 'feature/v0.2.0', abortFailure: { trigger: null, reason: 'r', returncode: null, at: 't' }, touchedAt: 'x' },
    ])
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/projects/p/git/merge-abort-failures' })
  })
})
