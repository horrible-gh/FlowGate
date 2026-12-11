import { describe, expect, it, vi } from 'vitest'
import { mergeWindows, openMergeWindow } from '@/features/designer/inspector/features/merge/mergeWindows'
import { mergeConfirmButton, mergeTarget, mountMergeHost } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeAttempt, mergeDone } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const MERGED_BY_AI = mergeDone({ auto_resolve: { state: 'succeeded', attempt: 1, max_attempts: 3, attempts: [mergeAttempt(1, { result: 'resolved', ended_at: 'x' })] } })
const bodyQ = (test: string) => document.querySelector<HTMLElement>(`[data-test="${test}"]`)

/** Open the window of a card whose merge an AI resolved, with an undo the Designer would give it. */
async function openMergedWindow(blocked: string | null, undone: boolean) {
  const card = mergeCard()
  mergeServer(card, [mergeReply(MERGED_BY_AI)])
  await mountMergeHost()
  const target = mergeTarget(card, { status: 'done', integrationStatus: 'integrated' })
  const run = vi.fn().mockResolvedValue(undone)
  const refresh = vi.fn()
  openMergeWindow(() => target, refresh, { blocked: () => blocked, impact: () => ({ back: ['Selected card', 'Join card'], keep: ['Parallel card'] }), run })
  await waitUntil(() => bodyQ('merge-undo'))
  return { run, refresh }
}

describe('undoing a merge an AI resolved', () => {
  it.each([['success', true], ['failure', false]] as const)('confirms the impact and handles a %s', async (outcome, undone) => {
    const { run, refresh } = await openMergedWindow(null, undone)
    expect(bodyQ('merge-undo')).not.toBeNull()
    bodyQ('merge-undo')!.click()
    await waitUntil(() => bodyQ('merge-undo-confirm'))
    expect(bodyQ('merge-undo-confirm')).not.toBeNull()
    expect(document.body.textContent).toContain('Selected card, Join card')
    expect(document.body.textContent).toContain('Parallel card')
    mergeConfirmButton().click()
    await waitUntil(() => run.mock.calls.length === 1)
    expect(run).toHaveBeenCalledTimes(1)
    await settle(2)
    expect(refresh).toHaveBeenCalled()
    expect(mergeWindows).toHaveLength(outcome === 'success' ? 0 : 1)
    expect(bodyQ('merge-undo-failed') !== null).toBe(outcome === 'failure')
  })

  it('disables the undo button with the reason while the card cannot be rewound', async () => {
    const { run } = await openMergedWindow('run_not_idle', true)
    expect(bodyQ('merge-undo')!.hasAttribute('disabled')).toBe(true)
    expect(bodyQ('merge-undo-reason')!.textContent).toBe('실행을 정지하면 취소할 수 있습니다')
    expect(run).not.toHaveBeenCalled()
  })
})
