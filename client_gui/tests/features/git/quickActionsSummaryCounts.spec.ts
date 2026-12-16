import { describe, expect, it } from 'vitest'
import { DesignerGitPanel } from '@/features/git'
import { mountApp } from '@testkit/mount/mountApp'
import { serveGitPanelRoutes } from '@testkit/seed/features/git/gitPanelScreen'
import { GIT_GROUP_ID, GIT_PROJECT_ID, createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'

// The collapsed summary line: how many commits merge and push would carry, in each language.

const LABELS: Record<string, [string, string]> = { ko: ['파일', '받아오기'], en: ['Files', 'Update'], ja: ['ファイル', '取り込み'] }
const FLOW = { groupId: GIT_GROUP_ID, name: 'Flow' }

async function setup(locale: 'ko' | 'en' | 'ja', ahead: number | null, unpushed: number) {
  const results = unpushed > 0
    ? mergeResults({ results: [mergeResultRow({ remote: { measured: true, remoteBranchMissing: false, localAheadCount: unpushed, containsMergeCommit: false } })] })
    : mergeResults()
  const wt = createWorktreeSourceFake({
    status: worktreeStatus({ files: [] }),
    merge: manualMergeView({ aheadOfTarget: ahead, workBaseBehind: 13 }),
    results,
  })
  const git = createGitSourceFake({}, { worktree: wt.source })
  serveGitPanelRoutes()
  const { wrapper } = await mountApp(DesignerGitPanel, {
    props: { projectId: GIT_PROJECT_ID, flow: FLOW, source: git.source, readOnly: false },
    locale,
  })
  await settle(2)
  return wrapper
}

const cellsOf = (w: { findAll: (sel: string) => { text: () => string }[] }) =>
  w.findAll('[data-test=git-execution-steps] .st').map((cell) => cell.text().replace(/\s+/g, ' ').trim())

describe('summary line merge and push counts', () => {
  for (const locale of ['ko', 'en', 'ja'] as const) {
    const [files, update] = LABELS[locale]!

    it(`${locale}: ahead 1 and no files show branch 1 and origin`, async () => {
      const w = await setup(locale, 1, 0)
      expect((w.find('[data-test=git-individual-rows]').element as HTMLElement).style.display).toBe('none')
      expect(cellsOf(w)).toEqual([`${files} 0/0`, `${update} 13`, 'v0.2 1', 'origin'])
      const n = w.find('[data-test=git-summary-merge-ahead]')
      expect(n.element.tagName).toBe('B')
      expect(n.text()).toBe('1')
      expect(w.find('[data-test=git-summary-push-ahead]').exists()).toBe(false)
    })

    it(`${locale}: ahead 0 shows no number, ahead null shows a dash`, async () => {
      const zero = await setup(locale, 0, 0)
      expect(cellsOf(zero)[2]).toBe('v0.2')
      expect(zero.find('[data-test=git-summary-merge-ahead]').exists()).toBe(false)
      zero.unmount()
      const unknown = await setup(locale, null, 0)
      expect(cellsOf(unknown)[2]).toBe('v0.2 —')
      expect(unknown.find('[data-test=git-summary-merge-ahead]').text()).toBe('—')
    })

    it(`${locale}: two unpushed commits show origin 2 in bold`, async () => {
      const w = await setup(locale, 0, 2)
      expect(cellsOf(w)[3]).toBe('origin 2')
      const n = w.find('[data-test=git-summary-push-ahead]')
      expect(n.element.tagName).toBe('B')
      expect(n.text()).toBe('2')
    })
  }
})
