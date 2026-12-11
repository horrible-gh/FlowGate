import { describe, expect, it } from 'vitest'
import type { ProjectGitStatus } from '@/features/project'
import type { ManualMergeView } from '@/features/git/types'
import { choose, click, confirmDialog, countOf, dialogMessage, GROUP, q, qa, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitError, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, noDetails, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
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

// The `Base apply` tab of the Git modeless in the real panel over in-memory sources: the first look and
// its controls, the target choice and its "Checking" state, `Merge` / `Merge + Push` with their dialogs, the
// approval never a reason, the merge results (conflict, push_rejected, already recorded), a merge button
// turned on again after a revert, and a Flow switch.

function setup(init: Partial<WorktreeFakeState> = {}, gitInit?: ProjectGitStatus): WorktreeSetup {
  const wt = createWorktreeSourceFake(init)
  const fake = createGitSourceFake(gitInit ? { status: gitInit } : {}, { worktree: wt.source })
  return { wt, fake }
}

const FLOW_B = { groupId: 'p.m.0002', name: 'B' }

const disabled = (sel: string) => q<HTMLButtonElement>(sel)?.disabled
const pushSwitch = () => q<HTMLInputElement>('git-apply-push-after')!
const dialogOpen = () => qa('.ui-confirm-message').length > 0
const windowTab = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-tab"][data-tab="${tab}"]`)
const panel = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-panel"][data-tab="${tab}"]`)
const openTab = (tab: string) => clickEl(windowTab(tab))

/** A check of the switch: sets the native checkbox and fires `change`, the way the switch does. */
async function check(sel: string, value: boolean) {
  const el = q<HTMLInputElement>(sel)
  if (!el) throw new Error(`missing ${sel}`)
  el.checked = value
  el.dispatchEvent(new Event('change'))
  await settle()
}

/** Mounts the panel and opens the Git modeless on its `Base apply` tab. */
async function openApply(t: WorktreeSetup, props: Record<string, unknown> = {}) {
  const wrapper = await mountWorktree(t, props, { window: false })
  await openGitWindowTab('merge')
  return wrapper
}

describe('Base Apply — first look and controls', () => {
  it('the `Base Apply` tab shows its body at once; its count is the E8 count of the chosen target', async () => {
    const t = setup({ merge: manualMergeView({ aheadOfTarget: 3 }) })
    await mountWorktree(t, {}, { window: false })
    // Not in the Git tab itself: the `Base apply` entry opens the modeless on its tab.
    expect(q('git-apply')).toBeNull()
    expect(text('git-worktree-summary-changed')).toBe('1')
    await openGitWindowTab('merge')
    const apply = q('git-apply')!
    expect(panel('merge')!.contains(apply)).toBe(true)
    expect(panel('files')!.contains(q('git-commit-bar'))).toBe(true)
    // no fold toggle and no header word any more.
    expect(q('git-apply-toggle')).toBeNull()
    expect(q('git-apply-status')).toBeNull()
    expect(text('git-apply-ahead')).toBe('3')
    // The window opens from the footer `Diff` entry, which reads the list once; `Base apply` adds none.
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
  })

  it('opened: target (E8-admitted targets, default marked), Fetch, Push after merge, Merge — no approval / commit button', async () => {
    const t = setup({
      merge: manualMergeView({
        targets: [
          { name: 'v0.2', kind: 'base', eligible: true, blockedReason: null, isWorkBase: true },
          { name: 'release', kind: 'local', eligible: true, blockedReason: null, isWorkBase: false },
          { name: 'ext', kind: 'local', eligible: false, blockedReason: 'remote_only', isWorkBase: false },
        ],
      }),
    })
    await openApply(t)
    const options = qa('[data-test="git-apply-target"] option').map((o) => [(o as HTMLOptionElement).value, o.textContent?.trim(), (o as HTMLOptionElement).disabled])
    // a target E8 does not admit (here remote-only) is not listed.
    expect(options).toEqual([
      ['v0.2', 'v0.2 (기본)', false],
      ['release', 'release', false],
    ])
    expect((q('git-apply-target') as HTMLSelectElement).value).toBe('v0.2')
    expect(q('git-apply-fetch')?.getAttribute('title')).toBe('원격 정보 갱신(Fetch) — 작업 파일과 로컬 브랜치는 바뀌지 않습니다')
    expect(pushSwitch().checked).toBe(false)
    // `Diff` / `Status` are the modeless tabs now, not links of the Base apply body.
    expect(q('git-apply-diff')).toBeNull()
    expect(q('git-apply-state')).toBeNull()
    expect(text('git-apply-merge')).toBe('머지')
    expect(disabled('git-apply-merge')).toBe(false)
    const body = q('git-apply')!.textContent ?? ''
    expect(body).not.toMatch(/승인|커밋 ·|Commit/)
    expect(q('git-apply')!.querySelector('[data-test="git-commit"]')).toBeNull()
  })
})

describe('Base Apply — target choice', () => {
  it('A→B: summary count is void and the header says "Checking", merge off with a progress mark; a late A answer changes nothing', async () => {
    const t = setup()
    await openApply(t)
    expect(text('git-worktree-summary-merge')).toBe('1')
    // The refresh and the target change each read the judgment once; both answers are held.
    const held = [deferred<ManualMergeView>(), deferred<ManualMergeView>()]
    t.wt.once('loadManualMerge', () => held[0].promise)
    t.wt.once('loadManualMerge', () => held[1].promise)
    await click('git-refresh')
    await choose('git-apply-target', 'release')
    expect(text('git-worktree-summary-merge')).toBe('—')
    expect(text('git-worktree-summary')).not.toContain('Base 미반영')
    expect(text('git-apply-ahead')).toBe('—')
    expect(disabled('git-apply-merge')).toBe(true)
    expect(q('git-apply-checking')).not.toBeNull()
    expect(q('git-apply-reason')).toBeNull()
    held[0].resolve(manualMergeView({ aheadOfTarget: 9 }))
    await settle()
    expect(text('git-worktree-summary-merge')).toBe('—')
    held[1].resolve(manualMergeView({ aheadOfTarget: 4 }))
    await settle()
    expect(text('git-worktree-summary-merge')).toBe('4')
    expect(text('git-worktree-summary')).not.toContain('release')
    expect(text('git-apply-ahead')).toBe('4')
    expect(disabled('git-apply-merge')).toBe(false)
    // The E8 preview warnings are for a non-default target only.
    expect(qa('[data-test="git-apply-warning"]')).toHaveLength(0)
  })

  it('a non-default target shows its preview warnings; the default never does', async () => {
    const t = setup()
    await openApply(t)
    t.wt.db.merge = manualMergeView({
      preview: {
        targetBranch: 'release',
        workBaseRef: 'v0.2',
        projectBaseBranch: 'v0.2',
        isWorkBase: false,
        isProjectBase: false,
        incomingWorkBaseCommits: null,
        warnings: ['target_differs_from_work_base', 'unmerge_unsupported_for_non_base_target'],
        error: null,
      },
    })
    await choose('git-apply-target', 'release')
    expect(qa('[data-test="git-apply-warning"]').map((e) => e.textContent?.trim())).toEqual([
      '⚠ 작업 기준과 다른 대상입니다.',
    ])
    // the unmerge-unsupported warning is not shown on any screen.
    expect(qa('[data-test="git-apply"]')[0].textContent).not.toContain('되돌리기를 지원하지 않습니다')
  })

  it('a merge dialog opened for A closes when the target changes and sends nothing', async () => {
    const t = setup()
    await openApply(t)
    await click('git-apply-merge')
    expect(dialogOpen()).toBe(true)
    await choose('git-apply-target', 'release')
    expect(dialogOpen()).toBe(false)
    expect(countWorktree(t.wt, 'manualMerge')).toBe(0)
  })

  it('a dialog whose judgment was read again meanwhile sends nothing and says so', async () => {
    const t = setup()
    await openApply(t)
    await click('git-apply-merge')
    await click('git-refresh')
    expect(dialogOpen()).toBe(true)
    await confirmDialog()
    expect(countWorktree(t.wt, 'manualMerge')).toBe(0)
    expect(text('git-apply-notice')).toContain('판정이 바뀌었습니다. 다시 확인하세요.')
  })
})

describe('Base Apply — Merge / Merge + Push', () => {
  it('unchecked: Merge → dialog with the E8 count and target → E9 push=false', async () => {
    const t = setup({ merge: manualMergeView({ aheadOfTarget: 2 }) })
    await openApply(t)
    await click('git-apply-merge')
    expect(dialogMessage()).toBe('2개 커밋을 v0.2에 머지합니다. 미커밋 파일은 포함되지 않습니다.')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'manualMerge')).toContainEqual([GROUP, 'v0.2', false])
    expect(text('git-apply-notice')).toContain('v0.2에 머지했습니다.')
  })

  it('checked: the label is Merge + Push and the dialog / request push; a recovery says no new merge', async () => {
    const t = setup({ merge: manualMergeView({ aheadOfTarget: 0, recovery: true }) })
    await openApply(t)
    await check('git-apply-push-after', true)
    expect(text('git-apply-merge')).toBe('머지 + Push')
    await click('git-apply-merge')
    expect(dialogMessage()).toBe('앞서 v0.2에 머지된 결과를 원격에 올리고 기록합니다. 새 머지는 만들지 않습니다.')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'manualMerge')).toContainEqual([GROUP, 'v0.2', true])
  })

  it('pending review / final approval bound / open gate: merge on, no "Awaiting approval" anywhere', async () => {
    const t = setup(
      {
        merge: manualMergeView({
          approval: { acDocId: 'p.m.0001.0009-AC', status: 'pending_review', finalApprovalBound: true },
          graph: { runPresent: true, blocker: null, gateOpen: true },
        }),
      },
      gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, finalApprovalBound: true })] }),
    )
    await openApply(t)
    expect(disabled('git-apply-merge')).toBe(false)
    expect(q('git-apply-reason')).toBeNull()
    await openTab('status')
    expect(text('git-status-state')).toBe('1개 커밋 미반영')
    expect(document.body.textContent).not.toContain('승인 대기')
  })

  it('an E8 block shows its one reason under the button (uncommitted with protected files)', async () => {
    const t = setup({
      merge: manualMergeView({
        canMerge: false,
        blocked: [{ code: 'uncommitted_changes', reason: null, details: noDetails({ count: 4, protectedUncommitted: 2 }) }],
        uncommitted: { blocking: 4, counts: { unstaged: 2, hidden: 2, excluded_new_untracked: 3 }, protectedUncommitted: 2, reason: null },
      }),
    })
    await openApply(t)
    expect(disabled('git-apply-merge')).toBe(true)
    expect(text('git-apply-reason')).toBe(
      '미커밋 변경 4개 — 먼저 커밋하거나 되돌리세요 · Git 탭에서 처리할 수 없는 보호 파일 2개 — 작업자 또는 관리자에게 정리를 요청하세요',
    )
    // no "uncommitted … stay" guidance line.
    expect(q('git-apply-artifacts')).toBeNull()
    expect(q('git-apply')!.textContent).not.toContain('도구 잔재')
  })
})

describe('Base Apply — merge results', () => {
  it('conflict: git/status is read and the conflict card appears above; the area says so and stays', async () => {
    const t = setup()
    await openApply(t)
    t.fake.db.status = gitStatus({ pending: [pendingRow({ status: 'conflict', mergeId: 7 })] })
    t.wt.once('manualMerge', async () => ({
      status: 'conflict',
      groupStatus: 'conflict',
      worktreeKept: true,
      action: 'merge_only',
      targetBranch: 'v0.2',
      mergeCommit: null,
      mergeCommitSha: null,
      pushed: false,
      recovered: false,
      mergeId: 7,
      conflictFileCount: 2,
      excludedArtifactCount: 0,
      jobId: 'job-9',
    }))
    await click('git-apply-merge')
    await confirmDialog()
    expect(q('git-conflict-card')).not.toBeNull()
    expect(text('git-apply-notice')).toContain('충돌 — 위 카드에서 해결하세요.')
    expect(q('git-worktree')).not.toBeNull()
    expect(q('git-apply')).not.toBeNull()
  })

  it('push_rejected (new merge): no "Reverted", re-reads, then "This merge did not remain"; no push failure card', async () => {
    const t = setup({ merge: manualMergeView({ aheadOfTarget: 1 }) })
    await openApply(t)
    await check('git-apply-push-after', true)
    t.wt.once('manualMerge', async () => {
      throw gitError(500, 'push_rejected')
    })
    const before = { git: countOf(t.fake, 'loadStatus'), worktree: countWorktree(t.wt, 'loadStatus') }
    await click('git-apply-merge')
    await confirmDialog()
    expect(text('git-apply-notice')).toContain('원격 갱신 거절')
    expect(text('git-apply-reject-hint')).toBe('이번 머지는 v0.2에 남아 있지 않습니다. 원격 상태를 확인(Fetch)한 뒤 다시 시도하세요.')
    expect(document.body.textContent).not.toContain('되돌려졌')
    expect(countOf(t.fake, 'loadStatus')).toBe(before.git + 1)
    expect(countWorktree(t.wt, 'loadStatus')).toBe(before.worktree + 1)
    expect(q('git-push-card')).toBeNull()
    expect(countWorktree(t.wt, 'manualMerge')).toBe(1)
  })

  it('push_rejected (unpushed merge recovery): the hint offers the same merge again; one press = one merge request', async () => {
    const t = setup({ merge: manualMergeView({ aheadOfTarget: 0, recovery: true }) })
    await openApply(t)
    await check('git-apply-push-after', true)
    t.wt.once('manualMerge', async () => {
      throw gitError(500, 'push_rejected')
    })
    t.wt.db.status = worktreeStatus({ gitState: { status: 'waiting', rootWfDone: false, finalApprovalBound: false } })
    t.wt.db.results = mergeResults({ groupStatus: 'waiting' })
    await click('git-apply-merge')
    await confirmDialog()
    expect(text('git-apply-reject-hint')).toBe(
      '로컬 v0.2에 원격에 올리지 못한 머지가 남아 있습니다. 머지 + Push로 같은 머지를 다시 올릴 수 있습니다(새 머지를 만들지 않음).',
    )
    expect(disabled('git-apply-merge')).toBe(false)
    await click('git-apply-merge')
    expect(dialogMessage()).toContain('새 머지는 만들지 않습니다')
    await confirmDialog()
    expect(countWorktree(t.wt, 'manualMerge')).toBe(2)
    expect(callsOfWorktree(t.wt, 'manualMerge').at(-1)).toEqual([GROUP, 'v0.2', true])
    expect(q('git-push-card')).toBeNull()
  })

  it('already_recorded points at the follow-up Push row (highlighted)', async () => {
    const t = setup({ results: mergeResults({ results: [mergeResultRow({ mergeId: 11 })] }) })
    await openApply(t)
    t.wt.once('manualMerge', async () => {
      throw Object.assign(gitError(409, 'nothing_to_merge'), {
        response: { status: 409, data: { ok: false, error: { code: 'nothing_to_merge', message: 'x', details: { reason: 'already_recorded', merge_id: 11 } } } },
      })
    })
    await click('git-apply-merge')
    await confirmDialog()
    expect(text('git-apply-notice')).toContain('이미 머지된 결과입니다 — 아래 Push로 반영하세요.')
    expect(q('git-result-push')?.dataset.highlight).toBe('true')
  })
})

describe('Base Apply — the merge button after a revert', () => {
  it('reverting the last uncommitted file turns Merge on without a refresh', async () => {
    const t = setup({
      merge: manualMergeView({
        canMerge: false,
        aheadOfTarget: 2,
        blocked: [{ code: 'uncommitted_changes', reason: null, details: noDetails({ count: 1 }) }],
        uncommitted: { blocking: 1, counts: { unstaged: 1 }, protectedUncommitted: 0, reason: null },
      }),
    })
    await openApply(t)
    expect(disabled('git-apply-merge')).toBe(true)
    expect(text('git-apply-reason')).toBe('미커밋 변경 1개 — 먼저 커밋하거나 되돌리세요')
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 2 })
    await openTab('files')
    const revert = document.body.querySelector<HTMLElement>('[data-test="git-row"][data-path="src/a.ts"] [data-test="git-row-revert"]')
    await clickEl(revert)
    await confirmDialog()
    await openTab('merge')
    expect(disabled('git-apply-merge')).toBe(false)
    expect(q('git-apply-reason')).toBeNull()
    expect(text('git-apply-ahead')).toBe('2')
  })
})

describe('Base Apply — a Flow switch', () => {
  it('turns Push after merge OFF and closes a merge dialog and the Git modeless', async () => {
    const t = setup()
    const w = await openApply(t)
    await check('git-apply-push-after', true)
    await click('git-apply-merge')
    expect(dialogOpen()).toBe(true)
    await w.setProps({ flow: FLOW_B })
    await settle()
    expect(dialogOpen()).toBe(false)
    // another Flow is another worktree — the Git modeless closes too.
    expect(q('git-window')).toBeNull()
    await openGitWindowTab('merge')
    expect(pushSwitch().checked).toBe(false)
    expect(text('git-apply-merge')).toBe('머지')
    expect(countWorktree(t.wt, 'manualMerge')).toBe(0)
  })
})

describe('Base Apply — no branch input', () => {
  it('has no text input in the Base apply body', async () => {
    const t = setup()
    await openApply(t)
    // The merge target is never a typed branch: the body has no text input.
    expect(q('git-apply')!.querySelectorAll('input[type="text"], input:not([type])')).toHaveLength(0)
  })
})
