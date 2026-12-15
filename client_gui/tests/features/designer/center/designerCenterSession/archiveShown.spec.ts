// F190-4: a background Canvas read asks the archive state again. The buttons keep the last answer meanwhile (no flicker);
// a run or a write still waits for that answer, a failed read shows the lock.
import { describe, expect, it } from 'vitest'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { ARCHIVE_FLOW_ID as F, openArchivedCenter } from '@testkit/seed/features/designer/center/archivedFlowSource'

/**
 * Every archive read waits for the test; `answer` settles the ones asked so far, and with `keep` the later ones too
 * (a draft confirmation reads the Canvas, and so the archive state, again).
 */
function archiveReads() {
  const asked: Deferred<{ archived: boolean }>[] = []
  let kept: boolean | null = null
  return {
    read: () => {
      if (kept !== null) return Promise.resolve({ archived: kept })
      const read = deferred<{ archived: boolean }>()
      asked.push(read)
      return read.promise
    },
    answer: (archived: boolean, keep = false) => {
      if (keep) kept = archived
      for (const read of asked) if (!read.settled) read.resolve({ archived })
    },
    fail: () => { for (const read of asked) if (!read.settled) read.reject(new Error('offline')) },
  }
}

async function openShownOpen() {
  const reads = archiveReads()
  const opened = await openArchivedCenter(reads.read)
  reads.answer(false)
  await settle(6)
  opened.center.selectNode(F, 'a')
  return { ...opened, reads }
}

const shown = (center: Awaited<ReturnType<typeof openShownOpen>>['center']) => ({
  lock: center.activeRunMarks.value.lock,
  readOnly: center.isFlowShownReadOnly(F),
  inspector: toInspectorTarget(center.activeSelection.value)?.readOnly ?? null,
})

describe('archive state shown while it is read again', () => {
  it('keeps the buttons as last answered during a background read; the write gate is the answer', async () => {
    const { center } = await openShownOpen()
    const before = shown(center)
    expect(before).toEqual({ lock: null, readOnly: false, inspector: null })
    center.refreshFlow(F)
    await settle(6)
    expect(center.isFlowReadOnly(F)).toBe(true)
    expect(shown(center)).toEqual(before)
  })

  it('shows the lock when the read fails and lifts it on the next answer', async () => {
    const { center, reads } = await openShownOpen()
    center.refreshFlow(F)
    await settle(6)
    reads.fail()
    await settle(6)
    expect(shown(center)).toEqual({ lock: 'archived', readOnly: true, inspector: 'archived' })
    center.refreshFlow(F)
    await settle(6)
    reads.answer(false)
    await settle(6)
    expect(shown(center)).toEqual({ lock: null, readOnly: false, inspector: null })
  })

  it.each([false, true])('a title save during the read waits for the answer (archived=%s)', async (archived) => {
    const { center, source, reads } = await openShownOpen()
    source.saveNodeTitle.mockResolvedValue({ title: 'T', titleSource: 'human', version: 1 })
    center.refreshFlow(F)
    await settle(6)
    const saving = center.saveNodeTitle(F, 'a', 'T')
    await settle(6)
    expect(source.saveNodeTitle).not.toHaveBeenCalled()
    reads.answer(archived)
    expect((await saving).ok).toBe(!archived)
    expect(source.saveNodeTitle).toHaveBeenCalledTimes(archived ? 0 : 1)
  })

  it.each([false, true])('a run click during the read waits for the answer (archived=%s)', async (archived) => {
    const { center, source, reads } = await openShownOpen()
    center.refreshFlow(F)
    await settle(6)
    const going = center.runFlow(F, 'full')
    await settle(6)
    expect(source.startRun).not.toHaveBeenCalled()
    reads.answer(archived, true)
    expect(await going).toBe(!archived)
    expect(source.startRun).toHaveBeenCalledTimes(archived ? 0 : 1)
  })

  it('a memo write gate refuses a failed read', async () => {
    const { center, reads } = await openShownOpen()
    center.refreshFlow(F)
    await settle(6)
    const writable = center.whenFlowWritable(F)
    reads.fail()
    expect(await writable).toBe(false)
  })
})
