import { beforeEach, describe, expect, it } from 'vitest'
import type { GitSource } from '@/features/git'
import { apiFake } from '@testkit/network/apiFake'
import { createGitSourceFake, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import {
  GROUP,
  callsOf,
  click,
  confirmDialog,
  countOf,
  dialogButtons,
  dialogMessage,
  q,
  text,
} from '@testkit/seed/features/git/gitPanelScreen'
import { mountRecoveryPanel, gateNode, rawRun, serveRuns, type RawRun } from '@testkit/seed/features/git/gitRecoveryRuns'

// The conflict review's abort: what the dialog says, the abort and then the cancel of the approval parked on it.
let runs: Record<string, RawRun>
let order: string[]

beforeEach(() => {
  order = []
  runs = { [GROUP]: rawRun('r1', [gateNode()]) }
  serveRuns(runs, order)
})

const conflictSource = (overrides: Partial<GitSource> = {}) =>
  createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) }, overrides)

const posts = () => apiFake.requests.filter((request) => request.method === 'POST')

describe('the conflict review closes with an abort and cancels the approval parked on it', () => {
  it('the abort asks what is undone and what stays, with the buttons back and abort', async () => {
    const fake = conflictSource()
    await mountRecoveryPanel(fake)
    expect(q('git-conflict-abort')!.getAttribute('aria-label')).toBe('병합 중단')
    await click('git-conflict-abort')
    expect(dialogButtons()).toEqual(['돌아가기', '병합 중단'])
    const message = dialogMessage()
    expect(message).toContain('작업공간을 병합 전으로 되돌립니다. 그룹 브랜치는 그대로 남습니다.')
    expect(message).toContain('이 승인(97473b26 기준)도 취소합니다. 기록은 남습니다.')
    expect(message).toContain('그다음 확인 카드에서 [승인]을 누르면')
    expect(countOf(fake, 'abortMerge')).toBe(0)
    expect(order).toEqual([])
  })

  it('aborts first, then cancels the old approval the same way the new-commit approval does, then points at the check card', async () => {
    const fake = conflictSource({ abortMerge: async () => { order.push('abort') } })
    await mountRecoveryPanel(fake)
    await click('git-conflict-abort')
    await confirmDialog()
    expect(callsOf(fake, 'abortMerge')).toContainEqual([GROUP, 7])
    expect(posts().map((request) => request.path)).toEqual(['/api/v1/runs/r1/nodes/g1/gate-decisions/d1/cancel'])
    expect(posts()[0]!.body).toEqual({ request_id: expect.any(String), expected_decision_version: 7 })
    expect(order).toEqual(['abort', 'gate:cancel:r1'])
    expect(q('git-reapprove-outcome')).not.toBeNull()
    expect(q('git-reapprove-outcome')!.getAttribute('data-code')).toBe('')
    expect(text('git-reapprove-outcome')).toContain('확인 카드에서 [승인]')
    expect(q('git-reapprove-goto')).not.toBeNull()
  })

  it('a refused abort cancels nothing and shows the reason git gives, not git_error alone', async () => {
    const reason = "error: Entry 'src/f1.ts' not uptodate. Cannot merge."
    const fake = conflictSource({
      abortMerge: () =>
        Promise.reject(
          Object.assign(new Error('git_error'), {
            isAxiosError: true,
            response: {
              status: 500,
              data: {
                ok: false,
                error: {
                  code: 'git_error',
                  message: 'Merge abort failed',
                  params: { reason },
                  details: { reason, returncode: 128, merge_id: 7, recovery: 'force_cleanup' },
                },
              },
            },
          }),
        ),
    })
    await mountRecoveryPanel(fake)
    await click('git-conflict-abort')
    await confirmDialog()
    expect(posts()).toHaveLength(0)
    expect(order).toEqual([])
    const notice = text('git-notice')
    expect(notice).toContain(reason)
    expect(notice).toContain('관리자에게 [강제 정리]를 요청하세요')
    expect(notice).not.toContain('git_error')
    // The conflicts are read again, so the session's own record (abort_failure) shows next.
    expect(countOf(fake, 'fetchConflicts')).toBeGreaterThan(1)
  })

  it('an abort that is done while the old approval cannot be cancelled says so and names the button to press next', async () => {
    // The server does not allow cancelling the held decision: nothing is sent, and the person is told what is left.
    runs[GROUP] = rawRun('r1', [gateNode({ cancelable: false })])
    const fake = conflictSource({ abortMerge: async () => { order.push('abort') } })
    await mountRecoveryPanel(fake)
    await click('git-conflict-abort')
    await confirmDialog()
    expect(order).toEqual(['abort'])
    expect(posts()).toHaveLength(0)
    const outcome = q('git-reapprove-outcome')!
    expect(outcome.getAttribute('data-code')).not.toBe('')
    expect(text('git-reapprove-outcome')).toContain('충돌 검토는 닫았지만 이전 승인을 취소하지 못함')
    expect(text('git-reapprove-outcome')).toContain('[이 승인 취소]')
    expect(q('git-reapprove-goto')).toBeNull()
  })

  it('without an approval parked on the conflict the abort only aborts', async () => {
    runs[GROUP] = rawRun('r1', [])
    const fake = conflictSource()
    await mountRecoveryPanel(fake)
    await click('git-conflict-abort')
    await confirmDialog()
    expect(callsOf(fake, 'abortMerge')).toContainEqual([GROUP, 7])
    expect(posts()).toHaveLength(0)
  })

  it("the merge-approval card's button is the same abort with the same dialog", async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }) })
    await mountRecoveryPanel(fake)
    expect(text('git-review-abort')).toBe('병합 중단')
    await click('git-review-abort')
    expect(dialogButtons()).toEqual(['돌아가기', '병합 중단'])
    await confirmDialog()
    expect(callsOf(fake, 'abortMerge')).toContainEqual([GROUP, 7])
    expect(order).toEqual(['gate:cancel:r1'])
  })
})
