import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import type { CardMergeState } from '@/features/document'
import { deferred } from '@testkit/time/deferred'
import { mergeAutoCandidate, mergeAutoOpenHarness, mergeAutoOpenWithReads, mergeAutoRead, mergeAutoState } from '@testkit/seed/features/designer/inspector/features/merge/mergeAutoOpenHarness'

describe('the automatic window for an exhausted conflict', () => {
  it('opens once after the automatic tries ran out and does not reopen after the person closed it', async () => {
    const h = await mergeAutoOpenHarness(mergeAutoRead('running'), mergeAutoRead('exhausted'))
    h.candidates.value = [mergeAutoCandidate('2')]
    await h.settled()
    expect(h.reads()).toBe(2)
    expect(h.open).toHaveBeenCalledTimes(1)
    expect(h.open).toHaveBeenCalledWith('f', 'n')
    h.candidates.value = [mergeAutoCandidate('3')]
    await h.settled()
    expect(h.reads()).toBe(3)
    expect(h.open).toHaveBeenCalledTimes(1)
  })

  it('does not pop up a conflict that ran out before the page opened', async () => {
    const h = await mergeAutoOpenHarness(mergeAutoRead('exhausted'))
    expect(h.reads()).toBe(1)
    expect(h.open).not.toHaveBeenCalled()
  })

  it('handles the exhaustion answer arriving before the earlier answer that still shows the work going on', async () => {
    const first = deferred<CardMergeState>()
    const second = deferred<CardMergeState>()
    const h = await mergeAutoOpenWithReads(first.promise, second.promise)
    h.candidates.value = [mergeAutoCandidate('2')]
    await h.settled()
    expect(h.reads()).toBe(2)
    second.resolve(mergeAutoState('exhausted'))
    await h.settled()
    expect(h.open).not.toHaveBeenCalled()
    first.resolve(mergeAutoState('running'))
    await h.settled()
    expect(h.open).toHaveBeenCalledTimes(1)
    expect(h.open).toHaveBeenCalledWith('f', 'n')
  })

  it.each(['removed', 'reopened', 'replaced', 'disposed'] as const)('ignores a late answer after the card was %s', async (change) => {
    const late = apiFake.hold()
    const h = await mergeAutoOpenHarness(mergeAutoRead('running'), late.reply, mergeAutoRead('exhausted'))
    h.candidates.value = [mergeAutoCandidate('2')]
    await h.settled()
    if (change === 'disposed') {
      h.dispose()
    } else if (change === 'replaced') {
      h.candidates.value = [mergeAutoCandidate('3', 'b')]
      await h.settled()
    } else {
      h.candidates.value = []
      await h.settled()
      if (change === 'reopened') {
        h.candidates.value = [mergeAutoCandidate('3')]
        await h.settled()
      }
    }
    late.release(mergeAutoRead('exhausted'))
    await h.settled()
    expect(h.open).not.toHaveBeenCalled()
  })
})
