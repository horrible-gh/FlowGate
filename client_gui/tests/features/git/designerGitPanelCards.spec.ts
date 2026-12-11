import checkMessages from '@/features/designer/inspector/features/checkSettings/messages'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { callsOf, click, confirmDialog, countOf, mountPanel, PROJECT, GROUP, q, qa, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { conflictSession, createGitSourceFake, gitReview, gitStatus, pendingRow, reportConflictSession, resolvingRun } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

for (const [locale, messages] of Object.entries(checkMessages)) i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { checkSettings: messages } } })

describe('DesignerGitPanel cards', () => {
  it('conflict card shows the count, three files, the more link and a danger badge', async () => {
    const w = await mountPanel(createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) }))
    // the title says where the apply stopped; the count splits open / resolved, counted from the server's record.
    expect(text('git-conflict-card')).toContain('main 반영 멈춤 · 충돌 해결 필요')
    expect(text('git-conflict-count')).toBe('해결 0 · 남음 5 (서버 기록 기준)')
    expect(qa('[data-test="git-conflict-card"] .gx-file')).toHaveLength(3)
    expect(text('git-conflict-more')).toBe('외 2개 보기')
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'danger', text: '!' }])
  })

  // a conflict file opens the direct resolver on it — no dead open-diff intent.
  it('a conflict file opens the direct resolver on that file', async () => {
    const w = await mountPanel(createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) }))
    qa('[data-test="git-conflict-card"] .gx-file')[1].click()
    await settle()
    expect(q('git-conflict-window')).not.toBeNull()
    expect(document.body.querySelector('.gx-resolver-file[aria-selected="true"]')?.getAttribute('data-path')).toBe('src/f1.ts')
    expect(w.emitted('open-diff')).toBeUndefined()
  })

  it('abort asks first and says the final approval ends with it when bound', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ finalApprovalBound: true })] }) })
    await mountPanel(fake)
    await click('git-conflict-abort')
    expect(document.body.textContent).toContain('진행 중인 최종 승인 시도가 함께 종료됩니다.')
    expect(countOf(fake, 'abortMerge')).toBe(0)
    await confirmDialog()
    expect(callsOf(fake, 'abortMerge')).toContainEqual([GROUP, 7])
  })

  it('a TR revert conflict shows the title and one line, with no buttons', async () => {
    await mountPanel(createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'open' })] }) }))
    expect(q('git-conflict-unsupported')).not.toBeNull()
    expect(qa('[data-test="git-conflict-card"] button')).toHaveLength(0)
  })

  it('a TR revert conflict with review_state null (the real status answer) has no buttons either', async () => {
    const w = await mountPanel(
      createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: null })] }), conflicts: reportConflictSession() }),
    )
    expect(q('git-conflict-unsupported')).not.toBeNull()
    expect(qa('[data-test="git-conflict-card"] button')).toHaveLength(0)
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'danger', text: '!' }])
  })

  it('AI card shows progress counted from the markers, with watch and stop', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), ai: resolvingRun, conflicts: conflictSession(100, 1) })
    const w = await mountPanel(fake)
    expect(text('git-ai-progress')).toBe('1 / 100')
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'progress', text: '…' }])
    await click('git-ai-stop')
    expect(callsOf(fake, 'cancelAiRun')).toContainEqual(['run-1'])
  })

  it('review card lists files from the frozen candidate, and a file opens its diff from the review source', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }) })
    const w = await mountPanel(fake)
    expect(text('git-review-card')).toContain('병합 승인 대기 · 2개 파일')
    expect(text('git-review-resolver')).toBe('해결: Claude Opus 5')
    qa('[data-test="git-review-card"] .gx-file')[1].click()
    expect(w.emitted('open-diff')?.[0]).toEqual([
      { projectId: PROJECT, groupId: GROUP, mergeId: 7, path: 'src/b.ts', status: 'A', origin: 'review', diffSource: 'review' },
    ])
  })

  it('review approve confirms with target and file count, then approves', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }) })
    await mountPanel(fake)
    await click('git-review-approve')
    expect(document.body.textContent).toContain('main에 2개 파일을 반영합니다.')
    await confirmDialog()
    expect(countOf(fake, 'approveReview')).toBe(1)
  })

  it('review buttons follow can_approve and can_reject, and reconciling turns all off with its line', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ reviewState: 'reconciling' })] }),
      review: gitReview({ reviewState: 'reconciling', reconciliationKind: 'push_remote_unknown', canApprove: false, canReject: false }),
    })
    await mountPanel(fake)
    expect((q('git-review-approve') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-review-reject') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-review-abort') as HTMLButtonElement).disabled).toBe(true)
    expect(text('git-review-state')).toBe('결과 확인 중 — 원격 반영 결과를 확인하지 못했습니다.')
  })

  it('reject is disabled with its reason when there is no default AI', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }),
      providers: { providerIds: ['opus'], defaultProviderId: null },
    })
    await mountPanel(fake)
    expect((q('git-review-reject') as HTMLButtonElement).disabled).toBe(true)
    expect(text('git-review-no-provider')).toBe('기본 AI가 설정되지 않음')
  })

  it('reject opens a reason box and submits it', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }) })
    await mountPanel(fake)
    await click('git-review-reject')
    await typeInto('git-reject-reason', '테스트 삭제 금지')
    await click('git-reject-submit')
    expect(callsOf(fake, 'rejectReview')).toContainEqual([GROUP, 7, '테스트 삭제 금지', 'opus'])
  })

  it('hold card stage 1 shows the apply method as unknown, keeps apply off, and settings raises the intent', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null })] }) })
    const w = await mountPanel(fake)
    expect(text('git-hold-plan')).toBe('v0.2 · 반영 방식 미확인')
    expect((q('git-hold-apply') as HTMLButtonElement).disabled).toBe(true)
    expect(text('git-hold-reason')).toBe('확인 단계의 반영 방식이 없음 — 설정에서 확인')
    await click('git-hold-settings')
    expect(w.emitted('open-confirm-settings')?.[0]).toEqual([{ projectId: PROJECT, groupId: GROUP, acDocId: 'p.m.0001.0009-AC' }])
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'count', text: '1' }])
  })

  it('hold card stage 2 shows the plan, and apply confirms then sends it', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: 'main' } })] }),
    })
    await mountPanel(fake)
    expect(text('git-hold-plan')).toBe('main · 병합 + Push')
    await click('git-hold-apply')
    await confirmDialog()
    expect(callsOf(fake, 'finalize')).toContainEqual([GROUP, 'merge', 'main'])
  })

  it('dirty card marks letters from the Base diff, ? for new files, and status unknown until known', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['server/auth/session.py', 'ui/GitTab.vue'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: ['notes.md'], truncated: false, total: null },
      }),
      fileLetters: { 'server/auth/session.py': 'M' },
    })
    const w = await mountPanel(fake)
    expect(text('git-dirty-title')).toBe('미커밋 변경 · 3개 파일')
    const letters = qa('[data-test="git-dirty-card"] .gx-file-st').map((el) => el.textContent?.trim())
    expect(letters).toEqual(['M', '·', '?'])
    expect(qa('[data-test="git-dirty-card"] .st-unknown')[0].getAttribute('aria-label')).toBe('상태 미확인')
    qa('[data-test="git-dirty-card"] .gx-file')[2].click()
    expect(w.emitted('open-diff')?.[0]).toEqual([
      { projectId: PROJECT, groupId: null, mergeId: null, path: 'notes.md', status: '?', origin: 'dirty', diffSource: 'base' },
    ])
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'count', text: '3' }])
  })

  it('dirty card with a truncated new-file list splits the count, and both buttons stay off with the reason', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['a.ts', 'b.ts', 'c.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: Array.from({ length: 200 }, (_, i) => `gen/${i}`), truncated: true, total: null },
      }),
    })
    const w = await mountPanel(fake)
    expect(text('git-dirty-title')).toBe('미커밋 변경 · 변경 3 · 새 파일 200개 이상')
    expect((q('git-dirty-commit') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-dirty-revert') as HTMLButtonElement).disabled).toBe(true)
    expect(text('git-dirty-reason')).toBe('새 파일이 200개 이상이라 전체 목록을 받을 수 없음')
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'count', text: '203+' }])
  })

  it('dirty revert asks first and says new files cannot be recovered', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: ['n.md'], truncated: false, total: null },
      }),
    })
    await mountPanel(fake)
    await click('git-dirty-revert')
    expect(document.body.textContent).toContain('새 파일 1개는 삭제되며 복구할 수 없습니다.')
    await confirmDialog()
    expect(callsOf(fake, 'baseRevert')).toContainEqual([PROJECT, ['a.ts']])
    expect(callsOf(fake, 'baseRemove')).toContainEqual([PROJECT, ['n.md']])
  })

  it('readOnly turns every conflict action off and opens nothing', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const w = await mountPanel(fake, { readOnly: true })
    for (const id of ['git-conflict-ai', 'git-conflict-manual', 'git-conflict-abort']) {
      expect((q(id) as HTMLButtonElement).disabled, id).toBe(true)
    }
    await click('git-conflict-manual')
    expect(q('git-conflict-window')).toBeNull()
    expect(w.emitted('windows-change')?.at(-1) ?? [[]]).toEqual([[]])
    expect(countOf(fake, 'startConflictAi')).toBe(0)
    expect(countOf(fake, 'abortMerge')).toBe(0)
  })

  it('readOnly turns the hold card buttons off, settings included', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: 'main' } })] }),
    })
    const w = await mountPanel(fake, { readOnly: true })
    expect((q('git-hold-apply') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-hold-settings') as HTMLButtonElement).disabled).toBe(true)
    await click('git-hold-settings')
    expect(w.emitted('open-confirm-settings')).toBeUndefined()
    expect(countOf(fake, 'finalize')).toBe(0)
  })

  it('readOnly turns the review and dirty card buttons off', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        pending: [pendingRow({ reviewState: 'resolved_pending_review' })],
        baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: ['n.md'], truncated: false, total: null },
      }),
    })
    await mountPanel(fake, { readOnly: true })
    for (const id of ['git-review-approve', 'git-review-reject', 'git-review-abort', 'git-dirty-commit', 'git-dirty-revert']) {
      expect((q(id) as HTMLButtonElement).disabled, id).toBe(true)
    }
  })
})
