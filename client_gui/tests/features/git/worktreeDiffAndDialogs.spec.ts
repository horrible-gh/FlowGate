import { describe, expect, it } from 'vitest'
import type { WorktreeStatus } from '@/features/git/types'
import { click, confirmDialog, GROUP, PROJECT, q, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { gitError, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import {
  added,
  callsOfWorktree,
  clickEl,
  confirmText,
  counts,
  countWorktree,
  dialogOpen,
  inRow,
  mountWorktree,
  openFiles,
  setupWorktree,
  staged,
} from '@testkit/seed/features/git/worktreePanelScreen'

describe('center diff intent, badge, read-only and 403', () => {
  it('a row name opens its group diff (no compare base) in the Diff tab; nothing goes up', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), added('src/n.ts')] }))
    const w = await mountWorktree(t)
    expect(inRow('src/a.ts', 'git-row-open')?.getAttribute('title')).toBe('src/a.ts')
    await clickEl(inRow('src/a.ts', 'git-row-open'))
    expect(q('git-window')?.dataset.tab).toBe('diff')
    expect(q('git-center-diff')?.dataset.path).toBe('src/a.ts')
    expect(text('git-center-diff-letter')).toBe('M')
    await click('git-center-diff-back')
    expect(q('git-window')?.dataset.tab).toBe('files')
    await clickEl(inRow('src/n.ts', 'git-row-open'))
    expect(q('git-center-diff')?.dataset.path).toBe('src/n.ts')
    expect(callsOfWorktree(t.wt, 'loadFileDiff')).toEqual([
      [PROJECT, GROUP, 'src/a.ts', null],
      [PROJECT, GROUP, 'src/n.ts', null],
    ])
    expect(w.emitted('open-diff')).toBeUndefined()
  })

  it('the worktree count joins a count badge only; danger stays; nothing shows while the area is hidden', async () => {
    const files = [worktreeFile('a.ts'), worktreeFile('b.ts'), worktreeFile('c.ts')]
    const plain = setupWorktree(worktreeStatus({ files }))
    let w = await mountWorktree(plain)
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'count', text: '3' }])
    w.unmount()

    const dirty = setupWorktree(worktreeStatus({ files }), gitStatus({ baseDirty: { files: ['x.ts', 'y.ts'], mergeInProgress: false, aiRun: false } }))
    w = await mountWorktree(dirty)
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'count', text: '5' }])
    w.unmount()

    const danger = setupWorktree(worktreeStatus({ files }), gitStatus({ pending: [pendingRow()] }))
    w = await mountWorktree(danger)
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'danger', text: '!' }])
    w.unmount()

    const off = setupWorktree(worktreeStatus({ files }), gitStatus({ enabled: false }))
    w = await mountWorktree(off)
    expect(w.emitted('badge-change')).toBeUndefined()
  })

  it('read-only disables every write with its reason; reading a diff still works', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), staged('src/s.ts')] }))
    const w = await mountWorktree(t, { readOnly: true })
    for (const sel of ['git-changes-stage-all', 'git-stage-selected']) {
      const el = q(sel) as HTMLButtonElement | null
      if (el) expect(el.disabled, sel).toBe(true)
    }
    expect((inRow('src/a.ts', 'git-row-stage') as HTMLButtonElement).disabled).toBe(true)
    expect(inRow('src/a.ts', 'git-row-stage')?.getAttribute('title')).toBe('읽기 전용')
    expect((inRow('src/a.ts', 'git-row-revert') as HTMLButtonElement).disabled).toBe(true)
    expect((inRow('src/s.ts', 'git-row-unstage', 'staged') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-commit') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-commit-ai') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-commit-message') as HTMLInputElement).disabled).toBe(true)
    await clickEl(inRow('src/a.ts', 'git-row-open'))
    expect(countWorktree(t.wt, 'loadFileDiff')).toBe(1)
    expect(q('git-center-diff-lines')).not.toBeNull()
    expect(w.emitted('open-diff')).toBeUndefined()
  })

  it('a 403 on a write keeps every write disabled as No permission', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), worktreeFile('src/b.ts')] }))
    t.wt.once('stage', async () => {
      throw gitError(403, 'forbidden')
    })
    await mountWorktree(t)
    await clickEl(inRow('src/a.ts', 'git-row-stage'))
    expect(text('git-changes-notice')).toContain('권한 없음')
    expect((inRow('src/b.ts', 'git-row-stage') as HTMLButtonElement).disabled).toBe(true)
    expect(inRow('src/b.ts', 'git-row-stage')?.getAttribute('title')).toBe('권한 없음')
    expect((q('git-changes-stage-all') as HTMLButtonElement).disabled).toBe(true)
  })

  it('an E1 blocker disables only the operations it names, with its short reason', async () => {
    const t = setupWorktree(
      worktreeStatus({
        files: [worktreeFile('src/a.ts'), staged('src/s.ts')],
        blockers: [{ code: 'run_already_active', operations: ['stage', 'unstage', 'commit', 'revert', 'remove'] }],
      }),
    )
    await mountWorktree(t)
    expect(inRow('src/a.ts', 'git-row-stage')?.getAttribute('title')).toBe('AI 실행 중 · Git 변경 잠금')
    expect((inRow('src/s.ts', 'git-row-unstage', 'staged') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-commit-message') as HTMLInputElement).disabled).toBe(true)
    expect(text('git-commit-reason')).toBe('AI 실행 중 · Git 변경 잠금')
    // The AI draft is not one of the blocked operations, but it closes with the commit's reason while the commit is blocked.
    expect((q('git-commit-ai') as HTMLButtonElement).disabled).toBe(true)
    expect(q('git-commit-ai')?.getAttribute('title')).toBe('AI 실행 중 · Git 변경 잠금')
  })
})

// A worktree confirm dialog is bound to the context it was opened in: a dialog opened in one Flow
// closes when the context moves on, and nothing it would have run is ever sent to another Flow,
// even where that Flow has the same path or the same index token.
describe('worktree confirm dialogs follow the context they were opened in', () => {
  const FLOW_B = { groupId: 'p.m.0002', name: '다른 Flow' }
  const mixed = () => worktreeStatus({ files: [worktreeFile('src/a.ts'), staged('s.ts'), added('src/n.ts')] })

  it('revert: a dialog, then Flow B, sends nothing to B; B asks its own and sends to B', async () => {
    const t = setupWorktree(mixed())
    const w = await mountWorktree(t)
    await clickEl(inRow('src/a.ts', 'git-row-revert'))
    expect(dialogOpen()).toBe(true)
    await w.setProps({ flow: FLOW_B })
    await settle()
    expect(dialogOpen()).toBe(false)
    expect(countWorktree(t.wt, 'revert')).toBe(0)
    // B lists the same path; its own dialog acts on B (the Git modeless closed with A).
    await openFiles()
    await clickEl(inRow('src/a.ts', 'git-row-revert'))
    await confirmDialog()
    expect(countWorktree(t.wt, 'revert')).toBe(1)
    expect(callsOfWorktree(t.wt, 'revert')[0][0]).toBe(FLOW_B.groupId)
  })

  it('remove: a dialog, then another project, closes it and sends nothing', async () => {
    const t = setupWorktree(mixed())
    const w = await mountWorktree(t)
    await clickEl(inRow('src/n.ts', 'git-row-remove'))
    expect(dialogOpen()).toBe(true)
    await w.setProps({ projectId: 'p2' })
    await settle()
    expect(dialogOpen()).toBe(false)
    expect(countWorktree(t.wt, 'remove')).toBe(0)
    expect(countWorktree(t.wt, 'revert')).toBe(0)
  })

  it('commit: a snapshot, then Flow B with the same index token, closes it with no commit to B', async () => {
    const t = setupWorktree(mixed())
    const w = await mountWorktree(t)
    await typeInto('git-commit-message', 'A commit')
    await click('git-commit')
    expect(confirmText()).toContain('Stage된 1개 파일')
    await w.setProps({ flow: FLOW_B })
    await settle()
    expect(dialogOpen()).toBe(false)
    // B shows the same index token the A dialog fixed.
    expect(callsOfWorktree(t.wt, 'loadStatus').at(-1)?.[0]).toBe(FLOW_B.groupId)
    expect(t.wt.db.status.indexToken).toBe('ix-1')
    expect(countWorktree(t.wt, 'commit')).toBe(0)
    await openFiles()
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('')
  })

  it('AI overwrite: a dialog, then the gate closes on a failed git/status re-read, closes it with no AI draft', async () => {
    const t = setupWorktree(mixed())
    await mountWorktree(t)
    await typeInto('git-commit-message', 'mine')
    await click('git-commit-ai')
    expect(confirmText()).toContain('입력한 메시지를 AI 제안으로 바꿀까요?')
    t.fake.once('loadStatus', async () => {
      throw gitError(500, 'git_error')
    })
    await click('git-refresh')
    expect(q('git-worktree')).toBeNull()
    expect(dialogOpen()).toBe(false)
    expect(countWorktree(t.wt, 'suggestCommitMessage')).toBe(0)
  })

  it('a dialog of the current context still runs; unmounting with one open sends nothing', async () => {
    const t = setupWorktree(mixed())
    const w = await mountWorktree(t)
    await clickEl(inRow('src/a.ts', 'git-row-revert'))
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'revert')).toContainEqual([GROUP, ['src/a.ts'], 'wt-1'])
    await clickEl(inRow('src/n.ts', 'git-row-remove'))
    expect(dialogOpen()).toBe(true)
    w.unmount()
    await settle()
    expect(dialogOpen()).toBe(false)
    expect(countWorktree(t.wt, 'remove')).toBe(0)
  })
})

describe('late write answers after a Flow switch', () => {
  it('a late stage answer of Flow A never shows in Flow B, neither while B reads its first status nor after', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), worktreeFile('src/b.ts')] }))
    const gate = deferred<void>()
    const answerOfA = {
      applied: ['src/a.ts', 'src/b.ts'],
      appliedHiddenCount: 0,
      skipped: { managed: 0, hidden: 0, excludedNew: 0, unsupported: 0 },
      status: worktreeStatus({ files: [staged('src/a.ts'), staged('src/b.ts')], counts: counts({ changed: 2, staged: 2 }) }),
      statusError: null,
    }
    t.wt.once('stage', async () => {
      await gate.promise
      return answerOfA
    })
    const w = await mountWorktree(t)
    await click('git-changes-stage-all')
    expect(countWorktree(t.wt, 'stage')).toBe(1)
    // B's first status read is still on its way when A's answer arrives.
    const firstOfB = deferred<WorktreeStatus>()
    t.wt.once('loadStatus', () => firstOfB.promise)
    await w.setProps({ flow: { groupId: 'p.m.0002', name: '다른 Flow' } })
    await settle()
    expect(q('git-worktree-loading')).not.toBeNull()
    gate.resolve()
    await settle()
    expect(q('git-worktree-loading')).not.toBeNull()
    expect(q('git-changes')).toBeNull()
    expect(countWorktree(t.wt, 'loadFileDiff')).toBe(0)
    const ofB = worktreeStatus({ groupId: 'p.m.0002', worktreeToken: 'wt-b', files: [worktreeFile('b/x.ts'), worktreeFile('b/y.ts')] })
    // The fake keeps one worktree: from here on it is B's (opening the Git modeless reads it again).
    t.wt.db.status = ofB
    firstOfB.resolve(ofB)
    await settle()
    await openFiles()
    expect(text('git-changes-count')).toBe('2')
    expect(text('git-changes-staged')).toBe('0')
    expect(q('git-changes-notice')).toBeNull()
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'count', text: '2' }])
  })
})
