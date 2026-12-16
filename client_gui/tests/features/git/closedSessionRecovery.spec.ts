import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { GROUP, click, q, qa, text } from '@testkit/seed/features/git/gitPanelScreen'
import { mountRecoveryPanel, closedNode, gateNode, rawRun, serveRuns, type RawRun } from '@testkit/seed/features/git/gitRecoveryRuns'

// An approval whose merge session is closed: the retry is off, and the cancel leads to the check card.
let runs: Record<string, RawRun>
let order: string[]

const posts = () => apiFake.requests.filter((request) => request.method === 'POST')

beforeEach(() => {
  order = []
  runs = { [GROUP]: rawRun('r1', [gateNode()]) }
  serveRuns(runs, order)
})

describe('an approval whose merge session is closed cannot be retried', () => {
  beforeEach(() => {
    runs[GROUP] = rawRun('r1', [closedNode()])
  })

  it('the card turns the retry off with the reason and leads with the cancel, which goes to the check card', async () => {
    await mountRecoveryPanel(createGitSourceFake())
    const retry = q('git-push-retry') as HTMLButtonElement
    expect(retry.disabled).toBe(true)
    expect(text('git-closed-note')).toContain('병합 세션이 이미 닫혔습니다')
    expect(text('git-retry-blocked')).toContain('닫힌 병합 세션을 다시 읽기만 해서 항상 같은 결과')
    expect(text('git-closed-next')).toContain('확인 카드에서 [승인]')
    const cancel = q('git-push-cancel') as HTMLButtonElement
    expect(cancel.disabled).toBe(false)
    expect(cancel.className).toContain('primary')
    expect(q('git-goto-gate')).not.toBeNull()
    // The server's own flag says retryable; the screen does not trust it for a closed session.
    expect((runs[GROUP]!.node_runs[0] as ReturnType<typeof closedNode>).gate.recovery.retryable).toBe(true)
    await click('git-push-retry', 6)
    expect(posts()).toHaveLength(0)
  })

  it('the cancel of the closed session cancels the decision and leaves the way to the check card', async () => {
    await mountRecoveryPanel(createGitSourceFake())
    await click('git-push-cancel', 6)
    expect(posts().map((request) => request.path)).toEqual(['/api/v1/runs/r1/nodes/g1/gate-decisions/d1/cancel'])
    expect(posts()[0]!.body).toEqual({ request_id: expect.any(String), expected_decision_version: 7 })
    expect(text('git-reapprove-outcome')).toContain('확인 카드에서 [승인]')
    expect(q('git-reapprove-goto')).not.toBeNull()
  })

  it('the detail window has the same set: the cancel first, and the retry off with the reason', async () => {
    await mountRecoveryPanel(createGitSourceFake())
    await click('git-push-detail', 6)
    const buttons = qa('[data-test="git-push-window"] .gx-actions button')
    expect(buttons.map((button) => button.textContent!.trim())).toEqual(['이 승인 취소', '재시도'])
    expect((q('git-job-retry') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-job-cancel') as HTMLButtonElement).disabled).toBe(false)
    expect(text('git-retry-blocked')).toContain('닫힌 병합 세션')
  })
})

describe('an approval whose merge session is still open', () => {
  it('keeps the retry as the main button', async () => {
    runs[GROUP] = rawRun('r1', [
      gateNode(
        { status: 'failed', retryable: true, error_code: 'push_remote_race' },
        { job: { job_id: 'j1', status: 'recovery_required', phase: 'push', phase_note: 'gate_failed', last_error_code: 'push_remote_race' } },
      ),
    ])
    await mountRecoveryPanel(createGitSourceFake())
    expect((q('git-push-retry') as HTMLButtonElement).disabled).toBe(false)
    expect(q('git-push-cancel')).toBeNull()
    expect(q('git-closed-note')).toBeNull()
  })
})
