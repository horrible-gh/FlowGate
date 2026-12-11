import { describe, expect, it } from 'vitest'
import type { FlowChangeSet, ProjectGitStatus } from '@/features/project'
import type { ManualMergeView } from '@/features/git/types'
import { choose, click, confirmDialog, countOf, dialogMessage, GROUP, PROJECT, q, qa, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitError, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  callsOfWorktree,
  clickEl,
  countWorktree,
  mountWorktree,
  openGitWindowTab,
  type WorktreeSetup,
} from '@testkit/seed/features/git/worktreePanelScreen'
import { createWorktreeSourceFake, type WorktreeFakeState } from '@testkit/seed/features/git/worktreeSourceFake'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The `Base apply` tab of the Git modeless, second part: the follow-up Push that waits for a remote, the
// Fetch and its refresh, the no-workspace area, read-only and a 403, and the `Diff` / `Status` tabs of the
// same window.

type WorktreeOverrides = Parameters<typeof createWorktreeSourceFake>[1]

function setup(init: Partial<WorktreeFakeState> = {}, gitInit?: ProjectGitStatus, overrides: WorktreeOverrides = {}): WorktreeSetup {
  const wt = createWorktreeSourceFake(init, overrides)
  const fake = createGitSourceFake(gitInit ? { status: gitInit } : {}, { worktree: wt.source })
  return { wt, fake }
}

const disabled = (sel: string) => q<HTMLButtonElement>(sel)?.disabled
const windowTab = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-tab"][data-tab="${tab}"]`)
const panel = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-panel"][data-tab="${tab}"]`)
const openTab = (tab: string) => clickEl(windowTab(tab))
const rows = () => qa('[data-test="git-apply-diff-row"]').map((r) => r.dataset.path)
const list = (target: string, paths: Array<[string, string]>): FlowChangeSet => ({
  groupId: GROUP,
  branch: 'flowgate_v02_0008',
  commit: 'h1',
  baseBranch: target,
  changes: paths.map(([path, letter]) => ({ path, status: letter })),
})

/** Mounts the panel and opens the Git modeless on its `Base apply` tab. */
async function openApply(t: WorktreeSetup, props: Record<string, unknown> = {}) {
  const wrapper = await mountWorktree(t, props, { window: false })
  await openGitWindowTab('merge')
  return wrapper
}

describe('Base Apply — the follow-up Push only while a merge waits for its remote', () => {
  it('no result, or only published / moved rows: no Push part at all', async () => {
    const t = setup({
      results: mergeResults({
        results: [
          mergeResultRow({ mergeId: 1, pushAvailable: false, pushBlockedReason: 'already_published' }),
          mergeResultRow({ mergeId: 2, pushAvailable: false, pushBlockedReason: 'target_moved' }),
        ],
      }),
    })
    await openApply(t)
    expect(q('git-result-push')).toBeNull()
    expect(text('git-apply-ahead')).toBe('1')
  })

  it('a row waiting behind the group Git job: a disabled Push and its reason (unmeasured alone shows nothing)', async () => {
    const t = setup({ results: mergeResults({ results: [mergeResultRow({ pushAvailable: false, pushBlockedReason: 'group_blocked' })] }) })
    await openApply(t)
    expect(q('git-result-push')?.dataset.mode).toBe('blocked')
    expect(disabled('git-result-push-button')).toBe(true)
    expect(text('git-result-push-reason')).toBe('진행 중인 Git 작업 뒤에 Push 가능')
  })

  it('one candidate: its target and one Push; the dialog names it and the other Base merges; the Push sends the record only', async () => {
    const t = setup(
      { results: mergeResults({ results: [mergeResultRow()] }) },
      gitStatus({
        unpushed: {
          count: 3,
          commitCount: 5,
          measured: true,
          remoteBranchMissing: false,
          localCommitCount: null,
          merges: [],
        },
      }),
    )
    await openApply(t)
    expect(q('git-result-push')?.dataset.mode).toBe('one')
    expect(text('git-result-push-label')).toBe('원격 미반영 · v0.2')
    expect(q('git-result-push-choice')).toBeNull()
    await click('git-result-push-button')
    expect(dialogMessage()).toBe('v0.2에 머지 결과를 Push합니다. Worktree 직접 Push가 아닙니다. Base의 다른 미반영 머지 2개도 함께 올라갑니다.')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'pushMergeResult')).toContainEqual([GROUP, 11, 'a'.repeat(40)])
    expect(countOf(t.fake, 'push')).toBe(0)
    expect(text('git-result-push-notice')).toContain('v0.2에 머지 결과를 Push했습니다.')
  })

  it('an unmeasured Base says so in the dialog', async () => {
    const t = setup(
      { results: mergeResults({ results: [mergeResultRow()] }) },
      gitStatus({ unpushed: { count: null, commitCount: null, measured: false, remoteBranchMissing: null, localCommitCount: 2, merges: [] } }),
    )
    await openApply(t)
    await click('git-result-push-button')
    expect(dialogMessage()).toBe('v0.2에 머지 결과를 Push합니다. Worktree 직접 Push가 아닙니다. Base 원격 상태 확인 불가.')
  })

  it('two or more: a small choice (target · short commit · time), newest first; Push sends the chosen record', async () => {
    const t = setup({
      results: mergeResults({
        results: [
          mergeResultRow({
            mergeId: 12,
            target: { targetBranch: 'release', isProjectBase: false },
            mergeCommit: 'b'.repeat(40),
            completedAt: '2026-10-16T11:05:00+09:00',
          }),
          mergeResultRow({ mergeId: 11 }),
        ],
      }),
    })
    await openApply(t)
    expect(q('git-result-push')?.dataset.mode).toBe('many')
    expect(qa('[data-test="git-result-push-choice"] option').map((o) => o.textContent?.trim())).toEqual([
      'release · bbbbbbb · 10-16 11:05',
      'v0.2 · aaaaaaa · 10-16 10:21',
    ])
    expect((q('git-result-push-choice') as HTMLSelectElement).value).toBe('12')
    await choose('git-result-push-choice', '11')
    await click('git-result-push-button')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'pushMergeResult')).toContainEqual([GROUP, 11, 'a'.repeat(40)])
  })

  it('stale_target: the judgment is read again, "Check again before Push", nothing resent; a rejected Push then keeps the local merge', async () => {
    const t = setup({ results: mergeResults({ results: [mergeResultRow()] }) })
    await openApply(t)
    const before = countWorktree(t.wt, 'loadMergeResults')
    t.wt.once('pushMergeResult', async () => {
      throw gitError(409, 'stale_target')
    })
    await click('git-result-push-button')
    await confirmDialog()
    expect(text('git-result-push-notice')).toContain('기록이 바뀌어 다시 읽었습니다. 다시 확인 후 Push하세요.')
    expect(countWorktree(t.wt, 'loadMergeResults')).toBe(before + 1)
    expect(countWorktree(t.wt, 'pushMergeResult')).toBe(1)
    t.wt.once('pushMergeResult', async () => {
      throw gitError(500, 'push_rejected')
    })
    await click('git-result-push-button')
    await confirmDialog()
    expect(text('git-result-push-notice')).toContain('로컬 반영 보존')
  })
})

describe('Base Apply — Fetch, no workspace, read-only / 403', () => {
  it('Fetch: E12 only (never a git fetch or push request), then git/status, E8 and E10 again', async () => {
    const t = setup()
    await openApply(t)
    const e8 = countWorktree(t.wt, 'loadManualMerge')
    const git = countOf(t.fake, 'loadStatus')
    await clickEl(q('git-apply-fetch'))
    expect(callsOfWorktree(t.wt, 'fetchRefs')).toContainEqual([PROJECT, GROUP])
    expect(countOf(t.fake, 'push')).toBe(0)
    expect(countOf(t.fake, 'loadStatus')).toBe(git + 1)
    expect(countWorktree(t.wt, 'loadManualMerge')).toBe(e8 + 1)
    expect(text('git-apply-notice')).toContain('원격 정보를 갱신했습니다(작업 파일은 바뀌지 않음).')
  })

  it('no workspace: no file list or commit line; Base apply has Fetch and the follow-up Push only', async () => {
    const t = setup({
      status: worktreeStatus({ worktreeAvailable: false, files: [], worktreeToken: null, indexToken: null }),
      results: mergeResults({ results: [mergeResultRow()] }),
    })
    await mountWorktree(t, {}, { window: false })
    expect(q('git-changes')).toBeNull()
    expect(q('git-commit-bar')).toBeNull()
    await openGitWindowTab('merge')
    expect(q('git-changes')).toBeNull()
    expect(q('git-commit-bar')).toBeNull()
    // one short line instead of the explanation, and no count without a workspace.
    expect(text('git-apply-unavailable')).toBe('작업 공간 없음')
    expect(q('git-apply-stats')).toBeNull()
    expect(q('git-apply-target')).toBeNull()
    expect(q('git-apply-merge')).toBeNull()
    expect(q('git-apply-push-after')).toBeNull()
    expect(disabled('git-apply-fetch')).toBe(false)
    expect(q('git-result-push')?.dataset.mode).toBe('one')
    await clickEl(q('git-apply-fetch'))
    expect(countWorktree(t.wt, 'fetchRefs')).toBe(1)
  })

  it('read-only: merge, Push and Fetch off with Read only; the panes still read', async () => {
    const t = setup({ results: mergeResults({ results: [mergeResultRow()] }) })
    await openApply(t, { readOnly: true })
    expect([disabled('git-apply-merge'), disabled('git-result-push-button'), disabled('git-apply-fetch')]).toEqual([true, true, true])
    expect(text('git-apply-reason')).toBe('읽기 전용')
    expect(q('git-apply-fetch')?.getAttribute('title')).toBe('읽기 전용')
    await openTab('diff')
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
  })

  it('a 403 on a merge keeps every write off as No permission', async () => {
    const t = setup()
    await openApply(t)
    t.wt.once('manualMerge', async () => {
      throw gitError(403, 'forbidden')
    })
    await click('git-apply-merge')
    await confirmDialog()
    expect(text('git-apply-reason')).toBe('권한 없음')
    expect(disabled('git-apply-fetch')).toBe(true)
    await openTab('files')
    expect(disabled('git-commit')).toBe(true)
  })
})

describe('Base Apply — the `Diff` / `Status` tabs of the Git modeless', () => {
  it('`Diff`: the chosen target list; a row opens its diff against that target in the tab; a target change closes it', async () => {
    const t = setup({ targetChanges: { 'v0.2': list('v0.2', [['src/a.ts', 'M']]), release: list('release', [['r.ts', 'A'], ['x.ts', 'R']]) } })
    const w = await openApply(t)
    await openTab('diff')
    expect(text('git-apply-diff-title')).toBe('v0.2 기준 변경 1개')
    await openTab('merge')
    await choose('git-apply-target', 'release')
    await openTab('diff')
    expect(callsOfWorktree(t.wt, 'loadTargetChanges').map((c) => c[2])).toEqual(['v0.2', 'release'])
    expect(rows()).toEqual(['r.ts', 'x.ts'])
    await clickEl(qa('[data-test="git-apply-diff-row"]')[0])
    expect(text('git-center-diff-path')).toBe('r.ts')
    expect(text('git-center-diff-compare')).toBe('release 기준 ↔ 작업 파일')
    await click('git-center-diff-back')
    expect(q('git-window')?.dataset.tab).toBe('diff')
    await clickEl(qa('[data-test="git-apply-diff-row"]')[1])
    expect(callsOfWorktree(t.wt, 'loadFileDiff')).toEqual([
      [PROJECT, GROUP, 'r.ts', 'release'],
      [PROJECT, GROUP, 'x.ts', 'release'],
    ])
    expect(w.emitted('open-diff')).toBeUndefined()
    // A target change closes the comparison diff: the new target's list is back.
    await openTab('merge')
    await choose('git-apply-target', 'v0.2')
    await openTab('diff')
    expect(q('git-center-diff')).toBeNull()
    expect(rows()).toEqual(['src/a.ts'])
    expect(w.emitted('git-center-diff-refresh')).toBeUndefined()
  })

  it('`Diff` pages by 16 with `Previous` / `Next`; another tab and back keeps the page without reading again', async () => {
    const paths = Array.from({ length: 23 }, (_, i) => [`f${String(i).padStart(2, '0')}.ts`, 'M'] as [string, string])
    const t = setup({ targetChanges: { 'v0.2': list('v0.2', paths) } })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('diff')
    expect(qa('[data-test="git-apply-diff-row"]')).toHaveLength(16)
    expect(text('git-apply-diff-range')).toBe('1–16 / 23')
    expect([disabled('git-apply-diff-prev'), disabled('git-apply-diff-next')]).toEqual([true, false])
    expect(q('git-apply-diff-more')).toBeNull()
    await click('git-apply-diff-next')
    expect(rows()).toEqual(paths.slice(16).map(([p]) => p))
    expect(text('git-apply-diff-range')).toBe('17–23 / 23')
    expect([disabled('git-apply-diff-prev'), disabled('git-apply-diff-next')]).toEqual([false, true])
    await openTab('status')
    expect(panel('status')!.style.display).toBe('')
    expect(panel('diff')!.style.display).toBe('none')
    await openTab('diff')
    expect(qa('[data-test="git-apply-diff-row"]')).toHaveLength(7)
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
  })

  it('`Status`: the numbers and rows from the values already read; a voided judgment never shows the old ones', async () => {
    const t = setup({ merge: manualMergeView({ aheadOfTarget: 2 }) })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('status')
    expect([text('git-status-changed'), text('git-status-staged'), text('git-status-ahead')]).toEqual(['1', '0', '2'])
    expect(text('git-status-worktree')).toBe('flowgate_v02_0008')
    expect(text('git-status-base')).toBe('v0.2')
    expect(text('git-status-target')).toBe('v0.2 (기본)')
    expect(text('git-status-state')).toBe('2개 커밋 미반영')
    // Nothing beyond the listed items.
    expect(qa('[data-test="git-status"] .gw-status-metric')).toHaveLength(3)
    expect(qa('[data-test="git-status"] .gw-status-row')).toHaveLength(4)
    const held = deferred<ManualMergeView>()
    t.wt.once('loadManualMerge', () => held.promise)
    await openTab('merge')
    await choose('git-apply-target', 'release')
    await openTab('status')
    expect(text('git-status-ahead')).toBe('—')
    expect(text('git-status-target')).toBe('release')
    expect(text('git-status-state')).toBe('확인 중')
    held.resolve(manualMergeView({ aheadOfTarget: 5 }))
    await settle()
    expect(text('git-status-ahead')).toBe('5')
  })

  it('`Status`: a failed judgment read says so', async () => {
    const t = setup({}, undefined, {
      loadManualMerge: async () => {
        throw gitError(500, 'git_error')
      },
    })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('status')
    expect(text('git-status-ahead')).toBe('—')
    expect(text('git-status-failed')).toBe('머지 판정을 읽지 못했습니다.')
  })
})
