import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { mountApp } from '@testkit/mount/mountApp'
import { serveGitPanelRoutes } from '@testkit/seed/features/git/gitPanelScreen'
import { GIT_GROUP_ID, GIT_PROJECT_ID, createGitSourceFake, gitStatus, pendingRow, reportConflictSession } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'
import { DesignerGitPanel } from '@/features/git'
import type { GitConflictSession } from '@/features/git/types'

const t = (key: string) => i18n.global.t(key)
const q = (test: string) => document.body.querySelector<HTMLElement>(`[data-test="${test}"]`)

async function mountPanel(reviewState: string | null, conflicts: GitConflictSession) {
  const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState })] }), conflicts })
  serveGitPanelRoutes()
  await mountApp(DesignerGitPanel, { props: { projectId: GIT_PROJECT_ID, flow: { groupId: GIT_GROUP_ID, name: 'Flow' }, source: fake.source } })
  await settle()
}

describe('Git panel: a card result merge points to the card', () => {
  it('shows the card-handled note and the go-to-card button for the merge id, with no resolve buttons', async () => {
    await mountPanel('open', { ...reportConflictSession(), mergeId: 7, graphMerge: true } as GitConflictSession)
    expect(q('git-conflict-card-handled')?.querySelector('b')?.textContent?.trim()).toBe(t('gui.git.conflict.card_handled'))
    expect(q('git-conflict-card-handled')?.textContent).toContain(t('gui.git.conflict.card_handled_desc'))
    expect(q('git-conflict-card')?.classList.contains('danger')).toBe(false)
    expect(q('git-conflict-unsupported')).toBeNull()
    expect([...document.body.querySelectorAll('[data-test="git-conflict-card"] button')].map((b) => b.getAttribute('data-test'))).toEqual(['git-conflict-open-card'])
    const heard: unknown[] = []
    const listener = (event: Event) => heard.push((event as CustomEvent).detail)
    window.addEventListener('fg:open_card_merge', listener)
    q('git-conflict-open-card')!.click()
    await settle()
    window.removeEventListener('fg:open_card_merge', listener)
    expect(heard).toEqual([{ flowId: GIT_GROUP_ID, mergeId: 7 }])
  })

  it('keeps the one line of a report revert conflict', async () => {
    await mountPanel(null, reportConflictSession())
    expect(q('git-conflict-unsupported')).not.toBeNull()
    expect(q('git-conflict-card-handled')).toBeNull()
  })
})
