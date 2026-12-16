import { beforeEach, describe, expect, it } from 'vitest'
import { createGitSourceFake, conflictSession, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { mountRecoveryPanel, gateNode, rawRun, serveRuns, type RawRun } from '@testkit/seed/features/git/gitRecoveryRuns'
import { GROUP, q, qa, text } from '@testkit/seed/features/git/gitPanelScreen'

let runs: Record<string, RawRun>

beforeEach(() => {
  runs = { [GROUP]: rawRun('r1', [gateNode()]) }
  serveRuns(runs, [])
})

describe('the conflict count is the server record', () => {
  it('counts the resolved paths of the record, not the files that merely show no marker', async () => {
    const session = conflictSession(13, 9)
    // The three files whose markers are gone, but the server never recorded a resolution.
    session.files.forEach((file, index) => {
      if (index >= 9 && index < 12) {
        file.conflictCount = 0
        file.content = `edited ${index}\n`
      }
    })
    await mountRecoveryPanel(createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), conflicts: session }))
    // F179: the count line no longer says 「(서버 기록 기준)」; the count still comes from the server record.
    expect(text('git-conflict-count')).toBe('해결 9 · 남음 4')
    // Open files are listed first: the three shown are all unresolved.
    const shown = qa('[data-test="git-conflict-card"] .gx-file').map((el) => el.textContent!)
    expect(shown.some((line) => /f[0-8]\.ts/.test(line))).toBe(false)
    expect(q('git-conflict-card')).not.toBeNull()
  })
})
