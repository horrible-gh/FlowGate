// flowgate.v02test.0179 F179-5 — a stopped run beside the card of another conflict session folds to one line
// (mockup mirageglass 6rl1qxsd, 표 3): ▸ shows the box exactly as before, ▾ folds it again, ✕ is the box's [×].
// Only the session id decides: the run's own conflict (same mergeId, whatever the error) and a run with no open conflict
// stay as they are; a run stopped on merge_conflict beside another session folds too.
import { afterEach, describe, it, expect } from 'vitest'
import { flushPromises, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { conflictSession, createGitSourceFake, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { GROUP, mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { exposed } from '@testkit/mount/exposed'
// mountPanel mounts through mountApp; setup/browserState unmounts the panel after each test.
let w: VueWrapper | null = null
afterEach(() => { w = null; i18n.global.locale.value = 'ko' })

// The 12/11 case of the mockup: a push the protected branch refused, while a 받아오기 conflict (merge 7) is open.
function rejected(overrides: Partial<GitExecution> = {}): GitExecution {
  return { ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: ['commit', 'update', 'merge'], cursor: 3, status: 'stopped',
    error: 'push_rejected', pushReject: { kind: 'protected_branch', lines: ['remote: protected branch'] }, ...overrides }
}
// A run that stopped on its merge conflict (no push rejection).
function conflicted(mergeId: number | null): GitExecution {
  return rejected({ cursor: 2, completed: ['commit', 'update'], error: 'merge_conflict', pushReject: null, mergeId })
}

async function setup(execution: GitExecution, conflictRow: boolean) {
  const wt = createWorktreeSourceFake({
    status: worktreeStatus({ files: [] }),
    merge: manualMergeView({ aheadOfTarget: 0 }),
    results: mergeResults({ results: [mergeResultRow()] }),
  }, { loadExecution: async () => execution, startExecution: async () => execution })
  const fake = createGitSourceFake({ status: gitStatus({ pending: conflictRow ? [pendingRow()] : [] }), conflicts: conflictSession() }, { worktree: wt.source })
  w = await mountPanel(fake, { readOnly: false })
  await flushPromises()
  return fake
}
const box = () => w!.find('[data-test=git-quick-actions]')
const has = (test: string) => box().find(`[data-test=${test}]`).exists()
const refresh = async () => { await exposed<{ refresh(): Promise<void> }>(w!).refresh(); await flushPromises() }
const focused = () => document.activeElement as HTMLElement | null

describe('the stopped run box folds beside another conflict session', () => {
  it('folds to one line 「▸ {resultTitle} · {resultText} ✕」 without a date, and keeps the conflict card', async () => {
    await setup(rejected(), true)
    expect(box().find('[data-test=git-conflict-card]').exists()).toBe(true)
    const line = box().find('[data-test=git-execution-folded]')
    expect(line.exists()).toBe(true)
    const text = line.find('[data-test=git-folded-reason]').text()
    expect(text).toContain('푸시에서 멈춤 · ')
    expect(text).not.toMatch(/\d+\/\d+/)
    expect(line.find('[data-test=git-execution-fold]').attributes('aria-expanded')).toBe('false')
    expect(line.find('[data-test=git-execution-fold]').attributes('aria-label')).toBe('지난 실행 펼치기')
    expect(line.find('[data-test=git-cancel]').attributes('aria-label')).toBe('중단')
    for (const gone of ['git-execution-steps', 'git-execution-result', 'git-reject-same', 'git-reject-lines', 'git-retry']) expect(has(gone)).toBe(false)
    expect(w!.findAll('[data-test=git-conflict-card]')).toHaveLength(1)
  })
  it('▸ shows the box as before with the same reason line; ▾ folds it again', async () => {
    await setup(rejected(), true)
    const folded = box().find('[data-test=git-folded-reason]').text()
    await box().find('[data-test=git-execution-fold]').trigger('click')
    expect(has('git-execution-folded')).toBe(false)
    for (const shown of ['git-execution-steps', 'git-execution-result', 'git-reject-same', 'git-reject-lines', 'git-retry', 'git-cancel']) expect(has(shown)).toBe(true)
    expect(box().find('[data-test=git-stop-reason]').text()).toBe(folded)
    expect(box().findAll('[data-test=git-cancel]')).toHaveLength(1)
    const fold = box().find('[data-test=git-execution-steps] [data-test=git-execution-fold]')
    expect(fold.attributes('aria-expanded')).toBe('true')
    expect(fold.attributes('aria-label')).toBe('지난 실행 접기')
    await fold.trigger('click')
    expect(has('git-execution-folded')).toBe(true)
    expect(has('git-execution-steps')).toBe(false)
  })
  it('the toggle keeps the focus both ways, so the same key folds and shows the run again', async () => {
    await setup(rejected(), true)
    const show = box().find('[data-test=git-execution-folded] [data-test=git-execution-fold]')
    ;(show.element as HTMLElement).focus()
    expect(focused()).toBe(show.element)
    // A key on a focused button is its click.
    await show.trigger('click')
    await flushPromises()
    expect(has('git-execution-folded')).toBe(false)
    expect(focused()?.getAttribute('data-test')).toBe('git-execution-fold')
    expect(focused()?.getAttribute('aria-expanded')).toBe('true')
    expect(focused()).toBe(box().find('[data-test=git-execution-steps] [data-test=git-execution-fold]').element)
    await box().find('[data-test=git-execution-steps] [data-test=git-execution-fold]').trigger('click')
    await flushPromises()
    expect(has('git-execution-folded')).toBe(true)
    expect(focused()?.getAttribute('aria-expanded')).toBe('false')
    expect(focused()).toBe(box().find('[data-test=git-execution-folded] [data-test=git-execution-fold]').element)
    await box().find('[data-test=git-execution-folded] [data-test=git-execution-fold]').trigger('click')
    await flushPromises()
    expect(has('git-execution-folded')).toBe(false)
    expect(focused()?.getAttribute('aria-expanded')).toBe('true')
  })
  it('a shown run stays shown while the same session is read again, and folds again when another session replaces it in one refresh', async () => {
    const fake = await setup(rejected({ mergeId: 6 }), true)
    await box().find('[data-test=git-execution-fold]').trigger('click')
    expect(has('git-execution-folded')).toBe(false)
    await refresh()
    expect(has('git-execution-folded')).toBe(false)
    expect(has('git-execution-steps')).toBe(true)
    // merge 7 closes and merge 8 opens between two reads: the open conflict goes 7 → 8 with no empty read between.
    fake.db.status = gitStatus({ pending: [pendingRow({ mergeId: 8 })] })
    fake.db.conflicts = { ...conflictSession(), mergeId: 8 }
    await refresh()
    expect(fake.calls.filter((call) => call.method === 'fetchConflicts').at(-1)?.args).toEqual([GROUP, 8])
    expect(has('git-execution-folded')).toBe(true)
    expect(has('git-execution-steps')).toBe(false)
    expect(box().find('[data-test=git-conflict-card]').exists()).toBe(true)
  })
  it('✕ on the folded line clears the run like the box [×]', async () => {
    await setup(rejected(), true)
    await box().find('[data-test=git-execution-folded] [data-test=git-cancel]').trigger('click')
    expect(has('git-execution-folded')).toBe(false)
    expect(has('git-execution-result')).toBe(false)
    expect(has('git-lock-reason')).toBe(true)
  })
  it('the run\'s own conflict (same mergeId) keeps the box as it is, with no fold toggle', async () => {
    await setup(rejected({ mergeId: 7 }), true)
    expect(has('git-execution-steps')).toBe(true)
    expect(has('git-execution-result')).toBe(true)
    expect(has('git-execution-folded')).toBe(false)
    expect(has('git-execution-fold')).toBe(false)
  })
  it('a run stopped on merge_conflict of the same session (mergeId 7) keeps the box as it is', async () => {
    await setup(conflicted(7), true)
    expect(has('git-execution-result')).toBe(true)
    expect(has('git-execution-folded')).toBe(false)
    expect(has('git-execution-fold')).toBe(false)
  })
  it('a run stopped on merge_conflict of another session folds beside the open one (run 8, open 7)', async () => {
    await setup(conflicted(8), true)
    expect(has('git-execution-folded')).toBe(true)
    expect(has('git-execution-result')).toBe(false)
    expect(box().find('[data-test=git-folded-reason]').text()).toContain(' · ')
    expect(box().find('[data-test=git-conflict-card]').exists()).toBe(true)
  })
  it('with no open conflict the stopped box stays as it is', async () => {
    await setup(rejected(), false)
    expect(has('git-execution-steps')).toBe(true)
    expect(has('git-execution-result')).toBe(true)
    expect(has('git-execution-folded')).toBe(false)
    expect(has('git-execution-fold')).toBe(false)
  })
  it('names the toggle in en and ja', async () => {
    await setup(rejected(), true)
    i18n.global.locale.value = 'en'
    await flushPromises()
    expect(box().find('[data-test=git-execution-fold]').attributes('aria-label')).toBe('Show the last run')
    i18n.global.locale.value = 'ja'
    await flushPromises()
    expect(box().find('[data-test=git-execution-fold]').attributes('aria-label')).toBe('前回の実行を表示')
  })
})
