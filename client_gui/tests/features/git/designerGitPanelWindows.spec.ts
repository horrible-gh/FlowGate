import checkMessages from '@/features/designer/inspector/features/checkSettings/messages'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { exposed } from '@testkit/mount/exposed'
import { callsOf, click, confirmDialog, countOf, GROUP, mountPanel, q, qa, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitError, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

for (const [locale, messages] of Object.entries(checkMessages)) i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { checkSettings: messages } } })

describe('DesignerGitPanel remote apply failure and windows', () => {
  async function failed() {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: 'main' } })] }),
    })
    fake.once('finalize', async () => {
      throw gitError(500, 'push_rejected')
    })
    const w = await mountPanel(fake)
    await click('git-hold-apply')
    await confirmDialog()
    return { fake, w }
  }

  it('the push card holds only the title, the ! button and the retry button, with no server text', async () => {
    const { w } = await failed()
    const card = q('git-push-card') as HTMLElement
    expect(card.querySelectorAll('button')).toHaveLength(2)
    expect(card.textContent).not.toContain('rejected')
    expect(card.textContent).not.toContain('server text')
    expect(w.emitted('badge-change')?.at(-1)).toEqual([{ tone: 'danger', text: '!' }])
  })

  it('the ! button opens the details window with the code, target and no retry button', async () => {
    const { w } = await failed()
    await click('git-push-detail')
    expect(text('git-push-code')).toBe('push_rejected')
    expect(text('git-push-target')).toBe('main')
    expect(text('git-push-diagnostic')).toBe('서버가 진단 정보를 제공하지 않았습니다.')
    const win = q('git-push-window') as HTMLElement
    expect(win.querySelectorAll('button')).toHaveLength(0)
    expect(w.emitted('windows-change')?.at(-1)).toEqual([
      [{ id: 'push-error', kind: 'push-error', title: '원격 반영 실패', minimized: false, groupId: null, mergeId: null }],
    ])
  })

  it('the retry button resends the recorded request', async () => {
    const { fake } = await failed()
    await click('git-push-retry')
    expect(countOf(fake, 'finalize')).toBe(2)
    expect(callsOf(fake, 'finalize').at(-1)).toEqual([GROUP, 'merge', 'main'])
    expect(q('git-push-card')).toBeNull()
  })

  it('the conflict window lists its five files and the expose controls minimize, restore and close', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const w = await mountPanel(fake)
    await click('git-conflict-manual')
    expect(q('git-conflict-window')).not.toBeNull()
    // the window is the direct resolver — every file as a tab, the first open one shown.
    expect(qa('[data-test="git-resolver-files"] .gx-resolver-file')).toHaveLength(5)
    expect(qa('.gx-chunk')).toHaveLength(1)
    expect(document.body.querySelector('.gx-chunk-side.ours')?.textContent).toContain('ours 0')
    expect(document.body.querySelector('.gx-chunk-side.theirs')?.textContent).toContain('theirs 0')

    const id = `conflict:${GROUP}:7`
    const minimize = qa('.ui-modeless-titlebar-actions button')[0]
    minimize.click()
    await settle()
    expect(w.emitted('windows-change')?.at(-1)?.[0]).toEqual([
      { id, kind: 'conflict', title: '충돌 해결', minimized: true, groupId: GROUP, mergeId: 7, path: 'src/f0.ts' },
    ])
    const panel = exposed<{ restoreWindow(id: string): void; closeWindow(id: string): void }>(w)
    panel.restoreWindow(id)
    await settle()
    expect(w.emitted('windows-change')?.at(-1)?.[0][0].minimized).toBe(false)
    panel.closeWindow(id)
    await settle()
    expect(q('git-conflict-window')).toBeNull()
    expect(w.emitted('windows-change')?.at(-1)).toEqual([[]])
  })

  // pick a side per chunk, save, then POST resolve with that chunk.
  it('the resolver saves the chosen chunk text and reads the conflict again', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    await mountPanel(fake)
    await click('git-conflict-manual')
    expect((q('git-resolver-save') as HTMLButtonElement).disabled).toBe(true)
    await click('git-chunk-both')
    expect((q('git-chunk-result') as HTMLTextAreaElement).value).toBe('ours 0\ntheirs 0')
    const reads = countOf(fake, 'fetchConflicts')
    await click('git-resolver-save')
    expect(callsOf(fake, 'resolveConflictFile')).toContainEqual([GROUP, 7, 'src/f0.ts', [{ chunk: 1, content: 'ours 0\ntheirs 0' }]])
    expect(countOf(fake, 'fetchConflicts')).toBeGreaterThan(reads)
  })

  // the AI button opens the picker right under it; start pins the chosen AI.
  it('the AI picker starts the resolver with the picked AI', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    await mountPanel(fake)
    await click('git-conflict-ai')
    expect(countOf(fake, 'startConflictAi')).toBe(0)
    const picker = q('git-conflict-ai-picker')
    expect(picker?.parentElement?.classList.contains('gx-ai-pick')).toBe(true)
    expect(picker?.querySelector<HTMLInputElement>('input:checked')?.value).toBe('opus')
    picker!.querySelectorAll<HTMLInputElement>('input')[1].click()
    await settle()
    await click('git-conflict-ai-start')
    expect(callsOf(fake, 'startConflictAi')).toContainEqual([GROUP, 7, 'sonnet'])
  })

  it('the exposed refresh reads the status again', async () => {
    const fake = createGitSourceFake()
    const w = await mountPanel(fake)
    const reads = countOf(fake, 'loadStatus')
    await exposed<{ refresh(): Promise<void> }>(w).refresh()
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
  })
})
