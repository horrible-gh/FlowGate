import { describe, expect, it } from 'vitest'
import { newExecution, type GitExecution, type GitPushReject } from '@/features/git/gitExecution'
import { createGitSourceFake, gitStatus, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { FLOW, click, mountPanel, q, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A run that stopped at its push: going on from there after a refused permission, closing it for good, and its error window.

const rejected = (jobId: string, reject: Partial<GitPushReject> = {}): GitExecution => ({
  ...newExecution('push', 'v0.2'),
  jobId,
  status: 'stopped',
  completed: ['commit', 'update', 'merge'],
  cursor: 3,
  error: 'push_rejected',
  pushReject: { kind: 'auth', lines: ['remote: Permission to team/app.git denied to user.'], links: [], ...reject },
})

/** The server's latest run is `server.run`, whatever the screen has closed. */
function setup(run: GitExecution) {
  const server = { run }
  const wt = createWorktreeSourceFake(
    {
      status: worktreeStatus({ files: [] }),
      merge: manualMergeView({ aheadOfTarget: 0 }),
      results: mergeResults({ results: [mergeResultRow()] }),
    },
    {
      loadExecution: async () => server.run,
      startExecution: async () => (server.run = { ...rejected('job-2'), status: 'running', error: null, pushReject: null }),
    },
  )
  const fake = createGitSourceFake({ status: gitStatus({ pending: [] }) }, { worktree: wt.source })
  return { server, wt, fake }
}

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length
const runDisabled = () => q<HTMLButtonElement>('git-execute')?.disabled

describe('a run stopped by a refused push permission', () => {
  it('offers the retry beside the Git settings and goes on from the stopped run', async () => {
    const { wt, fake } = setup(rejected('job-1'))
    await mountPanel(fake)
    expect(text('git-stop-reason')).toBe('푸시 권한 없음')
    expect([text('git-fix-settings'), text('git-retry')]).toEqual(['Git 설정', '다시 시도'])
    expect([q('git-scopes'), q('git-execute')]).toEqual([null, null])
    await click('git-retry', 2)
    const start = wt.calls.find((call) => call.method === 'startExecution')
    expect(start?.args[1]).toMatchObject({ resume_from: 'job-1' })
    expect(text('git-execution-steps')).toBe('커밋받아오기병합푸시')
    expect([text('git-execute'), runDisabled(), q('git-scopes')]).toEqual(['실행 중', true, null])
  })
})

describe('a closed run', () => {
  it('stays closed through the next reads, and the run button can be pressed at once', async () => {
    const clock = fakeClock()
    const { wt, fake } = setup(rejected('job-1'))
    await mountPanel(fake)
    expect(q('git-cancel')?.title).toBe('닫기')
    await click('git-cancel')
    expect([q('git-stop-reason'), runDisabled()]).toEqual([null, false])
    const before = count(wt, 'loadExecution')
    await clock.advance(5200)
    await settle(2)
    expect(count(wt, 'loadExecution')).toBeGreaterThan(before)
    expect([q('git-stop-reason'), runDisabled()]).toEqual([null, false])
  })

  it('stays closed after a Flow switch and after a reload', async () => {
    const { fake } = setup(rejected('job-1'))
    const w = await mountPanel(fake)
    await click('git-cancel')
    await w.setProps({ flow: { groupId: 'p.m.0002', name: 'B' } })
    await settle(2)
    // The other Flow's run is its own, though the fake answers the same one.
    expect(q('git-stop-reason')).not.toBeNull()
    await w.setProps({ flow: FLOW })
    await settle(2)
    expect(q('git-stop-reason')).toBeNull()
    w.unmount()
    await mountPanel(fake)
    await settle()
    expect([q('git-stop-reason'), runDisabled()]).toEqual([null, false])
  })

  it('does not hide another run that stops later', async () => {
    const clock = fakeClock()
    const { server, fake } = setup(rejected('job-1'))
    await mountPanel(fake)
    await click('git-cancel')
    server.run = rejected('job-3')
    await clock.advance(2600)
    await settle(2)
    expect(text('git-stop-reason')).toBe('푸시 권한 없음')
  })
})

describe('the error window of a refused push', () => {
  it('has the lines and the link, and closes with its run', async () => {
    const { fake } = setup(rejected('job-1', { kind: 'rule', lines: ['remote: GH013', 'remote: rule'], links: ['https://example.test/rules'] }))
    await mountPanel(fake)
    expect(q('git-reject-lines')).toBeNull()
    expect(q('git-reject-open')?.title).toBe('오류 보기')
    await click('git-reject-open')
    expect(text('git-error-title')).toBe('푸시 거절됨 · 저장소 규칙 위반')
    expect(text('git-reject-lines')).toBe('remote: GH013remote: rule')
    expect(q('git-reject-link')).not.toBeNull()
    await click('git-cancel')
    expect(q('git-reject-lines')).toBeNull()
  })

  it('has no button without the lines', async () => {
    const { fake } = setup(rejected('job-1', { lines: [] }))
    await mountPanel(fake)
    expect(text('git-stop-reason')).toBe('푸시 권한 없음')
    expect(q('git-reject-open')).toBeNull()
  })
})
