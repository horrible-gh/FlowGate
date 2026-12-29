import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { rawWorktreeStatus } from '@testkit/seed/features/git/rawWorktreeAnswers'
import { settle } from '@testkit/time/settle'
import {
  commitWorktree,
  removeWorktreeFiles,
  revertWorktree,
  suggestWorktreeCommitMessage,
  worktreeErrorOf,
} from '@/features/git/api'

const G = 'p.m.0001'
const SERVER_TEXT = 'server text never kept'
const COMMIT = 'POST /api/v1/groups/:g/git/worktree/commit'
const REVERT = 'POST /api/v1/groups/:g/git/worktree/revert'
const REMOVE = 'POST /api/v1/groups/:g/git/worktree/remove'
const SUGGEST = 'POST /api/v1/groups/:g/git/worktree/commit-message/suggest'

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

describe('commit, revert, remove and suggest', () => {
  it('commit: the message as typed plus the index token the confirmation showed', async () => {
    apiFake.on(
      COMMIT,
      apiFake.ok({
        ok: true,
        result: { commit_sha: 'c'.repeat(40), commit: 'ccccccc', subject: 'fix: a', committed_paths: ['src\\a.ts'], committed_count: 1, status: rawWorktreeStatus(), status_error: null },
      }),
    )
    const result = await commitWorktree(G, ' fix: a ', 'ix-1')
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/groups/p.m.0001/git/worktree/commit' })
    expect((await lastRequest()).body).toEqual({ message: ' fix: a ', index_token: 'ix-1' })
    expect(result).toMatchObject({ commitSha: 'c'.repeat(40), commit: 'ccccccc', subject: 'fix: a', committedPaths: ['src/a.ts'], committedCount: 1, statusError: null })
  })

  it('a draft in my commit message style is read with its mark and committed with it', async () => {
    const message = '[시작] 등록\n\n- 본문'
    apiFake.on(SUGGEST, apiFake.ok({ ok: true, result: { suggested: message, styled: true, provider_id: 'opus', staged_count: 1, input_truncated: false, head: 'h1', index_token: 'ix-1' } }))
    await expect(suggestWorktreeCommitMessage(G, 'opus')).resolves.toMatchObject({ suggested: message, styled: true })
    apiFake.on(
      COMMIT,
      apiFake.ok({ ok: true, result: { commit_sha: 'c'.repeat(40), commit: 'ccccccc', subject: '[시작] 등록', committed_paths: [], committed_count: 1, status: rawWorktreeStatus(), status_error: null } }),
    )
    await commitWorktree(G, message, 'ix-1', true)
    expect((await lastRequest()).body).toEqual({ message, index_token: 'ix-1', styled: true })
  })

  it('commit refusals carry the per-class counts', async () => {
    apiFake.on(
      COMMIT,
      httpError(409, { ok: false, error: { code: 'staged_protected_paths', message: SERVER_TEXT, details: { counts: { hidden: 1, managed: 0, bogus: 'x' }, paths: [] } } }),
    )
    const failure = worktreeErrorOf(await commitWorktree(G, 'm', null).catch((e) => e))
    expect(failure.code).toBe('staged_protected_paths')
    expect(failure.details.counts).toEqual({ hidden: 1, managed: 0 })
    expect((await lastRequest()).body).toEqual({ message: 'm' })
  })

  it('revert / remove: per-path results', async () => {
    apiFake.on(
      REVERT,
      apiFake.ok({ ok: true, result: { results: [{ path: 'src\\a.ts', result: 'reverted' }, { result: 'x' }], status: rawWorktreeStatus(), status_error: null } }),
    )
    await expect(revertWorktree(G, ['src\\a.ts'], 'wt-1')).resolves.toMatchObject({ results: [{ path: 'src/a.ts', result: 'reverted' }] })
    expect((await lastRequest()).body).toEqual({ paths: ['src/a.ts'], worktree_token: 'wt-1' })
    apiFake.on(
      REMOVE,
      apiFake.ok({ ok: true, result: { results: [{ path: 'n.md', result: 'removed' }], status: rawWorktreeStatus(), status_error: null } }),
    )
    await expect(removeWorktreeFiles(G, ['n.md'], null)).resolves.toMatchObject({ results: [{ path: 'n.md', result: 'removed' }] })
    expect(await lastRequest()).toMatchObject({ path: '/api/v1/groups/p.m.0001/git/worktree/remove' })
    expect((await lastRequest()).body).toEqual({ paths: ['n.md'] })
  })

  it('suggest: the draft and the snapshot it saw; nothing else is called', async () => {
    apiFake.on(
      SUGGEST,
      apiFake.ok({ ok: true, result: { suggested: 'feat(git): x', source: 'ai', provider_id: 'opus', staged_count: 3, input_truncated: true, head: 'h1', index_token: 'ix-1' } }),
    )
    await expect(suggestWorktreeCommitMessage(G, 'opus')).resolves.toEqual({
      suggested: 'feat(git): x',
      providerId: 'opus',
      stagedCount: 3,
      inputTruncated: true,
      head: 'h1',
      indexToken: 'ix-1',
    })
    await settle()
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'POST', path: '/api/v1/groups/p.m.0001/git/worktree/commit-message/suggest', body: { provider_id: 'opus' } })
  })
})
