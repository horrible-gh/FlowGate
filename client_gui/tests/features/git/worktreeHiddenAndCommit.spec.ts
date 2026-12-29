import { describe, expect, it } from 'vitest'
import { click, confirmDialog, countOf, GROUP, q, qa, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { gitError } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'
import {
  added,
  callsOfWorktree,
  clickEl,
  confirmText,
  counts,
  countWorktree,
  inRow,
  mountWorktree,
  rowEl,
  setupWorktree,
  staged,
} from '@testkit/seed/features/git/worktreePanelScreen'

describe('hidden entries and the full unstage', () => {
  it('a hidden-only stage shows Stage 1, the hidden line and the full unstage, and one request with { all } releases it', async () => {
    const t = setupWorktree(worktreeStatus({ files: [], counts: counts({ staged: 1, hidden: 1 }) }))
    const w = await mountWorktree(t)
    expect(q('git-changes-empty')).toBeNull()
    expect(text('git-changes-staged')).toBe('1')
    expect(text('git-changes-hidden-line')).toContain('표시되지 않는 보호 파일 1개')
    expect(text('git-section-hidden-staged')).toContain('표시되지 않는 보호 파일 1개 Stage됨')
    await click('git-changes-unstage-all')
    expect(countWorktree(t.wt, 'unstage')).toBe(1)
    // The request carries no path at all.
    expect(callsOfWorktree(t.wt, 'unstage')[0]).toEqual([GROUP, { all: true }, 'wt-1'])
    expect(text('git-changes-notice')).toContain('표시되지 않는 파일 1개 해제')
    expect(w.emitted('open-diff')).toBeUndefined()
  })

  it('a listed and a hidden stage show the pathless line in the staged section, and its full unstage releases both', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')], counts: counts({ changed: 1, staged: 2, hidden: 1 }) }))
    await mountWorktree(t)
    expect(rowEl('a.ts', 'staged')).not.toBeNull()
    expect(text('git-section-hidden-staged')).toBe('🔒 표시되지 않는 보호 파일 1개 Stage됨 — 커밋 불가')
    expect(q('git-section-hidden-staged')?.querySelector('input,button')).toBeNull()
    await click('git-changes-unstage-all')
    expect(callsOfWorktree(t.wt, 'unstage')).toContainEqual([GROUP, { all: true }, 'wt-1'])
    expect(text('git-changes-notice')).toContain('표시되지 않는 파일 1개 해제')
    expect(rowEl('a.ts', 'staged')).toBeNull()
  })

  it('a stage counted on listed rows only still offers the hidden line with the full unstage', async () => {
    const t = setupWorktree(worktreeStatus({ files: [], counts: counts({ hidden: 1 }) }))
    await mountWorktree(t)
    expect(q('git-changes-unstage-all')).toBeNull()
    expect(q('git-changes-stage-all')).toBeNull()
    expect(text('git-changes-hidden-line')).toContain('표시되지 않는 보호 파일 1개')
    await click('git-changes-hidden-unstage-all')
    expect(callsOfWorktree(t.wt, 'unstage')).toContainEqual([GROUP, { all: true }, 'wt-1'])
  })

  it('a hidden stage disables commit and AI with staged_protected; a server refusal offers the full unstage', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')], counts: counts({ changed: 1, staged: 2, hidden: 1 }) }))
    const first = await mountWorktree(t)
    // The commit cannot run, so the message is closed as well.
    expect((q('git-commit-message') as HTMLInputElement).disabled).toBe(true)
    expect((q('git-commit') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-commit-ai') as HTMLButtonElement).disabled).toBe(true)
    expect(text('git-commit-reason')).toBe('커밋할 수 없는 보호 파일이 Stage됨 — 전체 해제 후 다시')
    first.unmount()

    const plain = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    plain.wt.once('commit', async () => {
      throw gitError(409, 'staged_protected_paths')
    })
    await mountWorktree(plain)
    await typeInto('git-commit-message', 'feat: x')
    await click('git-commit')
    await confirmDialog()
    expect(text('git-commit-notice')).toContain('커밋할 수 없는 보호 파일이 Stage돼 있습니다.')
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('feat: x')
    await click('git-commit-unstage-all')
    expect(callsOfWorktree(plain.wt, 'unstage')).toContainEqual([GROUP, { all: true }, 'wt-1'])
  })

  it('the count lines show the hidden files with the full unstage, the tool artifacts and the ownership state', async () => {
    const t = setupWorktree(
      worktreeStatus({
        files: [worktreeFile('a.ts')],
        counts: counts({ changed: 1, unstaged: 1, hidden: 2, excludedNewUntracked: 5 }),
        ownership: { available: false, reason: 'ownership_read_failed' },
      }),
    )
    await mountWorktree(t)
    expect(text('git-changes-hidden-line')).toContain('표시되지 않는 보호 파일 2개(Git 탭에서 Stage·되돌리기 불가)')
    expect(text('git-changes-artifacts-line')).toBe('커밋 대상이 아닌 도구 잔재 5개')
    expect(text('git-changes-ownership-line')).toContain('관리 파일 판정 불가')
  })
})

describe('commit line and AI draft', () => {
  it('without a staged file the commit line stays closed; once staged, the dialog shows the count and the commit carries the index token', async () => {
    const t = setupWorktree()
    await mountWorktree(t)
    // No Stage: message, 🤖 and commit are all closed, and there is no line just for it.
    expect((q('git-commit') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-commit-message') as HTMLInputElement).disabled).toBe(true)
    expect((q('git-commit-ai') as HTMLButtonElement).disabled).toBe(true)
    expect(q('git-commit-reason')).toBeNull()
    expect(q('git-commit')?.getAttribute('title')).toBe('Stage된 파일 없음')
    await clickEl(inRow('src/a.ts', 'git-row-stage'))
    expect(text('git-commit')).toBe('커밋 · 1')
    expect((q('git-commit-message') as HTMLInputElement).disabled).toBe(false)
    expect(text('git-commit-reason')).toBe('커밋 메시지 입력')
    await typeInto('git-commit-message', 'feat: x')
    // Enter never commits.
    q('git-commit-message')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await settle()
    expect(countWorktree(t.wt, 'commit')).toBe(0)
    const indexToken = t.wt.db.status.indexToken
    const merges = countWorktree(t.wt, 'loadManualMerge')
    await click('git-commit')
    expect(confirmText()).toContain('Stage된 1개 파일을 그룹 Worktree에 커밋합니다. Base 반영과 Push는 하지 않습니다.')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'commit')).toContainEqual([GROUP, 'feat: x', indexToken])
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('')
    expect(text('git-commit-notice')).toContain('커밋했습니다(1개 파일)')
    expect(countWorktree(t.wt, 'loadManualMerge')).toBe(merges + 1)
    expect(countWorktree(t.wt, 'manualMerge')).toBe(0)
    expect(countWorktree(t.wt, 'pushMergeResult')).toBe(0)
    expect(countOf(t.fake, 'push')).toBe(0)
    expect(countOf(t.fake, 'finalize')).toBe(0)
  })

  it('a refused commit keeps the message', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    t.wt.once('commit', async () => {
      throw gitError(422, 'commit_message_required')
    })
    await mountWorktree(t)
    await typeInto('git-commit-message', 'feat: keep')
    await click('git-commit')
    await confirmDialog()
    expect(text('git-commit-notice')).toContain('커밋 메시지를 입력하세요.')
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('feat: keep')
  })

  it('the 🤖 button asks with the default AI, fills the line and commits nothing', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    await mountWorktree(t)
    await click('git-commit-ai')
    expect(callsOfWorktree(t.wt, 'suggestCommitMessage')).toContainEqual([GROUP, 'opus'])
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('feat(git): draft subject')
    expect(countWorktree(t.wt, 'commit')).toBe(0)
    // A typed message is replaced only after asking.
    await typeInto('git-commit-message', 'mine')
    await click('git-commit-ai')
    expect(confirmText()).toContain('입력한 메시지를 AI 제안으로 바꿀까요?')
    expect(countWorktree(t.wt, 'suggestCommitMessage')).toBe(1)
    await confirmDialog()
    expect(countWorktree(t.wt, 'suggestCommitMessage')).toBe(2)
  })

  it('a draft in my commit message style keeps its lines on the screen and in the commit', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    await mountWorktree(t)
    expect(q('git-commit-message')?.tagName).toBe('INPUT')
    t.wt.once('suggestCommitMessage', async () => ({
      suggested: '[시작] 등록\n\n- 본문',
      styled: true,
      providerId: 'opus',
      stagedCount: 1,
      inputTruncated: false,
      head: 'h1',
      indexToken: t.wt.db.status.indexToken,
    }))
    await click('git-commit-ai')
    expect(q('git-commit-message')?.tagName).toBe('TEXTAREA')
    expect((q('git-commit-message') as HTMLTextAreaElement).value).toBe('[시작] 등록\n\n- 본문')
    await typeInto('git-commit-message', '[시작] 등록\n\n- 고친 본문')
    const indexToken = t.wt.db.status.indexToken
    await click('git-commit')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'commit')).toEqual([[GROUP, '[시작] 등록\n\n- 고친 본문', indexToken, true]])
  })

  it('a draft with 3,000 emoji is shown and committed whole, and stays whole while it is edited', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    await mountWorktree(t)
    const draft = `제목\n\n${'😀'.repeat(3000)}`
    t.wt.once('suggestCommitMessage', async () => ({
      suggested: draft, styled: true, providerId: 'opus', stagedCount: 1, inputTruncated: false, head: 'h1', indexToken: t.wt.db.status.indexToken,
    }))
    await click('git-commit-ai')
    expect((q('git-commit-message') as HTMLTextAreaElement).value).toBe(draft)
    await typeInto('git-commit-message', `${draft}\n끝`)
    await click('git-commit')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'commit').map((call) => call[1])).toEqual([`${draft}\n끝`])
  })

  it('a typed message holds 200 characters, an emoji being one, and the field shows what is kept', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    await mountWorktree(t)
    const field = () => q('git-commit-message') as HTMLInputElement
    // A length limit of the browser would count UTF-16 units.
    expect(field().hasAttribute('maxlength')).toBe(false)
    for (const typed of ['😀'.repeat(200), '😀'.repeat(201)]) {
      await typeInto('git-commit-message', typed)
      expect(field().value).toBe('😀'.repeat(200))
    }
    await click('git-commit')
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'commit').map((call) => call[1])).toEqual(['😀'.repeat(200)])
  })

  it('text an input method is composing is cut when the composition ends, not before', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    await mountWorktree(t)
    const field = q('git-commit-message') as HTMLInputElement
    field.value = '가'.repeat(201)
    field.dispatchEvent(new InputEvent('input', { isComposing: true }))
    await settle()
    expect(field.value).toBe('가'.repeat(201))
    field.dispatchEvent(new CompositionEvent('compositionend'))
    await settle()
    expect(field.value).toBe('가'.repeat(200))
  })

  it('an emptied draft in my style is a message I type: one line again', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    await mountWorktree(t)
    t.wt.once('suggestCommitMessage', async () => ({
      suggested: 'one\n\ntwo', styled: true, providerId: 'opus', stagedCount: 1, inputTruncated: false, head: 'h1', indexToken: t.wt.db.status.indexToken,
    }))
    await click('git-commit-ai')
    await typeInto('git-commit-message', '')
    expect(q('git-commit-message')?.tagName).toBe('INPUT')
  })

  it('a Stage change after the draft is marked; a partial draft is marked; errors show as notices', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts'), worktreeFile('b.ts')] }))
    await mountWorktree(t)
    await click('git-commit-ai')
    expect(q('git-commit-suggestion')).toBeNull()
    await clickEl(inRow('b.ts', 'git-row-stage'))
    expect(text('git-commit-suggestion')).toBe('Stage가 바뀐 뒤의 제안입니다')

    t.wt.once('suggestCommitMessage', async () => ({
      suggested: 'fix: part',
      providerId: 'opus',
      stagedCount: 2,
      inputTruncated: true,
      head: 'h1',
      indexToken: t.wt.db.status.indexToken,
    }))
    await click('git-commit-ai')
    await confirmDialog()
    expect(text('git-commit-suggestion')).toBe('일부 변경만 보고 만든 제안')

    t.wt.once('suggestCommitMessage', async () => {
      throw gitError(504, 'ai_timeout')
    })
    await click('git-commit-ai')
    await confirmDialog()
    expect(text('git-commit-notice')).toContain('AI 응답 시간이 초과됐습니다.')
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('fix: part')
  })

  it('the 🤖 button is disabled with its reason when there is no default AI', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('a.ts')] }))
    t.fake.db.providers = { providerIds: ['opus'], defaultProviderId: null }
    await mountWorktree(t)
    expect((q('git-commit-ai') as HTMLButtonElement).disabled).toBe(true)
    expect(q('git-commit-ai')?.getAttribute('title')).toBe('기본 AI 미설정')
  })
})

describe('revert and remove', () => {
  it('an existing row reverts, a new row removes; both ask first, remove as danger; the answer applies', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), added('src/n.ts')] }))
    const w = await mountWorktree(t)
    expect(inRow('src/a.ts', 'git-row-revert')).not.toBeNull()
    expect(inRow('src/a.ts', 'git-row-remove')).toBeNull()
    expect(inRow('src/n.ts', 'git-row-remove')).not.toBeNull()
    expect(inRow('src/n.ts', 'git-row-revert')).toBeNull()

    await clickEl(inRow('src/a.ts', 'git-row-revert'))
    expect(confirmText()).toContain('src/a.ts — HEAD 내용으로 되돌립니다. 작업 내용이 사라집니다.')
    expect(countWorktree(t.wt, 'revert')).toBe(0)
    await confirmDialog()
    expect(callsOfWorktree(t.wt, 'revert')).toContainEqual([GROUP, ['src/a.ts'], 'wt-1'])
    expect(rowEl('src/a.ts')).toBeNull()
    expect(w.emitted('git-center-diff-refresh')).toBeUndefined()

    await clickEl(inRow('src/n.ts', 'git-row-remove'))
    expect(confirmText()).toContain('src/n.ts — 새 파일을 지웁니다. 되돌릴 수 없습니다.')
    expect(qa('.ui-confirm-actions button').at(-1)?.className).toContain('ui-btn--danger')
    await confirmDialog()
    // The token of the status the revert answered with, not the first one.
    const remove = callsOfWorktree(t.wt, 'remove').at(-1)
    expect(remove?.[0]).toBe(GROUP)
    expect(remove?.[1]).toEqual(['src/n.ts'])
    expect(String(remove?.[2])).toMatch(/^wt-[2-9]/)
    expect(rowEl('src/n.ts')).toBeNull()
    expect(text('git-changes-empty')).toBe('변경 없음')
    expect(q('git-changes-search')).toBeNull()
    expect(q('git-changes-bulk')).toBeNull()
  })
})
