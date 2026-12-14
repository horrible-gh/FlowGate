import { describe, expect, it } from 'vitest'
import { callsOf, GROUP, serveGitPanelRoutes, PROJECT, q } from '@testkit/seed/features/git/gitPanelScreen'
import { conflictSession, createGitSourceFake, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { settle } from '@testkit/time/settle'
import { exposed } from '@testkit/mount/exposed'
import { DesignerGitPanel } from '@/features/git'
import { mountApp } from '@testkit/mount/mountApp'

// The Git tab with an open update (update) conflict session that the git/status answer gives no conflict row for:
// the panel shows the session in the conflict card, with its actions, instead of a bare open-session line.
const OPS = ['stage', 'unstage', 'commit', 'revert', 'remove']

async function open(kind: string) {
  const wt = createWorktreeSourceFake({
    status: worktreeStatus({ files: [], blockers: [{ code: 'session_open', operations: OPS, sessionKind: kind, mergeId: 553 }] }),
  })
  const fake = createGitSourceFake(
    { status: gitStatus({ pending: [] }), conflicts: { ...conflictSession(), mergeId: 553 } },
    { worktree: wt.source },
  )
  serveGitPanelRoutes()
  const { wrapper } = await mountApp(DesignerGitPanel, {
    props: { projectId: PROJECT, flow: { groupId: GROUP, name: 'Flow' }, source: fake.source, readOnly: false },
  })
  await settle(2)
  return { wt, fake, w: wrapper }
}

describe('an open update conflict session with no git/status row', () => {
  it('is shown in the conflict card with its actions, not as a bare open-session line; its end is told to the Flow tab', async () => {
    const { wt, fake, w } = await open('group_update')
    expect(q('git-conflict-card')).not.toBeNull()
    expect(q('git-open-session')).toBeNull()
    expect(callsOf(fake, 'fetchConflicts').at(-1)).toEqual([GROUP, 553])
    for (const id of ['git-conflict-ai', 'git-conflict-manual', 'git-conflict-abort']) expect(q(id)?.hasAttribute('disabled'), id).toBe(false)
    expect(w.emitted('git-conflict-change')).toEqual([[GROUP]])
    // The session ended (interrupted / resolved / swept): the worktree status no longer names it.
    wt.db.status = worktreeStatus({ files: [] })
    await exposed<{ refresh(): Promise<void> }>(w).refresh()
    await settle(2)
    expect(q('git-conflict-card')).toBeNull()
    expect(q('git-open-session')).toBeNull()
    expect(w.emitted('git-conflict-change')).toEqual([[GROUP], [GROUP]])
  })

  it('a session the conflict card does not handle keeps the open-session line with its abort', async () => {
    const { w } = await open('branch_merge')
    expect(q('git-conflict-card')).toBeNull()
    expect(q('git-open-session')?.getAttribute('data-session-kind')).toBe('branch_merge')
    expect(q('git-session-abort')).not.toBeNull()
    expect(w.emitted('git-conflict-change')).toBeUndefined()
  })
})
