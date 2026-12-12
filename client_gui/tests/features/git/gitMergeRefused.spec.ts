import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { createGitSession } from '@/features/git/gitSession'
import { reasonMessage, worktreeReason, worktreeReasons, type WorktreeReasonInput } from '@/features/git/worktreeReasons'
import { apiFake } from '@testkit/network/apiFake'
import { GIT_PROJECT_ID, createGitSourceFake, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { confirmDialog, mountPanel, q } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResults, worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { grantProject, PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git panel follows TWO server answers: `project.git.write` (work-branch commit, work-base changes, update, fetch)
// and `project.git.merge` (merging into a base branch, Push, conflict handling, merge review). A developer has write but
// not merge, a reviewer has merge but not write. Each control goes off only on the answer of its own permission, and the
// merge ones say why with the server's own sentence.

registerAppMessages(i18n)

let capabilityAnswer: ReturnType<typeof wireBlock> | null
beforeEach(() => {
  // Requests the panel makes on its own never answer, as in the old setup.
  apiFake.on('GET /api/v1/*', apiFake.hold().reply)
  i18n.global.locale.value = 'ko'
  resetCapabilities()
  capabilityAnswer = null
})

const WRITE_NO = { 'project.git.write': { reason: 'role_limit', minimum_role: 'role_developer' } }
const MERGE_NO = { 'project.git.merge': { reason: 'role_limit', minimum_role: 'role_reviewer' } }
type Refusal = Record<string, { reason: string; minimum_role?: string }>
const ROLES: Record<string, { role: string; refused: Refusal }> = {
  viewer: { role: 'role_viewer', refused: { ...WRITE_NO, ...MERGE_NO } },
  developer: { role: 'role_developer', refused: MERGE_NO },
  reviewer: { role: 'role_reviewer', refused: WRITE_NO },
  admin: { role: 'role_admin', refused: {} },
}
const grant = (name: keyof typeof ROLES) => {
  const { role, refused } = ROLES[name]!
  grantProject(GIT_PROJECT_ID, role, refused)
  capabilityAnswer = wireBlock(PROJECT_ACTIONS, role, refused)
}

const off = (id: string): boolean => {
  const button = q<HTMLButtonElement>(id)
  expect(button, id).not.toBeNull()
  return button!.disabled
}

async function mountCards(pending: ReturnType<typeof pendingRow>[], props: Record<string, unknown> = {}) {
  const git = createGitSourceFake({
    status: gitStatus({ pending, baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false } }),
  })
  const wrapper = await mountPanel(git, props, capabilityAnswer)
  return { wrapper, git }
}

describe('review card (merge scope) and base dirty card (write scope)', () => {
  const MERGE_CONTROLS = ['git-review-approve', 'git-review-reject', 'git-review-abort']
  const WRITE_CONTROLS = ['git-dirty-commit', 'git-dirty-revert']

  it.each([
    ['viewer', true, true],
    ['developer', true, false],
    ['reviewer', false, true],
    ['admin', false, false],
  ] as const)('%s: merge controls off=%s, write controls off=%s', async (name, mergeOff, writeOff) => {
    grant(name)
    await mountCards([pendingRow({ reviewState: 'resolved_pending_review' })])
    for (const id of MERGE_CONTROLS) expect(off(id), `${name} ${id}`).toBe(mergeOff)
    for (const id of WRITE_CONTROLS) expect(off(id), `${name} ${id}`).toBe(writeOff)
  })

  it('a reviewer (merge only) can still approve: the server gets the approval', async () => {
    grant('reviewer')
    const { git } = await mountCards([pendingRow({ reviewState: 'resolved_pending_review' })])
    q<HTMLButtonElement>('git-review-approve')!.click()
    await settle(2)
    await confirmDialog(2)
    expect(git.calls.filter((call) => call.method === 'approveReview')).toHaveLength(1)
  })

  it('a developer (write, no merge) never sends an approval or an abort', async () => {
    grant('developer')
    const { git } = await mountCards([pendingRow({ reviewState: 'resolved_pending_review' })])
    q<HTMLButtonElement>('git-review-approve')!.click()
    q<HTMLButtonElement>('git-review-abort')!.click()
    await settle(2)
    expect(git.calls.filter((call) => call.method === 'approveReview')).toHaveLength(0)
    expect(git.calls.filter((call) => call.method === 'abortMerge')).toHaveLength(0)
  })

  it('a read-only Flow still turns both scopes off', async () => {
    grant('admin')
    await mountCards([pendingRow({ reviewState: 'resolved_pending_review' })], { readOnly: true })
    for (const id of [...MERGE_CONTROLS, ...WRITE_CONTROLS]) expect(off(id), id).toBe(true)
  })

  it('no answer yet: nothing is turned off', async () => {
    await mountCards([pendingRow({ reviewState: 'resolved_pending_review' })])
    for (const id of [...MERGE_CONTROLS, ...WRITE_CONTROLS]) expect(off(id), id).toBe(false)
  })
})

describe('conflict card (merge scope)', () => {
  const CONTROLS = ['git-conflict-ai', 'git-conflict-manual', 'git-conflict-abort']

  it.each([
    ['viewer', true],
    ['developer', true],
    ['reviewer', false],
    ['admin', false],
  ] as const)('%s: conflict controls off=%s', async (name, isOff) => {
    grant(name)
    await mountCards([pendingRow()])
    for (const id of CONTROLS) expect(off(id), `${name} ${id}`).toBe(isOff)
  })

  it("a developer is told why with the server's sentence (reviewer or above needed)", async () => {
    grant('developer')
    await mountCards([pendingRow()])
    const reason = q('git-conflict-blocked')?.textContent ?? ''
    expect(reason).toContain('개발자')
    expect(reason).toContain('리뷰어')
    expect(reason).not.toContain('읽기 전용')
  })

  it('a reviewer sees no conflict reason', async () => {
    grant('reviewer')
    await mountCards([pendingRow()])
    expect(q('git-conflict-blocked')).toBeNull()
  })
})

describe('worktree quick actions: commit and update under write, merge and Push under merge', () => {
  async function mountQuick(readOnly = false) {
    const wt = createWorktreeSourceFake({
      status: worktreeStatus({ files: [worktreeFile('src/a.ts')] }),
      merge: manualMergeView({ aheadOfTarget: 1 }),
      results: mergeResults(),
    })
    const git = createGitSourceFake({}, { worktree: wt.source })
    return mountPanel(git, { readOnly }, capabilityAnswer)
  }

  it('viewer: commit and merge are off', async () => {
    grant('viewer')
    await mountQuick()
    expect(off('git-open-commit')).toBe(true)
    expect(off('git-open-merge')).toBe(true)
  })

  it("developer: commit stays on, merge is off with the server's sentence", async () => {
    grant('developer')
    await mountQuick()
    expect(off('git-open-commit')).toBe(false)
    expect(off('git-open-merge')).toBe(true)
    expect(off('git-open-push')).toBe(true)
    const why = q('git-merge-refused')?.textContent ?? ''
    expect(why).toContain('리뷰어')
  })

  it('reviewer: merge is not switched off by the missing write permission; commit is', async () => {
    grant('reviewer')
    await mountQuick()
    expect(off('git-open-commit')).toBe(true)
    expect(q('git-merge-refused')).toBeNull()
  })

  it('admin: nothing is refused by a permission', async () => {
    grant('admin')
    await mountQuick()
    expect(off('git-open-commit')).toBe(false)
    expect(q('git-merge-refused')).toBeNull()
  })

  it('the run button: a commit-scope run needs write only; merge and push scopes need merge too', async () => {
    grant('developer')
    await mountQuick()
    const scopes = [...document.body.querySelectorAll<HTMLButtonElement>('[data-test="git-scopes"] button')]
    scopes[0]!.click() // commit scope
    await settle(2)
    expect(off('git-execute')).toBe(false)
    scopes[1]!.click() // merge scope
    await settle(2)
    expect(off('git-execute')).toBe(true)
  })
})

describe('session scopes', () => {
  it('setReadOnly with one argument sets both scopes; two arguments set them apart', () => {
    const session = createGitSession({ source: createGitSourceFake().source })
    session.setReadOnly(true)
    expect([session.state.readOnly, session.state.mergeReadOnly]).toEqual([true, true])
    expect([session.canAct.value, session.canMerge.value]).toEqual([false, false])
    session.setReadOnly(false, true, '합치기 못 함')
    expect([session.canAct.value, session.canMerge.value]).toEqual([true, false])
    expect(session.state.mergeReason).toBe('합치기 못 함')
    session.setReadOnly(true, false)
    expect([session.canAct.value, session.canMerge.value]).toEqual([false, true])
    expect(session.state.mergeReason).toBeNull()
  })
})

describe('worktreeReasons: each button under its own permission', () => {
  const input = (overrides: Partial<WorktreeReasonInput> = {}): WorktreeReasonInput => ({
    readOnly: false,
    forbidden: false,
    busy: false,
    status: null,
    sessionCard: false,
    hiddenStaged: 0,
    stagedProtectedRows: 0,
    message: '',
    providerId: null,
    ...overrides,
  })

  it('write refused only: merge and push are not read-only and fall through to their own rules', () => {
    const reasons = worktreeReasons(input({ readOnly: true, mergeReadOnly: false }))
    expect(reasons.commit.code).toBe('read_only')
    expect(reasons.stage.code).toBe('read_only')
    expect(reasons.fetch.code).toBe('read_only')
    expect(reasons.merge.code).not.toBe('read_only')
    expect(reasons.merge.code).not.toBe('merge_read_only')
    expect(reasons.push.code).not.toBe('merge_read_only')
  })

  it('merge refused only: merge and push say so, the others are untouched by it', () => {
    const reasons = worktreeReasons(input({ readOnly: false, mergeReadOnly: true }))
    expect(reasons.merge).toMatchObject({ disabled: true, code: 'merge_read_only' })
    expect(reasons.push).toMatchObject({ disabled: true, code: 'merge_read_only' })
    expect(reasons.fetch.disabled).toBe(false)
    expect(reasons.commit.code).not.toBe('read_only')
  })

  it('both refused: plain read-only everywhere; without mergeReadOnly, readOnly decides both', () => {
    const both = worktreeReasons(input({ readOnly: true, mergeReadOnly: true }))
    expect(Object.values(both).every((r) => r.code === 'read_only')).toBe(true)
    expect(worktreeReason('merge', input({ readOnly: true })).code).toBe('read_only')
    expect(worktreeReason('push', input({ readOnly: true })).code).toBe('read_only')
  })

  it("merge_read_only has its own text, and the server's sentence wins when the reason carries one", () => {
    const plain = reasonMessage({ disabled: true, code: 'merge_read_only' })
    expect(plain?.key).toBe('gui.git.reason.merge_read_only')
    expect(plain?.text).toBeUndefined()
    expect(reasonMessage({ disabled: true, code: 'merge_read_only', text: '서버 문장' })?.text).toBe('서버 문장')
    for (const lang of ['ko', 'en', 'ja'] as const) {
      i18n.global.locale.value = lang
      expect(i18n.global.t('gui.git.reason.merge_read_only')).not.toBe('gui.git.reason.merge_read_only')
      expect(i18n.global.t('gui.git.conflict.blocked.merge_read_only')).not.toBe('gui.git.conflict.blocked.merge_read_only')
    }
  })
})
